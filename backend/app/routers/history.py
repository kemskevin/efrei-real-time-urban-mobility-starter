"""Historique : évolution par passage (PostgreSQL) et détail par snapshot (Cassandra)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.dependencies import get_snapshot_repository, get_vehicle_repository
from backend.app.repository import SnapshotRepository, VehicleRepository
from backend.app.schemas import ErrorMessage, HistoryPoint, LatestIngestion, SnapshotSummary

router = APIRouter(prefix="/api", tags=["historique"])

HOUR_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}$"


@router.get("/history", response_model=list[HistoryPoint],
            summary="Évolution des indicateurs, un point par passage du pipeline",
            responses={422: {"model": ErrorMessage}})
def history(
    repo: Annotated[VehicleRepository, Depends(get_vehicle_repository)],
    start: Annotated[Optional[datetime], Query(description="Début (défaut : il y a 24 h)")] = None,
    end: Annotated[Optional[datetime], Query(description="Fin exclue (défaut : maintenant)")] = None,
    limit: Annotated[int, Query(ge=1, le=10000)] = 2000,
):
    """Batterie moyenne, véhicules critiques, disponibles, météo… au fil du temps
    (table ingestion_runs). Une date sans fuseau est interprétée en UTC."""
    end = _utc(end) if end else datetime.now(timezone.utc)
    start = _utc(start) if start else end - timedelta(hours=24)
    if start >= end:
        raise HTTPException(status_code=422, detail="start doit être antérieur à end")
    return repo.history(start, end, limit)


@router.get("/ingestion/latest", response_model=LatestIngestion,
            summary="Dernier passage du pipeline (date, statut, météo)",
            responses={404: {"model": ErrorMessage}})
def latest_ingestion(repo: Annotated[VehicleRepository, Depends(get_vehicle_repository)]):
    run = repo.latest_run()
    if run is None:
        raise HTTPException(status_code=404, detail="Aucune ingestion enregistrée")
    return run


@router.get("/history/snapshots", response_model=list[SnapshotSummary],
            summary="Snapshots d'une heure, lus dans Cassandra",
            responses={503: {"model": ErrorMessage, "description": "Cassandra indisponible"}})
def snapshots_of_hour(
    repo: Annotated[SnapshotRepository, Depends(get_snapshot_repository)],
    hour: Annotated[Optional[str], Query(pattern=HOUR_PATTERN,
                                         description="Heure UTC, ex. 2026-12-06T18 (défaut : heure courante)")] = None,
):
    """Une ligne par snapshot de l'heure demandée : nombre de véhicules et
    batterie moyenne / min / max. Lecture d'UNE partition Cassandra (bucket_hour)."""
    hour = hour or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    return repo.snapshots_of_hour(hour)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
