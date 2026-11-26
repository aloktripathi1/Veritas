"""Config from the environment, the advisory migration lock, and Postgres integration (opt in with TEST_DATABASE_URL)."""
import os
import threading
from contextlib import contextmanager

import pytest

from sakshya.config import ConfigError, normalise_database_url, settings_from_env


@pytest.mark.parametrize("url,expected", [
    ("postgres://u:p@ep-1.neon.example/db", "postgresql+psycopg://u:p@ep-1.neon.example/db?sslmode=require"),
    ("postgresql://u:p@ep-1.neon.example/db?sslmode=verify-full", "postgresql+psycopg://u:p@ep-1.neon.example/db?sslmode=verify-full"),
    ("postgresql+psycopg://u:p@db:5432/x", "postgresql+psycopg://u:p@db:5432/x?sslmode=prefer"),
    ("postgresql://u:p@localhost/x", "postgresql+psycopg://u:p@localhost/x?sslmode=prefer"),
    ("sqlite:///x.db", "sqlite:///x.db"),
])
def test_database_url_normalisation_requires_tls_for_remote_hosts(url, expected):
    assert normalise_database_url(url) == expected


def test_sslmode_can_be_overridden_by_env(monkeypatch):
    monkeypatch.setenv("SAKSHYA_DB_SSLMODE", "disable")
    assert normalise_database_url("postgres://u:p@host/db").endswith("sslmode=disable")


def test_unknown_scheme_is_rejected():
    with pytest.raises(ConfigError):
        normalise_database_url("mysql://u@h/db")


def test_production_refuses_sqlite_missing_bucket_and_zero_prices(monkeypatch):
    for k in ("DATABASE_URL", "SAKSHYA_DATABASE_URL", "SAKSHYA_S3_BUCKET", "SAKSHYA_DEMO_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SAKSHYA_ENV", "production")
    with pytest.raises(ConfigError, match="DATABASE_URL"):
        settings_from_env()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///x.db")
    with pytest.raises(ConfigError, match="Postgres"):
        settings_from_env()
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db")
    with pytest.raises(ConfigError, match="SAKSHYA_S3_BUCKET"):
        settings_from_env()
    monkeypatch.setenv("SAKSHYA_S3_BUCKET", "b")
    s = settings_from_env()
    assert s.production and s.database_url.startswith("postgresql+psycopg://") and "sslmode=require" in s.database_url
    monkeypatch.setenv("SAKSHYA_PRICE_IN_PER_MTOK", "0")
    with pytest.raises(ConfigError, match="PRICE"):
        settings_from_env()


def test_demo_mode_production_needs_no_bucket_or_prices(monkeypatch):
    monkeypatch.setenv("SAKSHYA_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db")
    monkeypatch.setenv("SAKSHYA_DEMO_MODE", "true")
    monkeypatch.delenv("SAKSHYA_S3_BUCKET", raising=False)
    assert settings_from_env().demo_mode


def test_cost_from_tokens():
    s = settings_from_env()
    assert s.cost_usd(1_000_000, 1_000_000) == pytest.approx(s.price_in_per_mtok + s.price_out_per_mtok)


# ---------- advisory lock ----------
class FakeConn:
    def __init__(self, log):
        self.log = log

    def execute(self, stmt, params=None):
        self.log.append(str(stmt))

    def commit(self):
        self.log.append("commit")


class FakeEngine:
    class dialect:  # noqa: N801
        name = "postgresql"

    def __init__(self):
        self.log = []

    @contextmanager
    def connect(self):
        yield FakeConn(self.log)


def test_migration_lock_wraps_the_work_and_always_unlocks():
    pytest.importorskip("alembic")
    from sakshya.db import migration_lock
    e = FakeEngine()
    with migration_lock(e):
        e.log.append("WORK")
    assert [x for x in e.log if x != "commit"] == ["SELECT pg_advisory_lock(:k)", "WORK", "SELECT pg_advisory_unlock(:k)"]
    e2 = FakeEngine()
    with pytest.raises(RuntimeError), migration_lock(e2):
        raise RuntimeError("migration failed")
    assert "SELECT pg_advisory_unlock(:k)" in e2.log


def test_migration_lock_is_a_noop_on_sqlite(tmp_path):
    pytest.importorskip("alembic")
    from sakshya.db import make_engine, migration_lock
    with migration_lock(make_engine(f"sqlite:///{tmp_path / 'x.db'}")):
        pass


# ---------- real Postgres (CI service container; not run locally) ----------
PG = os.environ.get("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not PG, reason="set TEST_DATABASE_URL to a disposable Postgres to run")


@pg
def test_postgres_concurrent_startup_migrations_are_serialised():
    from sqlalchemy import create_engine, text

    from sakshya.db import Store
    url = normalise_database_url(PG)
    e = create_engine(url)
    with e.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    errors, stores = [], []

    def start():
        try:
            stores.append(Store(url))
        except Exception as x:  # noqa: BLE001
            errors.append(x)
    ts = [threading.Thread(target=start) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == [] and len(stores) == 4
    with e.connect() as c:
        assert c.execute(text("select version_num from alembic_version")).scalar() == "0003"
    [s.close() for s in stores]


@pg
def test_postgres_budget_rate_limit_and_reconcile():
    from datetime import timedelta

    from sqlalchemy import update

    from sakshya.db import RunRow, Store, utcnow
    s = Store(normalise_database_url(PG))
    _, plain = s.create_key("pg", 2, 1.0, 10**6)
    k = s.authenticate(plain)
    assert [s.allow_request(k) for _ in range(3)] == [True, True, False]
    assert [s.reserve(k, 0.4, 1) for _ in range(3)] == [True, True, False]
    rid = s.create_run("X", "X Ltd", "/tmp", False)
    assert s.claim(rid) and not s.claim(rid)
    with s._sessions.begin() as x:
        x.execute(update(RunRow).where(RunRow.id == rid).values(heartbeat_at=utcnow() - timedelta(hours=1)))
    assert s.reconcile(60, 2)["requeued"] == [rid]
    s.close()


def test_migration_url_is_separate_from_the_serving_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@ep-1-pooler.neon.example/db")
    monkeypatch.setenv("SAKSHYA_MIGRATION_DATABASE_URL", "postgres://u:p@ep-1.neon.example/db")
    s = settings_from_env()
    assert "-pooler" in s.database_url and "-pooler" not in s.migration_database_url


def test_store_migrates_over_the_migration_url(tmp_path):
    pytest.importorskip("alembic")
    from sakshya.db import Store
    serve, direct = f"sqlite:///{tmp_path / 'serve.db'}", f"sqlite:///{tmp_path / 'direct.db'}"
    s = Store(serve, migrate=True, migration_url=direct)
    import sqlite3
    con = sqlite3.connect(tmp_path / "direct.db")
    try:
        assert con.execute("select count(*) from alembic_version").fetchone()[0] == 1
    finally:
        con.close()
    s.close()
