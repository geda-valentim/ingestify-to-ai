import { controlRequest as request } from "./engine-control-api";
import type { Feature } from "@/types/compute";
import type { JobUsage, UsageGroupBy, UsagePeriod, UsageStats } from "@/types/engine-usage";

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
  ofJob: (jobId: string) =>
    request<JobUsage>(`/admin/engines/usage?job_id=${encodeURIComponent(jobId)}`),
};
