"""Extracción estructurada de datos de una factura comercial.

El prototipo usa un extractor determinista basado en etiquetas (español/inglés)
y en una tabla de partidas separada por '|' , tabuladores o dos o más espacios.
Acepta texto plano o PDF con capa de texto. En producción este paso lo haría un
modelo multimodal (paso 2 del flujo del business case); la salida tiene el
mismo formato para que el resto del sistema no cambie.
"""
from __future__ import annotations

import io
import re
from typing import Any

from pypdf import PdfReader

# Etiquetas aceptadas por campo (se comparan sin acentos y en minúsculas)
ETIQUETAS: dict[str, list[str]] = {
    "numero_factura": ["invoice no", "invoice number", "invoice #", "factura no", "no. de factura",
                       "numero de factura", "factura"],
    "fecha": ["date", "fecha", "invoice date", "fecha de factura"],
    "proveedor": ["seller", "supplier", "shipper", "vendedor", "proveedor", "exporter", "exportador"],
    "comprador": ["buyer", "consignee", "comprador", "importador", "importer", "sold to"],
    "pais_origen": ["country of origin", "origin", "pais de origen", "origen"],
    "incoterm": ["incoterm", "incoterms", "terms of delivery", "termino de venta"],
    "moneda": ["currency", "moneda", "divisa"],
    "peso_bruto_kg": ["gross weight", "peso bruto"],
    "peso_neto_kg": ["net weight", "peso neto"],
    "total": ["total amount", "invoice total", "total", "importe total", "valor total"],
}

PAISES = {
    "china": "CN", "estados unidos": "US", "usa": "US", "united states": "US", "mexico": "MX",
    "japon": "JP", "japan": "JP", "corea": "KR", "korea": "KR", "alemania": "DE", "germany": "DE",
    "taiwan": "TW", "vietnam": "VN", "india": "IN", "canada": "CA", "espana": "ES", "spain": "ES",
    "italia": "IT", "italy": "IT", "francia": "FR", "france": "FR", "chile": "CL", "argentina": "AR",
}

UNIDADES = {
    "pcs": "PIEZA", "pc": "PIEZA", "pz": "PIEZA", "pza": "PIEZA", "pzas": "PIEZA", "pieza": "PIEZA",
    "piezas": "PIEZA", "ea": "PIEZA", "each": "PIEZA", "unit": "PIEZA", "units": "PIEZA",
    "kg": "KILO", "kgs": "KILO", "kilo": "KILO", "kilos": "KILO",
    "pair": "PAR", "pairs": "PAR", "par": "PAR", "pares": "PAR", "pr": "PAR",
    "l": "LITRO", "lt": "LITRO", "lts": "LITRO", "litro": "LITRO", "litros": "LITRO",
    "set": "JUEGO", "sets": "JUEGO", "juego": "JUEGO", "m": "METRO", "mts": "METRO",
}

_SEP_TABLA = re.compile(r"\s*\|\s*|\t+|\s{2,}")
_NUM = re.compile(r"-?\d[\d,]*\.?\d*")


def _sin_acentos(s: str) -> str:
    tabla = str.maketrans("áéíóúÁÉÍÓÚñÑ", "aeiouAEIOUnN")
    return s.translate(tabla)


def a_numero(valor: Any) -> float | None:
    """Convierte '1,234.50', 'USD 12.00' o '125.5 kg' a float. Regresa None si no hay número."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    m = _NUM.search(str(valor))
    if not m:
        return None
    try:
        return float(m.group().replace(",", ""))
    except ValueError:
        return None


def texto_de_pdf(contenido: bytes, max_paginas: int = 20) -> str:
    lector = PdfReader(io.BytesIO(contenido))
    paginas = lector.pages[:max_paginas]
    return "\n".join((p.extract_text() or "") for p in paginas)


def _buscar_campo(lineas: list[str], etiquetas: list[str]) -> str | None:
    # Se prueban las etiquetas más largas primero para evitar que "total" gane a "total amount"
    for etiqueta in sorted(etiquetas, key=len, reverse=True):
        patron = re.compile(rf"^\s*{re.escape(etiqueta)}\s*[:#\-]\s*(.+)$", re.IGNORECASE)
        for linea in lineas:
            m = patron.match(_sin_acentos(linea))
            if m:
                # Recupera el valor del texto original (con acentos)
                inicio = len(linea) - len(m.group(1))
                return linea[inicio:].strip()
    return None


def _normalizar_pais(valor: str | None) -> str | None:
    if not valor:
        return None
    v = _sin_acentos(valor).strip().lower()
    if re.fullmatch(r"[a-z]{2}", v):
        return v.upper()
    for nombre, iso in PAISES.items():
        if nombre in v:
            return iso
    return valor.strip().upper()[:30]


def _parsear_partidas(lineas: list[str]) -> list[dict]:
    partidas = []
    for linea in lineas:
        celdas = [c for c in _SEP_TABLA.split(linea.strip()) if c != ""]
        if len(celdas) < 5:
            continue
        # Formato esperado: [#] descripción | cantidad | unidad | precio unitario | importe
        if not re.fullmatch(r"\d{1,4}", celdas[0]):
            celdas = ["0", *celdas]
        if len(celdas) < 6:
            continue
        sec, desc, cant, unidad, precio, importe = celdas[:6]
        cantidad, p_unit, imp = a_numero(cant), a_numero(precio), a_numero(importe)
        if cantidad is None or p_unit is None or imp is None:
            continue
        partidas.append({
            "secuencia": int(sec) if int(sec) > 0 else len(partidas) + 1,
            "descripcion": desc.strip(),
            "cantidad": cantidad,
            "unidad": UNIDADES.get(unidad.strip().lower().rstrip("."), unidad.strip().upper()),
            "precio_unitario": p_unit,
            "importe": imp,
        })
    return partidas


def extraer_factura(texto: str) -> dict:
    """Regresa un diccionario con los campos de la factura y advertencias de extracción."""
    lineas = [ln for ln in str(texto).splitlines() if ln.strip()]
    datos: dict[str, Any] = {}
    for campo, etiquetas in ETIQUETAS.items():
        datos[campo] = _buscar_campo(lineas, etiquetas)

    datos["pais_origen"] = _normalizar_pais(datos["pais_origen"])
    if datos["incoterm"]:
        m = re.search(r"\b([A-Z]{3})\b", datos["incoterm"].upper())
        datos["incoterm"] = m.group(1) if m else datos["incoterm"].upper()
    if datos["moneda"]:
        m = re.search(r"\b([A-Z]{3})\b", datos["moneda"].upper())
        datos["moneda"] = m.group(1) if m else datos["moneda"].upper()
    for campo in ("peso_bruto_kg", "peso_neto_kg", "total"):
        datos[campo] = a_numero(datos[campo])

    datos["partidas"] = _parsear_partidas(lineas)

    obligatorios = ["numero_factura", "proveedor", "pais_origen", "incoterm", "moneda", "total"]
    faltantes = [c for c in obligatorios if datos.get(c) in (None, "")]
    advertencias = [f"No se encontró el campo '{c}' en la factura" for c in faltantes]
    if not datos["partidas"]:
        advertencias.append("No se detectaron partidas en la factura")
    datos["calidad_extraccion"] = {
        "campos_encontrados": len(obligatorios) - len(faltantes),
        "campos_obligatorios": len(obligatorios),
        "partidas_detectadas": len(datos["partidas"]),
        "advertencias": advertencias,
    }
    return datos
