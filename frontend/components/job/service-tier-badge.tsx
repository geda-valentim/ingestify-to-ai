import { Gauge } from "lucide-react";
import { cn } from "@/lib/utils";
import { SERVICE_TIER_LABELS, effectiveServiceTier } from "@/lib/service-tier";

const TIER_TITLES = {
  priority: "Priority service tier: placed before standard and flex work",
  standard: "Standard service tier",
  flex: "Flex service tier: lower cost, runs after priority and standard work and may wait up to 12 h",
} as const;

const TIER_CLASSES = {
  priority: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  standard: "border-border bg-muted/60 text-muted-foreground",
  flex: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
} as const;

/**
 * A job's service tier (spec 0025). `null` (jobs from before tiers) reads standard.
 * `compact` is the job list's size: it sits among the row's small metadata.
 */
export function ServiceTierBadge({ tier, compact = false }: { tier: string | null | undefined; compact?: boolean }) {
  const value = effectiveServiceTier(tier);
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border font-medium",
        compact ? "px-1.5 py-0.5 text-[11px]" : "px-2.5 py-0.5 text-xs",
        TIER_CLASSES[value],
      )}
      title={TIER_TITLES[value]}
    >
      <Gauge className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span className="sr-only">Service tier: </span>
      {SERVICE_TIER_LABELS[value]}
    </span>
  );
}
