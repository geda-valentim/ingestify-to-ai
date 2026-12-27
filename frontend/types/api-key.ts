/** API keys (`/api-keys`). */
import type { ProjectRef, ServiceTier } from "./api";

/** What a scoped key may do (spec 0028). No scope = the whole account, as every older key. */
export type APIKeyScope = "transcription";

export interface APIKeyCreate {
  name: string;
  expires_in_days?: number | null;
  /** Bind the key to a project by name (get-or-add). Exclusive with `project_id`. */
  project?: string;
  /** Bind the key to an existing project. Exclusive with `project`. */
  project_id?: string;
  /** Tier of this key's requests that send `auto` (or nothing); null = standard. priority needs the permission. */
  default_service_tier?: ServiceTier | null;
  /** Left out for a full-access key. Cannot be changed after the key is created. */
  scope?: APIKeyScope;
}

/** `PATCH /api-keys/{id}`: rebind (or, with `null`, unbind) the key's project; fields left out are not changed. */
export interface APIKeyUpdate {
  project_id?: string | null;
  /** Spec 0025: the key's default tier (null = standard); writing priority needs the permission. */
  default_service_tier?: ServiceTier | null;
}

export interface APIKeyResponse {
  id: string;
  name: string;
  api_key: string;
  expires_at?: string | null;
  created_at: string;
  project?: ProjectRef | null;
  default_service_tier?: ServiceTier | null;
  /** Absent (older API) or null = full access. A string: the API may know scopes this build does not. */
  scope?: string | null;
}

export interface APIKeyInfo {
  id: string;
  name: string;
  last_used_at?: string | null;
  expires_at?: string | null;
  is_active: boolean;
  created_at: string;
  /** Where this key's uploads go when the request names no project. */
  project?: ProjectRef | null;
  default_service_tier?: ServiceTier | null;
  /**
   * Absent (older API) or null = full access. A string: the API may know scopes this build does not.
   * "unknown": the API could not read the scope and refuses the key.
   */
  scope?: string | null;
}
