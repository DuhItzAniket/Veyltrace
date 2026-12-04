// AI provenance and missing telemetry of a run (docs/06 §5.3 rules 4 and 5): AI mode, provider,
// model and GGUF hash from run_manifest.ai, "replayed from cassette", which candidates came from
// proposals, rejected proposals with their reasons, and the case's sources map. Never shows
// case_manifest.t_alert_hint_ns (rule 7; the gateway also redacts it).
import type { CaseManifest, RunManifest, Sources, Verdict } from "../../../contracts/generated/ts/api";
import { AiModeChip, Chip, Skeleton } from "./ui";

// Keyed by the generated type, so tsc fails if the contract's source list changes.
const SOURCES = Object.keys({ metrics: 1, logs: 1, traces: 1, events: 1 } satisfies Record<
  keyof Sources,
  1
>) as (keyof Sources)[];

/** Sources present and missing, as words plus shapes (missing is dashed and says "missing"). */
export function SourceChips({ sources }: { sources: Sources }) {
  return (
    <ul className="chips" aria-label="Sources">
      {SOURCES.map((name) => (
        <li key={name}>
          {sources[name] ? (
            <Chip tone="present" shape="✔">
              {name}
            </Chip>
          ) : (
            <Chip tone="off" shape="✖">
              {name} missing
            </Chip>
          )}
        </li>
      ))}
    </ul>
  );
}

function Hash({ value }: { value: string | null }) {
  if (value === null) return <span className="muted">none</span>;
  return (
    <code title={value} className="hash">
      {value.slice(0, 12)}…
    </code>
  );
}

export function Provenance(props: {
  verdict: Verdict;
  manifest: RunManifest | undefined;
  caseManifest: CaseManifest | undefined;
  aiMode: RunManifest["ai"]["mode"];
  /** The run manifest or the case manifest could not be read; until then each is loading. */
  manifestFailed: boolean;
  caseManifestFailed: boolean;
}) {
  const { verdict, manifest, caseManifest, aiMode, manifestFailed, caseManifestFailed } = props;
  const ai = manifest?.ai;
  const proposed = verdict.ranked.filter((r) => r.origin === "proposal");
  return (
    <div className="grid-2">
      <section aria-label="AI provenance" className="card">
        <div className="card-head">
          <h3>AI provenance</h3>
          <AiModeChip mode={ai?.mode ?? aiMode} />
        </div>
        {ai?.mode === "replay" && (
          <p className="notice notice-info">Replayed from cassette: the model was not called in this run.</p>
        )}
        {ai === undefined ? (
          manifestFailed ? (
            <p className="muted">The run manifest could not be read, so the model details are not shown.</p>
          ) : (
            <Skeleton label="Loading the AI provenance…" lines={3} />
          )
        ) : ai.mode === "off" ? (
          <p className="muted">AI off: no model ran; every candidate comes from the statistical slate.</p>
        ) : (
          <dl className="rows">
            <dt>Provider</dt>
            <dd>{ai.provider ?? "none"}</dd>
            <dt>Model</dt>
            <dd>{ai.model ?? "none"}</dd>
            <dt>GGUF SHA-256</dt>
            <dd>
              <Hash value={ai.gguf_sha256} />
            </dd>
            <dt>Cassette SHA-256</dt>
            <dd>
              <Hash value={ai.cassette_sha256} />
            </dd>
            <dt>From proposals</dt>
            <dd>{proposed.length === 0 ? "none" : proposed.map((r) => r.service).join(", ")}</dd>
            <dt>Accepted</dt>
            <dd>
              {verdict.proposals_accepted.length === 0 ? "none" : verdict.proposals_accepted.join(", ")}
            </dd>
            <dt>Rejected</dt>
            <dd>
              {verdict.proposals_rejected.length === 0 ? (
                "none"
              ) : (
                <ul className="plain">
                  {verdict.proposals_rejected.map((p) => (
                    <li key={p.proposal_id}>
                      <code>{p.proposal_id}</code>: {p.reason}
                    </li>
                  ))}
                </ul>
              )}
            </dd>
          </dl>
        )}
      </section>
      <section aria-label="Telemetry" className="card">
        <div className="card-head">
          <h3>Telemetry</h3>
          {caseManifest !== undefined && <span className="muted">system {caseManifest.system}</span>}
        </div>
        {caseManifest === undefined ? (
          caseManifestFailed ? (
            <p className="muted">The case manifest could not be read, so the sources are not shown.</p>
          ) : (
            <Skeleton label="Loading the telemetry sources…" lines={2} />
          )
        ) : (
          <>
            <SourceChips sources={caseManifest.sources} />
            <p className="muted">
              {caseManifest.services.length} services · adapter {caseManifest.adapter.name}
            </p>
          </>
        )}
      </section>
    </div>
  );
}
