"""Logique pure du tableau de bord (frontend/logic.py) : sans réseau ni Streamlit."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from frontend import logic

NOW = datetime(2026, 12, 6, 19, 40, tzinfo=timezone.utc)


@pytest.mark.parametrize("pct, level", [
    (0, "critique"), (19.9, "critique"), (20, "faible"), (39.9, "faible"),
    (40, "correct"), (100, "correct"), (None, "inconnu"), (float("nan"), "inconnu"),
])
def test_level_for_pct_suit_les_seuils_du_cahier_des_charges(pct, level):
    assert logic.level_for_pct(pct) == level


def test_couleurs_rouge_orange_vert():
    assert logic.hex_to_rgba("#d62728") == [214, 39, 40, 200]
    assert logic.LEVEL_RGBA["critique"][:3] == [214, 39, 40]
    assert set(logic.LEVEL_COLORS) == set(logic.LEVEL_LABELS)


def test_filtres_neutres_non_envoyes():
    assert logic.filter_params((0, 100), 0, "Tous", "Tous", False) == {}


def test_filtres_complets():
    params = logic.filter_params((10, 80), 15, "Disponibles", "dott_bicycle", False)
    assert params == {"battery_min": 10, "battery_max": 80, "range_min": 15,
                      "available": "true", "vehicle_type": "dott_bicycle"}
    assert logic.filter_params((0, 100), 0, "Indisponibles", "", False) == {"available": "false"}


def test_critiques_uniquement_remplace_le_curseur_batterie():
    params = logic.filter_params((50, 90), 0, "Tous", "Tous", True)
    assert params == {"battery_level": "critique"}


def test_type_options_sans_doublon_et_trie():
    types = [{"vehicle_type": "b"}, {"vehicle_type": "a"}, {"vehicle_type": "b"}, {}]
    assert logic.type_options(types) == ["Tous", "a", "b"]


def test_periode():
    start, end = logic.period_bounds("6 heures", NOW)
    assert end == NOW and end - start == timedelta(hours=6)


def test_taux_de_disponibilite():
    assert logic.availability_rate({"total": 200, "available": 150}) == 75.0
    assert logic.availability_rate({"total": 0, "available": 0}) is None


def test_format_francais():
    assert logic.fmt_number(5072) == "5 072"
    assert logic.fmt_number(52.44, "%", 1) == "52,4 %"
    assert logic.fmt_number(None, "km") == "—"


def test_fraicheur():
    recent = logic.freshness("2026-12-06T19:35:00Z", NOW)
    assert recent["label"] == "il y a 5 min" and not recent["stale"]
    assert recent["when"].tz is not None and recent["when"].hour == 20      # heure de Paris
    assert logic.freshness("2026-12-06T19:39:30Z", NOW)["label"] == "à l'instant"
    assert logic.freshness("2026-12-06T19:00:00Z", NOW)["stale"]
    assert logic.freshness(None, NOW) == {"when": None, "minutes": None, "stale": True,
                                          "label": "aucune ingestion"}


VEHICLES = [
    {"vehicle_id": "v1", "vehicle_type": "dott_bicycle", "lat": 48.85, "lon": 2.35, "battery_pct": 9.0,
     "range_km": 3.3, "battery_level": "critique", "is_available": True, "is_reserved": False,
     "is_disabled": False, "last_reported": "2026-12-06T19:20:51Z", "data_age_min": 14.2},
    {"vehicle_id": "v2", "vehicle_type": "dott_bicycle", "lat": 48.87, "lon": 2.33, "battery_pct": None,
     "range_km": None, "battery_level": None, "is_available": False, "is_reserved": True,
     "is_disabled": False, "last_reported": "2026-12-06T19:30:00Z"},
    {"vehicle_id": "v3", "vehicle_type": "x", "lat": None, "lon": None, "battery_pct": 50,
     "range_km": 30, "battery_level": "correct", "is_available": True, "is_reserved": False,
     "is_disabled": False, "last_reported": None},
]


def test_vehicles_frame_couleurs_et_positions():
    df = logic.vehicles_frame(VEHICLES)
    assert list(df["vehicle_id"]) == ["v1", "v2"]                # sans position -> pas sur la carte
    assert df.loc[0, "color"] == logic.LEVEL_RGBA["critique"]
    assert df.loc[1, "battery_level"] == "inconnu"
    assert df.loc[1, "level_label"] == "Inconnu"
    assert str(df["last_reported"].dt.tz) == logic.TZ


def test_vehicles_frame_vide_et_centre():
    df = logic.vehicles_frame([])
    assert df.empty and "color" in df.columns
    assert logic.map_center(df) == (48.8566, 2.3522)
    lat, lon = logic.map_center(logic.vehicles_frame(VEHICLES))
    assert lat == pytest.approx(48.86) and lon == pytest.approx(2.34)


def test_tranches_colorees_par_borne_basse():
    dist = {"buckets": [{"label": "10-20", "min": 10.0, "max": 20.0, "count": 4},
                        {"label": "20-30", "min": 20.0, "max": 30.0, "count": 5},
                        {"label": "40-50", "min": 40.0, "max": 50.0, "count": 6}]}
    df = logic.buckets_frame(dist)
    assert list(df["niveau"]) == [logic.LEVEL_LABELS[x] for x in ("critique", "faible", "correct")]
    assert "niveau" not in logic.buckets_frame(dist, colored=False)
    assert logic.buckets_frame({}).empty


def test_niveaux_dans_l_ordre_sans_zero():
    df = logic.levels_frame({"levels": {"correct": 3, "critique": 1, "faible": 0}})
    assert list(df["niveau"]) == [logic.LEVEL_LABELS["critique"], logic.LEVEL_LABELS["correct"]]
    assert logic.levels_frame({}).empty


def test_statuts():
    df = logic.status_frame({"available": 5, "reserved": 2})
    assert df.to_dict("records") == [{"statut": "Disponibles", "count": 5},
                                     {"statut": "Réservés", "count": 2},
                                     {"statut": "Désactivés", "count": 0}]


def test_historique_et_snapshots_en_heure_de_paris():
    hist = logic.history_frame([{"ingested_at": "2026-12-06T18:45:39Z", "avg_battery": 52.5,
                                 "critical_count": 517}])
    assert hist.loc[0, "ingested_at"].hour == 19
    assert logic.history_frame([]).empty
    snaps = logic.snapshots_frame([{"snapshot_ts": "2026-12-06T19:00:01Z", "vehicles": 5087,
                                    "avg_battery": 52.7, "min_battery": 9, "max_battery": 100}])
    assert snaps.loc[0, "snapshot_ts"].hour == 20
    assert logic.snapshots_frame([]).empty


def test_heures_recentes_cles_utc_libelles_paris():
    hours = logic.recent_hours(NOW, 3)
    assert list(hours.values()) == ["2026-12-06T19", "2026-12-06T18", "2026-12-06T17"]
    assert next(iter(hours)) == "06/12 20h–21h"


@pytest.mark.parametrize("event, expected", [
    ({"selection": {"objects": {"vehicles": [{"vehicle_id": "v1"}]}}}, "v1"),
    ({"selection": {"objects": {"vehicles": []}}}, None),
    ({"selection": {"objects": {}}}, None),
    ({}, None),
    (None, None),
])
def test_vehicule_selectionne_sur_la_carte(event, expected):
    assert logic.selected_vehicle_id(event) == expected


def test_fiche_vehicule():
    card = dict(logic.vehicle_card(VEHICLES[0]))
    assert card["Batterie"] == "9 %" and card["Statut"] == "Disponible"
    assert card["Niveau"] == "Critique (< 20 %)"
    assert card["Dernier signal"] == "06/12 20:20"
    assert card["Âge de la donnée"] == "14,2 min"
    assert dict(logic.vehicle_card(VEHICLES[1]))["Statut"] == "Réservé"
    other = dict(logic.vehicle_card({"vehicle_id": "x", "is_disabled": True}))
    assert other["Statut"] == "Désactivé" and other["Dernier signal"] == "—"


def test_to_local():
    assert logic.to_local(None) is None
    assert logic.to_local("2026-06-01T10:00:00Z") == pd.Timestamp("2026-06-01T12:00:00+02:00")
