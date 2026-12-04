// Verdict sections of the run view (docs/06 §5.2 a–c, §5.3): status banner, conformal candidate
// set, ranked table with trial badges and the trial drawer. Abstentions get the same prominence
// as CONFIRMED, and status and trial results are always text plus shape, never colour alone.
import { useSearchParams } from "react-router";

import type { ConfigLock, JsonValue } from "../../../contracts/generated/ts";
import type {
  Alert,
  RunStatus,
  Verdict,
  VerdictRanked,
  VerdictRankedTrials,
} from "../../../contracts/generated/ts/api";
import { HelpLink } from "./Help";
import { TRIAL_TEXT, trialResultText } from "./trials";
import { AiModeChip, AtomLink, Drawer, Field, SHEET, STATUS_SHAPE, Skeleton, useCloseSheet } from "./ui";

type TrialId = VerdictRankedTrials["id"];

/** A trial result's shape; the word is always next to it. */
export const BADGE: Record<VerdictRankedTrials["result"], string> = { pass: "●", fail: "✖", untestable: "○" };
const MISSED: Record<string, string> = { fail: "failed", untestable: "untestable", absent: "not run" };
const TRIALS: TrialId[] = ["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9", "T10"];

/** "checkout (cpu)" when the fault class and the indicator are the same word, else "checkout (cpu, latency)". */
export function rootName(root: NonNullable<Verdict["root"]>): string {
  const what =
    root.fault_class === root.indicator ? root.fault_class : `${root.fault_class}, ${root.indicator}`;
  return `${root.service} (${what})`;
}

/**
 * The verdict in words, as the banner says it: a headline and, for an INCONCLUSIVE run with a
 * leading candidate, a second line. Plain text so the report export says the same (Report.tsx).
 */
export function headlineText(verdict: Verdict): { headline: string; lede: string | null } {
  const root = verdict.root;
  const named = root === null ? "" : rootName(root);
  switch (verdict.status) {
    case "CONFIRMED":
      return { headline: `Root cause: ${named}`, lede: null };
    case "LIKELY":
      return { headline: `Likely root cause, not confirmed: ${named}`, lede: null };
    case "INCONCLUSIVE":
      return {
        headline: "No single root cause established",
        lede: root === null ? null : `${root.service}: leading candidate, not confirmed`,
      };
    case "NO_FAULT":
      return { headline: "No fault detected; the candidate set is empty", lede: null };
  }
}

export function Headline({ verdict }: { verdict: Verdict }) {
  const { headline, lede } = headlineText(verdict);
  return (
    <>
      <p className="headline">{headline}</p>
      {lede !== null && <p className="lede">{lede}</p>}
    </>
  );
}

/** The candidate set's caveat when no calibration exists for the run (verdict.calibration.family). */
export const UNCALIBRATED_TEXT = "Uncalibrated: set = top candidate only; no coverage guarantee";
/** What a calibrated split-conformal set promises, after its α and q̂. */
export const CONFORMAL_GUARANTEE =
  "contains the true root in ≥ 1 − α of cases like the calibration cases (marginal guarantee)";

/** A verdict field as the run page prints it (ui.tsx Field): null is +∞. */
function fieldText(value: number | null): string {
  return value === null ? "∞" : String(value);
}

/** The candidate set's calibration caveat as plain text, worded as CandidateSet shows it. */
export function calibrationText(verdict: Verdict): string {
  if (verdict.calibration.family === "uncalibrated") return UNCALIBRATED_TEXT;
  const c = verdict.confidence;
  return `Split-conformal set at α = ${fieldText(c.alpha)} (q̂ = ${fieldText(c.q_hat)}): ${CONFORMAL_GUARANTEE}`;
}

function trialIds(value: JsonValue | undefined): TrialId[] {
  return Array.isArray(value) ? TRIALS.filter((t) => value.includes(t)) : [];
}

/**
 * The trials that count as mandatory for `row` under the run's locked config (09 §3.9 `mand_ok`):
 * causentra.mandatory, plus T10 for a proposal-origin candidate, less causentra.trials.disabled.
 * Read from config.lock.json for display only; the verdict itself was decided by Causentra.
 */
export function mandatoryTrials(lock: ConfigLock, row: VerdictRanked): TrialId[] {
  const section = lock.sections.causentra ?? {};
  const trials = section.trials;
  const disabled =
    typeof trials === "object" && trials !== null && !Array.isArray(trials) ? trialIds(trials.disabled) : [];
  const listed = trialIds(section.mandatory);
  const withT10 = row.origin === "proposal" && !listed.includes("T10") ? [...listed, "T10" as const] : listed;
  return withT10.filter((t) => !disabled.includes(t));
}

