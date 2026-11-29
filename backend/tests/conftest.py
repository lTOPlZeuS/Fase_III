import json
import os
import tempfile
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
_tmp = tempfile.mkdtemp(prefix="pedimento_test_")
os.environ.setdefault("DB_PATH", os.path.join(_tmp, "auditoria_test.db"))
os.environ.setdefault("CORS_ORIGINS", "http://localhost:8080")
os.environ.setdefault("MAX_BODY_BYTES", str(1024 * 1024))
os.environ.setdefault("REPORT_DIR", os.path.join(_tmp, "reportes"))  # las pruebas no ensucian ml/reportes

MODELO = BASE / "ml" / "artefactos" / "modelo.joblib"
if not Path(os.getenv("MODEL_PATH", MODELO)).exists():  # entrena si el artefacto no existe
    from ml.entrenar import main as entrenar
    entrenar()

from starlette.testclient import TestClient  # noqa: E402

from app.clasificador import ClasificadorLocal  # noqa: E402
from app.main import app  # noqa: E402

SAMPLES = BASE / "samples"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def clf():
    return ClasificadorLocal(os.getenv("MODEL_PATH", MODELO))


@pytest.fixture
def texto_factura_1():
    return (SAMPLES / "factura_01_electronica.txt").read_text(encoding="utf-8")


@pytest.fixture
def texto_factura_2():
    return (SAMPLES / "factura_02_textil_calzado.txt").read_text(encoding="utf-8")


def cargar_json(nombre: str) -> dict:
    return json.loads((SAMPLES / nombre).read_text(encoding="utf-8"))


@pytest.fixture
def pedimento_ok():
    return cargar_json("pedimento_01_correcto.json")


@pytest.fixture
def pedimento_errores():
    return cargar_json("pedimento_02_con_errores.json")


@pytest.fixture
def pedimento_textil():
    return cargar_json("pedimento_03_textil_calzado.json")
