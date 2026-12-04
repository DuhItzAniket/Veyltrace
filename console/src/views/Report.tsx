// Report export (#685, ADR decision 6; docs/06 §5.2): a finished run as a report someone can keep.
// - Markdown: the run's card.md (fetched from the gateway, unchanged) under a header naming the
//   case, dataset, run, verdict status and confidence, AI mode and the receipt's hashes. Saved as
//   `report-<run>.md` where files can be saved (a browser, the desktop app); in the phone apps
//   shared through the system share sheet or copied, with the text in a sheet (`?report=md`), as
//   card.md is (IncidentCard.tsx, share.ts).
// - PDF: a print-friendly page, `/runs/:runId/report` (shown without the app header, App.tsx, so it
//   has its own <h1>), whose "Save as PDF" button opens the print dialog (WebView2's and every
//   browser's offer "Save as PDF"). The phone apps have no print dialog, so they offer the Markdown
//   only. Its "Back to the run" never leaves the report in the history.
// Every value is an artifact value (verdict.json, card.json, receipt.json, run_manifest.json,
// graph); the console counts and lays out, and decides nothing (console AGENTS.md "Never").
import "./Report.css";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import type { Card, Receipt, RunStatus, Verdict } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { canSaveFiles, canShare, copyText, saveFile, shareText } from "../share";
import { useDocumentTitle } from "../title";
import { OUTCOME_TEXT, type SheetOutcome, markdownQuery, sheetOutcome } from "./IncidentCard";
import { pollInterval } from "./RunView";
import { iso } from "./timelineModel";
import { Headline } from "./Verdict";
import {
  AiModeChip,
  Drawer,
  Failure,
  SHEET,
  STATUS_SHAPE,
  Skeleton,
  num,
  shownError,
  useCloseSheet,
} from "./ui";

/** Link state of the run page's PDF link: the report's Back returns to that history entry. */
const FROM_RUN = { fromRun: true } as const;
const MARKDOWN = "text/markdown";
const finished = { staleTime: Infinity } as const; // a finished run's artifacts never change (06 §5.1)

/** What the Markdown report's header names, all read from the run's artifacts. */
export interface ReportFacts {
  runId: string;
  caseId: string;
  dataset: string;
  aiMode: RunStatus["ai_mode"];
  verdict: Pick<Verdict, "status" | "confidence">;
  receipt: Receipt;
}

/** The file name of a run's Markdown report. */
export function reportName(runId: string): string {
  return `report-${runId}.md`;
}

