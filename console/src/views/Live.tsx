// Live view (docs/06 §5.2 "/live", §3.4): what the gateway's OTLP receiver holds and what it does
// with it. The receiving indicator, buffer and receiver counts and the watcher's state come from
// GET /live/status (polled); the entry services' RED charts from GET /live/series (display only,
// with a table alternative); the event feed from GET /live/events, read with fetch so the token
// goes in a header, resuming after the last id with Last-Event-ID; "Diagnose now" asks for
// confirmation, then POSTs /live/diagnose; the live runs list is GET /runs?dataset=live.
// With live.enabled false the page says how to turn the receiver on and still lists earlier runs.
// While the gateway is away the last status, series and runs stay on screen (the offline banner
// says so), and the Chart | Table choice replaces the history entry.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import type { Health, LiveSeries, LiveStatus, RunStatus } from "../../../contracts/generated/ts/api";
import { ApiError, type SseMessage, api, streamLiveEvents } from "../api";
import { STEPS } from "../steps";
import { useReducedMotion, useTokens } from "../tokens";
import { useDocumentTitle } from "../title";
import { HelpLink } from "./Help";
import { RunEntry } from "./CaseList";
import { type LiveSignal, SIGNAL_LABEL, formatValue, linesFor, liveOption } from "./liveOption";
import { iso } from "./timelineModel";
import { useGatewayAway } from "./away";
import {
  Chip,
  Failure,
  RefreshFailure,
  Skeleton,
  WaitingForServer,
  num,
  refreshError,
  shownError,
  useSearchWith,
} from "./ui";

const LiveChart = lazy(() => import("./LiveChart"));

const STATUS_POLL_MS = 5_000; // a priori: often enough to see a batch arrive, cheap for the gateway
const SERIES_POLL_MS = 10_000; // watcher.interval_s default: the series the watcher judges move at that pace
const RUNS_POLL_MS = 15_000; // a priori: picks up watcher-queued runs when the event stream is down
const FEED_MAX = 100; // events kept on screen (a priori; the gateway's log keeps live.events_max)
const RETRY_MIN_MS = 1_000; // reconnect back-off of the event stream (a priori)
const RETRY_MAX_MS = 15_000;
const SIGNALS: LiveSignal[] = ["span_rate", "errors", "latency"];
const SOURCES = ["metrics", "logs", "spans", "events"];

/** UTC clock time of a data-time ns stamp (display only). */
function clock(tNs: number): string {
  return `${iso(tNs).slice(11, 19)} UTC`;
}

function bytes(n: number): string {
  if (n < 1024) return `${String(n)} B`;
  if (n < 1024 * 1024) return `${num(n / 1024)} KiB`;
  return `${num(n / (1024 * 1024))} MiB`;
}

function count(n: number): string {
  return n.toLocaleString("en-US");
}

function total(values: Record<string, number>): number {
  return Object.values(values).reduce((a, b) => a + b, 0);
}

// ---------- event feed ----------

type StreamState = "connecting" | "open" | "retrying" | "closed";

export interface FeedItem {
  id: string;
  event: string;
  data: Record<string, unknown>;
}

/** A primitive event field as text; anything else (absent, an object) as "". */
function text(value: unknown): string {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? String(value)
    : "";
}

