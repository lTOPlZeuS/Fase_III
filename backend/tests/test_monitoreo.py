"""Pruebas de observabilidad: métricas Prometheus, deriva y endpoints de monitoreo."""
import csv
import random
import re
from pathlib import Path

import joblib
import pytest

from app.monitoreo import Metricas, VentanaDeriva, construir_referencia, psi, ruta_normalizada
from ml.pipeline.config import ARTEFACTOS

DATOS = Path(__file__).resolve().parent.parent / "ml" / "data"
UMBRALES = {"psi_advertencia": 0.10, "psi_alerta": 0.25, "ventana_min": 100, "ventana_max": 2000, "bins_confianza": 5}


def _textos(nombre, col="descripcion"):
    with open(DATOS / nombre, encoding="utf-8", newline="") as f:
        return [r[col] for r in csv.DictReader(f)]


def _observaciones(clf, textos):
    out = []
    for t in textos:
        r = clf.clasificar(t)
        out.append((r.principal.confianza, r.cobertura_vocabulario, r.escalar_a_glosador, r.principal.fraccion))
    return out


@pytest.fixture(scope="module")
def referencia(clf):
    obs = _observaciones(clf, _textos("casos_validacion.csv") + _textos("casos_reales.csv"))
    return construir_referencia([o[0] for o in obs], [o[1] for o in obs], [o[2] for o in obs], [o[3] for o in obs], UMBRALES)


# ------------------------------------------------------------------ PSI
def test_psi_distribuciones_iguales_es_cero():
    assert psi([0.2, 0.3, 0.5], [0.2, 0.3, 0.5]) == pytest.approx(0.0)


def test_psi_crece_con_el_cambio():
    base = [0.25, 0.25, 0.25, 0.25]
    assert psi(base, [0.30, 0.25, 0.25, 0.20]) < 0.10 < psi(base, [0.50, 0.20, 0.20, 0.10]) < psi(base, [0.85, 0.05, 0.05, 0.05])


def test_psi_maneja_proporciones_cero():
    assert psi([0.5, 0.5], [1.0, 0.0]) > 0.25      # sin dividir entre cero ni log(0)


# ------------------------------------------------------------------ deriva
def test_deriva_con_pocas_observaciones_no_emite_veredicto(clf, referencia):
    v = VentanaDeriva()
    for o in _observaciones(clf, _textos("casos_reales.csv")[:20]):
        v.registrar(*o)
    r = v.evaluar(referencia)
    assert r["estado"] == "insuficiente" and r["observaciones"] == 20 and r["psi_confianza"] is None


def test_deriva_sin_referencia_no_falla():
    assert VentanaDeriva().evaluar(None)["estado"] == "insuficiente"


def test_trafico_normal_no_dispara_alerta(clf, referencia):
    """Muestras con reemplazo de la misma distribución que la referencia: debe ser estable."""
    base = _observaciones(clf, _textos("casos_validacion.csv") + _textos("casos_reales.csv"))
    rng = random.Random(7)
    v = VentanaDeriva()
    for o in rng.choices(base, k=300):
        v.registrar(*o)
    r = v.evaluar(referencia)
    assert r["estado"] == "ok", r
    assert r["psi_confianza"] < 0.10 and r["psi_cobertura"] < 0.10


def test_trafico_con_vocabulario_nuevo_dispara_alerta(clf, referencia):
    """Mercancías que el modelo nunca vio: baja la confianza y la cobertura de vocabulario."""
    fuera = _textos("fuera_de_catalogo.csv") + _textos("fuera_de_catalogo_validacion.csv")
    v = VentanaDeriva()
    for o in _observaciones(clf, fuera * 5):
        v.registrar(*o)
    r = v.evaluar(referencia)
    assert r["estado"] == "alerta", r
    assert r["psi_cobertura"] > 0.25 and r["tasa_escalamiento_ventana"] > r["tasa_escalamiento_referencia"]
    assert r["senales"]


def test_ventana_respeta_su_tamano_maximo():
    v = VentanaDeriva(maxlen=50)
    for _ in range(80):
        v.registrar(0.9, 0.9, False, "8471.30.01")
    assert len(v) == 50


# ------------------------------------------------------------------ métricas Prometheus
LINEA = re.compile(r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{[^}]*\})? -?\d+(\.\d+)?([eE][+-]?\d+)?$')


