"""Pruebas del módulo de experimentos: protocolo de selección, consistencia con el clasificador real y decisión."""
import copy
import csv
import json

import numpy as np
import pytest

from ml.pipeline import experimentos
from ml.pipeline.config import cargar_params


@pytest.fixture(scope="module")
def resumen(tmp_path_factory):
    """Rejilla reducida (2 modelos × 6 políticas) para que la prueba sea rápida; la lógica es la misma."""
    params = copy.deepcopy(cargar_params())
    params["experimentos"] = {"C": [8.0, 16.0], "caracteres_ngram": [[3, 5]], "umbral_confianza": [0.55, 0.60, 0.75],
                              "margen_minimo": [0.15], "cobertura_minima": [0.25, 0.34]}
    carpeta = tmp_path_factory.mktemp("exp")
    return experimentos.ejecutar(params, carpeta), carpeta


def test_la_configuracion_vigente_siempre_esta_en_la_rejilla(resumen):
    """Aunque params.yaml tenga una política fuera de la rejilla pedida, se agrega como línea base."""
    r, carpeta = resumen
    lb = r["linea_base"]
    assert r["politicas_por_modelo"] in (6, 7) and r["modelos_entrenados"] in (2, 3)
    with open(carpeta / "experimentos.csv", encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
    assert len(filas) == r["configuraciones_evaluadas"] == r["modelos_entrenados"] * r["politicas_por_modelo"]
    assert any(float(x["umbral"]) == lb["umbral"] and float(x["margen"]) == lb["margen"] and float(x["cobertura"]) == lb["cobertura"]
               and float(x["C"]) == lb["C"] for x in filas)
    assert json.loads((carpeta / "experimentos_resumen.json").read_text(encoding="utf-8"))["decision"]


def test_la_seleccion_respeta_las_restricciones_en_validacion(resumen):
    r, _ = resumen
    e = r["elegida_en_validacion"]
    assert e["val_silenciosos"] == 0 and e["val_ood_escalado"] >= 1.0


def test_la_decision_no_viola_criterios_en_prueba(resumen):
    r, _ = resumen
    assert r["decision"]["viola_criterios_en_prueba"] is False
    assert r["decision"]["adoptada"] in {"B_solo_politica", "D_elegida"}


def test_la_ablacion_incluye_las_cuatro_variantes_y_la_base_no_tiene_intervalo(resumen):
    r, _ = resumen
    assert set(r["ablacion"]) == {"A_vigente", "B_solo_politica", "C_solo_arquitectura", "D_elegida"}
    assert r["ablacion"]["A_vigente"]["bootstrap_test_vs_base"] is None
    b = r["ablacion"]["D_elegida"]["bootstrap_test_vs_base"]
    assert b["ic95"][0] <= b["diferencia"] <= b["ic95"][1]
    assert b["casos_ganados"] + b["casos_perdidos"] <= b["n_no_sensibles"]


def test_la_politica_simulada_coincide_con_la_logica_real_del_clasificador():
    """La simulación del barrido asume la misma regla de escalamiento que ClasificadorLocal.clasificar."""
    p = {"confianza": 0.70, "margen": 0.30, "cobertura": 0.50, "sensible_sugerida": False}
    assert experimentos._escalada(p, 0.60, 0.15, 0.34) is False
    assert experimentos._escalada({**p, "confianza": 0.59}, 0.60, 0.15, 0.34) is True
    assert experimentos._escalada({**p, "margen": 0.10}, 0.60, 0.15, 0.34) is True
    assert experimentos._escalada({**p, "cobertura": 0.30}, 0.60, 0.15, 0.34) is True
    assert experimentos._escalada({**p, "sensible_sugerida": True}, 0.60, 0.15, 0.34) is True


def test_bootstrap_pareado_detecta_una_mejora_clara_y_una_nula():
    def per(conf):
        return [{"confianza": c, "margen": 1.0, "cobertura": 1.0, "sensible_sugerida": False, "esperada_sensible": False} for c in conf]

    peor, mejor = per([0.5] * 40), per([0.9] * 40)
    clara = experimentos._bootstrap_dif(peor, (0.6, 0.0, 0.0), mejor, (0.6, 0.0, 0.0))
    assert clara["diferencia"] == 1.0 and clara["ic95"][0] > 0 and clara["casos_ganados"] == 40
    nula = experimentos._bootstrap_dif(mejor, (0.6, 0.0, 0.0), mejor, (0.6, 0.0, 0.0))
    assert nula["diferencia"] == 0.0 and nula["ic95"] == [0.0, 0.0]
    assert np.isfinite(nula["diferencia"])
