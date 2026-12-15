"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, Cloud, RefreshCw } from "lucide-react";
import { adminUsersApi } from "@/lib/admin-users-api";
import { useAuthStore } from "@/lib/store/auth";
import { cn, formatBytes } from "@/lib/utils";
import {
  CHART_METRICS,
  GRANULARITIES,
  KIND_LABELS,
  PERIOD_PRESETS,
  SOURCE_LABELS,
  STATS_TIME_ZONE,
  TIER_LABELS,
  bucketLongLabel,
  chartBars,
  formatComputedAt,
  formatDuration,
  formatMedia,
  formatPercent,
  isEmptyStats,
  isRefreshActive,
  newestInstant,
  operationLabel,
  pickRefresh,
  periodFromQuery,
  periodToQuery,
  presetPeriod,
  rangeError,
  refreshLabel,
  shares,
  todayIn,
  type ChartMetric,
  type PeriodPreset,
  type StatsPeriod,
} from "@/lib/user-stats";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { LoadingCards, adminRetry, featureTitle, formatUsd } from "@/components/admin/compute-ui";
import { STATUS_LABELS, UsersError, formatCount, formatDate, formatWhen } from "@/components/admin/users-ui";
import { SERIES_SWATCH, UsageChart } from "@/components/admin/usage-chart";
import type {
  AdminUserDetail,
  AdminUserStats,
  StatsDuration,
  StatsGranularity,
  StatsRefreshState,
} from "@/types/admin-users";

/** Segmented control: one choice among a few, as buttons (same as Admin → Execuções). */
function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap rounded-md border p-0.5">
      {options.map((o) => (
        <Button
          key={o.value}
          type="button"
          size="sm"
          variant={o.value === value ? "default" : "ghost"}
          aria-pressed={o.value === value}
          className="h-8"
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </Button>
      ))}
    </div>
  );
}

/**
 * The user's profile statistics (GET /admin/users/{id}/stats): a period bar whose
 * state lives in the URL (?p=30d, or ?from=&to=, and &g=month), KPIs, the series
 * chart and the breakdowns by kind, status, source, tier, project and remote spend.
 */
