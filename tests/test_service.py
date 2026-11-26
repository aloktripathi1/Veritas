"""Stage-1 service behaviour: API keys, rate limit, budgets, idempotency, demo mode, reconciliation, snapshots. SQLite + scripted model + moto; offline."""
from datetime import timedelta

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("langgraph")
pytest.importorskip("httpx")

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")
from fastapi.testclient import TestClient  # noqa: E402

mock_aws = moto.mock_aws
from sqlalchemy import update  # noqa: E402

from sakshya.api import create_app  # noqa: E402
from sakshya.db import RunRow, Store, utcnow  # noqa: E402
from sakshya.jobs import InlineExecutor, JobRunner  # noqa: E402
from sakshya.llm import ScriptedLLM  # noqa: E402
from sakshya.storage import S3SnapshotStore  # noqa: E402
from tests.helpers import dev_settings  # noqa: E402
from tests.test_pipeline import EXTRACTION, GOOD  # noqa: E402

BODY = {"ticker": "SRVCABLE", "company": "Sarvottam Cables Ltd", "docs_dir": ".", "use_entailment": False}


class UsageLLM(ScriptedLLM):
    """Scripted model that reports token usage the way AnthropicLLM does."""

    def __init__(self, responses, tokens=(1000, 500)):
        super().__init__(responses)
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        self._t = tokens

    def complete(self, system, user):
        out = super().complete(system, user)
        self.usage["input_tokens"] += self._t[0]
        self.usage["output_tokens"] += self._t[1]
        self.usage["calls"] += 1
        return out


@pytest.fixture
def db(tmp_path):
    s = Store(f"sqlite:///{tmp_path / 's.db'}")
    yield s
    s.close()


def app_for(db, pack, llm=None, rate=600, usd=100.0, tokens=10_000_000, **cfg):
    _, key = db.create_key("t", rate, usd, tokens)
    app = create_app(llm=llm or ScriptedLLM([]), store=db, docs_root=pack, settings=dev_settings(**cfg), inline=True)
    return TestClient(app, headers={"Authorization": f"Bearer {key}"}), key


# ---------- auth ----------
def test_requests_without_a_valid_key_are_rejected_but_healthz_is_open(pack, db):
    c, key = app_for(db, pack)
    anon = TestClient(c.app)
    assert anon.get("/healthz").status_code == 200
    for path in ("/briefs", "/stats", "/me/usage", "/briefs/x"):
        r = anon.get(path)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer", path
    assert anon.post("/briefs", json=BODY).status_code == 401
    assert anon.get("/stats", headers={"Authorization": "Bearer sk_wrong"}).status_code == 401
    assert anon.get("/stats", headers={"X-API-Key": key}).status_code == 200


def test_revoked_key_stops_working_and_only_the_hash_is_stored(pack, db):
    c, key = app_for(db, pack)
    assert c.get("/stats").status_code == 200
    key_id = db.authenticate(key).id
    assert db.revoke_key(key_id) and not db.revoke_key(key_id)
    assert c.get("/stats").status_code == 401
    from sakshya.db import ApiKeyRow
    with db._sessions() as s:
        assert all(key not in (r.key_hash, r.name) for r in s.query(ApiKeyRow))


# ---------- rate limit ----------
def test_rate_limit_is_per_key_and_per_minute_window(pack, db):
    c, key = app_for(db, pack, rate=3)
    codes = [c.get("/stats").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]
    r = c.get("/stats")
    assert r.headers["retry-after"] == "30"
    k = db.authenticate(key)
    later = utcnow() + timedelta(minutes=2)
    assert db.allow_request(k, now=later)                       # a new window starts at zero
    _, other = db.create_key("other", 3, 1.0, 1000)
    assert db.allow_request(db.authenticate(other))             # another key is unaffected


