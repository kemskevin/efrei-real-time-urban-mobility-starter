"""Métriques Prometheus de l'API (/metrics) : trafic, dépendances, pipeline."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from backend.app import metrics
from backend.app.config import Settings
from backend.app.database import DatabaseUnavailable
from backend.app.dependencies import get_cassandra, get_postgres, get_vehicle_repository
from backend.app.main import create_app

NOW = datetime(2026, 12, 6, 20, 10, tzinfo=timezone.utc)


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


class FakeDatabase:
    def __init__(self, up=True):
        self.up = up

    def ping(self):
        if not self.up:
            raise DatabaseUnavailable("base absente")


class BrokenRepository:
    def kpis(self, filters):
        raise RuntimeError("bogue inattendu")


@pytest.fixture
def app():
    return create_app(Settings(app_version="test"))


def test_requetes_comptees_par_modele_de_route(app):
    client = TestClient(app)
    before = sample("http_requests_total", method="GET", handler="/api/health/live", status="2xx")
    client.get("/api/health/live")
    client.get("/api/health/live")
    after = sample("http_requests_total", method="GET", handler="/api/health/live", status="2xx")
    assert after - before == 2
    assert sample("http_request_duration_seconds_count", method="GET", handler="/api/health/live") >= 2


def test_route_inconnue_et_erreur_serveur(app):
    app.dependency_overrides[get_vehicle_repository] = BrokenRepository
    client = TestClient(app, raise_server_exceptions=False)
    unknown = sample("http_requests_total", method="GET", handler="non_route", status="4xx")
    errors = sample("http_requests_total", method="GET", handler="/api/kpis", status="5xx")
    assert client.get("/nimporte-quoi").status_code == 404
    assert client.get("/api/kpis").status_code == 500
    assert sample("http_requests_total", method="GET", handler="non_route", status="4xx") == unknown + 1
    assert sample("http_requests_total", method="GET", handler="/api/kpis", status="5xx") == errors + 1


def test_endpoint_metrics_au_format_prometheus(app):
    response = TestClient(app).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_requests_total counter" in response.text
    assert 'handler="/metrics"' not in response.text            # /metrics ne se compte pas lui-même


@pytest.mark.parametrize("postgres_up, cassandra_up", [(True, False), (False, True), (True, True)])
def test_etat_des_dependances_publie_par_le_health_check(app, postgres_up, cassandra_up):
    app.dependency_overrides[get_postgres] = lambda: FakeDatabase(postgres_up)
    app.dependency_overrides[get_cassandra] = lambda: FakeDatabase(cassandra_up)
    TestClient(app).get("/api/health")
    assert sample("mobility_dependency_up", dependency="postgres") == (1 if postgres_up else 0)
    assert sample("mobility_dependency_up", dependency="cassandra") == (1 if cassandra_up else 0)


@pytest.fixture
def ingestion_source():
    yield metrics.INGESTION
    metrics.INGESTION.source = None


def test_metriques_du_dernier_passage(ingestion_source):
    ingestion_source.source = lambda: {"ingested_at": NOW, "last_success_at": NOW, "status": "partial",
                                       "vehicle_count": 5171, "snapshots_written": 0}
    assert sample("mobility_last_ingestion_timestamp_seconds") == NOW.timestamp()
    assert sample("mobility_last_success_timestamp_seconds") == NOW.timestamp()
    assert sample("mobility_last_ingestion_status", status="partial") == 1
    assert sample("mobility_last_ingestion_status", status="success") == 0
    assert sample("mobility_last_ingestion_vehicles") == 5171
    assert sample("mobility_last_ingestion_snapshots_written") == 0


def test_pas_de_succes_encore(ingestion_source):
    ingestion_source.source = lambda: {"ingested_at": NOW, "last_success_at": None, "status": "failed",
                                       "vehicle_count": None, "snapshots_written": None}
    assert REGISTRY.get_sample_value("mobility_last_success_timestamp_seconds") is None
    assert sample("mobility_last_ingestion_status", status="failed") == 1
    assert sample("mobility_last_ingestion_vehicles") == 0


def test_pas_de_metrique_pipeline_si_base_absente_ou_vide(ingestion_source):
    def down():
        raise DatabaseUnavailable("PostgreSQL indisponible")

    for source in (None, lambda: None, down):
        ingestion_source.source = source
        assert REGISTRY.get_sample_value("mobility_last_ingestion_timestamp_seconds") is None


def test_lifespan_branche_et_debranche_la_source():
    with TestClient(create_app(Settings(app_version="test"))):
        assert metrics.INGESTION.source is not None
    assert metrics.INGESTION.source is None
