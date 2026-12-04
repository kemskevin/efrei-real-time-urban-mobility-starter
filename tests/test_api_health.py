"""Tests des health checks de l'API."""
from fastapi.testclient import TestClient

from backend.app.main import APP_VERSION, app

client = TestClient(app)


def test_liveness():
    response = client.get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_readiness_expose_la_version():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": APP_VERSION}


def test_documentation_openapi_disponible():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert "/api/health" in response.json()["paths"]
