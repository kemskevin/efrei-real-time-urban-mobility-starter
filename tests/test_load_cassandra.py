"""Tests du chargement Cassandra, sans cluster réel (cluster et session simulés)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from cassandra import ConsistencyLevel, Unavailable
from cassandra.cluster import EXEC_PROFILE_DEFAULT, NoHostAvailable

from data_pipeline import load_cassandra
from data_pipeline.config import Settings
from data_pipeline.load_cassandra import (
    INSERT_SNAPSHOT,
    SNAPSHOT_COLUMNS,
    CassandraLoader,
    bucket_hour,
    schema_statements,
    snapshot_rows,
)
from data_pipeline.loading import LoadError

SNAPSHOT = datetime(2026, 12, 6, 14, 5, tzinfo=timezone.utc)


def vehicles_df(n=3):
    return pd.DataFrame([{
        "vehicle_id": f"v{i}", "vehicle_type": "dott_bicycle", "lat": 48.86, "lon": 2.35,
        "battery_pct": 50.0, "range_km": float("nan"), "is_disabled": False,
        "is_reserved": False, "is_available": True, "battery_level": "correct",
        "last_reported": pd.Timestamp(SNAPSHOT),
    } for i in range(n)])


class FakeSession:
    def __init__(self):
        self.executed, self.keyspace, self.prepared = [], None, None

    def execute(self, statement):
        self.executed.append(statement)

    def set_keyspace(self, keyspace):
        self.keyspace = keyspace

    def prepare(self, query):
        self.prepared = query
        return ("prepared", query)


class FakeCluster:
    def __init__(self, hosts, **kwargs):
        self.hosts, self.kwargs = hosts, kwargs
        self.session = FakeSession()
        self.shut = False

    def connect(self):
        return self.session

    def shutdown(self):
        self.shut = True


@pytest.fixture
def writes(monkeypatch):
    """Capture les écritures concurrentes au lieu de les envoyer à Cassandra."""
    calls = []

    def fake_execute_concurrent(session, prepared, rows, **kwargs):
        calls.append({"session": session, "prepared": prepared, "rows": list(rows), **kwargs})
        return []

    monkeypatch.setattr(load_cassandra, "execute_concurrent_with_args", fake_execute_concurrent)
    return calls


def make_loader(cluster_factory=FakeCluster, **kwargs):
    created = []

    def factory(hosts, **options):
        cluster = cluster_factory(hosts, **options)
        created.append(cluster)
        return cluster

    return CassandraLoader(("cassandra-0", "cassandra-1"), cluster_factory=factory, **kwargs), created


@pytest.mark.parametrize("ts, expected", [
    (SNAPSHOT, "2026-12-06T14"),
    (SNAPSHOT.replace(minute=59, second=59), "2026-12-06T14"),
    (SNAPSHOT.astimezone(timezone(timedelta(hours=1))), "2026-12-06T14"),   # converti en UTC
])
def test_bucket_hour(ts, expected):
    assert bucket_hour(ts) == expected


def test_schema_statements_remplace_les_marqueurs():
    cql = load_cassandra.SCHEMA_FILE.read_text(encoding="utf-8")
    statements = schema_statements(cql, "mobility", "dc1", 3, 604800)
    assert len(statements) == 2
    keyspace, table = statements
    assert "'dc1': 3" in keyspace and "CREATE KEYSPACE IF NOT EXISTS mobility" in keyspace
    assert "mobility.vehicle_snapshots" in table
    assert "PRIMARY KEY ((bucket_hour), snapshot_ts, vehicle_id)" in table
    assert "default_time_to_live = 604800" in table
    assert "__" not in " ".join(statements) and "--" not in " ".join(statements)


@pytest.mark.parametrize("keyspace, dc, rf, ttl", [
    ("mobility; DROP KEYSPACE x", "dc1", 3, 0),
    ("mobility", "dc-1'", 3, 0),
    ("mobility", "dc1", 0, 0),
    ("mobility", "dc1", 3, -1),
])
def test_schema_statements_refuse_les_valeurs_dangereuses(keyspace, dc, rf, ttl):
    with pytest.raises(ValueError):
        schema_statements("CREATE KEYSPACE __KEYSPACE__", keyspace, dc, rf, ttl)


def test_snapshot_rows_ajoute_partition_et_horodatage():
    rows = snapshot_rows(vehicles_df(2), SNAPSHOT)
    assert len(rows) == 2
    assert rows[0][:3] == ("2026-12-06T14", SNAPSHOT, "v0")
    assert len(rows[0]) == len(SNAPSHOT_COLUMNS) + 2
    assert rows[0][7] is None                       # range_km NaN -> null
    assert INSERT_SNAPSHOT.count("?") == len(rows[0])


def test_save_snapshots_cree_le_schema_et_ecrit_en_parallele(writes):
    loader, created = make_loader(rf=3, consistency="QUORUM")

    assert loader.save_snapshots(vehicles_df(3), SNAPSHOT) == 3

    cluster = created[0]
    assert cluster.hosts == ["cassandra-0", "cassandra-1"]
    profile = cluster.kwargs["execution_profiles"][EXEC_PROFILE_DEFAULT]
    assert profile.consistency_level == ConsistencyLevel.QUORUM
    session = cluster.session
    assert any("'dc1': 3" in s for s in session.executed)        # keyspace RF=3
    assert session.keyspace == "mobility"
    assert session.prepared == INSERT_SNAPSHOT
    assert len(writes) == 1 and len(writes[0]["rows"]) == 3
    assert writes[0]["raise_on_first_error"] is True


def test_save_snapshots_reutilise_la_connexion_puis_close(writes):
    loader, created = make_loader()
    loader.save_snapshots(vehicles_df(1), SNAPSHOT)
    loader.save_snapshots(vehicles_df(1), SNAPSHOT)
    assert len(created) == 1                         # une seule connexion au cluster
    loader.close()
    assert created[0].shut
    loader.close()                                   # deuxième close sans effet


def test_save_snapshots_flux_vide_ne_se_connecte_pas(writes):
    loader, created = make_loader()
    assert loader.save_snapshots(vehicles_df(0), SNAPSHOT) == 0
    assert created == [] and writes == []


def test_save_snapshots_cluster_injoignable():
    class DownCluster(FakeCluster):
        def connect(self):
            raise NoHostAvailable("Aucun nœud joignable", {})

    loader, _ = make_loader(DownCluster)
    with pytest.raises(LoadError, match="Cassandra : .*Aucun nœud joignable"):
        loader.save_snapshots(vehicles_df(1), SNAPSHOT)


def test_save_snapshots_coherence_impossible(monkeypatch):
    def unavailable(*args, **kwargs):
        raise Unavailable("Cannot achieve consistency level QUORUM",
                          consistency=ConsistencyLevel.QUORUM, required_replicas=2, alive_replicas=1)

    monkeypatch.setattr(load_cassandra, "execute_concurrent_with_args", unavailable)
    loader, _ = make_loader()
    with pytest.raises(LoadError, match="QUORUM"):
        loader.save_snapshots(vehicles_df(1), SNAPSHOT)


def test_consistance_inconnue_refusee():
    with pytest.raises(KeyError):
        CassandraLoader(("h",), consistency="PRESQUE")


def test_from_settings():
    settings = Settings(cassandra_hosts=("a", "b", "c"), cassandra_port=9043, cassandra_rf=3,
                        cassandra_write_consistency="ONE", snapshot_ttl_s=60)
    loader = CassandraLoader.from_settings(settings)
    assert loader.hosts == ("a", "b", "c") and loader.port == 9043
    assert loader.rf == 3 and loader.ttl_s == 60
    assert loader.consistency == ConsistencyLevel.ONE
