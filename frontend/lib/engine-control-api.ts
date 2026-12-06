import { API_URL, ApiError, PT_LANGUAGE, apiFetch, getHeaders } from "./api";
import type { Binding, Engine, LocalGpuDeclared } from "@/types/compute";
import type { TestReport } from "./engine-admin";
import type {
  Capabilities,
  ModelProfile,
  RuntimeProfile,
  ProfileRevision,
  ControlPlan,
  Operation,
  OperationEvent,
  RuntimeStatus,
} from "@/types/engine-control";

export async function controlRequest<T>(
  path: string,
  method = "GET",
  body?: unknown,
  extra?: Record<string, string>,
): Promise<T> {
  const r = await apiFetch(`${API_URL}${path}`, {
    method,
    headers: {
      ...getHeaders(true),
      // Admin screens are Portuguese, so the API's messages and next steps are too.
      ...PT_LANGUAGE,
      "Content-Type": "application/json",
      ...extra,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : detail?.message || detail?.code || `Error ${r.status}`;
    throw new ApiError(r.status, data, message);
  }
  return data as T;
}
const engine = (id: string) => `/admin/engines/${encodeURIComponent(id)}`;
export function createIdempotencyKey(): string {
  // getRandomValues also works on HTTP LAN origins, unlike randomUUID.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

export const engineControlApi = {
  capabilities: (id: string, feature?: string) =>
    controlRequest<Capabilities>(
      `${engine(id)}/capabilities${feature ? `?feature=${encodeURIComponent(feature)}` : ""}`,
    ),
  adapters: () =>
    controlRequest<Capabilities[]>("/admin/engine-control-adapters"),
  models: () => controlRequest<ModelProfile[]>("/admin/model-profiles"),
  create: (body: {
    adapter_type: string;
    display_name: string;
    slug: string;
  }) => controlRequest<{ id: string }>("/admin/engines", "POST", body),
  profile: (id: string, feature: string) =>
    controlRequest<ProfileRevision | null>(
      `${engine(id)}/runtime-profile?feature=${encodeURIComponent(feature)}`,
    ),
  save: (
    id: string,
    feature: string,
    version: number,
    profile: RuntimeProfile,
  ) =>
    controlRequest<ProfileRevision>(`${engine(id)}/runtime-profile`, "PUT", {
      feature,
      version,
      profile,
    }),
  status: (id: string) =>
    controlRequest<RuntimeStatus>(`${engine(id)}/runtime-status`),
  plan: (id: string, body: unknown) =>
    controlRequest<ControlPlan>(`${engine(id)}/operation-plans`, "POST", body),
  /** `confirmPaidOperation` comes from the review's explicit cost checkbox. */
  execute: (
    id: string,
    plan: ControlPlan,
    key: string,
    confirmPaidOperation: boolean,
  ) =>
    controlRequest<Operation>(
      `${engine(id)}/operations`,
      "POST",
      {
        plan_id: plan.plan_id,
        plan_hash: plan.plan_hash,
        confirm_paid_operation: confirmPaidOperation,
      },
      { "Idempotency-Key": key },
    ),
  history: (id: string) =>
    controlRequest<{ operations: Operation[] }>(
      `/admin/engine-operations?engine_id=${encodeURIComponent(id)}`,
    ),
  snapshot: (op: string) =>
    controlRequest<Operation>(`/admin/engine-operations/${op}`),
  events: (op: string, after: number) =>
    controlRequest<{
      events: OperationEvent[];
      next: number;
      has_more: boolean;
      state: string;
    }>(`/admin/engine-operations/${op}/events?after=${after}`),
  cancel: (op: string) =>
    controlRequest<Operation>(`/admin/engine-operations/${op}/cancel`, "POST"),
  recover: (op: string) =>
    controlRequest<Operation>(`/admin/engine-operations/${op}/recover`, "POST"),
  quick: (
    id: string,
    action: string,
    version: number,
    body: Record<string, unknown> = {},
  ) =>
    controlRequest<unknown>(
      `${engine(id)}/${action}`,
      ["budget", "credentials", "gpus"].includes(action) ? "PUT" : "POST",
      { version, ...body },
    ),
};

/**
 * Engine lifecycle, capacity and GPU writes of `backend/api/engine_admin_routes.py`
 * (all `require_admin_session`). activate, pause, reset-health, capacity and GPUs
 * run in the API; test, test-all and reconcile are sent to worker-remote through
 * the control queue and the API waits for the answer.
 */
export const computeAdminApi = {
  activate: (id: string, version: number) =>
    controlRequest<Engine>(`${engine(id)}/activate`, "POST", { version }),
  pause: (id: string, version: number) =>
    controlRequest<Engine>(`${engine(id)}/pause`, "POST", { version }),
  resetHealth: (id: string) =>
    controlRequest<Engine>(`${engine(id)}/reset-health`, "POST"),
  test: (id: string) =>
    controlRequest<TestReport & { engine?: Engine }>(
      `${engine(id)}/test`,
      "POST",
    ),
  testAll: () =>
    controlRequest<{ results: Record<string, TestReport> }>(
      "/admin/engines/test-all",
      "POST",
    ),
  reconcile: (id: string) =>
    controlRequest<{
      reconcile: Record<string, Record<string, unknown>>;
      engine: Engine;
    }>(`${engine(id)}/reconcile`, "POST"),
  setCapacity: (
    id: string,
    feature: string,
    body: Binding & { version: number },
  ) =>
    controlRequest<Engine>(
      `${engine(id)}/features/${encodeURIComponent(feature)}`,
      "PUT",
      body,
    ),
  setGpus: (id: string, body: { gpus: LocalGpuDeclared[]; version: number }) =>
    controlRequest<Engine>(`${engine(id)}/gpus`, "PUT", body),
};
