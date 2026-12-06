"""API FastAPI de supervision de la flotte Dott.

Architecture en couches :
  routers/      endpoints, validation des paramètres, codes HTTP
  schemas.py    modèles Pydantic (réponses documentées dans Swagger)
  repository.py seules fonctions qui parlent aux bases (SQL / CQL)
  database.py   pool PostgreSQL et session Cassandra

Lancement local :  uvicorn backend.app.main:app --reload
Documentation   :  http://<hôte>:8000/docs
Métriques       :  http://<hôte>:8000/metrics (Prometheus)
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from time import perf_counter
from typing import Optional

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from backend.app import metrics
from backend.app.config import Settings, load_settings
from backend.app.database import CassandraDatabase, DatabaseUnavailable, PostgresDatabase
from backend.app.repository import VehicleRepository
from backend.app.routers import health, history, stats, vehicles


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Objets créés au démarrage ; les connexions s'ouvrent au premier usage
        app.state.postgres = PostgresDatabase.from_settings(settings)
        app.state.cassandra = CassandraDatabase.from_settings(settings)
        metrics.INGESTION.source = VehicleRepository(app.state.postgres).latest_run
        try:
            yield
        finally:
            # Exécuté même si l'application s'arrête sur une exception
            metrics.INGESTION.source = None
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

    @app.middleware("http")
    async def record_metrics(request: Request, call_next):
        """Compte chaque requête et mesure sa durée (sauf /metrics lui-même)."""
        if request.url.path == "/metrics":
            return await call_next(request)
        start, status_code = perf_counter(), 500      # 500 si la route lève une exception
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            metrics.observe(request.method, getattr(route, "path", None), status_code,
                            perf_counter() - start)

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        body, content_type = metrics.render()
        return Response(body, media_type=content_type)

    for module in (health, vehicles, stats, history):
        app.include_router(module.router)
    return app


app = create_app()
