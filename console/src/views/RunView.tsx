// Run view (docs/06 §5.2 "/runs/:runId"): progress until the run is done, then the verdict
// sections a–d, AI provenance and telemetry, the card's propagation path and timeline as plain lists
// (the graph and the chart are not built), and the evidence table. Every value shown is an artifact
// value. Progress comes from the run's event stream, with 2 s polling whenever the stream is down.
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import type { Card, RunStatus } from "../../../contracts/generated/ts/api";
import { ApiError, type SseMessage, api, streamRunEvents } from "../api";
import { STEPS, STEP_LABEL } from "../steps";
import { AtomPanel, EvidenceTable } from "./Evidence";
import { Provenance } from "./Provenance";
import { AiModeChip, AtomLink, Failure, RunStateChip } from "./ui";
import { CandidateSet, Glossary, RankedTable, StatusBanner, TrialPanel } from "./Verdict";

const POLL_MS = 2000; // run status refresh while queued or running (06 §5.1 polling fallback)

/** Poll while the run is queued or running; stop once it ended or the gateway does not know it
 * (404 `run_not_found`, e.g. a job lost on a gateway restart), which polling cannot change. */
export function pollInterval(data: RunStatus | undefined, error: Error | null): number | false {
  if (data?.state === "done" || data?.state === "failed") return false;
  if (error instanceof ApiError && error.status === 404) return false;
  return POLL_MS;
}

/**
 * Apply one run event (06 §3.2: `started`/`finished` with {step, step_name}, then `done` or
 * `failed`) to the cached status. Step events move the indicator at once; `done` and `failed`
 * refetch the status, which carries the final state and error.
 */
export function applyRunEvent(client: QueryClient, runId: string, message: SseMessage): void {
  const key = ["run", runId];
  if (message.event === "done" || message.event === "failed") {
    void client.invalidateQueries({ queryKey: key });
    return;
  }
  if (message.event !== "started" && message.event !== "finished") return;
  let payload: unknown;
  try {
    payload = JSON.parse(message.data);
  } catch {
    return;
  }
  if (typeof payload !== "object" || payload === null) return;
  const step = "step" in payload && typeof payload.step === "number" ? payload.step : undefined;
  const name =
    "step_name" in payload && typeof payload.step_name === "string" ? payload.step_name : undefined;
  if (step === undefined || name === undefined) return;
  client.setQueryData<RunStatus>(key, (old) =>
    old === undefined || old.state === "done" || old.state === "failed"
      ? old
      : { ...old, state: "running", step, step_name: name },
  );
}

/**
 * Follow the run's event stream while it is unfinished, reporting through `setLive` whether it is
 * open; the caller polls whenever it is not (stream refused, broken or ended early).
 */
function useRunEvents(runId: string, active: boolean, setLive: (live: boolean) => void): void {
  const client = useQueryClient();
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    setLive(true);
    streamRunEvents(
      runId,
      (message) => {
        applyRunEvent(client, runId, message);
      },
      abort.signal,
    )
      .catch(() => undefined)
      .finally(() => {
        if (abort.signal.aborted) return;
        setLive(false);
        void client.invalidateQueries({ queryKey: ["run", runId] });
      });
    return () => {
      abort.abort();
      setLive(false);
    };
  }, [runId, active, client, setLive]);
}

function stepState(index: number, s: RunStatus): "done" | "current" | "failed" | "pending" {
  if (s.state === "queued") return "pending";
  if (index < s.step) return "done";
  if (index > s.step) return "pending";
  return s.state === "failed" ? "failed" : "current";
}

const STEP_SHAPE = { done: "✔", current: "●", failed: "✖", pending: "○" } as const;

