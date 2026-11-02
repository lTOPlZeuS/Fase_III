"""Entrena y evalúa el modelo de sugerencia de fracción arancelaria.

Uso (desde backend/):  python -m ml.entrenar
Genera:  ml/artefactos/modelo.joblib  y  ml/artefactos/metricas.json

Se evalúa en tres conjuntos:
  1. prueba_sintetica: 20 % del dataset sintético (misma distribución que el entrenamiento).
  2. casos_reales: 80 descripciones redactadas a mano con otra redacción (generalización).
  3. fuera_de_catalogo: 20 mercancías que no existen en el catálogo (¿se escalan?).
"""
from __future__ import annotations

import csv
import json
import os
import time
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import train_test_split

from app.clasificador import ClasificadorLocal, construir_pipeline
from ml.generar_dataset import generar

BASE = Path(__file__).parent
DATA = BASE / "data"
SALIDA = Path(os.getenv("MODEL_DIR", BASE / "artefactos"))
SEED = 42


def _leer_csv(ruta: Path) -> list[dict]:
    with open(ruta, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main() -> dict:
    t0 = time.time()
    dataset = DATA / "dataset.csv"
    if dataset.exists():
        filas = [(r["descripcion"], r["fraccion"]) for r in _leer_csv(dataset)]
    else:
        filas = generar(n_por_clase=140, seed=7)
    X = [f[0] for f in filas]
    y = [f[1] for f in filas]
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, stratify=y, random_state=SEED)

    pipeline = construir_pipeline(SEED)
    pipeline.fit(X_tr, y_tr)

    pred_te = pipeline.predict(X_te)
    metricas: dict = {
        "entrenamiento": {"ejemplos": len(X_tr), "clases": len(set(y)), "seed": SEED},
        "prueba_sintetica": {
            "ejemplos": len(X_te),
            "exactitud": round(accuracy_score(y_te, pred_te), 4),
            "f1_macro": round(f1_score(y_te, pred_te, average="macro"), 4),
        },
    }

    SALIDA.mkdir(parents=True, exist_ok=True)
    ruta_modelo = SALIDA / "modelo.joblib"
    version = time.strftime("%Y.%m.%d")
    joblib.dump({"pipeline": pipeline, "metricas": metricas, "version": version}, ruta_modelo)

    # Evaluación con la lógica completa de escalamiento
    clf = ClasificadorLocal(ruta_modelo)

    reales = _leer_csv(DATA / "casos_reales.csv")
    top1 = top3 = escalados = correctos_auto = auto = 0
    errores = []
    for r in reales:
        res = clf.clasificar(r["descripcion"], top_k=3)
        sug = [s.fraccion for s in res.sugerencias]
        ok1 = sug[0] == r["fraccion"]
        top1 += ok1
        top3 += r["fraccion"] in sug
        if res.escalar_a_glosador:
            escalados += 1
        else:
            auto += 1
            correctos_auto += ok1
        if not ok1:
            errores.append({"descripcion": r["descripcion"], "esperada": r["fraccion"],
                            "sugerida": sug[0], "confianza": round(res.principal.confianza, 3),
                            "escalada": res.escalar_a_glosador})
    n = len(reales)
    metricas["casos_reales"] = {
        "ejemplos": n,
        "exactitud_top1": round(top1 / n, 4),
        "exactitud_top3": round(top3 / n, 4),
        "tasa_escalamiento": round(escalados / n, 4),
        "precision_no_escaladas": round(correctos_auto / auto, 4) if auto else None,
        "errores_top1": errores,
    }

    fuera = _leer_csv(DATA / "fuera_de_catalogo.csv")
    esc_fuera = [clf.clasificar(r["descripcion"]).escalar_a_glosador for r in fuera]
    metricas["fuera_de_catalogo"] = {
        "ejemplos": len(fuera),
        "tasa_escalamiento": round(sum(esc_fuera) / len(fuera), 4),
        "no_escalados": [r["descripcion"] for r, e in zip(fuera, esc_fuera) if not e],
    }
    metricas["reporte_por_clase_prueba_sintetica"] = classification_report(
        y_te, pred_te, output_dict=True, zero_division=0)
    metricas["duracion_entrenamiento_s"] = round(time.time() - t0, 2)

    joblib.dump({"pipeline": pipeline, "metricas": {k: v for k, v in metricas.items()
                                                     if k != "reporte_por_clase_prueba_sintetica"},
                 "version": version}, ruta_modelo)
    with open(SALIDA / "metricas.json", "w", encoding="utf-8") as f:
        json.dump(metricas, f, ensure_ascii=False, indent=2)

    print(json.dumps({k: v for k, v in metricas.items()
                      if k not in ("reporte_por_clase_prueba_sintetica",)},
                     ensure_ascii=False, indent=2))
    return metricas


if __name__ == "__main__":
    main()
