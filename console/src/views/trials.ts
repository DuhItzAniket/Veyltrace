// Plain-language text for Causentra's trials T1–T10 and their reason codes (docs/engines/09 §3.2,
// the trial table). The drawer and the glossary show these, so a first-time reader can tell what
// a trial tested and why it failed or could not run; the raw code stays next to the text.

/** What each trial checks, in one line. */
export const TRIAL_TEXT: Record<string, string> = {
  T1: "Origin: the candidate has its own anomaly that its callees do not explain.",
  T2: "Precedence: its anomaly starts no later than those of the services that depend on it.",
  T3: "Propagation: the anomalous upstream services, up to the entry, are reachable from it.",
  T4: "Silence check: it is not judged healthy only because a service it calls went silent.",
  T5: "Latency accounting: its own time explains enough of the entry's latency increase.",
  T6: "Change alignment: a change on it (deploy, config) came shortly before the onset.",
  T7: "Peer contrast: the affected replica differs from its peers.",
  T8: "Intervention: its anomaly is not explained by its parents (a conditional-independence test).",
  T9: "Leave-one-source-out: it stays in the top candidates when any one telemetry source is dropped.",
  T10: "Claim checks: every claim the investigator made about it re-evaluates true on the data.",
};

/** What each reason code means; a code may carry `:<detail>` (a service, source or claim id). */
const REASON_TEXT: Record<string, string> = {
  no_internal_anomaly: "it has no internal anomaly strong enough",
  explained_by_callee: "a callee is as anomalous and started no later",
  no_internal_series: "there is no internal series or silence status to test",
  dependent_earlier: "a dependent service's anomaly started earlier",
  no_onset: "it has no onset to compare",
  entry_unreachable: "the anomalous entry is not reachable from it",
  path_not_anomalous: "too little of the path to the entry is anomalous",
  no_graph_edges: "the dependency graph has no edges to follow",
  no_anomalous_entry: "no entry service is anomalous",
  silent_callee: "a service it calls is silent",
  no_silence_status: "there is no silence status for it",
  share_below_min: "its own time explains too little of the latency increase",
  no_latency_increase: "there is no latency increase to account for",
  no_recent_change: "no change on it came shortly before the onset",
  no_events: "the case has no change events",
  peers_alike: "its replicas behave alike",
  explained_by_parents: "its parents explain its anomaly",
  intervention_unavailable: "the test could not run for it",
  drops_out_without: "it drops out of the top candidates without one source",
  claim_false: "a claim is false on the data",
  claim_invalid: "a claim is not valid",
  claim_unevaluable: "a claim could not be evaluated",
};

/** "fail: a dependent service's anomaly started earlier (dependent_earlier)". */
export function trialResultText(result: string, reason: string | null): string {
  if (reason === null) return result;
  const [code = "", detail] = reason.split(/:(.*)/s, 2);
  const text = REASON_TEXT[code];
  if (text === undefined) return `${result}: ${reason}`;
  return `${result}: ${text}${detail === undefined || detail === "" ? "" : ` (${detail})`} (${code})`;
}
