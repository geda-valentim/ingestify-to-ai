from sqlalchemy import LargeBinary
from sqlalchemy import Column, String, Boolean, DateTime, ForeignKey, Text, Integer, BigInteger, SmallInteger, Numeric, Enum, JSON, Index, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import relationship
from datetime import datetime
import uuid
import enum
from shared.database import Base


def generate_uuid():
    """Generate UUID as string"""
    return str(uuid.uuid4())


# Column type of a project/folder `name_key` (see shared/projects.py).
#
# Binary collation on MariaDB: the unique index must compare exactly what the
# Python normalisation computed. With utf8mb4_general_ci it would consider equal
# keys that name_key() keeps apart (e.g. Cyrillic "й"/"и"), the INSERT would
# collide and the Python-equality re-read would never find the row.
# With mysql+pymysql the dialect is called "mysql" even against MariaDB; the
# "mariadb" variant covers a mariadb+pymysql URL.
_BINARY_KEY = mysql.VARCHAR(200, charset="utf8mb4", collation="utf8mb4_bin")
KEY_TYPE = String(200).with_variant(_BINARY_KEY, "mysql").with_variant(_BINARY_KEY, "mariadb")

# users.root_slot value of the installation's root user (spec 0019)
ROOT_SLOT = 1

# New tables state charset/collation explicitly instead of inheriting the schema
# default, so create_all (dev/CI) and scripts/migrate_0004_projects.py agree.
_UTF8MB4_TABLE = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_general_ci"}

# Name of the composite index on jobs used by project counts and GET /jobs filters.
JOBS_PROJECT_INDEX = "ix_jobs_user_type_project_folder"
JOBS_PROJECT_INDEX_COLUMNS = ("user_id", "job_type", "project_id", "folder_id", "status", "created_at")

# Per-user statistics rollup (shared/user_stats_rollup.py): one user's MAIN jobs of a
# range of days, and MIN/MAX(created_at) per user, in O(log n). Never created at API
# boot (_ADDED_INDEXES): on the production jobs table it goes through
# scripts/migrate_user_stats.py (ALGORITHM=INPLACE, LOCK=NONE).
JOBS_USER_STATS_INDEX = "ix_jobs_user_type_created"
JOBS_USER_STATS_INDEX_COLUMNS = ("user_id", "job_type", "created_at")


