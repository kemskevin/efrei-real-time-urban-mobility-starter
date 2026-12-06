"""Chargement PostgreSQL : journal des passages + état courant des véhicules.

Un passage = UNE transaction :
  1. création des tables si besoin (schema.sql, idempotent) ;
  2. insertion de la ligne ingestion_runs (récupère run_id) ;
  3. UPSERT de chaque véhicule dans vehicles_current ;
  4. suppression des véhicules absents du dernier flux.
Si une étape échoue, tout est annulé (rollback) : la table vehicles_current
n'est jamais à moitié mise à jour.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd
import psycopg
from psycopg.conninfo import make_conninfo

from data_pipeline.config import Settings
from data_pipeline.loading import LoadError, dataframe_rows, to_python

logger = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "database" / "postgres" / "schema.sql"

RUN_COLUMNS = (
    "ingested_at", "status", "error", "received", "vehicle_count", "rejected",
    "duplicates_removed", "available_count", "critical_count", "avg_battery",
    "avg_range_km", "weather_time", "temperature_c", "humidity_pct",
    "precipitation_mm", "wind_kmh", "snapshots_written", "duration_s",
)

VEHICLE_COLUMNS = (
    "vehicle_id", "vehicle_type", "form_factor", "propulsion_type", "lat", "lon",
    "battery_pct", "range_km", "is_disabled", "is_reserved", "is_available",
    "battery_level", "last_reported", "data_age_min", "snapshot_ts",
)

# Requêtes écrites en toutes lettres (jamais construites par formatage de chaîne) :
# les valeurs passent uniquement par les paramètres %s / %(nom)s -> pas d'injection SQL.
INSERT_RUN = """
INSERT INTO ingestion_runs (
    ingested_at, status, error, received, vehicle_count, rejected,
    duplicates_removed, available_count, critical_count, avg_battery,
    avg_range_km, weather_time, temperature_c, humidity_pct,
    precipitation_mm, wind_kmh, snapshots_written, duration_s
) VALUES (
    %(ingested_at)s, %(status)s, %(error)s, %(received)s, %(vehicle_count)s, %(rejected)s,
    %(duplicates_removed)s, %(available_count)s, %(critical_count)s, %(avg_battery)s,
    %(avg_range_km)s, %(weather_time)s, %(temperature_c)s, %(humidity_pct)s,
    %(precipitation_mm)s, %(wind_kmh)s, %(snapshots_written)s, %(duration_s)s
) RETURNING run_id
"""

UPSERT_VEHICLE = """
INSERT INTO vehicles_current (
    vehicle_id, vehicle_type, form_factor, propulsion_type, lat, lon,
    battery_pct, range_km, is_disabled, is_reserved, is_available,
    battery_level, last_reported, data_age_min, snapshot_ts, run_id
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (vehicle_id) DO UPDATE SET
    vehicle_type = EXCLUDED.vehicle_type,
    form_factor = EXCLUDED.form_factor,
    propulsion_type = EXCLUDED.propulsion_type,
    lat = EXCLUDED.lat,
    lon = EXCLUDED.lon,
    battery_pct = EXCLUDED.battery_pct,
    range_km = EXCLUDED.range_km,
    is_disabled = EXCLUDED.is_disabled,
    is_reserved = EXCLUDED.is_reserved,
    is_available = EXCLUDED.is_available,
    battery_level = EXCLUDED.battery_level,
    last_reported = EXCLUDED.last_reported,
    data_age_min = EXCLUDED.data_age_min,
    snapshot_ts = EXCLUDED.snapshot_ts,
    run_id = EXCLUDED.run_id
"""

# Véhicules qui n'étaient pas dans le dernier flux (retirés, en maintenance…)
DELETE_STALE = "DELETE FROM vehicles_current WHERE run_id <> %s"


def run_row(summary: dict[str, Any]) -> dict[str, Any]:
    """Valeurs de la ligne ingestion_runs à partir du résumé du passage."""
    return {column: to_python(summary.get(column)) for column in RUN_COLUMNS}


def load_schema() -> str:
    return SCHEMA_FILE.read_text(encoding="utf-8")


class PostgresLoader:
    """Écrit un passage dans PostgreSQL. La connexion est ouverte à chaque passage."""

    def __init__(self, conninfo: str, connect: Callable[..., Any] = psycopg.connect):
        self._conninfo = conninfo
        self._connect = connect

    @classmethod
    def from_settings(cls, settings: Settings) -> "PostgresLoader":
        conninfo = make_conninfo(
            host=settings.postgres_host,
            port=settings.postgres_port,
            dbname=settings.postgres_db,
            user=settings.postgres_user,
            password=settings.postgres_password,
            connect_timeout=10,
            application_name="mobility-etl",
        )
        return cls(conninfo)

    def save_run(self, summary: dict[str, Any], vehicles: Optional[pd.DataFrame] = None) -> int:
        """Enregistre le passage (et l'état courant si des véhicules sont fournis).

        Renvoie le run_id. Lève LoadError si PostgreSQL est indisponible ou refuse les données.
        """
        try:
            # « with connexion » : COMMIT si le bloc réussit, ROLLBACK sinon
            with self._connect(self._conninfo) as conn, conn.cursor() as cur:
                cur.execute(load_schema())
                cur.execute(INSERT_RUN, run_row(summary))
                run_id = cur.fetchone()[0]
                written = self._replace_current_state(cur, vehicles, run_id)
        except psycopg.Error as exc:
            raise LoadError(f"PostgreSQL : {exc}") from exc

        logger.info("PostgreSQL : passage %d enregistré, %d véhicule(s) à jour", run_id, written)
        return run_id

    @staticmethod
    def _replace_current_state(cur: Any, vehicles: Optional[pd.DataFrame], run_id: int) -> int:
        """UPSERT des véhicules du flux puis suppression des absents.

        Flux vide ou passage en échec : on conserve l'état précédent plutôt
        que de vider la table (un flux vide est plus probablement une anomalie).
        """
        if vehicles is None or vehicles.empty:
            return 0
        rows = [(*row, run_id) for row in dataframe_rows(vehicles, VEHICLE_COLUMNS)]
        cur.executemany(UPSERT_VEHICLE, rows)
        cur.execute(DELETE_STALE, (run_id,))
        return len(rows)
