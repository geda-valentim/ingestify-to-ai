"""Per-user statistics rollup: index ix_jobs_user_type_created and the user_stats_* tables.

- ix_jobs_user_type_created (user_id, job_type, created_at) on jobs: one user's MAIN
  jobs of a range of days and MIN/MAX(created_at) per user, in O(log n)
- user_stats_daily, user_stats_duration_daily, user_stats_engine_daily,
  user_stats_days, user_stats_state (shared/models.py; derived data only)

Production never runs alembic: scripts/migrate_user_stats.py creates the same index
online (ALGORITHM=INPLACE, LOCK=NONE) and the same tables. Here, for dev databases,
each step is skipped when already present (fresh databases get them from
Base.metadata.create_all). Same implementation as the script
(shared/migration_user_stats.py).
"""

revision = "d4a30031b2c3"
down_revision = "c3f30030a1b2"
branch_labels = None
depends_on = None


def upgrade():
    from alembic import op
    from shared.migration_user_stats import apply_ddl

    apply_ddl(op.get_bind(), out=lambda _msg: None)


def downgrade():
    from alembic import op
    from shared.migration_user_stats import downgrade as drop

    drop(op.get_bind(), out=lambda _msg: None)
