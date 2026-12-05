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
// Both carry the run page's caveats in the run page's words (Verdict.tsx, Proposals.tsx, trials.ts):
// the verdict in words, the candidate set's calibration ("Uncalibrated: … no coverage guarantee"),
// every trial that did not pass with its result (fail or untestable) and reason, and, for an AI run,
// each proposal with the verdict's decision and its rationale labelled "not verified".
// Every value is an artifact value (verdict.json, card.json, receipt.json, run_manifest.json,
// graph, proposals.json, claim_check atoms); the console counts and lays out, and decides nothing
// (console AGENTS.md "Never").
import "./Report.css";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import type {
  Card,
  EvidenceRow,
  Proposals,
  Receipt,
  RunStatus,
  Verdict,
  VerdictRanked,
} from "../../../contracts/generated/ts/api";
import { ApiError, api } from "../api";
import { canSaveFiles, canShare, copyText, saveFile, shareText } from "../share";
import { useDocumentTitle } from "../title";
import { OUTCOME_TEXT, type SheetOutcome, markdownQuery, sheetOutcome } from "./IncidentCard";
import { pollInterval } from "./RunView";
import { iso } from "./timelineModel";
import { checkFor, claimKey, holdsText } from "./claims";
import { RATIONALE_LABEL, REPLAY_TEXT, SLATE_ALONE_TEXT, claimChecksQuery, decisionText } from "./Proposals";
import { trialResultText } from "./trials";
import { BADGE, Headline, calibrationText, headlineText } from "./Verdict";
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
  verdict: Verdict;
  receipt: Receipt;
  /** proposals.json; null when AI was off or the run has none. */
  proposals: Proposals | null;
  /** The run's claim_check atoms (empty when AI was off). */
  claimChecks: readonly EvidenceRow[];
}

/** The file name of a run's Markdown report. */
export function reportName(runId: string): string {
  return `report-${runId}.md`;
}

/** `service` or `service/component`, as the run page names a candidate. */
function memberName(m: { service: string; component: string | null }): string {
  return m.component === null ? m.service : `${m.service}/${m.component}`;
}

/** The candidate set as listed in verdict.json; an empty set says "empty" (06 §5.3 rule 1). */
export function candidateSetText(verdict: Verdict): string {
  return verdict.candidate_set.length === 0
    ? "empty"
    : verdict.candidate_set
        .map((m) => `${memberName(m)} (V ${num(m.v)}, nonconformity ${num(m.nonconformity)})`)
        .join("; ");
}

/** The verdict in the banner's words, on one line. */
function findingText(verdict: Verdict): string {
  const { headline, lede } = headlineText(verdict);
  return lede === null ? headline : `${headline}; ${lede}`;
}

/** Each trial of a ranked candidate that did not pass, with its result and reason (trials.ts). */
export function trialsNotPassed(row: VerdictRanked): string[] {
  return row.trials
    .filter((t) => t.result !== "pass")
    .map((t) => `${t.id} ${trialResultText(t.result, t.reason)}`);
}

function passedText(row: VerdictRanked): string {
  return `${String(row.trials.filter((t) => t.result === "pass").length)} of ${String(row.trials.length)} passed`;
}

function trialLines(verdict: Verdict): string[] {
  if (verdict.ranked.length === 0) return ["No ranked candidates."];
  return [
    "Each ranked candidate's trials as verdict.json records them: pass, fail or untestable.",
    "",
    ...verdict.ranked.map((r) => {
      const missed = trialsNotPassed(r);
      const rest = missed.length === 0 ? "" : `; not passed: ${missed.join("; ")}`;
      return `${String(r.rank)}. ${memberName(r)} (origin ${r.origin}): ${passedText(r)}${rest}`;
    }),
  ];
}

/** Relentra's status line, with the run page's note when it ended without a complete reply. */
function relentraText(p: Proposals): string {
  const n = `${String(p.proposals.length)} proposal${p.proposals.length === 1 ? "" : "s"}`;
  const head = `Relentra ${p.status} · ${p.mode} · ${n}.`;
  return p.status === "failed" || p.status === "budget_exhausted" ? `${head} ${SLATE_ALONE_TEXT}` : head;
}

function hypothesisText(prop: Proposals["proposals"][number]): string {
  const h = prop.hypothesis;
  const rank = prop.rank === null ? "" : ` · model rank ${String(prop.rank)}`;
  return `${memberName(h)} · ${h.fault_class}${rank}`;
}

