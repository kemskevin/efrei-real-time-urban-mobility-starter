"""Outils communs aux deux chargements (PostgreSQL et Cassandra)."""
from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np
import pandas as pd


class LoadError(Exception):
    """Échec d'écriture dans une base : le passage est alors marqué partial/failed."""


def to_python(value: Any) -> Any:
    """Convertit une valeur pandas/numpy en type Python natif compris par les pilotes.

    NaN / NaT -> None ; numpy.bool_ -> bool ; numpy.int64 -> int ;
    numpy.float64 -> float ; pandas.Timestamp -> datetime (fuseau conservé).
    """
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return None if math.isnan(value) else float(value)
    return value


def dataframe_rows(df: pd.DataFrame, columns: Iterable[str]) -> list[tuple[Any, ...]]:
    """Lignes du DataFrame (colonnes choisies, dans l'ordre) en tuples Python natifs."""
    columns = list(columns)
    return [tuple(to_python(value) for value in row)
            for row in df[columns].itertuples(index=False, name=None)]
