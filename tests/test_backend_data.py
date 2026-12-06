"""Tests des repositories et de l'accès aux bases de l'API (bases simulées)."""
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
import pytest
from cassandra import ConsistencyLevel, Unavailable
from cassandra.cluster import NoHostAvailable
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from backend.app import repository as repo_module
from backend.app.config import Settings, load_settings
from backend.app.database import CassandraDatabase, DatabaseUnavailable, PostgresDatabase
from backend.app.main import create_app
from backend.app.repository import SnapshotRepository, VehicleRepository
from backend.app.schemas import VehicleFilters

NOW = datetime(2026, 12, 6, 18, 50, tzinfo=timezone.utc)


# ---------- Repository PostgreSQL ----------

class FakeCursor:
    def __init__(self, results):
        self.results, self.executed = results, []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchall(self):
        return self.results.pop(0)


class FakePostgres:
    def __init__(self, *results):
        self.cur = FakeCursor(list(results))

    @contextmanager
    def cursor(self):
        yield self.cur


FILTERS = VehicleFilters(battery_max=20, battery_level="critique")


def test_list_vehicles_total_et_parametres():
    db = FakePostgres([{"vehicle_id": "v1", "total": 42}, {"vehicle_id": "v2", "total": 42}])
    total, items = VehicleRepository(db).list_vehicles(FILTERS, limit=2, offset=10)
    assert total == 42 and items == [{"vehicle_id": "v1"}, {"vehicle_id": "v2"}]
    query, params = db.cur.executed[0]
    assert query == repo_module.LIST_VEHICLES
    assert params["battery_max"] == 20 and params["battery_level"] == "critique"
    assert params["battery_min"] is None                     # filtre absent -> NULL
    assert (params["limit"], params["offset"]) == (2, 10)


def test_list_vehicles_page_vide():
    assert VehicleRepository(FakePostgres([])).list_vehicles(VehicleFilters(), 10, 0) == (0, [])


def test_get_vehicle_trouve_ou_none():
    assert VehicleRepository(FakePostgres([{"vehicle_id": "v1"}])).get_vehicle("v1") == {"vehicle_id": "v1"}
    assert VehicleRepository(FakePostgres([])).get_vehicle("x") is None


def test_requetes_statistiques_et_kpis():
    db = FakePostgres([{"total": 1}], [{"bucket": 2, "count": 1}], [{"level": "critique", "count": 1}],
                      [{"bucket": 1, "count": 1}], [{"vehicle_type": "t", "count": 1}])
    repo = VehicleRepository(db)
    assert repo.kpis(FILTERS) == {"total": 1}
    assert repo.battery_buckets(FILTERS)[0]["bucket"] == 2
    assert repo.battery_levels(FILTERS)[0]["level"] == "critique"
    assert repo.range_buckets(FILTERS)[0]["count"] == 1
    assert repo.vehicle_types()[0]["vehicle_type"] == "t"
    queries = [q for q, _ in db.cur.executed]
    assert queries == [repo_module.KPIS, repo_module.BATTERY_BUCKETS, repo_module.BATTERY_LEVELS,
                       repo_module.RANGE_BUCKETS, repo_module.VEHICLE_TYPES]


def test_les_requetes_filtrees_utilisent_tous_les_filtres():
    for query in (repo_module.LIST_VEHICLES, repo_module.KPIS, repo_module.BATTERY_BUCKETS,
                  repo_module.BATTERY_LEVELS, repo_module.RANGE_BUCKETS):
        for name in VehicleFilters.model_fields:
            assert f"%({name})s" in query, (name, query[:40])


def test_history_et_derniere_ingestion():
    db = FakePostgres([{"ingested_at": NOW}], [{"run_id": 3, "status": "partial"}],
                      [{"last_success_at": NOW}])
    repo = VehicleRepository(db)
    assert repo.history(NOW, NOW, 5) == [{"ingested_at": NOW}]
    assert db.cur.executed[0][1] == {"start": NOW, "end": NOW, "limit": 5}
    assert repo.latest_run() == {"run_id": 3, "status": "partial", "last_success_at": NOW}
    assert VehicleRepository(FakePostgres([])).latest_run() is None


# ---------- Repository Cassandra ----------

def test_snapshots_of_hour_trie_et_ajoute_le_fuseau():
    class FakeCassandra:
        def execute(self, query, params):
            self.query, self.params = query, params
            return [{"snapshot_ts": datetime(2026, 12, 6, 18, 50), "avg_battery": 52.679378},
                    {"snapshot_ts": datetime(2026, 12, 6, 18, 45), "avg_battery": None}]

    db = FakeCassandra()
    rows = SnapshotRepository(db).snapshots_of_hour("2026-12-06T18")
    assert [r["snapshot_ts"].minute for r in rows] == [45, 50]
    assert rows[0]["snapshot_ts"].tzinfo == timezone.utc
    assert rows[1]["avg_battery"] == 52.7 and rows[0]["avg_battery"] is None
    assert db.params == ("2026-12-06T18",) and "WHERE bucket_hour = ?" in db.query


# ---------- PostgresDatabase ----------

class FakePool:
    def __init__(self, conninfo, **kwargs):
        self.conninfo, self.kwargs, self.closed = conninfo, kwargs, False
        self.fail = None

    @contextmanager
    def connection(self):
        if self.fail:
            raise self.fail
        yield FakeConnection()

    def close(self):
        self.closed = True


class FakeConnection:
    @contextmanager
    def cursor(self):
        yield FakeCursor([[{"?column?": 1}]])


