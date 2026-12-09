/**
 * The `routes set` line that recreates a route, and the tier values a route
 * applies (spec 0003, service tiers spec 0025). Mirrors backend/shared/engines/routing.py:
 * parse_step / parse_tier for the text, TIER_CAP_WEIGHT / TIER_MAX_WAIT_SECONDS and
 * RouteSnapshot.cap_weight / tier_wait_limit_seconds for the values.
 *
 * Type imports only: tests/route-command.test.cjs transpiles this file on its own.
 */
import type { ExplicitRoute, RouteStep, RouteTier, TierRule } from "@/types/compute";

/** routing.DEFAULT_MAX_WAIT_SECONDS: a route without max_wait_seconds fails items after 6 h. */
export const DEFAULT_MAX_WAIT_SECONDS = 6 * 3600;

export const ROUTE_TIERS: RouteTier[] = ["priority", "standard", "flex"];
/** The tiers a step's tier_rules may override (standard's rules are the step's base `when`). */
export const RULE_TIERS: ("priority" | "flex")[] = ["priority", "flex"];

/** routing.TIER_CAP_WEIGHT: the factory weight of a tier's spend on the user's remote limit. */
export const TIER_CAP_WEIGHT: Record<RouteTier, number> = { priority: 2, standard: 1, flex: 1 };
/** routing.TIER_MAX_WAIT_SECONDS: flex waits up to 12 h; the others take the route's limit. */
export const FLEX_MAX_WAIT_SECONDS = 43_200;

type TierValues = Pick<ExplicitRoute, "tiers" | "max_wait_seconds">;

/** A tier's cap_weight on this route, and whether it is the factory value. */
export function tierCapWeight(route: TierValues, tier: RouteTier): { value: number; isDefault: boolean } {
  const set = route.tiers?.[tier]?.cap_weight;
  if (set === null || set === undefined || set === "") return { value: TIER_CAP_WEIGHT[tier], isDefault: true };
  return { value: Number(set), isDefault: false };
}

/** How long an item of `tier` may wait on this route, and whether it is the factory value. */
export function tierMaxWait(route: TierValues, tier: RouteTier): { seconds: number; isDefault: boolean } {
  const set = route.tiers?.[tier]?.max_wait_seconds;
  if (set) return { seconds: set, isDefault: false };
  if (tier === "flex") return { seconds: FLEX_MAX_WAIT_SECONDS, isDefault: true };
  return { seconds: route.max_wait_seconds || DEFAULT_MAX_WAIT_SECONDS, isDefault: !route.max_wait_seconds };
}

/** Whether the route or any of its steps sets something per tier. */
export function routeHasTierConfig(route: Pick<ExplicitRoute, "tiers" | "steps">): boolean {
  const hasRouteTiers = !!route.tiers && Object.values(route.tiers).some((v) => v && Object.keys(v).length > 0);
  return hasRouteTiers || route.steps.some((s) => !!s.tiers?.length || !!s.tier_rules && Object.keys(s.tier_rules).length > 0);
}

/** "rule.<tier>.<name>=N" options of one tier's rule, as parse_step reads them. */
function ruleOptions(tier: string, rule: TierRule): string[] {
  const opts: string[] = [];
  if (rule.when?.min_wait_seconds != null) opts.push(`rule.${tier}.min_wait=${rule.when.min_wait_seconds}`);
  if (rule.when?.min_backlog != null) opts.push(`rule.${tier}.min_backlog=${rule.when.min_backlog}`);
  if (rule.remote_queue_ahead != null) opts.push(`rule.${tier}.remote_queue_ahead=${rule.remote_queue_ahead}`);
  return opts;
}

function stepOptions(step: RouteStep): string[] {
  const opts = [step.engines.map((e) => e.slug ?? e.id).join(",")];
  if (step.group_strategy === "fill_first") opts.push("fill_first");
  if (step.when?.min_wait_seconds) opts.push(`min_wait=${step.when.min_wait_seconds}`);
  if (step.when?.min_backlog) opts.push(`min_backlog=${step.when.min_backlog}`);
  if (step.scale_out_after_seconds) opts.push(`scale_out=${step.scale_out_after_seconds}`);
  if (step.spend_cap) opts.push(`cap=${step.spend_cap.usd}/${step.spend_cap.window}`);
  if (step.tiers?.length) opts.push(`tiers=${step.tiers.join(",")}`);
  for (const tier of RULE_TIERS) {
    const rule = step.tier_rules?.[tier];
    if (rule) opts.push(...ruleOptions(tier, rule));
  }
  return opts;
}

/**
 * The `routes set` line that would recreate this route as it is now. `routes set`
 * replaces the whole route, so the tiers and per-tier rules are part of it: a pasted
 * line without them would drop them.
 */
export function routeSetCommand(cli: string, route: ExplicitRoute): string {
  const parts = [`${cli} routes set ${route.feature}`];
  for (const step of route.steps) {
    const opts = stepOptions(step);
    const text = opts.join(" ");
    parts.push(`--step ${opts.length > 1 ? `"${text}"` : text}`);
  }
  if (route.max_attempts !== 3) parts.push(`--max-attempts ${route.max_attempts}`);
  if (route.dispatcher_fallback !== "local_direct") parts.push(`--fallback ${route.dispatcher_fallback}`);
  if (route.on_no_engine === "fail") parts.push(`--on-no-engine fail --fail-after ${route.fail_after_seconds ?? 3600}`);
  if (route.max_wait_seconds != null) parts.push(`--max-wait ${route.max_wait_seconds}`);
  for (const tier of ROUTE_TIERS) {
    const settings = route.tiers?.[tier];
    if (!settings) continue;
    const opts: string[] = [];
    if (settings.cap_weight != null && settings.cap_weight !== "") opts.push(`cap_weight=${settings.cap_weight}`);
    if (settings.max_wait_seconds != null) opts.push(`max_wait=${settings.max_wait_seconds}`);
    if (opts.length) parts.push(`--tier "${tier} ${opts.join(" ")}"`);
  }
  return parts.join(" ");
}
