"""Tests des endpoints métier, avec des repositories simulés (sans base)."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import DatabaseUnavailable
from backend.app.dependencies import get_snapshot_repository, get_vehicle_repository
from backend.app.main import create_app
from backend.app.routers.stats import fill_buckets

NOW = datetime(2026, 12, 6, 18, 50, tzinfo=timezone.utc)

VEHICLE = {
    "vehicle_id": "v1", "vehicle_type": "dott_bicycle", "form_factor": "bicycle",
    "propulsion_type": "electric_assist", "lat": 48.86, "lon": 2.35, "battery_pct": 15.0,
    "range_km": 11.2, "is_disabled": False, "is_reserved": False, "is_available": True,
    "battery_level": "critique", "last_reported": NOW, "data_age_min": 3.5, "snapshot_ts": NOW,
}
KPIS = {"total": 10, "available": 7, "avg_battery": 52.5, "critical": 2, "disabled": 1,
        "reserved": 2, "avg_range_km": 38.4}
RUN = {"run_id": 2, "ingested_at": NOW, "status": "success", "error": None, "received": 10,
       "vehicle_count": 10, "rejected": 0, "duplicates_removed": 0, "snapshots_written": 10,
       "duration_s": 2.5, "last_success_at": NOW, "weather_time": NOW, "temperature_c": 3.0,
       "humidity_pct": 86.0, "precipitation_mm": 0.0, "wind_kmh": 6.9}


class FakeVehicleRepository:
    def __init__(self):
        self.calls = []
        self.vehicles = {"v1": VEHICLE}
        self.run = RUN

    def list_vehicles(self, filters, limit, offset):
        self.calls.append(("list", filters, limit, offset))
        return 1, [VEHICLE]

    def get_vehicle(self, vehicle_id):
        return self.vehicles.get(vehicle_id)

    def kpis(self, filters):
        self.calls.append(("kpis", filters))
        return KPIS

    def battery_buckets(self, filters):
        return [{"bucket": 2, "count": 4}, {"bucket": 10, "count": 5}, {"bucket": None, "count": 1}]

    def battery_levels(self, filters):
        return [{"level": "critique", "count": 2}, {"level": "correct", "count": 8}]

    def range_buckets(self, filters):
        return [{"bucket": 4, "count": 10}]

    def vehicle_types(self):
        return [{"vehicle_type": "dott_bicycle", "form_factor": "bicycle",
                 "propulsion_type": "electric_assist", "count": 10}]

    def history(self, start, end, limit):
        self.calls.append(("history", start, end, limit))
        return [{"ingested_at": NOW, "status": "success", "vehicle_count": 10, "available_count": 7,
                 "critical_count": 2, "avg_battery": 52.5, "avg_range_km": 38.4,
                 "temperature_c": 3.0, "precipitation_mm": 0.0, "wind_kmh": 6.9}]

    def latest_run(self):
        return self.run


class FakeSnapshotRepository:
    def __init__(self, up=True):
        self.up, self.hours = up, []

    def snapshots_of_hour(self, hour):
        if not self.up:
            raise DatabaseUnavailable("Cassandra indisponible")
        self.hours.append(hour)
        return [{"snapshot_ts": NOW, "vehicles": 10, "avg_battery": 52.5,
                 "min_battery": 1.0, "max_battery": 100.0}]


@pytest.fixture
def repo():
    return FakeVehicleRepository()


@pytest.fixture
def snapshots():
    return FakeSnapshotRepository()


@pytest.fixture
def client(repo, snapshots):
    app = create_app(Settings())
    app.dependency_overrides[get_vehicle_repository] = lambda: repo
    app.dependency_overrides[get_snapshot_repository] = lambda: snapshots
    return TestClient(app)


def test_liste_des_vehicules_avec_filtres(client, repo):
    response = client.get("/api/vehicles", params={
        "battery_max": 20, "available": "true", "vehicle_type": "dott_bicycle", "limit": 50})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1 and body["limit"] == 50 and body["offset"] == 0
    assert body["items"][0]["vehicle_id"] == "v1"
    _, filters, limit, offset = repo.calls[0]
    assert filters.battery_max == 20 and filters.available is True
    assert filters.vehicle_type == "dott_bicycle" and (limit, offset) == (50, 0)


def test_cas_d_usage_vehicules_critiques(client, repo):
    response = client.get("/api/vehicles", params={"battery_level": "critique"})
    assert response.status_code == 200
    assert repo.calls[0][1].as_params()["battery_level"] == "critique"


@pytest.mark.parametrize("params", [
    {"battery_min": -1},
    {"battery_max": 101},
    {"battery_min": 60, "battery_max": 20},          # bornes incohérentes
    {"battery_level": "vide"},
    {"limit": 0},
    {"limit": 5001},
    {"available": "peut-être"},
    {"offset": -1},
])
def test_parametres_invalides_422(client, params):
    assert client.get("/api/vehicles", params=params).status_code == 422


def test_fiche_vehicule_et_404(client):
    assert client.get("/api/vehicles/v1").json()["battery_level"] == "critique"
    response = client.get("/api/vehicles/absent")
    assert response.status_code == 404
    assert "introuvable" in response.json()["detail"]


def test_kpis(client, repo):
    response = client.get("/api/kpis", params={"range_min": 10})
    assert response.json() == KPIS
    assert repo.calls[0][1].range_min == 10


def test_types_de_vehicules(client):
    assert client.get("/api/vehicle-types").json()[0]["vehicle_type"] == "dott_bicycle"


def test_distribution_batterie_complete_les_tranches(client):
    body = client.get("/api/stats/battery-distribution").json()
    assert len(body["buckets"]) == 10
    assert body["buckets"][0] == {"label": "0-10", "min": 0, "max": 10, "count": 0}
    assert body["buckets"][1]["count"] == 4 and body["buckets"][9]["count"] == 5
    assert body["unknown"] == 1
    assert body["levels"] == {"critique": 2, "correct": 8}


def test_distribution_autonomie(client):
    body = client.get("/api/stats/range-distribution").json()
    assert body["buckets"][3] == {"label": "30-40 km", "min": 30, "max": 40, "count": 10}
    assert body["unknown"] == 0


def test_repartition_des_statuts(client):
    assert client.get("/api/stats/status").json() == {"available": 7, "reserved": 2, "disabled": 1}


def test_fill_buckets_largeur_personnalisee():
    buckets, unknown = fill_buckets([], width=5)
    assert buckets[-1].label == "45-50" and unknown == 0


def test_historique_par_defaut_24h(client, repo):
    assert client.get("/api/history").status_code == 200
    _, start, end, limit = repo.calls[0]
    assert end - start == timedelta(hours=24) and limit == 2000


def test_historique_periode_naive_interpretee_en_utc(client, repo):
    response = client.get("/api/history", params={"start": "2026-12-06T10:00:00",
                                                   "end": "2026-12-06T12:00:00+01:00"})
    assert response.status_code == 200
    _, start, end, _ = repo.calls[0]
    assert start == datetime(2026, 12, 6, 10, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 6, 11, tzinfo=timezone.utc)


def test_historique_periode_inversee_422(client):
    response = client.get("/api/history", params={"start": "2026-12-06T12:00:00Z",
                                                   "end": "2026-12-06T10:00:00Z"})
    assert response.status_code == 422


def test_derniere_ingestion_et_404(client, repo):
    body = client.get("/api/ingestion/latest").json()
    assert body["status"] == "success" and body["temperature_c"] == 3.0
    repo.run = None
    assert client.get("/api/ingestion/latest").status_code == 404


def test_snapshots_cassandra(client, snapshots):
    body = client.get("/api/history/snapshots", params={"hour": "2026-12-06T18"}).json()
    assert body[0]["vehicles"] == 10
    assert snapshots.hours == ["2026-12-06T18"]


def test_snapshots_heure_par_defaut_et_format_invalide(client, snapshots):
    assert client.get("/api/history/snapshots").status_code == 200
    assert len(snapshots.hours[0]) == len("2026-12-06T18")
    assert client.get("/api/history/snapshots", params={"hour": "2026-12-06 18h"}).status_code == 422


def test_base_indisponible_503_avec_message_clair(repo):
    app = create_app(Settings())
    app.dependency_overrides[get_snapshot_repository] = lambda: FakeSnapshotRepository(up=False)
    response = TestClient(app).get("/api/history/snapshots")
    assert response.status_code == 503
    assert response.json() == {"detail": "Cassandra indisponible"}
