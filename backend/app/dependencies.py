"""Injection de dépendances : les routers reçoivent leurs repositories via Depends().

Les objets de connexion sont créés une fois au démarrage (lifespan, dans
main.py) et rangés dans app.state. En test, on remplace les fonctions
get_* par des faux avec app.dependency_overrides : aucune base n'est requise.
"""
from __future__ import annotations

from fastapi import Request

from backend.app.config import Settings
from backend.app.database import CassandraDatabase, PostgresDatabase
from backend.app.repository import SnapshotRepository, VehicleRepository


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_postgres(request: Request) -> PostgresDatabase:
    return request.app.state.postgres


def get_cassandra(request: Request) -> CassandraDatabase:
    return request.app.state.cassandra


def get_vehicle_repository(request: Request) -> VehicleRepository:
    return VehicleRepository(get_postgres(request))


def get_snapshot_repository(request: Request) -> SnapshotRepository:
    return SnapshotRepository(get_cassandra(request))
