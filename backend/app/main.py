"""API FastAPI — version « squelette » pour valider la chaîne CI/CD.

Pour l'instant, seuls les health checks existent. Les endpoints métier
(véhicules, KPI, statistiques…) arriveront à l'étape 3.4.

Lancement local :  uvicorn backend.app.main:app --reload
Documentation   :  http://<hôte>:8000/docs
"""
from __future__ import annotations

import os

from fastapi import FastAPI

APP_VERSION = os.getenv("APP_VERSION", "dev")

app = FastAPI(
    title="Real-Time Urban Mobility API",
    description="API de supervision des véhicules Dott à Paris.",
    version=APP_VERSION,
)


@app.get("/api/health/live", tags=["santé"])
def liveness() -> dict[str, str]:
    """Liveness : le processus répond. Ne teste PAS les bases de données,
    sinon une panne de base ferait redémarrer tous les pods en boucle."""
    return {"status": "alive"}


@app.get("/api/health", tags=["santé"])
def readiness() -> dict[str, str]:
    """Readiness : l'API est prête à recevoir du trafic.

    TODO 3.4 : vérifier ici la connexion à PostgreSQL (et Cassandra) et
    renvoyer 503 si elle est indisponible.
    """
    return {"status": "ok", "version": APP_VERSION}
