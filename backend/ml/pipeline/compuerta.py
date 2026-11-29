"""Etapa 4 · Compuerta de calidad (quality gate).

Si un criterio falla, el pipeline termina con código de salida 1: el modelo no se registra, la
imagen Docker no se construye (el Dockerfile ejecuta esta misma compuerta) y no puede promoverse.
Los umbrales viven en ml/params.yaml y cualquier cambio pasa por revisión en un pull request.
"""
from __future__ import annotations

from .config import REPORTES, cargar_params, escribir_json
from .registro import cargar as cargar_registro
from .registro import entrada_produccion


def _c(res: list[dict], id_: str, criterio: str, valor, umbral, ok: bool, nota: str = "") -> None:
    res.append({"id": id_, "criterio": criterio, "valor": valor, "umbral": umbral, "ok": bool(ok), "nota": nota})


def evaluar_compuerta(metricas: dict, params: dict | None = None, produccion: dict | None = None) -> dict:
    g = (params or cargar_params())["compuerta"]
    c, v = metricas["casos_reales"], metricas["validacion"]
    res: list[dict] = []

    _c(res, "G01", "Exactitud top-1 (prueba, 80 casos)", c["exactitud_top1"], f"≥ {g['top1_min']}", c["exactitud_top1"] >= g["top1_min"])
    _c(res, "G02", "Exactitud top-3 (prueba)", c["exactitud_top3"], f"≥ {g['top3_min']}", c["exactitud_top3"] >= g["top3_min"])
    pnp = c["precision_no_escaladas"]
    _c(res, "G03", "Precisión de sugerencias no escaladas (R1)", pnp, f"≥ {g['precision_no_escaladas_min']}",
       pnp is None or pnp >= g["precision_no_escaladas_min"], "sin partidas no escaladas" if pnp is None else "")
    _c(res, "G04", "Errores silenciosos en prueba", c["errores_silenciosos"], f"≤ {g['errores_silenciosos_max']}",
       c["errores_silenciosos"] <= g["errores_silenciosos_max"])
    _c(res, "G05", "Errores silenciosos en validación", v["errores_silenciosos"], f"≤ {g['errores_silenciosos_max']}",
       v["errores_silenciosos"] <= g["errores_silenciosos_max"])
    _c(res, "G06", "Fuera de catálogo escalado (prueba)", metricas["fuera_de_catalogo"]["tasa_escalamiento"],
       f"≥ {g['fuera_catalogo_escalado_min']}", metricas["fuera_de_catalogo"]["tasa_escalamiento"] >= g["fuera_catalogo_escalado_min"])
    _c(res, "G07", "Fuera de catálogo escalado (validación)", metricas["fuera_de_catalogo_validacion"]["tasa_escalamiento"],
       f"≥ {g['fuera_catalogo_escalado_min']}",
       metricas["fuera_de_catalogo_validacion"]["tasa_escalamiento"] >= g["fuera_catalogo_escalado_min"])
    sens = [x for x in (c["escalamiento_sensibles"], v["escalamiento_sensibles"]) if x is not None]
    _c(res, "G08", "Sectores sensibles siempre escalados", min(sens) if sens else None, "= 1.0", all(x >= 1.0 for x in sens))
    _c(res, "G09", "Latencia p95 por partida (ms)", metricas["latencia_ms"]["p95"], f"≤ {g['latencia_p95_ms_max']}",
       metricas["latencia_ms"]["p95"] <= g["latencia_p95_ms_max"])
    _c(res, "G10", "Tamaño del modelo (MB)", metricas["tamano_modelo_mb"], f"≤ {g['tamano_modelo_mb_max']}",
       metricas["tamano_modelo_mb"] <= g["tamano_modelo_mb_max"])

    if produccion:
        pm = produccion["metricas"]
        t1 = pm["casos_reales"]["exactitud_top1"]
        _c(res, "G11", f"Sin regresión de top-1 vs. producción ({produccion['version']})", c["exactitud_top1"],
           f"≥ {round(t1 - g['regresion_top1_tolerancia'], 4)}", c["exactitud_top1"] >= t1 - g["regresion_top1_tolerancia"])
        _c(res, "G12", "Sin más errores silenciosos que producción", c["errores_silenciosos"],
           f"≤ {pm['casos_reales']['errores_silenciosos']}", c["errores_silenciosos"] <= pm["casos_reales"]["errores_silenciosos"])
        a_prod = pm["casos_reales"]["automatizacion_no_sensibles"]
        a_nuevo = c["automatizacion_no_sensibles"]
        _c(res, "G13", "Sin pérdida de automatización vs. producción", a_nuevo,
           f"≥ {round(a_prod - g['regresion_automatizacion_tolerancia'], 4)}",
           a_nuevo >= a_prod - g["regresion_automatizacion_tolerancia"])
    return {"aprobada": all(r["ok"] for r in res), "contra_produccion": produccion["version"] if produccion else None,
            "verificaciones": res}


def ejecutar(metricas: dict, contra_produccion: bool = False) -> tuple[int, dict]:
    produccion = entrada_produccion(cargar_registro()) if contra_produccion else None
    informe = evaluar_compuerta(metricas, produccion=produccion)
    escribir_json(REPORTES / "compuerta.json", informe)
    for r in informe["verificaciones"]:
        print(f"  {'PASA ' if r['ok'] else 'FALLA'} {r['id']} {r['criterio']}: {r['valor']} (umbral {r['umbral']})")
    print(f"Compuerta de calidad: {'APROBADA' if informe['aprobada'] else 'RECHAZADA'}"
          + (f" · comparada con producción {informe['contra_produccion']}" if informe["contra_produccion"] else ""))
    return (0 if informe["aprobada"] else 1), informe
