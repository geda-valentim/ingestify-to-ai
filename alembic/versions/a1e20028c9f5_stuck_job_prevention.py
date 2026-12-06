"""Stuck-job prevention: job_dispatches.blocked_at and feature_routes.max_wait_seconds.

- job_dispatches.blocked_at: when the item reserved blocked_engine_id; the dispatcher
  releases a reservation that has not placed its item within 30 minutes.
- feature_routes.max_wait_seconds: the longest an item may wait in the route's
  backlog before it fails with QUEUE_WAIT_EXCEEDED; NULL means 6 h.

Additive and nullable; skipped when already present (fresh databases get them from
Base.metadata.create_all, existing ones may have been upgraded at boot by
shared.database._add_missing_columns).
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "a1e20028c9f5"
down_revision = "f6d10027b8e4"
branch_labels = None
depends_on = None

COLUMNS = (
    ("job_dispatches", "blocked_at", lambda: sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")),
    ("feature_routes", "max_wait_seconds", sa.Integer),
)


def _columns(table):
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade():
    for table, column, type_ in COLUMNS:
        present = _columns(table)
        if present is not None and column not in present:
            op.add_column(table, sa.Column(column, type_(), nullable=True))


def downgrade():
    for table, column, _type in COLUMNS:
        present = _columns(table)
        if present is None or column not in present:
            continue
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table(table, recreate="always") as batch:
                batch.drop_column(column)
            continue
        op.drop_column(table, column)
