"""Orchestration d'un passage du pipeline : Extract -> Transform -> (Load).

Version provisoire : le chargement dans PostgreSQL et Cassandra arrivera
à l'étape 3.3. Pour l'instant, le passage produit un résumé (le futur
contenu de la table ingestion_runs) et l'affiche.

Lancement :  python -m data_pipeline.run
Code retour : 0 si succès, 1 si échec (utile pour un CronJob Kubernetes).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

from data_pipeline import extract
from data_pipeline.config import Settings, load_settings
from data_pipeline.transform import transform_vehicles, transform_weather

logger = logging.getLogger(__name__)

STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"


def run_pipeline(
    settings: Optional[Settings] = None,
    snapshot_ts: Optional[datetime] = None,
) -> dict[str, Any]:
    """Exécute un passage complet et renvoie son résumé (jamais d'exception)."""
    settings = settings or load_settings()
    snapshot_ts = snapshot_ts or datetime.now(timezone.utc)
    started = time.monotonic()

    summary: dict[str, Any] = {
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
        **transform_weather(None),
    }

    try:
        raw_vehicles = extract.fetch_vehicles(settings.retry_attempts, settings.retry_base_delay_s)
    except extract.ExtractionError as exc:
        logger.error("Passage interrompu : %s", exc)
        summary["error"] = str(exc)
        summary["duration_s"] = round(time.monotonic() - started, 2)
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

    # TODO 3.3 : load_postgres(...) et load_cassandra(...) ici.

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
        duration_s=round(time.monotonic() - started, 2),
    )
    return summary


def _mean(series) -> Optional[float]:
    """Moyenne arrondie à 0,1 ; None si aucune valeur exploitable."""
    value = series.mean()
    return None if value != value else round(float(value), 1)   # NaN != NaN


def format_summary(summary: dict[str, Any]) -> str:
    """Mise en forme lisible du résumé pour la console / les logs."""
    lines = [
        f"Passage du {summary['ingested_at']:%Y-%m-%d %H:%M:%S} UTC : {summary['status'].upper()}",
    ]
    if summary["status"] == STATUS_FAILED:
        lines.append(f"  Erreur : {summary['error']}")
    else:
        lines += [
            f"  Véhicules : {summary['received']} reçus, {summary['vehicle_count']} valides, "
            f"{summary['rejected']} rejetés, {summary['duplicates_removed']} doublons",
            f"  Disponibles : {summary['available_count']}  |  Critiques (< 20 %) : {summary['critical_count']}",
            f"  Batterie moyenne : {summary['avg_battery']} %  |  Autonomie moyenne : {summary['avg_range_km']} km",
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


def main() -> int:
    settings = load_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    summary = run_pipeline(settings)
    print(format_summary(summary))
    return 0 if summary["status"] == STATUS_SUCCESS else 1


if __name__ == "__main__":  # pragma: no cover  (point d'entrée, testé via main())
    raise SystemExit(main())
