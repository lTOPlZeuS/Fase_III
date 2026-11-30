"""Pruebas del pipeline MLOps: datos, reproducibilidad, compuerta de calidad y registro de modelos."""
import copy
import csv
import shutil
from pathlib import Path

import joblib
import pytest

from ml.pipeline import compuerta, datos, entrenamiento, evaluacion, registro
from ml.pipeline.config import ARCHIVOS_DATOS, cargar_params


@pytest.fixture(scope="module")
def params():
    return cargar_params()


@pytest.fixture(scope="module")
def modelo_evaluado(tmp_path_factory, params):
    """Entrena y evalúa un modelo en un directorio temporal (no toca ml/artefactos)."""
    carpeta = tmp_path_factory.mktemp("modelo")
    info = entrenamiento.entrenar(params, salida=carpeta)
    metricas = evaluacion.evaluar(Path(info["ruta"]), params)
    return Path(info["ruta"]), metricas


# ------------------------------------------------------------------ datos
@pytest.fixture
def datos_copia(tmp_path):
    destino = {}
    for nombre, ruta in ARCHIVOS_DATOS.items():
        destino[nombre] = tmp_path / ruta.name
        shutil.copy(ruta, destino[nombre])
    return destino


def _agregar(ruta: Path, fila: list[str]):
    with open(ruta, "a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(fila)


def _fallan(informe) -> set[str]:
    return {r["id"] for r in informe["verificaciones"] if not r["ok"] and r["severidad"] == "error"}


def test_datos_reales_aprobados(params):
    informe = datos.validar_datos(params)
    assert informe["aprobada"], [r for r in informe["verificaciones"] if not r["ok"]]
    assert set(informe["huellas_sha256"]) == set(ARCHIVOS_DATOS)


def test_datos_detectan_fuga_hacia_entrenamiento(params, datos_copia):
    """Una descripción de prueba que aparece en el entrenamiento inflaría las métricas."""
    primera = list(csv.DictReader(open(datos_copia["prueba"], encoding="utf-8")))[0]
    _agregar(datos_copia["entrenamiento"], [primera["descripcion"].upper(), primera["fraccion"]])  # distinta capitalización
    assert "D07" in _fallan(datos.validar_datos(params, datos_copia))


def test_datos_detectan_etiquetas_contradictorias(params, datos_copia):
    fila = list(csv.DictReader(open(datos_copia["entrenamiento"], encoding="utf-8")))[0]
    otra = "8414.59.99" if fila["fraccion"] != "8414.59.99" else "8536.50.99"
    _agregar(datos_copia["entrenamiento"], [fila["descripcion"], otra])
    assert "D06" in _fallan(datos.validar_datos(params, datos_copia))


def test_datos_detectan_fraccion_fuera_de_catalogo(params, datos_copia):
    _agregar(datos_copia["validacion"], ["Producto nuevo cualquiera", "1111.11.11"])
    assert "D03" in _fallan(datos.validar_datos(params, datos_copia))


def test_datos_detectan_esquema_incorrecto(params, datos_copia):
    datos_copia["prueba"].write_text("texto,clase\nx,y\n", encoding="utf-8")
    assert "D01" in _fallan(datos.validar_datos(params, datos_copia))


def test_datos_detectan_clase_ausente_en_prueba(params, datos_copia):
    filas = [f for f in csv.DictReader(open(datos_copia["prueba"], encoding="utf-8")) if f["fraccion"] != "8414.59.99"]
    with open(datos_copia["prueba"], "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["descripcion", "fraccion"])
        w.writeheader()
        w.writerows(filas)
    assert "D04" in _fallan(datos.validar_datos(params, datos_copia))


# ------------------------------------------------------------------ reproducibilidad
def test_entrenamiento_es_determinista(params, tmp_path):
    a = entrenamiento.entrenar(params, salida=tmp_path / "a")
    b = entrenamiento.entrenar(params, salida=tmp_path / "b")
    la, lb = joblib.load(a["ruta"])["linaje"], joblib.load(b["ruta"])["linaje"]
    assert a["version"] == b["version"] and la["huella"] == lb["huella"]
    assert la["pesos_sha256"] == lb["pesos_sha256"], "mismos datos, parámetros y semilla deben dar los mismos pesos"


def test_cambiar_un_hiperparametro_cambia_la_huella_y_los_pesos(params, tmp_path):
    otra = copy.deepcopy(params)
    otra["modelo"]["C"] = 2.0
    a = entrenamiento.entrenar(params, salida=tmp_path / "a")
    b = entrenamiento.entrenar(otra, salida=tmp_path / "b")
    assert a["huella"] != b["huella"]
    assert joblib.load(a["ruta"])["linaje"]["pesos_sha256"] != joblib.load(b["ruta"])["linaje"]["pesos_sha256"]


def test_cambiar_umbrales_de_compuerta_no_cambia_la_huella(params, tmp_path):
    """Los criterios de la compuerta cambian cómo se JUZGA el modelo, no el modelo."""
    otra = copy.deepcopy(params)
    otra["compuerta"]["top1_min"] = 0.5
    a = entrenamiento.entrenar(params, salida=tmp_path / "a")
    b = entrenamiento.entrenar(otra, salida=tmp_path / "b")
    assert a["huella"] == b["huella"]


def test_artefacto_lleva_linaje_politica_y_referencia(modelo_evaluado, params):
    ruta, _ = modelo_evaluado
    art = joblib.load(ruta)
    assert {"huella", "pesos_sha256", "git_commit", "git_arbol_limpio", "datos_sha256", "params_sha256", "entorno"} <= set(art["linaje"])
    assert art["escalamiento"]["umbral_confianza"] == params["escalamiento"]["umbral_confianza"]
    assert art["referencia_deriva"]["n"] == 140          # 60 validación + 80 prueba
    assert art["metricas"]["casos_reales"]["exactitud_top1"] >= 0.90


# ------------------------------------------------------------------ compuerta
def test_compuerta_aprueba_el_modelo_actual(modelo_evaluado, params):
    _, metricas = modelo_evaluado
    informe = compuerta.evaluar_compuerta(metricas, params)
    assert informe["aprobada"], [r for r in informe["verificaciones"] if not r["ok"]]
    assert len(informe["verificaciones"]) == 10


@pytest.mark.parametrize("ruta_metrica, valor, criterio", [
    (("casos_reales", "exactitud_top1"), 0.85, "G01"),
    (("casos_reales", "exactitud_top3"), 0.90, "G02"),
    (("casos_reales", "precision_no_escaladas"), 0.90, "G03"),
    (("casos_reales", "errores_silenciosos"), 1, "G04"),
    (("validacion", "errores_silenciosos"), 1, "G05"),
    (("fuera_de_catalogo", "tasa_escalamiento"), 0.50, "G06"),
    (("fuera_de_catalogo_validacion", "tasa_escalamiento"), 0.50, "G07"),
    (("casos_reales", "escalamiento_sensibles"), 0.9, "G08"),
    (("latencia_ms", "p95"), 80.0, "G09"),
    (("tamano_modelo_mb",), 40.0, "G10"),
])
def test_compuerta_rechaza_cada_criterio(modelo_evaluado, params, ruta_metrica, valor, criterio):
    _, metricas = modelo_evaluado
    m = copy.deepcopy(metricas)
    d = m
    for k in ruta_metrica[:-1]:
        d = d[k]
    d[ruta_metrica[-1]] = valor
    informe = compuerta.evaluar_compuerta(m, params)
    assert not informe["aprobada"]
    assert [r["id"] for r in informe["verificaciones"] if not r["ok"]] == [criterio]


def test_compuerta_detecta_regresion_contra_produccion(modelo_evaluado, params):
    _, metricas = modelo_evaluado
    prod = {"version": "prod-x", "metricas": registro._compactas(metricas)}
    prod["metricas"]["casos_reales"]["exactitud_top1"] = 1.0      # producción era perfecta
    m = copy.deepcopy(metricas)
    m["casos_reales"]["exactitud_top1"] = 0.92                    # nuevo modelo: cumple absolutos pero retrocede 8 pp
    informe = compuerta.evaluar_compuerta(m, params, produccion=prod)
    assert not informe["aprobada"]
    assert "G11" in [r["id"] for r in informe["verificaciones"] if not r["ok"]]


def test_compuerta_sin_regresion_si_es_igual_a_produccion(modelo_evaluado, params):
    _, metricas = modelo_evaluado
    prod = {"version": "prod-x", "metricas": registro._compactas(metricas)}
    assert compuerta.evaluar_compuerta(metricas, params, produccion=prod)["aprobada"]


# ------------------------------------------------------------------ registro
@pytest.fixture
def reg(tmp_path):
    return tmp_path / "registro.json"


def _aprobada(metricas, params):
    return compuerta.evaluar_compuerta(metricas, params)


def test_registro_exige_compuerta_aprobada(modelo_evaluado, reg):
    ruta, metricas = modelo_evaluado
    with pytest.raises(registro.ErrorRegistro, match="compuerta"):
        registro.registrar(ruta, metricas, {"aprobada": False, "verificaciones": []}, reg)
    assert not reg.exists()


def test_registro_es_idempotente(modelo_evaluado, params, reg):
    ruta, metricas = modelo_evaluado
    informe = _aprobada(metricas, params)
    v1, nuevo1 = registro.registrar(ruta, metricas, informe, reg)
    v2, nuevo2 = registro.registrar(ruta, metricas, informe, reg)
    assert v1 == v2 and nuevo1 and not nuevo2
    assert len(registro.cargar(reg)["versiones"]) == 1


def test_ciclo_de_vida_candidato_staging_produccion(modelo_evaluado, params, reg):
    ruta, metricas = modelo_evaluado
    v, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    assert registro.cargar(reg)["versiones"][v]["estado"] == "candidato"
    with pytest.raises(registro.ErrorRegistro, match="staging"):          # no se puede saltar staging
        registro.promover(v, "produccion", reg)
    registro.promover(v, "staging", reg)
    registro.promover(v, "produccion", reg)
    r = registro.cargar(reg)
    assert r["produccion"] == v and r["versiones"][v]["estado"] == "produccion"
    assert r["staging"] is None, "al pasar a producción la etapa de staging queda libre"
    assert [h["evento"] for h in r["versiones"][v]["historial"]][-1] == "promovido a produccion"


def test_promover_version_inexistente_o_destino_invalido(reg):
    with pytest.raises(registro.ErrorRegistro, match="no existe"):
        registro.promover("no-existe", "staging", reg)
    with pytest.raises(registro.ErrorRegistro, match="Destino"):
        registro.promover("x", "dev", reg)


def test_rollback_regresa_a_la_version_anterior(modelo_evaluado, params, reg):
    ruta, metricas = modelo_evaluado
    v1, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    registro.promover(v1, "staging", reg)
    registro.promover(v1, "produccion", reg)
    # segunda versión (se simula con otra clave de versión para no reentrenar)
    r = registro.cargar(reg)
    r["versiones"]["2026.12.01-aaaaaaaa"] = {**copy.deepcopy(r["versiones"][v1]), "estado": "candidato",
                                             "historial": [{"fecha": "x", "evento": "registrado como candidato"}]}
    registro.guardar(r, reg)
    registro.promover("2026.12.01-aaaaaaaa", "staging", reg)
    r = registro.cargar(reg)
    # estado intermedio: la nueva versión está en staging y la anterior SIGUE sirviendo en producción
    assert r["produccion"] == v1 and r["versiones"][v1]["estado"] == "produccion"
    assert r["staging"] == "2026.12.01-aaaaaaaa"
    registro.promover("2026.12.01-aaaaaaaa", "produccion", reg)
    assert registro.cargar(reg)["staging"] is None
    assert registro.cargar(reg)["versiones"][v1]["estado"] == "archivado"
    registro.revertir(reg)
    r = registro.cargar(reg)
    assert r["produccion"] == v1 and r["versiones"][v1]["estado"] == "produccion"
    assert r["versiones"]["2026.12.01-aaaaaaaa"]["estado"] == "archivado"


def test_rollback_sin_version_previa_falla(modelo_evaluado, params, reg):
    ruta, metricas = modelo_evaluado
    v, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    with pytest.raises(registro.ErrorRegistro, match="producción"):
        registro.revertir(reg)
    registro.promover(v, "staging", reg)
    registro.promover(v, "produccion", reg)
    with pytest.raises(registro.ErrorRegistro, match="a qué revertir"):
        registro.revertir(reg)


def test_verificar_reproducibilidad(modelo_evaluado, params, reg, tmp_path):
    ruta, metricas = modelo_evaluado
    v, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    # reconstrucción independiente del mismo modelo
    info = entrenamiento.entrenar(params, salida=tmp_path / "otra")
    m2 = evaluacion.evaluar(Path(info["ruta"]), params)
    res = registro.verificar(v, Path(info["ruta"]), m2, reg)
    assert res["reproducible"] and res["pesos_identicos"]


def test_verificar_detecta_un_modelo_distinto(modelo_evaluado, params, reg, tmp_path):
    ruta, metricas = modelo_evaluado
    v, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    otra = copy.deepcopy(params)
    otra["modelo"]["C"] = 2.0
    info = entrenamiento.entrenar(otra, salida=tmp_path / "otro")
    m2 = evaluacion.evaluar(Path(info["ruta"]), otra)
    res = registro.verificar(v, Path(info["ruta"]), m2, reg)
    assert not res["reproducible"] and not res["pesos_identicos"]


def test_arbol_limpio_se_declara_limpio_en_ci_y_sucio_si_no_se_puede_saber(monkeypatch):
    from ml.pipeline import config
    monkeypatch.setenv("GIT_SHA", "abc1234")
    assert config.arbol_limpio() is True            # CI: el checkout es limpio por construcción
    monkeypatch.delenv("GIT_SHA")
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("sin git")))
    assert config.arbol_limpio() is False           # sin poder verificar, no se afirma un linaje limpio


