"""Tests de l'orchestration d'un passage du pipeline (sans réseau)."""
from datetime import datetime, timezone

import pytest

from data_pipeline import extract, run
from data_pipeline.config import Settings, load_settings

SNAPSHOT = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)
SNAPSHOT_EPOCH = int(SNAPSHOT.timestamp())

VEHICLES = [
    {"bike_id": "a", "vehicle_type_id": "dott_bicycle", "lat": 48.86, "lon": 2.35,
     "current_fuel_percent": 0.10, "current_range_meters": 5000,
     "is_disabled": False, "is_reserved": False, "last_reported": SNAPSHOT_EPOCH - 60},
    {"bike_id": "b", "vehicle_type_id": "dott_bicycle", "lat": 48.87, "lon": 2.34,
     "current_fuel_percent": 0.90, "current_range_meters": 70000,
     "is_disabled": False, "is_reserved": True, "last_reported": SNAPSHOT_EPOCH - 60},
    {"bike_id": "c", "vehicle_type_id": "dott_bicycle", "lat": 45.76, "lon": 4.83,
     "current_fuel_percent": 0.50, "current_range_meters": 30000,
     "is_disabled": False, "is_reserved": False, "last_reported": SNAPSHOT_EPOCH - 60},
]
TYPES = [{"vehicle_type_id": "dott_bicycle", "form_factor": "bicycle",
          "propulsion_type": "electric_assist", "max_range_meters": 100000}]
WEATHER = {"utc_offset_seconds": 3600, "current": {
    "time": "2026-12-04T14:15", "temperature_2m": 8.2, "relative_humidity_2m": 83,
    "precipitation": 0.0, "wind_speed_10m": 4.8}}

SETTINGS = Settings(retry_attempts=1, retry_base_delay_s=0)


@pytest.fixture
def sources(monkeypatch):
    """Remplace les trois extractions ; chaque test peut ensuite en casser une."""
    monkeypatch.setattr(extract, "fetch_vehicles", lambda *a: VEHICLES)
    monkeypatch.setattr(extract, "fetch_vehicle_types", lambda *a: TYPES)
    monkeypatch.setattr(extract, "fetch_weather", lambda *a: WEATHER)
    return monkeypatch


def test_run_pipeline_succes(sources):
    summary = run.run_pipeline(SETTINGS, SNAPSHOT)

    assert summary["status"] == "success"
    assert summary["error"] is None
    assert (summary["received"], summary["vehicle_count"], summary["rejected"]) == (3, 2, 1)
    assert summary["available_count"] == 1          # « b » est réservé
    assert summary["critical_count"] == 1           # « a » à 10 %
    assert summary["avg_battery"] == 50.0
    assert summary["avg_range_km"] == 37.5
    assert summary["temperature_c"] == 8.2
    assert summary["weather_time"] == datetime(2026, 12, 4, 13, 15, tzinfo=timezone.utc)
    assert summary["ingested_at"] == SNAPSHOT
    assert summary["duration_s"] >= 0


def test_run_pipeline_sans_meteo_continue(sources):
    sources.setattr(extract, "fetch_weather", lambda *a: None)
    summary = run.run_pipeline(SETTINGS, SNAPSHOT)
    assert summary["status"] == "success"
    assert summary["temperature_c"] is None
    assert summary["vehicle_count"] == 2


def test_run_pipeline_vehicules_indisponibles_echoue_proprement(sources):
    def boom(*args):
        raise extract.ExtractionError("Véhicules Dott : échec après 3 tentative(s)")

    sources.setattr(extract, "fetch_vehicles", boom)
    summary = run.run_pipeline(SETTINGS, SNAPSHOT)
    assert summary["status"] == "failed"
    assert "Véhicules Dott" in summary["error"]
    assert summary["vehicle_count"] == 0


def test_run_pipeline_flux_vide(sources):
    sources.setattr(extract, "fetch_vehicles", lambda *a: [])
    summary = run.run_pipeline(SETTINGS, SNAPSHOT)
    assert summary["status"] == "success"
    assert summary["vehicle_count"] == 0
    assert summary["avg_battery"] is None


def test_run_pipeline_valeurs_par_defaut(sources):
    summary = run.run_pipeline()
    assert summary["status"] == "success"
    assert summary["ingested_at"].tzinfo is not None


def test_format_summary_succes_et_meteo_absente(sources):
    text = run.format_summary(run.run_pipeline(SETTINGS, SNAPSHOT))
    assert "SUCCESS" in text and "8.2 °C" in text and "Critiques (< 20 %) : 1" in text

    sources.setattr(extract, "fetch_weather", lambda *a: None)
    assert "Météo : indisponible" in run.format_summary(run.run_pipeline(SETTINGS, SNAPSHOT))


def test_format_summary_echec():
    summary = {"ingested_at": SNAPSHOT, "status": "failed", "error": "réseau", "duration_s": 0.1}
    text = run.format_summary(summary)
    assert "FAILED" in text and "Erreur : réseau" in text


@pytest.mark.parametrize("fails, expected_code", [(False, 0), (True, 1)])
def test_main_code_retour(sources, capsys, fails, expected_code):
    if fails:
        def boom(*args):
            raise extract.ExtractionError("panne")
        sources.setattr(extract, "fetch_vehicles", boom)

    assert run.main() == expected_code
    assert "Passage du" in capsys.readouterr().out


def test_load_settings_lit_l_environnement(monkeypatch):
    monkeypatch.setenv("WEATHER_LATITUDE", "48.9")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("ETL_RETRY_ATTEMPTS", "5")
    settings = load_settings()
    assert settings.weather_latitude == 48.9
    assert settings.log_level == "DEBUG"
    assert settings.retry_attempts == 5
