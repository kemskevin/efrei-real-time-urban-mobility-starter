"""Logique pure du tableau de bord : aucun appel réseau, aucun Streamlit.

Tout ce qui se teste sans navigateur est ici : construction des filtres envoyés
à l'API, couleurs des niveaux de batterie, mise en forme des données pour les
graphiques et la carte, fraîcheur de la dernière ingestion.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pandas as pd

TZ = "Europe/Paris"

# Seuils et couleurs du cahier des charges (affichage indicatif)
CRITICAL_BELOW = 20.0
LOW_BELOW = 40.0
LEVEL_LABELS = {
    "critique": "Critique (< 20 %)",
    "faible": "Faible (20–40 %)",
    "correct": "Correct (≥ 40 %)",
    "inconnu": "Inconnu",
}
LEVEL_COLORS = {            # hexadécimal pour Plotly
    "critique": "#d62728",
    "faible": "#ff7f0e",
    "correct": "#2ca02c",
    "inconnu": "#9e9e9e",
}
LEVEL_ORDER = list(LEVEL_LABELS)

AVAILABILITY_OPTIONS = ("Tous", "Disponibles", "Indisponibles")
ALL_TYPES = "Tous"
PERIODS = {"Dernière heure": timedelta(hours=1), "6 heures": timedelta(hours=6),
           "24 heures": timedelta(hours=24), "7 jours": timedelta(days=7)}
STALE_AFTER_MIN = 15        # 3 passages manqués (CronJob toutes les 5 min)


def level_for_pct(pct: Optional[float]) -> str:
    """Niveau de batterie d'un pourcentage (mêmes règles que l'ETL)."""
    if pct is None or pd.isna(pct):
        return "inconnu"
    if pct < CRITICAL_BELOW:
        return "critique"
    if pct < LOW_BELOW:
        return "faible"
    return "correct"


def hex_to_rgba(color: str, alpha: int = 200) -> list[int]:
    """'#d62728' -> [214, 39, 40, 200] (format attendu par PyDeck)."""
    color = color.lstrip("#")
    return [int(color[i:i + 2], 16) for i in (0, 2, 4)] + [alpha]


LEVEL_RGBA = {level: hex_to_rgba(color) for level, color in LEVEL_COLORS.items()}


def filter_params(battery: tuple[int, int], range_min: int, availability: str,
                  vehicle_type: str, critical_only: bool) -> dict[str, Any]:
    """Filtres de la barre latérale -> paramètres de l'API.

    Un filtre laissé à sa valeur neutre n'est pas envoyé : l'API ne filtre pas.
    « Critiques uniquement » (cas d'usage < 20 %) remplace le curseur de batterie.
    """
    params: dict[str, Any] = {}
    if critical_only:
        params["battery_level"] = "critique"
    else:
        low, high = battery
        if low > 0:
            params["battery_min"] = low
        if high < 100:
            params["battery_max"] = high
    if range_min > 0:
        params["range_min"] = range_min
    if availability == "Disponibles":
        params["available"] = "true"
    elif availability == "Indisponibles":
        params["available"] = "false"
    if vehicle_type and vehicle_type != ALL_TYPES:
        params["vehicle_type"] = vehicle_type
    return params


def type_options(types: list[dict]) -> list[str]:
    """Liste du filtre « type », construite à partir des types présents en base."""
    return [ALL_TYPES] + sorted({t["vehicle_type"] for t in types if t.get("vehicle_type")})


def period_bounds(label: str, now: datetime) -> tuple[datetime, datetime]:
    return now - PERIODS[label], now


def availability_rate(kpis: dict) -> Optional[float]:
    """Part des véhicules disponibles, en % (None si aucun véhicule)."""
    total = kpis.get("total") or 0
    if total == 0:
        return None
    return round(100 * (kpis.get("available") or 0) / total, 1)


def fmt_number(value: Optional[float], unit: str = "", decimals: int = 0) -> str:
    """12345.6 -> '12 346' ; None -> '—' (séparateur de milliers français)."""
    if value is None:
        return "—"
    text = f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")
    return f"{text} {unit}".strip()


def to_local(value: Optional[str]) -> Optional[pd.Timestamp]:
    """Date ISO de l'API (UTC) -> heure de Paris."""
    if not value:
        return None
    return pd.Timestamp(value).tz_convert(TZ)


def freshness(ingested_at: Optional[str], now: datetime) -> dict[str, Any]:
    """Âge de la dernière ingestion : minutes, libellé, données périmées ou non."""
    when = to_local(ingested_at)
    if when is None:
        return {"when": None, "minutes": None, "stale": True, "label": "aucune ingestion"}
    minutes = max(0.0, (now - when.to_pydatetime()).total_seconds() / 60)
    label = "à l'instant" if minutes < 1 else f"il y a {int(minutes)} min"
    return {"when": when, "minutes": minutes, "stale": minutes > STALE_AFTER_MIN, "label": label}


def vehicles_frame(items: list[dict]) -> pd.DataFrame:
    """Véhicules de l'API -> tableau prêt pour la carte et la liste."""
    columns = ["vehicle_id", "vehicle_type", "lat", "lon", "battery_pct", "range_km",
               "battery_level", "is_available", "is_reserved", "is_disabled", "last_reported"]
    df = pd.DataFrame(items, columns=columns)
    if df.empty:
        df["color"] = pd.Series(dtype=object)
        df["level_label"] = pd.Series(dtype=object)
        return df
    df["battery_level"] = df["battery_level"].fillna("inconnu")
    df["color"] = df["battery_level"].map(lambda lvl: LEVEL_RGBA.get(lvl, LEVEL_RGBA["inconnu"]))
    df["level_label"] = df["battery_level"].map(lambda lvl: LEVEL_LABELS.get(lvl, lvl))
    df["last_reported"] = pd.to_datetime(df["last_reported"], utc=True).dt.tz_convert(TZ)
    return df.dropna(subset=["lat", "lon"])


def map_center(df: pd.DataFrame) -> tuple[float, float]:
    """Centre de la carte : barycentre des véhicules (Paris par défaut)."""
    if df.empty:
        return 48.8566, 2.3522
    return float(df["lat"].mean()), float(df["lon"].mean())


def buckets_frame(distribution: dict, colored: bool = True) -> pd.DataFrame:
    """Tranches de l'API -> tableau ; chaque tranche reçoit le niveau de sa borne basse."""
    df = pd.DataFrame(distribution.get("buckets", []), columns=["label", "min", "max", "count"])
    if colored:
        df["niveau"] = df["min"].map(lambda low: LEVEL_LABELS[level_for_pct(low)])
    return df


def levels_frame(distribution: dict) -> pd.DataFrame:
    """Nombre de véhicules par niveau, dans l'ordre critique -> correct."""
    levels = distribution.get("levels", {})
    rows = [{"niveau": LEVEL_LABELS[lvl], "count": levels[lvl]}
            for lvl in LEVEL_ORDER if levels.get(lvl)]
    return pd.DataFrame(rows, columns=["niveau", "count"])


def status_frame(status: dict) -> pd.DataFrame:
    labels = {"available": "Disponibles", "reserved": "Réservés", "disabled": "Désactivés"}
    return pd.DataFrame([{"statut": label, "count": status.get(key, 0)}
                         for key, label in labels.items()])


def history_frame(points: list[dict]) -> pd.DataFrame:
    columns = ["ingested_at", "status", "vehicle_count", "available_count",
               "critical_count", "avg_battery", "avg_range_km", "temperature_c"]
    df = pd.DataFrame(points, columns=columns)
    if not df.empty:
        df["ingested_at"] = pd.to_datetime(df["ingested_at"], utc=True).dt.tz_convert(TZ)
    return df


def snapshots_frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["snapshot_ts", "vehicles", "avg_battery",
                                     "min_battery", "max_battery"])
    if not df.empty:
        df["snapshot_ts"] = pd.to_datetime(df["snapshot_ts"], utc=True).dt.tz_convert(TZ)
    return df


