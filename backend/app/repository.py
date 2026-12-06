"""Repositories : les SEULES fonctions qui parlent aux bases (SQL / CQL).

Les routers ne connaissent que ces classes ; en test, on les remplace par des
faux (app.dependency_overrides) sans base de données.

Filtres optionnels sans construire de requête dynamique : chaque condition
s'écrit « (%(param)s IS NULL OR colonne >= %(param)s) ». Un filtre absent vaut
NULL et la condition est vraie. La requête reste un texte fixe ; les valeurs
passent uniquement en paramètres -> pas d'injection SQL possible.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from backend.app.database import CassandraDatabase, PostgresDatabase
from backend.app.schemas import VehicleFilters

LIST_VEHICLES = """
SELECT vehicle_id, vehicle_type, form_factor, propulsion_type, lat, lon, battery_pct,
       range_km, is_disabled, is_reserved, is_available, battery_level, last_reported,
       data_age_min, snapshot_ts, count(*) OVER () AS total
  FROM vehicles_current
 WHERE (%(battery_min)s::real IS NULL OR battery_pct >= %(battery_min)s::real)
   AND (%(battery_max)s::real IS NULL OR battery_pct <= %(battery_max)s::real)
   AND (%(range_min)s::real IS NULL OR range_km >= %(range_min)s::real)
   AND (%(available)s::boolean IS NULL OR is_available = %(available)s::boolean)
   AND (%(vehicle_type)s::text IS NULL OR vehicle_type = %(vehicle_type)s::text)
   AND (%(battery_level)s::text IS NULL OR battery_level = %(battery_level)s::text)
 ORDER BY battery_pct ASC NULLS LAST, vehicle_id
 LIMIT %(limit)s OFFSET %(offset)s
"""

GET_VEHICLE = """
SELECT vehicle_id, vehicle_type, form_factor, propulsion_type, lat, lon, battery_pct,
       range_km, is_disabled, is_reserved, is_available, battery_level, last_reported,
       data_age_min, snapshot_ts
  FROM vehicles_current
 WHERE vehicle_id = %(vehicle_id)s
"""

KPIS = """
SELECT count(*)                                          AS total,
       count(*) FILTER (WHERE is_available)              AS available,
       round(avg(battery_pct)::numeric, 1)::float        AS avg_battery,
       count(*) FILTER (WHERE battery_pct < 20)          AS critical,
       count(*) FILTER (WHERE is_disabled)               AS disabled,
       count(*) FILTER (WHERE is_reserved)               AS reserved,
       round(avg(range_km)::numeric, 1)::float           AS avg_range_km
  FROM vehicles_current
 WHERE (%(battery_min)s::real IS NULL OR battery_pct >= %(battery_min)s::real)
   AND (%(battery_max)s::real IS NULL OR battery_pct <= %(battery_max)s::real)
   AND (%(range_min)s::real IS NULL OR range_km >= %(range_min)s::real)
   AND (%(available)s::boolean IS NULL OR is_available = %(available)s::boolean)
   AND (%(vehicle_type)s::text IS NULL OR vehicle_type = %(vehicle_type)s::text)
   AND (%(battery_level)s::text IS NULL OR battery_level = %(battery_level)s::text)
"""

# Tranches de 10 : width_bucket renvoie 1..10 (11 pour la borne haute exacte -> ramené à 10)
BATTERY_BUCKETS = """
SELECT LEAST(width_bucket(battery_pct, 0, 100, 10), 10) AS bucket, count(*) AS count
  FROM vehicles_current
 WHERE (%(battery_min)s::real IS NULL OR battery_pct >= %(battery_min)s::real)
   AND (%(battery_max)s::real IS NULL OR battery_pct <= %(battery_max)s::real)
   AND (%(range_min)s::real IS NULL OR range_km >= %(range_min)s::real)
   AND (%(available)s::boolean IS NULL OR is_available = %(available)s::boolean)
   AND (%(vehicle_type)s::text IS NULL OR vehicle_type = %(vehicle_type)s::text)
   AND (%(battery_level)s::text IS NULL OR battery_level = %(battery_level)s::text)
 GROUP BY 1
"""

BATTERY_LEVELS = """
SELECT battery_level AS level, count(*) AS count
  FROM vehicles_current
 WHERE (%(battery_min)s::real IS NULL OR battery_pct >= %(battery_min)s::real)
   AND (%(battery_max)s::real IS NULL OR battery_pct <= %(battery_max)s::real)
   AND (%(range_min)s::real IS NULL OR range_km >= %(range_min)s::real)
   AND (%(available)s::boolean IS NULL OR is_available = %(available)s::boolean)
   AND (%(vehicle_type)s::text IS NULL OR vehicle_type = %(vehicle_type)s::text)
   AND (%(battery_level)s::text IS NULL OR battery_level = %(battery_level)s::text)
 GROUP BY 1
