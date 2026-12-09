"use client";

import { Label } from "@/components/ui/label";
import { useAuthStore } from "@/lib/store/auth";
import { SERVICE_TIER_LABELS, canRequestPriority } from "@/lib/service-tier";
import type { RequestedServiceTier } from "@/types/api";

const HINTS: Record<RequestedServiceTier, string> = {
  auto: "Standard: uploads from this page carry no API key default.",
  standard: "The usual queue.",
  priority: "Placed before standard and flex work; weighs more (×2 by default) against your cloud spend limit.",
  flex:
    "Lower priority: runs after standard and priority work and may wait up to 12 h. Always asynchronous: the result shows on the job page when it is ready.",
};

/**
 * The optional service tier of an upload (spec 0025). Priority needs
 * `engines.service_tier.priority` (admins hold it); without it the option is shown
 * disabled instead of letting the API answer 403. While tiers are off on the server
 * every job runs as standard, whatever is picked.
 */
export function ServiceTierField({
  id,
  value,
  onChange,
  disabled,
}: {
  id: string;
  value: RequestedServiceTier;
  onChange: (value: RequestedServiceTier) => void;
  disabled?: boolean;
}) {
  const user = useAuthStore((s) => s.user);
  const priorityAllowed = canRequestPriority(user);
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>Service tier (Optional)</Label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value as RequestedServiceTier)}
        disabled={disabled}
        aria-describedby={`${id}-hint`}
        className="h-10 w-full rounded-md border bg-background px-3 text-sm"
      >
        <option value="auto">{SERVICE_TIER_LABELS.auto}</option>
        <option value="standard">{SERVICE_TIER_LABELS.standard}</option>
        <option value="priority" disabled={!priorityAllowed && value !== "priority"}>
          {SERVICE_TIER_LABELS.priority}
          {priorityAllowed ? "" : " (needs permission)"}
        </option>
        <option value="flex">{SERVICE_TIER_LABELS.flex}</option>
      </select>
      <p id={`${id}-hint`} className="text-xs text-muted-foreground">
        {HINTS[value]} While service tiers are off on the server, every job runs as standard.
      </p>
    </div>
  );
}