export function UserStatsSection({ user }: { user: AdminUserDetail }) {
  const token = useAuthStore((s) => s.token);
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const tz = STATS_TIME_ZONE;
  const today = todayIn(tz);
  const period = periodFromQuery((key) => searchParams.get(key), today);
  const [custom, setCustom] = useState<{ from: string; to: string } | null>(null);

  const go = (next: StatsPeriod) => {
    const query = new URLSearchParams(periodToQuery(next));
    router.replace(`${pathname}?${query.toString()}`, { scroll: false });
  };
  const choosePreset = (preset: PeriodPreset) => {
    if (preset === "custom") {
      setCustom({ from: period.from, to: period.to });
      return;
    }
    setCustom(null);
    go(presetPeriod(preset, today));
  };
  const customError = custom ? rangeError(custom.from, custom.to) : null;

  const query = useQuery({
    queryKey: ["admin", "user-stats", token, user.id, period.from, period.to, period.granularity],
    queryFn: () => adminUsersApi.stats(user.id, { from: period.from, to: period.to, granularity: period.granularity }),
    enabled: !!token,
    retry: adminRetry,
    placeholderData: keepPreviousData,
  });
  const stats = query.data;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <CardTitle className="text-base flex items-center gap-2">
              <BarChart3 className="h-4 w-4" aria-hidden /> Estatísticas
            </CardTitle>
            <StatsFreshness userId={user.id} stats={stats} statsUpdatedAt={query.dataUpdatedAt} />
          </div>
          <CardDescription>
            Pedidos do usuário (jobs de nível superior) criados no período, em dias no fuso {tz}.
            {stats && stats.computed_at && (
              <>
                {" "}
                Primeira atividade: {formatDate(stats.lifetime.first_job_at)} · última:{" "}
                {formatWhen(stats.lifetime.last_job_at)} · {formatCount(stats.lifetime.jobs_total)} pedidos no
                total (agregado).
              </>
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {stats && !stats.computed_at && (
            <p className="text-sm text-muted-foreground">
              Ainda não há agregados para este usuário. Use “Forçar atualização” ou aguarde o próximo cálculo
              automático.
            </p>
          )}
          {stats && stats.computed_at && !stats.history_complete && (
            <p className="text-xs text-amber-700 dark:text-amber-400">
              Histórico ainda em cálculo: dias antigos podem faltar nos números.
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              label="Período"
              value={custom ? "custom" : period.preset}
              options={PERIOD_PRESETS}
              onChange={choosePreset}
            />
            <Segmented<StatsGranularity>
              label="Agrupar por"
              value={period.granularity}
              options={GRANULARITIES}
              onChange={(g) => go({ ...period, granularity: g })}
            />
            {query.isFetching && <span className="text-xs text-muted-foreground">Atualizando…</span>}
          </div>
          {custom && (
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (!customError) go({ preset: "custom", ...custom, granularity: period.granularity });
              }}
            >
              <div className="space-y-1">
                <Label htmlFor="stats-from">De</Label>
                <Input
                  id="stats-from"
                  type="date"
                  value={custom.from}
                  max={custom.to || undefined}
                  onChange={(e) => setCustom({ ...custom, from: e.target.value })}
                  className="w-44"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="stats-to">Até</Label>
                <Input
                  id="stats-to"
                  type="date"
                  value={custom.to}
                  min={custom.from || undefined}
                  onChange={(e) => setCustom({ ...custom, to: e.target.value })}
                  className="w-44"
                />
              </div>
              <Button type="submit" size="sm" disabled={!!customError}>
                Aplicar
              </Button>
              {customError && (
                <p role="alert" className="w-full text-xs text-destructive">
                  {customError}
                </p>
              )}
            </form>
          )}
          {!custom && (
            <p className="text-xs text-muted-foreground">
              {bucketLongLabel(period.from, "day")} a {bucketLongLabel(period.to, "day")}
            </p>
          )}
        </CardContent>
      </Card>

      {query.isLoading ? (
        <LoadingCards count={2} label="Carregando estatísticas" />
      ) : query.error && !stats ? (
        <UsersError error={query.error} what="as estatísticas" onRetry={() => query.refetch()} />
      ) : stats ? (
        <div className={cn("space-y-4", query.isFetching && "opacity-70 transition-opacity")}>
          <KpiGrid stats={stats} />
          <SeriesCard stats={stats} />
          {isEmptyStats(stats) ? null : (
            <>
              <KindsCard stats={stats} />
              <DistributionsCard stats={stats} />
              <ProjectsInPeriodCard stats={stats} user={user} />
              <RemoteInPeriodCard stats={stats} />
            </>
          )}
          <p className="text-xs text-muted-foreground">
            Duração de mídia, tentativas e gasto vêm do ledger de engines: só o trabalho roteado pela fila de engines
            entra (o caminho direto não). Volume conta só arquivos de tamanho conhecido (URL e nuvem não têm);
            páginas, só PDFs. Mídia por URL sem tipo conhecido pode aparecer como conversão de documento.
          </p>
        </div>
      ) : null}
    </div>
  );
}

/**
 * "Atualizado em …" and the "Forçar atualização" button: POST queues one refresh (a
 * second click while one is queued queues nothing); while it is queued or running the
 * state is polled every 3 s, and once it settles with a newer computed_at the
 * statistics are read again.
 */
function StatsFreshness({
  userId,
  stats,
  statsUpdatedAt,
}: {
  userId: string;
  stats: AdminUserStats | undefined;
  statsUpdatedAt: number;
}) {
  const token = useAuthStore((s) => s.token);
  const queryClient = useQueryClient();
  const refreshKey = ["admin", "user-stats-refresh", token, userId];
  const [watching, setWatching] = useState(false);
  const refresh = useQuery({
    queryKey: refreshKey,
    queryFn: () => adminUsersApi.refreshState(userId),
    enabled: !!token && (watching || isRefreshActive(stats?.refresh.state)),
    refetchInterval: (q) => (isRefreshActive(q.state.data?.state) ? 3000 : false),
    retry: adminRetry,
  });
  const mutation = useMutation({
    mutationFn: () => adminUsersApi.refreshStats(userId),
    onSuccess: (data) => {
      queryClient.setQueryData<StatsRefreshState>(refreshKey, data);
      setWatching(true);
    },
  });
  // Whichever was read last: the polling (or the POST answer) or the statistics load
  const current = pickRefresh<StatsRefreshState>(refresh.data, refresh.dataUpdatedAt, stats?.refresh, statsUpdatedAt);
  const computedAt = newestInstant(refresh.data?.computed_at, stats?.computed_at);
  const settled = !!refresh.data && !isRefreshActive(refresh.data.state);
  const following = watching || isRefreshActive(stats?.refresh.state);
  useEffect(() => {
    // The refresh settled (idle or failed): read the statistics again, they carry the new state
    if (!settled || !following) return;
    setWatching(false);
    queryClient.invalidateQueries({ queryKey: ["admin", "user-stats", token, userId] });
  }, [settled, following, queryClient, token, userId]);

  const active = mutation.isPending || isRefreshActive(current?.state);
  const failed = current?.state === "failed" || mutation.isError;
  return (
    <div className="flex flex-col items-end gap-1 text-right">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {stats && (
          <span className="text-xs text-muted-foreground">
            {computedAt ? `Atualizado em ${formatComputedAt(computedAt)}` : "Ainda não calculado"} · recalculado a
            cada {stats.interval_minutes} min
          </span>
        )}
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-8"
          disabled={!stats || active}
          onClick={() => mutation.mutate()}
        >
          <RefreshCw className={cn("h-3.5 w-3.5 mr-1.5", active && "animate-spin")} aria-hidden />
          {mutation.isPending ? "Enviando…" : refreshLabel(current?.state)}
        </Button>
      </div>
      {failed && !active && (
        <p role="alert" className="text-xs text-destructive">
          Não foi possível atualizar agora. Tente de novo em instantes.
        </p>
      )}
    </div>
  );
}

function Kpi({ label, value, hint, title }: { label: string; value: string; hint?: string; title?: string }) {
  return (
    <div className="rounded-lg border p-3" title={title}>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="text-xs text-muted-foreground mt-0.5">{hint}</p>}
    </div>
  );
}

