"""Tests de l'extraction : tentatives répétées et dégradation contrôlée.

Aucun appel réseau : les fonctions du starter sont remplacées (monkeypatch)
et l'attente entre deux tentatives est neutralisée.
"""
import pytest

from data_pipeline import extract
from starter.api import dott_api, weather_api


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Enregistre les attentes demandées au lieu de dormir réellement."""
    delays = []
    monkeypatch.setattr(extract, "_sleep", delays.append)
    return delays


def flaky(failures, result, error=dott_api.GBFSError):
    """Fonction qui échoue `failures` fois puis renvoie `result`."""
    calls = {"count": 0}

    def _func(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] <= failures:
            raise error("panne simulée")
        return result

    _func.calls = calls
    return _func


# --- with_retry -----------------------------------------------------------------

def test_with_retry_succes_immediat(no_sleep):
    func = flaky(0, "ok")
    assert extract.with_retry(func, "test") == "ok"
    assert func.calls["count"] == 1
    assert no_sleep == []


def test_with_retry_reussit_apres_echecs_avec_backoff(no_sleep):
    func = flaky(2, "ok")
    assert extract.with_retry(func, "test", attempts=3, base_delay_s=1) == "ok"
    assert func.calls["count"] == 3
    assert no_sleep == [1, 2]          # attente croissante : 1 s puis 2 s


def test_with_retry_echec_definitif(no_sleep):
    func = flaky(5, "ok")
    with pytest.raises(extract.ExtractionError, match="3 tentative"):
        extract.with_retry(func, "test", attempts=3)
    assert func.calls["count"] == 3


def test_with_retry_ne_rattrape_pas_les_erreurs_de_programmation():
    def bug():
        raise KeyError("bug")

    with pytest.raises(KeyError):
        extract.with_retry(bug, "test")


def test_with_retry_attempts_invalide():
    with pytest.raises(ValueError):
        extract.with_retry(lambda: "ok", "test", attempts=0)


# --- fetch_vehicles (source indispensable) --------------------------------------

def test_fetch_vehicles_ok(monkeypatch):
    monkeypatch.setattr(dott_api, "get_vehicles", lambda: [{"bike_id": "a"}, {"bike_id": "b"}])
    assert len(extract.fetch_vehicles()) == 2


def test_fetch_vehicles_echec_leve_une_exception(monkeypatch):
    monkeypatch.setattr(dott_api, "get_vehicles", flaky(10, []))
    with pytest.raises(extract.ExtractionError):
        extract.fetch_vehicles()


# --- fetch_vehicle_types (source secondaire) ------------------------------------

def test_fetch_vehicle_types_ok(monkeypatch):
    payload = {"data": {"vehicle_types": [{"vehicle_type_id": "dott_bicycle"}]}}
    monkeypatch.setattr(dott_api, "get_feed", lambda name: payload)
    assert extract.fetch_vehicle_types() == [{"vehicle_type_id": "dott_bicycle"}]


def test_fetch_vehicle_types_structure_invalide_renvoie_liste_vide(monkeypatch):
    monkeypatch.setattr(dott_api, "get_feed", lambda name: {"data": {"vehicle_types": "invalide"}})
    assert extract.fetch_vehicle_types() == []


def test_fetch_vehicle_types_indisponible_renvoie_liste_vide(monkeypatch):
    monkeypatch.setattr(dott_api, "get_feed", flaky(10, {}))
    assert extract.fetch_vehicle_types() == []


# --- fetch_weather (source secondaire) ------------------------------------------

def test_fetch_weather_transmet_les_coordonnees(monkeypatch):
    received = {}

    def fake(lat, lon):
        received.update(lat=lat, lon=lon)
        return {"current": {"temperature_2m": 8.2}}

    monkeypatch.setattr(weather_api, "get_current_weather", fake)
    assert extract.fetch_weather(48.85, 2.35) == {"current": {"temperature_2m": 8.2}}
    assert received == {"lat": 48.85, "lon": 2.35}


def test_fetch_weather_indisponible_renvoie_none(monkeypatch):
    monkeypatch.setattr(
        weather_api, "get_current_weather", flaky(10, {}, error=weather_api.WeatherAPIError)
    )
    assert extract.fetch_weather(48.85, 2.35) is None
