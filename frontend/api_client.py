"""Client HTTP de l'API FastAPI : SEUL point de contact du tableau de bord avec les données.

Le tableau de bord ne lit jamais les bases directement : il passe par l'API,
comme l'exige le cahier des charges. Toute erreur réseau ou HTTP devient une
ApiError avec un message lisible, affiché tel quel à l'utilisateur.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Optional

import requests

DEFAULT_API_URL = "http://localhost:8000"
PAGE_SIZE = 5000        # maximum accepté par /api/vehicles
MAX_PAGES = 20          # garde-fou : 100 000 véhicules au plus


class ApiError(Exception):
    """L'API est injoignable ou a répondu par une erreur."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class ApiClient:
    def __init__(self, base_url: str, timeout: float = 10.0,
                 session: Optional[requests.Session] = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

    @classmethod
    def from_env(cls) -> "ApiClient":
        """URL lue dans API_URL (Kubernetes : http://backend:8000)."""
        return cls(os.getenv("API_URL", DEFAULT_API_URL),
                   timeout=float(os.getenv("API_TIMEOUT_S", "10")))

    def _get(self, path: str, params: Optional[dict[str, Any]] = None,
             allow_404: bool = False) -> Any:
        url = f"{self.base_url}{path}"
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ApiError(f"API injoignable ({self.base_url}) : {type(exc).__name__}") from exc
        if allow_404 and response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise ApiError(_detail(response), status=response.status_code)
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError(f"Réponse invalide de l'API sur {path}") from exc

    # --- Endpoints -------------------------------------------------------
    def health(self) -> dict:
        return self._get("/api/health")

    def kpis(self, params: dict) -> dict:
        return self._get("/api/kpis", params)

    def all_vehicles(self, params: dict) -> list[dict]:
        """Tous les véhicules filtrés, page après page (l'API limite à 5000 par appel)."""
        items: list[dict] = []
        for page in range(MAX_PAGES):
            data = self._get("/api/vehicles",
                             {**params, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE})
            items.extend(data["items"])
            if not data["items"] or len(items) >= data["total"]:
                break
        return items

    def vehicle(self, vehicle_id: str) -> Optional[dict]:
        return self._get(f"/api/vehicles/{requests.utils.quote(vehicle_id, safe='')}",
                         allow_404=True)

    def battery_distribution(self, params: dict) -> dict:
        return self._get("/api/stats/battery-distribution", params)

    def range_distribution(self, params: dict) -> dict:
        return self._get("/api/stats/range-distribution", params)

    def status(self, params: dict) -> dict:
        return self._get("/api/stats/status", params)

    def vehicle_types(self) -> list[dict]:
        return self._get("/api/vehicle-types")

    def latest_ingestion(self) -> Optional[dict]:
        return self._get("/api/ingestion/latest", allow_404=True)

    def history(self, start: datetime, end: datetime) -> list[dict]:
        return self._get("/api/history", {"start": start.isoformat(),
                                          "end": end.isoformat(), "limit": 10000})

    def snapshots(self, hour: str) -> list[dict]:
        return self._get("/api/history/snapshots", {"hour": hour})


def _detail(response: requests.Response) -> str:
    """Message d'erreur de l'API ({"detail": ...}) ou, à défaut, le code HTTP."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, str):
        return detail
    return f"Erreur HTTP {response.status_code}"
