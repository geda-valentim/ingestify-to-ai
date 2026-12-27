/** How an existing API key reads: its access and whether it still works. */
import type { APIKeyInfo, APIKeyScope } from "@/types/api-key";

export const API_KEY_SCOPE_LABELS: Record<APIKeyScope, string> = { transcription: "Transcription only" };

/** Absent or null is full access; a scope this build does not know is shown as it came, never as full access. */
export function apiKeyScopeLabel(scope: string | null | undefined): string {
  if (scope === null || scope === undefined) return "Full access";
  return Object.hasOwn(API_KEY_SCOPE_LABELS, scope) ? API_KEY_SCOPE_LABELS[scope as APIKeyScope] : `Scope: ${scope}`;
}

/** `expiresAt` as parsed from the API (null = never expires). */
export function isExpired(expiresAt: Date | null, now: Date): boolean {
  return expiresAt !== null && expiresAt.getTime() <= now.getTime();
}

/** "2 active API keys", plus how many no longer work. `parse` reads an API timestamp. */
export function apiKeyCountLabel(
  keys: Pick<APIKeyInfo, "is_active" | "expires_at">[],
  now: Date,
  parse: (value: string) => Date,
): string {
  const expired = keys.filter((key) => isExpired(key.expires_at ? parse(key.expires_at) : null, now)).length;
  const active = keys.filter(
    (key) => key.is_active && !isExpired(key.expires_at ? parse(key.expires_at) : null, now),
  ).length;
  return `${active} active API key(s)${expired ? `, ${expired} expired` : ""}`;
}