def test_arbol_con_cambios_sin_commit_se_declara_sucio(monkeypatch):
    from types import SimpleNamespace

    from ml.pipeline import config
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=" M ml/params.yaml\n"))
    assert config.arbol_limpio() is False
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=""))
    assert config.arbol_limpio() is True


def test_apuntador_de_staging_obsoleto_no_archiva_la_version_en_produccion(modelo_evaluado, params, reg):
    """Registros creados antes de la corrección dejan staging apuntando a la versión ya en producción."""
    ruta, metricas = modelo_evaluado
    v1, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    registro.promover(v1, "staging", reg)
    registro.promover(v1, "produccion", reg)
    r = registro.cargar(reg)
    r["staging"] = v1                                          # estado heredado del comportamiento anterior
    r["versiones"]["2026.12.02-bbbbbbbb"] = {**copy.deepcopy(r["versiones"][v1]), "estado": "candidato", "historial": []}
    registro.guardar(r, reg)
    registro.promover("2026.12.02-bbbbbbbb", "staging", reg)
    r = registro.cargar(reg)
    assert r["versiones"][v1]["estado"] == "produccion" and r["produccion"] == v1


def test_promover_es_idempotente(modelo_evaluado, params, reg):
    """Un job de CD reintentado no debe fallar ni duplicar el historial."""
    ruta, metricas = modelo_evaluado
    v, _ = registro.registrar(ruta, metricas, _aprobada(metricas, params), reg)
    registro.promover(v, "staging", reg)
    n = len(registro.cargar(reg)["versiones"][v]["historial"])
    registro.promover(v, "staging", reg)
    assert len(registro.cargar(reg)["versiones"][v]["historial"]) == n
    registro.promover(v, "produccion", reg)
    registro.promover(v, "produccion", reg)
    assert registro.cargar(reg)["produccion"] == v


