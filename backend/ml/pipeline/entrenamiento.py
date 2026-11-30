"""Etapa 2 · Entrenamiento reproducible.

El modelo es una función pura de (código, datos, parámetros): misma entrada, mismo modelo. Para que
se pueda auditar, el artefacto guarda su LINAJE (huellas SHA-256 de los datos y de los parámetros,
commit de Git y versiones de las bibliotecas) y su política de escalamiento.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.model_selection import train_test_split

from app.clasificador import construir_pipeline

from . import registro
from .config import ARCHIVOS_DATOS, ARTEFACTOS, arbol_limpio, cargar_params, commit_git, entorno, huellas_datos, sha256_json


def leer_etiquetado(ruta: Path) -> list[tuple[str, str]]:
    with open(ruta, encoding="utf-8", newline="") as f:
        return [(r["descripcion"], r["fraccion"]) for r in csv.DictReader(f)]


def leer_textos(ruta: Path) -> list[str]:
    with open(ruta, encoding="utf-8", newline="") as f:
        return [r["descripcion"] for r in csv.DictReader(f)]


def dividir(params: dict):
    """Partición estratificada y determinista del sintético (la misma en entrenar y evaluar)."""
    filas = leer_etiquetado(ARCHIVOS_DATOS["entrenamiento"])
    X = [f[0] for f in filas]
    y = [f[1] for f in filas]
    return train_test_split(X, y, test_size=params["datos"]["prueba_fraccion"], stratify=y,
                            random_state=params["semilla"])


def huella_modelo(params: dict, huellas: dict[str, str]) -> str:
    """Identidad del modelo: datos de entrenamiento + hiperparámetros + política + versiones.

    No incluye los conjuntos de evaluación ni los umbrales de la compuerta: cambiarlos no cambia
    el modelo, solo cómo se juzga."""
    return sha256_json({
        "entrenamiento_sha256": huellas["entrenamiento"],
        "semilla": params["semilla"], "prueba_fraccion": params["datos"]["prueba_fraccion"],
        "modelo": params["modelo"], "escalamiento": params["escalamiento"],
        "scikit_learn": entorno()["scikit_learn"],
    })


def huella_pesos(pipeline) -> str:
    """SHA-256 de lo aprendido (coeficientes, intercepto, clases, IDF y vocabularios).

    El archivo .joblib incluye marcas de tiempo y métricas de latencia, por lo que su hash cambia en
    cada corrida; los pesos, en cambio, deben ser idénticos si datos, parámetros y semilla lo son."""
    lr = pipeline.named_steps["modelo"]
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(lr.coef_).tobytes())
    h.update(np.ascontiguousarray(lr.intercept_).tobytes())
    h.update("|".join(map(str, lr.classes_)).encode("utf-8"))
    for nombre, vec in pipeline.named_steps["features"].transformer_list:
        h.update(nombre.encode("utf-8"))
        h.update(np.ascontiguousarray(vec.idf_).tobytes())
        h.update(json.dumps(sorted((k, int(v)) for k, v in vec.vocabulary_.items()), ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def entrenar(params: dict | None = None, salida: Path | None = None) -> dict:
    t0 = time.time()
    params = params or cargar_params()
    m = params["modelo"]
    X_tr, X_te, y_tr, y_te = dividir(params)

    pipeline = construir_pipeline(params["semilla"], c=m["C"], palabras_ngram=tuple(m["palabras_ngram"]),
                                  caracteres_ngram=tuple(m["caracteres_ngram"]),
                                  caracteres_min_df=m["caracteres_min_df"], max_iter=m["max_iter"])
    pipeline.fit(X_tr, y_tr)

    huellas = huellas_datos()
    huella = huella_modelo(params, huellas)
    ahora = datetime.now(UTC)
    version = registro.version_registrada(huella) or f"{ahora:%Y.%m.%d}-{huella[:8]}"
    linaje = {
        "huella": huella,
        "pesos_sha256": huella_pesos(pipeline),
        "git_commit": commit_git(),
        "git_arbol_limpio": arbol_limpio(),
        "datos_sha256": huellas,
        "params_sha256": sha256_json({k: params[k] for k in ("semilla", "datos", "modelo", "escalamiento")}),
        "entorno": entorno(),
        "entrenado_en": ahora.isoformat(timespec="seconds"),
    }
    destino = (salida or ARTEFACTOS) / "modelo.joblib"
    destino.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({
        "pipeline": pipeline, "version": version, "linaje": linaje, "escalamiento": params["escalamiento"],
        "metricas": {"entrenamiento": {"ejemplos": len(X_tr), "clases": len(set(y_tr)), "seed": params["semilla"]}},
    }, destino)
    resumen = {"ruta": str(destino), "version": version, "huella": huella, "ejemplos": len(X_tr),
               "clases": len(set(y_tr)), "duracion_s": round(time.time() - t0, 2)}
    print(f"Modelo {version} entrenado con {len(X_tr)} ejemplos y {len(set(y_tr))} clases en {resumen['duracion_s']} s")
    return resumen