# ---------- budget ----------
def test_daily_budget_refuses_new_runs_when_exhausted_and_settles_to_actual_cost(pack, db):
    llm = UsageLLM([EXTRACTION, GOOD, EXTRACTION, GOOD])
    c, key = app_for(db, pack, llm=llm, usd=0.5, est_run_usd=0.3, est_run_tokens=1000, price_in_per_mtok=2.0, price_out_per_mtok=10.0)
    r1 = c.post("/briefs", json=BODY)
    assert r1.status_code == 202
    got = c.get(f"/briefs/{r1.json()['run_id']}").json()
    assert got["status"] == "done" and (got["input_tokens"], got["output_tokens"]) == (2000, 1000)
    assert got["cost_usd"] == pytest.approx(2000 / 1e6 * 2 + 1000 / 1e6 * 10)       # 0.014: from recorded token usage, not the estimate
    u = c.get("/me/usage").json()
    assert u["usd"] == pytest.approx(0.014) and u["reserved_usd"] == 0 and u["runs"] == 1 and u["tokens"] == 3000
    assert c.post("/briefs", json=BODY).status_code == 202                         # 0.014 + 0.3 <= 0.5
    big = dev_settings(est_run_usd=0.6)
    c2 = TestClient(create_app(llm=llm, store=db, docs_root=pack, settings=big, inline=True), headers=c.headers)
    r = c2.post("/briefs", json=BODY)
    assert r.status_code == 429 and "budget" in r.json()["detail"] and r.headers["retry-after"] == "3600"


def test_token_budget_binds_independently_of_usd(pack, db):
    c, _ = app_for(db, pack, tokens=500, est_run_tokens=1000)
    assert c.post("/briefs", json=BODY).status_code == 429


def test_failed_run_releases_its_reservation(pack, db):
    c, _ = app_for(db, pack, llm=UsageLLM(["no json here"]), est_run_usd=0.3)
    run_id = c.post("/briefs", json=BODY).json()["run_id"]
    assert c.get(f"/briefs/{run_id}").json()["status"] == "failed"
    u = c.get("/me/usage").json()
    assert u["reserved_usd"] == 0 and u["usd"] > 0          # the tokens the failed attempt burned are still charged


def test_concurrent_reservations_cannot_overshoot_the_budget(db):
    _, plain = db.create_key("t", 100, 1.0, 10**9)
    k = db.authenticate(plain)
    assert [db.reserve(k, 0.4, 1) for _ in range(4)] == [True, True, False, False]
    db.unreserve(k, 0.4, 1)
    assert db.reserve(k, 0.4, 1)


# ---------- idempotency, queue, size ----------
def test_idempotency_key_returns_the_same_run_and_runs_once(pack, db):
    llm = UsageLLM([EXTRACTION, GOOD])
    c, _ = app_for(db, pack, llm=llm)
    a = c.post("/briefs", json=BODY, headers={"Idempotency-Key": "abc"}).json()["run_id"]
    b = c.post("/briefs", json=BODY, headers={"Idempotency-Key": "abc"}).json()["run_id"]
    assert a == b and llm.usage["calls"] == 2


def test_queue_is_capped(pack, db):
    c, _ = app_for(db, pack, max_queued_runs=1, max_concurrent_runs=1)
    for _ in range(2):
        db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False)
    r = c.post("/briefs", json=BODY)
    assert r.status_code == 429 and "queue" in r.json()["detail"]


def test_oversized_body_is_rejected(pack, db):
    c, _ = app_for(db, pack, max_body_bytes=200)
    r = c.post("/briefs", content=b"x" * 500, headers={"content-type": "application/json"})
    assert r.status_code == 413


