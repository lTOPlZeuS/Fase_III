"""Configuración por variables de entorno (12-factor). Ver .env.example."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _lista(valor: str) -> list[str]:
    return [v.strip() for v in valor.split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "local"))
    model_path: str = field(default_factory=lambda: os.getenv(
        "MODEL_PATH", str(BASE_DIR / "ml" / "artefactos" / "modelo.joblib")))
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", str(BASE_DIR / "data" / "auditoria.db")))
    cors_origins: list[str] = field(default_factory=lambda: _lista(os.getenv(
        "CORS_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080")))
    umbral_confianza: float = field(default_factory=lambda: float(os.getenv("CONFIDENCE_THRESHOLD", "0.60")))
    max_body_bytes: int = field(default_factory=lambda: int(os.getenv("MAX_BODY_BYTES", str(5 * 1024 * 1024))))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    alerta_aceptacion: float = field(default_factory=lambda: float(os.getenv("ACCEPTANCE_ALERT", "0.98")))


def get_settings() -> Settings:
    return Settings()
