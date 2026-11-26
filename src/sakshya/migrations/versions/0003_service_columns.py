"""service columns on runs, API keys, per-day usage and per-minute rate windows"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    with op.batch_alter_table("runs") as b:
        b.add_column(sa.Column("engine", sa.String(16), nullable=False, server_default="graph"))
        b.add_column(sa.Column("source", sa.String(16), nullable=False, server_default="live"))
        b.add_column(sa.Column("api_key_id", sa.String(32), nullable=True))
        b.add_column(sa.Column("idempotency_key", sa.String(100), nullable=True))
        b.add_column(sa.Column("attempts", sa.Integer, nullable=False, server_default="0"))
        b.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("input_tokens", sa.Integer, nullable=True))
        b.add_column(sa.Column("output_tokens", sa.Integer, nullable=True))
        b.add_column(sa.Column("cost_usd", sa.Float, nullable=True))
        b.add_column(sa.Column("reserved_usd", sa.Float, nullable=False, server_default="0"))
        b.add_column(sa.Column("reserved_tokens", sa.Integer, nullable=False, server_default="0"))
        b.add_column(sa.Column("artifact_hash", sa.String(64), nullable=True))
        b.create_unique_constraint("uq_runs_idempotency", ["api_key_id", "idempotency_key"])
    op.create_index("ix_runs_status_heartbeat", "runs", ["status", "heartbeat_at"])
    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(32), primary_key=True), sa.Column("name", sa.String(100), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True), sa.Column("rate_per_min", sa.Integer, nullable=False),
        sa.Column("daily_usd", sa.Float, nullable=False), sa.Column("daily_tokens", sa.Integer, nullable=False))
    op.create_table(
        "usage",
        sa.Column("api_key_id", sa.String(32), sa.ForeignKey("api_keys.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("day", sa.String(10), primary_key=True), sa.Column("input_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default="0"), sa.Column("usd", sa.Float, nullable=False, server_default="0"),
        sa.Column("reserved_usd", sa.Float, nullable=False, server_default="0"), sa.Column("reserved_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("runs", sa.Integer, nullable=False, server_default="0"))
    op.create_table(
        "rate_windows",
        sa.Column("api_key_id", sa.String(32), sa.ForeignKey("api_keys.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("window", sa.Integer, primary_key=True), sa.Column("hits", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_table("rate_windows")
    op.drop_table("usage")
    op.drop_table("api_keys")
    op.drop_index("ix_runs_status_heartbeat", table_name="runs")
    with op.batch_alter_table("runs") as b:
        b.drop_constraint("uq_runs_idempotency", type_="unique")
        for c in ("artifact_hash", "reserved_tokens", "reserved_usd", "cost_usd", "output_tokens", "input_tokens", "finished_at", "heartbeat_at",
                  "started_at", "attempts", "idempotency_key", "api_key_id", "source", "engine"):
            b.drop_column(c)
