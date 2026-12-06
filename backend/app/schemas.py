"""Modèles Pydantic : validation des paramètres et forme des réponses.

Ils produisent aussi la documentation Swagger (/docs) : types, bornes,
descriptions et exemples sont générés à partir de ces classes.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator


class BatteryLevel(str, Enum):
    critique = "critique"     # < 20 %
    faible = "faible"         # 20 % à < 40 %
    correct = "correct"       # >= 40 %
    inconnu = "inconnu"       # batterie non renseignée


class VehicleFilters(BaseModel):
    """Filtres communs à la liste, aux KPI et aux statistiques (paramètres d'URL)."""

    battery_min: Optional[float] = Field(None, ge=0, le=100, description="Batterie minimale (%)")
    battery_max: Optional[float] = Field(None, ge=0, le=100, description="Batterie maximale (%)")
    range_min: Optional[float] = Field(None, ge=0, description="Autonomie minimale (km)")
    available: Optional[bool] = Field(None, description="true = ni réservé ni désactivé")
    vehicle_type: Optional[str] = Field(None, max_length=64, description="ex. dott_bicycle")
    battery_level: Optional[BatteryLevel] = Field(
        None, description="critique = cas d'usage « véhicules sous 20 % »")

    @model_validator(mode="after")
    def _bornes_coherentes(self) -> "VehicleFilters":
        if (self.battery_min is not None and self.battery_max is not None
                and self.battery_min > self.battery_max):
            raise ValueError("battery_min doit être inférieur ou égal à battery_max")
        return self

    def as_params(self) -> dict[str, Any]:
        params = self.model_dump()
        params["battery_level"] = self.battery_level.value if self.battery_level else None
        return params


class Vehicle(BaseModel):
    vehicle_id: str
    vehicle_type: str
    form_factor: str
    propulsion_type: str
    lat: float
    lon: float
    battery_pct: Optional[float] = Field(None, description="0–100 ; null si non renseignée")
    range_km: Optional[float] = None
    is_disabled: bool
    is_reserved: bool
    is_available: bool
    battery_level: BatteryLevel
    last_reported: Optional[datetime] = None
    data_age_min: Optional[float] = Field(None, description="Âge de la donnée au moment de la collecte")
    snapshot_ts: datetime


class VehiclePage(BaseModel):
    total: int = Field(description="Nombre total de véhicules correspondant aux filtres")
    limit: int
    offset: int
    items: list[Vehicle]


class Kpis(BaseModel):
    total: int
    available: int
    avg_battery: Optional[float] = None
    critical: int = Field(description="Batterie < 20 %")
    disabled: int
    reserved: int
    avg_range_km: Optional[float] = None


class Bucket(BaseModel):
    label: str = Field(examples=["20-30"])
    min: float
    max: float
    count: int


class BatteryDistribution(BaseModel):
    buckets: list[Bucket]
    unknown: int = Field(description="Véhicules sans valeur de batterie")
    levels: dict[str, int] = Field(examples=[{"critique": 519, "faible": 1318, "correct": 3231}])


class RangeDistribution(BaseModel):
    buckets: list[Bucket]
    unknown: int


class StatusDistribution(BaseModel):
    available: int
    reserved: int
    disabled: int


class VehicleType(BaseModel):
    vehicle_type: str
    form_factor: str
    propulsion_type: str
    count: int


class HistoryPoint(BaseModel):
    ingested_at: datetime
    status: str
    vehicle_count: int
    available_count: int
    critical_count: int
    avg_battery: Optional[float] = None
    avg_range_km: Optional[float] = None
    temperature_c: Optional[float] = None
    precipitation_mm: Optional[float] = None
    wind_kmh: Optional[float] = None


class LatestIngestion(BaseModel):
    run_id: int
    ingested_at: datetime
    status: str
    error: Optional[str] = None
    received: int
    vehicle_count: int
    rejected: int
    duplicates_removed: int
    snapshots_written: int
    duration_s: Optional[float] = None
    last_success_at: Optional[datetime] = None
    weather_time: Optional[datetime] = None
    temperature_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    precipitation_mm: Optional[float] = None
    wind_kmh: Optional[float] = None


class SnapshotSummary(BaseModel):
    snapshot_ts: datetime
    vehicles: int
    avg_battery: Optional[float] = None
    min_battery: Optional[float] = None
    max_battery: Optional[float] = None


class Health(BaseModel):
    status: str = Field(description="ok, degraded (Cassandra absente) ou unavailable")
    version: str
    postgres: str
    cassandra: str


class ErrorMessage(BaseModel):
    detail: str