function KpiGrid({ stats }: { stats: AdminUserStats }) {
  const t = stats.totals;
  const finished = t.by_status.completed + t.by_status.failed + t.by_status.cancelled + t.by_status.partial;
  const media = t.media_seconds + t.live_seconds;
  return (
    <div className="grid gap-3 grid-cols-2 md:grid-cols-3 xl:grid-cols-6">
      <Kpi label="Pedidos" value={formatCount(t.jobs)} hint={`${formatCount(t.by_status.failed)} com falha`} />
      <Kpi
        label="Taxa de sucesso"
        value={formatPercent(t.success_rate)}
        hint={`de ${formatCount(finished)} encerrados`}
      />
      <Kpi
        label="Volume enviado"
        value={formatBytes(t.bytes)}
        hint={`${formatCount(t.bytes_known_jobs)} de ${formatCount(t.jobs)} com tamanho · ${formatCount(t.pages)} páginas`}
      />
      <Kpi
        label="Mídia transcrita"
        value={formatMedia(media)}
        hint={
          `${formatCount(t.media_seconds_known_jobs)} de ${formatCount(t.transcription_jobs)} transcrições com duração` +
          (t.live_seconds > 0 ? ` · ${formatMedia(t.live_seconds)} ao vivo` : "")
        }
      />
      <Kpi
        label="Tempo mediano (aprox.)"
        title="Mediana e p90 aproximados por histograma: exatos até 10 s; acima, erro menor que a largura do balde (até 25% entre 10 e 100 s, até 20% acima). A média é exata."
        value={formatDuration(t.duration.total.p50_seconds)}
        hint={`p90 ${formatDuration(t.duration.total.p90_seconds)} · ${formatCount(t.duration.total.n)} concluídos`}
      />
      <Kpi
        label="Gasto em engines"
        value={formatUsd(stats.remote.settled_usd)}
        hint={
          stats.remote.in_flight_usd > 0
            ? `+ ${formatUsd(stats.remote.in_flight_usd)} reservado`
            : `${formatCount(stats.remote.attempts)} tentativas · ${formatCount(stats.api_keys.used_in_period)} chaves com último uso no período`
        }
      />
    </div>
  );
}

const METRIC_FORMAT: Record<ChartMetric, (v: number) => string> = {
  jobs: (v) => formatCount(v),
  failed: (v) => formatCount(v),
  bytes: (v) => formatBytes(v),
  remote_usd: (v) => formatUsd(v),
};

function SeriesCard({ stats }: { stats: AdminUserStats }) {
  const [metric, setMetric] = useState<ChartMetric>("jobs");
  const bars = chartBars(stats.series, metric);
  const title = CHART_METRICS.find((m) => m.value === metric)?.label ?? "";
  return (
    <Card>
      <CardHeader className="pb-2 flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
        <CardTitle className="text-base">Ao longo do tempo</CardTitle>
        <Segmented label="Métrica" value={metric} options={CHART_METRICS} onChange={setMetric} />
      </CardHeader>
      <CardContent>
        <UsageChart
          bars={bars}
          granularity={stats.granularity}
          stacked={metric === "jobs"}
          format={METRIC_FORMAT[metric]}
          label={`${title} por ${stats.granularity === "month" ? "mês" : "dia"}`}
        />
      </CardContent>
    </Card>
  );
}

