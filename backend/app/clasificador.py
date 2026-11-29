"""Modelo de sugerencia de fracción arancelaria.

Es un clasificador de texto (TF-IDF de palabras y de n-gramas de caracteres +
regresión logística multinomial). En el prototipo sustituye al componente de IA
generativa con RAG descrito en el business case: la interfaz `ClasificadorBase`
permite cambiar el motor (por ejemplo, un LLM empresarial) sin tocar la API
(mitigación del riesgo R8, dependencia de proveedor).

El modelo nunca decide: devuelve sugerencias con confianza y justificación, y
marca cuándo la partida debe escalarse al glosador.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

from . import catalogo

_TOKEN = re.compile(r"[a-z]{3,}")
# Palabras vacías que no aportan a la justificación mostrada al analista
_VACIAS = {"de", "la", "el", "los", "las", "para", "con", "y", "en", "por", "del", "al", "a",
           "for", "with", "the", "of", "and", "in", "to"}


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos y con espacios colapsados."""
    texto = unicodedata.normalize("NFKD", str(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower()
    return re.sub(r"\s+", " ", texto).strip()


def construir_pipeline(seed: int = 42, c: float = 8.0, palabras_ngram: tuple[int, int] = (1, 2),
                       caracteres_ngram: tuple[int, int] = (3, 5), caracteres_min_df: int = 2,
                       max_iter: int = 3000) -> Pipeline:
    """Construye el pipeline de sklearn. Los valores por defecto reproducen la Fase II;
    el pipeline de MLOps los toma de ml/params.yaml para que cada cambio sea trazable."""
    features = FeatureUnion([
        ("palabras", TfidfVectorizer(preprocessor=normalizar, ngram_range=tuple(palabras_ngram),
                                     min_df=1, sublinear_tf=True)),
        ("caracteres", TfidfVectorizer(preprocessor=normalizar, analyzer="char_wb",
                                       ngram_range=tuple(caracteres_ngram), min_df=caracteres_min_df,
                                       sublinear_tf=True)),
    ])
    modelo = LogisticRegression(C=c, max_iter=max_iter, random_state=seed)
    return Pipeline([("features", features), ("modelo", modelo)])


@dataclass
class Sugerencia:
    fraccion: str
    descripcion: str
    confianza: float

    def to_dict(self) -> dict:
        return {"fraccion": self.fraccion, "descripcion": self.descripcion,
                "confianza": round(self.confianza, 4)}


@dataclass
class ResultadoClasificacion:
    sugerencias: list[Sugerencia]
    cobertura_vocabulario: float
    terminos_clave: list[str]
    escalar_a_glosador: bool
    motivos_escalamiento: list[str]
    sensible: bool
    rrna: list[str]

    @property
    def principal(self) -> Sugerencia:
        return self.sugerencias[0]

    def to_dict(self) -> dict:
        return {
            "fraccion_sugerida": self.principal.fraccion,
            "descripcion_tarifa": self.principal.descripcion,
            "confianza": round(self.principal.confianza, 4),
            "alternativas": [s.to_dict() for s in self.sugerencias[1:]],
            "justificacion": {
                "terminos_clave": self.terminos_clave,
                "cobertura_vocabulario": round(self.cobertura_vocabulario, 3),
                "fuente": "Modelo entrenado con historial de clasificaciones (sintético en el prototipo)",
            },
            "sensible": self.sensible,
            "rrna_esperadas": self.rrna,
            "escalar_a_glosador": self.escalar_a_glosador,
            "motivos_escalamiento": self.motivos_escalamiento,
            "decision": "PENDIENTE_REVISION_HUMANA",
        }


class ClasificadorBase(Protocol):
    def clasificar(self, descripcion: str, top_k: int = 3) -> ResultadoClasificacion: ...
    def info(self) -> dict: ...
    def identidad(self) -> dict: ...


class ClasificadorLocal:
    """Motor local basado en scikit-learn (sin enviar datos a terceros)."""

    def __init__(self, ruta_modelo: str | Path, umbral_confianza: float | None = None,
                 margen_minimo: float | None = None, cobertura_minima: float | None = None):
        ruta = Path(ruta_modelo)
        artefacto = joblib.load(ruta)
        self.sha256: str = hashlib.sha256(ruta.read_bytes()).hexdigest()
        self.pipeline: Pipeline = artefacto["pipeline"]
        self.metricas: dict = artefacto.get("metricas", {})
        self.version: str = artefacto.get("version", "desconocida")
        self.linaje: dict = artefacto.get("linaje", {})
        self.referencia_deriva: dict | None = artefacto.get("referencia_deriva")
        # Consistencia entrenamiento-servicio: si no se fuerza por configuración, el servicio
        # usa exactamente la política de escalamiento con la que el modelo fue evaluado y aprobado.
        politica = artefacto.get("escalamiento", {})
        self.umbral_confianza = umbral_confianza if umbral_confianza is not None \
            else politica.get("umbral_confianza", 0.60)
        self.margen_minimo = margen_minimo if margen_minimo is not None \
            else politica.get("margen_minimo", 0.15)
        self.cobertura_minima = cobertura_minima if cobertura_minima is not None \
            else politica.get("cobertura_minima", 0.34)
        # Una variable de entorno que fuerza un valor distinto al aprobado rompe la consistencia entrenamiento-servicio:
        # se declara (info, monitoreo, auditoría y métricas) en vez de aplicarse en silencio.
        self.politica_sobrescrita: dict[str, dict[str, float]] = {
            campo: {"aprobada": politica[campo], "en_servicio": valor}
            for campo, valor in (("umbral_confianza", self.umbral_confianza), ("margen_minimo", self.margen_minimo),
                                 ("cobertura_minima", self.cobertura_minima))
            if campo in politica and abs(valor - politica[campo]) > 1e-9
        }
        if self.politica_sobrescrita:
            logging.getLogger("pedimento_seguro").warning(json.dumps(
                {"evento": "politica_sobrescrita", "version": self.version, "diferencias": self.politica_sobrescrita}))
        union: FeatureUnion = self.pipeline.named_steps["features"]
        self._vec_palabras: TfidfVectorizer = dict(union.transformer_list)["palabras"]
        self._vocab = set(self._vec_palabras.vocabulary_)
        self._lr: LogisticRegression = self.pipeline.named_steps["modelo"]
        self._n_palabras = len(self._vec_palabras.vocabulary_)
        self._nombres = np.array(self._vec_palabras.get_feature_names_out())

    # -- utilidades -------------------------------------------------------
    def _cobertura(self, texto: str) -> float:
        tokens = _TOKEN.findall(normalizar(texto))
        if not tokens:
            return 0.0
        return sum(t in self._vocab for t in tokens) / len(tokens)

    def _terminos_clave(self, texto: str, clase_idx: int, n: int = 5) -> list[str]:
        x = self._vec_palabras.transform([texto])
        coef = self._lr.coef_[clase_idx, : self._n_palabras]
        contrib = x.multiply(coef).toarray().ravel()
        orden = np.argsort(contrib)[::-1]
        terminos: list[str] = []
        for i in orden:
            if contrib[i] <= 0 or len(terminos) >= n:
                break
            nombre = str(self._nombres[i])
            if all(t in _VACIAS for t in nombre.split()):
                continue
            terminos.append(nombre)
        return terminos

    # -- API pública ------------------------------------------------------
    def clasificar(self, descripcion: str, top_k: int = 3) -> ResultadoClasificacion:
        top_k = max(1, min(int(top_k), 5))
        proba = self.pipeline.predict_proba([descripcion])[0]
        clases = self._lr.classes_
        orden = np.argsort(proba)[::-1][:top_k]
        sugerencias = []
        for i in orden:
            fr = catalogo.obtener(str(clases[i]))
            sugerencias.append(Sugerencia(str(clases[i]), fr.descripcion if fr else "", float(proba[i])))

        principal = sugerencias[0]
        segunda = float(proba[orden[1]]) if len(orden) > 1 else 0.0
        cobertura = self._cobertura(descripcion)
        fr = catalogo.obtener(principal.fraccion)

        motivos: list[str] = []
        if principal.confianza < self.umbral_confianza:
            motivos.append(f"Confianza {principal.confianza:.1%} menor al umbral de {self.umbral_confianza * 100:g}%")
        if principal.confianza - segunda < self.margen_minimo:
            motivos.append("Dos fracciones con probabilidad similar (margen estrecho)")
        if cobertura < self.cobertura_minima:
            motivos.append("Descripción con vocabulario desconocido: posible mercancía fuera del catálogo")
        if fr and fr.sensible:
            motivos.append("Fracción de sector sensible: revisión obligatoria del glosador")

        return ResultadoClasificacion(
            sugerencias=sugerencias,
            cobertura_vocabulario=cobertura,
            terminos_clave=self._terminos_clave(descripcion, int(orden[0])),
            escalar_a_glosador=bool(motivos),
            motivos_escalamiento=motivos,
            sensible=bool(fr and fr.sensible),
            rrna=list(fr.rrna) if fr else [],
        )

    def identidad(self) -> dict:
        """Identificador corto del modelo en servicio; se guarda en cada registro de auditoría."""
        return {"version": self.version, "sha256": self.sha256[:16], "huella": self.linaje.get("huella"),
                "politica_sobrescrita": bool(self.politica_sobrescrita)}

    def info(self) -> dict:
        return {
            "motor": "local-sklearn",
            "algoritmo": "TF-IDF (palabras 1-2 + caracteres 3-5) + regresión logística",
            "version": self.version,
            "sha256": self.sha256,
            "linaje": self.linaje,
            "clases": len(self._lr.classes_),
            "umbral_confianza": self.umbral_confianza,
            "margen_minimo": self.margen_minimo,
            "cobertura_minima": self.cobertura_minima,
            "politica_sobrescrita": self.politica_sobrescrita,
            "metricas": self.metricas,
        }
