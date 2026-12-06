"""Configuration du pipeline, lue depuis les variables d'environnement.

Aucune valeur sensible dans le code : le mot de passe PostgreSQL est injecté
par l'environnement (.env en local, Secret Kubernetes en production).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

SEVEN_DAYS_S = 7 * 24 * 3600


@dataclass(frozen=True)
class Settings:
    weather_latitude: float = 48.8566
    weather_longitude: float = 2.3522
    log_level: str = "INFO"
    retry_attempts: int = 3
    retry_base_delay_s: float = 1.0

    # PostgreSQL : état courant + journal des passages
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mobility"
    postgres_user: str = "mobility"
    postgres_password: str = field(default="", repr=False)   # jamais affiché dans les logs

    # Cassandra : historique des snapshots
    cassandra_hosts: tuple[str, ...] = ("localhost",)
    cassandra_port: int = 9042
    cassandra_keyspace: str = "mobility"
    cassandra_dc: str = "dc1"
    cassandra_rf: int = 1                         # 1 nœud en local, 3 sur Kubernetes
    cassandra_write_consistency: str = "LOCAL_QUORUM"
    snapshot_ttl_s: int = SEVEN_DAYS_S


def _hosts(value: str) -> tuple[str, ...]:
    """'a, b,,c' -> ('a', 'b', 'c')"""
    return tuple(host.strip() for host in value.split(",") if host.strip())


def load_settings() -> Settings:
    """Construit la configuration à partir de l'environnement (valeurs par défaut sinon)."""
    return Settings(
        weather_latitude=float(os.getenv("WEATHER_LATITUDE", "48.8566")),
        weather_longitude=float(os.getenv("WEATHER_LONGITUDE", "2.3522")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        retry_attempts=int(os.getenv("ETL_RETRY_ATTEMPTS", "3")),
        retry_base_delay_s=float(os.getenv("ETL_RETRY_BASE_DELAY", "1")),
        postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        postgres_db=os.getenv("POSTGRES_DB", "mobility"),
        postgres_user=os.getenv("POSTGRES_USER", "mobility"),
        postgres_password=os.getenv("POSTGRES_PASSWORD", ""),
        cassandra_hosts=_hosts(os.getenv("CASSANDRA_HOSTS", "localhost")),
        cassandra_port=int(os.getenv("CASSANDRA_PORT", "9042")),
        cassandra_keyspace=os.getenv("CASSANDRA_KEYSPACE", "mobility"),
        cassandra_dc=os.getenv("CASSANDRA_DC", "dc1"),
        cassandra_rf=int(os.getenv("CASSANDRA_RF", "1")),
        cassandra_write_consistency=os.getenv("CASSANDRA_WRITE_CONSISTENCY", "LOCAL_QUORUM").upper(),
        snapshot_ttl_s=int(os.getenv("SNAPSHOT_TTL_S", str(SEVEN_DAYS_S))),
    )
