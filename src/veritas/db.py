"""SQL persistence for runs (SQLite by default, Postgres by URL) via SQLAlchemy 2.x; schema managed by Alembic.

`Store` is the only thing the API talks to. Tables: runs (one row per brief), evidence, calculations, conflicts, issues.
Requires the optional `api` extra.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config
from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, case, create_engine, func, select, text, update)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from .evidence import Calc
from .models import Conflict, Evidence, Issue

DEFAULT_URL = "sqlite:///veritas.db"     # development and tests only; production requires DATABASE_URL (see config.py)
MIGRATION_LOCK_KEY = 7_203_411_001          # pg_advisory_lock key shared by every replica that migrates at start
STATUSES = ("queued", "running", "done", "failed")


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ticker: Mapped[str] = mapped_column(String(32))
    company: Mapped[str] = mapped_column(String(200))
    docs_dir: Mapped[str] = mapped_column(String(1000))
    use_entailment: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16))
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    brief: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repairs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    engine: Mapped[str] = mapped_column(String(16), default="graph")
    source: Mapped[str] = mapped_column(String(16), default="live")             # live | demo
    api_key_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    reserved_usd: Mapped[float] = mapped_column(Float, default=0.0)
    reserved_tokens: Mapped[int] = mapped_column(Integer, default=0)
    artifact_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    __table_args__ = (UniqueConstraint("api_key_id", "idempotency_key", name="uq_runs_idempotency"), Index("ix_runs_ticker_created", "ticker", "created_at"),
                      Index("ix_runs_status_heartbeat", "status", "heartbeat_at"))


class ApiKeyRow(Base):
    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rate_per_min: Mapped[int] = mapped_column(Integer)
    daily_usd: Mapped[float] = mapped_column(Float)
    daily_tokens: Mapped[int] = mapped_column(Integer)


class UsageRow(Base):
    """Spend per API key per UTC day. `reserved_*` is held for queued and running runs and settled when they finish."""
    __tablename__ = "usage"
    api_key_id: Mapped[str] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    reserved_usd: Mapped[float] = mapped_column(Float, default=0.0)
    reserved_tokens: Mapped[int] = mapped_column(Integer, default=0)
    runs: Mapped[int] = mapped_column(Integer, default=0)


class RateRow(Base):
    __tablename__ = "rate_windows"
    api_key_id: Mapped[str] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), primary_key=True)
    window: Mapped[int] = mapped_column(Integer, primary_key=True)          # minutes since the epoch
    hits: Mapped[int] = mapped_column(Integer, default=0)


class EvidenceRow(Base):
    __tablename__ = "evidence"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(16))
    line_start: Mapped[int] = mapped_column(Integer)
    line_end: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    metric: Mapped[str] = mapped_column(String(200))
    entity: Mapped[str] = mapped_column(String(200))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(64))
    period: Mapped[str] = mapped_column(String(100))
    claim_type: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)


class CalcRow(Base):
    __tablename__ = "calculations"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    calc_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    inputs: Mapped[list] = mapped_column(JSON)


class ConflictRow(Base):
    __tablename__ = "conflicts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    metric: Mapped[str] = mapped_column(String(200))
    period: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(32))
    evidence_ids: Mapped[list] = mapped_column(JSON)
    values: Mapped[list] = mapped_column(JSON)
    explanation: Mapped[str] = mapped_column(Text)


class IssueRow(Base):
    __tablename__ = "issues"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    severity: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@contextmanager
def migration_lock(engine: Engine) -> Iterator[None]:
    """Serialise migrations across replicas with a session-level Postgres advisory lock (a no-op on SQLite).
    Stage 1 migrates at app start; stage 2 runs migrations as a one-off task instead (docs/deploy.md)."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK_KEY})
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK_KEY})
            conn.commit()


def upgrade(url: str, engine: Engine | None = None) -> None:
    """Apply all Alembic migrations (through `engine` when given, so in-memory databases work), under the advisory lock on Postgres."""
    cfg = alembic_config(url)
    owned = engine is None
    engine = engine or make_engine(url)
    cfg.attributes["engine"] = engine
    try:
        with migration_lock(engine):
            command.upgrade(cfg, "head")
    finally:
        if owned:
            engine.dispose()


