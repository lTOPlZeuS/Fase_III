#!/usr/bin/env python3
"""Demostración de la cadena de hashes: manipula COPIAS de una base de auditoría y muestra qué se detecta.

Uso:  python scripts/demo_auditoria_manipulada.py RUTA_DB [SALIDA.json]     (ejecutar con backend/ en PYTHONPATH)
La base original no se modifica.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.auditoria import Auditoria  # noqa: E402


def _sql(ruta: str, consulta: str, *args) -> None:
    con = sqlite3.connect(ruta)
    con.execute(consulta, args)
    con.commit()
    con.close()


def _escenarios(ruta: str) -> list[tuple[str, str, callable]]:
    con = sqlite3.connect(ruta)
    pid = con.execute("SELECT id FROM prevalidaciones ORDER BY creado_en LIMIT 1 OFFSET 10").fetchone()[0]
    dec = con.execute("SELECT id FROM decisiones WHERE decision = 'corregir' LIMIT 1").fetchone()[0]
    ultimo = con.execute("SELECT seq, registro_id FROM cadena ORDER BY seq DESC LIMIT 1").fetchone()
    con.close()
    return [
        ("Base intacta", "sin cambios", lambda r: None),
        ("Se cambia el estado de una prevalidación", "UPDATE prevalidaciones SET estado='LISTO_PARA_REVISION_FINAL'",
         lambda r: _sql(r, "UPDATE prevalidaciones SET estado = 'LISTO_PARA_REVISION_FINAL' WHERE id = ?", pid)),
        ("Se altera una decisión humana (corregir → aceptar)", "UPDATE decisiones SET decision='aceptar'",
         lambda r: _sql(r, "UPDATE decisiones SET decision = 'aceptar' WHERE id = ?", dec)),
        ("Se borra un registro de en medio", "DELETE FROM prevalidaciones",
         lambda r: _sql(r, "DELETE FROM prevalidaciones WHERE id = ?", pid)),
        ("Se borra un eslabón de la cadena", "DELETE FROM cadena WHERE seq = 5", lambda r: _sql(r, "DELETE FROM cadena WHERE seq = 5")),
        ("Se inserta un registro falso sin pasar por la cadena", "INSERT INTO prevalidaciones …",
         lambda r: _sql(r, "INSERT INTO prevalidaciones VALUES ('falso','2099-01-01T00:00:00+00:00','F-X','h','CON_DISCREPANCIAS','{}')")),
        ("Se trunca la cola (último evento y su registro)", "DELETE de los últimos registros",
         lambda r: (_sql(r, "DELETE FROM cadena WHERE seq = ?", ultimo[0]),
                    _sql(r, "DELETE FROM prevalidaciones WHERE id = ?", ultimo[1]),
                    _sql(r, "DELETE FROM decisiones WHERE id = ?", ultimo[1]))),
    ]


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    origen = sys.argv[1]
    ancla = Auditoria(origen).verificar_integridad()["ultimo_hash"]      # lo que se guardaría FUERA de la base
    resultados = []
    for nombre, operacion, aplicar in _escenarios(origen):
        with tempfile.TemporaryDirectory() as tmp:
            copia = str(Path(tmp) / "copia.db")
            shutil.copy(origen, copia)
            aplicar(copia)
            r = Auditoria(copia).verificar_integridad()
        detectada = not r["integra"]
        ancla_coincide = r["ultimo_hash"] == ancla
        resultados.append({"escenario": nombre, "operacion": operacion, "cadena_integra": r["integra"],
                           "detectada_internamente": detectada, "eventos": r["eventos"],
                           "primer_error": r["primer_error"], "registros_sin_cadena": r["registros_sin_cadena"],
                           "ultimo_hash_coincide_con_ancla_externa": ancla_coincide,
                           "detectada_con_ancla": detectada or not ancla_coincide})
        marca = "DETECTADA " if detectada else ("ANCLA     " if not ancla_coincide else "sin cambios")
        print(f"{marca:<11} {nombre}  →  íntegra={r['integra']} eventos={r['eventos']}"
              + (f" · {r['primer_error']['motivo']}" if r["primer_error"] else ""))
    if len(sys.argv) > 2:
        informe = {"ancla_ultimo_hash": ancla, "escenarios": resultados}
        Path(sys.argv[2]).write_text(json.dumps(informe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
