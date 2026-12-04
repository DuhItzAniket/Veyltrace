// Run view sections d (claim matrix) and g (proposals), docs/06 §5.2. The matrix pivots claim_check
// atoms into predicate × candidate cells of `holds`, which makes the symmetric claim pass visible:
// every claim is checked on every claim-pass candidate, not only on the proposer's choice. The
// proposals panel shows each proposal, its claims with FaultLoom's result on the hypothesised
// service, and the verdict's decision; the rationale is the model's and is labelled unverified.
import { useQuery } from "@tanstack/react-query";

import type { EvidencePage, RunStatus, Verdict } from "../../../contracts/generated/ts/api";
import { ApiError, api } from "../api";
import { checkFor, claimKey, claimMatrix, holdsText } from "./claims";
import { AtomLink, AtomTextLink, Chip, Failure, Skeleton, shownError } from "./ui";

/** Why Relentra ended without a complete reply, by the agent-trace state that says so (08 §3.1,
 * §3.3). The last such state of the trace is shown next to a failed or budget-exhausted status. */
export const TRACE_REASONS: Record<string, string> = {
  provider_error: "the model could not be reached, or its runtime answered with an error",
  validation_failed: "the model's reply did not match the answer schema, also after the repair call",
  budget_context: "even the smallest prompt did not fit the model's context budget",
  budget_turns: "the turn budget ran out",
  budget_tokens: "the token budget ran out",
  budget_wall: "the time budget ran out",
};

/** The last agent-trace state that explains an unfinished run, if any. */
export function traceReason(lines: { type: string; state?: string | null }[]): string | undefined {
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const state = lines[i]?.state;
    if (lines[i]?.type === "state" && state != null && state in TRACE_REASONS) return state;
  }
  return undefined;
}

/** claim_check atoms; the gateway's largest page (api.page_limit_max). */
const CLAIM_LIMIT = 1000;

/** The run's claim_check atoms, as the claim matrix, the proposals and the report read them. */
export function claimChecksQuery(runId: string) {
  return {
    queryKey: ["claim-checks", runId],
    queryFn: () => api.evidence(runId, { origin: "claim_check", limit: CLAIM_LIMIT, offset: 0 }),
    staleTime: Infinity,
  } as const;
}

function useClaimChecks(runId: string) {
  return useQuery(claimChecksQuery(runId));
}

/** The label over a proposal's rationale: the model wrote it, and nothing checks it (06 §5.3). */
export const RATIONALE_LABEL = "Model rationale, not verified";
/** Said for a run in AI replay mode: the proposals came from the cassette. */
export const REPLAY_TEXT = "Replayed from cassette: the model was not called.";
/** Said when Relentra ended without a complete reply. */
export const SLATE_ALONE_TEXT = "The verdict rests on the statistical slate alone.";

/** What the verdict decided about a proposal (verdict.json proposals_accepted / _rejected). */
export function decisionText(
  verdict: Verdict,
  id: string,
): { tone: "ok" | "bad" | "off"; shape: string | undefined; text: string } {
  if (verdict.proposals_accepted.includes(id)) return { tone: "ok", shape: "✔", text: "accepted" };
  const rejected = verdict.proposals_rejected.find((p) => p.proposal_id === id);
  if (rejected !== undefined) return { tone: "bad", shape: "✖", text: `rejected: ${rejected.reason}` };
  return { tone: "off", shape: undefined, text: "not in the verdict" };
}

/** holds as shape plus word; `compact` uses yes / no / n/a (the matrix header asks "holds?"). */
function Holds({ holds, compact = false }: { holds: boolean | null | undefined; compact?: boolean }) {
  const h = holdsText(holds);
  const word = compact ? (holds === true ? "yes" : holds === false ? "no" : h.word) : h.word;
  return (
    <span className={`holds holds-${h.tone}`}>
      <span className="shape" aria-hidden="true">
        {h.shape}
      </span>{" "}
      {word}
    </span>
  );
}

