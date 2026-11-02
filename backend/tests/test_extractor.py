"""Pruebas del extractor de facturas (texto y PDF)."""
import io

from pypdf import PdfWriter

from app.extractor import a_numero, extraer_factura, texto_de_pdf
from tests.conftest import SAMPLES


def test_extrae_factura_en_ingles(texto_factura_1):
    d = extraer_factura(texto_factura_1)
    assert d["numero_factura"] == "INV-2026-0418"
    assert d["pais_origen"] == "TW"
    assert d["incoterm"] == "FOB"
    assert d["moneda"] == "USD"
    assert d["peso_bruto_kg"] == 182.40 and d["peso_neto_kg"] == 160.0
    assert d["total"] == 31_480.00
    assert len(d["partidas"]) == 3
    p = d["partidas"][0]
    assert p["cantidad"] == 60 and p["unidad"] == "PIEZA" and p["importe"] == 27_300.00
    assert d["calidad_extraccion"]["advertencias"] == []


def test_extrae_factura_en_espanol_con_pais_por_nombre(texto_factura_2):
    d = extraer_factura(texto_factura_2)
    assert d["numero_factura"] == "VN-88213"
    assert d["pais_origen"] == "VN"
    assert d["incoterm"] == "CIF"
    assert d["partidas"][1]["unidad"] == "PAR"


def test_pdf_con_texto():
    texto = texto_de_pdf((SAMPLES / "factura_01_electronica.pdf").read_bytes())
    d = extraer_factura(texto)
    assert d["numero_factura"] == "INV-2026-0418" and len(d["partidas"]) == 3


def test_pdf_sin_texto_regresa_vacio():
    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    assert texto_de_pdf(buf.getvalue()).strip() == ""


def test_factura_incompleta_genera_advertencias():
    d = extraer_factura("Documento sin formato\nlinea suelta sin datos")
    assert d["partidas"] == []
    adv = d["calidad_extraccion"]["advertencias"]
    assert any("numero_factura" in a for a in adv)
    assert any("partidas" in a for a in adv)


def test_separadores_alternativos():
    texto = ("Invoice No: X1\nTotal: 30\n"
             "1\tValve brass 1/2\t10\tPCS\t2.00\t20.00\n"
             "2  Hex bolt M8  5  KG  2.00  10.00\n")
    d = extraer_factura(texto)
    assert [p["importe"] for p in d["partidas"]] == [20.0, 10.0]
    assert d["partidas"][1]["unidad"] == "KILO"


def test_lineas_con_numeros_invalidos_se_ignoran():
    d = extraer_factura("1 | Laptop | diez | PCS | abc | xyz\n")
    assert d["partidas"] == []


def test_a_numero():
    assert a_numero("1,234.50") == 1234.5
    assert a_numero("USD 12.00") == 12.0
    assert a_numero("125.5 kg") == 125.5
    assert a_numero("sin numero") is None
    assert a_numero(None) is None
    assert a_numero(7) == 7.0