function TrialsLine({ top, lock }: { top: VerdictRanked; lock: ConfigLock | undefined }) {
  if (lock === undefined) {
    const passed = top.trials.filter((t) => t.result === "pass").length;
    return (
      <>
        {passed} of {top.trials.length} trials passed for {top.service} (all trials run; the run's locked
        config, which says which are mandatory, did not load)
      </>
    );
  }
  const mandatory = mandatoryTrials(lock, top);
  const passed = top.trials.filter((t) => mandatory.includes(t.id) && t.result === "pass").length;
  // Name the ones that did not pass: listing every mandatory id reads as if all of them passed.
  const missed = mandatory.filter((id) => top.trials.find((t) => t.id === id)?.result !== "pass");
  const detail =
    missed.length === 0
      ? `all of ${mandatory.join(", ")}`
      : missed
          .map(
            (id) => `${id} ${MISSED[top.trials.find((t) => t.id === id)?.result ?? "absent"] ?? "not run"}`,
          )
          .join(", ");
  return (
    <>
      {passed} of {mandatory.length} mandatory trials passed for {top.service} ({detail})
    </>
  );
}

export function StatusBanner(props: {
  verdict: Verdict;
  alert: Alert;
  aiMode: RunStatus["ai_mode"];
  lock: ConfigLock | undefined;
  /** The run's config.lock.json could not be read; until then it is loading, not missing. */
  lockFailed: boolean;
}) {
  const { verdict, alert, aiMode, lock, lockFailed } = props;
  const c = verdict.confidence;
  const root = verdict.root;
  // The root's own row; never a stand-in under NO_FAULT or a leaderless INCONCLUSIVE (06 §5.3 rule 1).
  const top =
    root === null
      ? undefined
      : verdict.ranked.find((r) => r.service === root.service && r.component === root.component);
  return (
    <section aria-label="Verdict" className={`banner status-${verdict.status}`}>
      <div className="banner-top">
        <span className="status-mark" aria-hidden="true">
          {STATUS_SHAPE[verdict.status]}
        </span>
        <div>
          <div className="title-row">
            <h3>{verdict.status}</h3>
            <HelpLink topic="verdict" />
          </div>
          <Headline verdict={verdict} />
        </div>
      </div>
      <dl className="facts">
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
          <dd>
            <Field name="margin" value={c.margin} />
          </dd>
        </div>
        <div>
          <dt>AI mode</dt>
          <dd>
            <AiModeChip mode={aiMode} />
          </dd>
        </div>
        <div>
          <dt>Alert protocol</dt>
          <dd>
            {alert.protocol}
            {alert.clamped ? " · windows clamped to the data span" : ""}
          </dd>
        </div>
      </dl>
      {top !== undefined &&
        (lock === undefined && !lockFailed ? (
          <Skeleton label="Counting the mandatory trials…" lines={1} className="trials-line" />
        ) : (
          <p className="trials-line">
            <TrialsLine top={top} lock={lock} />
          </p>
        ))}
      {verdict.asks.length > 0 && (
        <div className="asks">
          <h4>Asks</h4>
          <ul>
            {verdict.asks.map((a) => (
              <li key={`${a.kind}-${a.target}`}>
                {a.kind} {a.target}: {a.why}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export function CandidateSet({ verdict }: { verdict: Verdict }) {
  const c = verdict.confidence;
  return (
    <section aria-label="Candidate set" className="card">
      <div className="card-head">
        <h3>Candidate set</h3>
        <span className="muted">
          {verdict.candidate_set.length} {verdict.candidate_set.length === 1 ? "member" : "members"}
        </span>
      </div>
      {verdict.calibration.family === "uncalibrated" ? (
        <p className="muted">{UNCALIBRATED_TEXT}</p>
      ) : (
        <p className="muted">
          Split-conformal set at α = <Field name="alpha" value={c.alpha} /> (q̂ ={" "}
          <Field name="q_hat" value={c.q_hat} />
          ): {CONFORMAL_GUARANTEE}
        </p>
      )}
      {verdict.candidate_set.length === 0 ? (
        <p className="empty">empty</p>
      ) : (
        <ul className="chips set-chips">
          {verdict.candidate_set.map((m) => (
            <li key={`${m.service}/${m.component ?? ""}`}>
              {m.service}
              {m.component === null ? "" : `/${m.component}`} · V <Field name="v" value={m.v} /> ·
              nonconformity <Field name="nonconformity" value={m.nonconformity} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** `service` or `service/component`: the table and drawer name a candidate the same way. */
function candidateName(r: VerdictRanked): string {
  return r.component === null ? r.service : `${r.service}/${r.component}`;
}

export function RankedTable({ verdict }: { verdict: Verdict }) {
  const [params, setParams] = useSearchParams();
  const openTrial = params.get("trial");
  const openRank = params.get("rank");
  // Keyed by rank, which is unique per row; a service can appear on more than one row. The sheet is
  // a pushed history entry, so the Back button closes it.
  const open = (rank: number, id: TrialId) => {
    const next = new URLSearchParams(params);
    next.set("trial", id);
    next.set("rank", String(rank));
    next.delete("atom");
    setParams(next, { state: SHEET });
  };
  const root = verdict.root;
  return (
    <section aria-label="Ranking" className="card">
      <div className="card-head">
        <h3>Ranked candidates</h3>
        <span className="muted">{verdict.ranked.length} in the decision pool</span>
      </div>
      <p className="legend">
        <span>
          <span aria-hidden="true">●</span> pass
        </span>
        <span>
          <span aria-hidden="true">✖</span> fail
        </span>
        <span>
          <span aria-hidden="true">○</span> untestable
        </span>
        <span>A badge opens the trial&apos;s reason and atoms.</span>
      </p>
      <div className="table-wrap">
        <table className="stack-table">
          <caption className="visually-hidden">Ranked candidates</caption>
          <thead>
            <tr>
              <th scope="col">Rank</th>
              <th scope="col">Candidate</th>
              <th scope="col">Origin</th>
              <th scope="col">Fused score</th>
              <th scope="col">V</th>
              <th scope="col">Fault class</th>
              <th scope="col">Indicator</th>
              <th scope="col">Trials</th>
            </tr>
          </thead>
          <tbody>
            {verdict.ranked.map((r) => (
              <tr
                key={r.rank}
                className={
                  root !== null && r.service === root.service && r.component === root.component
                    ? "is-top"
                    : undefined
                }
              >
                <td className="num lead">{r.rank}</td>
                <th scope="row">{candidateName(r)}</th>
                <td data-label="Origin">{r.origin}</td>
                <td className="num" data-label="Fused score">
                  <Field name="fused_score" value={r.fused_score} />
                </td>
                <td className="num" data-label="V">
                  <Field name="v" value={r.v} />
                </td>
                <td data-label="Fault class">{r.fault_class}</td>
                <td data-label="Indicator">{r.indicator}</td>
                <td data-label="Trials" className="wide">
                  <div className="badges">
                    {r.trials.map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        className={`badge ${t.result}`}
                        aria-pressed={openTrial === t.id && openRank === String(r.rank)}
                        onClick={() => {
                          open(r.rank, t.id);
                        }}
                      >
                        <span className="shape" aria-hidden="true">
                          {BADGE[t.result]}
                        </span>{" "}
                        {t.id} <span className="result">{t.result}</span>
                      </button>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The trial drawer: the selected badge's result, reason and atoms (from `?trial=&rank=`). */
export function TrialPanel({ verdict }: { verdict: Verdict }) {
  const [params] = useSearchParams();
  const close = useCloseSheet(["trial", "rank"]);
  const id = TRIALS.find((t) => t === params.get("trial"));
  const row = verdict.ranked.find((r) => String(r.rank) === params.get("rank"));
  const trial = row?.trials.find((t) => t.id === id);
  if (row === undefined || trial === undefined) return null;
  const name = candidateName(row);
  return (
    <Drawer
      label={`Trial ${trial.id} of ${name}`}
      title={
        <>
          Trial {trial.id} of {name}
        </>
      }
      onClose={close}
    >
      <div
        className={`notice notice-${trial.result === "pass" ? "ok" : trial.result === "fail" ? "bad" : "info"}`}
      >
        <span className="shape" aria-hidden="true">
          {BADGE[trial.result]}
        </span>
        <p>{trialResultText(trial.result, trial.reason)}</p>
      </div>
      <p className="muted">{TRIAL_TEXT[trial.id]}</p>
      <h4>Atoms</h4>
      {trial.atoms.length === 0 ? (
        <p className="muted">No atoms.</p>
      ) : (
        <ul>
          {trial.atoms.map((a) => (
            <li key={a}>
              <AtomLink id={a} />
            </li>
          ))}
        </ul>
      )}
    </Drawer>
  );
}

/** One-line definitions of the verdict fields that numbers link to (06 §5.3 rule 2; 03 §10). */
export function Glossary() {
  const defs: [string, string][] = [
    ["v", "V: the verified score of a candidate after its trials (verdict.ranked[].v)."],
    ["nonconformity", "Nonconformity: the candidate's conformal score; set members have it ≤ q̂."],
    ["fused_score", "Fused score: Causatrix's rank-fusion score from the slate, before trials."],
    ["margin", "Margin: (V_top − V_runner-up) / V_top."],
    ["alpha", "α: the miscoverage level of the conformal set."],
    ["q_hat", "q̂: the conformal threshold from calibration; null means +∞."],
    ...TRIALS.map((t): [string, string] => [t, `${t}. ${TRIAL_TEXT[t] ?? ""}`]),
  ];
  return (
    <section aria-label="Verdict fields" className="card glossary">
      <h3>Verdict fields</h3>
      <ul>
        {defs.map(([name, text]) => (
          // Focusable from a field link (ui.tsx Field), which moves the focus here.
          <li key={name} id={`def-${name}`} tabIndex={-1}>
            {text}
          </li>
        ))}
      </ul>
    </section>
  );
}
