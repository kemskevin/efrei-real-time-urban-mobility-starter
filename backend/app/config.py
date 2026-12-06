"""Configuration de l'API, lue depuis les variables d'environnement.

Le mot de passe PostgreSQL vient du Secret Kubernetes « postgres-credentials »
(jamais du code ni de Git).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    app_version: str = "dev"

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mobility"
    postgres_user: str = "mobility"
    postgres_password: str = field(default="", repr=False)
    postgres_pool_max: int = 5

    cassandra_hosts: tuple[str, ...] = ("localhost",)
    cassandra_port: int = 9042
    cassandra_keyspace: str = "mobility"
    cassandra_dc: str = "dc1"
    cassandra_read_consistency: str = "LOCAL_QUORUM"


def load_settings() -> Settings:
    hosts = os.getenv("CASSANDRA_HOSTS", "localhost")
    return Settings(
        app_version=os.getenv("APP_VERSION", "dev"),
        postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        postgres_db=os.getenv("POSTGRES_DB", "mobility"),
        postgres_user=os.getenv("POSTGRES_USER", "mobility"),
        postgres_password=os.getenv("POSTGRES_PASSWORD", ""),
        postgres_pool_max=int(os.getenv("POSTGRES_POOL_MAX", "5")),
        cassandra_hosts=tuple(h.strip() for h in hosts.split(",") if h.strip()),
        cassandra_port=int(os.getenv("CASSANDRA_PORT", "9042")),
        cassandra_keyspace=os.getenv("CASSANDRA_KEYSPACE", "mobility"),
        cassandra_dc=os.getenv("CASSANDRA_DC", "dc1"),
        cassandra_read_consistency=os.getenv("CASSANDRA_READ_CONSISTENCY", "LOCAL_QUORUM").upper(),
    )
