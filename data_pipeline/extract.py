"""Extraction : appels aux API Dott (GBFS) et Open-Meteo.

C'est la seule partie du pipeline qui parle au réseau, donc la seule
imprévisible. On la protège par des tentatives répétées avec une attente
croissante (exponential backoff), et on distingue :
  - une source indispensable (véhicules)  -> échec = exception ;
  - des sources secondaires (types, météo) -> échec = valeur vide + log.
Voir docs/donnees.md §7.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional, TypeVar

from starter.api import dott_api, weather_api

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Erreurs considérées comme passagères : elles déclenchent une nouvelle tentative.
RETRYABLE_ERRORS = (dott_api.GBFSError, weather_api.WeatherAPIError)

# Isolé dans une variable pour que les tests puissent le remplacer (pas d'attente réelle).
_sleep = time.sleep


class ExtractionError(RuntimeError):
    """Une source indispensable reste inaccessible après toutes les tentatives."""


def with_retry(
    func: Callable[[], T],
    description: str,
    attempts: int = 3,
    base_delay_s: float = 1.0,
) -> T:
    """Appelle `func` jusqu'à `attempts` fois.

    Attente entre deux tentatives : base, 2 x base, 4 x base… (1 s puis 2 s
    avec les valeurs par défaut). Lève ExtractionError si tout échoue.
    """
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except RETRYABLE_ERRORS as exc:
            if attempt == attempts:
                raise ExtractionError(
                    f"{description} : échec après {attempts} tentative(s) ({exc})"
                ) from exc
            delay = base_delay_s * 2 ** (attempt - 1)
            logger.warning(
                "%s : tentative %d/%d échouée (%s), nouvel essai dans %.0f s",
                description, attempt, attempts, exc, delay,
            )
            _sleep(delay)
    raise ValueError("attempts doit être >= 1")


def fetch_vehicles(attempts: int = 3, base_delay_s: float = 1.0) -> list[dict[str, Any]]:
    """Source indispensable : lève ExtractionError si le flux reste inaccessible."""
    vehicles = with_retry(dott_api.get_vehicles, "Véhicules Dott", attempts, base_delay_s)
    logger.info("Véhicules Dott : %d reçus", len(vehicles))
    return vehicles


def fetch_vehicle_types(attempts: int = 3, base_delay_s: float = 1.0) -> list[dict[str, Any]]:
    """Source secondaire : renvoie [] en cas d'échec (types notés « inconnu »)."""

    def _get() -> list[dict[str, Any]]:
        payload = dott_api.get_feed("vehicle_types")
        types = payload.get("data", {}).get("vehicle_types", [])
        if not isinstance(types, list):
            raise dott_api.GBFSError("Le champ data.vehicle_types est absent ou invalide.")
        return types

    try:
        return with_retry(_get, "Types de véhicules Dott", attempts, base_delay_s)
    except ExtractionError as exc:
        logger.error("%s — les types seront notés « inconnu »", exc)
        return []


def fetch_weather(
    latitude: float,
    longitude: float,
    attempts: int = 3,
    base_delay_s: float = 1.0,
) -> Optional[dict[str, Any]]:
    """Source secondaire : renvoie None en cas d'échec (météo stockée à NULL)."""
    try:
        return with_retry(
            lambda: weather_api.get_current_weather(latitude, longitude),
            "Météo Open-Meteo",
            attempts,
            base_delay_s,
        )
    except ExtractionError as exc:
        logger.error("%s — ingestion poursuivie sans météo", exc)
        return None
