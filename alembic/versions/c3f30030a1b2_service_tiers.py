"""Service tiers (spec 0025): columns and indexes for priority / standard / flex.

- job_dispatches.service_tier    VARCHAR(16) NOT NULL DEFAULT 'standard'
- engine_usage.service_tier      VARCHAR(16) NOT NULL DEFAULT 'standard'
- engine_usage.cap_weight        DECIMAL(6,3) NOT NULL DEFAULT 1
- jobs.service_tier              VARCHAR(16) NULL (NULL reads as standard)
- api_keys.default_service_tier  VARCHAR(16) NULL
- feature_routes.tiers           JSON NULL
- ix_dispatch_feature_state_tier (feature, state, service_tier): per-tier counts, sweeper
- ix_usage_container_exec_end    (container_id, exec_ended_at): flex burst split

Additive and reversible. Every NOT NULL column has a server_default, so an INSERT
from an image older than this revision (which names none of them) still works
(CA4). Skipped when already present: fresh databases get them from
Base.metadata.create_all, existing ones may have been upgraded at boot by
shared.database._add_missing_columns.
"""

from alembic import op
import sqlalchemy as sa

revision = "c3f30030a1b2"
down_revision = "b2e20029d0a6"
branch_labels = None
depends_on = None

COLUMNS = (
    ("job_dispatches", lambda: sa.Column("service_tier", sa.String(16), nullable=False, server_default="standard")),
    ("engine_usage", lambda: sa.Column("service_tier", sa.String(16), nullable=False, server_default="standard")),
    ("engine_usage", lambda: sa.Column("cap_weight", sa.Numeric(6, 3), nullable=False, server_default="1")),
    ("jobs", lambda: sa.Column("service_tier", sa.String(16), nullable=True)),
    ("api_keys", lambda: sa.Column("default_service_tier", sa.String(16), nullable=True)),
    ("feature_routes", lambda: sa.Column("tiers", sa.JSON(), nullable=True)),
)

INDEXES = (
    ("ix_dispatch_feature_state_tier", "job_dispatches", ["feature", "state", "service_tier"]),
    ("ix_usage_container_exec_end", "engine_usage", ["container_id", "exec_ended_at"]),
)


def _inspector():
    return sa.inspect(op.get_bind())


def _columns(table):
    inspector = _inspector()
    if table not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(table)}


def _indexes(table):
    inspector = _inspector()
    if table not in inspector.get_table_names():
        return None
    return {i["name"] for i in inspector.get_indexes(table)}


def upgrade():
    for table, make in COLUMNS:
        column = make()
        present = _columns(table)
        if present is not None and column.name not in present:
            op.add_column(table, column)
    for name, table, columns in INDEXES:
        present = _indexes(table)
        if present is not None and name not in present:
            op.create_index(name, table, columns)


def downgrade():
    for name, table, _columns_ in INDEXES:
        present = _indexes(table)
        if present is not None and name in present:
            op.drop_index(name, table_name=table)
    for table, make in reversed(COLUMNS):
        name = make().name
        present = _columns(table)
        if present is None or name not in present:
            continue
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table(table, recreate="always") as batch:
                batch.drop_column(name)
            continue
        op.drop_column(table, name)
