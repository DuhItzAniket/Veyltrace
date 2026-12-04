// Run view section i (docs/06 §5.2 i): the receipt's hashes, the run manifest's code, config and AI
// hashes (model, GGUF, prompt, schema, cassette), the agent trace's hash-chain status as the gateway
// checked it, and a Replay button: POST /runs/{id}/replay, then GET it every 2 s until it ends,
// showing the exit code, its meaning and, on a mismatch, the first divergent artifact, each hash
// that did not reproduce and which card fields changed (narrative or deterministic).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { ReplayHash, ReplayReport, RunManifest, RunStatus } from "../../../contracts/generated/ts/api";
import { ApiError, api } from "../api";
import { HelpLink } from "./Help";
import { useGatewayAway } from "./away";
import { Chip, Failure, HashText, RefreshFailure, type Tone, refreshError, shownError } from "./ui";

const REPLAY_POLL_MS = 2000; // replay status refresh while queued or running (as run status, 06 §5.1)

/** What each replay exit code means (02 §6.10; veyltrace_core.errors.ReplayExit). */
export const REPLAY_MEANING: Record<string, string> = {
  ok: "Reproduced: verdict, card and agent trace hashes match the receipt.",
  error: "The replay could not run to the end.",
  hash_mismatch: "The verdict hash or the agent-trace head differs from the receipt.",
  inputs_changed: "Stored inputs are missing or changed since the run.",
  config: "The locked config is invalid.",
  env_drift: "Python, library versions or uv.lock differ from the run's.",
  narrative_mismatch: "Only the card narrative differs; the verdict reproduced.",
};

const REPLAY_TONE: Record<string, [Tone, string]> = {
  ok: ["ok", "✔"],
  narrative_mismatch: ["warn", "!"],
  env_drift: ["warn", "!"],
};

const REPLAY_HASHES = [
  ["verdict_hash", "Verdict hash"],
  ["card_hash", "Card hash"],
  ["agent_trace_head", "Agent-trace head"],
] as const;

/** The replay hashes whose recomputed value differs from the receipt's (06 §3.2 replay row). */
export function changedHashes(report: ReplayReport): { label: string; hash: ReplayHash }[] {
  return REPLAY_HASHES.flatMap(([key, label]) => {
    const hash = report[key];
    return hash !== null && hash.actual !== null && hash.expected !== hash.actual ? [{ label, hash }] : [];
  });
}

export function replayPoll(report: ReplayReport | undefined): number | false {
  return report?.state === "queued" || report?.state === "running" ? REPLAY_POLL_MS : false;
}

