"""Tests du chargement PostgreSQL, sans base réelle (connexion simulée)."""
from datetime import datetime, timezone

import pandas as pd
import psycopg
import pytest

from data_pipeline import load_postgres
from data_pipeline.config import Settings
from data_pipeline.load_postgres import (
    DELETE_STALE,
    INSERT_RUN,
    RUN_COLUMNS,
    UPSERT_VEHICLE,
    VEHICLE_COLUMNS,
    PostgresLoader,
    run_row,
)
from data_pipeline.loading import LoadError

SNAPSHOT = datetime(2026, 12, 6, 14, 5, tzinfo=timezone.utc)


def vehicles_df(n=2):
    rows = []
    for i in range(n):
        rows.append({
            "vehicle_id": f"v{i}", "vehicle_type": "dott_bicycle", "form_factor": "bicycle",
            "propulsion_type": "electric_assist", "lat": 48.86, "lon": 2.35,
            "battery_pct": 15.0 + i, "range_km": float("nan"), "is_disabled": False,
            "is_reserved": False, "is_available": True, "battery_level": "critique",
            "last_reported": pd.Timestamp(SNAPSHOT), "data_age_min": 1.0,
            "snapshot_ts": pd.Timestamp(SNAPSHOT),
        })
    return pd.DataFrame(rows)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if self.conn.fail_on and self.conn.fail_on in sql:
            raise psycopg.errors.CheckViolation("contrainte violée")
        self.conn.executed.append((sql, params))

    def executemany(self, sql, rows):
        self.conn.executed_many.append((sql, rows))

    def fetchone(self):
        return (42,)


class FakeConnection:
    """Imite psycopg : `with conn` -> commit si succès, rollback si exception."""

    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.executed, self.executed_many = [], []
        self.committed = self.rolled_back = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *exc):
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False

    def cursor(self):
        return FakeCursor(self)


def make_loader(conn):
    received = {}

    def connect(conninfo):
        received["conninfo"] = conninfo
        return conn

    return PostgresLoader("host=test", connect=connect), received


def test_run_row_prend_les_colonnes_du_journal_et_convertit():
    summary = {"ingested_at": SNAPSHOT, "status": "success", "avg_battery": float("nan"),
               "vehicle_count": 3, "colonne_inconnue": "ignorée"}
    row = run_row(summary)
    assert tuple(row) == RUN_COLUMNS
    assert row["status"] == "success" and row["vehicle_count"] == 3
    assert row["avg_battery"] is None          # NaN -> NULL
    assert row["error"] is None                 # absente -> NULL


def test_requetes_coherentes_avec_les_colonnes():
    for column in RUN_COLUMNS:
        assert f"%({column})s" in INSERT_RUN
    assert UPSERT_VEHICLE.count("%s") == len(VEHICLE_COLUMNS) + 1     # + run_id
    assert "ON CONFLICT (vehicle_id) DO UPDATE" in UPSERT_VEHICLE


def test_save_run_transaction_complete():
    conn = FakeConnection()
    loader, received = make_loader(conn)

    run_id = loader.save_run({"ingested_at": SNAPSHOT, "status": "success"}, vehicles_df(2))

    assert run_id == 42
    assert received["conninfo"] == "host=test"
    statements = [sql for sql, _ in conn.executed]
    assert "CREATE TABLE IF NOT EXISTS ingestion_runs" in statements[0]   # schéma d'abord
    assert statements[1] == INSERT_RUN
    assert conn.executed[-1] == (DELETE_STALE, (42,))                    # absents supprimés
    upsert_sql, rows = conn.executed_many[0]
    assert upsert_sql == UPSERT_VEHICLE
    assert len(rows) == 2 and rows[0][0] == "v0" and rows[0][-1] == 42
    assert rows[0][7] is None                                             # range_km NaN -> NULL
    assert conn.committed and not conn.rolled_back


@pytest.mark.parametrize("vehicles", [None, vehicles_df(0)])
def test_save_run_sans_vehicule_garde_l_etat_courant(vehicles):
    conn = FakeConnection()
    loader, _ = make_loader(conn)
    loader.save_run({"ingested_at": SNAPSHOT, "status": "failed", "error": "API"}, vehicles)
    assert conn.executed_many == []
    assert all(sql != DELETE_STALE for sql, _ in conn.executed)
    assert conn.committed


def test_save_run_erreur_base_annule_tout_et_leve_load_error():
    conn = FakeConnection(fail_on="DELETE FROM vehicles_current")
    loader, _ = make_loader(conn)
    with pytest.raises(LoadError, match="PostgreSQL : contrainte violée"):
        loader.save_run({"ingested_at": SNAPSHOT, "status": "success"}, vehicles_df(1))
    assert conn.rolled_back and not conn.committed


def test_save_run_base_injoignable():
    def connect(conninfo):
        raise psycopg.OperationalError("connection refused")

    loader = PostgresLoader("host=test", connect=connect)
    with pytest.raises(LoadError, match="connection refused"):
        loader.save_run({"ingested_at": SNAPSHOT, "status": "success"})


def test_from_settings_construit_la_chaine_de_connexion():
    fake = "valeur-de-test"                         # pas un vrai secret
    settings = Settings(postgres_host="postgres", postgres_port=5433, postgres_db="db",
                        postgres_user="etl", postgres_password=fake)
    loader = PostgresLoader.from_settings(settings)
    conninfo = loader._conninfo
    for part in ("host=postgres", "port=5433", "dbname=db", "user=etl", f"password={fake}"):
        assert part in conninfo
    assert fake not in repr(settings)               # le mot de passe n'apparaît pas dans les logs


def test_le_schema_est_lisible():
    schema = load_postgres.load_schema()
    assert "CREATE TABLE IF NOT EXISTS vehicles_current" in schema
