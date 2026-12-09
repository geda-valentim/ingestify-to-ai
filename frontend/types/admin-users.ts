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
