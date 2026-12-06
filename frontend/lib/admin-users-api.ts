import { controlRequest as request } from "./engine-control-api";
import type {
  AdminUserDetail,
  AdminUserList,
  AdminUserListParams,
  RemoteSpend,
} from "@/types/admin-users";

/**
 * User directory (spec 0024): reads need `platform.users.read`; the monthly remote
 * spend limit is the only write (`platform.users.update`, login session, audited).
 */
export const adminUsersApi = {
  list: (params: AdminUserListParams = {}) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    const qs = query.toString();
    return request<AdminUserList>(`/admin/users${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) =>
    request<AdminUserDetail>(`/admin/users/${encodeURIComponent(id)}`),
  /** null: back to each route's limit; 0: the user never runs remote. */
  setRemoteSpendLimit: (id: string, limitUsd: number | null) =>
    request<RemoteSpend>(`/admin/users/${encodeURIComponent(id)}/remote-spend`, "PUT", {
      remote_spend_limit_usd: limitUsd,
    }),
};