/** Characters that start Markdown or HTML syntax in running text (CommonMark's escapable set). */
const MARKDOWN_SPECIAL = /[\\`*_{}[\]()#+\-.!|<>~&"']/g;

/**
 * `text` as one line of plain Markdown text: every syntax character escaped, so model text (a
 * rationale, a hypothesis) can never become a link, a remote image or HTML in a Markdown viewer
 * (#685 review). Line breaks become spaces: the text sits in one list item.
 */
export function markdownText(text: string): string {
  return text
    .replace(/\s+/g, " ")
    .trim()
    .replace(MARKDOWN_SPECIAL, (ch) => `\\${ch}`);
}

/**
 * `text` as a Markdown code span: a backtick fence longer than any run of backticks inside, with a
 * space of padding when the text starts or ends with a backtick (CommonMark §6.1), on one line.
 */
export function markdownCode(text: string): string {
  const line = text.replace(/\s+/g, " ").trim();
  const longest = Math.max(0, ...(line.match(/`+/g) ?? []).map((run) => run.length));
  const fence = "`".repeat(longest + 1);
  const pad = line.startsWith("`") || line.endsWith("`") ? " " : "";
  return `${fence}${pad}${line}${pad}${fence}`;
}

function proposalLines(facts: ReportFacts): string[] {
  const { aiMode, proposals: p, verdict, claimChecks } = facts;
  const lines: string[] = aiMode === "replay" ? [REPLAY_TEXT, ""] : [];
  if (p === null) return [...lines, "This run has no proposals.json."];
  lines.push(relentraText(p));
  if (p.proposals.length === 0) return [...lines, "", `The investigator proposed nothing (${p.status}).`];
  lines.push("");
  for (const prop of p.proposals) {
    const service = prop.hypothesis.service;
    lines.push(
      // Model text (ids, hypothesis, rationale, claim arguments) is escaped or fenced: it is not
      // verified, and must not turn into links, images or HTML where the report is viewed.
      `- ${markdownCode(prop.proposal_id)} ${markdownText(hypothesisText(prop))}: ${decisionText(verdict, prop.proposal_id).text}`,
      `  - ${RATIONALE_LABEL}: ${markdownText(prop.rationale)}`,
      ...prop.claims.map((claim) => {
        const word = holdsText(checkFor(claim, service, claimChecks)?.holds).word;
        const key = markdownCode(claimKey(claim.predicate, claim.args));
        return `  - Claim ${markdownCode(claim.claim_id)} ${key} on ${markdownText(service)}: ${word}`;
      }),
    );
  }
  return lines;
}