function ReplayResult({ report }: { report: ReplayReport }) {
  if (report.state === "queued" || report.state === "running")
    return <p role="status">Replay {report.state}…</p>;
  if (report.state === "failed")
    return (
      <p role="status" className="notice notice-bad">
        Replay failed to run{report.error === null ? "" : `: ${report.error}`}
      </p>
    );
  const meaning = report.meaning ?? "unknown";
  const [tone, shape] = REPLAY_TONE[meaning] ?? ["bad", "✖"];
  const checks = report.checks;
  const drift = report.env_drift;
  const changed = changedHashes(report);
  const diff = report.card_diff;
  return (
    <div role="status" className="replay-result">
      <p>
        <Chip tone={tone} shape={shape}>
          exit {report.exit_code === null ? "?" : String(report.exit_code)} · {meaning}
        </Chip>{" "}
        {REPLAY_MEANING[meaning] ?? ""}
      </p>
      {report.first_divergence != null && (
        <p>
          First divergent artifact: <code>{report.first_divergence}</code>
        </p>
      )}
      {drift.length > 0 && <p>Environment drift: {drift.join("; ")}</p>}
      {changed.length > 0 && (
        <dl className="rows hashes">
          {changed.map(({ label, hash }) => (
            <div key={label}>
              <dt>{label} (receipt, replay)</dt>
              <dd>
                <HashText value={hash.expected} /> → <HashText value={hash.actual} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {diff !== null && (
        <p>
          Card fields that changed: {diff.narrative.length > 0 && <>narrative {diff.narrative.join(", ")}</>}
          {diff.narrative.length > 0 && diff.deterministic.length > 0 && "; "}
          {diff.deterministic.length > 0 && <>deterministic {diff.deterministic.join(", ")}</>}
          {diff.narrative.length === 0 && diff.deterministic.length === 0 && "none"}
        </p>
      )}
      {checks.length > 0 && (
        <details>
          <summary>
            {checks.filter((c) => c.ok).length} of {checks.length} checks passed
          </summary>
          <ul className="plain checks">
            {checks.map((c, i) => (
              <li key={`${c.id}-${String(i)}`}>
                <span className="shape" aria-hidden="true">
                  {c.ok ? "✔" : "✖"}
                </span>{" "}
                <code>{c.id}</code> {c.ok ? "passed" : "failed"}
                {c.detail === "" ? "" : `: ${c.detail}`}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function ChainStatus({ runId, aiMode }: { runId: string; aiMode: RunStatus["ai_mode"] }) {
  const trace = useQuery({
    queryKey: ["agent-trace", runId],
    queryFn: () => api.agentTrace(runId),
    enabled: aiMode !== "off",
    retry: false,
    staleTime: Infinity,
  });
  if (aiMode === "off") return <span className="muted">AI off: no agent trace</span>;
  if (trace.error instanceof ApiError && trace.error.status === 404)
    return <span className="muted">no agent trace in this run</span>;
  const error = shownError(trace);
  if (error !== null) return <Failure error={error} />;
  if (trace.data === undefined) return <Pending label="checking the chain" />;
  const n = trace.data.lines.length;
  return trace.data.chain_ok ? (
    <Chip tone="ok" shape="✔">
      chain intact, {n} lines
    </Chip>
  ) : (
    <Chip tone="bad" shape="✖">
      chain broken, {n} lines
    </Chip>
  );
}

/** A value still loading: a grey bar the width of a short hash, never "none" before the answer. */
function Pending({ label }: { label: string }) {
  const away = useGatewayAway();
  if (away) return <span className="muted">waiting for the server</span>;
  return (
    <span className="skeleton-inline">
      <span className="visually-hidden">{label}…</span>
    </span>
  );
}

export function ReceiptPanel(props: {
  runId: string;
  manifest: RunManifest | undefined;
  aiMode: RunStatus["ai_mode"];
  /** The run manifest could not be read; until then its values are loading, not missing. */
  manifestFailed: boolean;
}) {
  const { runId, manifest, aiMode, manifestFailed } = props;
  const client = useQueryClient();
  const receipt = useQuery({
    queryKey: ["receipt", runId],
    queryFn: () => api.receipt(runId),
    staleTime: Infinity,
  });
  // Asked on every run page, so a replay that another client or an earlier visit started since the
  // gateway's start shows here. The API has no way to know beforehand: replays live in the gateway's
  // memory, and neither the run status nor the receipt says whether one was requested. So a run that
  // was never replayed answers 404 `replay_not_found`, which is "no replay yet" here (`none`), and the
  // browser logs that 404 in its console by itself; no script can hide it (v1.0 W-19).
  const replay = useQuery({
    queryKey: ["replay", runId],
    queryFn: () => api.replay(runId),
    retry: false,
    refetchInterval: (q) => replayPoll(q.state.data),
  });
  const start = useMutation({
    mutationFn: () => api.startReplay(runId),
    onSuccess: (report) => {
      client.setQueryData(["replay", runId], report);
    },
  });
  const report = replay.data;
  const busy = start.isPending || report?.state === "queued" || report?.state === "running";
  const none = replay.error instanceof ApiError && replay.error.status === 404;
  const replayError = none ? null : shownError(replay);
  // Polled every 2 s while the replay runs: a poll the gateway refused says so over the last report.
  const replayStale = none ? null : refreshError(replay);
  const receiptError = shownError(receipt);
  const p = receipt.data?.predicate;
  const ai = manifest?.ai;
  // Loading, not absent: "none" is said only once the artifact has answered.
  const receiptWait = receipt.data === undefined && receiptError === null;
  const manifestWait = manifest === undefined && !manifestFailed;
  const fromReceipt = (value: string | null | undefined, label: string) =>
    receiptWait ? <Pending label={`loading the ${label}`} /> : <HashText value={value} />;
  const fromManifest = (value: string | null | undefined, label: string) =>
    manifestWait ? <Pending label={`loading the ${label}`} /> : <HashText value={value} />;
  return (
    <section aria-label="Receipt and replay" className="card">
      <div className="card-head">
        <div className="title-row">
          <h3>Receipt and replay</h3>
          <HelpLink topic="receipt" />
        </div>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => {
            start.mutate();
          }}
        >
          {busy ? "Replaying…" : "Replay"}
        </button>
      </div>
      <div aria-live="polite">
        {start.error !== null && <Failure error={start.error} action="start the replay" />}
        {report !== undefined && <ReplayResult report={report} />}
        {report === undefined && none && !start.isPending && (
          <p className="muted">Not replayed since the gateway started.</p>
        )}
        {replayError !== null && <Failure error={replayError} />}
        {replayStale !== null && <RefreshFailure error={replayStale} />}
      </div>
      {receiptError !== null && <Failure error={receiptError} />}
      <dl className="rows hashes">
        <dt>Verdict hash</dt>
        <dd>{fromReceipt(p?.verdict_hash, "verdict hash")}</dd>
        <dt>Card hash</dt>
        <dd>{fromReceipt(p?.card_hash, "card hash")}</dd>
        <dt>verdict.json SHA-256</dt>
        <dd>{fromReceipt(receipt.data?.subject[0]?.digest.sha256, "verdict.json SHA-256")}</dd>
        <dt>Agent-trace head</dt>
        <dd>{fromReceipt(p?.agent_trace_head, "agent-trace head")}</dd>
        <dt>Agent-trace chain</dt>
        <dd>
          <ChainStatus runId={runId} aiMode={aiMode} />
        </dd>
        <dt>Code</dt>
        <dd>
          {manifest === undefined ? (
            manifestWait ? (
              <Pending label="loading the code commit" />
            ) : (
              <span className="muted">the run manifest could not be read</span>
            )
          ) : (
            <>
              <HashText value={manifest.code.commit} />
              {manifest.code.dirty ? " (dirty)" : ""}
            </>
          )}
        </dd>
        <dt>Config SHA-256</dt>
        <dd>{fromManifest(manifest?.config_sha256, "config SHA-256")}</dd>
        <dt>uv.lock SHA-256</dt>
        <dd>{fromManifest(manifest?.uv_lock_sha256, "uv.lock SHA-256")}</dd>
        <dt>Calibration SHA-256</dt>
        <dd>{fromManifest(manifest?.calibration_sha256, "calibration SHA-256")}</dd>
        <dt>Model</dt>
        <dd>
          {manifestWait ? (
            <Pending label="loading the model" />
          ) : (
            (ai?.model ?? <span className="muted">none</span>)
          )}
        </dd>
        <dt>GGUF SHA-256</dt>
        <dd>{fromManifest(ai?.gguf_sha256, "GGUF SHA-256")}</dd>
        <dt>Prompt SHA-256</dt>
        <dd>{fromManifest(ai?.prompt_sha256, "prompt SHA-256")}</dd>
        <dt>Schema SHA-256</dt>
        <dd>{fromManifest(ai?.schema_sha256, "schema SHA-256")}</dd>
        <dt>Cassette SHA-256</dt>
        <dd>{fromManifest(ai?.cassette_sha256, "cassette SHA-256")}</dd>
      </dl>
      {manifest !== undefined && (
        <details>
          <summary>Pipeline steps ({manifest.steps.length})</summary>
          <ul className="chips steps-status">
            {manifest.steps.map((s) => (
              <li key={s.name}>
                <Chip
                  tone={
                    s.status === "ok"
                      ? "ok"
                      : s.status === "failed"
                        ? "bad"
                        : s.status === "degraded"
                          ? "warn"
                          : "off"
                  }
                  shape={
                    s.status === "ok"
                      ? "✔"
                      : s.status === "failed"
                        ? "✖"
                        : s.status === "degraded"
                          ? "!"
                          : "–"
                  }
                >
                  {s.name} {s.status}
                </Chip>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
