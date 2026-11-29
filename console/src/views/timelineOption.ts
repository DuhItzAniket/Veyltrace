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
const TOP = 50; // px above the first grid, for the panel title and the mark labels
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
                label: { show: i === 0, color: t.textMuted, fontSize: 11, position: "insideTop" },
                data: marks.bands.map((b) => [
                  { name: b.name, xAxis: b.start_ns / 1e6 },
                  { xAxis: b.end_ns / 1e6 },
                ]),
              },
              markLine: {
                silent: true,
                symbol: ["none", "none"],
                animation: !reducedMotion,
                data: grouped.map((m) => ({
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
                  },
                })),
              },
            }
          : {}),
      });
    });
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
      axisLabel: { ...axisLabel, show: true },
      splitLine: { show: false },
    })),
    yAxis: data.map((d, i) => ({
      type: "value",
      gridIndex: i,
      scale: true,
      name: `${d.panel.service} · ${d.signal ?? "no series"}${d.lines[0]?.unit ? ` (${d.lines[0].unit})` : ""}`,
      nameLocation: "end",
      nameGap: 24,
      nameTextStyle: { ...axisLabel, color: t.text, fontWeight: 600, align: "left" },
      axisLine,
      axisLabel,
      splitLine: { lineStyle: { color: t.border, type: "dashed" } },
    })),
    series,
  };
}
