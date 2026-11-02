"""Pruebas funcionales y de casos extremos del modelo de sugerencia de fracción."""
import json
import time
from pathlib import Path

import pytest

ARTEFACTOS = Path(__file__).resolve().parent.parent / "ml" / "artefactos"


@pytest.mark.parametrize("descripcion,esperada", [
    ("Laptop 15.6 pulgadas Ryzen 7 16GB", "8471.30.01"),
    ("Smartphone 5G 128GB dual SIM", "8517.13.01"),
    ("Pastillas de freno delanteras cerámicas", "8708.30.99"),
    ("Tornillo hexagonal acero galvanizado M8", "7318.15.99"),
    ("Cajas de carton corrugado doble pared", "4819.10.01"),
    ("Válvula de bola de latón 1/2 pulgada", "8481.80.99"),
])
def test_clasifica_casos_tipicos(clf, descripcion, esperada):
    r = clf.clasificar(descripcion)
    assert r.principal.fraccion == esperada
    assert r.principal.confianza >= 0.6


def test_robusto_a_mayusculas_y_sin_acentos(clf):
    a = clf.clasificar("válvula solenoide de latón 24VDC").principal.fraccion
    b = clf.clasificar("VALVULA SOLENOIDE DE LATON 24VDC").principal.fraccion
    assert a == b == "8481.80.99"


def test_robusto_a_errores_de_captura(clf):
    assert clf.clasificar("lapto 14 pulgadas core i5").principal.fraccion == "8471.30.01"


def test_ingles_y_espanol(clf):
    assert clf.clasificar("brake disc front ventilated").principal.fraccion == "8708.30.99"
    assert clf.clasificar("disco de freno delantero ventilado").principal.fraccion == "8708.30.99"


def test_top_k_y_probabilidades(clf):
    r = clf.clasificar("cable USB tipo C 1 metro", top_k=5)
    assert len(r.sugerencias) == 5
    confs = [s.confianza for s in r.sugerencias]
    assert confs == sorted(confs, reverse=True)
    assert all(0 <= c <= 1 for c in confs)


def test_top_k_se_acota(clf):
    assert len(clf.clasificar("laptop", top_k=99).sugerencias) == 5
    assert len(clf.clasificar("laptop", top_k=0).sugerencias) == 1


def test_sector_sensible_siempre_escala(clf):
    r = clf.clasificar("Playera de algodón 100% manga corta")
    assert r.principal.fraccion == "6109.10.01"
    assert r.sensible and r.escalar_a_glosador
    assert any("sensible" in m for m in r.motivos_escalamiento)
    assert "NOM-004-SE-2021" in r.rrna


@pytest.mark.parametrize("descripcion", [
    "Plátanos frescos variedad Cavendish", "Tequila 100% agave 750 ml",
    "qwerty asdfgh zxcvb", "木制椅子 餐厅用", "Servicios de consultoría",
])
def test_fuera_de_catalogo_se_escala(clf, descripcion):
    r = clf.clasificar(descripcion)
    assert r.escalar_a_glosador, f"Debió escalarse: {descripcion} -> {r.principal.fraccion} {r.principal.confianza}"


def test_texto_muy_largo(clf):
    r = clf.clasificar("laptop core i7 16GB " * 100)
    assert r.principal.fraccion == "8471.30.01"


def test_justificacion_sin_palabras_vacias(clf):
    r = clf.clasificar("Botas de piel para caballero")
    assert r.terminos_clave and "de" not in r.terminos_clave and "para" not in r.terminos_clave


def test_determinista(clf):
    a = clf.clasificar("ventilador axial 120mm 12V").to_dict()
    b = clf.clasificar("ventilador axial 120mm 12V").to_dict()
    assert a == b


def test_latencia(clf):
    t0 = time.perf_counter()
    for _ in range(200):
        clf.clasificar("Interruptor de palanca 250VAC 10A")
    promedio_ms = (time.perf_counter() - t0) / 200 * 1000
    assert promedio_ms < 50, f"Latencia promedio {promedio_ms:.1f} ms"


def test_metricas_minimas_del_modelo():
    """Criterios de aceptación del modelo (ver documento de validación)."""
    m = json.loads((ARTEFACTOS / "metricas.json").read_text(encoding="utf-8"))
    assert m["casos_reales"]["exactitud_top1"] >= 0.90
    assert m["casos_reales"]["exactitud_top3"] >= 0.97
    assert m["casos_reales"]["precision_no_escaladas"] >= 0.97
    assert m["fuera_de_catalogo"]["tasa_escalamiento"] >= 0.90
    # Todo error top-1 en casos reales debe haber sido escalado a revisión humana
    assert all(e["escalada"] for e in m["casos_reales"]["errores_top1"])
