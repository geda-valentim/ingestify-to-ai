import type { IamBinding } from "@/types/iam";

/** GET /admin/users and /admin/users/{id} (spec 0024). Dates are naive UTC ISO-8601. */
export interface AdminUserSummary {
  id: string;
  username: string;
  email: string;
  is_active: boolean;
  is_admin: boolean;
  is_root: boolean;
  created_at: string | null;
  /** Active and not expired. */
  api_keys_active: number;
  projects_total: number;
  /** Top-level jobs only. */
  jobs_total: number;
  jobs_by_status: Record<string, number>;
  bytes_uploaded: number;
  pages_total: number;
  last_job_at: string | null;
  last_api_key_used_at: string | null;
  /** Remote (paid) engine spend, settled + reserved, in the current budget period (USD). */
  remote_spend_usd: number;
  /** The user's override of every route's per-user limit; null: each route's limit applies. */
  remote_spend_limit_usd: number | null;
}

/** One route with a remote engine, as it applies to the user. */
export interface RemoteSpendFeature {
  feature: string;
  route_limit_usd: number | null;
  /** Effective limit: the override when set, else the route's; null: no per-user ceiling; 0: never remote. */
  limit_usd: number | null;
  limit_source: "user" | "route" | "none";
  remaining_usd: number | null;
}

/** GET/PUT /admin/users/{id}/remote-spend and GET /auth/me/remote-spend. */
export interface RemoteSpend {
  user_id: string;
  override_usd: number | null;
  /** First day of the remote engine's budget period (YYYY-MM-DD). */
  period_start: string;
  /** When it ends, naive UTC ISO-8601. */
  period_end: string;
  settled_usd: number;
  reserved_usd: number;
  /** settled + reserved: the figure compared with the limit before each remote run. */
  committed_usd: number;
  /**
   * committed_usd with each run multiplied by its service tier's cap_weight (spec 0025;
   * priority weighs 2 by default). With tiers on, the dispatcher compares this one with the limit.
   */
  committed_weighted_usd: number;
  features: RemoteSpendFeature[];
}

export type AdminUserSort = "created_at" | "last_job_at" | "jobs_total" | "bytes_uploaded";

export interface AdminUserListParams {
  q?: string;
  sort?: AdminUserSort;
  order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface AdminUserList {
  total: number;
  /** Jobs whose owner was deleted. */
  orphan_jobs: number;
  items: AdminUserSummary[];
}

export interface AdminUserApiKey {
  id: string;
  name: string | null;
  is_active: boolean;
  created_at: string | null;
  last_used_at: string | null;
  expires_at: string | null;
  expired: boolean;
  project_id: string | null;
}

export interface AdminUserProject {
  id: string;
  name: string;
  archived: boolean;
  created_at: string | null;
  folder_count: number;
  jobs_total: number;
}

export interface AdminUserDetail extends AdminUserSummary {
  remote_spend: RemoteSpend;
  api_keys: AdminUserApiKey[];
  projects: AdminUserProject[];
  usage: {
    by_source_type: Record<string, number>;
    last_30_days: { jobs: number; bytes: number; pages: number };
  };
  iam_bindings: IamBinding[];
}

// --- GET /admin/users/{id}/stats ------------------------------------------------------

export type StatsRefreshStatus = "idle" | "queued" | "running" | "failed";

/** A forced recomputation of one user's aggregates (POST/GET /admin/users/{id}/stats/refresh). */
export interface StatsRefreshState {
  state: StatsRefreshStatus;
  requested_at: string | null;
  started_at: string | null;
  error_code: "STATS_REFRESH_FAILED" | "STATS_REFRESH_TIMEOUT" | null;
  /** Every job created before this instant is in the aggregates. */
  computed_at: string | null;
}

export interface StatsRefreshRequested extends StatsRefreshState {
  /** true: one was already queued or running; nothing new was queued. */
  already_queued: boolean;
}

export type StatsGranularity = "day" | "month";
export type StatsKind = "document" | "transcription" | "image";

export interface AdminUserStatsParams {
  /** First local day, YYYY-MM-DD. */
  from?: string;
  /** Last local day, inclusive. */
  to?: string;
  granularity?: StatsGranularity;
}

/** Completed jobs only; exact mean, p50/p90 from a histogram (exact up to 10 s, within one bucket above). */
export interface StatsDuration {
  n: number;
  avg_seconds: number | null;
  p50_seconds: number | null;
  p90_seconds: number | null;
}

export interface StatsDurations {
  /** Created → completed (queue included). */
  total: StatsDuration;
  /** Started → completed (the last attempt). */
  execution: StatsDuration;
}

export interface AdminUserStatsKind {
  kind: StatsKind;
  jobs: number;
  by_status: Record<string, number>;
  bytes: number;
  pages: number;
  media_seconds: number;
  duration: StatsDurations;
}

export interface AdminUserStatsSeriesPoint {
  /** Local day (YYYY-MM-DD) or month (YYYY-MM). */
  bucket: string;
  jobs: number;
  completed: number;
  failed: number;
  by_kind: Record<StatsKind, number>;
  bytes: number;
  pages: number;
  remote_usd: number;
}

/** Aggregates of one user's top-level jobs in a period (never one row per job). */
export interface AdminUserStats {
  user_id: string;
  from: string;
  to: string;
  granularity: StatsGranularity;
  /** Always America/Sao_Paulo. */
  tz: string;
  /** Every job created before this instant (UTC) is in the aggregates; null: not computed yet. */
  computed_at: string | null;
  /** false: the user's older history is still being computed. */
  history_complete: boolean;
  /** Minutes between automatic recomputations. */
  interval_minutes: number;
  refresh: StatsRefreshState;
  lifetime: { jobs_total: number; first_job_at: string | null; last_job_at: string | null };
  totals: {
    jobs: number;
    by_status: Record<string, number>;
    success_rate: number | null;
    bytes: number;
    /** Jobs with a known size (URL and cloud sources have none). */
    bytes_known_jobs: number;
    pages: number;
    /** Routed transcriptions only. */
    media_seconds: number;
    media_seconds_known_jobs: number;
    transcription_jobs: number;
    live_seconds: number;
    duration: StatsDurations;
  };
  by_kind: AdminUserStatsKind[];
  by_operation: { kind: StatsKind; operation: string; jobs: number; completed: number; failed: number }[];
  by_source_type: Record<string, number>;
  by_service_tier: Record<string, number>;
  /** project_id null: jobs without a project. */
  by_project: { project_id: string | null; jobs: number }[];
  series: AdminUserStatsSeriesPoint[];
  /** The engine ledger (routed work only). */
  remote: {
    settled_usd: number;
    in_flight_usd: number;
    /** Settled attempts (as on Admin → Execuções). */
    attempts: number;
    /** Reserved or running attempts. */
    in_flight: number;
    succeeded: number;
    failed: number;
    failed_by_code: Record<string, number>;
    by_feature: { feature: string; settled_usd: number; attempts: number }[];
    by_engine: { engine: string; adapter_type: string; settled_usd: number; attempts: number }[];
    by_service_tier: Record<string, number>;
  };
  /** A job does not record its key: only keys whose last use falls in the period. */
  api_keys: { used_in_period: number };
}
