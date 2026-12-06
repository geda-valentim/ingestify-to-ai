"""users.remote_spend_limit_usd: a per-user ceiling of remote engine spend per period.

NULL keeps each route's `user_period_limit_usd`; a value replaces it for that user on
every feature (0: the user never runs remote). Additive and nullable; skipped when
already present (fresh databases get it from Base.metadata.create_all, existing ones
may have been upgraded at boot by shared.database._add_missing_columns).
"""

from alembic import op
import sqlalchemy as sa

revision = "f6d10027b8e4"
down_revision = "e5c90026a7d3"
branch_labels = None
depends_on = None

COLUMN = "remote_spend_limit_usd"


def _columns():
    inspector = sa.inspect(op.get_bind())
    if "users" not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns("users")}


def upgrade():
    columns = _columns()
    if columns is not None and COLUMN not in columns:
        op.add_column("users", sa.Column(COLUMN, sa.Numeric(12, 6), nullable=True))


def downgrade():
    columns = _columns()
    if columns is None or COLUMN not in columns:
        return
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("users", recreate="always") as batch:
            batch.drop_column(COLUMN)
        return
    op.drop_column("users", COLUMN)
