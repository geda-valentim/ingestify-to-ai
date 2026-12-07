"use client";

import { useState } from "react";
import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CircleSlash, Search } from "lucide-react";
import { engineUsageApi } from "@/lib/engine-usage-api";
import { useAuthStore } from "@/lib/store/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { LoadingCards, Pill, adminRetry, formatUsd } from "@/components/admin/compute-ui";
import { UsersError, formatCount, formatWhen } from "@/components/admin/users-ui";
import type { Feature } from "@/types/compute";
import type { UsageAttempt, UsageGroupBy, UsagePeriod, UsageStatsRow } from "@/types/engine-usage";

const FEATURE_OPTIONS: { value: Feature | ""; label: string }[] = [
  { value: "", label: "Todas" },
  { value: "transcription", label: "Transcrição" },
  { value: "document_conversion", label: "Conversão de documentos" },
  { value: "vision", label: "Análise de imagem" },
];

const PERIODS: { value: UsagePeriod; label: string }[] = [
  { value: "24h", label: "24 h" },
  { value: "7d", label: "7 dias" },
  { value: "30d", label: "30 dias" },
];

const GROUPS: { value: UsageGroupBy; label: string }[] = [
  { value: "engine", label: "Por engine" },
  { value: "worker", label: "Por worker" },
];

const OUTCOME_LABELS: Record<string, string> = {
  succeeded: "sucesso",
  failed: "falha",
  lost: "perdida",
  cancelled: "cancelada",
};

function seconds(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "—";
  return `${value.toLocaleString("pt-BR", { maximumFractionDigits: digits })} s`;
}

function mediaHours(value: number | null): string {
  if (value === null) return "—";
  if (value < 3600) return `${Math.round(value / 60).toLocaleString("pt-BR")} min`;
  return `${(value / 3600).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} h`;
}

