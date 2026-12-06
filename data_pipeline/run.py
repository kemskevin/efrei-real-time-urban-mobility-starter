"""Orchestration d'un passage du pipeline : Extract -> Transform -> Load.

Chargement :
  1. Cassandra  : historique (une ligne par véhicule et par snapshot) ;
  2. PostgreSQL : état courant des véhicules + ligne ingestion_runs, qui
     enregistre le statut FINAL du passage (d'où l'ordre : Cassandra d'abord).

Statut d'un passage :
  success : tout est chargé ;
  partial : état courant à jour mais historique Cassandra non écrit ;
  failed  : véhicules non récupérés ou PostgreSQL indisponible.

Lancement :  python -m data_pipeline.run
Code retour : 0 si success, 1 sinon (un CronJob Kubernetes voit l'échec).
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

import pandas as pd

from data_pipeline import extract
from data_pipeline.config import Settings, load_settings
from data_pipeline.load_cassandra import CassandraLoader
from data_pipeline.load_postgres import PostgresLoader
from data_pipeline.loading import LoadError
from data_pipeline.transform import transform_vehicles, transform_weather

logger = logging.getLogger(__name__)

STATUS_SUCCESS = "success"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"


class RunStore(Protocol):
    """Ce que le pipeline attend du stockage PostgreSQL (remplaçable en test)."""

    def save_run(self, summary: dict[str, Any], vehicles: Optional[pd.DataFrame] = None) -> int: ...


class SnapshotStore(Protocol):
    """Ce que le pipeline attend du stockage Cassandra (remplaçable en test)."""

    def save_snapshots(self, vehicles: pd.DataFrame, snapshot_ts: datetime) -> int: ...


def run_pipeline(
    settings: Optional[Settings] = None,
    snapshot_ts: Optional[datetime] = None,
    postgres: Optional[RunStore] = None,
    cassandra: Optional[SnapshotStore] = None,
) -> dict[str, Any]:
    """Exécute un passage complet et renvoie son résumé (jamais d'exception).

    Sans `postgres` / `cassandra`, le passage s'arrête après la transformation
    (utile pour tester l'extraction et la transformation seules).
    """
    settings = settings or load_settings()
    snapshot_ts = snapshot_ts or datetime.now(timezone.utc)
    started = time.monotonic()

    summary: dict[str, Any] = {
        "run_id": None,
        "ingested_at": snapshot_ts,
        "status": STATUS_FAILED,
        "error": None,
        "vehicle_count": 0,
        "received": 0,
        "rejected": 0,
        "duplicates_removed": 0,
        "available_count": 0,
        "avg_battery": None,
        "avg_range_km": None,
        "critical_count": 0,
        "snapshots_written": 0,
        **transform_weather(None),
    }

    try:
        raw_vehicles = extract.fetch_vehicles(settings.retry_attempts, settings.retry_base_delay_s)
    except extract.ExtractionError as exc:
        logger.error("Passage interrompu : %s", exc)
        summary["error"] = str(exc)
        _record_run(postgres, summary, None, started)
        return summary

    vehicle_types = extract.fetch_vehicle_types(settings.retry_attempts, settings.retry_base_delay_s)
    weather = extract.fetch_weather(
        settings.weather_latitude,
        settings.weather_longitude,
        settings.retry_attempts,
        settings.retry_base_delay_s,
    )

    result = transform_vehicles(raw_vehicles, vehicle_types, snapshot_ts)
    vehicles = result.vehicles

    summary.update(transform_weather(weather))
    summary.update(
        status=STATUS_SUCCESS,
        vehicle_count=result.valid,
        received=result.received,
        rejected=result.rejected,
        duplicates_removed=result.duplicates_removed,
        available_count=int(vehicles["is_available"].sum()),
        avg_battery=_mean(vehicles["battery_pct"]),
        avg_range_km=_mean(vehicles["range_km"]),
        critical_count=int((vehicles["battery_level"] == "critique").sum()),
    )

    # 1. Historique (Cassandra) : un échec n'empêche pas de mettre à jour l'état courant
    if cassandra is not None:
        try:
            summary["snapshots_written"] = cassandra.save_snapshots(vehicles, snapshot_ts)
        except LoadError as exc:
            logger.error("Historique non enregistré : %s", exc)
            summary.update(status=STATUS_PARTIAL, error=str(exc))

    # 2. État courant + journal (PostgreSQL), avec le statut final du passage
    _record_run(postgres, summary, vehicles, started)
    return summary


def _record_run(
    postgres: Optional[RunStore],
    summary: dict[str, Any],
    vehicles: Optional[pd.DataFrame],
    started: float,
) -> None:
    """Enregistre le passage dans PostgreSQL ; un échec rend le passage « failed »."""
    summary["duration_s"] = round(time.monotonic() - started, 2)
    if postgres is None:
        return
    try:
        summary["run_id"] = postgres.save_run(summary, vehicles)
    except LoadError as exc:
        logger.error("Passage non enregistré : %s", exc)
        summary["status"] = STATUS_FAILED
        summary["error"] = "; ".join(filter(None, [summary["error"], str(exc)]))
    summary["duration_s"] = round(time.monotonic() - started, 2)


def _mean(series) -> Optional[float]:
    """Moyenne arrondie à 0,1 ; None si aucune valeur exploitable."""
    value = series.mean()
    return None if math.isnan(value) else round(float(value), 1)


def format_summary(summary: dict[str, Any]) -> str:
    """Mise en forme lisible du résumé pour la console / les logs."""
    run_id = summary.get("run_id")
    lines = [
        f"Passage du {summary['ingested_at']:%Y-%m-%d %H:%M:%S} UTC : {summary['status'].upper()}"
        + (f" (run_id {run_id})" if run_id is not None else ""),
    ]
    if summary["error"]:
        lines.append(f"  Erreur : {summary['error']}")
    if summary.get("received"):
        lines += [
            f"  Véhicules : {summary['received']} reçus, {summary['vehicle_count']} valides, "
            f"{summary['rejected']} rejetés, {summary['duplicates_removed']} doublons",
            f"  Disponibles : {summary['available_count']}  |  Critiques (< 20 %) : {summary['critical_count']}",
            f"  Batterie moyenne : {summary['avg_battery']} %  |  Autonomie moyenne : {summary['avg_range_km']} km",
            f"  Historique Cassandra : {summary.get('snapshots_written', 0)} ligne(s)",
        ]
        if summary["temperature_c"] is None:
            lines.append("  Météo : indisponible")
        else:
            lines.append(
                f"  Météo : {summary['temperature_c']} °C, {summary['humidity_pct']} % d'humidité, "
                f"{summary['precipitation_mm']} mm, vent {summary['wind_kmh']} km/h"
            )
    lines.append(f"  Durée : {summary['duration_s']} s")
    return "\n".join(lines)


def build_stores(settings: Settings) -> tuple[PostgresLoader, CassandraLoader]:
    """Crée les deux chargeurs à partir de la configuration (aucune connexion ici)."""
    return PostgresLoader.from_settings(settings), CassandraLoader.from_settings(settings)


def main() -> int:
    settings = load_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    postgres, cassandra = build_stores(settings)
    try:
        summary = run_pipeline(settings, postgres=postgres, cassandra=cassandra)
    finally:
        cassandra.close()
    print(format_summary(summary))
    return 0 if summary["status"] == STATUS_SUCCESS else 1


if __name__ == "__main__":  # pragma: no cover  (point d'entrée, testé via main())
    raise SystemExit(main())
