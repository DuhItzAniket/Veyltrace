// The ECharts 6 option of one live RED panel (docs/06 §5.2 "/live", §3.4 display series): one line
// per entry service of `GET /live/series` for one signal, on a UTC time axis. Values are the
// gateway's, drawn as they are; the console computes nothing (console/AGENTS.md Never). Type-only
// imports, so this module does not pull ECharts into the main chunk.
import type { LineSeriesOption } from "echarts/charts";
import type {
  AriaComponentOption,
  GridComponentOption,
  LegendComponentOption,
  TooltipComponentOption,
} from "echarts/components";
import type { ComposeOption } from "echarts/core";

import type { LiveSeries, LiveSeriesLine } from "../../../contracts/generated/ts/api";
import type { Tokens } from "../tokens";

export type LiveOption = ComposeOption<
  | LineSeriesOption
  | GridComponentOption
  | TooltipComponentOption
  | LegendComponentOption
  | AriaComponentOption
>;

export type LiveSignal = LiveSeriesLine["signal"];

/** Panel titles and what each RED letter is (06 §3.4). */
export const SIGNAL_LABEL: Record<LiveSignal, string> = {
  latency: "Latency",
  errors: "Errors",
  span_rate: "Request rate",
};

/** Line styles in turn: the first service solid in the brand colour; others differ by dash too. */
const DASH: ("solid" | "dashed" | "dotted")[] = ["solid", "dashed", "dotted"];

/** The series of one signal, entry services first, then by service name (a stable order). */
export function linesFor(data: LiveSeries, signal: LiveSignal): LiveSeriesLine[] {
  const entry = new Set(data.entry_services);
  return data.series
    .filter((s) => s.signal === signal)
    .sort(
      (a, b) =>
        Number(entry.has(b.service)) - Number(entry.has(a.service)) || a.service.localeCompare(b.service),
    );
}

/** Axis label text for a value in `unit` (display rounding only). */
export function formatValue(value: number, unit: string): string {
  const rounded = Number(value.toPrecision(3));
  if (unit === "ratio") return `${String(Number((value * 100).toPrecision(3)))}%`;
  if (unit === "") return String(rounded);
  if (unit === "1/s") return `${String(rounded)}/s`;
  return `${String(rounded)} ${unit}`;
}

export function liveOption(lines: readonly LiveSeriesLine[], t: Tokens, reducedMotion: boolean): LiveOption {
  const colours = [t.brandStrong, t.info, t.warn];
  const unit = lines[0]?.unit ?? "";
  const axisLabel = { color: t.textMuted, fontFamily: t.font, fontSize: 11 };
  return {
    useUTC: true,
    animation: !reducedMotion,
    backgroundColor: "transparent",
    textStyle: { fontFamily: t.font, color: t.text },
    aria: { enabled: true },
    grid: { left: 8, right: 12, top: 12, bottom: 8 },
    tooltip: {
      trigger: "axis",
      backgroundColor: t.bg,
      borderColor: t.border,
      textStyle: { color: t.text, fontSize: 12 },
      valueFormatter: (v) => (typeof v === "number" ? formatValue(v, unit) : String(v)),
    },
    xAxis: {
      type: "time",
      axisLine: { lineStyle: { color: t.border } },
      axisTick: { show: false },
      axisLabel: { ...axisLabel, hideOverlap: true },
      splitLine: { show: false },
    },
    yAxis: {
      type: "value",
      // Rates and ratios start at zero, so a flat 0% does not look like a swing; latency zooms in.
      ...(unit === "ms" ? { scale: true } : { min: 0 }),
      ...(unit === "ratio" ? { minInterval: 0.01 } : {}),
      splitNumber: 3,
      axisLabel: { ...axisLabel, formatter: (v: number) => formatValue(v, unit) },
      splitLine: { lineStyle: { color: t.border, type: "dashed" } },
    },
    series: lines.map((line, i) => {
      const colour = colours[i % colours.length] ?? t.brandStrong;
      return {
        type: "line",
        name: line.service,
        data: line.t_ns.map((tNs, k) => [tNs / 1e6, line.value[k] ?? null]),
        showSymbol: false,
        symbol: "none",
        connectNulls: false,
        lineStyle: { width: 1.8, type: DASH[i % DASH.length] ?? "solid", color: colour },
        itemStyle: { color: colour },
        emphasis: { disabled: true },
        ...(i === 0 ? { areaStyle: { color: t.brandWeak, opacity: 0.7 } } : {}),
      } satisfies LineSeriesOption;
    }),
  };
}
