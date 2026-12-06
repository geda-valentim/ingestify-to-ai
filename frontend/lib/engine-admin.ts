/**
 * Pure helpers for the engine admin actions (no React, no fetch), so
 * `tests/engine-admin.test.cjs` can load them with `transpileModule`.
 *
 * Every action below maps to an existing route of
 * `backend/api/engine_admin_routes.py`. All of them depend on
 * `require_admin_session`: an effective admin (`/auth/me` `is_admin`) with a
 * login session (Bearer token). API keys and delegated engine bindings are refused.
 */
import type { Binding, Engine, LocalGpuDeclared as LocalGpu } from "@/types/compute";

export type EngineActionId =
  | "activate"
  | "pause"
  | "test"
  | "test-all"
  | "reset-health"
  | "reconcile"
  | "capacity"
  | "gpus";

/** Where the request is executed: in the API process, or handed to worker-remote. */
export type ExecutionSite = "api" | "worker-remote";

export interface EngineActionInfo {
  label: string;
  site: ExecutionSite;
  /** Seconds the API waits for worker-remote before answering REMOTE_WORKER_TIMEOUT. */
  waitSeconds?: number;
}

export const ENGINE_ACTIONS: Record<EngineActionId, EngineActionInfo> = {
  activate: { label: "Ativar", site: "api" },
  pause: { label: "Pausar", site: "api" },
  test: { label: "Testar conexão", site: "worker-remote", waitSeconds: 30 },
  // min(30 s × remote engines, 170 s) in the route.
  "test-all": { label: "Testar todas", site: "worker-remote", waitSeconds: 170 },
  "reset-health": { label: "Zerar saúde", site: "api" },
  reconcile: { label: "Conciliar gasto", site: "worker-remote", waitSeconds: 90 },
  capacity: { label: "Capacidade", site: "api" },
  gpus: { label: "GPUs", site: "api" },
};

/** The sentence every confirmation shows: where the action runs. */
export function executionSiteText(action: EngineActionId): string {
  const info = ENGINE_ACTIONS[action];
  if (info.site === "api") return "Executa na API (imediato).";
  return `Executa no worker-remote (fila de controle). A API espera a resposta por até ${info.waitSeconds} s.`;
}

type Viewer = { is_admin?: boolean } | null | undefined;

/** The engine write routes accept only an effective admin with a login session. */
export function canRunEngineAdmin(user: Viewer): boolean {
  return !!user?.is_admin;
}

/** Which lifecycle actions make sense for this engine (the API refuses or no-ops the others). */
export function lifecycleActions(engine: Pick<Engine, "adapter_type" | "status">): EngineActionId[] {
  const local = engine.adapter_type === "local";
  const out: EngineActionId[] = [engine.status === "active" ? "pause" : "activate"];
  // Local: POST /test answers "needs no connection test" and /reconcile 409 LOCAL_ENGINE_NO_SPEND.
  if (!local) out.push("test");
  out.push("reset-health");
  if (!local) out.push("reconcile");
  return out;
}

/**
 * A managed engine has at least one runtime profile (`engine_control/guards.py`
 * refuses PUT /features/{feature} with RUNTIME_OPERATION_REQUIRED). `runtime-status`
 * lists them; `null` (control disabled, 503 CONTROL_NOT_ENABLED) means unmanaged,
 * because the guard does not run then either.
 */
export function isManagedEngine(
  runtime: { desired?: Record<string, unknown>; applied?: unknown[] } | null | undefined,
): boolean {
  if (!runtime) return false;
  return Object.keys(runtime.desired ?? {}).length > 0 || (runtime.applied ?? []).length > 0;
}

/** Codes returned by an API error body `{detail:{code,message}}`, or null. */
export function errorCode(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const code = (detail as { code?: unknown }).code;
    return typeof code === "string" ? code : null;
  }
  return typeof detail === "string" && /^[A-Z][A-Z0-9_]{3,}$/.test(detail) ? detail : null;
}

/**
 * The extra lines `api/admin_errors.refusal(**extra)` puts beside code/message:
 * `problems` of ENGINE_NOT_ACTIVATABLE (what is missing) and `vram` of
 * CAPACITY_EXCEEDED (the VRAM arithmetic that does not fit).
 */