function speed(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}×`;
}

/** Segmented control: one choice among a few, as buttons. */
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
    <div role="group" aria-label={label} className="inline-flex rounded-md border p-0.5">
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
 * Admin → Execuções: what each engine, or each worker/container, ran over a period
 * (engine_usage, routed work only), and the attempts of one job. Reads need
 * `platform.routing.read`, like Status.
 */
export default function ExecutionsPage() {
  const token = useAuthStore((s) => s.token);
  const [feature, setFeature] = useState<Feature | "">("transcription");
  const [period, setPeriod] = useState<UsagePeriod>("24h");
  const [groupBy, setGroupBy] = useState<UsageGroupBy>("engine");

  const query = useQuery({
    queryKey: ["admin", "engine-usage-stats", token, feature, period, groupBy],
    queryFn: () => engineUsageApi.stats({ feature, period, group_by: groupBy }),
    enabled: !!token,
    retry: adminRetry,
    refetchInterval: 60_000,
    placeholderData: keepPreviousData,
  });

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">Execuções</CardTitle>
          <CardDescription>
            Tentativas do trabalho roteado (fila de engines), por engine ou por worker. O caminho direto, sem rota,
            não entra aqui.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-sm">
              <span className="text-muted-foreground">Funcionalidade</span>
              <select
                value={feature}
                onChange={(e) => setFeature(e.target.value as Feature | "")}
                className="h-9 rounded-md border bg-background px-2 text-sm"
              >
                {FEATURE_OPTIONS.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
            </label>
            <Segmented label="Período" value={period} options={PERIODS} onChange={setPeriod} />
            <Segmented label="Agrupar" value={groupBy} options={GROUPS} onChange={setGroupBy} />
          </div>

          {query.isLoading ? (
            <LoadingCards count={1} label="Carregando execuções" />
          ) : query.error && !query.data ? (
            <UsersError error={query.error} what="as execuções" onRetry={() => query.refetch()} />
          ) : (
            <>
              {query.error ? <UsersError error={query.error} what="os dados atualizados" /> : null}
              {query.data!.truncated && (
                <p className="text-sm text-muted-foreground">
                  Mostrando os {query.data!.max_groups} grupos com mais tentativas. Containers remotos duram minutos:
                  use um período menor ou agrupe por engine para ver tudo.
                </p>
              )}
              <StatsTable rows={query.data!.rows} groupBy={query.data!.group_by} />
              <p className="text-xs text-muted-foreground">
                <strong>Medido</strong>: local, do início ao fim no worker (arquivo, modelo e saídas); remoto, do
                envio ao resultado (inclui cold start e transferência). <strong>Executado</strong>: o tempo que o
                container relatou (remoto). <strong>Velocidade</strong>: segundos de mídia por segundo medido;
                entre parênteses, por segundo executado.
              </p>
            </>
          )}
        </CardContent>
      </Card>
      <JobAttemptsCard />
    </div>
  );
}

function StatsTable({ rows, groupBy }: { rows: UsageStatsRow[]; groupBy: UsageGroupBy }) {
  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground py-6 text-center">Nenhuma tentativa no período.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">Execuções por {groupBy === "worker" ? "worker" : "engine"}</caption>
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="font-medium py-1 pr-2">{groupBy === "worker" ? "Engine · worker" : "Engine"}</th>
            <th className="font-medium py-1 px-2 text-right">Tentativas</th>
            <th className="font-medium py-1 px-2 text-right">Sucesso</th>
            <th className="font-medium py-1 px-2">Falhas</th>
            <th className="font-medium py-1 px-2 text-right" title="Média, mediana (p50) e p95 dos sucessos">
              Medido (média · p50 · p95)
            </th>
            <th className="font-medium py-1 px-2 text-right">Executado</th>
            <th className="font-medium py-1 px-2 text-right">Cold start</th>
            <th className="font-medium py-1 px-2 text-right">Mídia</th>
            <th className="font-medium py-1 px-2 text-right">Velocidade</th>
            <th className="font-medium py-1 px-2 text-right">Custo</th>
            <th className="font-medium py-1 pl-2">Última</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.engine}-${r.worker ?? ""}`} className="border-t align-top">
              <td className="py-2 pr-2">
                <span className="font-medium">{r.engine}</span>
                {groupBy === "worker" && (
                  <div className="text-xs text-muted-foreground break-all">
                    {r.worker ?? (r.adapter_type === "local" ? "desconhecido" : "sem container")}
                  </div>
                )}
                {r.in_flight > 0 && <div className="text-xs text-muted-foreground">{r.in_flight} em andamento</div>}
              </td>
              <td className="py-2 px-2 text-right tabular-nums">{formatCount(r.attempts)}</td>
              <td className="py-2 px-2 text-right tabular-nums">
                {formatCount(r.succeeded)}
                {r.attempts > 0 && (
                  <div className="text-xs text-muted-foreground">
                    {Math.round((100 * r.succeeded) / r.attempts)}%
                  </div>
                )}
              </td>
              <td className="py-2 px-2">
                {r.failed + r.cancelled === 0 ? (
                  <span className="text-muted-foreground">—</span>
                ) : (
                  <div className="flex flex-wrap gap-1">
                    {Object.entries(r.failed_by_code).map(([code, n]) => (
                      <Pill key={code} tone="warn" icon={AlertTriangle}>
                        {code} {n}
                      </Pill>
                    ))}
                    {r.cancelled > 0 && (
                      <Pill tone="muted" icon={CircleSlash}>
                        cancelada {r.cancelled}
                      </Pill>
                    )}
                  </div>
                )}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                {seconds(r.avg_measured_seconds)}
                <div className="text-xs text-muted-foreground">
                  {seconds(r.p50_measured_seconds)} · {seconds(r.p95_measured_seconds)}
                </div>
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">{seconds(r.avg_reported_seconds)}</td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                {seconds(r.avg_cold_start_seconds)}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">{mediaHours(r.media_seconds)}</td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                {speed(r.speed)}
                {r.exec_speed !== null && r.exec_speed !== r.speed && (
                  <div className="text-xs text-muted-foreground">({speed(r.exec_speed)})</div>
                )}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">{formatUsd(r.actual_usd)}</td>
              <td className="py-2 pl-2 whitespace-nowrap">{formatWhen(r.last_attempt_at, "—")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function JobAttemptsCard() {
  const token = useAuthStore((s) => s.token);
  const [input, setInput] = useState("");
  const [jobId, setJobId] = useState("");
  const query = useInfiniteQuery({
    queryKey: ["admin", "engine-usage-job", token, jobId],
    queryFn: ({ pageParam }) => engineUsageApi.ofJob(jobId, pageParam),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => (last.has_more ? last.next_cursor : undefined),
    enabled: !!token && !!jobId,
    retry: adminRetry,
  });
  const attempts = query.data?.pages.flatMap((p) => p.attempts) ?? [];
  const total = query.data?.pages[0]?.total ?? 0;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Tentativas de um job</CardTitle>
        <CardDescription>
          Cada tentativa do job (e das suas páginas): engine, worker, tempos, custo e erro. Aceita também o id de
          uma página.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setJobId(input.trim());
          }}
        >
          <div className="relative flex-1 min-w-[240px]">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" aria-hidden />
            <Input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="ID do job"
              aria-label="ID do job"
              className="pl-8 font-mono"
            />
          </div>
          <Button type="submit" size="sm" disabled={!input.trim()}>
            Buscar
          </Button>
        </form>
        {!jobId ? null : query.isLoading ? (
          <LoadingCards count={1} label="Carregando tentativas" />
        ) : query.error && !query.data ? (
          <UsersError error={query.error} what="as tentativas" onRetry={() => query.refetch()} />
        ) : query.data && attempts.length === 0 ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            Nenhuma tentativa roteada para este job (o caminho direto não registra tentativas).
          </p>
        ) : query.data ? (
          <>
            <AttemptsTable attempts={attempts} />
            {query.error ? <UsersError error={query.error} what="mais tentativas" /> : null}
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="text-muted-foreground">
                Mostrando {formatCount(attempts.length)} de {formatCount(total)}
              </span>
              {query.hasNextPage && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={query.isFetchingNextPage}
                  onClick={() => query.fetchNextPage()}
                >
                  {query.isFetchingNextPage ? "Carregando…" : "Carregar mais"}
                </Button>
              )}
            </div>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

