// The 14 pipeline sub-steps in order (veyltrace_core.steps; 03 §12 run_manifest.steps[].name), for
// the run progress indicator. Keyed by the generated union, so tsc fails if the vocabulary changes;
// the order is the pipeline's, checked against the step index the gateway reports.
import type { RunManifestStep } from "../../contracts/generated/ts/api";

export type StepName = RunManifestStep["name"];

const ORDER = {
  infralume: 0,
  alert: 1,
  signalyth: 2,
  anomara: 3,
  causync: 4,
  causalith: 5,
  faultloom: 6,
  causatrix: 7,
  relentra: 8,
  "faultloom.claim_pass": 9,
  causentra: 10,
  "causivra.card": 11,
  manifest: 12,
  "causivra.receipt": 13,
} satisfies Record<StepName, number>;

export const STEPS: readonly StepName[] = (Object.keys(ORDER) as StepName[]).sort(
  (a, b) => ORDER[a] - ORDER[b],
);

/** Short human labels for the progress list; the step name itself stays visible in code font. */
export const STEP_LABEL: Record<StepName, string> = {
  infralume: "Ingest",
  alert: "Alert",
  signalyth: "Signals",
  anomara: "Anomalies",
  causync: "Time alignment",
  causalith: "Dependency graph",
  faultloom: "Evidence",
  causatrix: "Ranking",
  relentra: "AI investigator",
  "faultloom.claim_pass": "Claim checks",
  causentra: "Verifier",
  "causivra.card": "Card",
  manifest: "Manifest",
  "causivra.receipt": "Receipt",
};
