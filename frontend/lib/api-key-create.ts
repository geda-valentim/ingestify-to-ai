/**
 * The form that creates an API key: what was typed, what is wrong with it, and the request.
 *
 * Type imports only: tests/api-key-create.test.cjs transpiles this file on its own.
 */
import type { APIKeyCreate, APIKeyScope } from "@/types/api-key";

/** Same limits as the API (`APIKeyCreate`). */
export const MAX_KEY_NAME_LENGTH = 100;
export const MIN_EXPIRY_DAYS = 1;
export const MAX_EXPIRY_DAYS = 365;

export interface ApiKeyDraft {
  name: string;
  /** The raw text of the field: parseInt would read "1.5" as 1. */
  expiry: string;
  /** null = full access. */
  scope: APIKeyScope | null;
  /** An existing project (`id` set) or the name of one to create. */
  project: { id: string | null; name: string } | null;
}

export const EMPTY_API_KEY_DRAFT: ApiKeyDraft = { name: "", expiry: "30", scope: null, project: null };

/** The lifetime typed, or null when it is not a whole number of days within the API limits. */
export function parseExpiryDays(text: string): number | null {
  if (!/^\d+$/.test(text)) return null;
  const days = Number(text);
  return days >= MIN_EXPIRY_DAYS && days <= MAX_EXPIRY_DAYS ? days : null;
}

/** What to say under the lifetime field, or null when it is valid. */
export function expiryError(text: string): string | null {
  return parseExpiryDays(text) === null
    ? `Enter a whole number of days from ${MIN_EXPIRY_DAYS} to ${MAX_EXPIRY_DAYS}`
    : null;
}

/**
 * Body of `POST /api-keys`, or null while the form cannot be sent. There is no request
 * without `expires_in_days`: the API reads an absent one as "never expires".
 */
export function buildApiKeyRequest({ name, expiry, scope, project }: ApiKeyDraft): APIKeyCreate | null {
  const days = parseExpiryDays(expiry);
  if (!name || days === null) return null;
  return {
    name,
    expires_in_days: days,
    ...(scope ? { scope } : {}),
    ...(project ? (project.id ? { project_id: project.id } : { project: project.name }) : {}),
  };
}

/**
 * Whether the API created a broader key than the one asked for. An API that does not know
 * scopes ignores the field and answers with a full-access key: never present it as limited.
 */
export function isScopeIgnored(asked: APIKeyScope | null | undefined, created: { scope?: string | null }): boolean {
  return !!asked && created.scope !== asked;
}

/**
 * Whether the project field only found out that the new name typed already exists. The
 * user changed nothing, so what the form shows about the last attempt still holds.
 */
export function isProjectFound(before: ApiKeyDraft["project"], after: ApiKeyDraft["project"] | undefined): boolean {
  const same = (name: string) => name.trim().toLowerCase();
  return !!before && !!after && before.id === null && after.id !== null && same(before.name) === same(after.name);
}