class JobStatus(str, enum.Enum):
    """Job status enum"""
    PENDING = "pending"
    PROCESSING = "processing"
    PARTIAL = "partial"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class FileStatus(str, enum.Enum):
    """File status enum for crawled files"""
    PENDING = "pending"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class User(Base):
    """User model for authentication"""
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    email = Column(String(255), unique=True, nullable=False, index=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    # Admin flag - grants access to /admin/* endpoints. Promote users with scripts/make_admin.py
    is_admin = Column(Boolean, default=False, server_default="0", nullable=False)
    # Spec 0019: 1 for the installation's single root user, NULL for everyone else. The
    # unique index (many NULLs allowed) is what guarantees there is at most one root.
    root_slot = Column(SmallInteger, nullable=True)
    # Monthly ceiling of this user's remote (paid) engine spend, every feature together.
    # NULL: each route's user_period_limit_usd applies; a value replaces it (0: never
    # remote). Read by the dispatcher once per user per tick (shared.engines.user_limits).
    remote_spend_limit_usd = Column(Numeric(12, 6), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("root_slot", name="uq_users_root_slot"),)

    # Relationships
    api_keys = relationship("APIKey", back_populates="user", cascade="all, delete-orphan")
    jobs = relationship("Job", back_populates="user", cascade="all, delete-orphan")

    @property
    def is_root(self) -> bool:
        """The installation's root user (spec 0019): bootstrap that the app cannot revoke"""
        return self.root_slot == ROOT_SLOT

    def __repr__(self):
        return f"<User(id={self.id}, username={self.username}, email={self.email})>"


class APIKey(Base):
    """API Key model for token-based authentication"""
    __tablename__ = "api_keys"
    # What the key may do (spec 0028, shared/api_key_scope.py). Not mapped, as below.
    __table_args__ = (Column("scope", String(32), nullable=True),)
    __mapper_args__ = {"exclude_properties": ["scope"]}

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    key_hash = Column(String(255), nullable=False, index=True)
    name = Column(String(100))  # User-friendly name for the key
    last_used_at = Column(DateTime)
    expires_at = Column(DateTime)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    # Project that uploads made with this key go to when the request names none.
    # No ForeignKey on purpose (spec 0004 § 4.2): the binding is checked by the
    # application when it is written and again when it is used.
    project_id = Column(String(36), nullable=True)
    # Tier a request made with this key gets when it says service_tier=auto (or
    # nothing): standard | priority | flex; NULL = standard (spec 0025 §4.1).
    # Re-checked on every use: writing priority needs the permission, using it too.
    default_service_tier = Column(String(16), nullable=True)

    # Relationship
    user = relationship("User", back_populates="api_keys")

    def __repr__(self):
        return f"<APIKey(id={self.id}, user_id={self.user_id}, name={self.name})>"


class Job(Base):
    """Job model - stores metadata about conversion jobs"""
    __tablename__ = "jobs"
    __table_args__ = (
        # Covers the per-project counts (GROUP BY project_id, folder_id, status)
        # and GET /jobs filtered by project/folder ordered by date. The migration
        # script creates the same index under the same name.
        Index(JOBS_PROJECT_INDEX, *JOBS_PROJECT_INDEX_COLUMNS),
        # The user statistics rollup reads one user's MAIN jobs of a range of days
        Index(JOBS_USER_STATS_INDEX, *JOBS_USER_STATS_INDEX_COLUMNS),
        # The worker proved the file is media (spec 0028, shared/transcription_jobs.py).
        # In the table but not mapped: a worker may run before the API adds the column.
        Column("is_transcription", Boolean, nullable=True),
    )
    __mapper_args__ = {"exclude_properties": ["is_transcription"]}

    id = Column(String(36), primary_key=True, default=generate_uuid)  # job_id
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), index=True)

    # File information
    filename = Column(String(255))
    name = Column(String(1000))  # User-friendly job name (up to 1000 chars)
    source_type = Column(String(50))  # file, url, gdrive, dropbox
    source_url = Column(Text)  # For URL/cloud sources
    file_size_bytes = Column(Integer)
    mime_type = Column(String(100))
    file_checksum = Column(String(64), index=True)  # SHA256 hash for deduplication

    # Immutable transcription decisions resolved at admission (spec 0006).
    # Unknown remote sources keep a candidate snapshot until media detection.
    transcription_profile = Column(JSON, nullable=True)
    transcription_profile_hash = Column(String(64), nullable=True, index=True)
    transcript_attempt_id = Column(String(36), nullable=True)

    # MinIO storage paths
    minio_upload_path = Column(String(500))  # Path to uploaded file in MinIO
    minio_result_path = Column(String(500))  # Path to result markdown in MinIO

    # Source-file and dedup bookkeeping (shared/job_source.py, api/projects_api.py).
    # Kept out of JobConfiguration.options, which is the *requested* configuration
    # shown to the user (alembic b8f20022e1c4).
    purge_source = Column(Boolean, nullable=True)  # delete the source files once settled
    source_deleted_at = Column(DateTime, nullable=True)  # when they were deleted (UTC)
    operation_key = Column(String(64), nullable=True)  # dedup key of a document conversion

    # Completion webhook (shared/webhooks.py, alembic e5c90026a7d3): where to POST
    # the terminal event of a MAIN job, and the state of the latest delivery. Kept
    # out of JobConfiguration.options for the same reason as the columns above.
    callback_url = Column(String(2048), nullable=True)
    webhook_state = Column(JSON, nullable=True)
    # Applied service tier (spec 0025): standard | priority | flex, decided by the API
    # at creation. NULL (jobs from before) reads as standard. Children (pages, the
    # transcription after a download, a page retry) inherit it at submit from here,
    # never through a task's kwargs.
    service_tier = Column(String(16), nullable=True)

    # Image assets of a document conversion (shared/conversion_assets.py, alembic
    # c3a70024e5b1): the durable manifest {"assets": [...], "skipped": {...}}, when
    # the beat deletes them (purge_source + ASSET_RETENTION_SECONDS) and when they
    # were deleted. The PNGs live in the results bucket under assets/{job_id}/.
    assets_manifest = Column(JSON, nullable=True)
    assets_expire_at = Column(DateTime, nullable=True)
    assets_deleted_at = Column(DateTime, nullable=True)
    # Describe stage of describe_images / ocr_images (workers/figure_tasks.py, alembic
    # d4b80025f6c2): "describing" while the figures go through the vision worker,
    # "finishing" between the COMPLETED commit and the post-completion steps, NULL
    # otherwise; figures_stage_at is its heartbeat (each figure dispatched, started or
    # settled), which the stuck-job monitor reads instead of started_at.
    figures_stage = Column(String(16), nullable=True)
    figures_stage_at = Column(DateTime, nullable=True)

    # Job status
    status = Column(Enum(JobStatus), default=JobStatus.PENDING, nullable=False, index=True)
    progress = Column(Integer, default=0)  # 0-100
    error_message = Column(Text)

    # PDF-specific
    total_pages = Column(Integer)  # NULL for non-PDF
    pages_completed = Column(Integer, default=0)
    pages_failed = Column(Integer, default=0)

    # Hierarchical job tracking
    parent_job_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"))
    job_type = Column(String(20))  # MAIN, SPLIT, PAGE, MERGE, DOWNLOAD, CRAWLER

    # Location (MAIN jobs only; children inherit through the parent). No
    # ForeignKey on purpose: adding one to `jobs` rebuilds the table
    # (ALGORITHM=COPY) on MariaDB. Integrity is kept by the application.
    project_id = Column(String(36), nullable=True)
    folder_id = Column(String(36), nullable=True)

    # Crawler-specific fields (STI pattern - only for job_type='crawler')
    crawler_config = Column(JSON, nullable=True)  # CrawlerConfig (mode, engine, retry, assets, proxy)
    crawler_schedule = Column(JSON, nullable=True)  # CrawlerSchedule (cron, timezone, next_runs)

    # Result metadata (content is in Elasticsearch and MySQL for pages)
    char_count = Column(Integer)  # Total characters in result
    has_elasticsearch_result = Column(Boolean, default=False)

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    configuration_row = relationship('JobConfiguration', back_populates='job', uselist=False, cascade='all, delete-orphan', passive_deletes=True)

    # Relationships
    user = relationship("User", back_populates="jobs")
    pages = relationship("Page", back_populates="job", foreign_keys="Page.job_id", cascade="all, delete-orphan")
    crawled_files = relationship("CrawledFile", foreign_keys="CrawledFile.execution_id", cascade="all, delete-orphan")
    child_jobs = relationship(
        "Job",
        backref="parent",
        remote_side=[id],
        foreign_keys=[parent_job_id],
        cascade="all, delete-orphan",
        single_parent=True
    )

    tag_rows = relationship(
        "JobTag",
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
        order_by="JobTag.tag",
    )

    @property
    def tags(self):
        """The job's tags, normalised and sorted (see shared/tags.py)."""
        return [row.tag for row in self.tag_rows]

    def __repr__(self):
        return f"<Job(id={self.id}, status={self.status}, filename={self.filename})>"


