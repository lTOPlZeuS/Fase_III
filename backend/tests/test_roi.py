"""El modelo financiero en código debe reproducir los valores calculados por Excel en la Fase I."""
import pytest
from pydantic import ValidationError

from app import roi

# Valores calculados por Excel (hoja Escenarios, fila 19-22) en Modelo_ROI_PedimentoSeguro.xlsx
EXCEL = {
    "pesimista": {"roi": -0.142443729903537, "vpn": -638796.373906706, "tir": -0.144337538187371, "meses": None},
    "base": {"roi": 1.2296463022508, "vpn": 2171238.88483965, "tir": 1.00680868002899, "meses": 13.5816316560821},
    "optimista": {"roi": 2.01469855305466, "vpn": 3750825.93841108, "tir": 1.68839930767663, "meses": 7.74388394499261},
}

SENSIBILIDAD_EXCEL = [
    [-1, -0.620784565916399, -0.367974276527331, 0.0112411575562701, 0.264051446945338, 0.643266881028939],
    [-0.758601286173633, -0.379385852090032, -0.126575562700965, 0.252639871382637, 0.505450160771704, 0.884665594855306],
    [-0.517202572347267, -0.137987138263666, 0.114823151125402, 0.494038585209003, 0.746848874598071, 1.12606430868167],
    [-0.2758038585209, 0.103411575562701, 0.356221864951769, 0.73543729903537, 0.988247588424437, 1.36746302250804],
    [-0.0344051446945338, 0.344810289389068, 0.597620578778135, 0.976836012861736, 1.2296463022508, 1.60886173633441],
    [0.206993569131833, 0.586209003215434, 0.839019292604502, 1.2182347266881, 1.47104501607717, 1.85026045016077],
]


@pytest.mark.parametrize("nombre", ["pesimista", "base", "optimista"])
def test_escenarios_igual_a_excel(nombre):
    ind = roi.escenario(nombre)["indicadores"]
    esperado = EXCEL[nombre]
    assert ind["roi_3_anios"] == pytest.approx(esperado["roi"], abs=1e-9)
    assert ind["vpn"] == pytest.approx(esperado["vpn"], abs=0.01)
    assert ind["tir"] == pytest.approx(esperado["tir"], abs=1e-6)
    if esperado["meses"] is None:
        assert ind["recuperacion_meses"] is None
    else:
        assert ind["recuperacion_meses"] == pytest.approx(esperado["meses"], abs=1e-6)


def test_flujo_base_igual_al_business_case():
    r = roi.calcular(roi.Supuestos())
    assert r["beneficio_anual_estable"]["total"] == 2_133_600
    assert r["flujo"]["flujo_neto"] == [-1_000_000, 784_160, 1_637_600, 1_637_600]
    assert r["flujo"]["flujo_acumulado"][-1] == 3_059_360


def test_sensibilidad_igual_a_excel():
    tabla = roi.sensibilidad()["roi"]
    for fila_py, fila_xl in zip(tabla, SENSIBILIDAD_EXCEL, strict=False):
        for a, b in zip(fila_py, fila_xl, strict=False):
            assert a == pytest.approx(b, abs=1e-6)


def test_punto_de_equilibrio_errores_40():
    """Business case: sin ahorro de tiempo, basta reducir errores ~40 % para no perder."""
    s = roi.Supuestos(reduccion_tiempo=0, reduccion_errores=0.40)
    assert roi.calcular(s)["indicadores"]["roi_3_anios"] > 0
    s = roi.Supuestos(reduccion_tiempo=0, reduccion_errores=0.38)
    assert roi.calcular(s)["indicadores"]["roi_3_anios"] < 0


def test_caso_extremo_sin_beneficio():
    s = roi.Supuestos(reduccion_tiempo=0, reduccion_errores=0)
    ind = roi.calcular(s)["indicadores"]
    assert ind["roi_3_anios"] == -1
    assert ind["tir"] is None            # sin cambio de signo no hay TIR (Excel: "n/a")
    assert ind["recuperacion_meses"] is None


def test_caso_extremo_sin_costos():
    s = roi.Supuestos(inversion_inicial=0, costos_recurrentes=0)
    ind = roi.calcular(s)["indicadores"]
    assert ind["roi_3_anios"] is None and ind["beneficio_costo"] is None


@pytest.mark.parametrize("campo,valor", [
    ("tasa_rectificacion", 1.5), ("reduccion_tiempo", -0.1), ("pedimentos_anuales", 0),
    ("tasa_descuento", 2), ("campo_inexistente", 1),
])
def test_supuestos_invalidos(campo, valor):
    with pytest.raises(ValidationError):
        roi.Supuestos(**{campo: valor})


def test_tir_y_vpn_basicos():
    assert roi.vpn(0.1, [-100, 110]) == pytest.approx(0)
    assert roi.tir([-100, 110]) == pytest.approx(0.10, abs=1e-8)
