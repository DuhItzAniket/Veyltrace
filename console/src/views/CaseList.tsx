// Case list (docs/06 §5.2 "/"): datasets, cases with system, sources and every run with its job
// state, AI mode and verdict status, and a Run button with the AI mode (defaulting to the gateway's
// jobs.default_ai_mode from /health). Dataset and page live in the URL so the view can be shared;
// changing them replaces the history entry (Back leaves the list instead of undoing a choice), and
// the chosen dataset is remembered on this device for the next visit (prefs.ts).
// On a phone the table turns into one compact card per case (styles.css `.stack-table`, CaseList.css):
// id, runs with their verdicts, and Run; system and sources on one small line, hidden while unknown
// (AND-13). The bundled synthetic dataset's cases carry a "Sample" chip.
import { useMutation, useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import type { CaseSummary, RunRequest, RunStatus } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { loadDataset, saveDataset } from "../prefs";
import { useDocumentTitle } from "../title";
import "./CaseList.css";
import { SourceChips } from "./Provenance";
import { useGatewayAway } from "./away";
import {
  AiModeChip,
  Chip,
  Failure,
  Pager,
  RefreshFailure,
  RunStateChip,
  StatusChip,
  WaitingForServer,
  refreshError,
  shownError,
} from "./ui";

export const PAGE = 50; // cases per page (a priori: one screen of rows); search links a case to its page
const AI_MODES: RunRequest["ai_mode"][] = ["off", "record", "replay"];
const LIVE_DATASET = "live"; // the gateway's snapshot dataset (veyltrace_gateway.snapshot)

/** "1 case", "2 cases". */
function cases_(n: number): string {
  return `${String(n)} ${n === 1 ? "case" : "cases"}`;
}
const UNKNOWN = "not known yet";
const SAMPLE_DATASET = "synth"; // the bundled synthetic incidents (docs/04), shown as samples

/** The case's finished runs and every queued, running or failed run the gateway reports for it
 * (06 §5.2: the latest run status), sorted by run id. */
function runIds(c: CaseSummary, states: Map<string, RunStatus>): string[] {
  const reported = [...states.values()].filter((r) => r.case_id === c.case_id).map((r) => r.run_id);
  return [...new Set([...c.runs, ...reported])].sort();
}

/** One run: id, job state, AI mode and, once done, the verdict status read from its verdict. */
/** One run in a list: its link and chips. `children` (a live run's current step) stays inside the
 * same list item, so a screen reader announces it with its run. */
export function RunEntry({
  runId,
  status,
  children,
}: {
  runId: string;
  status: RunStatus | undefined;
  children?: ReactNode;
}) {
  const done = status?.state === "done";
  const verdict = useQuery({
    queryKey: ["verdict", runId],
    queryFn: () => api.verdict(runId),
    enabled: done,
    staleTime: Infinity, // a finished run's verdict never changes (06 §5.1)
    retry: false,
  });
  return (
    <li>
      <Link to={`/runs/${runId}`} className="run-link">
        {/* Spaces keep the link's accessible name readable: "<id> done AI off CONFIRMED". */}
        <code>{runId}</code>{" "}
        {status === undefined ? (
          <Chip tone="off">status unknown</Chip>
        ) : (
          <RunStateChip state={status.state} />
        )}
        {status !== undefined && (
          <>
            {" "}
            <AiModeChip mode={status.ai_mode} />
          </>
        )}
        {verdict.data !== undefined && (
          <>
            {" "}
            <StatusChip status={verdict.data.status} />
          </>
        )}
      </Link>
      {children}
    </li>
  );
}

function CaseRow(props: {
  c: CaseSummary;
  states: Map<string, RunStatus>;
  defaultMode: RunRequest["ai_mode"];
  /** /health `ai.reachable`: false when the gateway's probe found no model runtime. */
  aiReachable: boolean | null | undefined;
}) {
  const { c, states, defaultMode, aiReachable } = props;
  const navigate = useNavigate();
  const [chosen, setMode] = useState<RunRequest["ai_mode"] | null>(null);
  const mode = chosen ?? defaultMode;
  const start = useMutation({
    mutationFn: () => api.startRun({ dataset: c.dataset, case_id: c.case_id, ai_mode: mode }),
    onSuccess: (status) => void navigate(`/runs/${status.run_id}`),
  });
  const ids = runIds(c, states);
  return (
    <tr>
      <th scope="row">
        <span className="case-id">{c.case_id}</span>
        {c.dataset === SAMPLE_DATASET && (
          <>
            {" "}
            <span className="chip chip-neutral case-sample">Sample</span>
          </>
        )}
      </th>
      <td data-label="System" className={c.system === null ? "case-meta case-unknown" : "case-meta"}>
        {c.system === null ? (
          <span className="muted small" title="Known after the first run">
            unknown
          </span>
        ) : (
          <Chip tone="neutral">{c.system}</Chip>
        )}
      </td>
      <td data-label="Sources" className={c.sources === null ? "case-meta case-unknown" : "case-meta"}>
        {c.sources === null ? (
          <span className="muted small" title="Known after the first run">
            {UNKNOWN}
          </span>
        ) : (
          <SourceChips sources={c.sources} />
        )}
      </td>
      <td data-label="Runs" className="wide case-runs">
        {ids.length === 0 ? (
          <span className="muted small">no runs yet</span>
        ) : (
          <ul className="plain run-list">
            {ids.map((runId) => (
              <RunEntry key={runId} runId={runId} status={states.get(runId)} />
            ))}
          </ul>
        )}
      </td>
      <td data-label="New run" className="wide case-new-run">
        <div className="run-start">
          <label>
            <span className="visually-hidden">AI mode for {c.case_id}</span>
            <select
              value={mode}
              onChange={(e) => {
                setMode(e.target.value as RunRequest["ai_mode"]);
              }}
            >
              {AI_MODES.map((m) => (
                <option key={m} value={m}>
                  AI {m}
                  {m === "record" && aiReachable === false ? " (model unreachable)" : ""}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            // Secondary: one green call to action per row would make the list mostly green.
            className="btn btn-run"
            aria-label={`Run ${c.case_id}`}
            disabled={start.isPending}
            onClick={() => {
              start.mutate();
            }}
          >
            {start.isPending ? "Starting…" : "Run"}
          </button>
        </div>
        {mode === "record" && aiReachable === false && (
          <p className="field-note warn-text">
            <span className="shape" aria-hidden="true">
              ▲
            </span>{" "}
            Veyltrace cannot reach the model, so an AI record run would propose nothing and its AI step would
            fail. Choose AI off, or start the model first.
          </p>
        )}
        {start.error !== null && <Failure error={start.error} action="start the run" />}
      </td>
    </tr>
  );
}

/** The case table's shape while the datasets or the cases load; never an empty or failed list. */
function CasesSkeleton({ label }: { label: string }) {
  const away = useGatewayAway();
  if (away) return <WaitingForServer />;
  return (
    <div className="table-wrap skeleton-table">
      <p className="visually-hidden">{label}</p>
      {[0, 1, 2, 3].map((row) => (
        <div className="skeleton-row" key={row} aria-hidden="true">
          <span className="skeleton-bar" />
          <span className="skeleton-bar" />
          <span className="skeleton-bar" />
          <span className="skeleton-bar" />
        </div>
      ))}
    </div>
  );
}

export function CaseList() {
  useDocumentTitle("Cases");
  const [params, setParams] = useSearchParams();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.health(), staleTime: 30_000 });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api.datasets() });
  const list = datasets.data;
  const chosen = params.get("dataset");
  const remembered = loadDataset();
  // Default: the dataset chosen last time on this device, when this gateway has it; else the first
  // dataset with cases other than `live` (listed first; its snapshots have an unknown system and no
  // runs, a poor first page), then `live`, then the first one.
  const dataset =
    chosen ??
    (
      list?.find((d) => d.dataset === remembered) ??
      list?.find((d) => d.cases > 0 && d.dataset !== LIVE_DATASET) ??
      list?.find((d) => d.cases > 0) ??
      list?.[0]
    )?.dataset;
  useEffect(() => {
    // Remember a dataset this gateway has, whether the picker or a link (?dataset=) chose it.
    if (chosen !== null && list?.some((d) => d.dataset === chosen) === true) saveDataset(chosen);
  }, [chosen, list]);
  const offset = Number(params.get("offset") ?? "0");
  const cases = useQuery({
    queryKey: ["cases", dataset, offset],
    queryFn: () => api.cases(dataset ?? "", PAGE, offset),
    enabled: dataset !== undefined,
  });
  const runs = useQuery({
    queryKey: ["runs", dataset],
    queryFn: () => api.runs(dataset ?? ""),
    enabled: dataset !== undefined,
    // Keep job states fresh while any run of this dataset is still queued or running.
    refetchInterval: (q) =>
      q.state.data?.some((r) => r.state === "queued" || r.state === "running") ? 2000 : false,
  });
  const states = new Map((runs.data ?? []).map((r) => [r.run_id, r]));
  const defaultMode = health.data?.ai.default_mode ?? "off";
  const datasetsError = shownError(datasets);
  const casesError = shownError(cases);
  // The job states poll every 2 s while a run is queued or running; any refresh can be refused.
  const stale = refreshError(datasets) ?? refreshError(cases) ?? refreshError(runs);
  const page = cases.data;
  return (
    <section aria-labelledby="cases-heading">
      <div className="page-head">
        <div>
          <h2 id="cases-heading">Cases</h2>
          <p className="muted">
            {page === undefined ? "Each case with its runs and their verdicts." : cases_(page.total)}
          </p>
        </div>
        {list !== undefined && dataset !== undefined && (
          <div className="toolbar">
            <Link className="btn" to="/import">
              Import telemetry
            </Link>
            <label className="inline-field">
              Dataset
              <select
                value={dataset}
                onChange={(e) => {
                  setParams({ dataset: e.target.value }, { replace: true });
                }}
              >
                {list.map((d) => (
                  <option key={d.dataset} value={d.dataset}>
                    {d.dataset} ({cases_(d.cases)})
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
      </div>
      {datasetsError !== null && <Failure error={datasetsError} />}
      {stale !== null && <RefreshFailure error={stale} />}
      {list === undefined ? (
        datasetsError === null && <CasesSkeleton label="Loading datasets…" />
      ) : dataset === undefined ? (
        <div className="empty empty-cta">
          <p>
            <strong>No cases yet.</strong> Import telemetry exported from your own system to make a case, or
            open the setup guide to check the engine and try a sample incident.
          </p>
          <div className="actions">
            <Link className="btn btn-primary" to="/import">
              Import telemetry
            </Link>
            <Link className="btn" to="/welcome">
              Open the setup guide
            </Link>
          </div>
        </div>
      ) : (
        <>
          {casesError !== null && <Failure error={casesError} />}
          {page === undefined ? (
            casesError === null && <CasesSkeleton label="Loading cases…" />
          ) : page.items.length === 0 ? (
            <div className="empty empty-cta">
              <p>This dataset has no cases yet.</p>
              <div className="actions">
                <Link className="btn btn-primary" to="/import">
                  Import telemetry
                </Link>
              </div>
            </div>
          ) : (
            <>
              <div className="table-wrap">
                <table className="case-table stack-table">
                  <caption className="visually-hidden">Cases of {dataset}</caption>
                  <thead>
                    <tr>
                      <th scope="col">Case</th>
                      <th scope="col">System</th>
                      <th scope="col">Sources</th>
                      <th scope="col">Runs</th>
                      <th scope="col">New run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((c) => (
                      <CaseRow
                        key={c.case_id}
                        c={c}
                        states={states}
                        defaultMode={defaultMode}
                        aiReachable={health.data?.ai.reachable}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager
                offset={page.offset}
                limit={page.limit}
                total={page.total}
                onPage={(next) => {
                  setParams({ dataset, offset: String(next) }, { replace: true });
                }}
              />
            </>
          )}
        </>
      )}
    </section>
  );
}
