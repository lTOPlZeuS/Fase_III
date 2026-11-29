"""Registro de auditoría (trazabilidad exigida por el Reglamento 2026).

Guarda cada prevalidación (documento fuente, datos extraídos, sugerencias,
hallazgos) y cada decisión humana (aceptar, corregir, rechazar) con su autor.
Usa SQLite para el prototipo; en la nube se recomienda un volumen persistente o
una base administrada (ver manual de despliegue).

Integridad (Fase III): cada alta se encadena con un hash SHA-256 que incluye el hash del evento
anterior (tabla `cadena`). Modificar o borrar un registro después de escrito rompe la cadena y
`verificar_integridad()` lo detecta. Límite conocido: quien borre la COLA de la cadena junto con
sus registros no deja rastro interno; por eso el último hash se publica en la métrica
`pedimento_auditoria_eventos`/bitácora para anclarlo fuera de la base de datos.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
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
CREATE TABLE IF NOT EXISTS cadena (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL CHECK (tipo IN ('prevalidacion','decision')),
    registro_id TEXT NOT NULL UNIQUE,
    creado_en TEXT NOT NULL,
    hash_prev TEXT NOT NULL,
    hash TEXT NOT NULL
);
"""
GENESIS = "0" * 64
_COLUMNAS = {
    "prevalidacion": ("prevalidaciones", ("id", "creado_en", "numero_factura", "hash_documento", "estado", "resultado")),
    "decision": ("decisiones", ("id", "prevalidacion_id", "creado_en", "partida", "campo", "valor_sugerido",
                                "decision", "valor_final", "usuario", "comentario")),
}


