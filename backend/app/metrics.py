"""Métriques Prometheus exposées sur /metrics (supervision TECHNIQUE).

Prometheus fonctionne en mode « pull » : il vient lire /metrics toutes les 30 s.
- Trafic HTTP : nombre de requêtes et latence, par route et par classe de code.
- Dépendances : PostgreSQL / Cassandra joignables (mis à jour par /api/health,
  appelé toutes les 10 s par la sonde de readiness de Kubernetes).
- Pipeline : date, statut et volumes du dernier passage, lus dans
  ingestion_runs au moment où Prometheus collecte.

Le libellé « handler » est le MODÈLE de route (/api/vehicles/{vehicle_id}) et non
l'URL réelle : sinon chaque identifiant de véhicule créerait une nouvelle série.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterator, Optional

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily, Metric

from backend.app.database import DatabaseUnavailable

logger = logging.getLogger(__name__)

UNMATCHED = "non_route"
RUN_STATUSES = ("success", "partial", "failed")

REQUESTS = Counter("http_requests_total", "Requêtes HTTP traitées par l'API",
                   ["method", "handler", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Durée de traitement des requêtes HTTP",
                    ["method", "handler"])
DEPENDENCY_UP = Gauge("mobility_dependency_up",
                      "1 si la base répond (contrôle de /api/health), 0 sinon", ["dependency"])


def observe(method: str, handler: Optional[str], status_code: int, seconds: float) -> None:
    handler = handler or UNMATCHED
    REQUESTS.labels(method, handler, f"{status_code // 100}xx").inc()
    LATENCY.labels(method, handler).observe(seconds)


def set_dependency(name: str, up: bool) -> None:
    DEPENDENCY_UP.labels(name).set(1 if up else 0)


class IngestionCollector:
    """Lit le dernier passage du pipeline à chaque collecte de Prometheus."""

    def __init__(self) -> None:
        self.source: Optional[Callable[[], Optional[dict[str, Any]]]] = None

    def collect(self) -> Iterator[Metric]:
        if self.source is None:
            return
        try:
            run = self.source()
        except DatabaseUnavailable:
            logger.warning("Métriques du pipeline indisponibles : PostgreSQL injoignable")
            return
        if run is None:
            return
        yield GaugeMetricFamily("mobility_last_ingestion_timestamp_seconds",
                                "Date (epoch) du dernier passage du pipeline",
                                value=run["ingested_at"].timestamp())
        if run.get("last_success_at") is not None:
            yield GaugeMetricFamily("mobility_last_success_timestamp_seconds",
                                    "Date (epoch) du dernier passage réussi",
                                    value=run["last_success_at"].timestamp())
        status = GaugeMetricFamily("mobility_last_ingestion_status",
                                   "Statut du dernier passage (1 = statut courant)", labels=["status"])
        for name in RUN_STATUSES:
            status.add_metric([name], 1 if run["status"] == name else 0)
        yield status
        yield GaugeMetricFamily("mobility_last_ingestion_vehicles",
                                "Véhicules valides du dernier passage", value=run["vehicle_count"] or 0)
        yield GaugeMetricFamily("mobility_last_ingestion_snapshots_written",
                                "Lignes écrites dans Cassandra au dernier passage",
                                value=run["snapshots_written"] or 0)


INGESTION = IngestionCollector()
REGISTRY.register(INGESTION)


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
