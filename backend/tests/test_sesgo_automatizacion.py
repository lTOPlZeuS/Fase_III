"""Riesgo R3: la alerta de sesgo de automatización debe distinguir 'no hubo errores que corregir' de 'no se revisa'."""
import pytest
from scipy.stats import binom

from app.auditoria import Auditoria, cdf_binomial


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
