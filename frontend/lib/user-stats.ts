/**
 * Admin → Usuários → perfil: the pure logic of the statistics section (period
 * presets, URL state, series stacking, axis scale, labels). No runtime imports, so
 * tests/user-stats.test.cjs can transpile and run it on its own.
 */
import type {
  AdminUserStats,
  AdminUserStatsSeriesPoint,
  StatsGranularity,
  StatsKind,
} from "@/types/admin-users";

export const MAX_RANGE_DAYS = 366;

/**
 * The zone of every day and bucket on the page: the only zone the API's aggregates
 * keep (computed per local day of America/Sao_Paulo every 30 minutes).
 */
export const STATS_TIME_ZONE = "America/Sao_Paulo";

/** A naive UTC timestamp of the API ("2026-12-14T13:37:00.123") as a Date. */
function apiInstant(iso: string): Date | null {
  const withZone = /([zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`;
  const date = new Date(withZone);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** When the aggregates were computed, as "14/12/2026 10:37" in the platform zone. */
export function formatComputedAt(iso: string | null | undefined, timeZone: string = STATS_TIME_ZONE): string {
  if (!iso) return "—";
  const date = apiInstant(iso);
  if (!date) return iso;
  const parts = new Intl.DateTimeFormat("pt-BR", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("day")}/${get("month")}/${get("year")} ${get("hour")}:${get("minute")}`;
}

/** A forced refresh still on its way: the button waits and the state is polled. */
export function isRefreshActive(state: string | null | undefined): boolean {
  return state === "queued" || state === "running";
}

/**
 * The refresh state to show: the one read last, from the polling (GET .../refresh,
 * or the POST answer) or from the statistics themselves (`stats.refresh`). A stale
 * polled value must never hide a newer statistics load, nor the opposite.
 */
export function pickRefresh<T>(polled: T | undefined, polledAt: number, fromStats: T | undefined,
                               statsAt: number): T | undefined {
  if (polled === undefined) return fromStats;
  if (fromStats === undefined) return polled;
  return polledAt > statsAt ? polled : fromStats;
}

/** The later of two API instants (either may be missing). */
export function newestInstant(a: string | null | undefined, b: string | null | undefined): string | null {
  if (!a) return b ?? null;
  if (!b) return a;
  const ta = apiInstant(a)?.getTime() ?? 0;
  const tb = apiInstant(b)?.getTime() ?? 0;
  return ta >= tb ? a : b;
}

/** Label of the refresh button for a refresh state. */
export function refreshLabel(state: string | null | undefined): string {
  if (state === "queued") return "Na fila…";
  if (state === "running") return "Recalculando…";
  return "Forçar atualização";
}

export type PeriodPreset = "7d" | "30d" | "90d" | "12m" | "custom";

export const PERIOD_PRESETS: { value: PeriodPreset; label: string }[] = [
  { value: "7d", label: "7 dias" },
  { value: "30d", label: "30 dias" },
  { value: "90d", label: "90 dias" },
  { value: "12m", label: "12 meses" },
  { value: "custom", label: "Personalizado" },
];

export const GRANULARITIES: { value: StatsGranularity; label: string }[] = [
  { value: "day", label: "Dia" },
  { value: "month", label: "Mês" },
];

export const KINDS: StatsKind[] = ["document", "transcription", "image"];

export const KIND_LABELS: Record<StatsKind, string> = {
  document: "Conversão de documento",
  transcription: "Transcrição",
  image: "Imagem / visão",
};

/** Short names for the chart legend. */
export const KIND_SHORT_LABELS: Record<StatsKind, string> = {
  document: "Documento",
  transcription: "Transcrição",
  image: "Imagem",
};

export const OPERATION_LABELS: Record<string, string> = {
  "document:plain": "Conversão",
  "document:describe_images": "+ descrição de figuras",
  "document:ocr_images": "+ OCR de figuras",
  "document:describe_ocr_images": "+ descrição e OCR de figuras",
  "transcription:file": "Arquivo",
  "transcription:live": "Ao vivo",
  "image:describe": "descrição de imagem",
  "image:ocr": "OCR de imagem",
  "image:analyze": "tarefa de visão",
  "image:full": "análise completa de imagem",
  "image:faces": "análise facial",
};

export function operationLabel(kind: string, operation: string): string {
  return OPERATION_LABELS[`${kind}:${operation}`] ?? operation;
}

export const SOURCE_LABELS: Record<string, string> = {
  file: "Arquivo enviado",
  url: "URL",
  gdrive: "Google Drive",
  dropbox: "Dropbox",
  audio: "Áudio",
  image: "Imagem",
  unknown: "Desconhecida",
};

export const TIER_LABELS: Record<string, string> = {
  standard: "Padrão (standard)",
  priority: "Prioritário (priority)",
  flex: "Flexível (flex)",
};

// --- dates (calendar days as "YYYY-MM-DD", computed in UTC so no zone shifts them) ---

function parseDay(day: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!m) return null;
  const date = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return date.getUTCMonth() === Number(m[2]) - 1 ? date : null;
}

export function isDay(day: string | null | undefined): day is string {
  return !!day && parseDay(day) !== null;
}

export function addDays(day: string, n: number): string {
  const date = parseDay(day);
  if (!date) return day;
  date.setUTCDate(date.getUTCDate() + n);
  return date.toISOString().slice(0, 10);
}

/** Whole days from `from` to `to` (0 for the same day). */
export function daysBetween(from: string, to: string): number {
  const a = parseDay(from);
  const b = parseDay(to);
  if (!a || !b) return NaN;
  return Math.round((b.getTime() - a.getTime()) / 86_400_000);
}

/** Today in an IANA zone, "YYYY-MM-DD". */
export function todayIn(timeZone: string, now: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
    return `${get("year")}-${get("month")}-${get("day")}`;
  } catch {
    return now.toISOString().slice(0, 10);
  }
}

