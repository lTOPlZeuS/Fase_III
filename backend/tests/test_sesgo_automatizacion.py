"""Riesgo R3: la alerta de sesgo de automatización debe distinguir 'no hubo errores que corregir' de 'no se revisa'."""
import pytest
from scipy.stats import binom

from app.auditoria import Auditoria, cdf_binomial, error_esperado_de_metricas, sesgo_automatizacion
from ml.pipeline import retroalimentacion


@pytest.fixture
def aud(tmp_path):
    return Auditoria(str(tmp_path / "auditoria.db"))


def _decidir(a: Auditoria, usuario: str, aceptadas: int, corregidas: int = 0):
    pid = a.registrar_prevalidacion(f"F-{usuario}", f"h-{usuario}", "CON_DISCREPANCIAS", {})
    for i in range(aceptadas):
        a.registrar_decision(pid, i + 1, "fraccion", "8471.30.01", "aceptar", None, usuario)
    for j in range(corregidas):
        a.registrar_decision(pid, aceptadas + j + 1, "fraccion", "8471.30.01", "corregir", "8517.13.01", usuario)


def _por_usuario(m: dict) -> dict:
    return {u["usuario"]: u for u in m["usuarios"]}


@pytest.mark.parametrize("k, n, p", [(0, 30, 0.03), (0, 84, 0.029), (2, 96, 0.029), (5, 200, 0.03), (0, 200, 0.03), (12, 60, 0.2)])
def test_cdf_binomial_coincide_con_scipy(k, n, p):
    assert cdf_binomial(k, n, p) == pytest.approx(binom.cdf(k, n, p), rel=1e-9, abs=1e-12)


def test_cdf_binomial_casos_borde():
    assert cdf_binomial(10, 10, 0.3) == 1.0 and cdf_binomial(50, 10, 0.3) == 1.0
    assert cdf_binomial(0, 10, 0.0) == 1.0 and cdf_binomial(3, 10, 1.0) == 0.0


def test_sin_error_esperado_se_conserva_la_regla_de_fase_ii(aud):
    _decidir(aud, "ana", aceptadas=30)
    u = _por_usuario(aud.metricas())["ana"]
    assert u["alerta_sesgo_automatizacion"] is True and "p_sin_correcciones" not in u


def test_con_pocas_decisiones_aceptar_todo_no_alerta_porque_es_plausible(aud):
    """30 decisiones y 3 % de error: no ver ninguna corrección ocurre el 40 % de las veces con un revisor diligente."""
    _decidir(aud, "ana", aceptadas=30)
    u = _por_usuario(aud.metricas(error_esperado=0.03))["ana"]
    assert u["tasa_aceptacion"] == 1.0 and u["correcciones_esperadas"] == 0.9
    assert u["p_sin_correcciones"] == pytest.approx(0.4010, abs=1e-3)
    assert u["alerta_sesgo_automatizacion"] is False


def test_con_muchas_decisiones_no_corregir_nunca_si_alerta(aud):
    _decidir(aud, "beto", aceptadas=200)
    u = _por_usuario(aud.metricas(error_esperado=0.03))["beto"]
    assert u["p_sin_correcciones"] < 0.01 and u["alerta_sesgo_automatizacion"] is True


def test_quien_corrige_lo_esperado_no_alerta(aud):
    _decidir(aud, "carla", aceptadas=194, corregidas=6)         # 3 % corregido: justo lo esperado
    u = _por_usuario(aud.metricas(error_esperado=0.03))["carla"]
    assert u["correcciones"] == 6 and u["alerta_sesgo_automatizacion"] is False


def test_respeta_el_minimo_de_decisiones_y_el_umbral(aud):
    _decidir(aud, "dora", aceptadas=10)
    assert _por_usuario(aud.metricas(minimo_decisiones=20, error_esperado=0.001))["dora"]["alerta_sesgo_automatizacion"] is False


def test_endpoint_metricas_publica_el_contexto_estadistico(client, texto_factura_1, pedimento_ok):
    r = client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok}).json()
    client.post("/api/decisiones", json={"prevalidacion_id": r["prevalidacion_id"], "partida": 1, "campo": "fraccion",
                                         "valor_sugerido": "8471.30.01", "decision": "aceptar", "usuario": "ana.test"})
    m = client.get("/api/metricas").json()
    assert 0.01 <= m["error_esperado"] <= 0.2 and m["alfa"] == 0.05
    u = _por_usuario(m)["ana.test"]
    assert {"correcciones", "correcciones_esperadas", "p_sin_correcciones"} <= set(u)
    assert u["alerta_sesgo_automatizacion"] is False


def test_error_esperado_se_calcula_con_validacion_y_casos_reales():
    m = {"validacion": {"ejemplos": 60, "exactitud_top1": 0.9667}, "casos_reales": {"ejemplos": 80, "exactitud_top1": 0.975}}
    assert error_esperado_de_metricas(m) == pytest.approx(4 / 140, abs=1e-3)
    perfecto = {"validacion": {"ejemplos": 60, "exactitud_top1": 1.0}, "casos_reales": {"ejemplos": 80, "exactitud_top1": 1.0}}
    assert error_esperado_de_metricas(perfecto) == 0.01, "piso de 1 %: un modelo que acertó pocos casos no es infalible"
    assert error_esperado_de_metricas({"casos_reales": {"ejemplos": 80, "exactitud_top1": 0.97}}) is None   # modelo de Fase II


def test_regla_unica_api_y_exportador_coinciden():
    for n, acep in [(30, 30), (200, 200), (194 + 6, 194), (10, 10)]:
        alerta, _ = sesgo_automatizacion(n, acep, error_esperado=0.03)
        assert alerta == (n >= 20 and acep / n > 0.98 and cdf_binomial(n - acep, n, 0.03) < 0.05)


def test_exportacion_no_descarta_etiquetas_de_quien_revisa_con_diligencia(aud, tmp_path):
    """Un revisor con 100 % de aceptación en una muestra corta no es sospechoso: sus etiquetas se conservan."""
    ruta = tmp_path / "auditoria.db"
    pid = aud.registrar_prevalidacion("F-1", "h", "CON_DISCREPANCIAS", {"factura_extraida": {"partidas": [
        {"secuencia": i, "descripcion": f"laptop modelo {i}"} for i in range(1, 31)]}})
    for i in range(1, 31):
        aud.registrar_decision(pid, i, "fraccion", "8471.30.01", "aceptar", None, "ana")
    fijo = retroalimentacion.exportar(ruta, tmp_path / "fijo.csv")                       # regla de Fase II
    estadistica = retroalimentacion.exportar(ruta, tmp_path / "est.csv", error_esperado=0.03)
    assert fijo["usuarios_con_sesgo"] == ["ana"] and fijo["etiquetas_exportadas"] == 0
    assert estadistica["usuarios_con_sesgo"] == [] and estadistica["etiquetas_exportadas"] == 30
