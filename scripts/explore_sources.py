"""Exploration ponctuelle des flux Dott (GBFS) : structure, types, valeurs nulles, doublons.

Sert de preuve de la méthode décrite dans docs/donnees.md (analyse reproductible).
Lancement depuis la racine du dépôt :  python scripts/explore_sources.py
"""
import sys
from pathlib import Path

# Rend le package « starter » importable quand le script est lancé depuis scripts/
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from starter.api.dott_api import get_vehicles, get_feed

vehicles = get_vehicles()
df = pd.DataFrame(vehicles)

print("Nombre de véhicules :", len(df))
print("\nColonnes et types :\n", df.dtypes)
print("\nValeurs nulles par colonne :\n", df.isna().sum())
print("\nExemple brut :\n", vehicles[0])

for col in ["current_fuel_percent", "current_range_meters", "lat", "lon", "last_reported"]:
    if col in df:
        print(f"\n{col} : min={df[col].min()}  max={df[col].max()}  médiane={df[col].median()}")

for col in ["is_disabled", "is_reserved", "vehicle_type_id"]:
    if col in df:
        print(f"\n{col} :\n{df[col].value_counts(dropna=False)}")

print("\nDoublons sur bike_id :", df["bike_id"].duplicated().sum())

try:
    types = get_feed("vehicle_types")["data"]["vehicle_types"]
    print("\nTypes de véhicules :")
    for t in types:
        print(" ", t)
except Exception as exc:
    print("\nPas de flux vehicle_types :", exc)