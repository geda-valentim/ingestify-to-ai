"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, CheckCircle2, XCircle } from "lucide-react";
import { ApiError, computeApi } from "@/lib/api";
import { useAuthStore } from "@/lib/store/auth";
import { formatBytes } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  ENGINES_CLI,
  Freshness,
  LoadingCards,
  Meter,
  Pill,
  QueryError,
  adminRetry,
  formatAgoPt,
} from "@/components/admin/compute-ui";
import {
  BudgetSummary,
  CredentialsSummary,
  EngineBadges,
  EngineIcon,
  FeatureCapacityRow,
  adapterLabel,
  isLocal,
  setCapacityCommand,
} from "@/components/admin/engine-views";
import {
  CapacityEditor,
  CliDisclosure,
  EngineLifecycleActions,
  GpusEditor,
  useEngineManaged,
} from "@/components/admin/engine-actions";
import type { Engine, Feature } from "@/types/compute";
import { EngineControl } from "@/components/admin/engine-control";

export default function EngineDetailPage() {
  const params = useParams<{ id: string }>();
  const id = decodeURIComponent(params.id);
  const token = useAuthStore((s) => s.token);
  const query = useQuery({
    queryKey: ["admin", "engine", id, token],
    queryFn: () => computeApi.engine(id),
    enabled: !!token,
    refetchInterval: 10_000,
    retry: adminRetry,
  });

  const back = (
    <Link href="/admin/engines" className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4 mr-1" aria-hidden />
      Todos os motores
    </Link>
  );

  if (query.isLoading) return <LoadingCards count={3} label="Carregando o motor" />;
  if (query.error && !query.data) {
    if (query.error instanceof ApiError && query.error.status === 404) {
      return (
        <div className="space-y-4">
          {back}
          <Card>
            <CardContent className="pt-6 text-sm">
              Nenhum motor <code className="font-mono">{id}</code>.
            </CardContent>
          </Card>
        </div>
      );
    }
    return <QueryError error={query.error} what="the engine" onRetry={() => query.refetch()} />;
  }
  return <EngineDetail engine={query.data!} back={back} updatedAt={query.dataUpdatedAt} fetching={query.isFetching} refetch={() => query.refetch()} />;
}