# ---------- demo mode ----------
def test_demo_mode_serves_the_cached_brief_and_never_builds_an_llm(pack, db):
    def forbidden():
        raise AssertionError("an LLM was requested in DEMO_MODE")
    _, key = db.create_key("t", 600, 1.0, 1000)
    app = create_app(llm=forbidden, store=db, docs_root=pack, settings=dev_settings(demo_mode=True), inline=True)
    with TestClient(app, headers={"Authorization": f"Bearer {key}"}) as c:           # `with` runs startup: seeds the demo briefs
        r = c.post("/briefs", json=BODY)
        assert r.status_code == 200 and r.json() == {"run_id": "demo-SRVCABLE", "status": "done"}
        got = c.get("/briefs/demo-SRVCABLE").json()
        assert got["source"] == "demo" and got["passed"] is True and "## Snapshot" in got["brief"] and got["evidence_count"] > 20
        assert c.get("/briefs/demo-SRVCABLE/evidence").json()["conflicts"]
        assert c.post("/briefs", json=BODY | {"ticker": "NOPE"}).status_code == 404
        assert c.post("/briefs/demo-SRVCABLE/validate", json={"brief_markdown": GOOD}).status_code == 409
        assert c.get("/me/usage").json()["usd"] == 0 and db.count_active() == 0


def test_demo_briefs_are_seeded_once_even_when_demo_mode_is_off(pack, db):
    app = create_app(llm=ScriptedLLM([]), store=db, docs_root=pack, settings=dev_settings(), inline=True)
    with TestClient(app):
        pass
    with TestClient(app):
        pass
    assert db.latest_demo("SRVCABLE") == "demo-SRVCABLE" and len(db.list_runs("SRVCABLE", 10)) == 1


# ---------- reconciliation ----------
def age(db, run_id, seconds, **fields):
    with db._sessions.begin() as s:
        s.execute(update(RunRow).where(RunRow.id == run_id).values(heartbeat_at=utcnow() - timedelta(seconds=seconds), **fields))


def test_reconcile_requeues_then_fails_stuck_runs_and_spares_live_ones(pack, db):
    _, plain = db.create_key("t", 100, 1.0, 10**6)
    k = db.authenticate(plain)

    def running(attempts):
        assert db.reserve(k, 0.3, 100)
        rid = db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False, api_key_id=k.id, reserved_usd=0.3, reserved_tokens=100)
        assert db.claim(rid)
        return rid, attempts
    stuck_first, _ = running(1)
    stuck_last, _ = running(2)
    live, _ = running(1)
    age(db, stuck_first, 3600)
    age(db, stuck_last, 3600, attempts=2)
    age(db, live, 5)
    out = db.reconcile(stuck_after_s=600, max_attempts=2)
    assert out["requeued"] == [stuck_first] and out["failed"] == [stuck_last] and stuck_first in out["resubmit"]
    assert db.get_run(stuck_first)["status"] == "queued" and db.get_run(live)["status"] == "running"
    failed = db.get_run(stuck_last)
    assert failed["status"] == "failed" and "abandoned" in failed["error"]
    assert db.usage_today(k.id)["reserved_usd"] == pytest.approx(0.6)               # the failed run's 0.3 was released; two reservations remain


def test_runner_recover_reruns_a_requeued_run_to_completion(pack, db):
    rid = db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False)
    assert db.claim(rid)
    age(db, rid, 3600)
    runner = JobRunner(db, dev_settings(stuck_after_s=600), lambda: ScriptedLLM([EXTRACTION, GOOD]), lambda: "2026-09-23", executor=InlineExecutor())
    assert runner.recover()["requeued"] == [rid]
    got = db.get_run(rid)
    assert got["status"] == "done" and got["passed"] is True


def test_app_startup_reconciles_runs_a_dead_process_left_running(pack, db):
    rid = db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False)
    assert db.claim(rid)
    age(db, rid, 3600, attempts=2)
    _, key = db.create_key("t", 100, 1.0, 10**6)
    app = create_app(llm=ScriptedLLM([]), store=db, docs_root=pack, settings=dev_settings(stuck_after_s=600, max_attempts=2), inline=True)
    with TestClient(app, headers={"Authorization": f"Bearer {key}"}) as c:
        assert c.get(f"/briefs/{rid}").json()["status"] == "failed"


def test_a_run_is_claimed_once(pack, db):
    rid = db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False)
    assert db.claim(rid) and not db.claim(rid)


