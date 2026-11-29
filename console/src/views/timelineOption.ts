// The ECharts 6 option of the timeline (docs/06 §5.2 f; console/AGENTS.md rule 4: v6 API). One
// grid per panel, stacked, sharing a UTC time axis and a linked axis pointer. Marks from artifacts
// only: markArea for alert.windows, markLine for the alert, the onset and every change. Grid
// margins use v6 `outerBounds` defaults (no v5 `containLabel`). Type-only imports, so this module
// does not pull ECharts into the main chunk.
import type { ComposeOption } from "echarts/core";
import type {
  AriaComponentOption,
  AxisPointerComponentOption,
  GridComponentOption,
  LegendComponentOption,
  TooltipComponentOption,
} from "echarts/components";
import type { LineSeriesOption } from "echarts/charts";

import type { Tokens } from "../tokens";
import { type Annotations, type Line, type Marker, type Panel, groupMarkers } from "./timelineModel";

export type TimelineOption = ComposeOption<
  | LineSeriesOption
  | GridComponentOption
  | TooltipComponentOption
  | LegendComponentOption
  | AxisPointerComponentOption
  | AriaComponentOption
>;

export interface PanelData {
  panel: Panel;
  signal: string | null;
  lines: Line[];
}

export const PANEL_HEIGHT = 150; // px per panel (a priori: readable on a 360 px phone)
const TOP = 64; // px above the first grid, for the panel title and two rows of mark labels
// Mark labels closer than this share of the time span would overlap on a phone ("change" at
// 00:18 and "alert · onset" at 00:22 drew as "chaalert · onset"), so they alternate between two
// rows LABEL_ROW_PX apart (a priori: a 390 px chart, 11 px labels of up to ~14 characters).
const LABEL_CLOSE_SHARE = 0.2;
const LABEL_ROW_PX = 14;
const LABEL_DISTANCE_PX = 4;
// Axis ticks as clock times at every level: at a midnight boundary ECharts would print the year.
const TIME_TICKS = {
  year: "{HH}:{mm}",
  month: "{HH}:{mm}",
  day: "{HH}:{mm}",
  hour: "{HH}:{mm}",
  minute: "{HH}:{mm}",
  second: "{HH}:{mm}:{ss}",
  millisecond: "{HH}:{mm}:{ss}",
  none: "{HH}:{mm}:{ss}",
};

/** Label row (0 or 1) of each marker, in time order: a marker close to the one before it takes
 * the other row, so neighbouring labels never print on top of each other. */
export function labelRows(times: readonly number[], span: number): number[] {
  const rows: number[] = [];
  times.forEach((t, i) => {
    const prev = times[i - 1];
    const close = prev !== undefined && span > 0 && (t - prev) / span < LABEL_CLOSE_SHARE;
    rows.push(close ? 1 - (rows[i - 1] ?? 0) : 0);
  });
  return rows;
}
const GAP = 72; // px between grids, for the x labels and the next panel title
const BOTTOM = 28;

export function chartHeight(panels: number): number {
  return TOP + panels * PANEL_HEIGHT + (panels - 1) * GAP + BOTTOM;
}

function markStyle(
  kinds: Marker["kind"][],
  t: Tokens,
): { color: string; type: "solid" | "dashed" | "dotted" } {
  if (kinds.includes("alert")) return { color: t.text, type: "solid" };
  if (kinds.includes("onset")) return { color: t.warn, type: "dashed" };
  return { color: t.info, type: "dotted" };
}

