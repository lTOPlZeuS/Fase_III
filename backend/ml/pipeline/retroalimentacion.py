"""Ciclo de retroalimentación humana → datos de reentrenamiento.

Cada decisión del analista sobre una fracción sugerida es una etiqueta verificada por una persona:
  aceptar  → la fracción sugerida era correcta
  corregir → la fracción correcta es `valor_final`
  rechazar → sin etiqueta utilizable (se omite)
Se excluyen las decisiones de analistas con alerta de sesgo de automatización (riesgo R3; misma regla que
/api/metricas), porque quien acepta casi todo sin revisar produce etiquetas poco confiables. El resultado NO entra solo al
entrenamiento: un humano lo revisa y lo incorpora por pull request, y la validación de datos corre
de nuevo (incluida la prueba de fuga).
"""
from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

from app import catalogo
from app.auditoria import sesgo_automatizacion


def exportar(db_path: str | Path, salida_csv: str | Path, excluir_sesgo: bool = True,
             minimo_decisiones: int = 20, alerta_aceptacion: float = 0.98, error_esperado: float | None = None) -> dict:
    """`error_esperado` activa la misma regla estadística de /api/metricas; sin él rige el umbral fijo de Fase II."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        sesgados: set[str] = set()
        if excluir_sesgo:
            for r in con.execute("SELECT usuario, COUNT(*) n, SUM(decision='aceptar') a FROM decisiones GROUP BY usuario"):
                if sesgo_automatizacion(r["n"], r["a"] or 0, alerta_aceptacion, minimo_decisiones, error_esperado)[0]:
                    sesgados.add(r["usuario"])
        etiquetas: dict[str, tuple[str, str]] = {}
        stats = {"decisiones": 0, "rechazadas": 0, "excluidas_por_sesgo": 0, "sin_descripcion": 0,
                 "fraccion_no_catalogada": 0, "contradictorias": 0}
        for d in con.execute("SELECT d.*, p.resultado FROM decisiones d JOIN prevalidaciones p ON p.id = d.prevalidacion_id "
                             "WHERE d.campo = 'fraccion' ORDER BY d.creado_en"):
            stats["decisiones"] += 1
            if d["decision"] == "rechazar":
                stats["rechazadas"] += 1
                continue
            if d["usuario"] in sesgados:
                stats["excluidas_por_sesgo"] += 1
                continue
            fraccion = d["valor_sugerido"] if d["decision"] == "aceptar" else d["valor_final"]
            fraccion = catalogo.normalizar_fraccion(fraccion or "")
            if catalogo.obtener(fraccion) is None:
                stats["fraccion_no_catalogada"] += 1
                continue
            partidas = json.loads(d["resultado"]).get("factura_extraida", {}).get("partidas", [])
            desc = next((p["descripcion"] for p in partidas if p.get("secuencia") == d["partida"]), None)
            if not desc:
                stats["sin_descripcion"] += 1
                continue
            previa = etiquetas.get(desc)
            if previa and previa[0] != fraccion:
                stats["contradictorias"] += 1
            etiquetas[desc] = (fraccion, d["usuario"])      # prevalece la decisión más reciente
    finally:
        con.close()
    Path(salida_csv).parent.mkdir(parents=True, exist_ok=True)
    with open(salida_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["descripcion", "fraccion"])
        for desc, (fr, _) in sorted(etiquetas.items()):
            w.writerow([desc, fr])
    return {**stats, "etiquetas_exportadas": len(etiquetas), "usuarios_con_sesgo": sorted(sesgados)}
