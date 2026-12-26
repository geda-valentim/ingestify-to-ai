"""jobs.is_transcription: the worker proved that the job's file is media (spec 0028).

NULL means "not proven". Additive and nullable, with no backfill; skipped when already
present (fresh databases get it from Base.metadata.create_all, existing ones may have
been upgraded at boot by shared.database._add_missing_columns). Rolling the code back
does not need the downgrade: older code ignores the column.
"""

from alembic import op
import sqlalchemy as sa

revision = "e6f50028b7d1"
down_revision = "d4a30031b2c3"
branch_labels = None
depends_on = None

COLUMN = "is_transcription"


def _columns():
    inspector = sa.inspect(op.get_bind())
    if "jobs" not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns("jobs")}


def upgrade():
    columns = _columns()
    if columns is not None and COLUMN not in columns:
        op.add_column("jobs", sa.Column(COLUMN, sa.Boolean(), nullable=True))


def downgrade():
    columns = _columns()
    if columns is not None and COLUMN in columns:
        op.drop_column("jobs", COLUMN)
