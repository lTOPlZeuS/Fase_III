"""Motor de reglas de validación cruzada factura vs. borrador de pedimento.

Cada regla produce hallazgos con severidad:
  - error:       discrepancia que debe corregirse antes de firmar (se marca en rojo)
  - advertencia: requiere revisión humana (amarillo)
  - info:        dato informativo
"""
from __future__ import annotations

from typing import Any

from . import catalogo

INCOTERMS_2020 = {"EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF"}
TOLERANCIA_VALOR = 0.01      # 1 %
TOLERANCIA_ARITMETICA = 0.005
TOLERANCIA_PESO = 0.02       # 2 %
RANGO_TIPO_CAMBIO_USD = (10.0, 30.0)


def _h(regla: str, severidad: str, mensaje: str, partida: int | None = None,
       campo: str | None = None, esperado: Any = None, encontrado: Any = None) -> dict:
    return {"regla": regla, "severidad": severidad, "mensaje": mensaje, "partida": partida,
            "campo": campo, "esperado": esperado, "encontrado": encontrado}


def _dif_relativa(a: float, b: float) -> float:
    base = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / base


def validar(factura: dict, pedimento: dict, sugerencias: dict[int, dict] | None = None) -> list[dict]:
    """Compara la factura extraída contra el borrador del pedimento.

    `sugerencias` (opcional) mapea secuencia de partida -> resultado del clasificador.
    """
    hallazgos: list[dict] = []
    sugerencias = sugerencias or {}
    p_fact = factura.get("partidas") or []
    p_ped = pedimento.get("partidas") or []

    # R01 · campos obligatorios del pedimento
    for campo in ("incoterm", "pais_origen", "moneda", "tipo_cambio", "peso_bruto_kg"):
        if pedimento.get(campo) in (None, ""):
            hallazgos.append(_h("R01", "error", f"El pedimento no tiene '{campo}'", campo=campo))

    # R02 · aritmética interna de la factura
    for p in p_fact:
        esperado = round(p["cantidad"] * p["precio_unitario"], 2)
        if _dif_relativa(esperado, p["importe"]) > TOLERANCIA_ARITMETICA:
            hallazgos.append(_h("R02", "error", "Cantidad × precio unitario no coincide con el importe",
                                p["secuencia"], "importe", esperado, p["importe"]))
        if p["cantidad"] <= 0 or p["precio_unitario"] <= 0:
            hallazgos.append(_h("R02", "error", "Cantidad o precio no positivos en la factura",
                                p["secuencia"], "cantidad", "> 0", p["cantidad"]))
    suma_fact = round(sum(p["importe"] for p in p_fact), 2)
    total_fact = factura.get("total")
    if total_fact is not None and p_fact and _dif_relativa(suma_fact, total_fact) > TOLERANCIA_ARITMETICA:
        hallazgos.append(_h("R02", "error", "El total de la factura no coincide con la suma de partidas",
                            None, "total", suma_fact, total_fact))

    # R03 · número de partidas
    if p_fact and len(p_fact) != len(p_ped):
        hallazgos.append(_h("R03", "error", "El número de partidas difiere entre factura y pedimento",
                            None, "partidas", len(p_fact), len(p_ped)))

    # R04 · valor total factura vs pedimento
    suma_ped = round(sum(float(p.get("valor_usd") or 0) for p in p_ped), 2)
    if total_fact is not None and p_ped and _dif_relativa(suma_ped, total_fact) > TOLERANCIA_VALOR:
        hallazgos.append(_h("R04", "error", "El valor declarado en el pedimento difiere del valor de la factura",
                            None, "valor_usd", total_fact, suma_ped))

    # R05 · pesos
    pb_f, pn_f, pb_p = factura.get("peso_bruto_kg"), factura.get("peso_neto_kg"), pedimento.get("peso_bruto_kg")
    if pb_f is not None and pn_f is not None and pn_f > pb_f:
        hallazgos.append(_h("R05", "error", "El peso neto es mayor que el peso bruto en la factura",
                            None, "peso_neto_kg", f"≤ {pb_f}", pn_f))
    if pb_f is not None and pb_p not in (None, "") and _dif_relativa(pb_f, float(pb_p)) > TOLERANCIA_PESO:
        hallazgos.append(_h("R05", "advertencia", "El peso bruto del pedimento difiere más de 2 % del de la factura",
                            None, "peso_bruto_kg", pb_f, pb_p))

    # R06 · Incoterm
    inc_p = (pedimento.get("incoterm") or "").upper()
    inc_f = (factura.get("incoterm") or "").upper()
    if inc_p and inc_p not in INCOTERMS_2020:
        hallazgos.append(_h("R06", "error", "Incoterm del pedimento no válido (Incoterms 2020)",
                            None, "incoterm", sorted(INCOTERMS_2020), inc_p))
    if inc_p and inc_f and inc_p != inc_f:
        hallazgos.append(_h("R06", "error", "El Incoterm no coincide con la factura", None, "incoterm", inc_f, inc_p))

    # R07 · país de origen
    po_p = (pedimento.get("pais_origen") or "").upper()
    po_f = (factura.get("pais_origen") or "").upper()
    if po_p and po_f and po_p != po_f:
        hallazgos.append(_h("R07", "error", "El país de origen no coincide con la factura",
                            None, "pais_origen", po_f, po_p))

    # R08 · moneda y tipo de cambio
    mon_p = (pedimento.get("moneda") or "").upper()
    mon_f = (factura.get("moneda") or "").upper()
    if mon_p and mon_f and mon_p != mon_f:
        hallazgos.append(_h("R08", "error", "La moneda no coincide con la factura", None, "moneda", mon_f, mon_p))
    tc = pedimento.get("tipo_cambio")
    if tc not in (None, ""):
        tc = float(tc)
        if tc <= 0:
            hallazgos.append(_h("R08", "error", "Tipo de cambio no positivo", None, "tipo_cambio", "> 0", tc))
        elif mon_p == "USD" and not (RANGO_TIPO_CAMBIO_USD[0] <= tc <= RANGO_TIPO_CAMBIO_USD[1]):
            hallazgos.append(_h("R08", "advertencia", "Tipo de cambio USD/MXN fuera del rango esperado",
                                None, "tipo_cambio", f"{RANGO_TIPO_CAMBIO_USD[0]}–{RANGO_TIPO_CAMBIO_USD[1]}", tc))

    # Reglas por partida (se emparejan por posición)
    for i, pp in enumerate(p_ped):
        sec = int(pp.get("secuencia") or i + 1)
        pf = p_fact[i] if i < len(p_fact) else None
        fr_codigo = catalogo.normalizar_fraccion(pp.get("fraccion") or "")
        fr = catalogo.obtener(fr_codigo)

        # R09 · cantidad y valor por partida
        if pf:
            if pp.get("cantidad") is not None and _dif_relativa(float(pp["cantidad"]), pf["cantidad"]) > 1e-6:
                hallazgos.append(_h("R09", "error", "La cantidad no coincide con la factura",
                                    sec, "cantidad", pf["cantidad"], pp["cantidad"]))
            if pp.get("valor_usd") is not None and _dif_relativa(float(pp["valor_usd"]), pf["importe"]) > TOLERANCIA_VALOR:
                hallazgos.append(_h("R09", "error", "El valor de la partida no coincide con la factura",
                                    sec, "valor_usd", pf["importe"], pp["valor_usd"]))
        if pp.get("valor_usd") is not None and float(pp["valor_usd"]) <= 0:
            hallazgos.append(_h("R09", "error", "Valor de la partida no positivo", sec, "valor_usd", "> 0", pp["valor_usd"]))

        # R10 · fracción existente
        if not fr:
            hallazgos.append(_h("R10", "advertencia", "Fracción no encontrada en el catálogo de la agencia",
                                sec, "fraccion", None, pp.get("fraccion")))
        else:
            # R11 · unidad de medida de tarifa
            umt = (pp.get("umt") or "").upper()
            if umt and umt != fr.umt:
                hallazgos.append(_h("R11", "error", "La unidad de medida de tarifa no corresponde a la fracción",
                                    sec, "umt", fr.umt, umt))
            # R12 · regulaciones no arancelarias
            declarados = {str(x).strip().upper() for x in (pp.get("permisos") or [])}
            for req in fr.rrna:
                if req.upper() not in declarados:
                    hallazgos.append(_h("R12", "error", f"Falta acreditar la regulación no arancelaria: {req}",
                                        sec, "permisos", req, sorted(declarados) or None))
            # R13 · sector sensible
            if fr.sensible:
                hallazgos.append(_h("R13", "advertencia", "Fracción de sector sensible: requiere visto bueno del glosador",
                                    sec, "fraccion", None, fr_codigo))

        # R14 · fracción declarada vs sugerida por el modelo
        sug = sugerencias.get(sec)
        if sug and fr_codigo and sug["fraccion_sugerida"] != fr_codigo:
            alternativas = [a["fraccion"] for a in sug.get("alternativas", [])]
            severidad = "error" if (sug["confianza"] >= 0.80 and fr_codigo not in alternativas) else "advertencia"
            hallazgos.append(_h("R14", severidad,
                                f"La fracción declarada difiere de la sugerida por el modelo "
                                f"({sug['fraccion_sugerida']}, confianza {sug['confianza']:.0%})",
                                sec, "fraccion", sug["fraccion_sugerida"], fr_codigo))
    return hallazgos


def estado_global(hallazgos: list[dict], escalamientos: int) -> str:
    if any(h["severidad"] == "error" for h in hallazgos):
        return "CON_DISCREPANCIAS"
    if escalamientos or any(h["severidad"] == "advertencia" for h in hallazgos):
        return "REQUIERE_GLOSADOR"
    return "LISTO_PARA_REVISION_FINAL"
