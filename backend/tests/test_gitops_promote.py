"""scripts/gitops_promote.py: las reglas de promoción se hacen cumplir en código, no por convención."""
import importlib.util
import shutil
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("gitops_promote", RAIZ / "scripts" / "gitops_promote.py")
gp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gp)

MODELO = "2026.11.29-72689e8e"


@pytest.fixture
def raiz(tmp_path):
    shutil.copytree(RAIZ / "deploy", tmp_path / "deploy")
    return tmp_path


def _estado(raiz, ent):
    return gp.leer_estado(gp.ruta_overlay(ent, raiz).read_text(encoding="utf-8"))


def test_staging_actualiza_las_dos_imagenes_y_el_modelo(raiz):
    r = gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    assert r["cambio"] and _estado(raiz, "staging") == {"api": "sha-1a2b3c4", "web": "sha-1a2b3c4", "modelo": MODELO}


def test_solo_cambian_las_lineas_de_etiqueta_y_modelo(raiz):
    ruta = gp.ruta_overlay("staging", raiz)
    antes = ruta.read_text(encoding="utf-8").splitlines()
    gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    despues = ruta.read_text(encoding="utf-8").splitlines()
    assert len(antes) == len(despues)
    cambiadas = [(a, d) for a, d in zip(antes, despues, strict=True) if a != d]
    assert len(cambiadas) == 3
    assert all("newTag" in d or "pedimento-seguro/modelo" in d for _, d in cambiadas)


def test_es_idempotente(raiz):
    gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    assert gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)["cambio"] is False


@pytest.mark.parametrize("tag", ["latest", "v1.0", "sha-xyz", "sha-123", "SHA-1A2B3C4", "sha-1a2b3c4; rm -rf /", ""])
def test_rechaza_etiquetas_mutables_o_mal_formadas(raiz, tag):
    with pytest.raises(gp.ErrorPromocion, match="Etiqueta inválida"):
        gp.promover("staging", tag, None, raiz)


def test_rechaza_version_de_modelo_mal_formada(raiz):
    with pytest.raises(gp.ErrorPromocion, match="modelo"):
        gp.promover("staging", "sha-1a2b3c4", "mi-modelo", raiz)


def test_a_produccion_solo_pasa_lo_que_ya_esta_en_staging(raiz):
    with pytest.raises(gp.ErrorPromocion, match="no está desplegada en staging"):
        gp.promover("production", "sha-1a2b3c4", MODELO, raiz)
    gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    assert gp.promover("production", "sha-1a2b3c4", MODELO, raiz)["cambio"]
    assert _estado(raiz, "production") == _estado(raiz, "staging")


def test_produccion_exige_el_mismo_modelo_que_staging(raiz):
    gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    with pytest.raises(gp.ErrorPromocion, match="no coincide"):
        gp.promover("production", "sha-1a2b3c4", "2026.11.30-aaaaaaaa", raiz)


def test_una_etiqueta_nueva_en_staging_no_arrastra_a_produccion(raiz):
    gp.promover("staging", "sha-1a2b3c4", MODELO, raiz)
    gp.promover("production", "sha-1a2b3c4", MODELO, raiz)
    gp.promover("staging", "sha-9f8e7d6", MODELO, raiz)
    assert _estado(raiz, "production")["api"] == "sha-1a2b3c4"


def test_simular_no_escribe(raiz):
    antes = gp.ruta_overlay("staging", raiz).read_text(encoding="utf-8")
    r = gp.promover("staging", "sha-1a2b3c4", MODELO, raiz, simular=True)
    assert r["cambio"] and r["simulado"] and gp.ruta_overlay("staging", raiz).read_text(encoding="utf-8") == antes


def test_entorno_invalido_y_archivo_sin_etiquetas(raiz):
    with pytest.raises(gp.ErrorPromocion):
        gp.ruta_overlay("dev", raiz)
    gp.ruta_overlay("staging", raiz).write_text("images: []\n", encoding="utf-8")
    with pytest.raises(gp.ErrorPromocion, match="dos imágenes"):
        gp.promover("staging", "sha-1a2b3c4", None, raiz)


def test_cli_devuelve_codigo_2_ante_una_violacion(raiz, capsys):
    assert gp.main(["staging", "--tag", "latest", "--raiz", str(raiz)]) == 2
    assert gp.main(["staging", "--tag", "sha-1a2b3c4", "--raiz", str(raiz)]) == 0
    assert gp.main(["production", "--tag", "sha-0000000", "--raiz", str(raiz)]) == 2
