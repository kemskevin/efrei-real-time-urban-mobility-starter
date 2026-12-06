"""API FastAPI de supervision de la flotte Dott.

Architecture en couches :
  routers/      endpoints, validation des paramètres, codes HTTP
  schemas.py    modèles Pydantic (réponses documentées dans Swagger)
  repository.py seules fonctions qui parlent aux bases (SQL / CQL)
  database.py   pool PostgreSQL et session Cassandra

Lancement local :  uvicorn backend.app.main:app --reload
Documentation   :  http://<hôte>:8000/docs
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.app.config import Settings, load_settings
from backend.app.database import CassandraDatabase, DatabaseUnavailable, PostgresDatabase
from backend.app.routers import health, history, stats, vehicles


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Objets créés au démarrage ; les connexions s'ouvrent au premier usage
        app.state.postgres = PostgresDatabase.from_settings(settings)
        app.state.cassandra = CassandraDatabase.from_settings(settings)
        try:
            yield
        finally:
            # Exécuté même si l'application s'arrête sur une exception
            app.state.postgres.close()
            app.state.cassandra.close()

    app = FastAPI(
        title="Real-Time Urban Mobility API",
        description="API de supervision des véhicules Dott à Paris : état courant "
                    "(PostgreSQL), historique (PostgreSQL + Cassandra).",
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings

    @app.exception_handler(DatabaseUnavailable)
    async def database_unavailable(_: Request, exc: DatabaseUnavailable) -> JSONResponse:
        """Base injoignable -> 503 avec un message clair (pas de trace technique)."""
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    for module in (health, vehicles, stats, history):
        app.include_router(module.router)
    return app


app = create_app()
