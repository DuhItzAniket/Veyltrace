// Run view section f (docs/06 §5.2 f): series from GET /runs/{id}/series for the root (or leading
// candidate), the runner-up and the entry service, drawn with ECharts 6 in a lazily loaded chunk,
// with the artifact marks (alert, windows, onset, changes) and a table view of the same data. The
// view choice (`timeline=table`) replaces the history entry.
import { useQuery } from "@tanstack/react-query";
import { Suspense, lazy, useMemo } from "react";
import { Link, useSearchParams } from "react-router";

import type { Alert, Verdict } from "../../../contracts/generated/ts/api";
import { ApiError, api } from "../api";
import { useReducedMotion, useTokens } from "../tokens";
import { annotations, choosePanels, iso, type Panel, toLines } from "./timelineModel";
import { type PanelData, chartHeight, timelineOption } from "./timelineOption";
import { Failure, Skeleton, num, shownError, useSearchWith } from "./ui";

const TimelineChart = lazy(() => import("./TimelineChart"));

/** The first of the panel's signals that has points (display choice, timelineModel). */
async function panelData(runId: string, panel: Panel): Promise<PanelData> {
  for (const signal of panel.signals) {
    const rows = await api.series(runId, panel.service, signal);
    if (rows.length > 0) return { panel, signal, lines: toLines(rows) };
  }
  return { panel, signal: null, lines: [] };
}

const missing = (error: Error | null) => error instanceof ApiError && error.status === 404;

function TimelineTables({ data, marks }: { data: PanelData[]; marks: ReturnType<typeof annotations> }) {
  return (
    <div className="stack">
      <div className="table-wrap">
        <table>
          <caption>Marks (from alert.json, onsets.json and changes)</caption>
          <thead>
            <tr>
              <th scope="col">Time (UTC)</th>
              <th scope="col">Mark</th>
              <th scope="col">Id</th>
            </tr>
          </thead>
          <tbody>
            {marks.bands.map((b) => (
              <tr key={b.name}>
                <td className="mono">
                  {iso(b.start_ns)} – {iso(b.end_ns)}
                </td>
                <th scope="row">{b.name} window</th>
                <td />
              </tr>
            ))}
            {marks.markers.map((m) => (
              <tr key={`${m.kind}-${m.id ?? ""}-${String(m.t_ns)}`}>
                <td className="mono">{iso(m.t_ns)}</td>
                <th scope="row">{m.label}</th>
                <td>{m.id === undefined ? "" : <code>{m.id}</code>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.map((d) =>
        d.lines.map((line) => (
          <details key={line.seriesId} className="series-points">
            <summary>
              {d.panel.service} {line.name}: {line.points.length} points ({d.panel.roles.join(", ")})
            </summary>
            <div className="table-wrap">
              <table>
                <caption className="visually-hidden">
                  Points of <code>{line.seriesId}</code>
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Time (UTC)</th>
                    <th scope="col">Value{line.unit === null ? "" : ` (${line.unit})`}</th>
                  </tr>
                </thead>
                <tbody>
                  {line.points.map(([t, v]) => (
                    <tr key={t}>
                      <td className="mono">{new Date(t).toISOString()}</td>
                      <td className="num mono" title={String(v)}>
                        {num(v)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )),
      )}
    </div>
  );
}

export function Timeline({ runId, verdict, alert }: { runId: string; verdict: Verdict; alert: Alert }) {
  const searchWith = useSearchWith();
  const [params] = useSearchParams();
  const tokens = useTokens();
  const reduced = useReducedMotion();
  const finished = { staleTime: Infinity, retry: false } as const;
  const onsets = useQuery({ queryKey: ["onsets", runId], queryFn: () => api.onsets(runId), ...finished });
  const changes = useQuery({ queryKey: ["changes", runId], queryFn: () => api.changes(runId), ...finished });
  const onsetsReady = onsets.data !== undefined || onsets.error !== null;
  const panels = useMemo(() => choosePanels(verdict, alert, onsets.data), [verdict, alert, onsets.data]);
  const series = useQuery({
    queryKey: ["series", runId, panels.map((p) => `${p.service}|${p.signals.join(",")}`)],
    queryFn: () => Promise.all(panels.map((p) => panelData(runId, p))),
    enabled: onsetsReady,
    ...finished,
  });
  const marks = useMemo(
    () => annotations(alert, onsets.data, changes.data ?? []),
    [alert, onsets.data, changes.data],
  );
  const drawn = useMemo(() => series.data?.filter((d) => d.lines.length > 0) ?? [], [series.data]);
  const option = useMemo(
    () => timelineOption(drawn, marks, tokens, reduced),
    [drawn, marks, tokens, reduced],
  );
  const view = params.get("timeline") === "table" ? "table" : "chart";
  const onsetsError = shownError(onsets);
  const changesError = shownError(changes);
  const seriesError = shownError(series);
  const empty = series.data?.filter((d) => d.lines.length === 0) ?? [];
  return (
    <section aria-label="Timeline" className="card">
      <div className="card-head">
        <h3>Timeline</h3>
        <div className="segmented" role="group" aria-label="Timeline view">
          <Link
            to={{ search: searchWith({ timeline: null }) }}
            replace
            aria-current={view === "chart" ? "true" : undefined}
            className="btn btn-small"
          >
            Chart
          </Link>
          <Link
            to={{ search: searchWith({ timeline: "table" }) }}
            replace
            aria-current={view === "table" ? "true" : undefined}
            className="btn btn-small"
          >
            Table
          </Link>
        </div>
      </div>
      <p className="muted">
        {panels.length === 0
          ? "No root, leading candidate or entry service to plot."
          : panels.map((p) => `${p.service} (${p.roles.join(", ")})`).join(" · ")}
      </p>
      {onsetsError !== null && !missing(onsetsError) && <Failure error={onsetsError} />}
      {changesError !== null && !missing(changesError) && <Failure error={changesError} />}
      {seriesError !== null && <Failure error={seriesError} />}
      {empty.map((d) => (
        <p key={d.panel.service + d.panel.roles.join()} className="muted">
          No series for {d.panel.service} ({d.panel.signals.join(", ")}).
        </p>
      ))}
      {series.data === undefined && seriesError === null && panels.length > 0 && (
        <Skeleton label="Loading the series…" block className="skeleton-chart" />
      )}
      {series.data !== undefined &&
        (view === "chart" ? (
          drawn.length > 0 && (
            <>
              <div
                className="timeline-frame"
                role="img"
                aria-label={`Time series of ${drawn.map((d) => `${d.panel.service} ${d.signal ?? ""}`).join(", ")} with the alert, windows, onset and changes marked; the table view lists them.`}
              >
                <Suspense fallback={<Skeleton label="Loading the chart…" block className="skeleton-chart" />}>
                  <TimelineChart option={option} height={chartHeight(drawn.length)} />
                </Suspense>
              </div>
              <ul className="legend" aria-label="Timeline legend">
                <li>
                  <span className="key key-alert" aria-hidden="true" /> solid: alert
                </li>
                <li>
                  <span className="key key-onset" aria-hidden="true" /> dashed: incident onset
                </li>
                <li>
                  <span className="key key-change" aria-hidden="true" /> dotted: change event (any, not only
                  causes)
                </li>
                <li>
                  <span className="key key-series" aria-hidden="true" /> line: series; a second source of the
                  same signal is dashed
                </li>
                <li>
                  <span className="key key-band" aria-hidden="true" /> shaded: baseline and incident windows
                </li>
              </ul>
            </>
          )
        ) : (
          <TimelineTables data={series.data} marks={marks} />
        ))}
    </section>
  );
}
