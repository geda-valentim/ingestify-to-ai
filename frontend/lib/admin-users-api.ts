import { controlRequest as request } from "./engine-control-api";
import type {
  AdminUserDetail,
  AdminUserList,
  AdminUserListParams,
  AdminUserStats,
  AdminUserStatsParams,
  RemoteSpend,
  StatsRefreshRequested,
  StatsRefreshState,
} from "@/types/admin-users";

function queryString(params: object): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  const qs = query.toString();
  return qs ? `?${qs}` : "";
}

/**
 * User directory (spec 0024): reads need `platform.users.read`; the monthly remote
 * spend limit is the only write (`platform.users.update`, login session, audited).
 */
export const adminUsersApi = {
  list: (params: AdminUserListParams = {}) =>
    request<AdminUserList>(`/admin/users${queryString(params)}`),
  get: (id: string) =>
    request<AdminUserDetail>(`/admin/users/${encodeURIComponent(id)}`),
  /** Aggregates of the user's jobs in a period (at most 366 local days), recomputed every 30 min. */
  stats: (id: string, params: AdminUserStatsParams = {}) =>
    request<AdminUserStats>(`/admin/users/${encodeURIComponent(id)}/stats${queryString(params)}`),
  /** Queue a recomputation now; a second call while one is queued queues nothing. */
  refreshStats: (id: string) =>
    request<StatsRefreshRequested>(`/admin/users/${encodeURIComponent(id)}/stats/refresh`, "POST"),
  refreshState: (id: string) =>
    request<StatsRefreshState>(`/admin/users/${encodeURIComponent(id)}/stats/refresh`),
  /** null: back to each route's limit; 0: the user never runs remote. */
  setRemoteSpendLimit: (id: string, limitUsd: number | null) =>
    request<RemoteSpend>(`/admin/users/${encodeURIComponent(id)}/remote-spend`, "PUT", {
      remote_spend_limit_usd: limitUsd,
    }),
};