function EngineDetail({
  engine,
  back,
  updatedAt,
  fetching,
  refetch,
}: {
  engine: Engine;
  back: React.ReactNode;
  updatedAt: number;
  fetching: boolean;
  refetch: () => void;
}) {
  const local = isLocal(engine);
  const features = Object.entries(engine.features) as [Feature, NonNullable<Engine["features"][Feature]>][];
  const { managed, loading } = useEngineManaged(engine);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {back}
        <Freshness updatedAt={updatedAt} fetching={fetching} />
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <EngineIcon engine={engine} className="mt-1 h-6 w-6" />
              <div className="min-w-0">
                <CardTitle className="text-2xl">{engine.display_name}</CardTitle>
                <CardDescription>
                  <code className="font-mono">{engine.slug}</code> · {adapterLabel(engine.adapter_type)} · versão{" "}
                  {engine.version} · alterado {formatAgoPt(engine.updated_at)}
                </CardDescription>
              </div>
            </div>
            <EngineBadges engine={engine} />
          </div>
        </CardHeader>
        <CardContent>
          <EngineLifecycleActions engine={engine} />
        </CardContent>
      </Card>

      <EngineControl engine={engine} onChanged={refetch} />

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">Capacidade</CardTitle>
          <CardDescription>
            {local
              ? "Réplicas declaradas aqui × heartbeats dos workers; capacidade = réplicas × execuções por vez."
              : "Containers × execuções por container; o app implantado precisa bater com o binding."}
            {managed && " Motor gerenciado: a capacidade vem do perfil de execução."}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {features.length === 0 && (
            <>
              <p className="text-sm text-muted-foreground">Nenhuma funcionalidade ligada a este motor.</p>
              {!managed && <CliDisclosure commands={[setCapacityCommand(engine, "transcription")]} />}
            </>
          )}
          {features.map(([feature, cap]) => (
            <div key={feature} className="space-y-1">
              <FeatureCapacityRow
                engine={engine}
                feature={feature}
                cap={cap}
                // The CLI goes through the same guard: a managed engine refuses set-capacity too.
                showCommands={!managed}
                actions={
                  <CapacityEditor engine={engine} feature={feature} cap={cap} managed={managed} loading={loading} />
                }
              />
              {!local && (cap.deployed_fingerprint || cap.expected_fingerprint) && (
                <p className="text-xs text-muted-foreground px-1">
                  Fingerprint implantado <code className="font-mono">{cap.deployed_fingerprint ?? "nenhum"}</code>
                  {cap.expected_fingerprint && cap.expected_fingerprint !== cap.deployed_fingerprint && (
                    <>
                      {" "}· um deploy agora enviaria <code className="font-mono">{cap.expected_fingerprint}</code>
                    </>
                  )}
                  {cap.deployed_at && <> · verificado {formatAgoPt(cap.deployed_at)}</>}
                </p>
              )}
            </div>
          ))}
          {!managed && <CapacityEditor engine={engine} managed={false} loading={loading} />}
        </CardContent>
      </Card>

      {(engine.gpu_budget.length > 0 || engine.config_error) && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">Orçamento de VRAM</CardTitle>
            <CardDescription>
              {local ? "Por GPU física, somando todas as funcionalidades nela." : "Por GPU de container de cada binding."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {engine.config_error && (
              <div role="alert" className="rounded-md border border-red-600/30 bg-red-500/10 p-3 text-sm space-y-1">
                <p className="flex items-center gap-1.5 font-medium text-red-700 dark:text-red-400">
                  <AlertTriangle className="h-4 w-4" aria-hidden />
                  {engine.config_error.message}
                </p>
                {engine.config_error.lines.map((line) => (
                  <p key={line} className="font-mono text-xs text-muted-foreground">
                    {line}
                  </p>
                ))}
              </div>
            )}
            {engine.gpu_budget.map((line) => (
              <div key={line.gpu} className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium">{line.gpu}</span>
                  {line.fits ? (
                    <Pill tone="ok" icon={CheckCircle2}>cabe</Pill>
                  ) : (
                    <Pill tone="bad" icon={XCircle}>não cabe</Pill>
                  )}
                </div>
                <Meter
                  label="VRAM orçada (reserva incluída)"
                  value={line.budgeted_gb}
                  max={line.vram_gb}
                  valueText={`${line.budgeted_gb} de ${line.vram_gb} GB`}
                />
                {line.terms.length > 0 && (
                  <p className="text-xs text-muted-foreground">{line.terms.join(" + ")}</p>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {local ? (
        <LocalGpusCard engine={engine} />
      ) : (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">Orçamento e credenciais</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <BudgetSummary engine={engine} />
            <CredentialsSummary engine={engine} />
            <LastTest engine={engine} />
            <dl className="grid grid-cols-2 gap-2 text-sm">
              {engine.config.account_max_gpus !== undefined && (
                <>
                  <dt className="text-muted-foreground">Limite de GPUs da conta</dt>
                  <dd>{String(engine.config.account_max_gpus)}</dd>
                </>
              )}
              {typeof engine.config.max_input_bytes === "number" && (
                <>
                  <dt className="text-muted-foreground">Maior entrada enviada</dt>
                  <dd>{formatBytes(engine.config.max_input_bytes)}</dd>
                </>
              )}
            </dl>
            <p className="text-xs text-muted-foreground">
              Orçamento e credenciais se alteram em Operar engine → Configuração. As credenciais são só de
              escrita: a API as sela e só o worker-remote as abre; a tela nunca as mostra.
            </p>
            <CliDisclosure
              commands={[
                `${ENGINES_CLI} budget ${engine.slug} --limit-usd ${engine.budget.limit_usd ?? 30}`,
                `${ENGINES_CLI} import-modal-toml --apply`,
              ]}
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function LastTest({ engine }: { engine: Engine }) {
  const test = engine.config.last_test;
  if (!test) return <p className="text-sm text-muted-foreground">Nunca testado.</p>;
  return (
    <p className="text-sm flex flex-wrap items-center gap-2">
      <span className="text-muted-foreground">Último teste</span>
      {test.ok ? <Pill tone="ok" icon={CheckCircle2}>aprovado</Pill> : <Pill tone="bad" icon={XCircle}>falhou{test.code ? ` (${test.code})` : ""}</Pill>}
      <span className="text-xs text-muted-foreground">{formatAgoPt(test.at)}</span>
      {test.detail && <span className="text-xs text-muted-foreground w-full">{test.detail}</span>}
    </p>
  );
}

function LocalGpusCard({ engine }: { engine: Engine }) {
  const gpus = engine.config.gpus ?? [];
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">GPUs</CardTitle>
        <CardDescription>
          GPUs declaradas: a capacidade é validada contra elas. <Link href="/admin/gpus" className="underline">GPUs</Link>{" "}
          compara com o que os workers detectam.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {gpus.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nenhuma declarada: todo binding roda em CPU.</p>
        ) : (
          <ul className="text-sm space-y-1">
            {gpus.map((g) => (
              <li key={g.ref}>
                <code className="font-mono">{g.ref}</code> {g.name} · {g.vram_gb} GB · reserva {g.vram_reserve_gb ?? 1} GB
                {g.uuid && <span className="text-xs text-muted-foreground"> · {g.uuid}</span>}
              </li>
            ))}
          </ul>
        )}
        <GpusEditor engine={engine} />
        <CliDisclosure
          commands={[
            `${ENGINES_CLI} set-gpus ${
              gpus.length
                ? gpus.map(gpuArg).join(" ")
                : "gpu0:16:MyGPU"
            }`,
          ]}
          note="ref:vram_gb[:nome[:uuid]]; todo binding é revalidado contra a nova lista."
        />
      </CardContent>
    </Card>
  );
}

/** One `set-gpus` argument, ref:vram_gb[:name[:uuid]], quoted when the name has spaces. */
function gpuArg(g: NonNullable<Engine["config"]["gpus"]>[number]) {
  const parts: (string | number)[] = [g.ref, g.vram_gb];
  if (g.name || g.uuid) parts.push(g.name ?? "");
  if (g.uuid) parts.push(g.uuid);
  const arg = parts.join(":");
  return /[\s"'$`\\]/.test(arg) ? `'${arg.replace(/'/g, "'\\''")}'` : arg;
}
