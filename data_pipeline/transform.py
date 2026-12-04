"""Transformations du pipeline ETL.

Toutes les fonctions de ce module sont PURES : elles reçoivent des données
et renvoient des données, sans réseau ni base de données. Elles sont donc
faciles à tester (tests/test_transform.py).

Chaque règle est décrite et justifiée dans docs/donnees.md, section 5.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pandas as pd

logger = logging.getLogger(__name__)

# --- Paramètres des règles (docs/donnees.md §5) --------------------------------

# Zone acceptée : Paris + petite couronne (règle 5)
LAT_MIN, LAT_MAX = 48.75, 49.00
LON_MIN, LON_MAX = 2.15, 2.55

# Autonomie maximale si le type de véhicule est inconnu (règle 3)
DEFAULT_MAX_RANGE_M = 100_000

# Seuils de batterie en % (règle 9, fixés par le cahier des charges)
CRITICAL_THRESHOLD = 20
LOW_THRESHOLD = 40

UNKNOWN = "inconnu"

# Colonnes du flux brut free_bike_status dont on a besoin (règle 1)
RAW_COLUMNS = [
    "bike_id",
    "vehicle_type_id",
    "lat",
    "lon",
    "current_fuel_percent",
    "current_range_meters",
    "is_disabled",
    "is_reserved",
    "last_reported",
]

# Schéma de sortie (docs/donnees.md §5.1)
OUTPUT_COLUMNS = [
    "vehicle_id",
    "vehicle_type",
    "form_factor",
    "propulsion_type",
    "lat",
    "lon",
    "battery_pct",
    "range_km",
    "is_disabled",
    "is_reserved",
    "is_available",
    "battery_level",
    "last_reported",
    "data_age_min",
    "snapshot_ts",
]


@dataclass
class TransformResult:
    """Résultat de la transformation : les données propres + les compteurs
    qui alimentent le résumé du passage (table ingestion_runs)."""

    vehicles: pd.DataFrame
    received: int
    rejected: int
    duplicates_removed: int

    @property
    def valid(self) -> int:
        return len(self.vehicles)


# --- Règles unitaires ----------------------------------------------------------


def normalize_battery(series: pd.Series) -> pd.Series:
    """Règle 2 — ratio GBFS [0, 1] -> pourcentage [0, 100], arrondi à 0,1.

    Valeur hors de [0, 1] ou non numérique -> NaN : on rend l'anomalie
    visible au lieu de la corriger en silence.
    """
    values = pd.to_numeric(series, errors="coerce")
    values = values.where(values.between(0, 1))
    return (values * 100).round(1)


def range_to_km(series: pd.Series, max_range_m: Any = DEFAULT_MAX_RANGE_M) -> pd.Series:
    """Règle 3 — mètres -> kilomètres, arrondi à 0,1.

    `max_range_m` peut être un nombre ou une Series alignée (autonomie
    maximale du type de chaque véhicule). Négatif, au-delà du maximum ou
    non numérique -> NaN.
    """
    values = pd.to_numeric(series, errors="coerce")
    values = values.where((values >= 0) & (values <= max_range_m))
    return (values / 1000).round(1)


def parse_last_reported(series: pd.Series) -> pd.Series:
    """Règle 4 — timestamp Unix en secondes -> datetime UTC (NaT si invalide)."""
    seconds = pd.to_numeric(series, errors="coerce")
    return pd.to_datetime(seconds, unit="s", utc=True)


def compute_data_age_min(last_reported: pd.Series, snapshot_ts: datetime) -> pd.Series:
    """Règle 4 — âge de la donnée en minutes au moment de la collecte."""
    age = (pd.Timestamp(snapshot_ts) - last_reported).dt.total_seconds() / 60
    return age.round(1)


def filter_valid_coordinates(df: pd.DataFrame) -> pd.DataFrame:
    """Règle 5 — supprime les lignes sans position valide dans la zone Paris."""
    lat = pd.to_numeric(df["lat"], errors="coerce")
    lon = pd.to_numeric(df["lon"], errors="coerce")
    valid = lat.between(LAT_MIN, LAT_MAX) & lon.between(LON_MIN, LON_MAX)
    rejected = int((~valid).sum())
    if rejected:
        logger.warning("%d véhicule(s) rejeté(s) : coordonnées absentes ou hors zone", rejected)
    result = df.loc[valid].copy()
    result["lat"] = lat[valid]
    result["lon"] = lon[valid]
    return result


def deduplicate(df: pd.DataFrame) -> pd.DataFrame:
    """Règle 6 — un seul enregistrement par vehicle_id : le plus récent."""
    return (
        df.sort_values("last_reported", ascending=False, na_position="last")
        .drop_duplicates(subset="vehicle_id", keep="first")
        .sort_index()
    )


def clean_bool(series: pd.Series) -> pd.Series:
    """Règle 7 — booléen manquant -> False."""
    return series.astype("boolean").fillna(False).astype(bool)


def compute_availability(df: pd.DataFrame) -> pd.Series:
    """Règle 8 — disponible = ni désactivé, ni réservé (estimation, cf. doc §6)."""
    return ~df["is_disabled"] & ~df["is_reserved"]


def battery_level(pct: Optional[float]) -> str:
    """Règle 9 — niveau de batterie à partir du pourcentage."""
    if pct is None or pd.isna(pct):
        return UNKNOWN
    if pct < CRITICAL_THRESHOLD:
        return "critique"
    if pct < LOW_THRESHOLD:
        return "faible"
    return "correct"


def index_vehicle_types(vehicle_types: Optional[list[dict[str, Any]]]) -> pd.DataFrame:
    """Règle 10 — référentiel des types, indexé par vehicle_type_id."""
    columns = ["form_factor", "propulsion_type", "max_range_meters"]
    rows = [vt for vt in (vehicle_types or []) if isinstance(vt, dict) and vt.get("vehicle_type_id")]
    if not rows:
        return pd.DataFrame(columns=columns).rename_axis("vehicle_type_id")
    return pd.DataFrame(rows).set_index("vehicle_type_id").reindex(columns=columns)


# --- Orchestration de la transformation des véhicules --------------------------


def transform_vehicles(
    raw_vehicles: list[dict[str, Any]],
    vehicle_types: Optional[list[dict[str, Any]]] = None,
    snapshot_ts: Optional[datetime] = None,
) -> TransformResult:
    """Applique les règles 1 à 11 au flux free_bike_status.

    raw_vehicles  : liste brute renvoyée par l'API (data.bikes)
    vehicle_types : liste brute du flux vehicle_types (peut être vide/None)
    snapshot_ts   : horodatage UTC de la collecte (par défaut : maintenant)
    """
    snapshot_ts = snapshot_ts or datetime.now(timezone.utc)
    received = len(raw_vehicles)

    if received == 0:
        logger.warning("Flux véhicules vide")
        return TransformResult(pd.DataFrame(columns=OUTPUT_COLUMNS), 0, 0, 0)

    # Règle 1 : colonnes utiles uniquement (absentes -> créées vides)
    df = pd.DataFrame(raw_vehicles).reindex(columns=RAW_COLUMNS)
    df = df.rename(columns={"bike_id": "vehicle_id", "vehicle_type_id": "vehicle_type"})
    df = df[df["vehicle_id"].notna()]

    # Règle 5 : coordonnées
    before = len(df)
    df = filter_valid_coordinates(df)
    rejected = (received - before) + (before - len(df))

    # Règle 4 : dates (avant le dédoublonnage, qui trie sur last_reported)
    df["last_reported"] = parse_last_reported(df["last_reported"])

    # Règle 6 : doublons
    before = len(df)
    df = deduplicate(df)
    duplicates = before - len(df)
    if duplicates:
        logger.info("%d doublon(s) supprimé(s)", duplicates)

    # Règle 10 : jointure avec le référentiel des types
    types = index_vehicle_types(vehicle_types)
    df = df.join(types, on="vehicle_type")
    df["vehicle_type"] = df["vehicle_type"].fillna(UNKNOWN)
    df["form_factor"] = df["form_factor"].fillna(UNKNOWN)
    df["propulsion_type"] = df["propulsion_type"].fillna(UNKNOWN)
    max_range = pd.to_numeric(df["max_range_meters"], errors="coerce").fillna(DEFAULT_MAX_RANGE_M)

    # Règles 2 et 3 : batterie et autonomie
    df["battery_pct"] = normalize_battery(df["current_fuel_percent"])
    df["range_km"] = range_to_km(df["current_range_meters"], max_range)

    # Règles 7, 8, 9 : états et niveaux
    df["is_disabled"] = clean_bool(df["is_disabled"])
    df["is_reserved"] = clean_bool(df["is_reserved"])
    df["is_available"] = compute_availability(df)
    df["battery_level"] = df["battery_pct"].map(battery_level)

    # Règles 4 et 11 : fraîcheur et horodatage de la collecte
    df["snapshot_ts"] = pd.Timestamp(snapshot_ts)
    df["data_age_min"] = compute_data_age_min(df["last_reported"], snapshot_ts)

    vehicles = df[OUTPUT_COLUMNS].reset_index(drop=True)
    logger.info(
        "Transformation : %d reçus, %d valides, %d rejetés, %d doublons",
        received, len(vehicles), rejected, duplicates,
    )
    return TransformResult(vehicles, received, rejected, duplicates)


# --- Météo ---------------------------------------------------------------------


def _to_float(value: Any) -> Optional[float]:
    """Convertit en float ; None si absent ou non numérique."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def transform_weather(payload: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Réponse Open-Meteo -> champs stockés dans ingestion_runs (doc §5.2).

    `current.time` est une heure locale sans fuseau : on la convertit en UTC
    avec `utc_offset_seconds`. Météo absente -> tous les champs à None.
    """
    current = (payload or {}).get("current") or {}

    weather_time = None
    raw_time = current.get("time")
    if raw_time:
        try:
            local = datetime.fromisoformat(raw_time)
            offset = int(payload.get("utc_offset_seconds") or 0)
            weather_time = (local - timedelta(seconds=offset)).replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            logger.warning("Heure météo illisible : %r", raw_time)

    return {
        "weather_time": weather_time,
        "temperature_c": _to_float(current.get("temperature_2m")),
        "humidity_pct": _to_float(current.get("relative_humidity_2m")),
        "precipitation_mm": _to_float(current.get("precipitation")),
        "wind_kmh": _to_float(current.get("wind_speed_10m")),
    }
