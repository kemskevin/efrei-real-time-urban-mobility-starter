"""Tableau de bord exécuté de bout en bout avec streamlit.testing (AppTest).

L'API est remplacée par une fausse (ApiClient._get) : on vérifie ce que
l'utilisateur voit (KPI, onglets, graphiques, carte, messages d'erreur).
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from frontend.api_client import ApiClient, ApiError

APP = str(Path(__file__).resolve().parent.parent / "frontend" / "app.py")
RECENT = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()

VEHICLE = {"vehicle_id": "v1", "vehicle_type": "dott_bicycle", "form_factor": "bicycle",
           "propulsion_type": "electric_assist", "lat": 48.85, "lon": 2.35, "battery_pct": 9.0,
           "range_km": 3.3, "is_disabled": False, "is_reserved": False, "is_available": True,
           "battery_level": "critique", "last_reported": RECENT, "data_age_min": 3.0,
           "snapshot_ts": RECENT}


def kpis(params):
    if (params or {}).get("battery_level") == "critique":
        return {"total": 530, "available": 530, "avg_battery": 14.9, "critical": 530,
                "disabled": 0, "reserved": 0, "avg_range_km": 8.1}
    return {"total": 5072, "available": 5000, "avg_battery": 52.4, "critical": 530,
            "disabled": 12, "reserved": 60, "avg_range_km": 38.3}


def bucket(i):
    return {"label": f"{i * 10}-{i * 10 + 10}", "min": i * 10.0, "max": i * 10 + 10.0, "count": i + 1}


ROUTES = {
    "/api/health": lambda p: {"status": "ok", "version": "42-abc1234", "postgres": "ok", "cassandra": "ok"},
    "/api/vehicle-types": lambda p: [{"vehicle_type": "dott_bicycle", "form_factor": "bicycle",
                                      "propulsion_type": "electric_assist", "count": 5072}],
    "/api/ingestion/latest": lambda p: {"run_id": 11, "ingested_at": RECENT, "status": "success",
                                        "error": None, "temperature_c": 2.8, "wind_kmh": 6.4,
                                        "precipitation_mm": 0.0},
    "/api/kpis": kpis,
    "/api/vehicles": lambda p: {"total": 1, "limit": 5000, "offset": 0, "items": [VEHICLE]},
    "/api/vehicles/v1": lambda p: VEHICLE,
    "/api/stats/battery-distribution": lambda p: {"buckets": [bucket(i) for i in range(10)], "unknown": 2,
                                                  "levels": {"critique": 530, "faible": 1335, "correct": 3207}},
    "/api/stats/range-distribution": lambda p: {"buckets": [bucket(i) for i in range(10)], "unknown": 0},
    "/api/stats/status": lambda p: {"available": 5000, "reserved": 60, "disabled": 12},
    "/api/history": lambda p: [{"ingested_at": RECENT, "status": "success", "vehicle_count": 5072,
                                "available_count": 5000, "critical_count": 530, "avg_battery": 52.4,
                                "avg_range_km": 38.3, "temperature_c": 2.8}],
    "/api/history/snapshots": lambda p: [{"snapshot_ts": RECENT, "vehicles": 5072, "avg_battery": 52.4,
                                          "min_battery": 9.0, "max_battery": 100.0}],
}


@pytest.fixture
def api(monkeypatch):
    """Fausse API : chemin -> réponse ; les tests peuvent remplacer une route."""
    routes = dict(ROUTES)
    calls = []

    def fake_get(self, path, params=None, allow_404=False):
        calls.append((path, params))
        handler = routes[path]
        if isinstance(handler, Exception):
            raise handler
        return handler(params)

    monkeypatch.setattr(ApiClient, "_get", fake_get)
    st.cache_data.clear()
    st.cache_resource.clear()
    yield routes, calls
    st.cache_data.clear()


def run():
    return AppTest.from_file(APP, default_timeout=60).run()


def metrics(at):
    return {m.label: m.value for m in at.metric}


def test_page_complete(api):
    at = run()
    assert not at.exception and not at.error
    values = metrics(at)
    assert len(values) == 8
    assert values["Véhicules"] == "5 072"
    assert values["Batterie moyenne"] == "52,4 %"
    assert values["Taux de disponibilité"] == "98,6 %"
    assert values["Critiques (< 20 %)"] == "530"
    assert "Dernière ingestion" in at.success[0].value and "passage n° 11" in at.success[0].value
    assert len(at.get("plotly_chart")) == 7                     # les 7 graphiques
    assert len(at.get("deck_gl_json_chart")) == 1               # la carte
    assert "42-abc1234" in at.sidebar.caption[0].value
    assert at.selectbox(key="vehicle_type").options == ["Tous", "dott_bicycle"]


def test_cas_d_usage_vehicules_critiques(api):
    _, calls = api
    at = run()
    at.toggle(key="critical_only").set_value(True).run()
    assert metrics(at)["Véhicules"] == "530"
    assert "véhicules critiques" in at.error[0].value
    assert at.slider(key="battery").disabled
    assert ("/api/kpis", {"battery_level": "critique"}) in calls


def test_filtres_envoyes_a_l_api(api):
    _, calls = api
    at = run()
    at.slider(key="range_min").set_value(20)
    at.radio(key="availability").set_value("Disponibles").run()
    assert ("/api/kpis", {"range_min": 20, "available": "true"}) in calls


def test_api_injoignable(api):
    routes, _ = api
    routes["/api/vehicle-types"] = ApiError("API injoignable (http://backend:8000) : ConnectionError")
    at = run()
    assert "Impossible de joindre l'API" in at.error[0].value
    assert not at.metric


def test_erreur_api_pendant_l_affichage(api):
    routes, _ = api
    routes["/api/kpis"] = ApiError("PostgreSQL indisponible", status=503)
    at = run()
    assert "Erreur de l'API : PostgreSQL indisponible" in at.error[0].value


def test_cassandra_indisponible_mode_degrade(api):
    routes, _ = api
    routes["/api/history/snapshots"] = ApiError("Cassandra indisponible", status=503)
    at = run()
    assert not at.error
    assert any("mode dégradé" in info.value for info in at.info)
    assert len(at.get("plotly_chart")) == 6


def test_autre_erreur_cassandra_remontee(api):
    routes, _ = api
    routes["/api/history/snapshots"] = ApiError("Erreur HTTP 500", status=500)
    at = run()
    assert "Erreur HTTP 500" in at.error[0].value


def test_donnees_anciennes_et_echec(api):
    routes, _ = api
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    routes["/api/ingestion/latest"] = lambda p: {"run_id": 3, "ingested_at": old, "status": "success"}
    at = run()
    assert "Données anciennes" in at.warning[0].value

    routes["/api/ingestion/latest"] = lambda p: {"run_id": 4, "ingested_at": RECENT,
                                                 "status": "partial", "error": "Cassandra : timeout"}
    st.cache_data.clear()
    at = run()
    assert "partial" in at.warning[0].value and "Cassandra : timeout" in at.warning[0].value


def test_aucune_donnee(api):
    routes, _ = api
    routes["/api/ingestion/latest"] = lambda p: None
    routes["/api/vehicles"] = lambda p: {"total": 0, "limit": 5000, "offset": 0, "items": []}
    routes["/api/history"] = lambda p: []
    routes["/api/history/snapshots"] = lambda p: []
    at = run()
    assert "Aucune ingestion" in at.warning[0].value
    texts = [info.value for info in at.info]
    assert "Aucun véhicule ne correspond aux filtres." in texts
    assert "Pas encore d'historique sur cette période." in texts
    assert "Aucun snapshot pour cette heure." in texts


def test_actualisation_manuelle_vide_le_cache(api):
    _, calls = api
    at = run()
    before = sum(1 for path, _ in calls if path == "/api/kpis")
    at.sidebar.button[0].click().run()
    assert sum(1 for path, _ in calls if path == "/api/kpis") > before


def test_fiche_vehicule(monkeypatch, api):
    from frontend import logic
    monkeypatch.setattr(logic, "selected_vehicle_id", lambda event, layer="vehicles": "v1")
    at = run()
    assert any("**Batterie** : 9 %" in md.value for md in at.markdown)

    routes, _ = api
    routes["/api/vehicles/v1"] = lambda p: None
    st.cache_data.clear()
    at = run()
    assert "Ce véhicule n'est plus dans le dernier flux." in [info.value for info in at.info]