def recent_hours(now: datetime, count: int = 6) -> dict[str, str]:
    """Dernières heures (partitions Cassandra) : {libellé Paris: clé UTC '2026-12-06T18'}."""
    now_utc = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    hours = {}
    for back in range(count):
        hour = now_utc - timedelta(hours=back)
        local = pd.Timestamp(hour).tz_convert(TZ)
        hours[f"{local:%d/%m %Hh}–{(local + timedelta(hours=1)):%Hh}"] = hour.strftime("%Y-%m-%dT%H")
    return hours


def selected_vehicle_id(event: Any, layer_id: str = "vehicles") -> Optional[str]:
    """Identifiant du véhicule cliqué sur la carte (None si aucun)."""
    try:
        objects = event["selection"]["objects"].get(layer_id) or []
    except (KeyError, TypeError, AttributeError):
        return None
    return objects[0].get("vehicle_id") if objects else None


def vehicle_card(vehicle: dict) -> list[tuple[str, str]]:
    """Fiche détail d'un véhicule : (libellé, valeur) prêts à afficher."""
    status = ("Désactivé" if vehicle.get("is_disabled")
              else "Réservé" if vehicle.get("is_reserved") else "Disponible")
    reported = to_local(vehicle.get("last_reported"))
    return [
        ("Identifiant", vehicle.get("vehicle_id", "—")),
        ("Type", vehicle.get("vehicle_type") or "—"),
        ("Batterie", fmt_number(vehicle.get("battery_pct"), "%")),
        ("Niveau", LEVEL_LABELS.get(vehicle.get("battery_level") or "inconnu", "—")),
        ("Autonomie", fmt_number(vehicle.get("range_km"), "km", 1)),
        ("Statut", status),
        ("Position", f"{vehicle.get('lat', 0):.5f}, {vehicle.get('lon', 0):.5f}"),
        ("Dernier signal", f"{reported:%d/%m %H:%M}" if reported is not None else "—"),
        ("Âge de la donnée", fmt_number(vehicle.get("data_age_min"), "min", 1)),
    ]
