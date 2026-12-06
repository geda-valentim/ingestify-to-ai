import type { Feature } from "@/types/compute";

/** GET /admin/engines/usage-stats and /admin/engines/usage (platform.routing.read). */

export type UsagePeriod = "24h" | "7d" | "30d";
export type UsageGroupBy = "engine" | "worker";

export interface UsageStatsRow {
  engine: string;
  engine_name: string;
  adapter_type: string;
  /** Local: Celery node (`ingestify-audio@<host>`) or, on older rows, the host; remote: the container. */
  worker: string | null;
  attempts: number;
  succeeded: number;
  failed: number;
  cancelled: number;
  in_flight: number;
  released: number;
  failed_by_code: Record<string, number>;
  avg_measured_seconds: number | null;
  p50_measured_seconds: number | null;
  p95_measured_seconds: number | null;
  avg_reported_seconds: number | null;
  avg_cold_start_seconds: number | null;
  media_seconds: number | null;
  /** Media seconds per measured second (wall clock of the attempt). */
  speed: number | null;
  /** Media seconds per executed second (reported by the container, else measured). */
  exec_speed: number | null;
  actual_usd: string;
  last_attempt_at: string | null;
}

export interface UsageStats {
  period: UsagePeriod;
  since: string;
  until: string;
  feature: Feature | null;
  group_by: UsageGroupBy;
  rows: UsageStatsRow[];
  /** More groups than `max_groups` exist: `rows` keeps those with the most attempts. */
  truncated: boolean;
  max_groups: number;
}

export interface UsageAttempt {
  usage_id: number;
  feature: string;
  subject_type: string | null;
  subject_id: string | null;
  attempt: number | null;
  engine: string;
  adapter_type: string;
  worker: string | null;
  holder: string | null;
  placed_by: string | null;
  gpu_type: string | null;
  status: string;
  outcome: string | null;
  created_at: string | null;
  exec_started_at: string | null;
  exec_ended_at: string | null;
  finished_at: string | null;
  wait_seconds: number | null;
  measured_seconds: number | null;
  reported_seconds: number | null;
  cold_start_seconds: number | null;
  media_seconds: number | null;
  actual_usd: string | null;
  reserved_usd: string | null;
  error_code: string | null;
  error_detail: string | null;
}

/** One page of a job's attempts, oldest first. */
export interface JobUsage {
  job_id: string;
  attempts: UsageAttempt[];
  /** Every attempt of the job, across pages. */
  total: number;
  has_more: boolean;
  /** Pass as `cursor` for the next page; null on the last one. */
  next_cursor: number | null;
}

/** GET /admin/engines/workers (platform.routing.read): options of the job list's worker filter. */
export interface EngineWorkerRow {
  /** Local: Celery node (or, on older rows, the host); remote: the container. */
  worker: string;
  attempts: number;
  jobs: number;
  last_attempt_at: string | null;
}

export interface EngineWorkersEngine {
  engine: string;
  engine_name: string;
  adapter_type: string;
  attempts: number;
  /** Distinct jobs with an attempt on this engine (every user's). */
  jobs: number;
  workers: EngineWorkerRow[];
}

export interface EngineWorkers {
  period: UsagePeriod;
  since: string;
  until: string;
  feature: Feature | null;
  /** Every engine, workers sorted by label. */
  engines: EngineWorkersEngine[];
  /** More workers than `max_workers` ran in the period: the busiest are kept. */
  truncated: boolean;
  max_workers: number;
}
