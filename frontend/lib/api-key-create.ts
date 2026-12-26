import type { LocationChoice } from "@/components/projects/location-combobox";
import type { APIKeyCreate } from "@/types/api";

/** Lifetime the form starts with, as typed in the field. */
export const DEFAULT_EXPIRY_DAYS = "30";
/** Same limits as the API (`APIKeyCreate.expires_in_days`). */
export const MIN_EXPIRY_DAYS = 1;
export const MAX_EXPIRY_DAYS = 365;

/**
 * The lifetime typed in the field, or null when it is not a whole number of days
 * within the API limits. Takes the raw text: parseInt would read "1.5" as 1.
 */
export function parseExpiryDays(text: string): number | null {
  if (!/^\d+$/.test(text)) return null;
  const days = Number(text);
  return days >= MIN_EXPIRY_DAYS && days <= MAX_EXPIRY_DAYS ? days : null;
}

/**
 * Body of `POST /api-keys`, or null when the lifetime is invalid. There is no
 * request without `expires_in_days`: the API reads an absent one as "never expires".
 */
export function buildApiKeyRequest(
  name: string,
  expiryText: string,
  project: LocationChoice | null
): APIKeyCreate | null {
  const days = parseExpiryDays(expiryText);
  if (days === null) return null;
  return {
    name,
    expires_in_days: days,
    ...(project ? (project.id ? { project_id: project.id } : { project: project.name }) : {}),
  };
}
