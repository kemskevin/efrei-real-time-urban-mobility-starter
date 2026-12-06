"""Statistiques pour les graphiques du tableau de bord (état courant, PostgreSQL)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from backend.app.dependencies import get_vehicle_repository
from backend.app.repository import VehicleRepository
from backend.app.schemas import (
    BatteryDistribution,
    Bucket,
    RangeDistribution,
    StatusDistribution,
    VehicleFilters,
)

router = APIRouter(prefix="/api/stats", tags=["statistiques"])

Repo = Annotated[VehicleRepository, Depends(get_vehicle_repository)]
Filters = Annotated[VehicleFilters, Query()]


def fill_buckets(rows: list[dict[str, Any]], width: float, unit: str = "") -> tuple[list[Bucket], int]:
    """10 tranches [0-10[, [10-20[ … [90-100] : complète les tranches vides avec 0.

    Les lignes sans valeur (bucket NULL) sont comptées à part (« unknown »).
    """
    counts = {row["bucket"]: row["count"] for row in rows}
    buckets = [
        Bucket(label=f"{int((i - 1) * width)}-{int(i * width)}{unit}",
               min=(i - 1) * width, max=i * width, count=counts.get(i, 0))
        for i in range(1, 11)
    ]
    return buckets, counts.get(None, 0)


@router.get("/battery-distribution", response_model=BatteryDistribution,
            summary="Répartition des niveaux de batterie")
def battery_distribution(repo: Repo, filters: Filters):
    buckets, unknown = fill_buckets(repo.battery_buckets(filters), width=10)
    levels = {row["level"]: row["count"] for row in repo.battery_levels(filters)}
    return BatteryDistribution(buckets=buckets, unknown=unknown, levels=levels)


@router.get("/range-distribution", response_model=RangeDistribution,
            summary="Distribution des autonomies (tranches de 10 km)")
def range_distribution(repo: Repo, filters: Filters):
    buckets, unknown = fill_buckets(repo.range_buckets(filters), width=10, unit=" km")
    return RangeDistribution(buckets=buckets, unknown=unknown)


@router.get("/status", response_model=StatusDistribution,
            summary="Répartition disponible / réservé / désactivé")
def status_distribution(repo: Repo, filters: Filters):
    kpis = repo.kpis(filters)
    return StatusDistribution(available=kpis["available"], reserved=kpis["reserved"],
                              disabled=kpis["disabled"])
