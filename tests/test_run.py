"""Tests de l'orchestration d'un passage du pipeline (sans réseau)."""
from datetime import datetime, timezone

import pytest

from data_pipeline import extract, run
from data_pipeline.config import Settings, load_settings
from data_pipeline.loading import LoadError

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


class FakePostgres:
    def __init__(self, error=None):
        self.error, self.saved = error, []

    def save_run(self, summary, vehicles=None):
        if self.error:
            raise LoadError(self.error)
        self.saved.append((dict(summary), vehicles))
        return 7


class FakeCassandra:
    def __init__(self, error=None):
        self.error, self.saved, self.closed = error, [], False

    def save_snapshots(self, vehicles, snapshot_ts):
        if self.error:
            raise LoadError(self.error)
        self.saved.append((vehicles, snapshot_ts))
        return len(vehicles)

    def close(self):
        self.closed = True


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


def test_run_pipeline_charge_les_deux_bases(sources):
    postgres, cassandra = FakePostgres(), FakeCassandra()
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=postgres, cassandra=cassandra)

    assert summary["status"] == "success" and summary["run_id"] == 7
    assert summary["snapshots_written"] == 2
    vehicles, ts = cassandra.saved[0]
    assert len(vehicles) == 2 and ts == SNAPSHOT
    recorded, current = postgres.saved[0]
    assert recorded["status"] == "success" and recorded["snapshots_written"] == 2
    assert len(current) == 2


def test_run_pipeline_cassandra_en_panne_passage_partiel(sources):
    postgres = FakePostgres()
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=postgres,
                               cassandra=FakeCassandra(error="Cassandra : QUORUM impossible"))

    assert summary["status"] == "partial"
    assert "QUORUM" in summary["error"]
    recorded, current = postgres.saved[0]
    assert recorded["status"] == "partial"       # le journal garde la trace de la panne
    assert len(current) == 2                     # l'état courant est quand même à jour


def test_run_pipeline_postgres_en_panne_passage_echoue(sources):
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=FakePostgres(error="PostgreSQL : refus"),
                               cassandra=FakeCassandra())
    assert summary["status"] == "failed"
    assert summary["error"] == "PostgreSQL : refus"
    assert summary["run_id"] is None


def test_run_pipeline_les_deux_pannes_cumulent_les_erreurs(sources):
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=FakePostgres(error="PG KO"),
                               cassandra=FakeCassandra(error="CASS KO"))
    assert summary["status"] == "failed"
    assert summary["error"] == "CASS KO; PG KO"


def test_run_pipeline_echec_extraction_est_journalise(sources):
    def boom(*args):
        raise extract.ExtractionError("API Dott injoignable")

    sources.setattr(extract, "fetch_vehicles", boom)
    postgres, cassandra = FakePostgres(), FakeCassandra()
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=postgres, cassandra=cassandra)

    assert summary["status"] == "failed" and summary["run_id"] == 7
    recorded, current = postgres.saved[0]
    assert recorded["error"] == "API Dott injoignable"
    assert current is None                        # pas de véhicules : état courant conservé
    assert cassandra.saved == []


def test_format_summary_affiche_run_id_et_historique(sources):
    summary = run.run_pipeline(SETTINGS, SNAPSHOT, postgres=FakePostgres(), cassandra=FakeCassandra())
    text = run.format_summary(summary)
    assert "(run_id 7)" in text and "Historique Cassandra : 2 ligne(s)" in text


@pytest.mark.parametrize("fails, cassandra_error, expected_code", [
    (False, None, 0),
    (True, None, 1),
    (False, "Cassandra KO", 1),                   # partial -> code 1 : le Job est en échec
])
def test_main_code_retour(sources, capsys, fails, cassandra_error, expected_code):
    if fails:
        def boom(*args):
            raise extract.ExtractionError("panne")
        sources.setattr(extract, "fetch_vehicles", boom)
    cassandra = FakeCassandra(error=cassandra_error)
    sources.setattr(run, "build_stores", lambda settings: (FakePostgres(), cassandra))

    assert run.main() == expected_code
    assert "Passage du" in capsys.readouterr().out
    assert cassandra.closed                       # connexion fermée même en cas d'échec


def test_build_stores_ne_se_connecte_pas():
    postgres, cassandra = run.build_stores(Settings(cassandra_hosts=("cassandra-0",)))
    assert cassandra.hosts == ("cassandra-0",)
    assert cassandra._session is None


def test_load_settings_lit_l_environnement(monkeypatch):
    monkeypatch.setenv("WEATHER_LATITUDE", "48.9")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("ETL_RETRY_ATTEMPTS", "5")
    monkeypatch.setenv("CASSANDRA_HOSTS", "cassandra-0.cassandra, cassandra-1.cassandra,")
    monkeypatch.setenv("CASSANDRA_RF", "3")
    monkeypatch.setenv("CASSANDRA_WRITE_CONSISTENCY", "quorum")
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    settings = load_settings()
    assert settings.weather_latitude == 48.9
    assert settings.log_level == "DEBUG"
    assert settings.retry_attempts == 5
    assert settings.cassandra_hosts == ("cassandra-0.cassandra", "cassandra-1.cassandra")
    assert settings.cassandra_rf == 3
    assert settings.cassandra_write_consistency == "QUORUM"
    assert settings.postgres_host == "postgres"
