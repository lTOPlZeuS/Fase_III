"""Etapa 3 · Evaluación con la lógica completa de escalamiento.

Conjuntos (ver docs de la Fase III):
  validacion  60 casos redactados a mano · SE USA PARA ELEGIR umbrales e hiperparámetros.
  prueba      80 casos de la Fase II · NO se usa para decidir: es el juicio final y la base de la compuerta.
  fuera de catálogo (validación 20 / prueba 20) · ¿se escalan las mercancías desconocidas?
  prueba sintética · 20 % del sintético (optimista: comparte plantillas con el entrenamiento).
"""
from __future__ import annotations

import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, classification_report, f1_score

from app import catalogo
from app.clasificador import ClasificadorLocal
from app.monitoreo import construir_referencia

from .config import ARCHIVOS_DATOS, ARTEFACTOS, REPORTES, cargar_params, escribir_json
from .entrenamiento import dividir, leer_etiquetado, leer_textos


def evaluar_etiquetado(clf: ClasificadorLocal, filas: list[tuple[str, str]]) -> dict:
    """Métricas sobre un conjunto con etiqueta, incluyendo la política de escalamiento."""
    top1 = top3 = escalados = auto = correctos_auto = silenciosos = 0
    sens_n = sens_esc = nosens_n = nosens_esc = 0
    errores = []
    for desc, esperada in filas:
        r = clf.clasificar(desc, top_k=3)
        sug = [s.fraccion for s in r.sugerencias]
        ok1 = sug[0] == esperada
        top1 += ok1
        top3 += esperada in sug
        esperada_sensible = bool(catalogo.obtener(esperada) and catalogo.obtener(esperada).sensible)
        if esperada_sensible:
            sens_n += 1
            sens_esc += r.escalar_a_glosador
        else:
            nosens_n += 1
            nosens_esc += r.escalar_a_glosador
        if r.escalar_a_glosador:
            escalados += 1
        else:
            auto += 1
            correctos_auto += ok1
            silenciosos += (not ok1)
        if not ok1:
            errores.append({"descripcion": desc, "esperada": esperada, "sugerida": sug[0],
                            "confianza": round(r.principal.confianza, 3), "escalada": r.escalar_a_glosador})
    n = len(filas)
    return {
        "ejemplos": n,
        "exactitud_top1": round(top1 / n, 4),
        "exactitud_top3": round(top3 / n, 4),
        "tasa_escalamiento": round(escalados / n, 4),
        "precision_no_escaladas": round(correctos_auto / auto, 4) if auto else None,
        "errores_silenciosos": int(silenciosos),
        "ejemplos_no_sensibles": nosens_n,
        "escalamiento_no_sensibles": round(nosens_esc / nosens_n, 4) if nosens_n else None,
        "automatizacion_no_sensibles": round(1 - nosens_esc / nosens_n, 4) if nosens_n else None,
        "escalamiento_sensibles": round(sens_esc / sens_n, 4) if sens_n else None,
        "errores_top1": errores,
    }


def evaluar_ood(clf: ClasificadorLocal, textos: list[str]) -> dict:
    esc = [clf.clasificar(t).escalar_a_glosador for t in textos]
    return {"ejemplos": len(textos), "tasa_escalamiento": round(sum(esc) / len(textos), 4),
            "no_escalados": [t for t, e in zip(textos, esc, strict=False) if not e]}


def medir_latencia(clf: ClasificadorLocal, repeticiones: int = 300) -> dict:
    muestras = ["Laptop 14 pulgadas Intel Core i5 16GB", "Válvula solenoide de latón 1/2 pulgada 24VDC",
                "Hex cap screws M10x40 grade 10.9 zinc", "Camiseta de algodón manga corta talla G",
                "Vino tinto Malbec 750ml botella"]
    tiempos = []
    for i in range(repeticiones):
        t0 = time.perf_counter()
        clf.clasificar(muestras[i % len(muestras)])
        tiempos.append((time.perf_counter() - t0) * 1000)
    return {"repeticiones": repeticiones, **{f"p{q}": round(float(np.percentile(tiempos, q)), 2) for q in (50, 95, 99)}}