export function timelineOption(
  data: readonly PanelData[],
  marks: Annotations,
  t: Tokens,
  reducedMotion: boolean,
): TimelineOption {
  const grouped = groupMarkers(marks.markers);
  const xs = [
    ...data.flatMap((d) => d.lines.flatMap((l) => l.points.map((p) => p[0]))),
    ...grouped.map((m) => m.t_ns / 1e6),
  ];
  const span = xs.length === 0 ? 0 : Math.max(...xs) - Math.min(...xs);
  const rows = labelRows(
    grouped.map((m) => m.t_ns / 1e6),
    span,
  );
  const grids: GridComponentOption[] = data.map((_, i) => ({
    left: 64,
    right: 20,
    top: TOP + i * (PANEL_HEIGHT + GAP),
    height: PANEL_HEIGHT,
  }));
  const axisLine = { lineStyle: { color: t.border } };
  const axisLabel = { color: t.textMuted, fontFamily: t.font, fontSize: 11 };
  const series: LineSeriesOption[] = [];
  data.forEach((d, i) => {
    d.lines.forEach((line, j) => {
      const first = j === 0;
      series.push({
        type: "line",
        name: `${d.panel.service} ${line.name}`,
        xAxisIndex: i,
        yAxisIndex: i,
        data: line.points,
        showSymbol: false,
        symbol: "none",
        lineStyle: {
          width: 1.6,
          type: j === 0 ? "solid" : "dashed",
          color: j === 0 ? t.brandStrong : t.info,
        },
        itemStyle: { color: j === 0 ? t.brandStrong : t.info },
        emphasis: { disabled: true },
        // Marks ride on each panel's first line; labels only on the top panel, so they do not repeat.
        ...(first
          ? {
              markArea: {
                silent: true,
                itemStyle: { color: t.surface2, opacity: 0.6 },
                label: { show: false },
                data: marks.bands.map((b) => [
                  { name: b.name, xAxis: b.start_ns / 1e6 },
                  { xAxis: b.end_ns / 1e6 },
                ]),
              },
              markLine: {
                silent: true,
                symbol: ["none", "none"],
                animation: !reducedMotion,
                data: grouped.map((m, k) => ({
                  name: m.label,
                  xAxis: m.t_ns / 1e6,
                  lineStyle: { ...markStyle(m.kinds, t), width: m.kinds.includes("alert") ? 1.6 : 1.2 },
                  label: {
                    show: i === 0,
                    formatter:
                      m.kinds.includes("change") && m.kinds.length === 1 ? "change" : m.kinds.join(" · "),
                    color: markStyle(m.kinds, t).color,
                    fontSize: 11,
                    position: "end",
                    distance: LABEL_DISTANCE_PX + (rows[k] ?? 0) * LABEL_ROW_PX,
                  },
                })),
              },
            }
          : {}),
      });
    });
  });
  // The window names ride on a data-less series whose transparent markArea sits above the lines (z 5
  // over the line series' z 3; a markArea is drawn under its own series), so no line covers them.
  if (data.length > 0 && marks.bands.length > 0)
    series.push({
      type: "line",
      name: "windows",
      xAxisIndex: 0,
      yAxisIndex: 0,
      data: [],
      silent: true,
      tooltip: { show: false },
      markArea: {
        silent: true,
        z: 5,
        itemStyle: { color: "transparent" },
        label: {
          show: true,
          color: t.textMuted,
          fontSize: 11,
          position: "insideTopLeft",
          backgroundColor: t.bg,
          padding: [1, 3],
          borderRadius: 2,
        },
        data: marks.bands.map((b) => [{ name: b.name, xAxis: b.start_ns / 1e6 }, { xAxis: b.end_ns / 1e6 }]),
      },
    });
  return {
    useUTC: true,
    animation: !reducedMotion,
    backgroundColor: "transparent",
    textStyle: { fontFamily: t.font, color: t.text },
    aria: { enabled: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: t.bg,
      borderColor: t.border,
      textStyle: { color: t.text, fontSize: 12 },
      valueFormatter: (v) => (typeof v === "number" ? String(Number(v.toPrecision(4))) : String(v)),
    },
    axisPointer: { link: [{ xAxisIndex: "all" }], lineStyle: { color: t.textMuted } },
    grid: grids,
    xAxis: data.map((_, i) => ({
      type: "time",
      gridIndex: i,
      axisLine,
      axisTick: { lineStyle: { color: t.border } },
      axisLabel: { ...axisLabel, show: true, formatter: TIME_TICKS },
      splitLine: { show: false },
    })),
    yAxis: data.map((d, i) => ({
      type: "value",
      gridIndex: i,
      scale: true,
      name: `${d.panel.service} · ${d.signal ?? "no series"}${d.lines[0]?.unit ? ` (${d.lines[0].unit})` : ""}`,
      nameLocation: "end",
      nameGap: 38, // above the two rows of mark labels
      nameTextStyle: { ...axisLabel, color: t.text, fontWeight: 600, align: "left" },
      axisLine,
      axisLabel,
      splitLine: { lineStyle: { color: t.border, type: "dashed" } },
    })),
    series,
  };
}
