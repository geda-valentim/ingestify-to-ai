"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDown, CheckCircle2, Cloud, Hourglass, Server } from "lucide-react";
import { computeApi } from "@/lib/api";
import { useAuthStore } from "@/lib/store/auth";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  CommandHint,
  EngineLink,
  ENGINES_CLI,
  Freshness,
  LoadingCards,
  Pill,
  QueryError,
  adminRetry,
  featureTitle,
  formatAgo,
  formatSeconds,
  formatUsd,
} from "@/components/admin/compute-ui";
import {
  DEFAULT_MAX_WAIT_SECONDS,
  ROUTE_TIERS,
  RULE_TIERS,
  routeHasTierConfig,
  routeSetCommand,
  tierCapWeight,
  tierMaxWait,
} from "@/lib/route-command";
import type { Backlog, ExplicitRoute, FeatureRoute, RouteStep, StepWhen } from "@/types/compute";

const TIER_NAMES = { priority: "Priority", standard: "Standard", flex: "Flex" } as const;

export default function RoutingPage() {
  const token = useAuthStore((s) => s.token);
  const query = useQuery({
    queryKey: ["admin", "routing", token],
    queryFn: computeApi.routing,
    enabled: !!token,
    refetchInterval: 15_000,
    retry: adminRetry,
  });

  if (query.isLoading) return <LoadingCards count={3} label="Loading routes" />;
  if (query.error && !query.data) {
    return <QueryError error={query.error} what="routes" onRetry={() => query.refetch()} />;
  }
  const routes = query.data ?? [];
  const allImplicit = routes.every((r) => r.implicit);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          A route sends a feature&apos;s work through a backlog that the dispatcher places step by step. Without one,
          the feature runs exactly as before.
        </p>
        <Freshness updatedAt={query.dataUpdatedAt} fetching={query.isFetching} />
      </div>
      {query.error ? <QueryError error={query.error} what="the latest routes (showing the last ones)" /> : null}
      {allImplicit && routes.length > 0 && (
        <p className="text-sm rounded-md border bg-muted/40 p-3">
          No feature has a route: everything runs on this server&apos;s workers, as it always has. Routes matter once
          you add a <EngineLink href="/admin/engines" className="underline">cloud engine</EngineLink> for overflow.
        </p>
      )}
      {routes.map((route) => (
        <RouteCard key={route.feature} route={route} />
      ))}
    </div>
  );
}

