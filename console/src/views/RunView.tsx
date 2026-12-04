// Run view (docs/06 §5.2 "/runs/:runId"): progress until the run is done, then sections a–i: the
// verdict banner, candidate set, ranked table, AI provenance and telemetry, the propagation graph,
// the timeline, the incident card, the evidence table and claim matrix, the proposals, and the
// receipt with replay, under a sticky bar of links to the main ones (SectionNav.tsx). Every value
// shown is an artifact value. Progress comes from the run's event stream, with 2 s polling whenever
// the stream is down. The graph and chart load as separate chunks. A part still loading shows a
// skeleton of its shape; a part that loaded stays when a later request fails (the offline banner,
// Offline.tsx, says the gateway is away).
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import type { RunStatus } from "../../../contracts/generated/ts/api";
import { ApiError, type SseMessage, api, streamRunEvents } from "../api";
import { STEPS, STEP_LABEL } from "../steps";
import { useDocumentTitle } from "../title";
import { AtomPanel, EvidenceTable } from "./Evidence";
import { CardMarkdownSheet, IncidentCard } from "./IncidentCard";
import { PropagationGraph } from "./PropagationGraph";
import { ClaimMatrix, ProposalsPanel } from "./Proposals";
import { Provenance } from "./Provenance";
import { ReceiptPanel } from "./Receipt";
import { ReportExport } from "./Report";
import { SectionNav } from "./SectionNav";
import { Timeline } from "./Timeline";
import { AiModeChip, Failure, RefreshFailure, RunStateChip, Skeleton, refreshError, shownError } from "./ui";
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
  const error = shownError(verdict) ?? shownError(alert);
  if (error !== null) return <Failure error={error} />;
  if (verdict.data === undefined || alert.data === undefined) return <VerdictSkeleton />;
  const v = verdict.data;
  const cardError = shownError(card);
  // Each part the section bar links to sits in a `run-part` with that link's id (SectionNav.tsx).
  return (
    <>
      <SectionNav />
      <div id="run-verdict" className="run-part">
        <StatusBanner
          verdict={v}
          alert={alert.data}
          aiMode={status.ai_mode}
          lock={lock.data}
          lockFailed={shownError(lock) !== null}
        />
      </div>
      <div id="run-candidates" className="run-part">
        <CandidateSet verdict={v} />
        <RankedTable verdict={v} />
      </div>
      <Provenance
        verdict={v}
        manifest={manifest.data}
        caseManifest={caseManifest.data}
        aiMode={status.ai_mode}
        manifestFailed={shownError(manifest) !== null}
        caseManifestFailed={shownError(caseManifest) !== null}
      />
      <TrialPanel verdict={v} />
      <AtomPanel runId={runId} />
      <CardMarkdownSheet runId={runId} />
      <div id="run-graph" className="run-part">
        <PropagationGraph runId={runId} verdict={v} card={card.data} />
      </div>
      <div id="run-timeline" className="run-part">
        <Timeline runId={runId} verdict={v} alert={alert.data} />
      </div>
      <div id="run-card" className="run-part">
        {cardError !== null && <Failure error={cardError} />}
        {card.data === undefined && cardError === null && (
          // Not a region of its own: "Incident card" names the loaded card only.
          <div className="card">
            <h3>Incident card</h3>
            <Skeleton label="Loading the incident card…" lines={4} />
          </div>
        )}
        {card.data !== undefined && <IncidentCard runId={runId} card={card.data} />}
      </div>
      <div id="run-evidence" className="run-part">
        {/* A service is ranked once per component, but the filter names it once; the candidate set
            comes first, then the ranked services (the evidence's default order). */}
        <EvidenceTable
          runId={runId}
          services={[
            ...new Set([...v.candidate_set.map((m) => m.service), ...v.ranked.map((r) => r.service)]),
          ]}
        />
        <ClaimMatrix runId={runId} verdict={v} />
      </div>
      <ProposalsPanel runId={runId} verdict={v} aiMode={status.ai_mode} />
      <div id="run-receipt" className="run-part">
        <ReceiptPanel
          runId={runId}
          manifest={manifest.data}
          aiMode={status.ai_mode}
          manifestFailed={shownError(manifest) !== null}
        />
      </div>
      <Glossary />
    </>
  );
}

/** The verdict banner's shape while the verdict loads: no status word, so nothing reads as one. */
function VerdictSkeleton() {
  return (
    <div className="banner banner-skeleton">
      <div className="banner-top">
        <span className="status-mark skeleton-mark" aria-hidden="true" />
        <Skeleton label="Loading the verdict…" lines={2} className="skeleton-grow" />
      </div>
      <Skeleton label="" lines={2} />
    </div>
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
  const statusError = shownError(status);
  // Progress polled every 2 s while the stream is down: a poll the gateway refused says so.
  const statusStale = refreshError(status);
  useRunEvents(runId, s !== undefined && s.state !== "done" && s.state !== "failed", setStreaming);
  // The same query as the verdict banner's (one request): the title names the verdict (W-20).
  const verdict = useQuery({
    queryKey: ["verdict", runId],
    queryFn: () => api.verdict(runId),
    enabled: s?.state === "done",
    staleTime: Infinity,
  });
  const word = s === undefined ? "" : s.state === "done" ? (verdict.data?.status ?? "") : s.state;
  useDocumentTitle(`Run ${runId.slice(0, 8)}${word === "" ? "" : ` · ${word}`}`);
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
            <p className="muted run-subline">
              Case <code>{s.case_id}</code> of {s.dataset}
            </p>
          )}
        </div>
        {s !== undefined && (
          <div className="toolbar">
            <RunStateChip state={s.state} />
            <AiModeChip mode={s.ai_mode} />
            {s.state === "done" && <ReportExport status={s} />}
          </div>
        )}
      </div>
      {statusError !== null && <Failure error={statusError} />}
      {statusStale !== null && <RefreshFailure error={statusStale} />}
      {s === undefined && statusError === null && <VerdictSkeleton />}
      {s !== undefined && s.state !== "done" && <Progress status={s} />}
      {s?.state === "done" && <FinishedRun status={s} />}
    </section>
  );
}
