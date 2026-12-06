"""Chargement Cassandra : historique des snapshots de véhicules.

Chaque passage ajoute une ligne par véhicule dans vehicle_snapshots, rangée
dans la partition de son heure (bucket_hour). Les écritures sont envoyées en
parallèle (execute_concurrent) avec des requêtes préparées, au niveau de
cohérence configuré (LOCAL_QUORUM par défaut : 2 réplicas sur 3 doivent
confirmer).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd
from cassandra import ConsistencyLevel, DriverException
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile, NoHostAvailable
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.policies import DCAwareRoundRobinPolicy, TokenAwarePolicy

from data_pipeline.config import Settings
from data_pipeline.loading import LoadError, dataframe_rows

logger = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "database" / "cassandra" / "schema.cql"
IDENTIFIER = re.compile(r"^[A-Za-z]\w{0,47}$")
CONCURRENCY = 64
PROTOCOL_VERSION = 5          # Cassandra 4.1 : évite la renégociation à chaque connexion

SNAPSHOT_COLUMNS = (
    "vehicle_id", "vehicle_type", "lat", "lon", "battery_pct", "range_km",
    "is_disabled", "is_reserved", "is_available", "battery_level", "last_reported",
)

# Nom de table complet (keyspace.table), recommandé avec les requêtes préparées.
# __KEYSPACE__ est remplacé par un identifiant validé (_identifier) ; les valeurs
# passent uniquement par les marqueurs « ? » de la requête préparée.
INSERT_SNAPSHOT = """
INSERT INTO __KEYSPACE__.vehicle_snapshots (
    bucket_hour, snapshot_ts, vehicle_id, vehicle_type, lat, lon, battery_pct,
    range_km, is_disabled, is_reserved, is_available, battery_level, last_reported
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

CASSANDRA_ERRORS = (DriverException, NoHostAvailable, OSError)


def bucket_hour(ts: datetime) -> str:
    """Clé de partition : heure UTC du snapshot, ex. '2026-12-06T14'."""
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")


def _identifier(value: str, what: str) -> str:
    """Refuse tout nom qui n'est pas un identifiant CQL simple (protège le schéma)."""
    if not IDENTIFIER.match(value):
        raise ValueError(f"{what} invalide : {value!r}")
    return value


def schema_statements(cql: str, keyspace: str, dc: str, rf: int, ttl_s: int) -> list[str]:
    """Remplace les marqueurs du fichier .cql et le découpe en instructions."""
    if rf < 1 or ttl_s < 0:
        raise ValueError("Le facteur de réplication doit être >= 1 et le TTL >= 0")
    text = "\n".join(line for line in cql.splitlines() if not line.strip().startswith("--"))
    text = (text.replace("__KEYSPACE__", _identifier(keyspace, "Keyspace"))
                .replace("__DC__", _identifier(dc, "Datacenter"))
                .replace("__RF__", str(int(rf)))
                .replace("__TTL__", str(int(ttl_s))))
    return [statement.strip() for statement in text.split(";") if statement.strip()]


def snapshot_rows(vehicles: pd.DataFrame, snapshot_ts: datetime) -> list[tuple[Any, ...]]:
    """Lignes à insérer : (bucket_hour, snapshot_ts, colonnes du véhicule…)."""
    bucket = bucket_hour(snapshot_ts)
    return [(bucket, snapshot_ts, *row) for row in dataframe_rows(vehicles, SNAPSHOT_COLUMNS)]


class CassandraLoader:
    """Écrit les snapshots dans Cassandra. Connexion ouverte au premier usage."""

    def __init__(
        self,
        hosts: tuple[str, ...],
        port: int = 9042,
        keyspace: str = "mobility",
        dc: str = "dc1",
        rf: int = 1,
        consistency: str = "LOCAL_QUORUM",
        ttl_s: int = 7 * 24 * 3600,
        cluster_factory: Callable[..., Any] = Cluster,
    ):
        self.hosts = hosts
        self.port = port
        self.keyspace = _identifier(keyspace, "Keyspace")
        self.dc = _identifier(dc, "Datacenter")
        self.rf = rf
        self.ttl_s = ttl_s
        self.consistency = ConsistencyLevel.name_to_value[consistency]   # KeyError si inconnu
        self._cluster_factory = cluster_factory
        self._cluster: Optional[Any] = None
        self._session: Optional[Any] = None

    @classmethod
    def from_settings(cls, settings: Settings) -> "CassandraLoader":
        return cls(
            hosts=settings.cassandra_hosts,
            port=settings.cassandra_port,
            keyspace=settings.cassandra_keyspace,
            dc=settings.cassandra_dc,
            rf=settings.cassandra_rf,
            consistency=settings.cassandra_write_consistency,
            ttl_s=settings.snapshot_ttl_s,
        )

    def _connect(self) -> Any:
        if self._session is None:
            profile = ExecutionProfile(
                load_balancing_policy=TokenAwarePolicy(DCAwareRoundRobinPolicy(local_dc=self.dc)),
                consistency_level=self.consistency,
                request_timeout=20,
            )
            self._cluster = self._cluster_factory(
                list(self.hosts),
                port=self.port,
                execution_profiles={EXEC_PROFILE_DEFAULT: profile},
                protocol_version=PROTOCOL_VERSION,
                connect_timeout=10,
            )
            session = self._cluster.connect()
            for statement in schema_statements(
                SCHEMA_FILE.read_text(encoding="utf-8"), self.keyspace, self.dc, self.rf, self.ttl_s
            ):
                session.execute(statement)
            self._session = session
        return self._session

    def save_snapshots(self, vehicles: pd.DataFrame, snapshot_ts: datetime) -> int:
        """Insère un snapshot complet ; renvoie le nombre de lignes écrites."""
        if vehicles.empty:
            return 0
        rows = snapshot_rows(vehicles, snapshot_ts)
        try:
            session = self._connect()
            prepared = session.prepare(INSERT_SNAPSHOT.replace("__KEYSPACE__", self.keyspace))
            execute_concurrent_with_args(
                session, prepared, rows, concurrency=CONCURRENCY, raise_on_first_error=True
            )
        except CASSANDRA_ERRORS as exc:
            raise LoadError(f"Cassandra : {exc}") from exc
        logger.info("Cassandra : %d snapshot(s) écrit(s) dans la partition %s",
                    len(rows), bucket_hour(snapshot_ts))
        return len(rows)

    def close(self) -> None:
        if self._cluster is not None:
            self._cluster.shutdown()
        self._cluster = None
        self._session = None