class JobTag(Base):
    """
    A user-defined label on a job. One row per (job, tag).

    A table rather than a JSON column so "every job tagged X" is an indexed
    lookup and GET /tags can count tags with a GROUP BY.
    """
    __tablename__ = "job_tags"

    job_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    tag = Column(String(50), primary_key=True, index=True)

    job = relationship("Job", back_populates="tag_rows")


class Project(Base):
    """
    A user's project. Every MAIN job belongs to exactly one (spec 0004).

    `name` is the display name (case and accents kept); `name_key` is the
    normalised, immutable identity used by get-or-add (shared/projects.py).
    """
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("user_id", "name_key", name="uq_projects_user_key"),
        _UTF8MB4_TABLE,
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    name_key = Column(KEY_TYPE, nullable=False)
    description = Column(Text)
    archived_at = Column(DateTime)  # phase 2; the column exists from the start
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f"<Project(id={self.id}, user_id={self.user_id}, name={self.name})>"


class Folder(Base):
    """A folder inside a project (one level only; '/' is reserved in names)."""
    __tablename__ = "folders"
    __table_args__ = (
        UniqueConstraint("project_id", "name_key", name="uq_folders_project_key"),
        _UTF8MB4_TABLE,
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # Denormalised from the project so ownership checks are a single lookup.
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    name_key = Column(KEY_TYPE, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f"<Folder(id={self.id}, project_id={self.project_id}, name={self.name})>"


class AppMigration(Base):
    """Markers of one-shot data migrations (e.g. "0004_backfill", "0004_tail")."""
    __tablename__ = "app_migrations"
    __table_args__ = (_UTF8MB4_TABLE,)

    name = Column(String(64), primary_key=True)
    applied_at = Column(DateTime, nullable=False)  # UTC, application clock


class Page(Base):
    """Page model - stores metadata about individual PDF pages"""
    __tablename__ = "pages"
    # One row per page of a job: a split retry reuses the rows instead of adding
    # PENDING duplicates (alembic b8f20022e1c4; shared.database boot path)
    __table_args__ = (UniqueConstraint("job_id", "page_number", name="uq_pages_job_page"),)

    id = Column(String(36), primary_key=True, default=generate_uuid)
    job_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)  # 1-indexed

    # Page job reference
    page_job_id = Column(String(36))  # Reference to PAGE job (no FK constraint - job may not exist yet)

    # MinIO storage path
    minio_page_path = Column(String(500))  # Path to split page PDF in MinIO

    # Status
    status = Column(Enum(JobStatus), default=JobStatus.PENDING, nullable=False)
    error_message = Column(Text)
    retry_count = Column(Integer, default=0, nullable=False)  # Track retry attempts (max 3)

    # Result metadata and content
    markdown_content = Column(Text)  # Full markdown content for this page
    char_count = Column(Integer)
    has_elasticsearch_result = Column(Boolean, default=False)

    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationship
    job = relationship("Job", back_populates="pages", foreign_keys=[job_id])

    def __repr__(self):
        return f"<Page(id={self.id}, job_id={self.job_id}, page_number={self.page_number}, status={self.status})>"


class CrawledFile(Base):
    """CrawledFile model - stores individual files downloaded by crawler"""
    __tablename__ = "crawled_files"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    execution_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE", onupdate="CASCADE"), nullable=False, index=True)
    url = Column(Text, nullable=False)
    filename = Column(String(512))

    # File metadata
    file_type = Column(String(50))  # pdf, jpg, css, js, etc.
    mime_type = Column(String(255))  # application/pdf, image/jpeg, etc.
    size_bytes = Column(BigInteger, default=0)

    # MinIO storage
    minio_path = Column(String(1024))  # crawled/{execution_id}/files/...
    minio_bucket = Column(String(255), default="ingestify-crawled")
    public_url = Column(Text)

    # Status tracking
    # Store the lowercase values ('pending', ...) as in migrations/003_add_crawled_files_table.sql
    status = Column(
        Enum(FileStatus, values_callable=lambda enum: [member.value for member in enum]),
        default=FileStatus.PENDING, nullable=False, index=True,
    )
    error_message = Column(Text)

    # Timestamps
    downloaded_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    # Relationship
    execution = relationship("Job", foreign_keys=[execution_id], overlaps="crawled_files")

    def __repr__(self):
        return f"<CrawledFile(id={self.id}, execution_id={self.execution_id}, filename={self.filename}, status={self.status})>"


# ============================================================================
# Execution engines (spec 0003): where each feature's work runs, what it costs
# ============================================================================
#
# Money is DECIMAL(12,6), rates DECIMAL(14,10). Timestamps that order claims and
# heartbeats keep microseconds on MySQL. No column holds a secret in clear: engine
# credentials are sealed (shared/engines/sealing.py) and only worker-remote can open them.

from sqlalchemy import Date, Index, LargeBinary, Numeric, SmallInteger, UniqueConstraint  # noqa: E402
from sqlalchemy.dialects import mysql  # noqa: E402

Micros = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
Money = Numeric(12, 6)
Rate = Numeric(14, 10)


def _enum(name, *values):
    return Enum(*values, name=name)


class Engine(Base):
    """One place a feature can run: the local GPU workers, or a remote account (e.g. a Modal workspace)"""
    __tablename__ = "engines"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    slug = Column(String(64), nullable=False, unique=True)  # ^[a-z0-9][a-z0-9_-]*$, e.g. "modal_1"
    display_name = Column(String(255), nullable=False)
    adapter_type = Column(String(32), nullable=False)  # local | modal | ...
    # Not secret; validated per adapter: features/bindings (gpu, workers, executions per
    # worker), declared GPUs, prices, speeds, timeouts
    config = Column(JSON, nullable=False, default=dict)
    deployments = Column(JSON, nullable=False, default=dict)  # {feature: {fingerprint, protocol, verified_at}}
    status = Column(_enum("engine_status", "active", "paused", "disabled"), nullable=False, default="paused")
    health = Column(
        _enum("engine_health", "unknown", "healthy", "degraded", "unhealthy", "exhausted"),
        nullable=False, default="unknown",
    )
    health_reason = Column(Text)  # redacted
    health_until = Column(DateTime)
    consecutive_failures = Column(Integer, nullable=False, default=0)

    # Budget for the whole account, per period (the user sets the ceiling)
    limit_usd = Column(Money)
    min_remaining_usd = Column(Money, nullable=False, default=0.5)
    soft_pct = Column(SmallInteger, nullable=False, default=80)
    period_tz = Column(String(64), nullable=False, default="UTC", server_default="UTC")
    period_anchor_day = Column(SmallInteger, nullable=False, default=1, server_default="1")  # 1-28
    alerted_soft_period = Column(Date)
    alerted_hard_period = Column(Date)

    # What the provider itself reports as spent this period
    provider_reported_usd = Column(Money)
    provider_reported_period = Column(Date)
    provider_reported_at = Column(DateTime)

    # Credentials: sealed, write-only; `credentials_masked` is all the API ever shows
    credentials_sealed = Column(LargeBinary)
    credentials_key_id = Column(String(16))
    credentials_masked = Column(JSON, nullable=False, default=dict)
    credentials_updated_at = Column(DateTime)
    credentials_updated_by = Column(String(36))

    is_system = Column(Boolean, nullable=False, default=False)  # the built-in local engine
    version = Column(Integer, nullable=False, default=0)  # optimistic concurrency for PUTs
    created_by = Column(String(36))
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class FeatureRoute(Base):
    """The user's ordered rule for one feature; the dispatcher places each queued item by it"""
    __tablename__ = "feature_routes"

    feature = Column(String(40), primary_key=True)
    state = Column(_enum("route_state", "active", "draining"), nullable=False, default="active")
    # [{position, engine_ids[], group_strategy (priority|fill_first), scale_out_after_seconds?,
    #   when?: {min_wait_seconds?, min_backlog?}, spend_cap?: {usd, window: day|period}}]
    steps = Column(JSON, nullable=False, default=list)
    on_no_engine = Column(_enum("route_on_no_engine", "hold", "fail"), nullable=False, default="hold")
    fail_after_seconds = Column(Integer)
    max_attempts = Column(Integer, nullable=False, default=3)
    remote_allowed_for = Column(_enum("route_remote_allowed_for", "admins", "all"), nullable=False, default="admins")
    user_period_limit_usd = Column(Money)
    remote_data_notice = Column(Text)
    dispatcher_fallback = Column(
        _enum("route_dispatcher_fallback", "local_direct", "hold"), nullable=False, default="local_direct"
    )
    dispatcher_down_seconds = Column(Integer, nullable=False, default=120)
    # Longest an item may wait in the backlog (waiting/probing) before it fails with
    # QUEUE_WAIT_EXCEEDED; NULL = routing.DEFAULT_MAX_WAIT_SECONDS (6 h)
    max_wait_seconds = Column(Integer)
    # Route-wide values per service tier (spec 0025 §4.3): {tier: {priority?,
    # cap_weight?, max_wait_seconds?}}; NULL = the factory defaults
    tiers = Column(JSON)
    version = Column(Integer, nullable=False, default=0)
    updated_by = Column(String(36))
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class EngineUsage(Base):
    """
    The ledger: one row per attempt to run one item on one engine (kind=job), plus
    idle tails, probes and benchmarks. Reserved at placement, settled at the end.
    """
    __tablename__ = "engine_usage"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    kind = Column(_enum("usage_kind", "job", "idle_tail", "probe", "benchmark"), nullable=False, default="job")
    engine_id = Column(String(36), ForeignKey("engines.id", ondelete="RESTRICT"), nullable=False)
    feature = Column(String(40), nullable=False)
    subject_type = Column(_enum("usage_subject_type", "job", "page", "vision_request"))
    subject_id = Column(String(64))
    attempt = Column(Integer)
    job_id = Column(String(36))  # no FK: the cost history outlives deleted jobs
    user_id = Column(String(36))
    period_start = Column(Date, nullable=False)
    status = Column(
        _enum("usage_status", "reserved", "spawning", "running", "settled", "released"),
        nullable=False, default="reserved",
    )
    outcome = Column(_enum("usage_outcome", "succeeded", "failed", "cancelled", "lost"))
    counts_toward_attempts = Column(Boolean, nullable=False, default=True)
    placed_by = Column(_enum("usage_placed_by", "dispatcher", "watchdog", "fallback", "cli"))
    dispatch_epoch = Column(BigInteger)
    gpu_type = Column(String(32))
    executions_per_worker = Column(SmallInteger)
    container_id = Column(String(128))
    segment_start = Column(Micros)  # idle_tail only
    exec_started_at = Column(Micros)
    exec_ended_at = Column(Micros)
    shared_seconds = Column(Numeric(12, 3))
    cold_start_seconds = Column(Numeric(9, 3))
    estimated_usd = Column(Money, nullable=False, default=0)
    reserved_usd = Column(Money, nullable=False, default=0)
    actual_usd = Column(Money)
    cost_basis = Column(_enum("usage_cost_basis", "measured", "reported", "shared", "reserved"))
    reported_seconds = Column(Numeric(12, 3))
    measured_seconds = Column(Numeric(12, 3))
    rate_usd_per_s = Column(Rate, nullable=False, default=0)
    price_snapshot = Column(JSON)
    units = Column(JSON)
    fingerprint = Column(String(64))
    attempt_key = Column(String(36))
    provider_call_id = Column(String(128))
    holder = Column(String(128))
    heartbeat_at = Column(Micros)
    published_at = Column(Micros)
    spawned_at = Column(Micros)
    deadline_at = Column(Micros)
    output_persisted_at = Column(Micros)
    republish_count = Column(Integer, nullable=False, default=0)
    error_code = Column(String(32))
    error_detail = Column(Text)  # redacted
    created_at = Column(Micros, default=datetime.utcnow, nullable=False)
    finished_at = Column(Micros)
    # Tier of the item this attempt ran (spec 0025) and the weight its spend has on
    # the user's remote cap. server_default: an INSERT from an older image still works
    service_tier = Column(String(16), nullable=False, default="standard", server_default="standard")
    cap_weight = Column(Numeric(6, 3), nullable=False, default=1, server_default="1")

    __table_args__ = (
        UniqueConstraint("subject_type", "subject_id", "attempt", name="uq_usage_subject_attempt"),
        UniqueConstraint("container_id", "kind", "segment_start", name="uq_usage_container_segment"),
        Index("ix_usage_engine_period_status", "engine_id", "period_start", "status"),
        Index("ix_usage_engine_feature_kind_status", "engine_id", "feature", "kind", "status"),
        Index("ix_usage_speed_key", "engine_id", "feature", "gpu_type", "executions_per_worker", "status", "finished_at"),
        Index("ix_usage_container", "container_id"),
        Index("ix_usage_status_heartbeat", "status", "heartbeat_at"),
        Index("ix_usage_user_period", "user_id", "period_start"),
        Index("ix_usage_job", "job_id"),
        # Admin execution stats: a period of one feature (alembic a8e20028c9f5; created at boot too)
        Index("ix_usage_created_feature", "created_at", "feature"),
        # Previous item of the same container, for the per-container split of flex
        # bursts (spec 0025 CA15; alembic c3f30030a1b2, created at boot too)
        Index("ix_usage_container_exec_end", "container_id", "exec_ended_at"),
    )


class JobDispatch(Base):
    """The durable backlog: one row per routed item waiting for, or placed on, an engine"""
    __tablename__ = "job_dispatches"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    feature = Column(String(40), nullable=False)
    subject_type = Column(_enum("dispatch_subject_type", "job", "page", "vision_request"), nullable=False)
    subject_id = Column(String(64), nullable=False)
    job_id = Column(String(36))
    user_id = Column(String(36))
    remote_allowed = Column(Boolean, nullable=False, default=False)
    state = Column(
        _enum("dispatch_state", "probing", "waiting", "assigned", "running", "done", "failed", "bypassed"),
        nullable=False, default="probing",
    )
    version = Column(Integer, nullable=False, default=0)
    priority = Column(SmallInteger, nullable=False, default=5)
    not_before = Column(Micros)
    placements = Column(Integer, nullable=False, default=0)
    job_failures = Column(Integer, nullable=False, default=0)
    skip_count = Column(Integer, nullable=False, default=0)
    blocked_engine_id = Column(String(36))
    # When the item reserved blocked_engine_id: a reservation that has not placed it
    # within RESERVATION_MAX_SECONDS is released (workers/engines/dispatcher.py)
    blocked_at = Column(Micros)
    solo = Column(Boolean, nullable=False, default=False)
    exclude_engines = Column(JSON, nullable=False, default=list)  # [{engine_id, until}]
    payload = Column(JSON, nullable=False, default=dict)  # per-feature allowlisted schema, never secrets
    media_seconds = Column(Numeric(12, 3))
    media_bytes = Column(BigInteger)
    usage_id = Column(BigInteger)
    engine_id = Column(String(36))
    placed_step = Column(SmallInteger)
    place_reason = Column(String(64))
    enqueued_at = Column(Micros, default=datetime.utcnow, nullable=False)
    unplaceable_since = Column(Micros)
    assigned_at = Column(Micros)
    error_code = Column(String(32))
    # standard | priority | flex (spec 0025): the job's applied tier, recorded at
    # submit; `priority` above is derived from it (3/5/7)
    service_tier = Column(String(16), nullable=False, default="standard", server_default="standard")
    updated_at = Column(Micros, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("subject_type", "subject_id", name="uq_dispatch_subject"),
        Index("ix_dispatch_feature_state_order", "feature", "state", "priority", "enqueued_at"),
        Index("ix_dispatch_feature_state_remote_order", "feature", "state", "remote_allowed", "priority", "enqueued_at"),
        # Per-tier backlog counts and the per-tier sweeper (spec 0025; alembic c3f30030a1b2)
        Index("ix_dispatch_feature_state_tier", "feature", "state", "service_tier"),
    )


class DispatcherLease(Base):
    """Single row: who places items now, and the epoch every placement is fenced by"""
    __tablename__ = "dispatcher_lease"

    id = Column(SmallInteger, primary_key=True, default=1)
    epoch = Column(BigInteger, nullable=False, default=0)
    holder = Column(String(128))
    holder_kind = Column(_enum("lease_holder_kind", "dispatcher", "watchdog"))
    renewed_at = Column(Micros)
    dispatcher_seen_at = Column(Micros)


class EngineFeatureState(Base):
    """Per engine and feature: since when it is full, temporary capacity penalties"""
    __tablename__ = "engine_feature_state"

    engine_id = Column(String(36), ForeignKey("engines.id", ondelete="CASCADE"), primary_key=True)
    feature = Column(String(40), primary_key=True)
    full_since = Column(Micros)
    capacity_penalty = Column(Integer, nullable=False, default=0)
    penalty_until = Column(Micros)
    alive_below_configured_since = Column(Micros)
    # Last time the dispatcher saw a live local worker of this feature; with none for
    # local_unhealthy_after_seconds the local binding is unhealthy (spec 0003, 4.6.7)
    workers_seen_at = Column(Micros)
    # The feature's own health on a remote engine (shared.engines.feature_health): a
    # feature other than transcription counts its failures and is blocked here, not
    # on the engine row, so one app's trouble never takes the account off the other
    consecutive_failures = Column(Integer, nullable=False, default=0)
    unhealthy_until = Column(Micros)
    unhealthy_reason = Column(String(1000))
    updated_at = Column(Micros, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AdminAudit(Base):
    """Every admin change to engines, routes, budgets and credentials (never secret values)"""
    __tablename__ = "admin_audit"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    actor_user_id = Column(String(36))
    auth_method = Column(_enum("audit_auth_method", "jwt", "cli"), nullable=False)
    ip = Column(String(45))
    action = Column(String(64), nullable=False)
    target_type = Column(String(32), nullable=False)
    target_id = Column(String(64), nullable=False)
    before = Column(JSON)
    after = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (Index("ix_audit_target", "target_type", "target_id", "created_at"),)


class LiveSession(Base):
    """Connection facts; ownership/location/results remain on Job."""
    __tablename__ = 'live_sessions'
    __table_args__ = (Index('ix_live_sessions_state_audio', 'state', 'last_audio_at'), _UTF8MB4_TABLE)
    job_id = Column(String(36), ForeignKey('jobs.id', ondelete='CASCADE'), primary_key=True)
    state = Column(String(20), nullable=False, default='created')
    backend = Column(String(40), nullable=False)
    model = Column(String(255), nullable=False)
    language = Column(String(12), nullable=False)
    sample_rate = Column(Integer, nullable=False, default=16000)
    worker_id = Column(String(100), nullable=False)
    generation = Column(BigInteger, nullable=False)
    audio_samples = Column(BigInteger, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    connected_at = Column(DateTime)
    last_audio_at = Column(DateTime)
    ended_at = Column(DateTime)
    error_code = Column(String(100))

# Spec 0007: explicit migration; SDK-free control models share this metadata.
from shared.engine_control.models import (RuntimeProfile, ControlResource, OperationPlan,
    EngineOperation, OperationEvent, OperationOutbox, ControlAdmission, ControlHost)  # noqa: E402,F401
from shared.access.models import (
    ExecutionProfile,
    ExecutionRevision,
    AccessPolicy,
    PolicyRevision,
    RoleGrant,
    AuthorizationEpoch,
    EngineAttributes,
    ResourceScope,
    EffectAdmission,
    LegacyRequest,
    ServicePrincipal,
)  # noqa: E402,F401


class JobConfiguration(Base):
    """Durable request independently of queue messages and cache retention."""
    __tablename__ = 'job_configurations'
    job_id = Column(String(36), ForeignKey('jobs.id', ondelete='CASCADE'), primary_key=True)
    operation = Column(String(50), nullable=False)
    provider = Column(String(100), nullable=True)
    model = Column(String(500), nullable=True)
    options = Column(JSON, nullable=False)
    fingerprint = Column(String(64), nullable=False, index=True)
    job = relationship('Job', back_populates='configuration_row')


class DatalakeConnection(Base):
    """User-owned storage account. Credentials are encrypted, never serialized."""
    __tablename__ = "datalake_connections"
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(150), nullable=False)
    provider = Column(String(20), nullable=False)
    config = Column(JSON, nullable=False, default=dict)
    credentials_encrypted = Column(LargeBinary, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class JobDatalakeExport(Base):
    """Chosen destination and durable delivery state, separate from inference."""
    __tablename__ = "job_datalake_exports"
    job_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    connection_id = Column(String(36), ForeignKey("datalake_connections.id", ondelete="RESTRICT"), nullable=False, index=True)
    bucket = Column(String(255), nullable=False)
    prefix = Column(String(1000), nullable=False, default="")
    status = Column(String(20), nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(String(255))
    snapshot_path = Column(String(500))
    objects = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)
    completed_at = Column(DateTime)


class JobDatalakePartition(Base):
    """Immutable delivery layout and submission metadata; old exports need no row."""
    __tablename__ = "job_datalake_partitions"
    job_id = Column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    strategy = Column(JSON, nullable=False)
    context = Column(JSON, nullable=False)
    values = Column(JSON, nullable=False, default=dict)
    partitions = Column(JSON, nullable=False, default=dict)
    layout_id = Column(String(40), nullable=False)
    resolved_path = Column(String(1024), nullable=False)
    dataset_path = Column(String(1024))
    schema_path = Column(String(1024))


class ImageAnalysisRun(Base):
    __tablename__ = 'image_analysis_runs'
    job_id = Column(String(36), ForeignKey('jobs.id', ondelete='CASCADE'), primary_key=True)
    options = Column(JSON, nullable=False)
    source_path = Column(String(500), nullable=False)
    deadline_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(20), nullable=False, default='pending')
    holder = Column(String(36))
    fence = Column(Integer, nullable=False, default=0)
    lease_until = Column(DateTime)
    calls_started = Column(Integer, nullable=False, default=0)
    profile = Column(String(30), nullable=False, default='image-full-v1')
    calls_by_provider = Column(JSON, nullable=False, default=dict)
    faces_resolved = Column(Boolean, nullable=False, default=False)
    resolved = Column(Boolean, nullable=False, default=False)
    resolved_inputs = Column(JSON, nullable=False, default=dict)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    dispatch_after = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    dispatch_attempts = Column(Integer, nullable=False, default=0)
    usage_id = Column(BigInteger)
    task_id = Column(String(36))
    width = Column(Integer, nullable=False, default=0)
    height = Column(Integer, nullable=False, default=0)
    preview_path = Column(String(500))
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ImageAnalysisStep(Base):
    __tablename__ = 'image_analysis_steps'
    __table_args__ = (UniqueConstraint('job_id', 'step_id', name='uq_image_analysis_step'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(36), ForeignKey('jobs.id', ondelete='CASCADE'), nullable=False, index=True)
    step_id = Column(String(80), nullable=False)
    task = Column(String(60), nullable=False)
    step_kind = Column(String(20), nullable=False, default='florence')
    provider = Column(String(30), nullable=False, default='florence')
    input = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default='pending')
    attempts = Column(Integer, nullable=False, default=0)
    result_path = Column(String(500))
    result_hash = Column(String(64))
    reason_code = Column(String(100))
    duration_ms = Column(Integer, nullable=False, default=0)


class ImageAnalysisSubmission(Base):
    __tablename__ = 'image_analysis_submissions'
    __table_args__ = (UniqueConstraint('user_id', 'key_hash', name='uq_image_analysis_submission'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(36), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    key_hash = Column(String(64), nullable=False)
    request_hash = Column(String(64), nullable=False)
    job_id = Column(String(36), nullable=True, index=True)  # the latest attempt's job
    # Attempts of this key: a FAILED job lets the same key start attempt+1 (a new
    # job; job_id moves to it by compare-and-set on (id, attempt, job_id))
    attempt = Column(Integer, nullable=False, default=1, server_default='1')
    deleted_at = Column(DateTime, index=True)
    purge_after = Column(DateTime)
    purged_at = Column(DateTime)

# Spec 0014: explicit additive migration (shared/iam/migration.py).
from shared.iam.models import IamBinding  # noqa: E402,F401

# The completion-webhook listener on every Session (imports Job from this module)
import shared.webhooks  # noqa: E402,F401


# ============================================================================
# Per-user statistics rollup (GET /admin/users/{user_id}/stats)
# ============================================================================
#
# Derived data only: everything here can be rebuilt from jobs, job_configurations,
# job_dispatches, live_sessions and engine_usage (scripts/backfill_user_stats.py).
# `day` is a local day of America/Sao_Paulo. No foreign key to users (as
# engine_usage): a deleted user leaves harmless rows behind. Written by
# shared/user_stats_rollup.py (beat every 30 min, forced refresh, backfill) and read by
# shared/user_stats_read.py. Empty text ('') stands for "none" in key columns, which
# cannot be NULL.


class UserStatsDaily(Base):
    """Jobs of one user and local day per kind, operation, status, origin, tier and project"""
    __tablename__ = "user_stats_daily"
    __table_args__ = (_UTF8MB4_TABLE,)

    user_id = Column(String(36), primary_key=True)
    day = Column(Date, primary_key=True)
    kind = Column(String(16), primary_key=True)  # document | transcription | image
    operation = Column(String(24), primary_key=True)  # admin_user_stats.classify_operation
    status = Column(String(16), primary_key=True)  # API name: queued | processing | partial | completed | ...
    source_type = Column(String(50), primary_key=True)  # NULL -> 'unknown'
    service_tier = Column(String(16), primary_key=True)  # NULL -> 'standard'
    project_id = Column(String(36), primary_key=True)  # '' = no project
    jobs = Column(Integer, nullable=False, default=0)
    bytes = Column(BigInteger, nullable=False, default=0)
    bytes_known_jobs = Column(Integer, nullable=False, default=0)
    pages = Column(BigInteger, nullable=False, default=0)
    media_seconds = Column(Numeric(16, 3), nullable=False, default=0)
    media_known_jobs = Column(Integer, nullable=False, default=0)
    live_seconds = Column(Numeric(16, 3), nullable=False, default=0)


class UserStatsDurationDaily(Base):
    """Histogram of the durations of one user's COMPLETED jobs per local day and kind (fixed buckets)"""
    __tablename__ = "user_stats_duration_daily"
    __table_args__ = (_UTF8MB4_TABLE,)

    user_id = Column(String(36), primary_key=True)
    day = Column(Date, primary_key=True)
    kind = Column(String(16), primary_key=True)
    measure = Column(String(9), primary_key=True)  # total (created -> completed) | execution (started -> completed)
    bucket = Column(SmallInteger, primary_key=True)  # index into user_stats_rollup.DURATION_BOUNDS
    jobs = Column(Integer, nullable=False, default=0)
    seconds_sum = Column(BigInteger, nullable=False, default=0)
    seconds_min = Column(BigInteger, nullable=False, default=0)
    seconds_max = Column(BigInteger, nullable=False, default=0)


class UserStatsEngineDaily(Base):
    """One user's engine ledger rows (kind=job) per local day of created_at"""
    __tablename__ = "user_stats_engine_daily"
    __table_args__ = (_UTF8MB4_TABLE,)

    user_id = Column(String(36), primary_key=True)
    day = Column(Date, primary_key=True)
    feature = Column(String(40), primary_key=True)
    service_tier = Column(String(16), primary_key=True)
    engine_id = Column(String(36), primary_key=True)  # slug and adapter come from engines at read time
    status = Column(String(10), primary_key=True)
    outcome = Column(String(10), primary_key=True)  # '' without outcome
    error_code = Column(String(32), primary_key=True)  # settled + failed/lost only (NULL -> 'UNKNOWN'); '' otherwise
    attempts = Column(Integer, nullable=False, default=0)
    settled_usd = Column(Numeric(18, 6), nullable=False, default=0)
    in_flight_usd = Column(Numeric(18, 6), nullable=False, default=0)


class UserStatsDay(Base):
    """
    State of one user's local day in the rollup: what is still open (recomputed every
    run until it closes) and an explicit mark (dirty_at) left by a change the
    windows cannot see (a closed job retried or deleted).
    """
    __tablename__ = "user_stats_days"
    __table_args__ = (Index("ix_user_stats_days_dirty", "dirty_at"), _UTF8MB4_TABLE)

    user_id = Column(String(36), primary_key=True)
    day = Column(Date, primary_key=True)
    jobs = Column(Integer, nullable=False, default=0, server_default="0")
    open_jobs = Column(Integer, nullable=False, default=0, server_default="0")  # pending + processing
    open_attempts = Column(Integer, nullable=False, default=0, server_default="0")  # ledger in flight
    dirty_at = Column(Micros, nullable=True)
    computed_at = Column(Micros, nullable=True)  # NULL: marked, never computed


class UserStatsState(Base):
    """Per user: first/last activity, when the rollup was last known complete, backfill progress"""
    __tablename__ = "user_stats_state"
    __table_args__ = (_UTF8MB4_TABLE,)

    user_id = Column(String(36), primary_key=True)
    first_job_at = Column(DateTime, nullable=True)
    last_job_at = Column(DateTime, nullable=True)
    # Every job created before this instant is in the rollup ("atualizado em" on the page)
    computed_at = Column(Micros, nullable=True)
    backfill_cursor = Column(Date, nullable=True)  # last local day the backfill wrote
    backfill_completed_at = Column(Micros, nullable=True)  # NULL: history still being computed


USER_STATS_TABLES = (UserStatsDaily.__table__, UserStatsDurationDaily.__table__, UserStatsEngineDaily.__table__,
                     UserStatsDay.__table__, UserStatsState.__table__)