function AttemptsTable({ attempts }: { attempts: UsageAttempt[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">Tentativas do job</caption>
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="font-medium py-1 pr-2">Início</th>
            <th className="font-medium py-1 px-2">Item</th>
            <th className="font-medium py-1 px-2">Engine · worker</th>
            <th className="font-medium py-1 px-2">Resultado</th>
            <th className="font-medium py-1 px-2 text-right" title="Da reserva ao início da execução">
              Espera
            </th>
            <th className="font-medium py-1 px-2 text-right">Medido</th>
            <th className="font-medium py-1 px-2 text-right">Executado</th>
            <th className="font-medium py-1 px-2 text-right">Mídia</th>
            <th className="font-medium py-1 pl-2 text-right">Custo</th>
          </tr>
        </thead>
        <tbody>
          {attempts.map((a) => (
            <tr key={a.usage_id} className="border-t align-top">
              <td className="py-2 pr-2 whitespace-nowrap">{formatWhen(a.created_at, "—")}</td>
              <td className="py-2 px-2">
                {a.subject_type === "page" ? "página" : a.feature}
                {a.attempt ? <span className="text-muted-foreground"> · #{a.attempt}</span> : null}
                <div className="text-xs text-muted-foreground font-mono break-all">{a.subject_id}</div>
              </td>
              <td className="py-2 px-2">
                <span className="font-medium">{a.engine}</span>
                {a.gpu_type && <span className="text-muted-foreground"> · {a.gpu_type}</span>}
                <div className="text-xs text-muted-foreground break-all">{a.worker ?? "—"}</div>
              </td>
              <td className="py-2 px-2">
                {a.outcome ? (
                  <Pill
                    tone={a.outcome === "succeeded" ? "ok" : a.outcome === "cancelled" ? "muted" : "warn"}
                    icon={
                      a.outcome === "succeeded" ? CheckCircle2 : a.outcome === "cancelled" ? CircleSlash : AlertTriangle
                    }
                  >
                    {OUTCOME_LABELS[a.outcome] ?? a.outcome}
                  </Pill>
                ) : (
                  <Pill tone="muted">{a.status}</Pill>
                )}
                {a.error_code && <div className="text-xs font-mono mt-1">{a.error_code}</div>}
                {a.error_detail && (
                  <div className="text-xs text-muted-foreground break-words max-w-xs">{a.error_detail}</div>
                )}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">{seconds(a.wait_seconds)}</td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                {seconds(a.measured_seconds, 2)}
                {a.cold_start_seconds ? (
                  <div className="text-xs text-muted-foreground">cold {seconds(a.cold_start_seconds)}</div>
                ) : null}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                {seconds(a.reported_seconds, 2)}
              </td>
              <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">{seconds(a.media_seconds)}</td>
              <td className="py-2 pl-2 text-right tabular-nums whitespace-nowrap">{formatUsd(a.actual_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