def test_postgres_pool_cree_une_fois_et_ping():
    pools = []
    db = PostgresDatabase("host=x", max_size=3,
                          pool_factory=lambda c, **kw: pools.append(FakePool(c, **kw)) or pools[-1])
    db.ping()
    db.ping()
    assert len(pools) == 1
    assert pools[0].kwargs["max_size"] == 3 and pools[0].kwargs["kwargs"]["autocommit"] is True
    db.close()
    assert pools[0].closed
    db.close()                                        # sans effet


@pytest.mark.parametrize("error", [PoolTimeout("délai"), psycopg.OperationalError("refus")])
def test_postgres_indisponible(error):
    pool = FakePool("host=x")
    pool.fail = error
    db = PostgresDatabase("host=x", pool_factory=lambda c, **kw: pool)
    with pytest.raises(DatabaseUnavailable, match="PostgreSQL indisponible"):
        db.ping()


def test_postgres_from_settings():
    fake = "valeur-de-test"
    db = PostgresDatabase.from_settings(Settings(postgres_host="postgres", postgres_password=fake))
    assert "host=postgres" in db._conninfo and f"password={fake}" in db._conninfo


# ---------- CassandraDatabase ----------

class Row:
    def __init__(self, **values):
        self.values = values

    def _asdict(self):
        return dict(self.values)


class FakeSession:
    def __init__(self, error=None):
        self.error, self.prepared = error, []

    def prepare(self, query):
        self.prepared.append(query)
        return query

    def execute(self, prepared, params):
        if self.error:
            raise self.error
        return [Row(release_version="4.1")]


class FakeCluster:
    instances = []

    def __init__(self, hosts, **kwargs):
        self.hosts, self.kwargs, self.shut = hosts, kwargs, False
        self.session = FakeSession()
        FakeCluster.instances.append(self)

    def connect(self):
        return self.session

    def shutdown(self):
        self.shut = True


def test_cassandra_execute_remplace_le_keyspace_et_renvoie_des_dict():
    db = CassandraDatabase(("c0", "c1"), consistency="QUORUM", cluster_factory=FakeCluster)
    rows = db.execute("SELECT * FROM __KEYSPACE__.t WHERE k = ?", ("a",))
    cluster = FakeCluster.instances[-1]
    assert rows == [{"release_version": "4.1"}]
    assert cluster.session.prepared == ["SELECT * FROM mobility.t WHERE k = ?"]
    assert cluster.kwargs["protocol_version"] == 5
    assert db.consistency == ConsistencyLevel.QUORUM
    db.ping()
    assert len(FakeCluster.instances) == 1 or FakeCluster.instances[-1] is cluster   # session réutilisée
    # Le ping lit une partition du keyspace (au niveau de cohérence de l'API), pas system.local
    assert cluster.session.prepared[-1] == ("SELECT snapshot_ts FROM mobility.vehicle_snapshots "
                                            "WHERE bucket_hour = ? LIMIT 1")
    db.close()
    assert cluster.shut
    db.close()


def test_cassandra_injoignable():
    class Down(FakeCluster):
        def connect(self):
            raise NoHostAvailable("aucun nœud", {})

    with pytest.raises(DatabaseUnavailable, match="Cassandra indisponible"):
        CassandraDatabase(("c0",), cluster_factory=Down).ping()


def test_cassandra_requete_en_echec():
    class Failing(FakeCluster):
        def connect(self):
            return FakeSession(Unavailable("pas assez de réplicas"))

    with pytest.raises(DatabaseUnavailable, match="Unavailable"):
        CassandraDatabase(("c0",), cluster_factory=Failing).ping()


@pytest.mark.parametrize("keyspace, dc", [("mobility;", "dc1"), ("mobility", "dc 1")])
def test_cassandra_identifiants_invalides(keyspace, dc):
    with pytest.raises(ValueError):
        CassandraDatabase(("c0",), keyspace=keyspace, dc=dc)


# ---------- Configuration et cycle de vie ----------

def test_load_settings(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "9-abc")
    monkeypatch.setenv("CASSANDRA_HOSTS", "a, b,")
    monkeypatch.setenv("CASSANDRA_READ_CONSISTENCY", "one")
    monkeypatch.setenv("POSTGRES_PORT", "5433")
    settings = load_settings()
    assert settings.app_version == "9-abc" and settings.cassandra_hosts == ("a", "b")
    assert settings.cassandra_read_consistency == "ONE" and settings.postgres_port == 5433


def test_lifespan_cree_puis_ferme_les_acces(monkeypatch):
    closed = []
    monkeypatch.setattr(PostgresDatabase, "close", lambda self: closed.append("postgres"))
    monkeypatch.setattr(CassandraDatabase, "close", lambda self: closed.append("cassandra"))
    app = create_app(Settings())
    with TestClient(app) as client:
        assert isinstance(client.app.state.postgres, PostgresDatabase)
        assert isinstance(client.app.state.cassandra, CassandraDatabase)
        assert client.get("/api/health/live").status_code == 200
    assert closed == ["postgres", "cassandra"]


def test_dependances_branchent_les_repositories_sur_app_state():
    """Sans dependency_overrides : les get_* lisent app.state (rempli au démarrage)."""
    from backend.app import dependencies

    class Req:
        class app:
            class state:
                settings = Settings(app_version="v")
                postgres = FakePostgres([])
                cassandra = object()

    assert dependencies.get_settings(Req).app_version == "v"
    assert dependencies.get_postgres(Req) is Req.app.state.postgres
    assert dependencies.get_cassandra(Req) is Req.app.state.cassandra
    assert isinstance(dependencies.get_vehicle_repository(Req), VehicleRepository)
    assert isinstance(dependencies.get_snapshot_repository(Req), SnapshotRepository)