"""

RANGE_BUCKETS = """
SELECT LEAST(width_bucket(range_km, 0, 100, 10), 10) AS bucket, count(*) AS count
  FROM vehicles_current
 WHERE (%(battery_min)s::real IS NULL OR battery_pct >= %(battery_min)s::real)
   AND (%(battery_max)s::real IS NULL OR battery_pct <= %(battery_max)s::real)
   AND (%(range_min)s::real IS NULL OR range_km >= %(range_min)s::real)
   AND (%(available)s::boolean IS NULL OR is_available = %(available)s::boolean)
   AND (%(vehicle_type)s::text IS NULL OR vehicle_type = %(vehicle_type)s::text)
   AND (%(battery_level)s::text IS NULL OR battery_level = %(battery_level)s::text)
 GROUP BY 1
"""

VEHICLE_TYPES = """
SELECT vehicle_type, form_factor, propulsion_type, count(*) AS count
  FROM vehicles_current
 GROUP BY 1, 2, 3
 ORDER BY 4 DESC
"""

HISTORY = """
SELECT ingested_at, status, vehicle_count, available_count, critical_count,
       avg_battery, avg_range_km, temperature_c, precipitation_mm, wind_kmh
  FROM ingestion_runs
 WHERE ingested_at >= %(start)s AND ingested_at < %(end)s
 ORDER BY ingested_at
 LIMIT %(limit)s
"""

LATEST_RUN = """
SELECT run_id, ingested_at, status, error, received, vehicle_count, rejected,
       duplicates_removed, snapshots_written, duration_s, weather_time,
       temperature_c, humidity_pct, precipitation_mm, wind_kmh
  FROM ingestion_runs
 ORDER BY run_id DESC
 LIMIT 1
"""

LAST_SUCCESS = """
SELECT max(ingested_at) AS last_success_at
  FROM ingestion_runs
 WHERE status = 'success'
"""

# Cassandra : agrégats par snapshot dans UNE partition (une heure) : requête
# « par clé de partition », exactement ce pour quoi la table est modélisée.
SNAPSHOTS_OF_HOUR = """
SELECT snapshot_ts, count(*) AS vehicles, avg(battery_pct) AS avg_battery,
       min(battery_pct) AS min_battery, max(battery_pct) AS max_battery
  FROM __KEYSPACE__.vehicle_snapshots
 WHERE bucket_hour = ?
 GROUP BY snapshot_ts
"""


class VehicleRepository:
    """Lectures PostgreSQL : état courant, KPI, statistiques, journal des passages."""

    def __init__(self, db: PostgresDatabase):
        self._db = db

    def _all(self, query: str, params: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        with self._db.cursor() as cur:
            cur.execute(query, params or {})
            return cur.fetchall()

    def list_vehicles(self, filters: VehicleFilters, limit: int, offset: int) -> tuple[int, list[dict]]:
        rows = self._all(LIST_VEHICLES, {**filters.as_params(), "limit": limit, "offset": offset})
        total = rows[0]["total"] if rows else 0
        return total, [{k: v for k, v in row.items() if k != "total"} for row in rows]

    def get_vehicle(self, vehicle_id: str) -> Optional[dict[str, Any]]:
        rows = self._all(GET_VEHICLE, {"vehicle_id": vehicle_id})
        return rows[0] if rows else None

    def kpis(self, filters: VehicleFilters) -> dict[str, Any]:
        return self._all(KPIS, filters.as_params())[0]

    def battery_buckets(self, filters: VehicleFilters) -> list[dict[str, Any]]:
        return self._all(BATTERY_BUCKETS, filters.as_params())

    def battery_levels(self, filters: VehicleFilters) -> list[dict[str, Any]]:
        return self._all(BATTERY_LEVELS, filters.as_params())

    def range_buckets(self, filters: VehicleFilters) -> list[dict[str, Any]]:
        return self._all(RANGE_BUCKETS, filters.as_params())

    def vehicle_types(self) -> list[dict[str, Any]]:
        return self._all(VEHICLE_TYPES)

    def history(self, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
        return self._all(HISTORY, {"start": start, "end": end, "limit": limit})

    def latest_run(self) -> Optional[dict[str, Any]]:
        rows = self._all(LATEST_RUN)
        if not rows:
            return None
        return {**rows[0], **self._all(LAST_SUCCESS)[0]}


class SnapshotRepository:
    """Lectures Cassandra : historique détaillé des snapshots."""

    def __init__(self, db: CassandraDatabase):
        self._db = db

    def snapshots_of_hour(self, bucket_hour: str) -> list[dict[str, Any]]:
        rows = self._db.execute(SNAPSHOTS_OF_HOUR, (bucket_hour,))
        # Le pilote renvoie des timestamps sans fuseau : ils sont en UTC
        for row in rows:
            row["snapshot_ts"] = row["snapshot_ts"].replace(tzinfo=timezone.utc)
            if row.get("avg_battery") is not None:      # float Cassandra -> arrondi à 0,1
                row["avg_battery"] = round(row["avg_battery"], 1)
        return sorted(rows, key=lambda row: row["snapshot_ts"])