def _hash_evento(hash_prev: str, tipo: str, campos: list) -> str:
    canonico = json.dumps(campos, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{hash_prev}|{tipo}|{canonico}".encode()).hexdigest()


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")



def error_esperado_de_metricas(metricas: dict) -> float | None:
    """Error del modelo en datos retenidos (validación + casos reales), con piso de 1 % para no volver
    infalible a un modelo que acertó los pocos casos disponibles. None si el artefacto no trae validación
    (modelo de Fase II): en ese caso rige la regla de umbral fijo."""
    try:
        n_err = sum(metricas[k]["ejemplos"] * (1 - metricas[k]["exactitud_top1"]) for k in ("validacion", "casos_reales"))
        n_tot = sum(metricas[k]["ejemplos"] for k in ("validacion", "casos_reales"))
        return max(0.01, n_err / n_tot)
    except (KeyError, TypeError, ZeroDivisionError):
        return None


def sesgo_automatizacion(n: int, aceptadas: int, alerta_aceptacion: float = 0.98, minimo_decisiones: int = 20,
                         error_esperado: float | None = None, alfa: float = 0.05) -> tuple[bool, float | None]:
    """Única definición de la alerta R3 (la usan /api/metricas y la exportación de retroalimentación).

    Devuelve (alerta, p) con p = P(correcciones ≤ observadas | n, error_esperado), o None sin error esperado."""
    tasa = aceptadas / n if n else 0.0
    alerta = bool(n >= minimo_decisiones and tasa > alerta_aceptacion)
    if error_esperado is None:
        return alerta, None
    p = cdf_binomial(n - aceptadas, n, error_esperado)
    return alerta and p < alfa, p


def cdf_binomial(k: int, n: int, p: float) -> float:
    """P(X ≤ k) para X ~ Binomial(n, p), sin dependencias (n es del orden de cientos)."""
    if k >= n:
        return 1.0
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    q, termino, acum = 1.0 - p, (1.0 - p) ** n, 0.0
    for i in range(k + 1):
        acum += termino
        termino *= (n - i) / (i + 1) * (p / q)      # C(n,i+1)p^(i+1)q^(n-i-1) a partir del término i
    return min(1.0, acum)

class Auditoria:
    def __init__(self, ruta: str):
        if ruta != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(ruta, check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._con.executescript(_ESQUEMA)
        self._con.commit()

    def _encadenar(self, tipo: str, campos: list) -> None:
        """Agrega el evento a la cadena. Debe llamarse con el cerrojo tomado y antes del commit.

        Entre PROCESOS (uvicorn --workers) no serializa el threading.Lock sino SQLite: el INSERT del registro toma el
        bloqueo de escritura ANTES de leer el último hash, y lo conserva hasta el commit. No reordenar: leer el último
        hash antes del primer INSERT permitiría que dos procesos enlacen al mismo evento y bifurquen la cadena
        (probado en tests/test_auditoria_multiproceso.py)."""
        ultimo = self._con.execute("SELECT hash FROM cadena ORDER BY seq DESC LIMIT 1").fetchone()
        previo = ultimo[0] if ultimo else GENESIS
        self._con.execute("INSERT INTO cadena (tipo, registro_id, creado_en, hash_prev, hash) VALUES (?,?,?,?,?)",
                          (tipo, campos[0], campos[2] if tipo == "decision" else campos[1], previo,
                           _hash_evento(previo, tipo, campos)))

    def registrar_prevalidacion(self, numero_factura: str | None, hash_documento: str,
                                estado: str, resultado: dict) -> str:
        pid = str(uuid.uuid4())
        creado, cuerpo = _ahora(), json.dumps(resultado, ensure_ascii=False)
        with self._lock:
            self._con.execute("INSERT INTO prevalidaciones VALUES (?,?,?,?,?,?)",
                              (pid, creado, numero_factura, hash_documento, estado, cuerpo))
            self._encadenar("prevalidacion", [pid, creado, numero_factura, hash_documento, estado, cuerpo])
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
        did, creado = str(uuid.uuid4()), _ahora()
        campos = [did, prevalidacion_id, creado, partida, campo, valor_sugerido, decision, valor_final, usuario, comentario]
        with self._lock:
            self._con.execute("INSERT INTO decisiones VALUES (?,?,?,?,?,?,?,?,?,?)", tuple(campos))
            self._encadenar("decision", campos)
            self._con.commit()
        return did

    def contar_eventos(self) -> int:
        """Eventos encadenados en este momento (consulta barata, no verifica la cadena)."""
        return self._con.execute("SELECT COUNT(*) FROM cadena").fetchone()[0]

    def verificar_integridad(self) -> dict:
        """Recalcula la cadena completa. Detecta registros modificados, eliminados o insertados sin cadena."""
        with self._lock:
            eventos = self._con.execute("SELECT * FROM cadena ORDER BY seq").fetchall()
            previo, error = GENESIS, None
            for e in eventos:
                tabla, cols = _COLUMNAS[e["tipo"]]
                fila = self._con.execute(f"SELECT {', '.join(cols)} FROM {tabla} WHERE id = ?", (e["registro_id"],)).fetchone()
                motivo = None
                if e["hash_prev"] != previo:
                    motivo = "enlace roto: falta o cambió un evento anterior"
                elif fila is None:
                    motivo = "el registro fue eliminado"
                elif _hash_evento(previo, e["tipo"], list(tuple(fila))) != e["hash"]:
                    motivo = "el registro fue modificado después de escribirse"
                if motivo:
                    error = {"seq": e["seq"], "tipo": e["tipo"], "registro_id": e["registro_id"], "motivo": motivo}
                    break
                previo = e["hash"]
            genesis_en = eventos[0]["creado_en"] if eventos else None
            sin_cadena = legado = 0
            for tabla, _ in _COLUMNAS.values():
                for r in self._con.execute(f"SELECT t.creado_en FROM {tabla} t LEFT JOIN cadena c ON c.registro_id = t.id "
                                           "WHERE c.registro_id IS NULL"):
                    sin_cadena += 1
                    legado += genesis_en is None or r["creado_en"] < genesis_en
            sospechosos = sin_cadena - legado
            return {
                "integra": error is None and sospechosos == 0,
                "eventos": len(eventos),
                "ultimo_hash": eventos[-1]["hash"] if eventos else GENESIS,
                "primer_error": error,
                "registros_sin_cadena": sospechosos,
                "registros_legado": legado,
            }

    def metricas(self, alerta_aceptacion: float = 0.98, minimo_decisiones: int = 20,
                 error_esperado: float | None = None, alfa: float = 0.05) -> dict:
        """Uso y riesgo R3 (sesgo de automatización).

        Con un modelo de ~97 % de exactitud, un revisor diligente puede aceptar el 100 % de lo que ve si en su muestra
        no hubo errores (con 84 decisiones y 2.9 % de error ocurre ~8 % de las veces): el umbral fijo de aceptación lo
        marcaría igual que a quien no revisa. Si se conoce `error_esperado` (error del modelo en datos retenidos), la
        alerta exige además que sea improbable (p < alfa) haber visto tan pocas correcciones SI se revisara con
        diligencia: P(correcciones ≤ observadas | n decisiones, error_esperado). Sin `error_esperado` se conserva la
        regla de Fase II (solo umbral de aceptación)."""
        total_prev = self._con.execute("SELECT COUNT(*) FROM prevalidaciones").fetchone()[0]
        por_estado = {r[0]: r[1] for r in self._con.execute(
            "SELECT estado, COUNT(*) FROM prevalidaciones GROUP BY estado")}
        usuarios = []
        for r in self._con.execute(
                "SELECT usuario, COUNT(*) AS n, SUM(decision = 'aceptar') AS acep FROM decisiones GROUP BY usuario"):
            n, acep = r["n"], r["acep"] or 0
            tasa = acep / n if n else 0.0
            item = {"usuario": r["usuario"], "decisiones": n, "tasa_aceptacion": round(tasa, 4)}
            alerta, p = sesgo_automatizacion(n, acep, alerta_aceptacion, minimo_decisiones, error_esperado, alfa)
            if p is not None:
                item.update({"correcciones": n - acep, "correcciones_esperadas": round(n * error_esperado, 1),
                             "p_sin_correcciones": round(p, 4)})
            item["alerta_sesgo_automatizacion"] = alerta
            usuarios.append(item)
        resultado = {"prevalidaciones": total_prev, "por_estado": por_estado, "usuarios": usuarios,
                     "umbral_alerta_aceptacion": alerta_aceptacion}
        if error_esperado is not None:
            resultado.update({"error_esperado": round(error_esperado, 4), "alfa": alfa})
        return resultado

    def ping(self) -> bool:
        return self._con.execute("SELECT 1").fetchone()[0] == 1
