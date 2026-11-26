"""Runtime configuration from environment variables only. No provider-specific code lives in the app: the database is any
Postgres reachable through DATABASE_URL, object storage is any S3-compatible endpoint, the LLM is chosen by VERITAS_PROVIDER."""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "postgres"}   # compose service names: no TLS on a private network


class ConfigError(Exception):
    pass


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def normalise_database_url(url: str, sslmode: str | None = None) -> str:
    """Use the psycopg 3 driver for any postgres URL and require TLS for non-local hosts (Neon needs it).
    `sslmode` (or VERITAS_DB_SSLMODE) overrides; sqlite URLs pass through untouched."""
    if url.startswith("sqlite"):
        return url
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            url = "postgresql+psycopg://" + url[len(old):]
    if not url.startswith("postgresql+psycopg://"):
        raise ConfigError(f"unsupported database URL scheme: {url.split(':', 1)[0]!r}")
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    wanted = sslmode or os.environ.get("VERITAS_DB_SSLMODE") or ("prefer" if (parts.hostname or "") in LOCAL_HOSTS else "require")
    query.setdefault("sslmode", wanted)
    return urlunsplit(parts._replace(query=urlencode(query)))


@dataclass(frozen=True)
class Settings:
    env: str                      # "production" refuses SQLite and missing object storage
    database_url: str
    migration_database_url: str | None   # direct (non-pooled) URL for migrations: a pooler in transaction mode does not support session advisory locks
    demo_mode: bool               # serve cached briefs, never call an LLM
    migrate_on_start: bool
    max_concurrent_runs: int
    max_queued_runs: int
    stuck_after_s: int            # a running run whose heartbeat is older than this is reconciled at startup
    max_attempts: int
    default_rate_per_min: int
    default_daily_usd: float
    default_daily_tokens: int
    est_run_usd: float            # reserved against the daily budget when a run is accepted, settled to the actual cost when it ends
    est_run_tokens: int
    price_in_per_mtok: float      # USD per million input tokens. Defaults are claude-sonnet-5-5 list prices (cached 2026-10-06, re-verify); override per model
    price_out_per_mtok: float
    s3_bucket: str | None
    s3_endpoint_url: str | None
    s3_region: str
    max_body_bytes: int
    cors_origins: tuple[str, ...]

    @property
    def production(self) -> bool:
        return self.env == "production"

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return round(input_tokens / 1e6 * self.price_in_per_mtok + output_tokens / 1e6 * self.price_out_per_mtok, 6)

    def validate(self) -> None:
        if self.production:
            if self.database_url.startswith("sqlite"):
                raise ConfigError("production requires DATABASE_URL pointing at Postgres (SQLite is for development)")
            if not self.demo_mode and (self.price_in_per_mtok <= 0 or self.price_out_per_mtok <= 0):
                raise ConfigError("production requires positive VERITAS_PRICE_IN_PER_MTOK and VERITAS_PRICE_OUT_PER_MTOK, or the USD budget cannot bind")
            if not self.s3_bucket and not self.demo_mode:
                raise ConfigError("production requires VERITAS_S3_BUCKET (object storage); local files are not used in the deployed path")


def settings_from_env() -> Settings:
    env = os.environ.get("VERITAS_ENV", "development").lower()
    raw_url = os.environ.get("DATABASE_URL") or os.environ.get("VERITAS_DATABASE_URL") or ("" if env == "production" else "sqlite:///veritas.db")
    if not raw_url:
        raise ConfigError("DATABASE_URL is not set")
    s = Settings(
        env=env, database_url=normalise_database_url(raw_url), demo_mode=_bool("VERITAS_DEMO_MODE"), migration_database_url=(normalise_database_url(os.environ["VERITAS_MIGRATION_DATABASE_URL"]) if os.environ.get("VERITAS_MIGRATION_DATABASE_URL") else None),
        migrate_on_start=_bool("VERITAS_MIGRATE_ON_START", True),
        max_concurrent_runs=int(os.environ.get("VERITAS_MAX_CONCURRENT_RUNS", "1")), max_queued_runs=int(os.environ.get("VERITAS_MAX_QUEUED_RUNS", "5")),
        stuck_after_s=int(os.environ.get("VERITAS_STUCK_AFTER_S", "600")), max_attempts=int(os.environ.get("VERITAS_MAX_ATTEMPTS", "2")),
        default_rate_per_min=int(os.environ.get("VERITAS_DEFAULT_RATE_PER_MIN", "30")), default_daily_usd=float(os.environ.get("VERITAS_DEFAULT_DAILY_USD", "1.0")),
        default_daily_tokens=int(os.environ.get("VERITAS_DEFAULT_DAILY_TOKENS", "300000")), est_run_usd=float(os.environ.get("VERITAS_EST_RUN_USD", "0.35")),
        est_run_tokens=int(os.environ.get("VERITAS_EST_RUN_TOKENS", "60000")),
        price_in_per_mtok=float(os.environ.get("VERITAS_PRICE_IN_PER_MTOK", "2.0")), price_out_per_mtok=float(os.environ.get("VERITAS_PRICE_OUT_PER_MTOK", "10.0")),
        s3_bucket=os.environ.get("VERITAS_S3_BUCKET") or None, s3_endpoint_url=os.environ.get("VERITAS_S3_ENDPOINT_URL") or None,
        s3_region=os.environ.get("VERITAS_S3_REGION", "auto"), max_body_bytes=int(os.environ.get("VERITAS_MAX_BODY_BYTES", "100000")),
        cors_origins=tuple(o.strip() for o in os.environ.get("VERITAS_CORS_ORIGINS", "").split(",") if o.strip()))
    s.validate()
    return s
