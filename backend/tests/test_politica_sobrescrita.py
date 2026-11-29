"""Consistencia entrenamiento-servicio: una política forzada por entorno debe declararse, no aplicarse en silencio."""
import json
import logging

from app.clasificador import ClasificadorLocal
from app.monitoreo import Metricas
from ml.pipeline.config import ARTEFACTOS

RUTA = ARTEFACTOS / "modelo.joblib"


def test_sin_sobrescritura_se_usa_la_politica_aprobada():
    c = ClasificadorLocal(RUTA)
    assert c.politica_sobrescrita == {} and c.identidad()["politica_sobrescrita"] is False
    assert c.info()["politica_sobrescrita"] == {}


def test_sobrescribir_un_valor_distinto_se_declara_con_aprobado_y_en_servicio(caplog):
    aprobada = ClasificadorLocal(RUTA).umbral_confianza
    with caplog.at_level(logging.WARNING, logger="pedimento_seguro"):
        c = ClasificadorLocal(RUTA, umbral_confianza=0.99)
    assert c.umbral_confianza == 0.99
    assert c.politica_sobrescrita == {"umbral_confianza": {"aprobada": aprobada, "en_servicio": 0.99}}
    assert c.identidad()["politica_sobrescrita"] is True
    evento = json.loads(caplog.records[-1].message)
    assert evento["evento"] == "politica_sobrescrita" and "umbral_confianza" in evento["diferencias"]


def test_sobrescribir_con_el_mismo_valor_aprobado_no_cuenta_como_sobrescritura():
    base = ClasificadorLocal(RUTA)
    c = ClasificadorLocal(RUTA, umbral_confianza=base.umbral_confianza, margen_minimo=base.margen_minimo)
    assert c.politica_sobrescrita == {}


def test_metrica_prometheus_refleja_la_sobrescritura():
    def gauge(modelo):
        deriva = {"estado": "ok", "observaciones": 0, "psi_confianza": 0.0, "psi_cobertura": 0.0,
                  "p_valor_clases": 1.0, "p_valor_escalamiento": 1.0}
        texto = Metricas().render_prometheus(modelo, deriva, {"integra": True, "eventos": 0}, "2.0.0")
        return next(ln for ln in texto.splitlines() if ln.startswith("pedimento_politica_sobrescrita "))
    assert gauge({"version": "v", "sha256": "x", "politica_sobrescrita": False}).endswith(" 0")
    assert gauge({"version": "v", "sha256": "x", "politica_sobrescrita": True}).endswith(" 1")


def test_el_endpoint_de_monitoreo_publica_las_diferencias(client):
    m = client.get("/api/monitoreo").json()["modelo"]
    assert "politica_diferencias" in m and m["politica_sobrescrita"] == bool(m["politica_diferencias"])