export interface StatsPeriod {
  preset: PeriodPreset;
  from: string;
  to: string;
  granularity: StatsGranularity;
}

/** from/to of a preset ending today; 12 months reads better by month. */
export function presetPeriod(preset: Exclude<PeriodPreset, "custom">, today: string): StatsPeriod {
  const days = { "7d": 7, "30d": 30, "90d": 90, "12m": 365 }[preset];
  return {
    preset,
    from: addDays(today, -(days - 1)),
    to: today,
    granularity: preset === "12m" ? "month" : "day",
  };
}

/** null when the API would accept the range, else the reason in pt-BR. */
export function rangeError(from: string, to: string): string | null {
  if (!isDay(from) || !isDay(to)) return "Informe as duas datas.";
  const days = daysBetween(from, to);
  if (days < 0) return "A data inicial deve ser igual ou anterior à final.";
  if (days >= MAX_RANGE_DAYS) return `O período tem no máximo ${MAX_RANGE_DAYS} dias.`;
  return null;
}

/**
 * The period kept in the page URL (?p=30d or ?from=&to=, plus &g=month), so a link
 * reopens the same view. Anything invalid falls back to the last 30 days.
 */
export function periodFromQuery(get: (key: string) => string | null, today: string): StatsPeriod {
  const g = get("g") === "month" ? "month" : get("g") === "day" ? "day" : null;
  const from = get("from");
  const to = get("to");
  if (from && to && rangeError(from, to) === null) {
    return { preset: "custom", from, to, granularity: g ?? "day" };
  }
  const p = get("p");
  const preset = p === "7d" || p === "90d" || p === "12m" ? p : "30d";
  const period = presetPeriod(preset, today);
  return g ? { ...period, granularity: g } : period;
}

export function periodToQuery(period: StatsPeriod): Record<string, string> {
  const base: Record<string, string> =
    period.preset === "custom" ? { from: period.from, to: period.to } : { p: period.preset };
  const natural = period.preset === "12m" ? "month" : "day";
  return period.granularity === natural ? base : { ...base, g: period.granularity };
}

// --- labels ----------------------------------------------------------------------

const MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];

/** "2026-06-15" → "15/06"; "2026-06" → "jun/26". */
export function bucketLabel(bucket: string, granularity: StatsGranularity): string {
  if (granularity === "month" || bucket.length === 7) {
    const [y, m] = bucket.split("-");
    const month = MONTHS[Number(m) - 1];
    return month && y ? `${month}/${y.slice(2)}` : bucket;
  }
  const [, m, d] = bucket.split("-");
  return m && d ? `${d}/${m}` : bucket;
}

