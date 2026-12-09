/**
 * Service tiers (spec 0025): what the upload form sends and how a job's tier reads.
 *
 * Type imports only: tests/service-tier.test.cjs transpiles this file on its own.
 */
import type { RequestedServiceTier, ServiceTier } from "@/types/api";

export const PRIORITY_PERMISSION = "engines.service_tier.priority";

export const SERVICE_TIER_LABELS: Record<RequestedServiceTier, string> = {
  auto: "Default",
  standard: "Standard",
  priority: "Priority",
  flex: "Flex",
};

/**
 * The form fields a request adds for its tier. `auto` (or nothing) adds none, so a
 * request where the user left the default is the same request as before tiers.
 *
 * `waitsByDefault`: the endpoint answers synchronously unless told otherwise
 * (/images/describe and /images/ocr default to wait=true). The API refuses flex
 * with wait=true (422 SERVICE_TIER_REQUIRES_ASYNC), so flex there also sends
 * wait=false: the job is followed on its page, as every other upload already is.
 */
export function serviceTierFields(
  tier: RequestedServiceTier | null | undefined,
  { waitsByDefault = false }: { waitsByDefault?: boolean } = {},
): [string, string][] {
  if (!tier || tier === "auto") return [];
  const fields: [string, string][] = [["service_tier", tier]];
  if (tier === "flex" && waitsByDefault) fields.push(["wait", "false"]);
  return fields;
}

/** Whether the viewer may pick priority: the same permission the API checks (admins hold it). */
export function canRequestPriority(
  user: { is_admin?: boolean | null; permissions?: string[] | null } | null | undefined,
): boolean {
  return !!user && (!!user.is_admin || !!user.permissions?.includes(PRIORITY_PERMISSION));
}

/** A stored tier as it reads: null (jobs from before spec 0025) and anything unknown are standard. */
export function effectiveServiceTier(value: string | null | undefined): ServiceTier {
  return value === "priority" || value === "flex" ? value : "standard";
}

/**
 * Whether a job row shows a tier badge. Standard is every job while tiers are off on
 * the server, so the list badges only the tiers that change how a job is scheduled.
 */
export function showsServiceTierBadge(value: string | null | undefined): boolean {
  return effectiveServiceTier(value) !== "standard";
}

/**
 * The note for a created job whose applied tier is not the one picked: tiers off on
 * the server (everything runs as standard), or a duplicate that kept its own tier.
 * Null when nothing was picked or the server applied what was asked.
 */
export function appliedTierNote(
  requested: RequestedServiceTier | null | undefined,
  applied: string | null | undefined,
): string | null {
  if (!requested || requested === "auto" || !applied || applied === requested) return null;
  return `Runs as ${SERVICE_TIER_LABELS[effectiveServiceTier(applied)].toLowerCase()} (asked for ${requested})`;
}
