"""Operator CLI: manage API keys and run maintenance against the database named by DATABASE_URL (run it from your own shell,
so no secret passes through anyone else). `sakshya-admin migrate` is the one-off migration task that stage 2 runs instead of migrating at app start."""
from __future__ import annotations

import argparse
import sys

from .config import settings_from_env
from .db import Store, upgrade


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sakshya-admin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("create-key", help="create an API key; the plaintext is printed once and never stored")
    k.add_argument("--name", required=True)
    k.add_argument("--rate-per-min", type=int)
    k.add_argument("--daily-usd", type=float)
    k.add_argument("--daily-tokens", type=int)
    r = sub.add_parser("revoke-key")
    r.add_argument("key_id")
    sub.add_parser("migrate", help="apply migrations under the advisory lock and exit")
    u = sub.add_parser("usage", help="today's spend for a key id")
    u.add_argument("key_id")
    sub.add_parser("reconcile", help="requeue or fail runs a dead process left behind")
    a = ap.parse_args(argv)
    cfg = settings_from_env()
    if a.cmd == "migrate":
        from .db import make_engine
        url = cfg.migration_database_url or cfg.database_url
        engine = make_engine(url)
        upgrade(url, engine)
        engine.dispose()
        print("migrated to head")
        return 0
    # create the schema first when the database is new (a no-op otherwise), so the first key can be made before the app has ever started
    db = Store(cfg.database_url, migrate=True, migration_url=cfg.migration_database_url)
    try:
        if a.cmd == "create-key":
            key_id, plain = db.create_key(a.name, a.rate_per_min or cfg.default_rate_per_min, a.daily_usd if a.daily_usd is not None else cfg.default_daily_usd,
                                          a.daily_tokens or cfg.default_daily_tokens)
            print(f"key id: {key_id}\nAPI key (shown once): {plain}")
        elif a.cmd == "revoke-key":
            print("revoked" if db.revoke_key(a.key_id) else "no such active key", file=sys.stdout)
        elif a.cmd == "usage":
            print(db.usage_today(a.key_id))
        elif a.cmd == "reconcile":
            print(db.reconcile(cfg.stuck_after_s, cfg.max_attempts))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
