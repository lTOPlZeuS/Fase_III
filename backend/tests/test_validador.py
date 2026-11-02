"""Pruebas del motor de reglas de validación cruzada."""
import copy

from app.extractor import extraer_factura
from app.validador import estado_global, validar


def _reglas(hallazgos, severidad=None):
    return {h["regla"] for h in hallazgos if severidad is None or h["severidad"] == severidad}


def test_pedimento_correcto_sin_hallazgos(texto_factura_1, pedimento_ok):
    h = validar(extraer_factura(texto_factura_1), pedimento_ok)
    assert h == []
    assert estado_global(h, 0) == "LISTO_PARA_REVISION_FINAL"


def test_pedimento_con_errores_detecta_todo(texto_factura_1, pedimento_errores):
    h = validar(extraer_factura(texto_factura_1), pedimento_errores)
    assert {"R04", "R06", "R07", "R09", "R11", "R12"} <= _reglas(h, "error")
    assert {"R05", "R08"} <= _reglas(h, "advertencia")
    assert estado_global(h, 0) == "CON_DISCREPANCIAS"


def test_aritmetica_de_factura():
    f = extraer_factura("Invoice No: A\nTotal: 999\n1 | Laptop | 2 | PCS | 10.00 | 25.00\n")
    ped = {"incoterm": "FOB", "pais_origen": "CN", "moneda": "USD", "tipo_cambio": 18, "peso_bruto_kg": 1,
           "partidas": [{"secuencia": 1, "fraccion": "8471.30.01", "cantidad": 2, "umt": "PIEZA",
                         "valor_usd": 25, "permisos": ["NOM-019-SCFI-1998"]}]}
    h = validar(f, ped)
    mensajes = " ".join(x["mensaje"] for x in h if x["regla"] == "R02")
    assert "Cantidad × precio" in mensajes and "total de la factura" in mensajes


def test_peso_neto_mayor_que_bruto(texto_factura_1, pedimento_ok):
    f = extraer_factura(texto_factura_1)
    f["peso_neto_kg"] = 500
    assert "R05" in _reglas(validar(f, pedimento_ok), "error")


def test_incoterm_invalido(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["incoterm"] = "XYZ"
    assert "R06" in _reglas(validar(extraer_factura(texto_factura_1), p), "error")


def test_numero_de_partidas_distinto(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["partidas"] = p["partidas"][:2]
    h = validar(extraer_factura(texto_factura_1), p)
    assert "R03" in _reglas(h, "error")


def test_campos_obligatorios_faltantes(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    for c in ("incoterm", "pais_origen", "moneda", "tipo_cambio", "peso_bruto_kg"):
        p[c] = None
    h = validar(extraer_factura(texto_factura_1), p)
    assert sum(1 for x in h if x["regla"] == "R01") == 5


def test_tipo_de_cambio_no_positivo(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["tipo_cambio"] = 0
    assert "R08" in _reglas(validar(extraer_factura(texto_factura_1), p), "error")


def test_fraccion_inexistente_y_valor_negativo(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["partidas"][1]["fraccion"] = "9999.99.99"
    p["partidas"][2]["valor_usd"] = -5
    h = validar(extraer_factura(texto_factura_1), p)
    assert "R10" in _reglas(h, "advertencia")
    assert any(x["regla"] == "R09" and "no positivo" in x["mensaje"] for x in h)


def test_fraccion_sin_puntos_se_normaliza(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["partidas"][0]["fraccion"] = "84713001"
    assert validar(extraer_factura(texto_factura_1), p) == []


def test_sector_sensible_requiere_glosador(texto_factura_2, pedimento_textil):
    h = validar(extraer_factura(texto_factura_2), pedimento_textil)
    assert _reglas(h) == {"R13"}
    assert estado_global(h, 0) == "REQUIERE_GLOSADOR"


def test_discrepancia_con_sugerencia_del_modelo(texto_factura_1, pedimento_ok):
    p = copy.deepcopy(pedimento_ok)
    p["partidas"][1]["fraccion"] = "8504.40.99"
    p["partidas"][1]["permisos"] = ["NOM-001-SCFI-2018"]
    sug = {2: {"fraccion_sugerida": "8536.50.99", "confianza": 0.95, "alternativas": []}}
    h = validar(extraer_factura(texto_factura_1), p, sug)
    assert any(x["regla"] == "R14" and x["severidad"] == "error" for x in h)
    sug = {2: {"fraccion_sugerida": "8536.50.99", "confianza": 0.55, "alternativas": []}}
    h = validar(extraer_factura(texto_factura_1), p, sug)
    assert any(x["regla"] == "R14" and x["severidad"] == "advertencia" for x in h)
