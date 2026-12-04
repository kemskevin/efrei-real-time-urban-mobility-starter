"""Tests des règles de transformation (docs/donnees.md §5)."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from data_pipeline import transform as t

SNAPSHOT = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)
SNAPSHOT_EPOCH = int(SNAPSHOT.timestamp())

VEHICLE_TYPES = [
    {
        "vehicle_type_id": "dott_bicycle",
        "form_factor": "bicycle",
        "propulsion_type": "electric_assist",
        "max_range_meters": 100000,
    }
]


def make_vehicle(**overrides):
    """Véhicule brut valide, au format GBFS ; on modifie seulement ce que le test vérifie."""
    vehicle = {
        "bike_id": "v1",
        "vehicle_type_id": "dott_bicycle",
        "lat": 48.8566,
        "lon": 2.3522,
        "current_fuel_percent": 0.81,
        "current_range_meters": 61864,
        "is_disabled": False,
        "is_reserved": False,
        "last_reported": SNAPSHOT_EPOCH - 600,
        "pricing_plan_id": "plan",
        "rental_uris": {"ios": "https://example.com"},
    }
    vehicle.update(overrides)
    return vehicle


# --- Règle 2 : batterie ---------------------------------------------------------

def test_normalize_battery_ratio_vers_pourcentage():
    assert t.normalize_battery(pd.Series([0.0, 0.5, 1.0, 0.093])).tolist() == [0.0, 50.0, 100.0, 9.3]


def test_normalize_battery_hors_bornes_et_invalide_deviennent_nan():
    assert t.normalize_battery(pd.Series([1.5, -0.1, "abc", None])).isna().all()


# --- Règle 3 : autonomie --------------------------------------------------------

def test_range_to_km_conversion():
    assert t.range_to_km(pd.Series([2400, 61864])).tolist() == [2.4, 61.9]


def test_range_to_km_invalide_devient_nan():
    assert t.range_to_km(pd.Series([-5, 150000, "x", None])).isna().all()


def test_range_to_km_borne_par_type():
    result = t.range_to_km(pd.Series([30000, 30000]), pd.Series([50000, 20000]))
    assert result.iloc[0] == 30.0
    assert pd.isna(result.iloc[1])


# --- Règle 4 : dates ------------------------------------------------------------

def test_parse_last_reported_epoch_vers_utc():
    result = t.parse_last_reported(pd.Series([1796389895]))
    assert result.iloc[0] == pd.Timestamp("2026-12-04T13:11:35Z")


def test_parse_last_reported_invalide_devient_nat():
    assert t.parse_last_reported(pd.Series(["abc", None])).isna().all()


def test_compute_data_age_min():
    last = t.parse_last_reported(pd.Series([SNAPSHOT_EPOCH - 90]))
    assert t.compute_data_age_min(last, SNAPSHOT).iloc[0] == 1.5


# --- Règle 5 : coordonnées ------------------------------------------------------

def test_filter_valid_coordinates_rejette_hors_zone_et_nulles():
    df = pd.DataFrame({
        "lat": [48.86, 45.76, None, 48.86, "abc"],
        "lon": [2.35, 4.83, 2.35, 2.60, 2.35],
    })
    result = t.filter_valid_coordinates(df)
    assert len(result) == 1
    assert result.iloc[0]["lat"] == 48.86


# --- Règle 6 : doublons ---------------------------------------------------------

def test_deduplicate_garde_le_plus_recent():
    df = pd.DataFrame({
        "vehicle_id": ["a", "a", "b"],
        "last_reported": pd.to_datetime([100, 200, 150], unit="s", utc=True),
        "marker": ["ancien", "recent", "b"],
    })
    result = t.deduplicate(df)
    assert len(result) == 2
    assert result.loc[result["vehicle_id"] == "a", "marker"].item() == "recent"


# --- Règles 7 et 8 : booléens et disponibilité ----------------------------------

def test_clean_bool_manquant_devient_false():
    assert t.clean_bool(pd.Series([True, None, False])).tolist() == [True, False, False]


@pytest.mark.parametrize(
    "disabled, reserved, expected",
    [(False, False, True), (True, False, False), (False, True, False), (True, True, False)],
)
def test_compute_availability(disabled, reserved, expected):
    df = pd.DataFrame({"is_disabled": [disabled], "is_reserved": [reserved]})
    assert t.compute_availability(df).item() is expected


# --- Règle 9 : niveaux de batterie (bornes du cahier des charges) ---------------

@pytest.mark.parametrize(
    "pct, expected",
    [
        (0, "critique"), (19.9, "critique"),
        (20, "faible"), (39.9, "faible"),
        (40, "correct"), (100, "correct"),
        (None, "inconnu"), (float("nan"), "inconnu"),
    ],
)
def test_battery_level(pct, expected):
    assert t.battery_level(pct) == expected


# --- Règle 10 : référentiel des types -------------------------------------------

def test_index_vehicle_types_ignore_les_entrees_invalides():
    index = t.index_vehicle_types(VEHICLE_TYPES + [{"form_factor": "scooter"}, "pas un dict"])
    assert list(index.index) == ["dott_bicycle"]


def test_index_vehicle_types_vide():
    assert t.index_vehicle_types(None).empty


# --- Orchestration : transform_vehicles -----------------------------------------

def test_transform_vehicles_cas_nominal():
    result = t.transform_vehicles([make_vehicle()], VEHICLE_TYPES, SNAPSHOT)

    assert (result.received, result.valid, result.rejected, result.duplicates_removed) == (1, 1, 0, 0)
    row = result.vehicles.iloc[0]
    assert list(result.vehicles.columns) == t.OUTPUT_COLUMNS
    assert row["vehicle_id"] == "v1"
    assert row["battery_pct"] == 81.0
    assert row["range_km"] == 61.9
    assert row["battery_level"] == "correct"
    assert row["form_factor"] == "bicycle"
    assert bool(row["is_available"]) is True
    assert row["data_age_min"] == 10.0
    assert row["snapshot_ts"] == pd.Timestamp(SNAPSHOT)


def test_transform_vehicles_rejets_doublons_et_cas_degrades():
    raw = [
        make_vehicle(bike_id="ok"),
        make_vehicle(bike_id="hors-zone", lat=45.76, lon=4.83),
        make_vehicle(bike_id=None),
        make_vehicle(bike_id="dup", last_reported=SNAPSHOT_EPOCH - 300, current_fuel_percent=0.10),
        make_vehicle(bike_id="dup", last_reported=SNAPSHOT_EPOCH - 900, current_fuel_percent=0.90),
        make_vehicle(bike_id="inconnu", vehicle_type_id="scooter_x", is_reserved=None,
                     current_fuel_percent=3.0),
    ]
    result = t.transform_vehicles(raw, VEHICLE_TYPES, SNAPSHOT)
    df = result.vehicles.set_index("vehicle_id")

    assert result.received == 6
    assert result.rejected == 2            # hors zone + sans identifiant
    assert result.duplicates_removed == 1
    assert sorted(df.index) == ["dup", "inconnu", "ok"]

    assert df.loc["dup", "battery_pct"] == 10.0          # le plus récent est gardé
    assert df.loc["dup", "battery_level"] == "critique"
    assert df.loc["inconnu", "form_factor"] == "inconnu"
    assert pd.isna(df.loc["inconnu", "battery_pct"])     # 3.0 hors [0, 1]
    assert df.loc["inconnu", "battery_level"] == "inconnu"
    assert bool(df.loc["inconnu", "is_reserved"]) is False


def test_transform_vehicles_sans_referentiel_de_types():
    result = t.transform_vehicles([make_vehicle()], None, SNAPSHOT)
    row = result.vehicles.iloc[0]
    assert row["form_factor"] == "inconnu"
    assert row["range_km"] == 61.9        # borne par défaut : 100 km


def test_transform_vehicles_flux_vide():
    result = t.transform_vehicles([], VEHICLE_TYPES, SNAPSHOT)
    assert result.vehicles.empty
    assert list(result.vehicles.columns) == t.OUTPUT_COLUMNS
    assert result.received == 0


def test_transform_vehicles_snapshot_par_defaut():
    result = t.transform_vehicles([make_vehicle()], VEHICLE_TYPES)
    assert result.vehicles.iloc[0]["snapshot_ts"].tzinfo is not None


# --- Météo ----------------------------------------------------------------------

WEATHER_PAYLOAD = {
    "utc_offset_seconds": 3600,
    "current": {
        "time": "2026-12-04T14:15",
        "temperature_2m": 8.2,
        "relative_humidity_2m": 83,
        "precipitation": 0.0,
        "wind_speed_10m": 4.8,
    },
}


def test_transform_weather_conversion_utc():
    result = t.transform_weather(WEATHER_PAYLOAD)
    assert result["weather_time"] == datetime(2026, 12, 4, 13, 15, tzinfo=timezone.utc)
    assert result["temperature_c"] == 8.2
    assert result["humidity_pct"] == 83.0
    assert result["precipitation_mm"] == 0.0
    assert result["wind_kmh"] == 4.8


@pytest.mark.parametrize("payload", [None, {}, {"current": None}])
def test_transform_weather_absente(payload):
    assert all(value is None for value in t.transform_weather(payload).values())


def test_transform_weather_valeurs_invalides():
    payload = {"current": {"time": "pas une date", "temperature_2m": "abc"}}
    result = t.transform_weather(payload)
    assert result["weather_time"] is None
    assert result["temperature_c"] is None
