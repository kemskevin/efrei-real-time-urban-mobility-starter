"""Configuration du pipeline, lue depuis les variables d'environnement.

Aucune valeur sensible ici : les secrets (mots de passe des bases) seront
injectés par l'environnement (.env en local, Secret Kubernetes en production).
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    weather_latitude: float = 48.8566
    weather_longitude: float = 2.3522
    log_level: str = "INFO"
    retry_attempts: int = 3
    retry_base_delay_s: float = 1.0


def load_settings() -> Settings:
    """Construit la configuration à partir de l'environnement (valeurs par défaut sinon)."""
    return Settings(
        weather_latitude=float(os.getenv("WEATHER_LATITUDE", "48.8566")),
        weather_longitude=float(os.getenv("WEATHER_LONGITUDE", "2.3522")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        retry_attempts=int(os.getenv("ETL_RETRY_ATTEMPTS", "3")),
        retry_base_delay_s=float(os.getenv("ETL_RETRY_BASE_DELAY", "1")),
    )