function Truncated({ page }: { page: EvidencePage }) {
  if (page.total <= page.items.length) return null;
  return (
    <p className="muted">
      Showing the first {page.items.length} of {page.total} claim_check atoms.
    </p>
  );
}

export function ClaimMatrix({ runId, verdict }: { runId: string; verdict: Verdict }) {
  const checks = useClaimChecks(runId);
  const page = checks.data;
  const matrix =
    page === undefined
      ? undefined
      : claimMatrix(
          page.items,
          verdict.ranked.map((r) => r.service),
        );
  const checksError = shownError(checks);
  return (
    <section aria-label="Claim checks" className="card">
      <div className="card-head">
        <h3>Claim checks</h3>
        <p className="muted">predicate × candidate, from claim_check atoms</p>
      </div>
      {checksError !== null && <Failure error={checksError} />}
      {page === undefined && checksError === null && <Skeleton label="Loading the claim checks…" lines={3} />}
      {matrix?.rows.length === 0 && (
        <p className="empty">No claim_check atoms: no proposal was checked in this run.</p>
      )}
      {page !== undefined && matrix !== undefined && matrix.rows.length > 0 && (
        <>
          <Truncated page={page} />
          <div className="table-wrap">
            <table className="matrix">
              <caption className="visually-hidden">
                Claim checks: does each predicate hold for each candidate
              </caption>
              <thead>
                <tr>
                  <th scope="col">Holds? predicate (arguments)</th>
                  {matrix.columns.map((c) => (
                    <th key={c} scope="col">
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {matrix.rows.map((row) => (
                  <tr key={row}>
                    <th scope="row">
                      <code>{row}</code>
                    </th>
                    {matrix.columns.map((c) => {
                      const atom = matrix.cell(row, c);
                      return (
                        <td key={c}>
                          {atom === undefined ? (
                            <Holds holds={undefined} compact />
                          ) : (
                            <AtomTextLink
                              id={atom.atom_id}
                              label={`${row} on ${c}: ${holdsText(atom.holds).word} (atom ${atom.atom_id})`}
                            >
                              <Holds holds={atom.holds} compact />
                            </AtomTextLink>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function Decision({ verdict, id }: { verdict: Verdict; id: string }) {
  const d = decisionText(verdict, id);
  return d.shape === undefined ? (
    <Chip tone={d.tone}>{d.text}</Chip>
  ) : (
    <Chip tone={d.tone} shape={d.shape}>
      {d.text}
    </Chip>
  );
}

export function ProposalsPanel(props: { runId: string; verdict: Verdict; aiMode: RunStatus["ai_mode"] }) {
  const { runId, verdict, aiMode } = props;
  const on = aiMode !== "off";
  const proposals = useQuery({
    queryKey: ["proposals", runId],
    queryFn: () => api.proposals(runId),
    enabled: on,
    retry: false,
    staleTime: Infinity,
  });
  const checks = useClaimChecks(runId);
  const atoms = checks.data?.items ?? [];
  const p = proposals.data;
  const unfinished = p !== undefined && (p.status === "failed" || p.status === "budget_exhausted");
  const trace = useQuery({
    queryKey: ["agent-trace", runId],
    queryFn: () => api.agentTrace(runId),
    enabled: unfinished,
    retry: false,
    staleTime: Infinity,
  });
  const reason = trace.data === undefined ? undefined : traceReason(trace.data.lines);
  const absent = proposals.error instanceof ApiError && proposals.error.status === 404;
  const proposalsError = absent ? null : shownError(proposals);
  return (
    <section aria-label="Proposals" className="card">
      <div className="card-head">
        <h3>Proposals</h3>
        {p !== undefined && (
          <p className="muted">
            Relentra {p.status} · {p.mode} · {p.proposals.length} proposal
            {p.proposals.length === 1 ? "" : "s"}
          </p>
        )}
      </div>
      {!on && (
        <p className="empty">AI off: no proposals. Every candidate comes from the statistical slate.</p>
      )}
      {on && absent && <p className="empty">This run has no proposals.json.</p>}
      {on && proposalsError !== null && <Failure error={proposalsError} />}
      {on && p === undefined && !absent && proposalsError === null && (
        <Skeleton label="Loading the proposals…" lines={4} />
      )}
      {aiMode === "replay" && <p className="notice notice-info">{REPLAY_TEXT}</p>}
      {p !== undefined && (
        <>
          <dl className="rows">
            <dt>Model</dt>
            <dd>
              {p.model === null ? "none" : `${p.model.provider} · ${p.model.name}`}
              {p.model?.gguf_sha256 != null && (
                <>
                  {" "}
                  · GGUF <code className="hash-full">{p.model.gguf_sha256}</code>
                </>
              )}
            </dd>
            <dt>Budget used</dt>
            <dd>
              {p.budget_used.turns} {p.budget_used.turns === 1 ? "turn" : "turns"}, {p.budget_used.tokens_in}{" "}
              {p.budget_used.tokens_in === 1 ? "token" : "tokens"} in, {p.budget_used.tokens_out} out
            </dd>
          </dl>
          {unfinished && (
            <div role="status" className="notice notice-warn">
              <span className="shape" aria-hidden="true">
                ▲
              </span>
              <p>
                Relentra {p.status === "failed" ? "failed" : "ran out of budget"}
                {reason === undefined
                  ? "."
                  : `: ${TRACE_REASONS[reason] ?? reason} (agent trace: ${reason}).`}{" "}
                {SLATE_ALONE_TEXT}
              </p>
            </div>
          )}
          {p.proposals.length === 0 && (
            <p className="empty">The investigator proposed nothing ({p.status}).</p>
          )}
          <ol className="proposals">
            {p.proposals.map((prop) => {
              const h = prop.hypothesis;
              return (
                <li key={prop.proposal_id} className="proposal" aria-label={`Proposal ${prop.proposal_id}`}>
                  <div className="proposal-head">
                    <p>
                      <code>{prop.proposal_id}</code>{" "}
                      <strong>{h.component === null ? h.service : `${h.service}/${h.component}`}</strong> ·{" "}
                      {h.fault_class}
                      {prop.rank === null ? "" : ` · model rank ${String(prop.rank)}`}
                    </p>
                    <Decision verdict={verdict} id={prop.proposal_id} />
                  </div>
                  <figure className="rationale">
                    <figcaption>{RATIONALE_LABEL}</figcaption>
                    <blockquote>{prop.rationale}</blockquote>
                  </figure>
                  <p className="muted">
                    Requested trials:{" "}
                    {prop.requested_trials.length === 0 ? "none" : prop.requested_trials.join(", ")}
                  </p>
                  <div className="table-wrap">
                    <table>
                      <caption className="visually-hidden">Claims of {prop.proposal_id}</caption>
                      <thead>
                        <tr>
                          <th scope="col">Claim</th>
                          <th scope="col">Predicate (arguments)</th>
                          <th scope="col">Cites</th>
                          <th scope="col">On {h.service}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {prop.claims.map((claim) => {
                          const atom = checkFor(claim, h.service, atoms);
                          return (
                            <tr key={claim.claim_id}>
                              <th scope="row">
                                <code>{claim.claim_id}</code>
                              </th>
                              <td>
                                <code>{claimKey(claim.predicate, claim.args)}</code>
                              </td>
                              <td>
                                {claim.cites.length === 0
                                  ? "none"
                                  : claim.cites.map((id) => <AtomLink key={id} id={id} />)}
                              </td>
                              <td>
                                {atom === undefined ? (
                                  <Holds holds={undefined} />
                                ) : (
                                  <AtomTextLink
                                    id={atom.atom_id}
                                    label={`${claim.claim_id} on ${h.service}: ${holdsText(atom.holds).word}`}
                                  >
                                    <Holds holds={atom.holds} />
                                  </AtomTextLink>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </li>
              );
            })}
          </ol>
          {p.asks.length > 0 && (
            <>
              <h4 className="kicker">Asks from the investigator</h4>
              <ul className="plain">
                {p.asks.map((a) => (
                  <li key={`${a.kind}-${a.target}`}>
                    {a.kind} {a.target}: {a.why}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}
