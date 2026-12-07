"use client";

import { useState } from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { CheckCircle2, ChevronRight, Loader2, Plus, Trash2, XCircle } from "lucide-react";
import { ApiError, computeApi } from "@/lib/api";
import { computeAdminApi, engineControlApi } from "@/lib/engine-control-api";
import {
  ENGINE_ACTIONS,
  canRunEngineAdmin,
  VERSION_CONFLICT,
  capacityBody,
  capacitySnapshot,
  errorCode,
  errorProblems,
  executionSiteText,
  failedTests,
  gpuRows,
  gpusBody,
  gpusSnapshot,
  isManagedEngine,
  lifecycleActions,
  type CapacityForm,
  type EngineActionId,
  type GpuRow,
  type TestReport,
} from "@/lib/engine-admin";
import { useAuthStore } from "@/lib/store/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { AdminError } from "@/components/admin/admin-error";
import {
  CommandHint,
  ENGINES_CLI,
  ENGINES_CLI_REMOTE,
  HealthBadge,
  Pill,
  StatusBadge,
  adminRetry,
  featureTitle,
  formatUsd,
} from "@/components/admin/compute-ui";
import type { Engine, Feature } from "@/types/compute";

const selectClass = "h-10 w-full rounded-md border bg-background px-3 text-sm";

/** Every engine view (list, detail, status) and the engine-control queries. */
function invalidateEngineQueries(client: QueryClient) {
  return Promise.all([
    client.invalidateQueries({ queryKey: ["admin"] }),
    client.invalidateQueries({ queryKey: ["control"] }),
  ]);
}

/** The CLI line, kept as a secondary path behind a closed disclosure. */
export function CliDisclosure({
  commands,
  note,
}: {
  commands: string[];
  note?: React.ReactNode;
}) {
  return (
    <details className="group text-sm">
      <summary className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground">
        <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" aria-hidden />
        Comando equivalente (CLI)
      </summary>
      <CommandHint className="mt-2" title="No servidor" commands={commands} note={note} />
    </details>
  );
}

/** A refused action: the API's message and code, the activation problems, the managed hint. */
function ActionError({ error, onReload }: { error: unknown; onReload?: () => void }) {
  const body = error instanceof ApiError ? error.response.data : null;
  const problems = errorProblems(body);
  const code = errorCode(body);
  return (
    <div className="space-y-2">
      <AdminError error={error} />
      {code === VERSION_CONFLICT && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-amber-500/50 bg-amber-500/5 p-2 text-xs">
          <span className="flex-1 min-w-[12rem]">
            Outro administrador alterou este motor depois que você abriu esta janela. Nada foi
            gravado. Recarregue para ver os dados atuais antes de salvar de novo.
          </span>
          {onReload && (
            <Button size="sm" variant="outline" onClick={onReload}>
              Recarregar dados atuais
            </Button>
          )}
        </div>
      )}
      {problems.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-muted-foreground space-y-0.5">
          {problems.map((p) => (
            <li key={p} className="break-words">
              {p}
            </li>
          ))}
        </ul>
      )}
      {code === "RUNTIME_OPERATION_REQUIRED" && <ManagedNotice />}
    </div>
  );
}

function ManagedNotice() {
  return (
    <p className="rounded-md border border-amber-500/50 bg-amber-500/5 p-2 text-xs">
      Este motor é gerenciado: altere a capacidade pelo perfil de execução, no cartão
      <span className="font-medium"> Operar engine</span> (Configuração → salvar → revisar e aplicar
      a operação).
    </p>
  );
}

/**
 * A button that opens a confirmation dialog. The dialog says where the action
 * runs, sends it once on confirm, and keeps the result or the error open until
 * it is closed.
 */
