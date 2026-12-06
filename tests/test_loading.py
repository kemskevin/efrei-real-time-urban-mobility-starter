"""Tests des conversions communes aux deux chargements."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from data_pipeline.loading import dataframe_rows, to_python

TS = datetime(2026, 12, 6, 14, 5, tzinfo=timezone.utc)


@pytest.mark.parametrize("value, expected", [
    (None, None),
    (pd.NaT, None),
    (float("nan"), None),
    (np.float64("nan"), None),
    (np.float64(12.5), 12.5),
    (np.int64(7), 7),
    (np.bool_(True), True),
    ("texte", "texte"),
    (3, 3),
])
def test_to_python(value, expected):
    converted = to_python(value)
    assert converted == expected
    assert type(converted) is type(expected)


def test_to_python_timestamp_garde_le_fuseau():
    converted = to_python(pd.Timestamp(TS))
    assert type(converted) is datetime
    assert converted == TS and converted.tzinfo is not None


def test_dataframe_rows_ordre_des_colonnes_et_types_natifs():
    df = pd.DataFrame({
        "b": [1.5, np.nan],
        "a": ["x", "y"],
        "flag": [True, False],
        "ts": [pd.Timestamp(TS), pd.NaT],
    })
    rows = dataframe_rows(df, ["a", "b", "flag", "ts"])
    assert rows == [("x", 1.5, True, TS), ("y", None, False, None)]
    assert all(type(v) is bool for v in (rows[0][2], rows[1][2]))