def test_render_prometheus_tiene_formato_valido():
    m = Metricas()
    m.observar_http("GET", "/api/health", 200, 0.003)
    m.observar_http("POST", "/api/clasificar", 422, 0.02)
    m.observar_clasificacion(0.97, False)
    m.observar_clasificacion(0.40, True)
    m.observar_prevalidacion("CON_DISCREPANCIAS")
    m.observar_decision("aceptar")
    deriva = VentanaDeriva().evaluar(None)
    texto = m.render_prometheus({"version": "v", "sha256": "abc"}, deriva, {"integra": True, "eventos": 3}, "2.0.0")
    for linea in texto.strip().splitlines():
        if not linea.startswith("#"):
            assert LINEA.match(linea), f"línea inválida: {linea!r}"
    assert 'pedimento_http_requests_total{metodo="POST",ruta="/api/clasificar",status="422"} 1' in texto
    assert 'pedimento_clasificaciones_total{escalada="true"} 1' in texto
    assert "pedimento_http_request_duration_seconds_count 2" in texto
    assert 'pedimento_http_request_duration_seconds_bucket{le="+Inf"} 2' in texto
    assert "pedimento_auditoria_integra 1" in texto


def test_histograma_es_acumulativo_y_monotono():
    m = Metricas()
    for v in (0.001, 0.02, 0.02, 0.4, 9.0):
        m.observar_http("GET", "/x", 200, v)
    texto = m.render_prometheus({}, VentanaDeriva().evaluar(None), None, "x")
    cuentas = [int(x) for x in re.findall(r'duration_seconds_bucket\{le="[^"]+"\} (\d+)', texto)]
    assert cuentas == sorted(cuentas) and cuentas[-1] == 5


def test_resumen_calcula_tasas():
    m = Metricas()
    for s in (200, 200, 404, 500):
        m.observar_http("GET", "/api/health", s, 0.01)
    r = m.resumen()
    assert r["solicitudes"] == 4 and r["errores_4xx"] == 1 and r["errores_5xx"] == 1 and r["tasa_5xx"] == 0.25


def test_ruta_normalizada_acota_la_cardinalidad():
    assert ruta_normalizada("/api/clasificar") == "/api/clasificar"
    assert ruta_normalizada("/api/auditoria/3f2c9a10-aaaa-bbbb-cccc-1234567890ab") == "/api/auditoria/{pid}"
    assert ruta_normalizada("/wp-admin/setup.php") == "otras"


# ------------------------------------------------------------------ endpoints
def test_endpoint_metrics_refleja_el_trafico(client):
    antes = client.get("/metrics")
    assert antes.status_code == 200 and antes.headers["content-type"].startswith("text/plain")
    client.post("/api/clasificar", json={"descripcion": "Laptop 14 pulgadas Intel Core i5 16GB"})
    client.get("/ruta-que-no-existe")
    texto = client.get("/metrics").text
    assert 'ruta="/api/clasificar",status="200"' in texto
    assert 'ruta="otras",status="404"' in texto
    assert "pedimento_info{" in texto and "pedimento_deriva_estado" in texto
    assert 'ruta="/metrics"' not in texto, "el scrape no debe contarse a sí mismo"


def test_endpoint_monitoreo_estructura(client, texto_factura_1, pedimento_ok):
    client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok})
    d = client.get("/api/monitoreo").json()
    assert {"modelo", "trafico", "deriva", "integridad_auditoria", "version_app"} <= set(d)
    assert d["modelo"]["version"] and len(d["modelo"]["sha256"]) == 16
    # la política reportada es la que viaja en el artefacto en servicio (no un literal duplicado en la prueba)
    esperada = joblib.load(ARTEFACTOS / "modelo.joblib")["escalamiento"]
    assert d["modelo"]["politica"]["umbral_confianza"] == esperada["umbral_confianza"]
    assert d["trafico"]["clasificaciones"]["total"] >= 3
    assert d["deriva"]["estado"] in {"insuficiente", "ok", "advertencia", "alerta"}
    assert d["integridad_auditoria"]["integra"] is True


def test_el_conteo_de_eventos_es_en_vivo_aunque_la_verificacion_este_cacheada(client, texto_factura_1, pedimento_ok):
    """Regresión: el panel mostraba el conteo del primer scrape (0) durante 30 s aunque ya hubiera eventos."""
    antes = client.get("/api/monitoreo").json()["integridad_auditoria"]
    client.post("/api/prevalidar", json={"texto_factura": texto_factura_1, "pedimento": pedimento_ok})
    despues = client.get("/api/monitoreo").json()["integridad_auditoria"]
    assert despues["eventos_actuales"] > antes["eventos_actuales"]
    assert despues["verificado_hace_s"] >= 0 and despues["integra"] is True
    texto = client.get("/metrics").text
    linea = next(ln for ln in texto.splitlines() if ln.startswith("pedimento_auditoria_eventos "))
    assert int(linea.split()[1]) == client.get("/api/monitoreo").json()["integridad_auditoria"]["eventos_actuales"]
    assert "pedimento_auditoria_verificacion_edad_segundos" in texto
