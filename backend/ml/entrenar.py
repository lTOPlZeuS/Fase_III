"""Compatibilidad con la Fase II:  python -m ml.entrenar

Entrena y evalúa el modelo (genera ml/artefactos/modelo.joblib y metricas.json). Desde la Fase III
delega en el pipeline de MLOps (ml/pipeline), que agrega validación de datos, compuerta de calidad
y registro de modelos:  python -m ml.pipeline todo
"""
from __future__ import annotations

from ml.pipeline import entrenamiento, evaluacion
from ml.pipeline.config import cargar_params


def main() -> dict:
    params = cargar_params()
    entrenamiento.entrenar(params)
    return evaluacion.evaluar(params=params)


if __name__ == "__main__":
    main()