function parseData(text: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/**
 * Which live events the feed shows: alerts, snapshots, a run being queued, and each run's end once.
 * Step events are many (two per sub-step) and the runs list shows the step, so they are skipped. The
 * gateway closes a run with a final `done` or `failed` that repeats the last step, so a run's end is
 * the receipt step's `done` or the first `failed`. Returns the de-duplication key, or null to skip.
 */
export function feedKey(message: FeedItem): string | null {
  if (message.event === "alert_fired" || message.event === "snapshot_written") return message.id;
  if (message.event !== "run_progress") return null;
  const run = text(message.data.run_id);
  const kind = message.data.event;
  if (kind === "queued") return `${run}:queued`;
  if (kind === "failed") return `${run}:end`;
  if (kind === "done" && message.data.step_name === STEPS[STEPS.length - 1]) return `${run}:end`;
  return null;
}

/** The live event stream: reconnects with back-off and resends the last id it saw (Last-Event-ID). */
function useLiveEvents(enabled: boolean): { items: FeedItem[]; state: StreamState } {
  const client = useQueryClient();
  const [items, setItems] = useState<FeedItem[]>([]);
  const [state, setState] = useState<StreamState>("closed");
  useEffect(() => {
    if (!enabled) return;
    const abort = new AbortController();
    const stopped = () => abort.signal.aborted; // a call, so the checks after each await re-read it
    const seen = new Set<string>();
    // "0" on the first connect too: the gateway then replays the session's log (up to
    // live.events_max), so an alert that fired before the page opened is still listed.
    let last = "0";
    let delay = RETRY_MIN_MS;
    const onMessage = (m: SseMessage) => {
      if (m.id !== undefined) last = m.id;
      const item: FeedItem = {
        id: m.id ?? `${m.event}-${String(seen.size)}`,
        event: m.event,
        data: parseData(m.data),
      };
      if (item.event === "run_progress" || item.event === "snapshot_written") {
        void client.invalidateQueries({ queryKey: ["live-runs"] });
        void client.invalidateQueries({ queryKey: ["live-status"] });
      }
      const key = feedKey(item);
      if (key === null || seen.has(key)) return;
      seen.add(key);
      setItems((now) => [item, ...now].slice(0, FEED_MAX));
    };
    const loop = async () => {
      setState("connecting");
      while (!stopped()) {
        try {
          await streamLiveEvents(onMessage, abort.signal, last, () => {
            setState("open");
            delay = RETRY_MIN_MS;
          });
        } catch (error) {
          if (stopped()) return;
          // A 4xx will not change on a retry (401 also opens the Connection screen, api.ts), and
          // 503 live_disabled means the receiver is off.
          if (error instanceof ApiError && (error.status < 500 || error.code === "live_disabled")) {
            setState("closed");
            return;
          }
        }
        if (stopped()) return;
        setState("retrying");
        await new Promise((resolve) => setTimeout(resolve, delay));
        delay = Math.min(delay * 2, RETRY_MAX_MS);
      }
    };
    void loop();
    return () => {
      abort.abort();
    };
  }, [enabled, client]);
  return { items, state };
}

/** `rows` of snapshot_written: rows per source (`{spans: 1200, ...}`), shown as the non-empty ones. */
function rowsText(value: unknown): string {
  if (typeof value === "number") return `${count(value)} rows`;
  if (typeof value !== "object" || value === null) return "rows not reported";
  const parts = Object.entries(value as Record<string, unknown>)
    .filter((entry): entry is [string, number] => typeof entry[1] === "number" && entry[1] > 0)
    .map(([source, n]) => `${count(n)} ${source}`);
  return parts.length === 0 ? "no rows" : parts.join(", ");
}

function plural(n: number, one: string, many: string): string {
  return `${count(n)} ${n === 1 ? one : many}`;
}

function names(value: unknown): string {
  return Array.isArray(value) ? value.map(String).join(", ") : "";
}

function FeedEntry({ item }: { item: FeedItem }) {
  const d = item.data;
  if (item.event === "alert_fired") {
    return (
      <li className="feed-item">
        <Chip tone="warn" shape="▲">
          alert
        </Chip>
        <div>
          <p>
            SLO breach on <strong>{names(d.entry_services)}</strong> ({text(d.signal)}, robust z ≥{" "}
            {typeof d.threshold === "number" ? num(d.threshold) : text(d.threshold)} over the baseline)
          </p>
          <p className="muted small">
            {typeof d.t_alert_ns === "number" ? `breach start ${clock(d.t_alert_ns)} · ` : ""}snapshot after{" "}
            {text(d.settle_s)} s of data
          </p>
        </div>
      </li>
    );
  }
  if (item.event === "snapshot_written") {
    return (
      <li className="feed-item">
        <Chip tone="info" shape="◆">
          snapshot
        </Chip>
        <div>
          <p>
            Snapshot <code>{text(d.snapshot_id).slice(0, 12)}</code> written, {rowsText(d.rows)}
          </p>
          <p className="muted small">
            {d.trigger === "watcher" ? "by the alert watcher" : "by Diagnose now"}
            {typeof d.t_trigger_ns === "number" ? ` · trigger ${clock(d.t_trigger_ns)}` : ""}
          </p>
        </div>
      </li>
    );
  }
  const run = text(d.run_id);
  const kind = text(d.event);
  return (
    <li className="feed-item">
      {kind === "queued" ? (
        <Chip tone="neutral" shape="○">
          queued
        </Chip>
      ) : kind === "failed" ? (
        <Chip tone="bad" shape="✖">
          failed
        </Chip>
      ) : (
        <Chip tone="ok" shape="●">
          done
        </Chip>
      )}
      <div>
        <p>
          Run{" "}
          <Link to={`/runs/${run}`}>
            <code>{run}</code>
          </Link>{" "}
          {kind === "queued"
            ? `queued with AI ${text(d.ai_mode)}`
            : kind === "failed"
              ? "failed"
              : "finished"}
        </p>
      </div>
    </li>
  );
}

const STREAM_WORD: Record<StreamState, [string, string, "ok" | "neutral" | "warn" | "off"]> = {
  connecting: ["connecting", "○", "neutral"],
  open: ["connected", "●", "ok"],
  retrying: ["reconnecting", "◔", "warn"],
  closed: ["closed", "○", "off"],
};

function EventFeed({ items, state }: { items: FeedItem[]; state: StreamState }) {
  const [word, shape, tone] = STREAM_WORD[state];
  return (
    <section aria-labelledby="feed-heading" className="card">
      <div className="card-head">
        <h3 id="feed-heading">Events</h3>
        <Chip tone={tone} shape={shape}>
          stream {word}
        </Chip>
      </div>
      <div aria-live="polite" aria-relevant="additions">
        {items.length === 0 ? (
          <p className="muted">No events yet. Alerts, snapshots and live runs appear here as they happen.</p>
        ) : (
          <ol className="plain feed">
            {items.map((item) => (
              <FeedEntry key={item.id} item={item} />
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}

// ---------- status tiles ----------

function Tile(props: { label: string; children: ReactNode; foot: ReactNode }) {
  return (
    <div className="tile">
      <p className="tile-label">{props.label}</p>
      <div className="tile-value">{props.children}</div>
      <p className="tile-foot">{props.foot}</p>
    </div>
  );
}

const WATCHER_WORD: Record<LiveStatus["watcher"]["state"], [string, string, "ok" | "warn" | "off"]> = {
  watching: ["watching", "●", "ok"],
  settling: ["settling", "◔", "warn"],
  off: ["off", "○", "off"],
};

function StatusTiles({ status }: { status: LiveStatus }) {
  const w = status.watcher;
  const [wWord, wShape, wTone] = WATCHER_WORD[w.state];
  const span =
    status.oldest_ns !== null && status.newest_ns !== null
      ? `${clock(status.oldest_ns)} to ${clock(status.newest_ns)}`
      : "no data yet";
  return (
    <div className="tiles" aria-label="Live status">
      <Tile
        label="Telemetry"
        foot={
          status.seconds_since_last_batch === null
            ? "no batch received yet"
            : `last batch ${num(status.seconds_since_last_batch)} s ago`
        }
      >
        {status.receiving ? (
          <Chip tone="ok" shape="●">
            receiving
          </Chip>
        ) : (
          <Chip tone="neutral" shape="○">
            not receiving
          </Chip>
        )}
      </Tile>
      <Tile label="Buffer" foot={span}>
        <span className="big">{count(total(status.rows))}</span>
        <span className="muted"> rows · {bytes(total(status.bytes))}</span>
      </Tile>
      <Tile
        label="Alert watcher"
        foot={
          w.state === "off"
            ? "not running"
            : `${plural(w.checks, "check", "checks")} · ${plural(w.alerts, "alert", "alerts")}${w.last_check_ms === null ? "" : ` · last check took ${num(w.last_check_ms)} ms`}`
        }
      >
        <Chip tone={wTone} shape={wShape}>
          {wWord}
        </Chip>
        {w.state === "settling" && w.pending_trigger_ns !== null && (
          <span className="muted small"> breach at {clock(w.pending_trigger_ns)}</span>
        )}
      </Tile>
      <Tile
        label="Receiver"
        foot={`${count(status.requests.duplicate ?? 0)} duplicate · ${count(status.requests.rejected ?? 0)} rejected · ${count(total(status.dropped))} dropped`}
      >
        <span className="big">{count(status.requests.accepted ?? 0)}</span>
        <span className="muted"> requests accepted</span>
      </Tile>
    </div>
  );
}

/** The four status tiles' shape while /health or /live/status loads. */
function TilesSkeleton() {
  const away = useGatewayAway();
  if (away) return <WaitingForServer />;
  return (
    <div className="tiles">
      {["telemetry", "buffer", "alert watcher", "receiver"].map((name, i) => (
        <div className="tile" key={name}>
          <Skeleton label={i === 0 ? "Loading the live status…" : ""} lines={3} />
        </div>
      ))}
    </div>
  );
}

function BufferTable({ status }: { status: LiveStatus }) {
  const sources = [...new Set([...SOURCES, ...Object.keys(status.rows)])];
  const dropped = Object.entries(status.dropped).filter(([, n]) => n > 0);
  return (
    <details className="card disclosure">
      <summary>Buffer by source</summary>
      <div className="table-wrap">
        <table>
          <caption className="visually-hidden">Rows and bytes in the live buffer per source</caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col" className="num">
                Rows
              </th>
              <th scope="col" className="num">
                Bytes
              </th>
            </tr>
          </thead>
          <tbody>
            {sources.map((name) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                <td className="num">{count(status.rows[name] ?? 0)}</td>
                <td className="num">{bytes(status.bytes[name] ?? 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {dropped.length > 0 && (
        <p className="muted small">
          Dropped batches: {dropped.map(([why, n]) => `${why} ${count(n)}`).join(", ")}
        </p>
      )}
      {status.watcher.last_error !== null && (
        <p className="muted small">Watcher error: {status.watcher.last_error}</p>
      )}
    </details>
  );
}

// ---------- RED charts ----------

function SeriesTable({ data }: { data: LiveSeries }) {
  const all = SIGNALS.flatMap((signal) => linesFor(data, signal).map((line) => ({ signal, line })));
  if (all.length === 0) return <p className="muted">No series yet.</p>;
  return (
    <div className="stack">
      {all.map(({ signal, line }) => (
        <details key={`${signal}-${line.service}`} className="series-points">
          <summary>
            {SIGNAL_LABEL[signal]} · {line.service} ({line.sli}, {line.t_ns.length} points)
          </summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Bucket start (UTC)</th>
                  <th scope="col" className="num">
                    {line.sli} ({line.unit})
                  </th>
                </tr>
              </thead>
              <tbody>
                {line.t_ns.map((t, i) => (
                  <tr key={t}>
                    <td>{iso(t)}</td>
                    <td className="num">{num(line.value[i] ?? Number.NaN)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ))}
    </div>
  );
}

function Panel({ data, signal }: { data: LiveSeries; signal: LiveSignal }) {
  const tokens = useTokens();
  const reduced = useReducedMotion();
  const lines = useMemo(() => linesFor(data, signal), [data, signal]);
  const option = useMemo(() => liveOption(lines, tokens, reduced), [lines, tokens, reduced]);
  const first = lines[0];
  // The newest bucket is usually still filling, so the headline is the last complete one; with a
  // single point there is nothing complete yet and that point is shown, marked partial.
  const partial = first !== undefined && first.value.length < 2;
  const last = first?.value[first.value.length - (partial ? 1 : 2)];
  return (
    <figure className="live-panel">
      <figcaption>
        <span className="live-panel-title">{SIGNAL_LABEL[signal]}</span>
        <span
          className={
            first === undefined || last === undefined ? "live-panel-value muted" : "live-panel-value"
          }
        >
          {first === undefined || last === undefined ? "–" : formatValue(last, first.unit)}
        </span>
        <span className="muted small">
          {first === undefined
            ? "no data"
            : `${first.service} · ${first.sli}, ${partial ? "partial bucket" : "last complete bucket"}`}
        </span>
      </figcaption>
      {lines.length === 0 ? (
        <div className="live-canvas live-canvas-empty muted">No points yet</div>
      ) : (
        <Suspense fallback={<Skeleton label="Loading the chart…" block className="skeleton-live" />}>
          <LiveChart
            option={option}
            label={`${SIGNAL_LABEL[signal]} of ${lines.map((l) => l.service).join(", ")}`}
          />
        </Suspense>
      )}
      {lines.length > 1 && (
        <ul className="plain legend">
          {lines.map((l, i) => (
            <li key={l.service}>
              <span className={`key key-line key-line-${String(i % 3)}`} aria-hidden="true" />
              {l.service}
            </li>
          ))}
        </ul>
      )}
    </figure>
  );
}

function RedCharts() {
  const [params] = useSearchParams();
  const searchWith = useSearchWith();
  const view = params.get("charts") === "table" ? "table" : "chart";
  const series = useQuery({
    queryKey: ["live-series"],
    queryFn: () => api.liveSeries(),
    refetchInterval: SERIES_POLL_MS,
  });
  const data = series.data;
  const seriesError = shownError(series);
  const seriesStale = refreshError(series);
  return (
    <section aria-labelledby="red-heading" className="card">
      <div className="card-head">
        <div>
          <h3 id="red-heading">Entry services</h3>
          <p className="muted small">
            {data === undefined
              ? "Rate, errors and latency of the services the alert watcher judges."
              : data.entry_services.length === 0
                ? "No entry service yet: the buffer has no spans or metrics to judge."
                : `${data.entry_services.join(", ")} · ${String(data.bucket_s)} s buckets`}
          </p>
        </div>
        <div className="segmented" role="group" aria-label="Chart view">
          <Link
            to={{ search: searchWith({ charts: null }) }}
            replace
            aria-current={view === "chart" ? "true" : undefined}
            className="btn btn-small"
          >
            Chart
          </Link>
          <Link
            to={{ search: searchWith({ charts: "table" }) }}
            replace
            aria-current={view === "table" ? "true" : undefined}
            className="btn btn-small"
          >
            Table
          </Link>
        </div>
      </div>
      {seriesError !== null && <Failure error={seriesError} />}
      {seriesStale !== null && <RefreshFailure error={seriesStale} />}
      {data === undefined ? (
        seriesError === null && <Skeleton label="Loading the series…" block className="skeleton-live" />
      ) : view === "table" ? (
        <SeriesTable data={data} />
      ) : (
        <div className="live-panels">
          {SIGNALS.map((signal) => (
            <Panel key={signal} data={data} signal={signal} />
          ))}
        </div>
      )}
    </section>
  );
}

// ---------- runs ----------

function LiveRun({ id, status }: { id: string; status: RunStatus | undefined }) {
  return (
    <RunEntry runId={id} status={status}>
      {status?.state === "running" && (
        <p className="muted small run-step">
          step {status.step + 1} of {STEPS.length} ({status.step_name})
        </p>
      )}
    </RunEntry>
  );
}

function LiveRuns({ order, poll }: { order: string[]; poll: boolean }) {
  const runs = useQuery({
    queryKey: ["live-runs"],
    queryFn: () => api.runs("live"),
    refetchInterval: (q) =>
      q.state.data?.some((r) => r.state === "queued" || r.state === "running") === true
        ? 2_000
        : poll
          ? RUNS_POLL_MS
          : false,
  });
  const byId = new Map((runs.data ?? []).map((r) => [r.run_id, r]));
  const runsError = shownError(runs);
  const runsStale = refreshError(runs);
  // This session's runs newest first (live status `run_ids` are in queue order), then earlier runs
  // by id. Run ids are hashes and `run_status` has no time, so that part is not newest first.
  const ids = [...new Set([...[...order].reverse(), ...[...byId.keys()].sort().reverse()])];
  return (
    <section aria-labelledby="live-runs-heading" className="card">
      <div className="card-head">
        <h3 id="live-runs-heading">Live runs</h3>
        <Link to="/?dataset=live" className="small">
          Open in Cases
        </Link>
      </div>
      {runsError !== null && <Failure error={runsError} />}
      {runsStale !== null && <RefreshFailure error={runsStale} />}
      {runs.data === undefined ? (
        runsError === null && <Skeleton label="Loading the live runs…" lines={3} />
      ) : ids.length === 0 ? (
        <p className="muted">No live runs yet. Diagnose now, or an alert, queues them here.</p>
      ) : (
        <ul className="plain run-list">
          {ids.map((id) => (
            <LiveRun key={id} id={id} status={byId.get(id)} />
          ))}
        </ul>
      )}
    </section>
  );
}

// ---------- Diagnose now ----------

// The baseline a snapshot reaches back by default (a priori: live.snapshot_before_min's default; the
// console cannot read the gateway's value, so the text says "by default").
const BASELINE_MIN = 20;
// How the gateway's `reason` begins when live diagnoses are what needs the model (`_reason` in its
// app.py, v1.0.1 on): only then does a diagnosis surely queue an AI record run.
const LIVE_RECORD_REASON = "Live diagnoses include an AI run";

/** Minutes of data time the buffer holds, or null before the first batch. */
export function bufferMinutes(status: LiveStatus): number | null {
  if (status.oldest_ns === null || status.newest_ns === null) return null;
  return (status.newest_ns - status.oldest_ns) / 60e9;
}

/**
 * The panel's sentence on the buffer, and whether there is nothing to diagnose. Plain words on when a
 * click helps (v1.0 customer trial, item 6): the panel used to speak in config keys and to snapshot an
 * empty buffer.
 */
export function bufferAdvice(status: LiveStatus | undefined): { empty: boolean; text: string } | null {
  if (status === undefined) return null;
  const minutes = bufferMinutes(status);
  if (total(status.rows) === 0 || minutes === null) {
    return {
      empty: true,
      text: "Nothing to diagnose yet: no telemetry has arrived. Point your OpenTelemetry Collector at this gateway first (the live guide says how).",
    };
  }
  const held = Math.floor(minutes);
  if (held < BASELINE_MIN) {
    return {
      empty: false,
      text: `The buffer holds ${String(held)} ${held === 1 ? "minute" : "minutes"} of data. A diagnosis compares the problem with the healthy time before it and needs about ${String(BASELINE_MIN)} minutes; with less it may find little.`,
    };
  }
  return { empty: false, text: `The buffer holds ${String(held)} minutes of data, enough for a diagnosis.` };
}

function DiagnosePanel(props: {
  onClose: () => void;
  status: LiveStatus | undefined;
  health: Health | undefined;
}) {
  const { onClose, status, health } = props;
  const client = useQueryClient();
  const [minutes, setMinutes] = useState("");
  const confirm = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    confirm.current?.focus();
  }, []);
  const parsed = minutes.trim() === "" ? undefined : Number(minutes);
  const invalid = parsed !== undefined && (!Number.isInteger(parsed) || parsed < 1);
  const diagnose = useMutation({
    mutationFn: () => api.liveDiagnose(parsed),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["live-runs"] });
      void client.invalidateQueries({ queryKey: ["live-status"] });
    },
  });
  const run = diagnose.data;
  const advice = bufferAdvice(status);
  const empty = advice?.empty === true;
  // The gateway is degraded exactly when what it is set to do needs the model (06 §3.2): new runs in
  // AI record by default (jobs.default_ai_mode), or live diagnoses that queue an AI record run
  // (live.ai_modes). The console cannot read live.ai_modes; the gateway's `reason` names the live case
  // when the default mode is not record. Otherwise the panel says it only as a condition (v1.0.1
  // final review: a default of record with live.ai_modes [off] queues no record run at all).
  const aiDown = health?.ai.reachable === false && health.status === "degraded";
  const liveRecord = aiDown && (health.reason ?? "").startsWith(LIVE_RECORD_REASON);
  return (
    <section aria-labelledby="diagnose-heading" className="card confirm">
      <h3 id="diagnose-heading">{run === undefined ? "Diagnose now?" : "Diagnosis queued"}</h3>
      {run === undefined ? (
        <>
          <p>
            Use this when something is wrong right now and the alert watcher has not started a run. Wait about
            90 seconds to 2 minutes after the problem starts, so it is in the data, then click; later, its
            start falls into the baseline and hides it. Veyltrace saves the recent telemetry as a snapshot and
            diagnoses it; the runs appear under Live runs.
          </p>
          {advice !== null &&
            (empty ? (
              <div className="notice notice-warn">
                <span className="shape" aria-hidden="true">
                  ▲
                </span>
                <p id="diagnose-buffer">{advice.text}</p>
              </div>
            ) : (
              <p className="muted">{advice.text}</p>
            ))}
          {aiDown && (
            <p className="muted">
              {liveRecord
                ? "The AI model does not answer, so the AI record run this queues will fail; the AI off run still works."
                : "The AI model does not answer. If live.ai_modes includes record, the AI record run this queues will fail; the AI off run still works."}
            </p>
          )}
          <div className="field field-inline">
            <label htmlFor="before-min">Minutes before now</label>
            <input
              id="before-min"
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              placeholder="gateway default"
              value={minutes}
              aria-invalid={invalid}
              aria-describedby="before-min-help"
              onChange={(e) => {
                setMinutes(e.target.value);
              }}
            />
            <small id="before-min-help">
              {invalid
                ? "Enter a whole number of minutes, 1 or more."
                : `How far back the snapshot reaches. Empty: the gateway's default, ${String(BASELINE_MIN)} minutes unless changed (live.snapshot_before_min), the healthy time a diagnosis needs. At most the buffer's length, 30 minutes by default (live.buffer_minutes).`}
            </small>
          </div>
          {diagnose.error !== null && <Failure error={diagnose.error} action="diagnose now" />}
          <div className="actions">
            <button
              ref={confirm}
              type="button"
              className="btn btn-primary"
              disabled={invalid || empty || diagnose.isPending}
              aria-describedby={empty ? "diagnose-buffer" : undefined}
              onClick={() => {
                diagnose.mutate();
              }}
            >
              {diagnose.isPending ? "Writing snapshot…" : "Snapshot and diagnose"}
            </button>
            <button type="button" className="btn" onClick={onClose}>
              Cancel
            </button>
          </div>
        </>
      ) : (
        <>
          <div role="status" className="notice notice-ok">
            <span className="shape" aria-hidden="true">
              ✔
            </span>
            <p>
              Snapshot written. Run <code>{run.run_id}</code> (AI {run.ai_mode}) is {run.state}; the other{" "}
              <code>live.ai_modes</code> runs, if any, are queued after it and appear under Live runs.
            </p>
          </div>
          <div className="actions">
            <Link to={`/runs/${run.run_id}`} className="btn btn-primary">
              Open the run
            </Link>
            <button type="button" className="btn" onClick={onClose}>
              Close
            </button>
          </div>
        </>
      )}
    </section>
  );
}

// ---------- disabled ----------

/** The customer guide to live mode (docs/guide/live-setup.md, #685), where the setup details live. */
const LIVE_GUIDE = "https://github.com/DuhItzAniket/Veyltrace/blob/main/docs/guide/live-setup.md";

function LiveOff() {
  return (
    <section aria-labelledby="live-off-heading" className="card">
      <div className="card-head">
        <div className="title-row">
          <h3 id="live-off-heading">The live receiver is off</h3>
          <HelpLink topic="live-mode" />
        </div>
        <Chip tone="off" shape="○">
          disabled
        </Chip>
      </div>
      <p>This gateway does not accept OpenTelemetry data, so there is nothing to watch yet. To turn it on:</p>
      <ol className="howto">
        <li>
          Set <code>live.enabled: true</code> in <code>config/gateway.yaml</code>, or in the config folder
          that <code>VEYLTRACE_CONFIG_DIR</code> names.
        </li>
        <li>
          Restart the gateway. Its OTLP/HTTP receiver then listens on <code>live.otlp_host</code>:
          <code>live.otlp_port</code> (<code>127.0.0.1:4319</code> by default) and the alert watcher starts.
        </li>
        <li>
          Point an OpenTelemetry Collector&apos;s OTLP/HTTP exporter (<code>otlp_http</code>, or{" "}
          <code>otlphttp</code> in older Collectors), or an SDK, at <code>http://127.0.0.1:4319</code>. Spans,
          metrics and logs are accepted as JSON or protobuf. A Collector in a container cannot use 127.0.0.1,
          which is the container itself: use <code>http://host.docker.internal:4319</code> on Docker Desktop,
          or host networking on Linux Docker Engine.
        </li>
      </ol>
      <p>
        The{" "}
        <a href={LIVE_GUIDE} target="_blank" rel="noreferrer">
          live setup guide
        </a>{" "}
        has a Collector config to paste, the warm-up and when to click Diagnose now.
      </p>
      <p className="muted small">
        This page then shows the buffer, the entry services&apos; rate, errors and latency, the watcher, an
        event feed and a Diagnose now button.
      </p>
    </section>
  );
}

// ---------- page ----------

export function Live() {
  useDocumentTitle("Live");
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.health(), staleTime: 30_000 });
  const enabled = health.data?.live.enabled === true;
  const status = useQuery({
    queryKey: ["live-status"],
    queryFn: () => api.liveStatus(),
    enabled,
    refetchInterval: STATUS_POLL_MS,
    retry: false,
  });
  const off =
    health.data !== undefined &&
    (!enabled || (status.error instanceof ApiError && status.error.code === "live_disabled"));
  const on = enabled && !off;
  const feed = useLiveEvents(on);
  const [asking, setAsking] = useState(false);
  const healthError = shownError(health);
  const statusError = shownError(status);
  // A refused refresh over data still on screen (a 503 `live_disabled` turns the page off instead).
  const statusStale = off ? null : refreshError(status);
  return (
    <section aria-labelledby="live-heading" className="live">
      <div className="page-head">
        <div>
          <div className="title-row">
            <h2 id="live-heading">Live</h2>
            <HelpLink topic="live" />
          </div>
          <p className="muted">
            OpenTelemetry data this gateway receives, its alert watcher, and the runs it starts.
          </p>
        </div>
        {on && (
          <div className="toolbar">
            <button
              type="button"
              className="btn btn-primary"
              aria-expanded={asking}
              disabled={asking}
              onClick={() => {
                setAsking(true);
              }}
            >
              Diagnose now…
            </button>
          </div>
        )}
      </div>
      {healthError !== null && <Failure error={healthError} />}
      {health.data === undefined && healthError === null && (
        // Live on or off is not known yet, so this is no particular card's shape.
        <div className="card">
          <Skeleton label="Checking the gateway…" lines={3} />
        </div>
      )}
      {asking && on && (
        <DiagnosePanel
          status={status.data}
          health={health.data}
          onClose={() => {
            setAsking(false);
          }}
        />
      )}
      {off && <LiveOff />}
      {on && (
        <>
          {statusError !== null && <Failure error={statusError} />}
          {statusStale !== null && <RefreshFailure error={statusStale} />}
          {status.data === undefined && statusError === null && <TilesSkeleton />}
          {status.data !== undefined && <StatusTiles status={status.data} />}
          <RedCharts />
        </>
      )}
      {health.data !== undefined && (
        <div className={on ? "live-columns" : undefined}>
          <LiveRuns order={status.data?.run_ids ?? []} poll={on} />
          {on && <EventFeed items={feed.items} state={feed.state} />}
        </div>
      )}
      {on && status.data !== undefined && <BufferTable status={status.data} />}
    </section>
  );
}