/** The Markdown report: a header of artifact values, then card.md exactly as the gateway sent it. */
export function reportMarkdown(facts: ReportFacts, cardMd: string): string {
  const { runId, caseId, dataset, aiMode, verdict, receipt } = facts;
  const p = receipt.predicate;
  const digest = receipt.subject[0]?.digest.sha256;
  const lines = [
    `# Veyltrace report: run ${runId}`,
    "",
    `- Case: \`${caseId}\``,
    `- Dataset: ${dataset}`,
    `- Run: \`${runId}\``,
    `- Verdict: ${verdict.status}`,
    `- Confidence: ${verdict.confidence.level} (set size ${String(verdict.confidence.set_size)})`,
    `- AI mode: ${aiMode}`,
    `- Verdict hash: \`${p.verdict_hash}\``,
    `- Card hash: \`${p.card_hash}\``,
    ...(digest === undefined ? [] : [`- verdict.json SHA-256: \`${digest}\``]),
    `- Agent-trace head: ${p.agent_trace_head === null ? "none (no agent trace)" : `\`${p.agent_trace_head}\``}`,
    "",
    "The values above are read from the run's verdict.json and receipt.json. The incident card below",
    "is the run's card.md, unchanged.",
    "",
    "---",
  ];
  return `${lines.join("\n")}\n\n${cardMd.endsWith("\n") ? cardMd : `${cardMd}\n`}`;
}

/** True where the print dialog can save a PDF: a browser or the desktop app, not the phone apps. */
export function canPrint(): boolean {
  return canSaveFiles() && typeof window.print === "function";
}

/** The artifacts the Markdown report reads (the run view has most of them cached already). */
function reportQueries(runId: string) {
  return {
    verdict: { queryKey: ["verdict", runId], queryFn: () => api.verdict(runId), ...finished },
    receipt: { queryKey: ["receipt", runId], queryFn: () => api.receipt(runId), ...finished },
    card: markdownQuery(runId),
  } as const;
}

/**
 * The run page's "Export report" group: the Markdown report (download, or share or copy in the
 * phone apps) and, where there is a print dialog, the printable page for a PDF.
 */
export function ReportExport({ status }: { status: RunStatus }) {
  const runId = status.run_id;
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [error, setError] = useState<Error | null>(null);
  const saves = canSaveFiles();
  const shares = !saves && canShare();
  const q = reportQueries(runId);
  // Fetched with the page where files cannot be saved, so a tap shares or copies at once: the share
  // sheet and the clipboard want the tap's own user activation, which a slow fetch could outlast.
  const verdict = useQuery({ ...q.verdict, enabled: !saves });
  const receipt = useQuery({ ...q.receipt, enabled: !saves });
  const card = useQuery({ ...q.card, enabled: !saves });
  const openSheet = (outcome: SheetOutcome) => {
    const next = new URLSearchParams(params);
    next.set("report", "md");
    setParams(next, { state: { ...SHEET, outcome } });
  };
  const build = async (): Promise<string> => {
    // No retries for a tap: one that finds no server says so at once (as card.md, IncidentCard.tsx).
    const [v, r, md] = await Promise.all([
      verdict.data ?? client.query({ ...q.verdict, retry: false }),
      receipt.data ?? client.query({ ...q.receipt, retry: false }),
      card.data ?? client.query({ ...q.card, retry: false }),
    ]);
    const facts = { runId, caseId: status.case_id, dataset: status.dataset, aiMode: status.ai_mode };
    return reportMarkdown({ ...facts, verdict: v, receipt: r }, md);
  };
  const run = async () => {
    setError(null);
    let text: string;
    try {
      text = await build();
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
      return;
    }
    if (saves) {
      saveFile(reportName(runId), text, MARKDOWN);
    } else if (shares) {
      // Closing the share sheet is a choice, not a failure: nothing more happens then.
      if ((await shareText(reportName(runId), text, MARKDOWN)) === "failed") openSheet("share-failed");
    } else {
      openSheet((await copyText(text)) ? "copied" : "copy-failed");
    }
  };
  const label = saves ? "Markdown" : shares ? "Share report" : "Copy report";
  const action = saves ? "download the report" : shares ? "share the report" : "copy the report";
  return (
    <div className="report-export">
      <div role="group" aria-label="Export report" className="report-export-buttons">
        <span className="report-export-label" aria-hidden="true">
          Export report
        </span>
        <button
          type="button"
          className="btn btn-small"
          aria-label={saves ? "Download the report as Markdown" : undefined}
          onClick={() => {
            void run();
          }}
        >
          {label}
        </button>
        {canPrint() && (
          <Link
            to={`/runs/${runId}/report`}
            state={FROM_RUN}
            className="btn btn-small"
            aria-label="Open the report to save as PDF"
          >
            PDF
          </Link>
        )}
      </div>
      {error !== null && <Failure error={error} action={action} />}
      {params.get("report") === "md" && <ReportSheet status={status} build={build} />}
    </div>
  );
}

/** The Markdown report in a sheet with Copy and, where there is one, Share (`?report=md`). */
function ReportSheet({ status, build }: { status: RunStatus; build: () => Promise<string> }) {
  const location = useLocation();
  const close = useCloseSheet(["report"]);
  const runId = status.run_id;
  const text = useQuery({ queryKey: ["report-md", runId], queryFn: build, ...finished });
  const [said, setSaid] = useState<string | null>(null);
  const outcome = sheetOutcome(location.state);
  const shown = said ?? (outcome === null ? "" : OUTCOME_TEXT[outcome]);
  const md = text.data;
  const error = shownError(text);
  return (
    <Drawer label="Report" title={<>Report</>} onClose={close}>
      <p className="muted">This app cannot save files, so here is the report as Markdown.</p>
      <div className="actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={md === undefined}
          onClick={() => {
            if (md === undefined) return;
            void copyText(md).then((ok) => {
              setSaid(ok ? OUTCOME_TEXT.copied : "Could not copy. Select the text and copy it.");
            });
          }}
        >
          Copy
        </button>
        {canShare() && (
          <button
            type="button"
            className="btn"
            disabled={md === undefined}
            onClick={() => {
              if (md === undefined) return;
              void shareText(reportName(runId), md, MARKDOWN).then((result) => {
                if (result === "shared") setSaid("Shared.");
                if (result === "failed") setSaid(OUTCOME_TEXT["share-failed"]);
              });
            }}
          >
            Share…
          </button>
        )}
      </div>
      <p role="status" className="sheet-status">
        {shown}
      </p>
      {error !== null && <Failure error={error} />}
      {md === undefined && error === null && <Skeleton label="Loading the report…" lines={8} />}
      {md !== undefined && (
        <textarea className="markdown-text" readOnly value={md} rows={18} aria-label={reportName(runId)} />
      )}
    </Drawer>
  );
}

// ---------- the printable report page ----------

/** The verdict as the run page's banner words it (Verdict.tsx Headline names the root and its role). */
function VerdictPart({
  verdict,
  card,
  aiMode,
}: {
  verdict: Verdict;
  card: Card;
  aiMode: RunStatus["ai_mode"];
}) {
  const c = verdict.confidence;
  return (
    <section aria-labelledby="report-verdict" className="report-part">
      <h3 id="report-verdict">Verdict</h3>
      <p className="report-status">
        <span className="shape" aria-hidden="true">
          {STATUS_SHAPE[verdict.status]}
        </span>{" "}
        <strong>{verdict.status}</strong>
      </p>
      <Headline verdict={verdict} />
      <p className="report-card-title">{card.title}</p>
      <dl className="report-facts">
        <div>
          <dt>Confidence</dt>
          <dd>{c.level}</dd>
        </div>
        <div>
          <dt>Set size</dt>
          <dd>{c.set_size}</dd>
        </div>
        <div>
          <dt>Margin</dt>
          <dd>{num(c.margin)}</dd>
        </div>
        <div>
          <dt>AI mode</dt>
          <dd>
            <AiModeChip mode={aiMode} />
          </dd>
        </div>
      </dl>
    </section>
  );
}

function NextSteps({ card }: { card: Card }) {
  return (
    <section aria-labelledby="report-next" className="report-part">
      <h3 id="report-next">Next steps</h3>
      {card.next_steps.length === 0 ? (
        <p className="muted">No next steps.</p>
      ) : (
        <ol>
          {card.next_steps.map((n, i) => (
            <li key={i}>
              {n.text} <span className="muted">(playbook {n.playbook_id})</span>
            </li>
          ))}
        </ol>
      )}
      {card.asks.length > 0 && (
        <>
          <h4>Asks</h4>
          <ul>
            {card.asks.map((a) => (
              <li key={a.text}>{a.text}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Candidates({ verdict }: { verdict: Verdict }) {
  return (
    <section aria-labelledby="report-candidates" className="report-part">
      <h3 id="report-candidates">Candidates</h3>
      <p>
        Candidate set:{" "}
        {verdict.candidate_set.length === 0
          ? "empty"
          : verdict.candidate_set
              .map((m) => `${m.service} (V ${num(m.v)}, nonconformity ${num(m.nonconformity)})`)
              .join("; ")}
      </p>
      {verdict.ranked.length > 0 && (
        <table>
          <caption>Ranked candidates</caption>
          <thead>
            <tr>
              <th scope="col">Rank</th>
              <th scope="col">Service</th>
              <th scope="col">Origin</th>
              <th scope="col">Fused score</th>
              <th scope="col">V</th>
              <th scope="col">Fault class</th>
              <th scope="col">Indicator</th>
              <th scope="col">Trials passed</th>
            </tr>
          </thead>
          <tbody>
            {verdict.ranked.map((r) => (
              <tr key={`${String(r.rank)}-${r.service}-${r.component ?? ""}`}>
                <td className="num">{r.rank}</td>
                <th scope="row">{r.component === null ? r.service : `${r.service} / ${r.component}`}</th>
                <td>{r.origin}</td>
                <td className="num">{num(r.fused_score)}</td>
                <td className="num">{num(r.v)}</td>
                <td>{r.fault_class}</td>
                <td>{r.indicator}</td>
                <td>
                  {r.trials.filter((t) => t.result === "pass").length} of {r.trials.length}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function EvidenceSummary({ card }: { card: Card }) {
  return (
    <section aria-labelledby="report-evidence" className="report-part">
      <h3 id="report-evidence">Evidence summary</h3>
      {card.summary.length === 0 ? (
        <p className="muted">No summary sentences.</p>
      ) : (
        <ul>
          {card.summary.map((s, i) => (
            <li key={i}>
              {s.text}
              {s.cites.length > 0 && <span className="muted"> [{s.cites.join(", ")}]</span>}
            </li>
          ))}
        </ul>
      )}
      {card.evidence_table.length > 0 && (
        <table>
          <caption>Card evidence</caption>
          <thead>
            <tr>
              <th scope="col">Evidence</th>
              <th scope="col">Value</th>
              <th scope="col">Atom</th>
            </tr>
          </thead>
          <tbody>
            {card.evidence_table.map((row) => (
              <tr key={row.atom_id}>
                <th scope="row">{row.label}</th>
                <td className="num">
                  {row.value === null ? "n/a" : num(row.value)}
                  {row.unit === null ? "" : ` ${row.unit}`}
                </td>
                <td>
                  <code>{row.atom_id}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {card.why_not.length > 0 && (
        <>
          <h4>Why not the others</h4>
          <ul>
            {card.why_not.map((w) => (
              <li key={w.service}>
                <strong>{w.service}</strong>: {w.text}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function TimelineTable({ card }: { card: Card }) {
  return (
    <section aria-labelledby="report-timeline" className="report-part">
      <h3 id="report-timeline">Timeline</h3>
      {card.timeline.length === 0 ? (
        <p className="muted">No timeline events.</p>
      ) : (
        <table>
          <caption>Card timeline (UTC)</caption>
          <thead>
            <tr>
              <th scope="col">Time</th>
              <th scope="col">Event</th>
              <th scope="col">Atoms</th>
            </tr>
          </thead>
          <tbody>
            {card.timeline.map((e) => (
              <tr key={`${String(e.t_ns)}-${e.label}`}>
                <td>
                  <time dateTime={iso(e.t_ns)}>{iso(e.t_ns)}</time>
                </td>
                <td>{e.label}</td>
                <td>{e.cites.length === 0 ? "" : <code>{e.cites.join(", ")}</code>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function GraphTables({ runId, card }: { runId: string; card: Card }) {
  const graph = useQuery({ queryKey: ["graph", runId], queryFn: () => api.graph(runId), ...finished });
  const error = shownError(graph);
  const edges = graph.data?.edges.filter((e) => e.anomalous === true) ?? [];
  return (
    <section aria-labelledby="report-graph" className="report-part">
      <h3 id="report-graph">Propagation</h3>
      <p>Card path: {card.path.length === 0 ? <span className="muted">none</span> : card.path.join(" → ")}</p>
      {error !== null && <Failure error={error} action="load the graph" />}
      {graph.data === undefined && error === null && <Skeleton label="Loading the graph…" lines={3} />}
      {graph.data !== undefined && (
        <>
          <p className="muted">
            {graph.data.nodes.length} services and {graph.data.edges.length} calls in the graph; the anomalous
            calls are listed here, and the run page has the whole graph.
          </p>
          {edges.length === 0 ? (
            <p className="muted">No call is marked anomalous.</p>
          ) : (
            <table>
              <caption>Anomalous calls</caption>
              <thead>
                <tr>
                  <th scope="col">From</th>
                  <th scope="col">To</th>
                  <th scope="col">Calls in the incident</th>
                </tr>
              </thead>
              <tbody>
                {edges.map((e) => (
                  <tr key={`${e.src}->${e.dst}`}>
                    <td>{e.src}</td>
                    <td>{e.dst}</td>
                    <td className="num">{e.calls_incident ?? "n/a"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

function ReceiptPart({ runId }: { runId: string }) {
  const receipt = useQuery({ queryKey: ["receipt", runId], queryFn: () => api.receipt(runId), ...finished });
  const manifest = useQuery({
    queryKey: ["run-manifest", runId],
    queryFn: () => api.runManifest(runId),
    ...finished,
  });
  const error = shownError(receipt) ?? shownError(manifest);
  const p = receipt.data?.predicate;
  const m = manifest.data;
  const rows: [string, string | null | undefined][] = [
    ["Verdict hash", p?.verdict_hash],
    ["Card hash", p?.card_hash],
    ["verdict.json SHA-256", receipt.data?.subject[0]?.digest.sha256],
    ["Agent-trace head", p === undefined ? undefined : (p.agent_trace_head ?? "none (no agent trace)")],
    ["Code commit", m === undefined ? undefined : `${m.code.commit}${m.code.dirty ? " (dirty)" : ""}`],
    ["Config SHA-256", m?.config_sha256],
    ["uv.lock SHA-256", m?.uv_lock_sha256],
    ["Calibration SHA-256", m?.calibration_sha256],
  ];
  return (
    <section aria-labelledby="report-receipt" className="report-part report-receipt">
      <h3 id="report-receipt">Receipt</h3>
      {error !== null && <Failure error={error} action="load the receipt" />}
      {(receipt.data === undefined || m === undefined) && error === null ? (
        <Skeleton label="Loading the receipt…" lines={4} />
      ) : (
        <dl className="report-hashes">
          {rows.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>
                <code>{value ?? "n/a"}</code>
              </dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

/** True when the report was opened from its run page, so that page is the history entry before it. */
function cameFromRun(state: unknown): boolean {
  return typeof state === "object" && state !== null && "fromRun" in state && state.fromRun === true;
}

/** `/runs/:runId/report`: the run as one printable page, with "Save as PDF" where there is a print dialog. */
export function ReportPage() {
  const { runId = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  // An unfinished run's report fills in once it finishes: its status is polled as on the run page.
  const status = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.run(runId),
    refetchInterval: (q) => pollInterval(q.state.data, q.state.error),
  });
  const s = status.data;
  const done = s?.state === "done";
  const verdict = useQuery({
    queryKey: ["verdict", runId],
    queryFn: () => api.verdict(runId),
    enabled: done,
    ...finished,
  });
  const card = useQuery({
    queryKey: ["card", runId],
    queryFn: () => api.card(runId),
    enabled: done,
    ...finished,
  });
  const error = shownError(status) ?? shownError(verdict) ?? shownError(card);
  const v = verdict.data;
  const c = card.data;
  useDocumentTitle(`Report ${runId.slice(0, 8)}${v === undefined ? "" : ` · ${v.status}`}`);
  return (
    <article className="report" aria-labelledby="report-heading">
      <div className="report-actions">
        <Link
          to={`/runs/${runId}`}
          onClick={(e) => {
            // The report must not stay in the history behind the run: go back to the run's entry
            // when the run page opened it, else put the run in the report's place.
            e.preventDefault();
            if (cameFromRun(location.state)) void navigate(-1);
            else void navigate(`/runs/${runId}`, { replace: true });
          }}
        >
          ← Back to the run
        </Link>
        {canPrint() && (
          <button
            type="button"
            className="btn btn-primary"
            disabled={v === undefined || c === undefined}
            onClick={() => {
              window.print();
            }}
          >
            Save as PDF
          </button>
        )}
      </div>
      {canPrint() && (
        <p className="report-actions muted">
          Save as PDF opens the print dialog: choose “Save as PDF” (or “Microsoft Print to PDF”) as the
          printer.
        </p>
      )}
      <div className="report-head">
        {/* The page's only <h1>: the app header (with the brand heading) is hidden here. */}
        <h1 className="report-kicker">Veyltrace report</h1>
        <h2 id="report-heading">
          Run <code>{runId}</code>
        </h2>
        {s !== undefined && (
          <p className="muted">
            Case <code>{s.case_id}</code> of {s.dataset}
          </p>
        )}
      </div>
      {error !== null && <Failure error={error} />}
      {s !== undefined && !done && (
        <p className="notice notice-info">This run has not finished ({s.state}), so it has no report yet.</p>
      )}
      {done && (v === undefined || c === undefined) && error === null && (
        <Skeleton label="Loading the report…" lines={6} />
      )}
      {s !== undefined && v !== undefined && c !== undefined && (
        <>
          <VerdictPart verdict={v} card={c} aiMode={s.ai_mode} />
          <NextSteps card={c} />
          <Candidates verdict={v} />
          <EvidenceSummary card={c} />
          <TimelineTable card={c} />
          <GraphTables runId={runId} card={c} />
          <ReceiptPart runId={runId} />
          <p className="report-foot muted">
            Every value in this report is read from the run&apos;s artifacts (verdict.json, card.json, the
            graph, run_manifest.json and receipt.json); the console computed none of them.
          </p>
        </>
      )}
    </article>
  );
}