def make_engine(url: str) -> Engine:
    if url in ("sqlite://", "sqlite:///:memory:"):   # one shared connection so an in-memory database survives across sessions
        return create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    # serverless Postgres drops idle connections; no server-side prepared statements, so a transaction-mode pooler is safe
    return create_engine(url, pool_pre_ping=True, pool_recycle=240, pool_size=5, max_overflow=2, connect_args={"prepare_threshold": None})


def hash_key(key: str) -> str:
    """API keys are 32 random bytes, so an unsalted SHA-256 is enough to store them; the plaintext is shown once at creation."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ApiKey:
    id: str
    name: str
    rate_per_min: int
    daily_usd: float
    daily_tokens: int


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, url: str = DEFAULT_URL, migrate: bool = True, migration_url: str | None = None):
        self.url = url
        self.engine = make_engine(url)
        if migrate and migration_url and migration_url != url:     # migrate over a direct connection, then serve over the pooled one
            direct = make_engine(migration_url)
            try:
                upgrade(migration_url, direct)
            finally:
                direct.dispose()
        elif migrate:
            upgrade(url, self.engine)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def close(self) -> None:
        self.engine.dispose()

    # ---- API keys, rate limit, budget ----
    def create_key(self, name: str, rate_per_min: int, daily_usd: float, daily_tokens: int) -> tuple[str, str]:
        """Returns (key id, plaintext key). Only the hash is stored; the plaintext cannot be recovered."""
        plain = "sk_" + secrets.token_urlsafe(32)
        key_id = uuid.uuid4().hex[:12]
        with self._sessions.begin() as s:
            s.add(ApiKeyRow(id=key_id, name=name, key_hash=hash_key(plain), created_at=utcnow(), rate_per_min=rate_per_min,
                            daily_usd=daily_usd, daily_tokens=daily_tokens))
        return key_id, plain

    def revoke_key(self, key_id: str) -> bool:
        with self._sessions.begin() as s:
            r = s.get(ApiKeyRow, key_id)
            if r is None or r.revoked_at is not None:
                return False
            r.revoked_at = utcnow()
            return True

    def authenticate(self, plain: str) -> ApiKey | None:
        with self._sessions() as s:
            r = s.scalar(select(ApiKeyRow).where(ApiKeyRow.key_hash == hash_key(plain), ApiKeyRow.revoked_at.is_(None)))
            return ApiKey(r.id, r.name, r.rate_per_min, r.daily_usd, r.daily_tokens) if r else None

    def allow_request(self, key: ApiKey, now: datetime | None = None) -> bool:
        """Fixed one-minute window counter per key, kept in the database so every replica shares it."""
        window = int((now or utcnow()).timestamp() // 60)
        with self._sessions.begin() as s:
            if s.get(RateRow, (key.id, window)) is None:
                try:
                    with s.begin_nested():
                        s.add(RateRow(api_key_id=key.id, window=window, hits=0))
                except Exception:   # another replica inserted the row first
                    pass
            ok = s.execute(update(RateRow).where(RateRow.api_key_id == key.id, RateRow.window == window, RateRow.hits < key.rate_per_min)
                           .values(hits=RateRow.hits + 1)).rowcount == 1
            if window % 20 == 0:    # opportunistic cleanup of old windows
                s.execute(RateRow.__table__.delete().where(RateRow.window < window - 10))
            return ok

    def _usage_row(self, s, key_id: str, day: str) -> None:
        if s.get(UsageRow, (key_id, day)) is None:
            try:
                with s.begin_nested():
                    s.add(UsageRow(api_key_id=key_id, day=day))
            except Exception:
                pass

    def reserve(self, key: ApiKey, est_usd: float, est_tokens: int, day: str | None = None) -> bool:
        """Hold the estimated cost of one run against today's budget. False when settled spend plus reservations plus this run would exceed it."""
        day = day or utcnow().date().isoformat()
        with self._sessions.begin() as s:
            self._usage_row(s, key.id, day)
            return s.execute(update(UsageRow).where(
                UsageRow.api_key_id == key.id, UsageRow.day == day,
                UsageRow.usd + UsageRow.reserved_usd + est_usd <= key.daily_usd,
                UsageRow.input_tokens + UsageRow.output_tokens + UsageRow.reserved_tokens + est_tokens <= key.daily_tokens,
            ).values(reserved_usd=UsageRow.reserved_usd + est_usd, reserved_tokens=UsageRow.reserved_tokens + est_tokens)).rowcount == 1

    def unreserve(self, key: ApiKey, est_usd: float, est_tokens: int, day: str | None = None) -> None:
        day = day or utcnow().date().isoformat()
        with self._sessions.begin() as s:
            s.execute(update(UsageRow).where(UsageRow.api_key_id == key.id, UsageRow.day == day).values(
                reserved_usd=case((UsageRow.reserved_usd > est_usd, UsageRow.reserved_usd - est_usd), else_=0.0),
                reserved_tokens=case((UsageRow.reserved_tokens > est_tokens, UsageRow.reserved_tokens - est_tokens), else_=0)))

    def usage_today(self, key_id: str, day: str | None = None) -> dict[str, Any]:
        day = day or utcnow().date().isoformat()
        with self._sessions() as s:
            u = s.get(UsageRow, (key_id, day))
            return {"day": day, "usd": u.usd if u else 0.0, "reserved_usd": u.reserved_usd if u else 0.0,
                    "tokens": (u.input_tokens + u.output_tokens) if u else 0, "reserved_tokens": u.reserved_tokens if u else 0, "runs": u.runs if u else 0}

    def _settle(self, s, r: RunRow, input_tokens: int, output_tokens: int, cost: float) -> None:
        """Release the run's reservation and book what it actually used, once."""
        if r.api_key_id and (r.reserved_usd or r.reserved_tokens):
            day = (r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)).date().isoformat()
            self._usage_row(s, r.api_key_id, day)
            u = s.get(UsageRow, (r.api_key_id, day))
            u.reserved_usd = max(0.0, u.reserved_usd - r.reserved_usd)
            u.reserved_tokens = max(0, u.reserved_tokens - r.reserved_tokens)
            u.usd += cost
            u.input_tokens += input_tokens
            u.output_tokens += output_tokens
            u.runs += 1
        r.reserved_usd, r.reserved_tokens = 0.0, 0
        r.input_tokens, r.output_tokens, r.cost_usd = input_tokens, output_tokens, cost

    # ---- runs ----
    def create_run(self, ticker: str, company: str, docs_dir: str, use_entailment: bool, *, engine: str = "graph", api_key_id: str | None = None,
                   idempotency_key: str | None = None, reserved_usd: float = 0.0, reserved_tokens: int = 0) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self._sessions.begin() as s:
            s.add(RunRow(id=run_id, created_at=utcnow(), ticker=ticker, company=company, docs_dir=docs_dir, use_entailment=use_entailment, status="queued",
                         engine=engine, api_key_id=api_key_id, idempotency_key=idempotency_key, reserved_usd=reserved_usd, reserved_tokens=reserved_tokens))
        return run_id

    def find_by_idempotency(self, key_id: str, idem: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(select(RunRow.id).where(RunRow.api_key_id == key_id, RunRow.idempotency_key == idem))

    def count_active(self) -> int:
        with self._sessions() as s:
            return s.scalar(select(func.count()).select_from(RunRow).where(RunRow.status.in_(("queued", "running")), RunRow.source == "live")) or 0

    def set_status(self, run_id: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        with self._sessions.begin() as s:
            s.get(RunRow, run_id).status = status

    def claim(self, run_id: str) -> bool:
        """queued -> running, once. False when another worker already took it or it was cancelled."""
        now = utcnow()
        with self._sessions.begin() as s:
            return s.execute(update(RunRow).where(RunRow.id == run_id, RunRow.status == "queued")
                             .values(status="running", started_at=now, heartbeat_at=now, attempts=RunRow.attempts + 1)).rowcount == 1

    def heartbeat(self, run_id: str) -> None:
        with self._sessions.begin() as s:
            s.execute(update(RunRow).where(RunRow.id == run_id, RunRow.status == "running").values(heartbeat_at=utcnow()))

    def reconcile(self, stuck_after_s: int, max_attempts: int, now: datetime | None = None) -> dict[str, list[str]]:
        """Startup reconciliation. A run 'running' whose heartbeat is older than `stuck_after_s` belongs to a dead worker: it is requeued
        while attempts remain, otherwise failed. A 'queued' run older than the same window lost its in-memory task and is returned to be resubmitted."""
        cutoff = (now or utcnow()) - timedelta(seconds=stuck_after_s)
        out: dict[str, list[str]] = {"requeued": [], "failed": [], "resubmit": []}
        with self._sessions.begin() as s:
            for r in s.scalars(select(RunRow).where(RunRow.status == "running", RunRow.source == "live", RunRow.heartbeat_at < cutoff)):
                if r.attempts < max_attempts:
                    r.status = "queued"
                    out["requeued"].append(r.id)
                    out["resubmit"].append(r.id)
                else:
                    r.status, r.error, r.finished_at = "failed", f"abandoned: no heartbeat for {stuck_after_s}s after {r.attempts} attempt(s)", utcnow()
                    self._settle(s, r, 0, 0, 0.0)
                    out["failed"].append(r.id)
            for r in s.scalars(select(RunRow).where(RunRow.status == "queued", RunRow.source == "live", RunRow.created_at < cutoff, RunRow.id.notin_(out["resubmit"] or [""]))):
                out["resubmit"].append(r.id)
        return out

    def run_params(self, run_id: str) -> dict[str, Any] | None:
        with self._sessions() as s:
            r = s.get(RunRow, run_id)
            return None if r is None else {"ticker": r.ticker, "company": r.company, "docs_dir": r.docs_dir, "use_entailment": r.use_entailment, "engine": r.engine, "status": r.status}

    def save_result(self, run_id: str, res, cost_usd: float = 0.0, artifact_hash: str | None = None) -> None:
        """Persist a finished pipeline Result: the run row, the registry, the calculations, the conflicts and every validation issue."""
        usage = getattr(res, "usage", None) or {}
        with self._sessions.begin() as s:
            r = s.get(RunRow, run_id)
            r.status, r.passed, r.brief = "done", res.validation.ok, res.brief
            r.llm_calls, r.repairs, r.seconds = res.llm_calls, res.repairs, round(res.seconds, 2)
            r.finished_at, r.artifact_hash = utcnow(), artifact_hash
            self._settle(s, r, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)), cost_usd)
            s.add_all(EvidenceRow(run_id=run_id, **e.model_dump()) for e in res.evidence)
            s.add_all(CalcRow(run_id=run_id, **c.model_dump()) for c in res.calcs)
            s.add_all(ConflictRow(run_id=run_id, **c.model_dump()) for c in res.conflicts)
            s.add_all(IssueRow(run_id=run_id, **i.model_dump()) for i in res.validation.issues)

    def save_error(self, run_id: str, message: str, usage: dict | None = None, cost_usd: float = 0.0) -> None:
        usage = usage or {}
        with self._sessions.begin() as s:
            r = s.get(RunRow, run_id)
            r.status, r.error, r.finished_at = "failed", message[:2000], utcnow()
            self._settle(s, r, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)), cost_usd)

    def seed_demo(self, run_id: str, ticker: str, company: str, brief: str, evidence: list[Evidence], calcs: list[Calc], conflicts: list[Conflict],
                  issues: list[Issue], meta: dict[str, Any]) -> bool:
        """Insert a cached demo run once. Returns False if it already exists."""
        with self._sessions.begin() as s:
            if s.get(RunRow, run_id) is not None:
                return False
            now = utcnow()
            s.add(RunRow(id=run_id, created_at=now, ticker=ticker, company=company, docs_dir="", use_entailment=True, status="done", passed=True, brief=brief,
                         llm_calls=meta.get("llm_calls"), repairs=meta.get("repairs"), seconds=meta.get("seconds"), source="demo", engine="recorded",
                         finished_at=now, input_tokens=meta.get("input_tokens"), output_tokens=meta.get("output_tokens")))
            s.flush()
            s.add_all(EvidenceRow(run_id=run_id, **e.model_dump()) for e in evidence)
            s.add_all(CalcRow(run_id=run_id, **c.model_dump()) for c in calcs)
            s.add_all(ConflictRow(run_id=run_id, **c.model_dump()) for c in conflicts)
            s.add_all(IssueRow(run_id=run_id, **i.model_dump()) for i in issues)
            return True

    def latest_demo(self, ticker: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(select(RunRow.id).where(RunRow.source == "demo", RunRow.ticker == ticker, RunRow.status == "done").order_by(RunRow.created_at.desc()))

    # ---- reads ----
    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._sessions() as s:
            r = s.get(RunRow, run_id)
            if r is None:
                return None
            issues = s.scalars(select(IssueRow).where(IssueRow.run_id == run_id).order_by(IssueRow.id)).all()
            n_ev = s.scalar(select(func.count()).select_from(EvidenceRow).where(EvidenceRow.run_id == run_id))
            return {"id": r.id, "created_at": r.created_at, "ticker": r.ticker, "company": r.company, "docs_dir": r.docs_dir,
                    "use_entailment": r.use_entailment, "status": r.status, "passed": r.passed, "brief": r.brief, "llm_calls": r.llm_calls,
                    "repairs": r.repairs, "seconds": r.seconds, "error": r.error, "evidence_count": n_ev, "source": r.source, "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens, "cost_usd": r.cost_usd, "api_key_id": r.api_key_id, "artifact_hash": r.artifact_hash,
                    "issues": [Issue(severity=i.severity, code=i.code, message=i.message) for i in issues]}

    def registry(self, run_id: str) -> tuple[list[Evidence], list[Calc], list[Conflict]]:
        with self._sessions() as s:
            ev = [Evidence(**{k: getattr(e, k) for k in Evidence.model_fields}) for e in s.scalars(
                select(EvidenceRow).where(EvidenceRow.run_id == run_id).order_by(EvidenceRow.evidence_id))]
            calcs = [Calc(calc_id=c.calc_id, text=c.text, inputs=c.inputs) for c in s.scalars(
                select(CalcRow).where(CalcRow.run_id == run_id).order_by(CalcRow.calc_id))]
            conflicts = [Conflict(metric=c.metric, period=c.period, kind=c.kind, evidence_ids=c.evidence_ids, values=c.values, explanation=c.explanation)
                         for c in s.scalars(select(ConflictRow).where(ConflictRow.run_id == run_id).order_by(ConflictRow.id))]
            return ev, calcs, conflicts

    def list_runs(self, ticker: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with self._sessions() as s:
            q = select(RunRow).order_by(RunRow.created_at.desc()).limit(limit)
            if ticker:
                q = q.where(RunRow.ticker == ticker)
            return [{"id": r.id, "created_at": r.created_at, "ticker": r.ticker, "status": r.status, "passed": r.passed, "repairs": r.repairs}
                    for r in s.scalars(q)]

    def stats(self, ticker: str | None = None) -> dict[str, Any]:
        """Aggregates over finished runs: pass rate, repair histogram, mean calls and seconds, most frequent validation error codes."""
        with self._sessions() as s:
            where = [RunRow.status == "done"] + ([RunRow.ticker == ticker] if ticker else [])
            total, passed, calls, secs = s.execute(select(
                func.count(), func.coalesce(func.sum(func.cast(RunRow.passed, Integer)), 0), func.avg(RunRow.llm_calls), func.avg(RunRow.seconds)
            ).where(*where)).one()
            hist = dict(s.execute(select(RunRow.repairs, func.count()).where(*where).group_by(RunRow.repairs).order_by(RunRow.repairs)).all())
            codes = s.execute(select(IssueRow.code, func.count().label("n")).join(RunRow, RunRow.id == IssueRow.run_id)
                              .where(*where, IssueRow.severity == "error").group_by(IssueRow.code).order_by(func.count().desc(), IssueRow.code).limit(10)).all()
            failed = s.scalar(select(func.count()).select_from(RunRow).where(RunRow.status == "failed", *([RunRow.ticker == ticker] if ticker else [])))
        return {"runs": total, "passed": int(passed), "pass_rate": round(passed / total, 3) if total else None,
                "mean_llm_calls": round(calls, 2) if calls is not None else None, "mean_seconds": round(secs, 2) if secs is not None else None,
                "repairs_histogram": {int(k): v for k, v in hist.items()}, "top_error_codes": [{"code": c, "count": n} for c, n in codes],
                "errored_runs": failed}
