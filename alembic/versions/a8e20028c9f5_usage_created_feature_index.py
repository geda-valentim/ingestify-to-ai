"""engine_usage: index (created_at, feature) for the admin execution stats.

GET /admin/engines/usage-stats reads one period (24 h, 7 d, 30 d) of one feature;
no other index of engine_usage leads with created_at. Local attempts keep their
worker in the existing container_id column (no new column). Skipped when already
present (fresh databases get it from Base.metadata.create_all, existing ones may
have been upgraded at boot by shared.database._add_missing_columns).
"""

from alembic import op
import sqlalchemy as sa

revision = "a8e20028c9f5"
down_revision = "f6d10027b8e4"
branch_labels = None
depends_on = None

TABLE = "engine_usage"
INDEX = "ix_usage_created_feature"


def _indexes():
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return None
    return {i["name"] for i in inspector.get_indexes(TABLE)}


def upgrade():
    indexes = _indexes()
    if indexes is not None and INDEX not in indexes:
        op.create_index(INDEX, TABLE, ["created_at", "feature"])


def downgrade():
    indexes = _indexes()
    if indexes is not None and INDEX in indexes:
        op.drop_index(INDEX, table_name=TABLE)
