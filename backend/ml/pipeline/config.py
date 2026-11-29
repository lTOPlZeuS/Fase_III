"""Rutas, parámetros y utilidades de huella compartidas por todas las etapas del pipeline."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent.parent          # backend/ml
DATA = BASE / "data"
ARTEFACTOS = Path(os.getenv("MODEL_DIR", BASE / "artefactos"))
REPORTES = Path(os.getenv("REPORT_DIR", BASE / "reportes"))
REGISTRO = Path(os.getenv("REGISTRY_PATH", BASE / "registro" / "registro.json"))
PARAMS = Path(os.getenv("PARAMS_PATH", BASE / "params.yaml"))

ARCHIVOS_DATOS = {
    "entrenamiento": DATA / "dataset.csv",
    "validacion": DATA / "casos_validacion.csv",
    "prueba": DATA / "casos_reales.csv",
    "fuera_catalogo_validacion": DATA / "fuera_de_catalogo_validacion.csv",
    "fuera_catalogo_prueba": DATA / "fuera_de_catalogo.csv",
}


def cargar_params(ruta: Path | None = None) -> dict:
    with open(ruta or PARAMS, encoding="utf-8") as f:
        return yaml.safe_load(f)


def sha256_bytes(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def sha256_archivo(ruta: Path) -> str:
    return sha256_bytes(Path(ruta).read_bytes())


def sha256_json(obj) -> str:
    """Huella de un objeto JSON con serialización canónica (independiente del orden de claves)."""
    return sha256_bytes(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def huellas_datos() -> dict[str, str]:
    return {k: sha256_archivo(v) for k, v in ARCHIVOS_DATOS.items() if v.exists()}


def commit_git() -> str:
    """Commit actual: variable GIT_SHA (CI, build de la imagen) o `git rev-parse` en local."""
    sha = os.getenv("GIT_SHA")
    if sha:
        return sha
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5,
                           cwd=BASE, check=False)
        return r.stdout.strip() or "desconocido"
    except (OSError, subprocess.SubprocessError):
        return "desconocido"


def arbol_limpio() -> bool:
    """True si el código y los datos que entrenan el modelo coinciden con el commit registrado.

    En CI/build (GIT_SHA definido) el checkout es limpio por construcción. En local se consulta
    `git status`; si no se puede saber, se declara sucio (preferimos un falso aviso a un linaje falso).
    Los reportes y artefactos generados están en .gitignore y no cuentan como cambios."""
    if os.getenv("GIT_SHA"):
        return True
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", "."], capture_output=True, text=True, timeout=10,
                           cwd=BASE, check=False)
        return r.returncode == 0 and not r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False


def entorno() -> dict:
    import numpy
    import sklearn
    return {"python": platform.python_version(), "scikit_learn": sklearn.__version__,
            "numpy": numpy.__version__, "plataforma": platform.system().lower()}


def escribir_json(ruta: Path, obj) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