export function errorProblems(body: unknown): string[] {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) return [];
  const d = detail as { problems?: unknown; vram?: unknown };
  const lines = (v: unknown) =>
    Array.isArray(v) ? v.filter((p): p is string => typeof p === "string") : [];
  return [...lines(d.problems), ...lines(d.vram)];
}

export interface CapacityForm {
  workers: string;
  executions_per_worker: string;
  /** local: a declared GPU ref, "" = CPU; remote: the GPU type */
  device: string;
}

/**
 * The PUT body for a binding. It replaces the whole binding, so fields the form
 * does not edit (cpu, vram_override_gb) are kept from the current one.
 */
export function capacityBody(
  local: boolean,
  form: CapacityForm,
  current: Binding | undefined,
  version: number,
): Binding & { version: number } {
  const body: Binding & { version: number } = {
    workers: Number(form.workers),
    executions_per_worker: Number(form.executions_per_worker),
    version,
  };
  if (current?.cpu !== undefined) body.cpu = current.cpu;
  if (current?.vram_override_gb !== undefined) body.vram_override_gb = current.vram_override_gb;
  const device = form.device.trim();
  if (local) {
    if (device) body.gpu_ref = device;
  } else if (device) {
    body.gpu_type = device;
  }
  return body;
}

/**
 * What a replacement form edits, captured with the engine version it was read at.
 * The PUT sends that captured version, never the one a later poll brought in, so a
 * change made by another admin meanwhile answers 409 VERSION_CONFLICT instead of
 * being overwritten by this stale form.
 */
export interface CapacitySnapshot {
  form: CapacityForm;
  binding: Binding | undefined;
  version: number;
}

export function capacitySnapshot(
  engine: Pick<Engine, "adapter_type" | "features" | "version">,
  feature: string | undefined,
): CapacitySnapshot {
  const local = engine.adapter_type === "local";
  const binding = feature
    ? (engine.features as Record<string, { binding: Binding } | undefined>)[feature]?.binding
    : undefined;
  return {
    form: {
      workers: String(binding?.workers ?? 1),
      executions_per_worker: String(binding?.executions_per_worker ?? 1),
      device: (local ? binding?.gpu_ref : binding?.gpu_type) ?? "",
    },
    binding,
    version: engine.version,
  };
}

export function gpusSnapshot(engine: Pick<Engine, "config" | "version">): {
  rows: GpuRow[];
  version: number;
} {
  return { rows: gpuRows(engine.config.gpus), version: engine.version };
}

/** The engine changed after the form (or confirmation) read it. */
export const VERSION_CONFLICT = "VERSION_CONFLICT";

export interface GpuRow {
  ref: string;
  name: string;
  vram_gb: string;
  vram_reserve_gb: string;
  uuid: string;
}

export function gpuRows(gpus: LocalGpu[] | undefined): GpuRow[] {
  return (gpus ?? []).map((g) => ({
    ref: g.ref,
    name: g.name ?? "",
    vram_gb: String(g.vram_gb),
    vram_reserve_gb: g.vram_reserve_gb === undefined ? "" : String(g.vram_reserve_gb),
    uuid: g.uuid ?? "",
  }));
}

/** The PUT /gpus body: the whole list, with empty optional fields left out (API defaults). */
export function gpusBody(rows: GpuRow[], version: number): { gpus: LocalGpu[]; version: number } {
  return {
    version,
    gpus: rows.map((r) => {
      const g: LocalGpu = { ref: r.ref.trim(), name: r.name.trim(), vram_gb: Number(r.vram_gb) };
      if (r.vram_reserve_gb.trim() !== "") g.vram_reserve_gb = Number(r.vram_reserve_gb);
      if (r.uuid.trim()) g.uuid = r.uuid.trim();
      return g;
    }),
  };
}

/** Results that arrive inside a 200 but mean failure (test `ok:false`, reconcile `error`). */
export interface TestReport {
  ok: boolean;
  code: string | null;
  detail: string | null;
}

export function failedTests(results: Record<string, TestReport>): string[] {
  return Object.entries(results)
    .filter(([, r]) => !r.ok)
    .map(([slug]) => slug);
}