function ActionDialog<T>({
  action,
  trigger,
  triggerVariant = "outline",
  title,
  children,
  confirmLabel,
  confirmDisabled = false,
  run,
  renderResult,
  onOpenChange,
  onReload,
}: {
  action: EngineActionId;
  trigger: React.ReactNode;
  triggerVariant?: "outline" | "default" | "secondary";
  title: string;
  children?: React.ReactNode;
  confirmLabel?: string;
  confirmDisabled?: boolean;
  run: () => Promise<T>;
  renderResult: (data: T) => React.ReactNode;
  /** Called when the dialog opens or closes: forms reload the engine's current values. */
  onOpenChange?: (open: boolean) => void;
  /**
   * Re-read the engine and re-capture the form and its version (after a
   * VERSION_CONFLICT). Resolves once the dialog holds the fresh data.
   */
  onReload?: () => Promise<void>;
}) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [reloadError, setReloadError] = useState<unknown>(null);
  const mutation = useMutation({
    mutationFn: run,
    // Not awaited: the result shows at once; the engine views refetch in the background.
    onSettled: () => {
      void invalidateEngineQueries(client);
    },
  });
  const wait = ENGINE_ACTIONS[action].waitSeconds;
  const change = (next: boolean) => {
    if (mutation.isPending) return;
    setOpen(next);
    setReloadError(null);
    if (!next) mutation.reset();
    onOpenChange?.(next);
  };
  return (
    <Dialog open={open} onOpenChange={change}>
      <DialogTrigger asChild>
        <Button variant={triggerVariant} size="sm">
          {trigger}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{executionSiteText(action)}</DialogDescription>
        </DialogHeader>
        {/* A refusal keeps the form (a VRAM refusal is the usual one): fix and send again. */}
        {mutation.isError && (
          <ActionError
            error={mutation.error}
            onReload={
              onReload &&
              (async () => {
                setReloadError(null);
                try {
                  await onReload();
                  mutation.reset();
                  void invalidateEngineQueries(client);
                } catch (e) {
                  setReloadError(e);
                }
              })
            }
          />
        )}
        {reloadError != null && <AdminError error={reloadError} title="Não foi possível recarregar o motor" />}
        {!mutation.isSuccess && <div className="space-y-3 text-sm">{children}</div>}
        {mutation.isPending && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground" aria-live="polite">
            <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden />
            {wait ? `Aguardando o worker-remote (até ${wait} s)…` : "Executando…"}
          </p>
        )}
        {mutation.isSuccess && (
          <div className="space-y-2 text-sm" role="status">
            {renderResult(mutation.data)}
          </div>
        )}
        <DialogFooter className="gap-2">
          {mutation.isSuccess ? (
            <Button variant="outline" onClick={() => change(false)}>
              Fechar
            </Button>
          ) : (
            <>
              <Button variant="outline" disabled={mutation.isPending} onClick={() => change(false)}>
                {mutation.isError ? "Fechar" : "Cancelar"}
              </Button>
              <Button
                disabled={mutation.isPending || confirmDisabled}
                onClick={() => mutation.mutate()}
              >
                {mutation.isError ? "Tentar de novo" : confirmLabel ?? ENGINE_ACTIONS[action].label}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function EngineStateResult({ engine, what }: { engine: Engine; what: string }) {
  return (
    <div className="space-y-1">
      <p className="flex items-center gap-1.5">
        <CheckCircle2 className="h-4 w-4 text-green-600" aria-hidden />
        {what}
      </p>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        Agora: <StatusBadge status={engine.status} />
        <HealthBadge health={engine.health} reason={engine.health_reason} />
      </p>
    </div>
  );
}

function TestResult({ report }: { report: TestReport }) {
  return report.ok ? (
    <p className="flex flex-wrap items-center gap-2">
      <Pill tone="ok" icon={CheckCircle2}>teste aprovado</Pill>
      {report.detail && <span className="text-xs text-muted-foreground">{report.detail}</span>}
    </p>
  ) : (
    <div className="space-y-1">
      <Pill tone="bad" icon={XCircle}>teste falhou</Pill>
      {report.detail && <p className="break-words">{report.detail}</p>}
      {report.code && (
        <p className="font-mono text-[11px] text-muted-foreground">Código: {report.code}</p>
      )}
    </div>
  );
}

const ACTION_TEXT: Record<"activate" | "test" | "reset-health" | "reconcile", string> = {
  activate:
    "Exige um teste aprovado mais novo que as credenciais, um orçamento, deploy verificado e executions_per_worker = 1. Se faltar algo, a API recusa e lista o que falta.",
  test: "Testa as credenciais e a implantação sem usar GPU. O resultado fica em “Último teste”. Ativar exige um teste aprovado.",
  "reset-health":
    "Apaga as falhas registradas: a saúde volta a “não verificada” e o contador de falhas seguidas zera. Não testa nada; o próximo trabalho ou teste define a saúde de novo.",
  reconcile:
    "Lê no provedor o gasto do período e compara com o registro local. O maior dos dois conta para o orçamento.",
};

function pauseText(engine: Engine) {
  if (engine.adapter_type !== "local")
    return "O dispatcher deixa de colocar trabalho novo neste motor. O trabalho em andamento termina.";
  const bound = Object.keys(engine.features).map(featureTitle);
  return `Pausar o motor local barra novas colocações de TODAS as suas funcionalidades${
    bound.length ? ` (${bound.join(", ")})` : ""
  } neste servidor, até ativar de novo. O trabalho em andamento termina.`;
}

function lifecycleCommands(engine: Engine): string[] {
  const local = engine.adapter_type === "local";
  const out = [
    engine.status === "active"
      ? `${ENGINES_CLI} pause ${engine.slug}`
      : `${ENGINES_CLI} activate ${engine.slug}`,
  ];
  if (!local) out.push(`${ENGINES_CLI_REMOTE} test --engine ${engine.slug}`);
  return out;
}

/** Ativar/Pausar, Testar conexão, Zerar saúde, Conciliar gasto: the one place for them. */
export function EngineLifecycleActions({ engine }: { engine: Engine }) {
  const user = useAuthStore((s) => s.user);
  const local = engine.adapter_type === "local";
  const allowed = canRunEngineAdmin(user);
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        {local
          ? "Motor embutido: os workers deste servidor. Pausá-lo barra novas colocações de todas as suas funcionalidades."
          : "Pausar deixa o trabalho em andamento terminar e não coloca nada novo."}
      </p>
      {allowed ? (
        <div className="flex flex-wrap gap-2">
          <StatusToggle engine={engine} />
          {lifecycleActions(engine)
            .filter((action) => action !== "pause" && action !== "activate")
            .map((action) => (
              <LifecycleButton key={action} engine={engine} action={action} />
            ))}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          Ativar, pausar, testar, zerar saúde e conciliar gasto exigem um administrador com sessão de
          login (chaves de API e acessos delegados são recusados pela API).
        </p>
      )}
      <CliDisclosure
        commands={lifecycleCommands(engine)}
        note="O teste roda no worker-remote, o único que abre as credenciais."
      />
    </div>
  );
}

/**
 * Ativar or Pausar. One component for both, so the open dialog survives the
 * status flip that its own success causes; the action is frozen while it is open.
 */
function StatusToggle({ engine }: { engine: Engine }) {
  const current: "pause" | "activate" = engine.status === "active" ? "pause" : "activate";
  const [frozen, setFrozen] = useState<{ action: "pause" | "activate"; version: number } | null>(null);
  const action = frozen?.action ?? current;
  // The version the confirmation was read at: a change by someone else answers VERSION_CONFLICT.
  const version = frozen?.version ?? engine.version;
  const name = engine.display_name;
  const local = engine.adapter_type === "local";
  return (
    <ActionDialog
      action={action}
      trigger={action === "pause" ? "Pausar" : "Ativar"}
      triggerVariant={action === "pause" ? "outline" : "default"}
      title={action === "pause" ? `Pausar ${name}?` : `Ativar ${name}?`}
      onOpenChange={(open) => setFrozen(open ? { action: current, version: engine.version } : null)}
      onReload={async () => {
        const fresh = await computeApi.engine(engine.id);
        setFrozen({ action: fresh.status === "active" ? "pause" : "activate", version: fresh.version });
      }}
      run={() =>
        action === "pause"
          ? computeAdminApi.pause(engine.id, version)
          : computeAdminApi.activate(engine.id, version)
      }
      renderResult={(e) => (
        <EngineStateResult engine={e} what={action === "pause" ? "Motor pausado." : "Motor ativado."} />
      )}
    >
      <p>
        {action === "pause"
          ? pauseText(engine)
          : local
            ? "O motor local volta a receber novas colocações em todas as suas funcionalidades."
            : ACTION_TEXT.activate}
      </p>
    </ActionDialog>
  );
}

function LifecycleButton({ engine, action }: { engine: Engine; action: EngineActionId }) {
  const name = engine.display_name;
  switch (action) {
    case "test":
      return (
        <ActionDialog
          action="test"
          trigger="Testar conexão"
          title={`Testar a conexão de ${name}?`}
          run={() => computeAdminApi.test(engine.id)}
          renderResult={(r) => <TestResult report={r} />}
        >
          <p>{ACTION_TEXT.test}</p>
        </ActionDialog>
      );
    case "reset-health":
      return (
        <ActionDialog
          action="reset-health"
          trigger="Zerar saúde"
          title={`Zerar a saúde de ${name}?`}
          run={() => computeAdminApi.resetHealth(engine.id)}
          renderResult={(e) => <EngineStateResult engine={e} what="Falhas apagadas." />}
        >
          <p>{ACTION_TEXT["reset-health"]}</p>
          {engine.health_reason && (
            <p className="text-xs text-muted-foreground">Motivo atual: {engine.health_reason}</p>
          )}
        </ActionDialog>
      );
    case "reconcile":
      return (
        <ActionDialog
          action="reconcile"
          trigger="Conciliar gasto"
          title={`Conciliar o gasto de ${name}?`}
          run={() => computeAdminApi.reconcile(engine.id)}
          renderResult={(r) => <ReconcileResult report={r.reconcile} />}
        >
          <p>{ACTION_TEXT.reconcile}</p>
        </ActionDialog>
      );
    default:
      return null;
  }
}

function ReconcileResult({ report }: { report: Record<string, Record<string, unknown>> }) {
  const rows = Object.entries(report ?? {});
  if (rows.length === 0) return <p>O worker-remote não devolveu nenhum motor.</p>;
  return (
    <ul className="space-y-1">
      {rows.map(([slug, r]) => (
        <li key={slug}>
          <span className="font-mono">{slug}</span>:{" "}
          {r.reported_usd !== undefined && (
            <>
              provedor {formatUsd(r.reported_usd as string)} · registro local{" "}
              {formatUsd(r.ledger_usd as string)}
              {r.unattributed_usd !== undefined && <> · sem atribuição {formatUsd(r.unattributed_usd as string)}</>}
              {typeof r.period === "string" && <> · período desde {r.period}</>}
            </>
          )}
          {typeof r.error === "string" && (
            <span className="block text-red-700 dark:text-red-400 break-words">Problema: {r.error}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** /admin/engines: test every remote engine with credentials in one call. */
export function TestAllEnginesButton({ engines }: { engines: Engine[] }) {
  const user = useAuthStore((s) => s.user);
  const remote = engines.filter((e) => e.adapter_type !== "local");
  if (!canRunEngineAdmin(user) || remote.length === 0) return null;
  return (
    <ActionDialog
      action="test-all"
      trigger="Testar todas"
      title="Testar todos os motores remotos?"
      run={() => computeAdminApi.testAll()}
      renderResult={(r) => {
        const rows = Object.entries(r.results ?? {});
        if (rows.length === 0) return <p>Nenhum motor remoto com credenciais para testar.</p>;
        const failed = failedTests(r.results);
        return (
          <>
          <p className="font-medium">
            {failed.length === 0
              ? `${rows.length} de ${rows.length} aprovados.`
              : `${failed.length} de ${rows.length} falharam: ${failed.join(", ")}.`}
          </p>
          <ul className="space-y-2">
            {rows.map(([slug, report]) => (
              <li key={slug} className="space-y-1">
                <span className="font-mono text-xs">{slug}</span>
                <TestResult report={report} />
              </li>
            ))}
          </ul>
          </>
        );
      }}
    >
      <p>
        Testa, um depois do outro, cada motor remoto com credenciais (pausados também), sem usar GPU.
        Motores sem credenciais ficam de fora.
      </p>
    </ActionDialog>
  );
}

/** Runtime profiles of the engine: shared cache key with the "Operar engine" card. */
export function useEngineManaged(engine: Engine) {
  const runtime = useQuery({
    queryKey: ["control", "runtime", engine.id],
    queryFn: () => engineControlApi.status(engine.id),
    refetchInterval: 5000,
    retry: adminRetry,
  });
  // `loading` stays true only while the first answer is pending (an error ends it).
  return { managed: isManagedEngine(runtime.data), loading: runtime.isLoading };
}

/**
 * Edit (or add) a feature binding. A managed engine refuses this write with
 * RUNTIME_OPERATION_REQUIRED, so it gets an explanation instead of a form.
 */
export function CapacityEditor({
  engine,
  feature,
  managed,
  loading = false,
}: {
  engine: Engine;
  feature?: Feature;
  managed: boolean;
  /** runtime-status not answered yet: show nothing rather than a form that may be refused. */
  loading?: boolean;
}) {
  const user = useAuthStore((s) => s.user);
  if (!canRunEngineAdmin(user) || loading) return null;
  if (managed) return <ManagedNotice />;
  return <CapacityForm engine={engine} feature={feature} />;
}

/** The binding is read from `engine` when the dialog opens (capacitySnapshot), not from a prop. */
function CapacityForm({ engine, feature }: { engine: Engine; feature?: Feature }) {
  const local = engine.adapter_type === "local";
  // Form, binding and version are captured together when the dialog opens (not
  // re-read from the 10 s poll): the PUT carries the version the form was read at.
  const [snap, setSnap] = useState(() => capacitySnapshot(engine, feature));
  const [form, setForm] = useState<CapacityForm>(snap.form);
  const [target, setTarget] = useState<string>(feature ?? "");
  const capture = (source: Engine) => {
    const next = capacitySnapshot(source, feature);
    setSnap(next);
    setForm(next.form);
  };
  const adapters = useQuery({ queryKey: ["admin", "adapters"], queryFn: computeApi.adapters });
  const descriptor = adapters.data?.find((a) => a.type === engine.adapter_type);
  const freeFeatures = (descriptor?.features ?? []).filter((f) => !(f in engine.features));
  const gpuOptions = Array.isArray(descriptor?.gpu_options) ? descriptor.gpu_options : [];
  const workers = Number(form.workers);
  const executions = Number(form.executions_per_worker);
  const invalid =
    !target ||
    !Number.isInteger(workers) ||
    workers < 0 ||
    !Number.isInteger(executions) ||
    executions < 1 ||
    (!local && gpuOptions.length > 0 && !form.device.trim());
  const id = `${engine.id}-${feature ?? "new"}`;
  if (!feature && freeFeatures.length === 0) return null;
  return (
    <ActionDialog
      action="capacity"
      trigger={feature ? "Editar capacidade" : <><Plus className="h-4 w-4 mr-1" aria-hidden />Adicionar funcionalidade</>}
      title={feature ? `Capacidade de ${featureTitle(feature)}` : "Adicionar funcionalidade"}
      confirmLabel="Salvar capacidade"
      confirmDisabled={invalid}
      onOpenChange={(open) => {
        if (!open) return;
        capture(engine);
        setTarget(feature ?? "");
      }}
      onReload={async () => capture(await computeApi.engine(engine.id))}
      run={() =>
        computeAdminApi.setCapacity(engine.id, target, capacityBody(local, form, snap.binding, snap.version))
      }
      renderResult={() => <p>Capacidade salva e validada contra a VRAM.</p>}
    >
      {!feature && (
        <div className="space-y-1">
          <Label htmlFor={`${id}-feature`}>Funcionalidade</Label>
          <select
            id={`${id}-feature`}
            className={selectClass}
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          >
            <option value="">Selecione</option>
            {freeFeatures.map((f) => (
              <option key={f} value={f}>
                {featureTitle(f)}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${id}-workers`}>{local ? "Réplicas" : "Containers"}</Label>
          <Input
            id={`${id}-workers`}
            type="number"
            min={0}
            step={1}
            value={form.workers}
            onChange={(e) => setForm({ ...form, workers: e.target.value })}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${id}-executions`}>Execuções simultâneas por {local ? "réplica" : "container"}</Label>
          <Input
            id={`${id}-executions`}
            type="number"
            min={1}
            step={1}
            value={form.executions_per_worker}
            onChange={(e) => setForm({ ...form, executions_per_worker: e.target.value })}
          />
        </div>
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${id}-device`}>{local ? "GPU declarada" : "Tipo de GPU"}</Label>
        {local ? (
          <select
            id={`${id}-device`}
            className={selectClass}
            value={form.device}
            onChange={(e) => setForm({ ...form, device: e.target.value })}
          >
            <option value="">CPU (sem GPU)</option>
            {(engine.config.gpus ?? []).map((g) => (
              <option key={g.ref} value={g.ref}>
                {g.ref}
                {g.name ? ` · ${g.name}` : ""} · {g.vram_gb} GB
              </option>
            ))}
          </select>
        ) : gpuOptions.length > 0 ? (
          <select
            id={`${id}-device`}
            className={selectClass}
            value={form.device}
            onChange={(e) => setForm({ ...form, device: e.target.value })}
          >
            <option value="">Selecione</option>
            {gpuOptions.map((g) => (
              <option key={g.gpu_type} value={g.gpu_type}>
                {g.gpu_type} · {g.vram_gb} GB · {formatUsd(g.usd_per_hour)}/h
              </option>
            ))}
          </select>
        ) : (
          <Input
            id={`${id}-device`}
            value={form.device}
            placeholder="opcional"
            onChange={(e) => setForm({ ...form, device: e.target.value })}
          />
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        {local
          ? "A API valida contra a VRAM declarada. Depois, suba o mesmo número de réplicas no servidor (comando abaixo do cartão)."
          : "Depois de salvar, este binding não recebe trabalho novo até o próximo deploy verificado."}
      </p>
    </ActionDialog>
  );
}

/** Declared physical GPUs of the local engine (PUT /gpus replaces the whole list). */
export function GpusEditor({ engine }: { engine: Engine }) {
  const user = useAuthStore((s) => s.user);
  // Rows and version captured together when the dialog opens (see CapacityForm).
  const [snapVersion, setSnapVersion] = useState(engine.version);
  const [rows, setRows] = useState<GpuRow[]>(() => gpuRows(engine.config.gpus));
  const capture = (source: Engine) => {
    const next = gpusSnapshot(source);
    setRows(next.rows);
    setSnapVersion(next.version);
  };
  if (!canRunEngineAdmin(user)) return null;
  const update = (i: number, patch: Partial<GpuRow>) =>
    setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const refs = rows.map((r) => r.ref.trim());
  const invalid =
    new Set(refs).size !== refs.length ||
    rows.some(
    (r) =>
      !/^[a-z0-9][a-z0-9_-]*$/.test(r.ref.trim()) ||
      !(Number(r.vram_gb) > 0) ||
      (r.vram_reserve_gb.trim() !== "" && !(Number(r.vram_reserve_gb) >= 0)),
  );
  return (
    <ActionDialog
      action="gpus"
      trigger="Editar GPUs"
      title="GPUs declaradas deste servidor"
      confirmLabel="Salvar GPUs"
      confirmDisabled={invalid}
      onOpenChange={(open) => open && capture(engine)}
      onReload={async () => capture(await computeApi.engine(engine.id))}
      run={() => computeAdminApi.setGpus(engine.id, gpusBody(rows, snapVersion))}
      renderResult={() => <p>GPUs salvas; todos os bindings foram revalidados.</p>}
    >
      <p className="text-xs text-muted-foreground">
        A lista substitui a atual. Todos os bindings são revalidados; se algum deixar de caber na VRAM, a
        API recusa (CAPACITY_EXCEEDED). Uma lista vazia faz tudo rodar em CPU.
      </p>
      {rows.map((r, i) => (
        <fieldset key={i} className="grid gap-2 rounded-md border p-3 sm:grid-cols-2">
          <legend className="px-1 text-xs text-muted-foreground">GPU {i + 1}</legend>
          <div className="space-y-1">
            <Label htmlFor={`gpu-${i}-ref`}>Referência</Label>
            <Input id={`gpu-${i}-ref`} value={r.ref} placeholder="gpu0" onChange={(e) => update(i, { ref: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`gpu-${i}-name`}>Nome</Label>
            <Input id={`gpu-${i}-name`} value={r.name} placeholder="RTX 4060 Ti" onChange={(e) => update(i, { name: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`gpu-${i}-vram`}>VRAM (GB)</Label>
            <Input id={`gpu-${i}-vram`} type="number" min={0} step="any" value={r.vram_gb} onChange={(e) => update(i, { vram_gb: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`gpu-${i}-reserve`}>Reserva (GB, vazio = padrão)</Label>
            <Input id={`gpu-${i}-reserve`} type="number" min={0} step="any" value={r.vram_reserve_gb} onChange={(e) => update(i, { vram_reserve_gb: e.target.value })} />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor={`gpu-${i}-uuid`}>UUID (opcional)</Label>
            <Input id={`gpu-${i}-uuid`} value={r.uuid} onChange={(e) => update(i, { uuid: e.target.value })} />
          </div>
          <div className="sm:col-span-2">
            <Button variant="ghost" size="sm" onClick={() => setRows(rows.filter((_, j) => j !== i))}>
              <Trash2 className="h-4 w-4 mr-1" aria-hidden />
              Remover
            </Button>
          </div>
        </fieldset>
      ))}
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          setRows([...rows, { ref: `gpu${rows.length}`, name: "", vram_gb: "", vram_reserve_gb: "", uuid: "" }])
        }
      >
        <Plus className="h-4 w-4 mr-1" aria-hidden />
        Adicionar GPU
      </Button>
    </ActionDialog>
  );
}
