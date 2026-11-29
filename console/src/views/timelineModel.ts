// The timeline's display model (docs/06 §5.2 f): which series to plot and which artifact times to
// mark. Panels: the root (or leading candidate), the runner-up and the entry service. Marks come
// only from artifacts: alert.t_alert_ns, alert.windows, onsets.t_onset_ns and every changes row
// (decoys included: the console cannot tell a decoy from a cause and does not try). Which signal
// stands for a candidate is a display choice from its indicator (below); nothing is computed from
// the values, which ECharts only draws.
import type {
  Alert,
  ChangesRow,
  Onsets,
  Root,
  SignalCubeSeriesRow,
  Verdict,
} from "../../../contracts/generated/ts/api";

type Indicator = Root["indicator"];

/**
 * Signals to try, in order, for a candidate's indicator (display choice, a priori: the first
 * signal Signalyth names for that family, 02-signalyth §3; RCAEval cases have latency_p50/p90 only,
 * so latency falls back to those). The first one with points is plotted.
 */
export const INDICATOR_SIGNALS: Record<Indicator, readonly string[]> = {
  cpu: ["cpu"],
  mem: ["mem"],
  diskio: ["diskio"],
  socket: ["socket"],
  latency: ["latency_p99", "latency_p90", "latency_p50"],
  error: ["error_rate", "error"],
  logs: ["log_error_rate", "log_rate"],
  workload: ["rps", "workload"],
  unknown: ["latency_p99", "latency_p90", "latency_p50"],
};

/** The entry service's signals: the alert detector's, when it fired, else latency (a priori). */
const ENTRY_SIGNALS: readonly string[] = INDICATOR_SIGNALS.latency;

export interface Panel {
  service: string;
  /** "root", "leading candidate", "runner-up", "entry service"; one panel can carry several. */
  roles: string[];
  signals: readonly string[];
}

/** The panels to draw, deduplicated by (service, first signal), in role order. */
export function choosePanels(verdict: Verdict, alert: Alert, onsets: Onsets | undefined): Panel[] {
  const panels: Panel[] = [];
  const add = (service: string, role: string, signals: readonly string[]) => {
    const same = panels.find((p) => p.service === service && p.signals[0] === signals[0]);
    if (same === undefined) panels.push({ service, roles: [role], signals });
    else same.roles.push(role);
  };
  const root = verdict.root;
  if (root !== null) {
    add(
      root.service,
      verdict.status === "CONFIRMED" ? "root" : "leading candidate",
      INDICATOR_SIGNALS[root.indicator],
    );
    const runnerUp = verdict.ranked.find((r) => r.service !== root.service);
    if (runnerUp !== undefined) add(runnerUp.service, "runner-up", INDICATOR_SIGNALS[runnerUp.indicator]);
  }
  const entries = onsets?.entry_services ?? alert.detector?.entry_services ?? [];
  const detector = alert.detector?.signal;
  for (const entry of entries) {
    add(entry, "entry service", detector === undefined ? ENTRY_SIGNALS : [detector, ...ENTRY_SIGNALS]);
  }
  return panels;
}

export interface Marker {
  t_ns: number;
  kind: "alert" | "onset" | "change";
  label: string;
  /** The changes row's change_id, for a change. */
  id?: string;
}

export interface Band {
  name: "baseline" | "incident";
  start_ns: number;
  end_ns: number;
}

export interface Annotations {
  markers: Marker[];
  bands: Band[];
}

/** Artifact times to mark, sorted by time then kind (alert, onset, change) then label. */
export function annotations(
  alert: Alert,
  onsets: Onsets | undefined,
  changes: readonly ChangesRow[],
): Annotations {
  const markers: Marker[] = [{ t_ns: alert.t_alert_ns, kind: "alert", label: `alert (${alert.protocol})` }];
  if (onsets !== undefined)
    markers.push({ t_ns: onsets.t_onset_ns, kind: "onset", label: `onset (${onsets.method})` });
  for (const c of changes) {
    markers.push({ t_ns: c.t_ns, kind: "change", label: `${c.entity} ${c.kind} change`, id: c.change_id });
  }
  const order = { alert: 0, onset: 1, change: 2 } as const;
  markers.sort((a, b) => a.t_ns - b.t_ns || order[a.kind] - order[b.kind] || (a.label < b.label ? -1 : 1));
  const bands: Band[] = [
    { name: "baseline", start_ns: alert.windows.baseline[0], end_ns: alert.windows.baseline[1] },
    { name: "incident", start_ns: alert.windows.incident[0], end_ns: alert.windows.incident[1] },
  ];
  return { markers, bands };
}

/** Markers at the same instant drawn as one line, so labels do not overprint. */
export function groupMarkers(
  markers: readonly Marker[],
): { t_ns: number; kinds: Marker["kind"][]; label: string }[] {
  const out: { t_ns: number; kinds: Marker["kind"][]; label: string }[] = [];
  for (const m of markers) {
    const last = out.at(-1);
    if (last?.t_ns === m.t_ns) {
      last.kinds.push(m.kind);
      last.label = `${last.label} · ${m.label}`;
    } else out.push({ t_ns: m.t_ns, kinds: [m.kind], label: m.label });
  }
  return out;
}

export interface Line {
  seriesId: string;
  name: string;
  unit: string | null;
  points: [number, number][];
}

/** Rows of one or more series as lines, one per series_id, in series_id order (t as ms). */
export function toLines(rows: readonly SignalCubeSeriesRow[]): Line[] {
  const by = new Map<string, Line>();
  for (const r of rows) {
    let line = by.get(r.series_id);
    if (line === undefined) {
      line = { seriesId: r.series_id, name: `${r.signal} (${r.source})`, unit: r.unit, points: [] };
      by.set(r.series_id, line);
    }
    line.points.push([r.t_ns / 1e6, r.value]); // display only: ns as a JS number loses precision
  }
  return [...by.values()].sort((a, b) => (a.seriesId < b.seriesId ? -1 : 1));
}

/** ISO time of an ns timestamp (display only). */
export function iso(tNs: number): string {
  return new Date(tNs / 1e6).toISOString();
}