function RouteCard({ route }: { route: FeatureRoute }) {
  return (
    <Card id={route.feature}>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle className="text-base">{featureTitle(route.feature)}</CardTitle>
            <CardDescription>
              {route.implicit
                ? "Implicit: local only (today's behaviour)"
                : `Version ${route.version} · changed ${formatAgo(route.updated_at)}`}
            </CardDescription>
          </div>
          {route.implicit ? (
            <Pill tone="muted" icon={Server}>Local only</Pill>
          ) : route.state === "draining" ? (
            <Pill tone="warn" icon={Hourglass} title="Removed: its backlog drains back to today's path">Draining</Pill>
          ) : (
            <Pill tone="ok" icon={CheckCircle2}>Active</Pill>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {route.implicit ? (
          <p className="text-sm text-muted-foreground">
            Work goes straight to the feature&apos;s own queue on this server: no backlog, no dispatcher.
          </p>
        ) : (
          <ExplicitRouteBody route={route} />
        )}
        {route.backlog && <BacklogLine backlog={route.backlog} implicit={route.implicit} />}
        <CommandHint
          commands={
            route.implicit
              ? [`${ENGINES_CLI} routes set ${route.feature} --step local --step "modal_1 min_wait=600"`]
              : [routeSetCommand(ENGINES_CLI, route), `${ENGINES_CLI} routes delete ${route.feature}`]
          }
          note={
            route.implicit
              ? "Example: local first, a cloud engine after 10 min of waiting. Needs worker-dispatch (docker compose --profile engines up -d worker-dispatch)."
              : "routes set replaces the whole route; routes delete drains its backlog back to today's path."
          }
        />
      </CardContent>
    </Card>
  );
}

function ExplicitRouteBody({ route }: { route: ExplicitRoute }) {
  return (
    <div className="space-y-4">
      <ol className="space-y-2" aria-label="Steps, tried in order">
        {route.steps.map((step, i) => (
          <li key={i}>
            {i > 0 && <ArrowDown className="h-4 w-4 text-muted-foreground mx-auto mb-2" aria-hidden />}
            <StepRow step={step} index={i} />
          </li>
        ))}
      </ol>
      <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1 text-sm">
        <Term label="No engine available">
          {route.on_no_engine === "hold"
            ? "keep waiting"
            : `fail after ${formatSeconds(route.fail_after_seconds)}`}
        </Term>
        <Term label="Attempts per item">{route.max_attempts}</Term>
        <Term label="Longest wait in the backlog">
          fail after {formatSeconds(route.max_wait_seconds ?? DEFAULT_MAX_WAIT_SECONDS)}
          {route.max_wait_seconds == null ? " (default)" : ""}
        </Term>
        <Term label="Cloud engines usable by">
          {route.remote_allowed_for === "all" ? "every user" : "restricted (needs the remote engine permission)"}
        </Term>
        <Term label="Per-user limit per period">
          {route.user_period_limit_usd === null ? "none" : formatUsd(route.user_period_limit_usd)}
        </Term>
        <Term label="If the dispatcher is down">
          {route.dispatcher_fallback === "local_direct" ? "send new work straight to local workers" : "hold it"} (after{" "}
          {formatSeconds(route.dispatcher_down_seconds)})
        </Term>
      </dl>
      <TierBlock route={route} />
      {route.remote_data_notice && (
        <p className="text-xs text-muted-foreground">Notice shown to users: {route.remote_data_notice}</p>
      )}
    </div>
  );
}

/**
 * Service tiers on this route (spec 0025): each tier's weight on the user's remote
 * limit and its longest wait, the route's value or the factory one. The dispatcher
 * applies them only with ENGINE_SERVICE_TIERS_ENABLED; with it off every item is standard.
 */
function TierBlock({ route }: { route: ExplicitRoute }) {
  const configured = routeHasTierConfig(route);
  return (
    <details className="rounded-md border p-3 text-sm" open={configured}>
      <summary className="cursor-pointer font-medium">
        Service tiers{configured ? "" : " (factory values)"}
      </summary>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full">
          <caption className="sr-only">Values per service tier on this route</caption>
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th className="font-medium py-1 pr-2">Tier</th>
              <th className="font-medium py-1 px-2 text-right">Weight on the user limit</th>
              <th className="font-medium py-1 pl-2 text-right">Longest wait</th>
            </tr>
          </thead>
          <tbody>
            {ROUTE_TIERS.map((tier) => {
              const weight = tierCapWeight(route, tier);
              const wait = tierMaxWait(route, tier);
              return (
                <tr key={tier} className="border-t">
                  <td className="py-1.5 pr-2">{TIER_NAMES[tier]}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">
                    × {weight.value}
                    {weight.isDefault && <span className="text-muted-foreground"> (default)</span>}
                  </td>
                  <td className="py-1.5 pl-2 text-right tabular-nums">
                    {formatSeconds(wait.seconds)}
                    {wait.isDefault && <span className="text-muted-foreground"> (default)</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        Used only when the server runs with ENGINE_SERVICE_TIERS_ENABLED; otherwise every item runs as standard.
        Queue order is priority, standard, flex.
      </p>
    </details>
  );
}

function Term({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 border-b py-1">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right">{children}</dd>
    </div>
  );
}

function whenText(when: StepWhen | null | undefined): string {
  const conditions: string[] = [];
  if (when?.min_wait_seconds) conditions.push(`an item has waited ≥ ${formatSeconds(when.min_wait_seconds)}`);
  if (when?.min_backlog) conditions.push(`backlog ≥ ${when.min_backlog}`);
  return conditions.length ? `Used when ${conditions.join(" and ")}` : "Used whenever it has room";
}

/**
 * A remote step's tiers and per-tier rules (spec 0025); empty when it sets none. The
 * step's own condition stays the base one: standard's, and any tier without a rule.
 */
function stepTierLines(step: RouteStep): string[] {
  const lines: string[] = [];
  if (step.tiers?.length) lines.push(`Tiers: ${step.tiers.map((t) => TIER_NAMES[t]).join(", ")} (others skip this step)`);
  for (const tier of RULE_TIERS) {
    const rule = step.tier_rules?.[tier];
    if (!rule) continue;
    const parts: string[] = [];
    if (rule.when) parts.push(whenText(rule.when).replace(/^Used/, "used"));
    if (rule.remote_queue_ahead) parts.push(`up to ${rule.remote_queue_ahead} queued ahead per account`);
    lines.push(`${TIER_NAMES[tier]}${rule.when ? " (instead of the condition above)" : ""}: ${parts.join(" · ")}`);
  }
  return lines;
}

function StepRow({ step, index }: { step: RouteStep; index: number }) {
  const tierLines = stepTierLines(step);
  return (
    <div className="rounded-md border p-3 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-muted text-xs font-semibold">
          {index + 1}
        </span>
        {step.engines.map((e) => (
          <EngineLink
            key={e.id}
            href={`/admin/engines/${encodeURIComponent(e.slug ?? e.id)}`}
            className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-sm hover:bg-muted"
          >
            {e.adapter_type === "local" ? <Server className="h-3.5 w-3.5" aria-hidden /> : <Cloud className="h-3.5 w-3.5" aria-hidden />}
            {e.slug ?? `${e.id.slice(0, 8)} (deleted)`}
          </EngineLink>
        ))}
        {step.engines.length > 1 && (
          <span className="text-xs text-muted-foreground">
            {step.group_strategy === "fill_first" ? "fill the first before the next" : "first available, in order"}
          </span>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        {whenText(step.when)}
        {step.scale_out_after_seconds ? ` · next engine of the group after ${formatSeconds(step.scale_out_after_seconds)}` : ""}
        {step.spend_cap ? ` · spend cap ${formatUsd(step.spend_cap.usd)} per ${step.spend_cap.window}` : ""}
      </p>
      {tierLines.map((line) => (
        <p key={line} className="text-xs text-muted-foreground">
          {line}
        </p>
      ))}
    </div>
  );
}

function BacklogLine({ backlog, implicit }: { backlog: Backlog; implicit: boolean }) {
  const active = Object.entries(backlog.by_state).filter(([state, n]) => n > 0 && state !== "done" && state !== "failed");
  if (implicit && backlog.waiting === 0 && active.length === 0) return null;
  return (
    <div className="text-sm space-y-1">
      <p>
        <span className="font-medium">{backlog.waiting}</span> waiting
        {backlog.oldest_wait_seconds !== null && <> · oldest {formatSeconds(backlog.oldest_wait_seconds)}</>}
        {backlog.fallback_in_flight > 0 && <> · {backlog.fallback_in_flight} running through the fallback</>}
        {backlog.bypassed_24h > 0 && <> · {backlog.bypassed_24h} bypassed the dispatcher in 24 h</>}
      </p>
      {active.length > 0 && (
        <p className="text-xs text-muted-foreground">{active.map(([state, n]) => `${state} ${n}`).join(" · ")}</p>
      )}
    </div>
  );
}
