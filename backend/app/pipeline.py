"""Orquesta el flujo de prevalidación: extracción → clasificación → validación → auditoría."""
from __future__ import annotations

import hashlib
import time

from .auditoria import Auditoria
from .clasificador import ClasificadorBase
from .extractor import extraer_factura
from .validador import estado_global, validar


def prevalidar(clasificador: ClasificadorBase, auditoria: Auditoria, pedimento: dict,
               texto_factura: str | None = None, factura: dict | None = None) -> dict:
    t0 = time.perf_counter()
    if texto_factura:
        factura = extraer_factura(texto_factura)
        hash_doc = hashlib.sha256(texto_factura.encode("utf-8")).hexdigest()
    else:
        hash_doc = hashlib.sha256(repr(sorted(factura.items())).encode("utf-8")).hexdigest()

    clasificaciones: dict[int, dict] = {}
    for p in factura.get("partidas", []):
        clasificaciones[p["secuencia"]] = clasificador.clasificar(p["descripcion"]).to_dict()

    # Las sugerencias se emparejan con las partidas del pedimento por posición
    sug_por_sec_ped: dict[int, dict] = {}
    for i, pp in enumerate(pedimento.get("partidas", [])):
        partidas_f = factura.get("partidas", [])
        if i < len(partidas_f):
            sug_por_sec_ped[int(pp.get("secuencia") or i + 1)] = clasificaciones[partidas_f[i]["secuencia"]]

    hallazgos = validar(factura, pedimento, sug_por_sec_ped)
    escalamientos = sum(1 for c in clasificaciones.values() if c["escalar_a_glosador"])
    estado = estado_global(hallazgos, escalamientos)

    resumen = {
        "errores": sum(h["severidad"] == "error" for h in hallazgos),
        "advertencias": sum(h["severidad"] == "advertencia" for h in hallazgos),
        "partidas": len(factura.get("partidas", [])),
        "partidas_escaladas": escalamientos,
    }
    resultado = {
        "estado": estado,
        "modelo": clasificador.identidad(),   # linaje: qué modelo produjo estas sugerencias
        "resumen": resumen,
        "factura_extraida": factura,
        "clasificaciones": [{"secuencia": s, **c} for s, c in clasificaciones.items()],
        "hallazgos": hallazgos,
        "nota": "La IA no transmite ni firma. El analista valida cada sugerencia y el agente aduanal firma.",
    }
    pid = auditoria.registrar_prevalidacion(factura.get("numero_factura"), hash_doc, estado, resultado)
    resultado["prevalidacion_id"] = pid
    resultado["duracion_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return resultado
