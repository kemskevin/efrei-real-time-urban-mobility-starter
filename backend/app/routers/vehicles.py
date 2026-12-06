"""Véhicules : liste filtrée, fiche détail, KPI, types (état courant, PostgreSQL)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from backend.app.dependencies import get_vehicle_repository
from backend.app.repository import VehicleRepository
from backend.app.schemas import ErrorMessage, Kpis, Vehicle, VehicleFilters, VehiclePage, VehicleType

router = APIRouter(prefix="/api", tags=["véhicules"])

Repo = Annotated[VehicleRepository, Depends(get_vehicle_repository)]
Filters = Annotated[VehicleFilters, Query()]


@router.get("/vehicles", response_model=VehiclePage, summary="Liste filtrée des véhicules")
def list_vehicles(
    repo: Repo,
    filters: Filters,
    limit: Annotated[int, Query(ge=1, le=5000, description="Taille de page")] = 500,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Véhicules du dernier flux, triés par batterie croissante (les plus faibles d'abord).

    Exemple (cas d'usage « < 20 % ») : `/api/vehicles?battery_level=critique`
    """
    total, items = repo.list_vehicles(filters, limit, offset)
    return VehiclePage(total=total, limit=limit, offset=offset, items=items)


@router.get("/vehicles/{vehicle_id}", response_model=Vehicle, summary="Fiche d'un véhicule",
            responses={404: {"model": ErrorMessage}})
def get_vehicle(repo: Repo, vehicle_id: Annotated[str, Path(max_length=64)]):
    vehicle = repo.get_vehicle(vehicle_id)
    if vehicle is None:
        raise HTTPException(status_code=404, detail=f"Véhicule {vehicle_id} introuvable")
    return vehicle


@router.get("/kpis", response_model=Kpis, summary="Indicateurs clés (mêmes filtres que la liste)")
def kpis(repo: Repo, filters: Filters):
    return repo.kpis(filters)


@router.get("/vehicle-types", response_model=list[VehicleType], summary="Types de véhicules présents")
def vehicle_types(repo: Repo):
    """Alimente la liste déroulante du filtre « type » du tableau de bord."""
    return repo.vehicle_types()
