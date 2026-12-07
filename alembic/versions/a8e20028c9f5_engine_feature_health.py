"""engine_feature_state: per-feature health of a remote engine (vision-remote).

A feature other than transcription (vision) counts its own failures and keeps its
own timed block, so one Modal app's trouble never takes the account off the other
feature's route. Additive; skipped when already present (existing databases may have
been upgraded at boot by shared.database._add_missing_columns).
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "a8e20028c9f5"
down_revision = "f6d10027b8e4"
branch_labels = None
depends_on = None

TABLE = "engine_feature_state"


def _columns():
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(TABLE)}


def upgrade():
    columns = _columns()
    if columns is None:
        return
    if "consecutive_failures" not in columns:
        op.add_column(TABLE, sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"))
    if "unhealthy_until" not in columns:
        op.add_column(TABLE, sa.Column("unhealthy_until",
                                       sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"), nullable=True))
    if "unhealthy_reason" not in columns:
        op.add_column(TABLE, sa.Column("unhealthy_reason", sa.String(1000), nullable=True))


def downgrade():
    columns = _columns() or set()
    for name in ("unhealthy_reason", "unhealthy_until", "consecutive_failures"):
        if name in columns:
            op.drop_column(TABLE, name)
