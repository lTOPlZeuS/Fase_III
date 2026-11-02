"""Registro de auditoría (trazabilidad exigida por el Reglamento 2026).

Guarda cada prevalidación (documento fuente, datos extraídos, sugerencias,
hallazgos) y cada decisión humana (aceptar, corregir, rechazar) con su autor.
Usa SQLite para el prototipo; en la nube se recomienda un volumen persistente o
una base administrada (ver manual de despliegue).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS prevalidaciones (
    id TEXT PRIMARY KEY,
    creado_en TEXT NOT NULL,
    numero_factura TEXT,
    hash_documento TEXT,
    estado TEXT NOT NULL,
    resultado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisiones (
    id TEXT PRIMARY KEY,
    prevalidacion_id TEXT NOT NULL REFERENCES prevalidaciones(id),
    creado_en TEXT NOT NULL,
    partida INTEGER NOT NULL,
    campo TEXT NOT NULL,
    valor_sugerido TEXT,
    decision TEXT NOT NULL CHECK (decision IN ('aceptar','corregir','rechazar')),
    valor_final TEXT,
    usuario TEXT NOT NULL,
    comentario TEXT
);
CREATE INDEX IF NOT EXISTS idx_dec_usuario ON decisiones(usuario);
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Auditoria:
    def __init__(self, ruta: str):
        if ruta != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(ruta, check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._con.executescript(_ESQUEMA)
        self._con.commit()

    def registrar_prevalidacion(self, numero_factura: str | None, hash_documento: str,
                                estado: str, resultado: dict) -> str:
        pid = str(uuid.uuid4())
        with self._lock:
            self._con.execute(
                "INSERT INTO prevalidaciones VALUES (?,?,?,?,?,?)",
                (pid, _ahora(), numero_factura, hash_documento, estado,
                 json.dumps(resultado, ensure_ascii=False)))
            self._con.commit()
        return pid

    def obtener(self, pid: str) -> dict | None:
        fila = self._con.execute("SELECT * FROM prevalidaciones WHERE id = ?", (pid,)).fetchone()
        if not fila:
            return None
        dec = self._con.execute(
            "SELECT * FROM decisiones WHERE prevalidacion_id = ? ORDER BY creado_en", (pid,)).fetchall()
        d = dict(fila)
        d["resultado"] = json.loads(d["resultado"])
        d["decisiones"] = [dict(x) for x in dec]
        return d

    def listar(self, limite: int = 50) -> list[dict]:
        filas = self._con.execute(
            "SELECT p.id, p.creado_en, p.numero_factura, p.estado, "
            "(SELECT COUNT(*) FROM decisiones d WHERE d.prevalidacion_id = p.id) AS decisiones "
            "FROM prevalidaciones p ORDER BY p.creado_en DESC, p.rowid DESC LIMIT ?", (limite,)).fetchall()
        return [dict(f) for f in filas]

    def registrar_decision(self, prevalidacion_id: str, partida: int, campo: str, valor_sugerido: str | None,
                           decision: str, valor_final: str | None, usuario: str,
                           comentario: str | None = None) -> str:
        did = str(uuid.uuid4())
        with self._lock:
            self._con.execute(
                "INSERT INTO decisiones VALUES (?,?,?,?,?,?,?,?,?,?)",
                (did, prevalidacion_id, _ahora(), partida, campo, valor_sugerido, decision,
                 valor_final, usuario, comentario))
            self._con.commit()
        return did

    def metricas(self, alerta_aceptacion: float = 0.98, minimo_decisiones: int = 20) -> dict:
        total_prev = self._con.execute("SELECT COUNT(*) FROM prevalidaciones").fetchone()[0]
        por_estado = {r[0]: r[1] for r in self._con.execute(
            "SELECT estado, COUNT(*) FROM prevalidaciones GROUP BY estado")}
        usuarios = []
        for r in self._con.execute(
                "SELECT usuario, COUNT(*) AS n, SUM(decision = 'aceptar') AS acep FROM decisiones GROUP BY usuario"):
            tasa = r["acep"] / r["n"] if r["n"] else 0.0
            usuarios.append({
                "usuario": r["usuario"], "decisiones": r["n"], "tasa_aceptacion": round(tasa, 4),
                # Riesgo R3 (sesgo de automatización): alerta si acepta casi todo
                "alerta_sesgo_automatizacion": bool(r["n"] >= minimo_decisiones and tasa > alerta_aceptacion),
            })
        return {"prevalidaciones": total_prev, "por_estado": por_estado, "usuarios": usuarios,
                "umbral_alerta_aceptacion": alerta_aceptacion}

    def ping(self) -> bool:
        return self._con.execute("SELECT 1").fetchone()[0] == 1
