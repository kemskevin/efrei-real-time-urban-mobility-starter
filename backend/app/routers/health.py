"""Health checks : liveness (le processus répond) et readiness (prêt à servir)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from backend.app import metrics
from backend.app.config import Settings
from backend.app.database import CassandraDatabase, DatabaseUnavailable, PostgresDatabase
from backend.app.dependencies import get_cassandra, get_postgres, get_settings
from backend.app.schemas import Health

router = APIRouter(prefix="/api/health", tags=["santé"])


@router.get("/live", summary="Liveness")
def liveness() -> dict[str, str]:
    """Le processus répond. Ne teste PAS les bases : sinon une panne de base
    ferait redémarrer tous les pods de l'API en boucle."""
    return {"status": "alive"}


@router.get("", summary="Readiness", response_model=Health,
            responses={503: {"model": Health, "description": "PostgreSQL indisponible"}})
def readiness(
    settings: Annotated[Settings, Depends(get_settings)],
    postgres: Annotated[PostgresDatabase, Depends(get_postgres)],
    cassandra: Annotated[CassandraDatabase, Depends(get_cassandra)],
):
    """Prête à recevoir du trafic si PostgreSQL répond (toutes les vues courantes
    en dépendent) -> 200, sinon 503 et Kubernetes retire le pod du Service.

    Cassandra ne sert qu'à l'historique détaillé : son absence donne
    « degraded » (200) plutôt que de couper toute l'API.
    """
    checks = {"postgres": _check("postgres", postgres), "cassandra": _check("cassandra", cassandra)}
    if checks["postgres"] != "ok":
        status, code = "unavailable", 503
    elif checks["cassandra"] != "ok":
        status, code = "degraded", 200
    else:
        status, code = "ok", 200
    body = Health(status=status, version=settings.app_version, **checks)
    return JSONResponse(body.model_dump(), status_code=code)


def _check(name: str, database: PostgresDatabase | CassandraDatabase) -> str:
    """Teste une base et publie le résultat pour Prometheus (mobility_dependency_up)."""
    try:
        database.ping()
    except DatabaseUnavailable:
        metrics.set_dependency(name, False)
        return "unavailable"
    metrics.set_dependency(name, True)
    return "ok"
