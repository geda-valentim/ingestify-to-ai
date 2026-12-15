"use client";

import { useState } from "react";
import { cn } from "@/lib/utils";
import {
  KINDS,
  KIND_SHORT_LABELS,
  bucketLabel,
  bucketLongLabel,
  labelIndexes,
  niceScale,
  type ChartBar,
} from "@/lib/user-stats";
import type { StatsGranularity, StatsKind } from "@/types/admin-users";

/**
 * Fill of each series: the first three categorical slots of the validated
 * dataviz palette (light / dark steps), in a fixed order, never by rank.
 */
export const SERIES_FILL: Record<string, string> = {
  document: "fill-[#257de0] dark:fill-[#338ced]",
  transcription: "fill-[#f47230] dark:fill-[#e76624]",
  image: "fill-[#00b894] dark:fill-[#00a888]",
};
export const SERIES_SWATCH: Record<string, string> = {
  document: "bg-[#257de0] dark:bg-[#338ced]",
  transcription: "bg-[#f47230] dark:bg-[#e76624]",
  image: "bg-[#00b894] dark:bg-[#00a888]",
};
const SINGLE_FILL = SERIES_FILL.document;

const WIDTH = 720;
const HEIGHT = 220;
const PAD = { top: 12, right: 8, bottom: 24, left: 56 };
const GAP = 2; // surface gap between stacked segments
const RADIUS = 4; // rounded data end

/** A bar segment with its top corners rounded (the data end), anchored at the bottom. */
function topRounded(x: number, y: number, w: number, h: number): string {
  const r = Math.min(RADIUS, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

/**
 * Stacked bars of the statistics series (inline SVG, no chart library). Each bar
 * has a hover target the full height of the plot that shows its values above the
 * chart and in a native tooltip; the same data is in a screen-reader table.
 */
export function UsageChart({
  bars,
  granularity,
  stacked,
  format,
  label,
}: {
  bars: ChartBar[];
  granularity: StatsGranularity;
  /** Segments by kind (with a legend) or one series. */
  stacked: boolean;
  format: (value: number) => string;
  label: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(0, ...bars.map((b) => b.total));
  const scale = niceScale(max);
  const plotW = WIDTH - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const slot = bars.length > 0 ? plotW / bars.length : plotW;
  const barW = Math.max(1, Math.min(32, slot * 0.7));
  const y = (v: number) => PAD.top + plotH - (v / scale.max) * plotH;
  const labels = new Set(labelIndexes(bars.length));

  const describe = (bar: ChartBar) => {
    const head = `${bucketLongLabel(bar.bucket, granularity)}: ${format(bar.total)}`;
    if (!stacked) return head;
    const parts = bar.segments
      .filter((s) => s.value > 0)
      .map((s) => `${KIND_SHORT_LABELS[s.key as StatsKind] ?? s.key} ${format(s.value)}`);
    return parts.length ? `${head} (${parts.join(", ")})` : head;
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs min-h-5">
        {stacked ? (
          <ul className="flex flex-wrap gap-3" aria-label="Legenda">
            {KINDS.map((kind) => (
              <li key={kind} className="inline-flex items-center gap-1.5 text-muted-foreground">
                <span className={cn("h-2.5 w-2.5 rounded-sm", SERIES_SWATCH[kind])} aria-hidden />
                {KIND_SHORT_LABELS[kind]}
              </li>
            ))}
          </ul>
        ) : (
          <span />
        )}
        <span className="tabular-nums text-muted-foreground" aria-live="polite">
          {hover !== null && bars[hover] ? describe(bars[hover]) : "Passe o mouse sobre uma barra"}
        </span>
      </div>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="w-full h-auto"
        role="img"
        aria-label={label}
        onMouseLeave={() => setHover(null)}
      >
        {scale.ticks.map((t) => (
          <g key={t}>
            <line
              x1={PAD.left}
              x2={WIDTH - PAD.right}
              y1={y(t)}
              y2={y(t)}
              className={t === 0 ? "stroke-border" : "stroke-border/60"}
              strokeDasharray={t === 0 ? undefined : "2 3"}
            />
            <text
              x={PAD.left - 6}
              y={y(t)}
              dy="0.32em"
              textAnchor="end"
              className="fill-muted-foreground text-[10px] tabular-nums"
            >
              {format(t)}
            </text>
          </g>
        ))}
        {bars.map((bar, i) => {
          const x = PAD.left + i * slot + (slot - barW) / 2;
          let base = y(0);
          const visible = bar.segments.filter((s) => s.value > 0);
          return (
            <g key={bar.bucket} className={cn(hover !== null && hover !== i && "opacity-60")}>
              {visible.map((s, k) => {
                const h = Math.max(0, (s.value / scale.max) * plotH);
                const top = base - h;
                const gap = k > 0 ? Math.min(GAP, h / 2) : 0;
                const fill = stacked ? SERIES_FILL[s.key] : SINGLE_FILL;
                const node =
                  k === visible.length - 1 ? (
                    <path key={s.key} d={topRounded(x, top, barW, h - gap)} className={fill} />
                  ) : (
                    <rect key={s.key} x={x} y={top} width={barW} height={Math.max(0, h - gap)} className={fill} />
                  );
                base = top;
                return node;
              })}
              {labels.has(i) && (
                <text
                  x={PAD.left + i * slot + slot / 2}
                  y={HEIGHT - 8}
                  textAnchor="middle"
                  className="fill-muted-foreground text-[10px]"
                >
                  {bucketLabel(bar.bucket, granularity)}
                </text>
              )}
              <rect
                x={PAD.left + i * slot}
                y={PAD.top}
                width={slot}
                height={plotH}
                fill="transparent"
                onMouseEnter={() => setHover(i)}
              >
                <title>{describe(bar)}</title>
              </rect>
            </g>
          );
        })}
      </svg>
      <table className="sr-only">
        <caption>{label}</caption>
        <thead>
          <tr>
            <th scope="col">Período</th>
            <th scope="col">Total</th>
            {stacked && KINDS.map((k) => <th key={k} scope="col">{KIND_SHORT_LABELS[k]}</th>)}
          </tr>
        </thead>
        <tbody>
          {bars.map((bar) => (
            <tr key={bar.bucket}>
              <th scope="row">{bucketLongLabel(bar.bucket, granularity)}</th>
              <td>{format(bar.total)}</td>
              {stacked && bar.segments.map((s) => <td key={s.key}>{format(s.value)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
