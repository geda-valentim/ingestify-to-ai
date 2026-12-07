import type { EngineWorkers } from "@/types/engine-usage";

/**
 * The job list's admin-only "Worker" filter (GET /jobs?engine=&worker=).
 *
 * One <select> holds both levels: an engine (every job with an attempt there) or
 * one worker of an engine (the same attempt ran on both). A choice is the pair
 * `{engine, worker}`, encoded in the option value; "" is "Todos".
 */
export interface WorkerChoice {
  engine: string | null;
  worker: string | null;
}

export interface WorkerOption {
  value: string;
  label: string;
}

export interface WorkerGroup {
  label: string;
  options: WorkerOption[];
}

export const ALL_WORKERS = "";

export function encodeWorkerChoice(choice: WorkerChoice): string {
  if (!choice.engine && !choice.worker) return ALL_WORKERS;
  return JSON.stringify([choice.engine ?? null, choice.worker ?? null]);
}

export function decodeWorkerChoice(value: string): WorkerChoice {
  if (!value) return { engine: null, worker: null };
  try {
    const parsed = JSON.parse(value);
    if (Array.isArray(parsed) && parsed.length === 2) {
      const [engine, worker] = parsed;
      return {
        engine: typeof engine === "string" && engine ? engine : null,
        worker: typeof worker === "string" && worker ? worker : null,
      };
    }
  } catch {
    // fall through: an unknown value is no filter
  }
  return { engine: null, worker: null };
}

function engineLabel(engine: { engine: string; adapter_type: string }): string {
  return engine.adapter_type === "local" ? "Local" : engine.engine;
}

/**
 * Groups for the select: one per engine ("Todos em <engine>" then its workers).
 * The current choice stays selectable even when the period no longer lists it
 * (a shared link, or a container that has gone quiet).
 */
export function workerGroups(data: EngineWorkers | undefined, current: WorkerChoice): WorkerGroup[] {
  const groups: WorkerGroup[] = (data?.engines ?? []).map((e) => ({
    label: engineLabel(e),
    options: [
      { value: encodeWorkerChoice({ engine: e.engine, worker: null }), label: `Todos em ${engineLabel(e)} (${e.jobs} jobs na plataforma)` },
      ...e.workers.map((w) => ({
        value: encodeWorkerChoice({ engine: e.engine, worker: w.worker }),
        label: `${w.worker} (${w.jobs} jobs na plataforma)`,
      })),
    ],
  }));
  const value = encodeWorkerChoice(current);
  if (value !== ALL_WORKERS && !groups.some((g) => g.options.some((o) => o.value === value))) {
    groups.push({ label: "Seleção atual", options: [{ value, label: workerChoiceLabel(current) }] });
  }
  return groups;
}

/** Short text of a choice, for the applied-filter chip. */
export function workerChoiceLabel(choice: WorkerChoice): string {
  if (choice.engine && choice.worker) return `${choice.engine} · ${choice.worker}`;
  return choice.worker ?? choice.engine ?? "Todos";
}

/**
 * Whose jobs the admin list shows (GET /jobs?owner=). `all` needs the same
 * permission as the Worker filter; anyone else, or any other value in a shared
 * link, gets their own jobs and never sends the parameter (the API would 403/422).
 */
export type OwnerScope = "me" | "all";

export function parseOwnerScope(value: string | null, allowed: boolean): OwnerScope {
  return allowed && value === "all" ? "all" : "me";
}

/**
 * A row of another user (only `owner=all` brings `owner`). Its detail, result
 * and actions answer 404 for the admin, so the row is shown but not opened.
 * An orphaned job (`owner: null`) is not the caller's either.
 */
export function isForeignJob(owner: { id: string } | null | undefined, userId: string | null | undefined): boolean {
  if (owner === undefined) return false;
  return owner === null || !userId || owner.id !== userId;
}

/** A worker is picked but the list is still only the admin's own jobs. */
export function ownerHint(scope: OwnerScope, choice: WorkerChoice): boolean {
  return scope === "me" && !!(choice.engine || choice.worker);
}
