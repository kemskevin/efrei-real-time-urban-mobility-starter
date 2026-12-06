"""Accès bas niveau aux deux bases : pool PostgreSQL et session Cassandra.

Les connexions sont ouvertes au PREMIER usage, pas au démarrage : l'API démarre
même si une base est momentanément absente, et le signale via /api/health.
Toute erreur de connexion devient DatabaseUnavailable (-> HTTP 503).
"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional

import psycopg
from cassandra import ConsistencyLevel, DriverException
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile, NoHostAvailable
from cassandra.policies import DCAwareRoundRobinPolicy, TokenAwarePolicy
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from backend.app.config import Settings

logger = logging.getLogger(__name__)

IDENTIFIER = re.compile(r"^[A-Za-z]\w{0,47}$")


class DatabaseUnavailable(Exception):
    """Base injoignable ou en erreur : l'API répond 503 avec ce message."""


class PostgresDatabase:
    """Pool de connexions PostgreSQL (réutilisées d'une requête à l'autre)."""

    def __init__(self, conninfo: str, max_size: int = 5,
                 pool_factory: Callable[..., Any] = ConnectionPool):
        self._conninfo = conninfo
        self._max_size = max_size
        self._pool_factory = pool_factory
        self._pool: Optional[Any] = None
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> "PostgresDatabase":
        conninfo = make_conninfo(
            host=settings.postgres_host, port=settings.postgres_port,
            dbname=settings.postgres_db, user=settings.postgres_user,
            password=settings.postgres_password, connect_timeout=5,
            application_name="mobility-api",
        )
        return cls(conninfo, settings.postgres_pool_max)

    def _get_pool(self) -> Any:
        with self._lock:
            if self._pool is None:
                self._pool = self._pool_factory(
                    self._conninfo, min_size=1, max_size=self._max_size, timeout=5,
                    kwargs={"row_factory": dict_row, "autocommit": True}, open=True,
                )
            return self._pool

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        """Curseur renvoyant des dict ; lecture seule (autocommit)."""
        try:
            with self._get_pool().connection() as conn, conn.cursor() as cur:
                yield cur
        except (psycopg.Error, PoolTimeout) as exc:
            logger.warning("PostgreSQL indisponible : %s", exc)
            raise DatabaseUnavailable("PostgreSQL indisponible") from exc

    def ping(self) -> None:
        with self.cursor() as cur:
            cur.execute("SELECT 1")

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None


class CassandraDatabase:
    """Session Cassandra partagée (le pilote gère lui-même son pool par nœud)."""

    def __init__(self, hosts: tuple[str, ...], port: int = 9042, keyspace: str = "mobility",
                 dc: str = "dc1", consistency: str = "LOCAL_QUORUM",
                 cluster_factory: Callable[..., Any] = Cluster):
        if not IDENTIFIER.match(keyspace) or not IDENTIFIER.match(dc):
            raise ValueError("Keyspace ou datacenter invalide")
        self.hosts, self.port, self.keyspace, self.dc = hosts, port, keyspace, dc
        self.consistency = ConsistencyLevel.name_to_value[consistency]
        self._cluster_factory = cluster_factory
        self._cluster: Optional[Any] = None
        self._session: Optional[Any] = None
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> "CassandraDatabase":
        return cls(settings.cassandra_hosts, settings.cassandra_port, settings.cassandra_keyspace,
                   settings.cassandra_dc, settings.cassandra_read_consistency)

    def session(self) -> Any:
        with self._lock:
            if self._session is None:
                profile = ExecutionProfile(
                    load_balancing_policy=TokenAwarePolicy(DCAwareRoundRobinPolicy(local_dc=self.dc)),
                    consistency_level=self.consistency,
                    request_timeout=10,
                )
                try:
                    self._cluster = self._cluster_factory(
                        list(self.hosts), port=self.port, protocol_version=5,
                        execution_profiles={EXEC_PROFILE_DEFAULT: profile}, connect_timeout=5,
                    )
                    self._session = self._cluster.connect()
                except (DriverException, NoHostAvailable, OSError) as exc:
                    self._cluster = None
                    logger.warning("Cassandra indisponible : %s", exc)
                    raise DatabaseUnavailable("Cassandra indisponible") from exc
            return self._session

    def execute(self, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """Exécute une requête préparée ; renvoie les lignes sous forme de dict."""
        session = self.session()
        try:
            prepared = session.prepare(query.replace("__KEYSPACE__", self.keyspace))
            return [row._asdict() for row in session.execute(prepared, params)]
        except (DriverException, NoHostAvailable, OSError) as exc:
            logger.warning("Requête Cassandra en échec : %s", exc)
            raise DatabaseUnavailable(f"Cassandra indisponible ({type(exc).__name__})") from exc

    def ping(self) -> None:
        """Lecture d'UNE partition du keyspace au niveau de cohérence de l'API.

        Lire system.local ne suffit pas : cette table est locale au nœud et
        répond même quand il ne reste qu'un réplica sur trois (constaté au
        scénario 4 des tests Cassandra). Ici, la requête échoue exactement
        quand les vraies lectures de l'API échoueraient.
        """
        hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
        self.execute("SELECT snapshot_ts FROM __KEYSPACE__.vehicle_snapshots "
                     "WHERE bucket_hour = ? LIMIT 1", (hour,))

    def close(self) -> None:
        if self._cluster is not None:
            self._cluster.shutdown()
        self._cluster = None
        self._session = None