/** The Markdown report: a header of artifact values, then card.md exactly as the gateway sent it. */
export function reportMarkdown(facts: ReportFacts, cardMd: string): string {
  const { runId, caseId, dataset, aiMode, verdict, receipt } = facts;
  const p = receipt.predicate;
  const digest = receipt.subject[0]?.digest.sha256;
  const aiOn = aiMode !== "off";
  const lines = [
    `# Veyltrace report: run ${runId}`,
    "",
    `- Case: \`${caseId}\``,
    `- Dataset: ${dataset}`,
    `- Run: \`${runId}\``,
    `- Verdict: ${verdict.status}`,
    `- Finding: ${findingText(verdict)}`,
    `- Confidence: ${verdict.confidence.level} (set size ${String(verdict.confidence.set_size)})`,
    `- Candidate set: ${candidateSetText(verdict)}`,
    `- Calibration: ${calibrationText(verdict)}`,
    `- AI mode: ${aiMode}`,
    `- Verdict hash: \`${p.verdict_hash}\``,
    `- Card hash: \`${p.card_hash}\``,
    ...(digest === undefined ? [] : [`- verdict.json SHA-256: \`${digest}\``]),
    `- Agent-trace head: ${p.agent_trace_head === null ? "none (no agent trace)" : `\`${p.agent_trace_head}\``}`,
    "",
    "## Trials",
    "",
    ...trialLines(verdict),
    ...(aiOn ? ["", "## AI proposals", "", ...proposalLines(facts)] : []),
    "",
    aiOn
      ? "The values above are read from the run's verdict.json, receipt.json, proposals.json and claim_check"
      : "The values above are read from the run's verdict.json and receipt.json. The incident card below",
    aiOn
      ? "atoms. The incident card below is the run's card.md, unchanged."
      : "is the run's card.md, unchanged.",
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
    proposals: { queryKey: ["proposals", runId], queryFn: () => api.proposals(runId), ...finished },
    checks: claimChecksQuery(runId),
  } as const;
}

/** proposals.json, or null where the run has none (404, as the run page's Proposals panel reads it). */
async function proposalsOrNone(read: () => Proposals | Promise<Proposals>): Promise<Proposals | null> {
  try {
    return await read();
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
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
  const aiOn = status.ai_mode !== "off";
  const proposals = useQuery({ ...q.proposals, retry: false, enabled: !saves && aiOn });
  const checks = useQuery({ ...q.checks, enabled: !saves && aiOn });
  const openSheet = (outcome: SheetOutcome) => {
    const next = new URLSearchParams(params);
    next.set("report", "md");
    setParams(next, { state: { ...SHEET, outcome } });
  };
  const build = async (): Promise<string> => {
    // No retries for a tap: one that finds no server says so at once (as card.md, IncidentCard.tsx).
    const [v, r, md, p, atoms] = await Promise.all([
      verdict.data ?? client.query({ ...q.verdict, retry: false }),
      receipt.data ?? client.query({ ...q.receipt, retry: false }),
      card.data ?? client.query({ ...q.card, retry: false }),
      aiOn ? proposalsOrNone(() => proposals.data ?? client.query({ ...q.proposals, retry: false })) : null,
      aiOn ? (checks.data ?? client.query({ ...q.checks, retry: false })) : null,
    ]);
    const facts = { runId, caseId: status.case_id, dataset: status.dataset, aiMode: status.ai_mode };
    const ai = { proposals: p, claimChecks: atoms?.items ?? [] };
    return reportMarkdown({ ...facts, verdict: v, receipt: r, ...ai }, md);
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
      <p className="report-calibration">
        <strong>Calibration:</strong> {calibrationText(verdict)}
      </p>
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
      <p>Candidate set: {candidateSetText(verdict)}</p>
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
              <th scope="col">Trials not passed (fail or untestable)</th>
            </tr>
          </thead>
          <tbody>
            {verdict.ranked.map((r) => {
              const missed = r.trials.filter((t) => t.result !== "pass");
              return (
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
                  <td>
                    {missed.length === 0 ? (
                      "none"
                    ) : (
                      <ul className="plain">
                        {missed.map((t) => (
                          <li key={t.id}>
                            <span className="shape" aria-hidden="true">
                              {BADGE[t.result]}
                            </span>{" "}
                            {t.id} {trialResultText(t.result, t.reason)}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** An AI run's proposals: hypothesis, the verdict's decision, the rationale labelled "not verified"
 * and each claim with FaultLoom's check on the hypothesised service (as the run page's panel). */
function ProposalsPart({
  runId,
  verdict,
  aiMode,
}: {
  runId: string;
  verdict: Verdict;
  aiMode: RunStatus["ai_mode"];
}) {
  const q = reportQueries(runId);
  const proposals = useQuery({ ...q.proposals, retry: false });
  const checks = useQuery(q.checks);
  const absent = proposals.error instanceof ApiError && proposals.error.status === 404;
  const error = (absent ? null : shownError(proposals)) ?? shownError(checks);
  const p = proposals.data;
  const atoms = checks.data?.items ?? [];
  return (
    <section aria-labelledby="report-proposals" className="report-part">
      <h3 id="report-proposals">AI proposals</h3>
      {aiMode === "replay" && <p>{REPLAY_TEXT}</p>}
      {absent && <p className="muted">This run has no proposals.json.</p>}
      {error !== null && <Failure error={error} action="load the proposals" />}
      {!absent && error === null && (p === undefined || checks.data === undefined) && (
        <Skeleton label="Loading the proposals…" lines={3} />
      )}
      {p !== undefined && checks.data !== undefined && (
        <>
          <p>{relentraText(p)}</p>
          {p.proposals.length === 0 ? (
            <p className="muted">The investigator proposed nothing ({p.status}).</p>
          ) : (
            <ol>
              {p.proposals.map((prop) => {
                const service = prop.hypothesis.service;
                const d = decisionText(verdict, prop.proposal_id);
                return (
                  <li key={prop.proposal_id} aria-label={`Proposal ${prop.proposal_id}`}>
                    <p>
                      <code>{prop.proposal_id}</code> {hypothesisText(prop)}:{" "}
                      {d.shape !== undefined && (
                        <span className="shape" aria-hidden="true">
                          {d.shape}{" "}
                        </span>
                      )}
                      <strong>{d.text}</strong>
                    </p>
                    <figure className="rationale">
                      <figcaption>{RATIONALE_LABEL}</figcaption>
                      <blockquote>{prop.rationale}</blockquote>
                    </figure>
                    {prop.claims.length > 0 && (
                      <table>
                        <caption>Claims of {prop.proposal_id}</caption>
                        <thead>
                          <tr>
                            <th scope="col">Claim</th>
                            <th scope="col">Predicate (arguments)</th>
                            <th scope="col">On {service}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {prop.claims.map((claim) => {
                            const h = holdsText(checkFor(claim, service, atoms)?.holds);
                            return (
                              <tr key={claim.claim_id}>
                                <th scope="row">
                                  <code>{claim.claim_id}</code>
                                </th>
                                <td>
                                  <code>{claimKey(claim.predicate, claim.args)}</code>
                                </td>
                                <td>
                                  <span className="shape" aria-hidden="true">
                                    {h.shape}
                                  </span>{" "}
                                  {h.word}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}
                  </li>
                );
              })}
            </ol>
          )}
        </>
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
          {s.ai_mode !== "off" && <ProposalsPart runId={runId} verdict={v} aiMode={s.ai_mode} />}
          <EvidenceSummary card={c} />
          <TimelineTable card={c} />
          <GraphTables runId={runId} card={c} />
          <ReceiptPart runId={runId} />
          <p className="report-foot muted">
            Every value in this report is read from the run&apos;s artifacts (verdict.json, card.json, the
            graph, run_manifest.json and receipt.json
            {s.ai_mode === "off" ? "" : ", proposals.json and the claim_check atoms"}); the console computed
            none of them.
          </p>
        </>
      )}
    </article>
  );
}