def test_heartbeat_advances_while_running(pack, db):
    rid = db.create_run("SRVCABLE", "Sarvottam Cables Ltd", pack, False)
    db.claim(rid)
    age(db, rid, 100)
    before = db.reconcile(stuck_after_s=50, max_attempts=9, now=utcnow() + timedelta(seconds=0))
    assert before["requeued"] == [rid]
    db.claim(rid)
    age(db, rid, 100)
    db.heartbeat(rid)
    assert db.reconcile(stuck_after_s=50, max_attempts=9)["requeued"] == []


# ---------- object storage ----------
def test_finished_run_is_snapshotted_and_readable_by_hash(pack, db):
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="snaps")
        store = S3SnapshotStore("snaps", region="us-east-1")
        _, key = db.create_key("t", 100, 1.0, 10**6)
        app = create_app(llm=ScriptedLLM([EXTRACTION, GOOD]), store=db, docs_root=pack, settings=dev_settings(), snapshots=store, inline=True)
        c = TestClient(app, headers={"Authorization": f"Bearer {key}"})
        rid = c.post("/briefs", json=BODY).json()["run_id"]
        art = c.get(f"/briefs/{rid}/artifact").json()
        assert len(art["sha256"]) == 64 and art["brief"].startswith("## Snapshot") and len(art["evidence"]) == 13
        assert store.exists(art["sha256"])
        assert c.get("/briefs/demo-SRVCABLE/artifact").status_code in (404, 502)


def test_storage_outage_does_not_lose_the_run(pack, db):
    class Down:
        def put(self, *a, **k):
            raise OSError("endpoint unreachable")
    _, key = db.create_key("t", 100, 1.0, 10**6)
    app = create_app(llm=ScriptedLLM([EXTRACTION, GOOD]), store=db, docs_root=pack, settings=dev_settings(), snapshots=Down(), inline=True)
    c = TestClient(app, headers={"Authorization": f"Bearer {key}"})
    got = c.get(f"/briefs/{c.post('/briefs', json=BODY).json()['run_id']}").json()
    assert got["status"] == "done" and got["passed"] is True


# ---------- admin CLI and provider guard ----------
def test_admin_cli_creates_a_working_key_and_prints_it_once(tmp_path, monkeypatch, capsys, pack):
    from sakshya.admin import main
    url = f"sqlite:///{tmp_path / 'admin.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    assert main(["create-key", "--name", "ops", "--rate-per-min", "5", "--daily-usd", "0.25"]) == 0
    out = capsys.readouterr().out
    plain = next(line.split(": ", 1)[1] for line in out.splitlines() if line.startswith("API key"))
    s = Store(url)
    k = s.authenticate(plain)
    assert k and (k.name, k.rate_per_min, k.daily_usd) == ("ops", 5, 0.25)
    assert main(["revoke-key", k.id]) == 0 and s.authenticate(plain) is None
    s.close()


def test_claude_cli_provider_is_refused_in_production(monkeypatch):
    from sakshya.llm import LLMError, make_llm
    monkeypatch.setenv("SAKSHYA_PROVIDER", "claude-cli")
    monkeypatch.setenv("SAKSHYA_ENV", "production")
    with pytest.raises(LLMError, match="development only"):
        make_llm()


def test_default_provider_is_the_api_with_an_api_model_id(monkeypatch):
    from sakshya.llm import AnthropicLLM, make_llm
    for k in ("SAKSHYA_PROVIDER", "SAKSHYA_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    m = make_llm()
    assert isinstance(m, AnthropicLLM) and m.model == "claude-sonnet-5-5"


def test_version_endpoint_reports_the_build(pack, db, monkeypatch):
    monkeypatch.setenv("SAKSHYA_GIT_SHA", "abc123")
    c, _ = app_for(db, pack)
    assert TestClient(c.app).get("/version").json()["sha"] == "abc123"


def test_admin_can_create_the_first_key_on_a_brand_new_database(tmp_path, monkeypatch, capsys):
    from sakshya.admin import main
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'fresh.db'}")
    assert main(["create-key", "--name", "first"]) == 0
    assert "API key (shown once)" in capsys.readouterr().out