/** "2026-06-15" → "15/06/2026"; "2026-06" → "jun/2026". For tooltips and the table. */
export function bucketLongLabel(bucket: string, granularity: StatsGranularity): string {
  if (granularity === "month" || bucket.length === 7) {
    const [y, m] = bucket.split("-");
    const month = MONTHS[Number(m) - 1];
    return month && y ? `${month}/${y}` : bucket;
  }
  const [y, m, d] = bucket.split("-");
  return y && m && d ? `${d}/${m}/${y}` : bucket;
}

/** Completed share of the finished jobs; null when nothing finished. */
export function successRate(byStatus: Record<string, number>): number | null {
  const done = byStatus.completed ?? 0;
  const finished = done + (byStatus.failed ?? 0) + (byStatus.cancelled ?? 0) + (byStatus.partial ?? 0);
  return finished > 0 ? done / finished : null;
}

export function formatPercent(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined) return "—";
  return `${(ratio * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`;
}

/** A duration in seconds as "42 s", "3,5 min" or "1,2 h". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 60) return `${seconds.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} s`;
  if (seconds < 3600) return `${(seconds / 60).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} min`;
  return `${(seconds / 3600).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} h`;
}

/** Media length: minutes up to an hour, then hours. */
export function formatMedia(seconds: number | null | undefined): string {
  if (!seconds) return "0 min";
  if (seconds < 3600) return `${Math.round(seconds / 60).toLocaleString("pt-BR")} min`;
  return `${(seconds / 3600).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} h`;
}

// --- chart -----------------------------------------------------------------------

export type ChartMetric = "jobs" | "failed" | "bytes" | "remote_usd";

export const CHART_METRICS: { value: ChartMetric; label: string }[] = [
  { value: "jobs", label: "Pedidos" },
  { value: "failed", label: "Falhas" },
  { value: "bytes", label: "Volume" },
  { value: "remote_usd", label: "Gasto remoto" },
];

export interface ChartSegment {
  key: string;
  value: number;
}

export interface ChartBar {
  bucket: string;
  total: number;
  /** Bottom to top; only "jobs" is split by kind. */
  segments: ChartSegment[];
}

export function chartBars(series: AdminUserStatsSeriesPoint[], metric: ChartMetric): ChartBar[] {
  return series.map((point) => {
    if (metric === "jobs") {
      const segments = KINDS.map((kind) => ({ key: kind, value: point.by_kind[kind] ?? 0 }));
      return { bucket: point.bucket, total: point.jobs, segments };
    }
    const value = point[metric] ?? 0;
    return { bucket: point.bucket, total: value, segments: [{ key: metric, value }] };
  });
}

/** A round axis maximum (1, 2, 2.5, 5 × 10^n) at or above `max`, with its ticks. */
export function niceScale(max: number, tickCount = 4): { max: number; ticks: number[] } {
  if (!(max > 0)) return { max: 1, ticks: [0, 1] };
  const rough = max / tickCount;
  const power = Math.pow(10, Math.floor(Math.log10(rough)));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * power).find((s) => s >= rough) ?? 10 * power;
  const top = Math.ceil(max / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let i = 0; i <= Math.round(top / step); i++) ticks.push(Number((i * step).toPrecision(12)));
  return { max: top, ticks };
}

/** Which bucket labels to print under the axis: about `maxLabels`, evenly spread, the last one included. */
export function labelIndexes(count: number, maxLabels = 8): number[] {
  if (count <= 0) return [];
  if (count <= maxLabels) return Array.from({ length: count }, (_, i) => i);
  const step = Math.ceil(count / maxLabels);
  const out: number[] = [];
  for (let i = 0; i < count; i += step) out.push(i);
  if (out[out.length - 1] !== count - 1) {
    if (count - 1 - out[out.length - 1] < step / 2) out.pop();
    out.push(count - 1);
  }
  return out;
}

/** Shares of a distribution, largest first, zeros dropped. */
export function shares(counts: Record<string, number>): { key: string; value: number; share: number }[] {
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  return Object.entries(counts)
    .filter(([, v]) => v > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([key, value]) => ({ key, value, share: total > 0 ? value / total : 0 }));
}

/** True when the period has no request and no remote attempt. */
export function isEmptyStats(stats: AdminUserStats): boolean {
  return stats.totals.jobs === 0 && stats.remote.attempts === 0 && stats.remote.in_flight === 0;
}
