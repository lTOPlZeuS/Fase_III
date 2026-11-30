#!/usr/bin/env python3
"""Recalcula la compuerta de calidad de una versión registrada contra la versión que ocupaba producción cuando se promovió.

`make modelo` evalúa la compuerta contra la versión que esté en producción en ese momento: después de promover la
versión 2, un reporte nuevo la compara consigo misma. Este script reproduce la decisión de promoción (v2 contra v1)
a partir de las métricas completas del modelo (reportes/metricas.json) y de la entrada de la versión anterior en el registro.

Uso:  python scripts/recalcular_compuerta_promocion.py --candidata 2026.11.29-72689e8e --anterior 2026.11.29-0ddc2d46
"""
import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "backend"))

from ml.pipeline.compuerta import evaluar_compuerta  # noqa: E402
from ml.pipeline.config import REPORTES, cargar_params  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidata", required=True)
    ap.add_argument("--anterior", required=True)
    ap.add_argument("--salida", type=Path, default=RAIZ / "docs/evidencias/fase3/versiones/compuerta_v2_contra_v1.json")
    a = ap.parse_args()
    registro = json.loads((RAIZ / "backend/ml/registro/registro.json").read_text(encoding="utf-8"))["versiones"]
    if a.candidata not in registro or a.anterior not in registro:
        raise SystemExit("versión no registrada")
    metricas = json.loads((REPORTES / "metricas.json").read_text(encoding="utf-8"))
    reg = registro[a.candidata]["metricas"]["casos_reales"]
    for clave in ("exactitud_top1", "automatizacion_no_sensibles"):
        if round(metricas["casos_reales"][clave], 4) != round(reg[clave], 4):
            raise SystemExit(f"reportes/metricas.json no corresponde a {a.candidata} ({clave}): reentrenar con make modelo antes")
    produccion = {**registro[a.anterior], "version": a.anterior}
    res = evaluar_compuerta(metricas, cargar_params(), produccion=produccion)
    res["candidata"] = a.candidata
    a.salida.parent.mkdir(parents=True, exist_ok=True)
    a.salida.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for v in res["verificaciones"]:
        print(f"{'PASA' if v['ok'] else 'FALLA'}  {v['id']}  {v['criterio']}: {v['valor']} (umbral {v['umbral']})")
    print("aprobada" if res["aprobada"] else "NO aprobada")
    raise SystemExit(0 if res["aprobada"] else 1)


if __name__ == "__main__":
    main()