export function Progress({ status }: { status: RunStatus }) {
  const total = STEPS.length;
  const position = Math.min(status.step + 1, total);
  const text =
    status.state === "queued"
      ? "Queued: waiting for the worker"
      : status.state === "failed"
        ? `Failed at step ${String(position)} of ${String(total)} (${status.step_name})`
        : `Running step ${String(position)} of ${String(total)} (${status.step_name})`;
  const width = status.state === "queued" ? 0 : (status.step / total) * 100;
  return (
    <section aria-label="Progress" className="card">
      <div className="progress-head">
        <h3>Progress</h3>
        <RunStateChip state={status.state} />
      </div>
      <div aria-live="polite">
        <p role="status">
          {text}
          {status.error === null ? "" : `: ${status.error}`}
        </p>
      </div>
      <div className="progress-bar" aria-hidden="true">
        <span style={{ width: `${String(width)}%` }} />
      </div>
      <ol className="stepper" aria-label="Pipeline steps">
        {STEPS.map((name, index) => {
          const state = stepState(index, status);
          return (
            <li key={name} className={state}>
              <span className="shape" aria-hidden="true">
                {STEP_SHAPE[state]}
              </span>
              <span className="step-text">
                {STEP_LABEL[name]}
                <code>{name}</code>
              </span>
              <span className="visually-hidden">{state}</span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function iso(tNs: number): string {
  return new Date(tNs / 1e6).toISOString(); // display only: ns as a JS number loses precision
}

function PathAndTimeline({ card }: { card: Card }) {
  return (
    <div className="grid-2">
      <section aria-label="Propagation path" className="card">
        <h3>Propagation path</h3>
        {card.path.length === 0 ? (
          <p className="empty">No propagation path</p>
        ) : (
          <>
            {/* Only a CONFIRMED path starts at a confirmed root (06 §5.3 rule 1). */}
            {card.status !== "CONFIRMED" && (
              <p className="muted">From the leading candidate, not confirmed</p>
            )}
            <ol className="path">
              {card.path.map((node) => (
                <li key={node}>{node}</li>
              ))}
            </ol>
          </>
        )}
      </section>
      <section aria-label="Timeline" className="card">
        <h3>Timeline</h3>
        {card.timeline.length === 0 ? (
          <p className="empty">No timeline events</p>
        ) : (
          <ul className="timeline">
            {card.timeline.map((event) => (
              <li key={`${String(event.t_ns)}-${event.label}`}>
                <time>{iso(event.t_ns)}</time> {event.label}{" "}
                {event.cites.map((id) => (
                  <AtomLink key={id} id={id} />
                ))}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function FinishedRun({ status }: { status: RunStatus }) {
  const runId = status.run_id;
  const finished = { staleTime: Infinity } as const; // finished-run artifacts are immutable (06 §5.1)
  const verdict = useQuery({ queryKey: ["verdict", runId], queryFn: () => api.verdict(runId), ...finished });
  const alert = useQuery({ queryKey: ["alert", runId], queryFn: () => api.alert(runId), ...finished });
  const card = useQuery({ queryKey: ["card", runId], queryFn: () => api.card(runId), ...finished });
  const lock = useQuery({
    queryKey: ["config-lock", runId],
    queryFn: () => api.configLock(runId),
    ...finished,
  });
  const manifest = useQuery({
    queryKey: ["run-manifest", runId],
    queryFn: () => api.runManifest(runId),
    ...finished,
  });
  // The case manifest of the case's newest finished run (06 §3.2); same sources for this run unless
  // the runs used different source overrides.
  const caseManifest = useQuery({
    queryKey: ["case", status.dataset, status.case_id],
    queryFn: () => api.caseManifest(status.dataset, status.case_id),
    ...finished,
  });
  const error = verdict.error ?? alert.error;
  if (error !== null) return <Failure error={error} />;
  if (verdict.data === undefined || alert.data === undefined)
    return <p className="muted">Loading verdict…</p>;
  const v = verdict.data;
  return (
    <>
      <StatusBanner verdict={v} alert={alert.data} aiMode={status.ai_mode} lock={lock.data} />
      <CandidateSet verdict={v} />
      <RankedTable verdict={v} />
      <Provenance
        verdict={v}
        manifest={manifest.data}
        caseManifest={caseManifest.data}
        aiMode={status.ai_mode}
      />
      <TrialPanel verdict={v} />
      <AtomPanel runId={runId} />
      {card.error !== null && <Failure error={card.error} />}
      {card.data !== undefined && <PathAndTimeline card={card.data} />}
      {/* A service is ranked once per component, but the filter names it once. */}
      <EvidenceTable runId={runId} services={[...new Set(v.ranked.map((r) => r.service))]} />
      <Glossary />
    </>
  );
}

export function RunView() {
  const { runId = "" } = useParams();
  const [streaming, setStreaming] = useState(false);
  const status = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.run(runId),
    refetchInterval: (q) => (streaming ? false : pollInterval(q.state.data, q.state.error)),
  });
  const s = status.data;
  useRunEvents(runId, s !== undefined && s.state !== "done" && s.state !== "failed", setStreaming);
  return (
    <section aria-labelledby="run-heading">
      <div className="page-head">
        <div>
          <p className="crumbs">
            <Link to={s === undefined ? "/" : `/?dataset=${s.dataset}`}>Cases</Link>
            {s !== undefined && (
              <>
                {" / "}
                {s.dataset} / <code>{s.case_id}</code>
              </>
            )}
          </p>
          <h2 id="run-heading">
            Run <code>{runId}</code>
          </h2>
          {s !== undefined && (
            <p className="muted">
              Case <code>{s.case_id}</code> of {s.dataset}
            </p>
          )}
        </div>
        {s !== undefined && (
          <div className="toolbar">
            <RunStateChip state={s.state} />
            <AiModeChip mode={s.ai_mode} />
          </div>
        )}
      </div>
      {status.error !== null && <Failure error={status.error} />}
      {s !== undefined && s.state !== "done" && <Progress status={s} />}
      {s?.state === "done" && <FinishedRun status={s} />}
    </section>
  );
}