def test_version_registrada_se_busca_por_huella_y_prefiere_produccion(reg):
    assert registro.version_registrada("abc", reg) is None
    r = registro.cargar(reg)
    r["versiones"] = {"2026.01.01-abc00000": {"huella": "abc", "estado": "archivado"},
                      "2026.02.01-abc00000": {"huella": "abc", "estado": "produccion"},
                      "2026.03.01-def00000": {"huella": "def", "estado": "candidato"}}
    r["produccion"] = "2026.02.01-abc00000"
    registro.guardar(r, reg)
    assert registro.version_registrada("abc", reg) == "2026.02.01-abc00000"
    assert registro.version_registrada("def", reg) == "2026.03.01-def00000"
    assert registro.version_registrada("zzz", reg) is None


def test_el_mismo_modelo_reconstruido_otro_dia_conserva_su_version(params, reg, tmp_path, monkeypatch):
    """El nombre lleva la fecha de entrenamiento. Sin reutilizarlo, reconstruir el modelo registrado al día siguiente
    lo dejaba «no registrado»: la reproducibilidad se omitía y el reentrenamiento semanal abría un candidato duplicado."""
    huella = entrenamiento.huella_modelo(params, entrenamiento.huellas_datos())
    antigua = f"2020.01.01-{huella[:8]}"
    r = registro.cargar(reg)
    r["versiones"][antigua] = {"huella": huella, "estado": "produccion"}
    r["produccion"] = antigua
    registro.guardar(r, reg)
    monkeypatch.setattr(registro, "REGISTRO", reg)
    info = entrenamiento.entrenar(params, salida=tmp_path / "otro_dia")
    assert info["version"] == antigua
    assert joblib.load(info["ruta"])["version"] == antigua
