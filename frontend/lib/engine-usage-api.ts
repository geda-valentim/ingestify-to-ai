import { controlRequest as request } from "./engine-control-api";
import type { Feature } from "@/types/compute";
import type { EngineWorkers, JobUsage, UsageGroupBy, UsagePeriod, UsageStats } from "@/types/engine-usage";

/**
 * Execution statistics of routed work (engine_usage): both reads need
 * `platform.routing.read`, like /admin/engines/status.
 */
export const engineUsageApi = {
  stats: (params: { feature?: Feature | ""; period: UsagePeriod; group_by: UsageGroupBy }) => {
    const query = new URLSearchParams({ period: params.period, group_by: params.group_by });
    if (params.feature) query.set("feature", params.feature);
    return request<UsageStats>(`/admin/engines/usage-stats?${query.toString()}`);
  },
  /** Every engine and the workers that ran attempts in the period (job list filter). */
  workers: (period: UsagePeriod = "7d") =>
    request<EngineWorkers>(`/admin/engines/workers?period=${period}`),
  /** One page of a job's attempts; `cursor` is the previous page's `next_cursor`. */
  ofJob: (jobId: string, cursor?: number | null, limit = 100) => {
    const query = new URLSearchParams({ job_id: jobId, limit: String(limit) });
    if (cursor !== undefined && cursor !== null) query.set("cursor", String(cursor));
    return request<JobUsage>(`/admin/engines/usage?${query.toString()}`);
  },
};
