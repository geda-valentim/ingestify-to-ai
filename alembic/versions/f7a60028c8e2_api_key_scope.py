"""api_keys.scope: what a scoped API key may do (spec 0028).

NULL means no scope: the key acts as its owner. Additive and nullable, with no backfill;
skipped when already present (fresh databases get it from Base.metadata.create_all,
existing ones may have been upgraded at boot by shared.database._add_missing_columns).
Rolling the code back does not need the downgrade: older code ignores the column, and
refuses a scoped key because its hash is stored with a prefix. The downgrade loses the
scopes: after a new upgrade every scoped key is refused until it is created again.
"""

from alembic import op
import sqlalchemy as sa

revision = "f7a60028c8e2"
down_revision = "e6f50028b7d1"
branch_labels = None
depends_on = None

COLUMN = "scope"


def _columns():
    inspector = sa.inspect(op.get_bind())
    if "api_keys" not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns("api_keys")}


def upgrade():
    columns = _columns()
    if columns is not None and COLUMN not in columns:
        op.add_column("api_keys", sa.Column(COLUMN, sa.String(32), nullable=True))


def downgrade():
    columns = _columns()
    if columns is not None and COLUMN in columns:
        op.drop_column("api_keys", COLUMN)
