# Live-only fixes go in a live config profile, so the benchmark path stays byte-identical

- **Status:** Accepted (lead decision of 4 Dec 2026 in #685; the design below was delegated)
- **Date:** 2026-12-04
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead
- **Consulted:** Observe (Anomara and Causalith own the two new keys, a cross-lane change), Explain (the gateway queues the live runs), Reason (core's config resolver)
- **Issue / CCR:** #685 (v1.0.1). No CCR: no contract shape changes (`config_lock.sections` bodies are free keys).
- **Supersedes:** none · **Superseded by:** none

## Context

The v1.0.0 customer trial ran live mode against OpenTelemetry Demo 3.1.0 (#685, 3 Dec 2026, one laptop; the trial report is outside the repo). It found engine behaviour that suits the benchmarks but fails on live telemetry. The first case to fix:

- **The analysis stall (finding P1).** Anomara derives a metric's grid step from its point spacing, with a floor of only 1 ns ([03-anomara §3.1](../engines/03-anomara.md#31-effective-step-and-grid)).
  - The Go SDK's self-metrics `otel.sdk.exporter.operation.duration_{count,sum}` flatten several attribute sets into one series, with points a median 132 µs apart.
  - Over a 20-minute snapshot that is a grid of millions of steps. BOCPD walks them one by one ([03-anomara §3.4](../engines/03-anomara.md#34-bocpd--bayesian-online-change-point-onset)): the trial's stack sampling found 89% of the samples in `np.argmax` inside `run_length_posterior`.
  - The run sat in Anomara for more than 25 min at 100% of one core. Windows of the same size without these metrics took 3–7 s.
- **More live-only fixes will follow.** The same trial lists errors that cannot be judged at low span rates, the NO_FAULT gate on thin data, semantic-convention CPU names and traffic sources on the slate. Each would change engine output if it went into the base config.

Constraints:

- **Frozen results.** Benchmark results are frozen at `results-v1`. The lead's rule for v1.0.1 is that the benchmark path stays byte-identical:
  - the default config is unchanged;
  - `scripts/check.py --determinism` is green;
  - `veyltrace bench tables --check` reports 0 differ.
- **The lock moves run ids.** `config_sha256` hashes `config.lock.json` and enters every `run_id` ([02 §4.1](../02-architecture.md#41-run-directory)). A new key in the base lock would change every run id and every golden that records the config hash. That was the #450 failure, and the reason for ADR [receipt-signing](20261129-ak-receipt-signing.md).
- **Today every dataset gets one lock.** The repo commits no calibration files, so every dataset resolves to the same lock. Its SHA-256 is `05c920b4…cb376bd33`, the committed golden `packages/core/fixtures/synth-01/config.lock.json`.
- **How live runs are made.** The gateway queues them with `dataset = live` and the override `core.alert.protocol=live` ([06 §3.4](../06-gateway-and-console.md#34-live-buffer-snapshot-alert-watcher-diagnose-now)). Its alert watcher loads Anomara's section with `dataset = live`. `veyltrace diagnose --dataset live` and the MCP server can run the same snapshot.

## Decision drivers

- Every non-live lock, artefact and run id stays byte for byte what it was.
- A live run replays exactly from its own `config.lock.json`, without the profile files.
- Live-only settings live in one reviewable place, and the CLI, the gateway and the MCP server apply them the same way.
- A misplaced or misspelt profile entry fails loudly.

## Considered options

1. **A live profile in core's resolver.** Files `config/profiles/live/<section>.yaml` are merged over the base files when the run's dataset is `live`.
2. **Gateway overrides.** Add the new keys to the gateway's `LIVE_OVERRIDES`.
3. **New keys in the base config with live-friendly defaults.**
4. **New keys in the base config with old-behaviour defaults, kept out of the lock while they hold the default.** This needs a core registry of such "lock-neutral" engine keys.

## Decision

We choose **1**. New engine keys stay out of the base files, as `anomara.tsfm` does ([03-anomara §3.9](../engines/03-anomara.md)), so the base lock cannot move.

**Resolution** (`veyltrace_core.config.resolve_config`): the base files, then the dataset's profile, then the overrides.

- `profile_for(dataset)` is `live` for the live dataset and None for every other dataset. A folder named after another dataset is not a profile.
- **Files.** The profile is the folder `<config dir>/profiles/live/`, with one `<section>.yaml` per lock section it changes. Any other entry there is a `ConfigError` that names the file expected (`causalith.yml`: rename it to `causalith.yaml`): `gateway.yaml` never enters a run's config, and a misspelt name, a `.yml` suffix or a folder must not be ignored. Hidden entries (a leading dot, such as `.DS_Store` or an editor's swap file) are skipped. A missing or empty folder merges nothing.
- **Merge.** Mappings merge key by key. Any other value replaces the base value, in the base value's type, as an override does (a list is replaced whole). A key the base file leaves out is added.
- **Limits.** A profile may not set environment keys (`core.paths`, `causivra.signing`, `fetch` at any depth): they would move a live run's files, not its analysis.
- **The record.** When at least one section file was merged, the resolver sets `core.profile = "live"`. The key is reserved: `config/core.yaml` may not have it, and neither a profile file nor an override may set it.
- **Overrides** come after the profile, so `--set` can tune a live run, including keys only the profile adds.
- **Replay.** The lock holds the merged values and `core.profile`. Replay reads only the lock (R4 is unchanged), so a live run replays exactly without the profile file, and a later edit of the profile does not change old runs.
- The CLI, the gateway's job runner and alert watcher, and the MCP server all resolve through this function, so they agree on a live run's config and run id.

**First contents:** `config/profiles/live/anomara.yaml`. Both values are a priori; the file's comments give the sources.

| Key | Live value | Without the profile | Meaning |
|---|---|---|---|
| `anomara.grid.min_metric_step_s` | `1` | absent: 1 ns, the old rule | Floor of a metric series' effective step, in whole seconds. One second is at or below every metric interval in use: the OpenTelemetry SDK exports every 60 s by default, Prometheus scrapes every 1 min by default, and RCAEval has 1 s rows. So only sub-second spacing moves. |
| `anomara.grid.max_steps` | `10000` | absent: no cap | A series whose grid over [baseline start, incident end) would hold more steps is not scored (below). At the floor, the longest live grid is 1,680 steps (`core.windows` spans 1,680 s), so the cap fires only if the floor is lowered or the windows widened. At the 70 µs per step that BOCPD costs one series (measured 4 Dec 2026), a series under the cap costs at most about 0.7 s. |

**A series over the cap.**

- All of its rows are flat: score 0, no onset; `silence` stays `down`, as for a series with nothing to score ([03-anomara §6](../engines/03-anomara.md#6-missing-data-and-failure-behaviour)).
- Anomara logs a `series_not_scored` warning with the series id, its grid size and the cap.
- It adds an `EngineResult` note naming up to five such series.
- When the cap is set, it reports the `series_not_scored` counter in its metrics.
- The `anomalies` contract has no column for a reason, so the reason is not in an artefact.

**Engine changes.** Without these keys, every output is unchanged.

- **Anomara.**
  - `effective_step(series, bucket_ns, min_metric_step_ns=1)`. With the floor, every metric step is at least the floor, a metric with fewer than two points included.
  - `grid_steps(step, span)` gives a grid's size without building it.
  - The `grid` mapping now rejects unknown keys, because its two guards are absent from the default file and a misspelt one must not pass.
- **Causalith's CI test** ([05-causalith §3.7](../engines/05-causalith.md)). It mirrors the floor, because it has the same effective-step code and builds a grid of span/step rows. It reads Anomara's `grid.min_metric_step_s`, so the two cannot drift; #245 asks for the two to change together. The cap is not mirrored: with the floor, the CI grid is bounded too.
- **Causync** also computes effective steps ([04-causync §3.1](../engines/04-causync.md)), but it keeps only their median and a quantile. Its co-movement grid uses the larger of two sources' steps, and one of them is always a 10 s trace or log bucket, so it cannot get a microsecond grid. It reads no Anomara key, so the profile does not reach it. On the stalled trial snapshot it took 0.19 s with the profile and 0.25 s without.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| 2 gateway overrides | No core change | `veyltrace diagnose --dataset live` and the MCP server would analyse the same snapshot under another config and run id unless each copies the list. Overrides may only name keys present in the base files, so new engine keys would still enter the base lock. | Splits the live config across callers, and still moves the benchmark lock |
| 3 base keys with live defaults | Simplest | Changes benchmark artefacts, locks and run ids | Breaks the frozen-results rule |
| 4 lock-neutral base keys | The keys are visible in the base files, and `--set` works on benchmark runs | A core registry of engine keys, and a value equal to its default silently vanishes from the lock. More machinery than one profile needs. | Can be added later if a benchmark experiment needs these keys |

## Consequences

**Positive**

- The benchmark path is byte-identical. For nine non-live datasets and for no dataset, with AI off and record, the lock equals the golden lock.
- The stalled snapshot of the trial now completes in seconds. It is the no-fault window of pass 2, case `47691f704b23`, which sat in Anomara for more than 25 min inside the trial's gateway.
  - **Without the profile**, in a run by itself, it takes 1,259.9 s (1,257.6 s in Anomara).
  - **With the profile** it takes 5.0 s (Anomara 0.64 s).
  - **The answer is the same.** Both runs give NO_FAULT, the right answer for that window. Only 4 of 2,392 `anomalies` rows differ: the BOCPD scores of the four floored SDK series, below threshold in both runs. Evidence, slate and card are identical.
  - **Replay** of the profile run's receipt exits 0.
- Live-only fixes have one home, and every live run's lock says it used it.

**Negative / costs**

- **Live and benchmark runs now use different configs.** A live verdict was never a benchmark verdict (live runs are uncalibrated), and the lock now says so.
- **Some keys are unset on benchmark runs.** Keys absent from the base files cannot be set with `--set` there; an experiment needs a config copy, as for `anomara.tsfm`.
- **Profile typos.** A misspelt profile key that the base file lacks is caught only by the engine's own validation. Anomara's `grid` is checked strictly; other sections are not.
- **Where the skip reason is shown.** A skipped series' reason is in the log and in the step's `EngineResult` note (`diagnose --summary-json`). It is not in an artefact, and the gateway does not forward step notes to the console yet.
- **03 §12.2 changes wording, not shape.** The `sections` row now says that a live run's section bodies include the live profile. No field, type or enum changed, so this is recorded here rather than as a Contract Change Request.

**Follow-ups**

- The trial's other live-only fixes each go into this profile with their own default-preserving key: error SLIs at low span rates, NO_FAULT on thin data, semantic-convention CPU names, and traffic sources off the slate.
- Forward `EngineResult` notes to the console's run page, so "not scored" is visible there.
- #245 (a coarse step on near-constant series) is unchanged.

## Confirmation

- **Tests.**
  - `packages/core/tests/test_profiles.py`:
    - a non-live lock equals the golden lock byte for byte;
    - the live lock is the golden plus exactly the profile's keys;
    - the merge rules, the errors, and replay from the lock.
  - `packages/anomara/tests/test_live_profile.py`:
    - a 132 µs-spaced series runs in 0.3 s under the live profile (the test allows 60 s), with every BOCPD grid at most 1,680 steps; without the floor it would have 12.7 million;
    - the cap alone skips that series, with the note and the warning.
  - `test_settings.py` and `test_series.py` in Anomara, and `packages/causalith/tests/test_ci.py` for the mirrored floor.
  - `tests/integration/test_explain_live.py`: a run queued by the gateway's "Diagnose now" locks `core.profile = live`.
- **Gates.** The determinism gate and `veyltrace bench tables --check` (0 differ).

## Evidence

- The #685 customer trial report (Phase 1, 3 Dec 2026), finding P1. Stack sampling of the stalled run; the median spacing of `otel.sdk.exporter.operation.duration_*` was 132 µs in pass 2 and 1.4 ms in pass 1.
- OpenTelemetry Specification, *SDK environment variables*: `OTEL_METRIC_EXPORT_INTERVAL`, the interval between two exports of the periodic metric reader, defaults to 60,000 ms.
- Prometheus documentation, *Configuration*: the global `scrape_interval` defaults to 1m.
- [rcaeval_facts §Metric step and windows](../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#metric-step-and-windows): RCAEval metrics are 1 s rows of a 15 s scrape.
- Measurements on the trial laptop (Windows 11, 24 logical CPUs), one-off, not a paper result.
  - BOCPD `run_length_posterior`: 70 µs per step for one series, 134 µs for a stack of ten.
  - The stalled snapshot: see Consequences, and [06 §8](../06-gateway-and-console.md#8-performance-budget) for the setup. While the run without the profile was going, other checks shared the laptop.
