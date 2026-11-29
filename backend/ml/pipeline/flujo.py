"""Orquestación de las etapas: datos → entrenar → evaluar → compuerta → registrar."""
from __future__ import annotations

from pathlib import Path

from . import compuerta, datos, entrenamiento, evaluacion, registro
from .config import ARTEFACTOS, cargar_params


def todo(registrar: bool = True, contra_produccion: bool = False) -> int:
    params = cargar_params()
    print("== 1/5 Validación de datos ==")
    if datos.ejecutar() != 0:
        return 1
    print("\n== 2/5 Entrenamiento ==")
    entrenamiento.entrenar(params)
    print("\n== 3/5 Evaluación ==")
    metricas = evaluacion.evaluar(params=params)
    print("\n== 4/5 Compuerta de calidad ==")
    codigo, informe = compuerta.ejecutar(metricas, contra_produccion=contra_produccion)
    if codigo != 0:
        return codigo
    if registrar:
        print("\n== 5/5 Registro del modelo ==")
        version, nuevo = registro.registrar(Path(ARTEFACTOS / "modelo.joblib"), metricas, informe)
        print(f"Versión {version}: {'registrada como candidato' if nuevo else 'ya existía en el registro (sin cambios)'}")
    else:
        print("\n== 5/5 Registro omitido (--sin-registro) ==")
    return 0