def evaluar(ruta_modelo: Path | None = None, params: dict | None = None) -> dict:
    params = params or cargar_params()
    ruta_modelo = Path(ruta_modelo or ARTEFACTOS / "modelo.joblib")
    artefacto = joblib.load(ruta_modelo)
    clf = ClasificadorLocal(ruta_modelo)

    # Prueba sintética: partición determinista idéntica a la del entrenamiento
    _, X_te, _, y_te = dividir(params)
    pred = clf.pipeline.predict(X_te)
    metricas: dict = {
        "entrenamiento": artefacto.get("metricas", {}).get("entrenamiento", {}),
        "prueba_sintetica": {"ejemplos": len(X_te), "exactitud": round(accuracy_score(y_te, pred), 4),
                             "f1_macro": round(f1_score(y_te, pred, average="macro"), 4)},
    }
    val = leer_etiquetado(ARCHIVOS_DATOS["validacion"])
    prueba = leer_etiquetado(ARCHIVOS_DATOS["prueba"])
    metricas["validacion"] = evaluar_etiquetado(clf, val)
    metricas["casos_reales"] = evaluar_etiquetado(clf, prueba)          # nombre histórico de la Fase II
    metricas["fuera_de_catalogo_validacion"] = evaluar_ood(clf, leer_textos(ARCHIVOS_DATOS["fuera_catalogo_validacion"]))
    metricas["fuera_de_catalogo"] = evaluar_ood(clf, leer_textos(ARCHIVOS_DATOS["fuera_catalogo_prueba"]))
    metricas["latencia_ms"] = medir_latencia(clf)
    metricas["tamano_modelo_mb"] = round(ruta_modelo.stat().st_size / 1e6, 2)
    metricas["politica_escalamiento"] = {"umbral_confianza": clf.umbral_confianza,
                                         "margen_minimo": clf.margen_minimo,
                                         "cobertura_minima": clf.cobertura_minima}

    # Distribución de referencia para monitorear deriva: casos redactados a mano (validación + prueba)
    conf, cob, esc, fr = [], [], [], []
    for desc, _ in val + prueba:
        r = clf.clasificar(desc)
        conf.append(r.principal.confianza)
        cob.append(r.cobertura_vocabulario)
        esc.append(r.escalar_a_glosador)
        fr.append(r.principal.fraccion)
    referencia = construir_referencia(conf, cob, esc, fr, params["deriva"])

    informe_clases = classification_report(y_te, pred, output_dict=True, zero_division=0)
    # El artefacto lleva las métricas (sin el reporte por clase) y la referencia de deriva
    artefacto["metricas"] = dict(metricas)
    artefacto["referencia_deriva"] = referencia
    joblib.dump(artefacto, ruta_modelo)

    completo = dict(metricas, reporte_por_clase_prueba_sintetica=informe_clases)
    escribir_json(ruta_modelo.parent / "metricas.json", completo)          # compatibilidad con la Fase II
    escribir_json(REPORTES / "metricas.json", completo)
    escribir_json(REPORTES / "referencia_deriva.json", referencia)

    v, c = metricas["validacion"], metricas["casos_reales"]
    print(f"Validación (60): top-1 {v['exactitud_top1']:.1%} · automatización no sensibles "
          f"{v['automatizacion_no_sensibles']:.1%} · errores silenciosos {v['errores_silenciosos']}")
    print(f"Prueba (80):     top-1 {c['exactitud_top1']:.1%} · top-3 {c['exactitud_top3']:.1%} · precisión no escaladas "
          f"{c['precision_no_escaladas']:.1%} · errores silenciosos {c['errores_silenciosos']}")
    print(f"Fuera de catálogo: validación {metricas['fuera_de_catalogo_validacion']['tasa_escalamiento']:.0%} · "
          f"prueba {metricas['fuera_de_catalogo']['tasa_escalamiento']:.0%} · latencia p95 {metricas['latencia_ms']['p95']} ms")
    return completo