function durationCells(d: StatsDuration) {
  return (
    <>
      <td className="py-1.5 px-2 text-right tabular-nums">{formatDuration(d.avg_seconds)}</td>
      <td className="py-1.5 px-2 text-right tabular-nums">{formatDuration(d.p50_seconds)}</td>
      <td className="py-1.5 pl-2 text-right tabular-nums">{formatDuration(d.p90_seconds)}</td>
    </>
  );
}

function KindsCard({ stats }: { stats: AdminUserStats }) {
  const [execution, setExecution] = useState(false);
  return (
    <Card>
      <CardHeader className="pb-2 flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
        <div className="space-y-1">
          <CardTitle className="text-base">Por tipo de trabalho</CardTitle>
          <CardDescription>
            Tempos dos pedidos concluídos:{" "}
            {execution ? "do início do processamento à conclusão (última tentativa)" : "da criação à conclusão (fila incluída)"}.
          </CardDescription>
        </div>
        <Segmented
          label="Tempo"
          value={execution ? "execution" : "total"}
          options={[
            { value: "total", label: "Total" },
            { value: "execution", label: "Execução" },
          ]}
          onChange={(v) => setExecution(v === "execution")}
        />
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full text-sm">
          <caption className="sr-only">Pedidos por tipo de trabalho e operação</caption>
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th className="font-medium py-1 pr-2">Tipo</th>
              <th className="font-medium py-1 px-2 text-right">Pedidos</th>
              <th className="font-medium py-1 px-2 text-right">Concluídos</th>
              <th className="font-medium py-1 px-2 text-right">Falhas</th>
              <th className="font-medium py-1 px-2 text-right">Volume</th>
              <th className="font-medium py-1 px-2 text-right">Páginas</th>
              <th className="font-medium py-1 px-2 text-right">Mídia</th>
              <th className="font-medium py-1 px-2 text-right">Tempo médio</th>
              <th className="font-medium py-1 px-2 text-right">p50</th>
              <th className="font-medium py-1 pl-2 text-right">p90</th>
            </tr>
          </thead>
          {stats.by_kind.map((k) => {
            const ops = stats.by_operation.filter((o) => o.kind === k.kind);
            return (
              <tbody key={k.kind}>
                <tr className="border-t font-medium">
                  <td className="py-1.5 pr-2 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5">
                      <span className={cn("h-2.5 w-2.5 rounded-sm", SERIES_SWATCH[k.kind])} aria-hidden />
                      {KIND_LABELS[k.kind]}
                    </span>
                  </td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{formatCount(k.jobs)}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{formatCount(k.by_status.completed ?? 0)}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{formatCount(k.by_status.failed ?? 0)}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{formatBytes(k.bytes)}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{k.pages ? formatCount(k.pages) : "—"}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{k.media_seconds ? formatMedia(k.media_seconds) : "—"}</td>
                  {durationCells(execution ? k.duration.execution : k.duration.total)}
                </tr>
                {ops.map((o) => (
                  <tr key={o.operation} className="text-muted-foreground">
                    <td className="py-1 pr-2 pl-5">{operationLabel(o.kind, o.operation)}</td>
                    <td className="py-1 px-2 text-right tabular-nums">{formatCount(o.jobs)}</td>
                    <td className="py-1 px-2 text-right tabular-nums">{formatCount(o.completed)}</td>
                    <td className="py-1 px-2 text-right tabular-nums">{formatCount(o.failed)}</td>
                    <td colSpan={6} />
                  </tr>
                ))}
              </tbody>
            );
          })}
        </table>
      </CardContent>
    </Card>
  );
}

/**
 * A labelled share bar with its value in text. Not `Meter`: Meter turns amber/red
 * near its maximum (a budget), and the largest share is always at the maximum here.
 */
function ShareBar({ label, value, max, valueText }: { label: string; value: number; max: number; valueText: string }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="space-y-1">
      <div className="flex justify-between gap-2 text-xs">
        <span className="text-muted-foreground truncate">{label}</span>
        <span className="font-medium tabular-nums whitespace-nowrap">{valueText}</span>
      </div>
      <div className="h-1.5 rounded-full bg-muted overflow-hidden" aria-hidden>
        <div className="h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function Distribution({
  title,
  counts,
  labels,
  format = formatCount,
}: {
  title: string;
  counts: Record<string, number>;
  labels: Record<string, string>;
  format?: (n: number) => string;
}) {
  const rows = shares(counts);
  const max = rows[0]?.value ?? 0;
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium text-muted-foreground">{title}</p>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">—</p>
      ) : (
        rows.map((r) => (
          <ShareBar
            key={r.key}
            label={labels[r.key] ?? r.key}
            value={r.value}
            max={max}
            valueText={`${format(r.value)} · ${formatPercent(r.share)}`}
          />
        ))
      )}
    </div>
  );
}

