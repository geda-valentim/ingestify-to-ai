"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ChevronRight, Info } from "lucide-react";
import { computeApi } from "@/lib/api";
import { useAuthStore } from "@/lib/store/auth";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  CommandHint,
  ENGINES_CLI,
  Freshness,
  LoadingCards,
  QueryError,
  adminRetry,
} from "@/components/admin/compute-ui";
import {
  BudgetSummary,
  CredentialsSummary,
  EngineBadges,
  EngineIcon,
  FeatureCapacityRow,
  adapterLabel,
  isLocal,
} from "@/components/admin/engine-views";
import type { Engine, Feature } from "@/types/compute";
import { CreateEngine } from "@/components/admin/engine-control";
import { TestAllEnginesButton } from "@/components/admin/engine-actions";

export default function EnginesPage() {
  const token = useAuthStore((s) => s.token);
  const query = useQuery({
    queryKey: ["admin", "engines", token],
    queryFn: computeApi.engines,
    enabled: !!token,
    refetchInterval: 15_000,
    retry: adminRetry,
  });

  if (query.isLoading) return <LoadingCards count={2} label="Carregando os motores" />;
  if (query.error && !query.data) {
    return <QueryError error={query.error} what="engines" onRetry={() => query.refetch()} />;
  }

  const engines = query.data ?? [];
  const remote = engines.filter((e) => !isLocal(e));
  const local = engines.find(isLocal);
  const localUnconfigured = local && Object.keys(local.features).length === 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {engines.length} motor{engines.length === 1 ? "" : "es"} · o roteamento decide qual cada funcionalidade usa.
        </p>
        <Freshness updatedAt={query.dataUpdatedAt} fetching={query.isFetching} />
      </div>

      <div className="flex flex-wrap items-start gap-2">
        <CreateEngine />
        <TestAllEnginesButton engines={engines} />
      </div>

      {query.error ? <QueryError error={query.error} what="the latest engine state (showing the last one)" /> : null}

      {engines.length === 0 && (
        <Card>
          <CardContent className="pt-6 text-sm text-muted-foreground">
            Nenhum motor ainda. O motor embutido <code className="font-mono">local</code> é criado quando a API inicia.
          </CardContent>
        </Card>
      )}

      {engines.map((engine) => (
        <EngineCard key={engine.id} engine={engine} />
      ))}

      {remote.length === 0 && local && <FreshInstallCard unconfigured={!!localUnconfigured} />}
    </div>
  );
}

function EngineCard({ engine }: { engine: Engine }) {
  const features = Object.entries(engine.features) as [Feature, NonNullable<Engine["features"][Feature]>][];
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3 min-w-0">
            <EngineIcon engine={engine} className="mt-1" />
            <div className="min-w-0">
              <CardTitle className="text-lg">
                <Link
                  href={`/admin/engines/${encodeURIComponent(engine.slug)}`}
                  className="hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                >
                  {engine.display_name}
                </Link>
              </CardTitle>
              <CardDescription>
                <code className="font-mono">{engine.slug}</code> · {adapterLabel(engine.adapter_type)}
              </CardDescription>
            </div>
          </div>
          <EngineBadges engine={engine} />
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {engine.config_error && (
          <p className="flex items-start gap-1.5 text-sm text-red-700 dark:text-red-400">
            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" aria-hidden />
            {engine.config_error.message}
          </p>
        )}
        {features.length > 0 ? (
          <div className="grid gap-2 md:grid-cols-2">
            {features.map(([feature, cap]) => (
              <FeatureCapacityRow key={feature} engine={engine} feature={feature} cap={cap} />
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">
            {isLocal(engine)
              ? "Nenhuma capacidade declarada. O trabalho continua nos workers deste servidor; a capacidade passa a valer quando uma funcionalidade tem rota."
              : "Nenhuma funcionalidade ligada ainda."}
          </p>
        )}
        <div className="flex flex-wrap items-end justify-between gap-3 pt-1">
          <div className="space-y-1.5">
            <BudgetSummary engine={engine} compact />
            <CredentialsSummary engine={engine} />
          </div>
          <Link
            href={`/admin/engines/${encodeURIComponent(engine.slug)}`}
            className="inline-flex items-center text-sm font-medium text-primary hover:underline"
          >
            Detalhes e ações
            <ChevronRight className="h-4 w-4" aria-hidden />
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}

/** Only the local engine: say that this is complete, and how cloud capacity would be added (setup guide, CLI). */
function FreshInstallCard({ unconfigured }: { unconfigured: boolean }) {
  return (
    <Card className="border-dashed">
      <CardHeader className="pb-3">
        <CardTitle className="text-base flex items-center gap-2">
          <Info className="h-4 w-4 text-muted-foreground" aria-hidden />
          Tudo roda neste servidor
        </CardTitle>
        <CardDescription>
          É tudo o que o Ingestify precisa. Se os jobs às vezes acumulam, um motor na nuvem (uma conta Modal) pode
          absorver o excesso, com um limite de gasto por período que nunca é ultrapassado.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <details className="group">
          <summary className="cursor-pointer text-sm font-medium text-primary hover:underline">
            Como configurar
          </summary>
          <div className="mt-3 space-y-3">
            {unconfigured && (
              <CommandHint
                title="1. Declare a GPU deste servidor e quantas réplicas cada funcionalidade roda"
                commands={[
                  `${ENGINES_CLI} set-gpus gpu0:16:MyGPU`,
                  `${ENGINES_CLI} set-capacity local transcription --workers 1 --gpu-ref gpu0`,
                ]}
              />
            )}
            <CommandHint
              title={`${unconfigured ? "2" : "1"}. Importe uma conta Modal (criada pausada; simulação sem --apply)`}
              commands={[`${ENGINES_CLI} import-modal-toml --limit-usd 30 --apply`]}
              note="Depois ligue funcionalidades, faça o deploy, teste, ative e inclua o motor numa rota: veja a página de cada motor e a aba Roteamento."
            />
          </div>
        </details>
      </CardContent>
    </Card>
  );
}
