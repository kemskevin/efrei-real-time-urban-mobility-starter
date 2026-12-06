"""Client HTTP du tableau de bord : réponses, pagination, erreurs (sans réseau)."""
from datetime import datetime, timezone

import pytest
import requests

from frontend.api_client import ApiClient, ApiError


class FakeResponse:
    def __init__(self, status=200, payload=None, invalid=False):
        self.status_code = status
        self._payload = payload
        self._invalid = invalid

    def json(self):
        if self._invalid:
            raise ValueError("pas du JSON")
        return self._payload


class FakeSession:
    def __init__(self, *responses, error=None):
        self.responses = list(responses)
        self.error = error
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        if self.error:
            raise self.error
        return self.responses.pop(0)


def client(*responses, error=None):
    return ApiClient("http://api:8000/", timeout=3, session=FakeSession(*responses, error=error))


def test_url_et_parametres():
    api = client(FakeResponse(payload={"total": 1}))
    assert api.kpis({"battery_level": "critique"}) == {"total": 1}
    assert api.session.calls == [("http://api:8000/api/kpis", {"battery_level": "critique"}, 3)]


def test_from_env(monkeypatch):
    monkeypatch.setenv("API_URL", "http://backend:8000")
    monkeypatch.setenv("API_TIMEOUT_S", "4")
    api = ApiClient.from_env()
    assert api.base_url == "http://backend:8000" and api.timeout == 4.0


def test_pagination_de_tous_les_vehicules():
    api = client(FakeResponse(payload={"total": 3, "items": [{"id": 1}, {"id": 2}]}),
                 FakeResponse(payload={"total": 3, "items": [{"id": 3}]}))
    assert [v["id"] for v in api.all_vehicles({"available": "true"})] == [1, 2, 3]
    offsets = [params["offset"] for _, params, _ in api.session.calls]
    assert offsets == [0, 5000]
    assert api.session.calls[0][1]["available"] == "true"


def test_pagination_s_arrete_sur_page_vide():
    api = client(FakeResponse(payload={"total": 10, "items": []}))
    assert api.all_vehicles({}) == []
    assert len(api.session.calls) == 1


def test_404_devient_none_quand_autorise():
    assert client(FakeResponse(404, {"detail": "introuvable"})).vehicle("a/b") is None
    api = client(FakeResponse(404, {"detail": "Aucune ingestion"}))
    assert api.latest_ingestion() is None


def test_identifiant_encode_dans_l_url():
    api = client(FakeResponse(payload={"vehicle_id": "a/b"}))
    api.vehicle("a/b")
    assert api.session.calls[0][0] == "http://api:8000/api/vehicles/a%2Fb"


def test_erreur_http_avec_detail():
    with pytest.raises(ApiError) as err:
        client(FakeResponse(503, {"detail": "PostgreSQL indisponible"})).health()
    assert str(err.value) == "PostgreSQL indisponible" and err.value.status == 503


def test_erreur_http_sans_detail_lisible():
    with pytest.raises(ApiError, match="Erreur HTTP 422"):
        client(FakeResponse(422, {"detail": [{"msg": "x"}]})).status({})
    with pytest.raises(ApiError, match="Erreur HTTP 500"):
        client(FakeResponse(500, invalid=True)).vehicle_types()
    with pytest.raises(ApiError, match="Erreur HTTP 502"):
        client(FakeResponse(502, payload=["pas un objet"])).range_distribution({})


def test_api_injoignable():
    with pytest.raises(ApiError, match="API injoignable .*ConnectionError") as err:
        client(error=requests.ConnectionError("refusé")).battery_distribution({})
    assert err.value.status is None


def test_reponse_non_json():
    with pytest.raises(ApiError, match="Réponse invalide"):
        client(FakeResponse(200, invalid=True)).snapshots("2026-12-06T18")


def test_historique_dates_iso():
    api = client(FakeResponse(payload=[]))
    start = datetime(2026, 12, 6, 18, tzinfo=timezone.utc)
    end = datetime(2026, 12, 6, 19, tzinfo=timezone.utc)
    assert api.history(start, end) == []
    assert api.session.calls[0][1] == {"start": "2026-12-06T18:00:00+00:00",
                                       "end": "2026-12-06T19:00:00+00:00", "limit": 10000}