const STATUS_NAMES: Record<string, string> = Object.fromEntries(
  Object.entries(STATUS_LABELS).map(([k, v]) => [k, v.charAt(0).toUpperCase() + v.slice(1)]),
);

function DistributionsCard({ stats }: { stats: AdminUserStats }) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Distribuição dos pedidos</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-6 md:grid-cols-3">
        <Distribution title="Por status" counts={stats.totals.by_status} labels={STATUS_NAMES} />
        <Distribution title="Por origem" counts={stats.by_source_type} labels={SOURCE_LABELS} />
        <Distribution title="Por nível de serviço" counts={stats.by_service_tier} labels={TIER_LABELS} />
      </CardContent>
    </Card>
  );
}

function ProjectsInPeriodCard({ stats, user }: { stats: AdminUserStats; user: AdminUserDetail }) {
  const names = new Map(user.projects.map((p) => [p.id, p.name]));
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Projetos no período</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {stats.by_project.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nenhum pedido no período.</p>
        ) : (
          stats.by_project.map((p) => (
            <ShareBar
              key={p.project_id ?? "none"}
              label={p.project_id === null ? "sem projeto" : names.get(p.project_id) ?? "projeto removido"}
              value={p.jobs}
              max={stats.by_project[0].jobs}
              valueText={`${formatCount(p.jobs)} · ${formatPercent(stats.totals.jobs ? p.jobs / stats.totals.jobs : null)}`}
            />
          ))
        )}
      </CardContent>
    </Card>
  );
}

function RemoteInPeriodCard({ stats }: { stats: AdminUserStats }) {
  const r = stats.remote;
  const codes = Object.entries(r.failed_by_code);
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base flex items-center gap-2">
          <Cloud className="h-4 w-4" aria-hidden /> Engines no período
        </CardTitle>
        <CardDescription>
          Tentativas e gasto do trabalho roteado pela fila de engines (engines locais aparecem com custo zero).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {r.attempts === 0 && r.in_flight === 0 ? (
          <p className="text-muted-foreground">Nenhuma tentativa em engines no período.</p>
        ) : (
          <>
            <dl className="grid grid-cols-2 md:grid-cols-6 gap-y-1">
              <dt className="text-muted-foreground">Liquidado</dt>
              <dd className="tabular-nums font-medium">{formatUsd(r.settled_usd)}</dd>
              <dt className="text-muted-foreground">Reservado</dt>
              <dd className="tabular-nums">{formatUsd(r.in_flight_usd)}</dd>
              <dt className="text-muted-foreground">Tentativas encerradas</dt>
              <dd className="tabular-nums">{formatCount(r.attempts)}</dd>
              <dt className="text-muted-foreground">Em andamento</dt>
              <dd className="tabular-nums">{formatCount(r.in_flight)}</dd>
              <dt className="text-muted-foreground">Com sucesso</dt>
              <dd className="tabular-nums">{formatCount(r.succeeded)}</dd>
              <dt className="text-muted-foreground">Com falha</dt>
              <dd className="tabular-nums">{formatCount(r.failed)}</dd>
            </dl>
            <div className="grid gap-6 md:grid-cols-3">
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">Por funcionalidade</p>
                <ul className="space-y-0.5">
                  {r.by_feature.map((f) => (
                    <li key={f.feature} className="flex justify-between gap-2 tabular-nums">
                      <span>{featureTitle(f.feature)}</span>
                      <span>
                        {formatUsd(f.settled_usd)} · {formatCount(f.attempts)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">Por engine</p>
                <ul className="space-y-0.5">
                  {r.by_engine.map((e) => (
                    <li key={e.engine} className="flex justify-between gap-2 tabular-nums">
                      <span>
                        {e.engine} <span className="text-muted-foreground">({e.adapter_type})</span>
                      </span>
                      <span>
                        {formatUsd(e.settled_usd)} · {formatCount(e.attempts)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">Por nível de serviço</p>
                <ul className="space-y-0.5">
                  {Object.entries(r.by_service_tier).map(([tier, usd]) => (
                    <li key={tier} className="flex justify-between gap-2 tabular-nums">
                      <span>{TIER_LABELS[tier] ?? tier}</span>
                      <span>{formatUsd(usd)}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
            {codes.length > 0 && (
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">Falhas por código</p>
                <ul className="flex flex-wrap gap-x-4 gap-y-0.5">
                  {codes.map(([code, n]) => (
                    <li key={code} className="tabular-nums">
                      <code className="text-xs">{code}</code> {formatCount(n)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
