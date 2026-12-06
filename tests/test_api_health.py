"""Tests des health checks : liveness, readiness selon l'état des bases."""
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import DatabaseUnavailable
from backend.app.dependencies import get_cassandra, get_postgres
from backend.app.main import create_app


class FakeDatabase:
    def __init__(self, up=True):
        self.up = up

    def ping(self):
        if not self.up:
            raise DatabaseUnavailable("base absente")


def client_with(postgres_up=True, cassandra_up=True):
    app = create_app(Settings(app_version="12-abc1234"))
    app.dependency_overrides[get_postgres] = lambda: FakeDatabase(postgres_up)
    app.dependency_overrides[get_cassandra] = lambda: FakeDatabase(cassandra_up)
    return TestClient(app)


def test_liveness_ne_depend_pas_des_bases():
    response = client_with(postgres_up=False, cassandra_up=False).get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


@pytest.mark.parametrize("postgres_up, cassandra_up, code, status", [
    (True, True, 200, "ok"),
    (True, False, 200, "degraded"),          # l'historique seul est touché
    (False, True, 503, "unavailable"),       # pod retiré du Service
    (False, False, 503, "unavailable"),
])
def test_readiness_selon_les_bases(postgres_up, cassandra_up, code, status):
    response = client_with(postgres_up, cassandra_up).get("/api/health")
    assert response.status_code == code
    body = response.json()
    assert body["status"] == status
    assert body["version"] == "12-abc1234"           # vérifié par Jenkins après déploiement
    assert body["postgres"] == ("ok" if postgres_up else "unavailable")
    assert body["cassandra"] == ("ok" if cassandra_up else "unavailable")


def test_version_au_format_attendu_par_jenkins():
    text = client_with().get("/api/health").text
    assert '"version":"12-abc1234"' in text


def test_documentation_openapi_disponible():
    paths = client_with().get("/openapi.json").json()["paths"]
    for path in ("/api/health", "/api/vehicles", "/api/vehicles/{vehicle_id}", "/api/kpis",
                 "/api/stats/battery-distribution", "/api/stats/range-distribution",
                 "/api/stats/status", "/api/history", "/api/ingestion/latest",
                 "/api/history/snapshots", "/api/vehicle-types"):
        assert path in paths
