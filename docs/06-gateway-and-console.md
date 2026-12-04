# 06 · Gateway, MCP server and console

> Status: built for v1.0.0 (#679), checked against the integrated code; not-built items are marked · Lane: Explain · Master: [02 §3](02-architecture.md#3-the-ten-engines) (non-engine components), [§5](02-architecture.md#5-execution-modes) (live mode), [§8](02-architecture.md#8-technology-stack-pinned-at-m0-recorded-in-adrs) (API, UI rows), [§9](02-architecture.md#9-cross-cutting-rules), [§10](02-architecture.md#10-deployment-shapes) (demo shapes), [§11](02-architecture.md#11-out-of-scope-for-v10-do-not-build) · Contracts: [03](03-contracts.md) §2.1, §2.6, §3, §6–12, §14 · Roadmap: X-00, X-04, X-05, X-10, X-12, X-13 · Last updated: 2026-12-04 (#685: jobs run in a worker process; `/health` degrades only when the AI is needed, with a `reason`; the live profile, §3.4; a link to the customer [live setup guide](guide/live-setup.md), §3.6)

---

## 1. Purpose and scope

| Component | Package | Job |
|---|---|---|
| Gateway | `packages/gateway` (`veyltrace_gateway`) | FastAPI HTTP API over run directories; a job runner that runs `veyltrace_core.pipeline.run_case` in a worker process per job (§2); the live OTLP receiver (JSON and protobuf), buffer, snapshot, alert watcher, display series and live event stream; and the MCP server `veyltrace_gateway.mcp` (X-12, §4) |
| Console | `console/` | React + TypeScript UI over the gateway API, served by the gateway (§3.6) |
| Apps | `apps/veyltrace` | Tauri 2 shell around the console: the desktop app starts the bundled gateway on loopback; the phone app connects to a paired gateway ([README](../apps/veyltrace/README.md)) |

The gateway holds **no analysis logic**. Every verdict, live ones included, comes from `run_case` on files written to disk, so every verdict is replayable ([02 §5](02-architecture.md#5-execution-modes)). The gateway never writes to the cluster and binds to loopback by default. Its only authentication is one per-install bearer token for a single user, required on any non-loopback bind (§3.6). Multi-tenant auth stays out of scope ([02 §11](02-architecture.md#11-out-of-scope-for-v10-do-not-build)).

```mermaid
flowchart LR
  COL[OTel Collector in lab] -- OTLP/HTTP protobuf or JSON --> RX[OTLP receiver /v1/*]
  RX --> CONV[Infralume otlp converter] --> BUF[LiveBuffer: Arrow, 30 min]
  BUF --> W[Alert watcher: Anomara detect_alert] -- breach + settle --> SNAP
  UI[Console] -- Diagnose now --> SNAP[Snapshot: Parquet + snapshot.json]
  SNAP --> JOB[Job runner: run_case in a worker process]
  API[HTTP API /api/v1] --> JOB
  JOB --> RUNS[(runs/dataset/case_id/run_id)]
  RUNS --> API --> UI
  MCP[MCP server: stdio or loopback HTTP] --> JOB
  MCP -- window_min --> API
  MCP --> RUNS
```

## 2. Runtime model

- One gateway process, `uv run python -m veyltrace_gateway` (the `veyltrace` CLI belongs to core; the gateway ships its own module entry), plus one analysis worker process while a job runs (below). Two listeners: the API (`api.host:api.port`, default `127.0.0.1:8000`) and the OTLP receiver (`live.otlp_host:live.otlp_port`, default `127.0.0.1:4319`, enabled only with `live.enabled`). `--host` and `--port` override `api.host` and `api.port`, and `--console-dist` overrides `api.console_dist`. `--fixtures [DIR]` serves captured responses instead of runs (§5.5). The same listener serves the built console at `/` (§3.6). `python -m veyltrace_gateway pair` mints the bearer token and prints the pairing details (§3.6). The MCP server is a separate process, `python -m veyltrace_gateway.mcp` (stdio by default, §4), with its own job runner over the same runs root, whose jobs also run in worker processes.
- **Job runner:** one worker thread and a FIFO queue (`jobs.workers = 1`), because each run may use up to 3 GB RAM ([02 §9](02-architecture.md#9-cross-cutting-rules)) and the LLM runtime has one slot. `run_id` is computed before the run from (`case_id`, config hash, code commit, `ai.mode`) ([02 §4.1](02-architecture.md#41-run-directory)), so `POST /runs` is idempotent.
- **Worker process (#685).** Every run and replay executes in a child process, never in the gateway: a fresh `python -I -m veyltrace_gateway.worker` per job, started with the gateway's own interpreter (`jobs.ChildWorker`; `-X utf8` and `-B` are passed on when the gateway runs with them, because `-I` ignores the variables that set them). Why: a run is CPU-bound Python, and inside the gateway it held the GIL against the OTLP receiver, the alert watcher and the API. In the customer trial, watcher checks grew from 16 ms to 13 s, OTLP answers passed the Collector's 5 s export timeout, and a "Diagnose now" POST did not answer within 120 s. Measured effect: §8.
  - **Protocol** (`veyltrace_gateway.worker`): one JSON line per message on each pipe.
    - stdin carries the request: dataset, case, AI mode, overrides, the `run_case` plan and the gateway's log level and format. A locked config crosses as its lock bytes; a path or JSON value crosses tagged.
    - stdout carries one line per step event and then one result line: `{ok, run_id, error}` for a run, `{exit_code, error}` for a replay.
    - The worker thread turns these lines into the job's state and events exactly as before, so `/runs/{run_id}`, `/runs/{run_id}/events`, `/live/events` and the MCP tools are unchanged.
  - **The child's rules.**
    - It sets the BLAS/OpenMP thread pins of core's CLI before numpy loads, so a run's directory is byte for byte what an in-process run writes (`test_jobs.py`) and what `veyltrace diagnose` writes (synth-01 to synth-05, all 25 files of each, checked by hand on 4 Dec 2026).
    - It points its own file descriptor 1 at stderr, so nothing but protocol lines reach the pipe. Causivra's replay prints its report, and that report now lands in the log.
    - It ignores Ctrl+C.
    - It exits at once when its stdin closes. The gateway keeps stdin open while it waits, so stdin closes only when the gateway stopped, crashed or was killed, and no run outlives the gateway.
    - It waits for that on a private copy of the pipe and gives its own subprocesses the null device as stdin. On Windows a pending read on the pipe stalled the start of core's `git` calls (the code commit of every run) until the gateway went away; a test covers it.
    - Its stderr is the gateway's, so its log lines land in the same log.
  - **Shutdown.** uvicorn gives open requests (the console's event streams never end by themselves) 5 s (`SHUTDOWN_GRACE_S`), then the app's lifespan stops the alert watcher and closes the runner: the running child is killed, and the running job and every queued one end `failed` with `cancelled: the gateway shut down before the job finished`. A later submit fails the same way at once. A killed run leaves its directory without a receipt; such a directory is never served (§3.2) and the next run of that id clears it. The run's lock dies with the process.
  - **Failures.** A child that ends without a result (a crash, or a start-up error such as a broken install) fails its job with its exit code; its error output is in the gateway's log.
  - **Cost.** The interpreter and imports start once per job. A worker sends its first step event about 0.8 s after it starts, and a synth-01 run takes 2.6 s against 1.4 s warm in process (§8). In return the run's memory goes back to the system when the job ends.
  - The desktop app starts the bundled gateway with `python -I -m veyltrace_gateway`, so its worker starts from the same bundled interpreter and site-packages, with no checkout.
- Run directories are the only state. Restarting the gateway loses only the running and queued jobs and the live buffer.

## 3. HTTP API

### 3.1 Conventions

- Base path `/api/v1`; JSON; artifact responses are the **contract objects unchanged**, typed with the generated Pydantic models from `veyltrace_contracts`. The gateway never adds or renames fields of a contract.
- Gateway-only envelopes (job status, lists, errors, replay report) are the API types of [03 §14](03-contracts.md#14-api-types-gateway): Pydantic models in `veyltrace_gateway.api_models`, exported through `packages/gateway/openapi.json` (§3.5). They never redefine a run artifact.
- Path parameters are validated before touching the filesystem: `dataset` ∈ known datasets, `case_id` = 12 hex, `run_id` = 16 hex; anything else → 404 (no path traversal).
- Errors: `{"error": {"code": str, "message": str}}` with HTTP 400/401/404/405/409/413/415/422/500/503 (415 only from the OTLP receiver, §3.3; 401 `unauthorized` and 400 `invalid_host` from the guards of §3.6). 500 is `artifact_invalid` when `veyltrace_core.io` refuses an artifact (another contract version, a truncated file), `internal_error` for any other failure, and the receiver's `conversion_failed` (#524).

### 3.2 Routes

| Method | Path | Request | Response (contract or envelope) | Notes |
|---|---|---|---|---|
| GET | `/api/v1/health` | — | `health` (envelope) | `{status: ok \| degraded, version, code_commit, reason, ai: {default_mode, provider, model, reachable}, live: {enabled, receiving}}`; built once at start-up from config and the code commit. `ai.reachable` is the LLM runtime probe's cached answer (`veyltrace_gateway.probe`): one GET to the provider's version route (the chat route when it has none) through `veyltrace_llm`'s localhost guard and transport, with timeout `api.health_probe_timeout_s`, in a background thread started at start-up and again when the answer is older than `api.health_probe_ttl_s`. Any HTTP status counts as reachable; a refused or timed-out connection, or an `llm` config the guard refuses, is `false`. It is null before the first answer, for the `fake` provider and with `api.health_probe: false`. `status` is `degraded` exactly when `reachable` is `false` and the configured defaults need the model (#685): `jobs.default_ai_mode` is `record`, or `live.enabled` with `record` in `live.ai_modes`. With AI off or replay an unreachable runtime leaves `status` `ok`: AI-off runs and replays (which read the run's cassette, [08 §5.2](engines/08-relentra.md#52-cassette-veyltrace_llm)) still work, only `record` runs would not. `reason` is one plain sentence while `reachable` is `false`, saying whether the defaults need the model (with AI off: `AI is off; its model runtime (ollama) does not answer, which only AI record runs need.`), else null. The handler never waits for the probe |
| GET | `/api/v1/datasets` | — | `[dataset_summary]` | dataset id, case count; a dataset is known when an adapter accepts it and it is an adapter's literal name, a folder under the runs root or a fetched index (X-04); so `live` is listed whenever the `otlp_live` adapter is installed, with 0 cases until the first snapshot, and each "Diagnose now" snapshot in `index/live.json` is one more case (§3.4) |
| GET | `/api/v1/cases?dataset=&limit=&offset=` | — | page of `case_summary` (`{items, total, limit, offset}`; default limit `api.page_limit_max`) | `case_id`, `dataset`, `system`, `sources`, `runs: [run_id]`; never answer keys or hints; `system` and `sources` from the last finished run by run id whose case manifest reads (runs with different overrides, such as `infralume.sources.drop`, can differ), null before the first run |
| GET | `/api/v1/cases/{dataset}/{case_id}` | — | `case_manifest` (03 §2.1) | from the case's last finished run whose manifest reads, through `veyltrace_core.io`, which redacts `t_alert_hint_ns`; 404 `case_not_run` before the first run; 500 `artifact_invalid` when no run's manifest reads |
| POST | `/api/v1/runs` | `run_request` `{dataset, case_id, ai_mode: off \| record \| replay}` | 202 `run_status`; 200 `run_status` if a finished run with that `run_id` exists (both typed in OpenAPI) | 409 `no_cassette` when `ai_mode = replay` and the case has no finished record run with a cassette |
| GET | `/api/v1/runs?dataset=&case_id=` | — | `[run_status]` | a finished run whose manifest does not read is left out (logged); `GET /runs/{run_id}` answers 500 `artifact_invalid` for it (#524) |
| GET | `/api/v1/runs/{run_id}` | — | `run_status` | `{run_id, dataset, case_id, ai_mode, state: queued \| running \| done \| failed, step, step_name, error?}`; `step` is core's step index (0–13, `veyltrace_core.steps`) and `step_name` its name |
| GET | `/api/v1/runs/{run_id}/events` | — | `text/event-stream` | step started/finished, done, failed |
| GET | `/api/v1/runs/{run_id}/alert` | — | `alert` (03 §2.6) | |
| GET | `/api/v1/runs/{run_id}/slate` | — | `slate` (03 §8) | |
| GET | `/api/v1/runs/{run_id}/proposals` | — | `proposals` (03 §9.1) | 404 `artifact_missing` when AI off |
| GET | `/api/v1/runs/{run_id}/agent-trace` | — | `{lines: [agent_trace line] (03 §9.2), chain_ok: bool}` | chain verified server-side; 404 `artifact_missing` when AI off |
| GET | `/api/v1/runs/{run_id}/verdict` | — | `verdict` (03 §10) | |
| GET | `/api/v1/runs/{run_id}/card` | — | `card` (03 §11.1) | |
| GET | `/api/v1/runs/{run_id}/card.md` | — | `text/markdown` | |
| GET | `/api/v1/runs/{run_id}/receipt` | — | `receipt` (03 §11.2) | |
| GET | `/api/v1/runs/{run_id}/run-manifest` | — | `run_manifest` (03 §12) | |
| GET | `/api/v1/runs/{run_id}/config-lock` | — | `config_lock` (03 §12.2, `config.lock.json`) | display only: the console reads `causentra.mandatory` and `causentra.trials.disabled` for "k of n mandatory trials passed" (§5.3 rule 3). Listed in `openapi.json` without a response schema, because the API TypeScript renderer cannot name the recursive `JsonValue`; the console types it with `ConfigLock` from `contracts/generated/ts` |
| GET | `/api/v1/runs/{run_id}/evidence?candidate=&kind=&origin=&limit=&offset=` | — | page of `evidence` rows (03 §7) | default limit 200 |
| GET | `/api/v1/runs/{run_id}/evidence/{atom_id}` | — | one `evidence` row | target of every "number → atom" link |
| GET | `/api/v1/runs/{run_id}/graph` | — | `{nodes: [graph.nodes], edges: [graph.edges], paths: [graph.paths]}` | three contract row lists |
| GET | `/api/v1/runs/{run_id}/series?service=&signal=` | — | `[signal_cube.series rows]` | at most `api.series_max_points` per series (every n-th point, n fixed by length; display only) |
| GET | `/api/v1/runs/{run_id}/onsets` · `/changes` | — | `onsets` (03 §4.2) · `[changes rows]` (03 §5.2) | timeline annotations |
| POST | `/api/v1/runs/{run_id}/replay` | — | 202 `replay_report` | runs Causivra's replay command (`veyltrace.commands:replay`) on the run's receipt in the job queue; 503 `replay_unavailable` while that command is not installed |
| GET | `/api/v1/runs/{run_id}/replay` | — | `replay_report` (envelope; [10 §3.9](engines/10-causivra.md#39-replay)) | `{run_id, state, exit_code, meaning, error, checks, env_drift, first_divergence, verdict_hash, card_hash, agent_trace_head, card_diff}`: exit code 0–6 and its `ReplayExit` name (`ok`, `hash_mismatch`, …), then the detail of Causivra's report (the command runs with `--report` and `--keep` into a temp directory, deleted afterwards): `checks` `[{id, ok, detail}]`, `env_drift`, the first divergent artifact and the three `{expected, actual}` hashes; empty lists and nulls until the replay ends or when no report was written (an unreadable report sets `error`). `card_diff` `{narrative, deterministic}` lists the top-level card fields where the kept re-run's `card.json` differs from the run's, with `summary` and `narrator` as narrative; null when the card hashes agree or a card is missing. 404 `replay_not_found` when no replay was requested since start-up (replays are kept in memory) |

The gateway and console read these artifacts for display only and never write them ([03 §1](03-contracts.md#1-how-contracts-work), catalog note).

### 3.3 Live: OTLP/HTTP receiver

| Method | Path | Content types | Response |
|---|---|---|---|
| POST | `/v1/traces` | `application/x-protobuf` (OTLP/HTTP's default), `application/json` (protobuf-JSON mapping) | `ExportTraceServiceResponse`, in the request's encoding |
| POST | `/v1/metrics` | same | `ExportMetricsServiceResponse` |
| POST | `/v1/logs` | same | `ExportLogsServiceResponse` |

- Paths and payload shapes follow OTLP/HTTP; gzip `Content-Encoding` is accepted ([stack_and_market §A1][sm-a1]). Protobuf is decoded with `opentelemetry-proto` pinned exactly (`==1.45.2`, the OpenTelemetry Python SDK release the workspace already resolves through `opentelemetry-api`), to avoid the "invalid protobuf" version-skew failure ([sm §A1][sm-a1]); OTLP's protobuf wire format is stable, so the lab Collector (contrib 0.164.0) sends what it reads.
- Decoded requests go straight into Infralume's converter `veyltrace_infralume.otlp` (Observe lane, O-07), which returns canonical-shape Arrow tables, already normalised and scrubbed ([engines/01](engines/01-infralume.md)). The gateway does not parse telemetry semantics itself.
- **Built (X-10a, #468).** The JSON path comes first: `application/json` bodies, gzip or not, go to the converter, which is injected as `veyltrace_gateway.otlp.OtlpConverter` (`spans`, `metrics` and `logs`, each `(request, settings) -> (table, scrub counters)`, where `request` is one protobuf-JSON export request and `settings` is the `infralume` section). Without a converter the receiver answers 503. Any content type other than JSON or protobuf gets 415 (OTLP/HTTP's answer to an unsupported content type). **Built (G-proto, #679).** An `application/x-protobuf` body is parsed into its `Export*ServiceRequest` and printed as the same protobuf-JSON mapping (enums as numbers, 64-bit integers as strings) with `traceId`, `spanId` and `parentSpanId` rewritten from protobuf JSON's base64 to OTLP/JSON's lowercase hex, so the converter receives one shape whatever the encoding (`veyltrace_gateway.otlp.decode_protobuf`; `test_live_protobuf.py` checks that a protobuf request and its JSON twin buffer identical rows through the real converter). A body that does not parse is 400 `malformed_body`. A protobuf request is answered with a protobuf `Export*ServiceResponse` (empty for full success, `partial_success` for a refused batch); errors keep the §3.1 JSON envelope, since OTLP clients act on the status code. The lab Collector's exporter still sets `encoding: json` (`lab/vlab/cluster.py`); it may drop it now, and generic SDKs and Collectors with the protobuf default work unchanged. A retried request (same path and body digest) is acknowledged and buffered once. A body that can never be read (bad JSON, bad or truncated gzip) is 400, which OTLP does not retry. A converter failure drops that batch (500, counted); an unreadable capture is 400. A batch the buffer refuses is answered as an OTLP `partialSuccess`. Only `gzip` encoding is accepted; others get 415. The CLI binds the OTLP socket before starting, so a taken port, or `live.otlp_port` equal to `api.port`, stops it with an error. At start-up the CLI imports `veyltrace_infralume.otlp` and passes it to the receiver (#504). While O-07 is not installed, it logs `otlp_converter_missing` and the receiver answers 503. A converter module without `spans`, `metrics` and `logs`, or one whose own imports fail, stops start-up instead. The lab Collector's exporter is switched on only for the live demo: `uv run python lab/up.py --profile ob --live-export` adds an `otlp_http/gateway` exporter (`encoding: json`, `compression: gzip`; `otlp_http` is the otlphttp exporter's name in Collector 0.164.0) to the traces, metrics and logs pipelines, next to the file exporters, with the endpoint `gateway_otlp_endpoint` from `lab/ob/pins.yaml` (`http://host.docker.internal:4319`); without the flag the committed `lab/ob/collector.yaml` is applied unchanged, so capture campaigns are not affected, and running `up` again without it switches export off (#489). The route is OQ-7. The buffer's "now" is the newest data time it holds, so retention never reads the clock.
- Body larger than `live.max_body_mb` → 413. Malformed body → 400 and a counter. The Collector's own batching and retry provide back-pressure; no queue (Redis, NATS) is used ([stack_and_market §A3][sm-a3]).
- OTLP/HTTP clients, the Collector included, retry only 429, 502, 503 and 504, so the 500 `conversion_failed` batch is not retried. Every refused request counts in `/live/status` `requests.rejected`.

### 3.4 Live: buffer, snapshot, alert watcher, "Diagnose now"

**LiveBuffer.** Per source (metrics, logs, spans, events; `events` stays empty, as live has no change feed) a list of Arrow record batches with a data-time index. Retention `live.buffer_minutes` = 30 (≥ the 20-minute baseline plus the 8-minute incident window of [02 §5.1](02-architecture.md#51-alert-time-and-windows), plus margin); byte cap `live.buffer_max_mb` = 512 (*estimate*-based); oldest batches are evicted first. A batch over the cap, one more than `live.future_tolerance_s` ahead of the wall clock, or one with a null data time is refused and counted in `dropped` (`too_large`, `future`, `no_time`).

**Snapshot** (on alert or "Diagnose now", trigger time `t_trig`):

1. *(Watcher only.)* Wait `live.settle_s` = 120 s (a priori) so the incident window has post-alert data; "Diagnose now" skips the wait by default (`live.manual_settle_s` = 0).
2. Copy rows with data time in [`t_trig` − `live.snapshot_before_min` (20 min), `t_trig` + settle] to `${VEYLTRACE_DATA}/live/<snapshot_id>/{metrics,logs,spans,events}.parquet` (canonical shape) and write `snapshot.json` = `{snapshot_id, t_trigger_ns, trigger: watcher | manual}`, the format Infralume's `otlp_live` adapter reads (field names confirmed with Observe at X-10, OQ-6).
3. `snapshot_id` = first 32 hex of SHA-256(canonical_json(sorted file hashes, `t_trigger_ns`)): content-derived, so the same snapshot always gets the same id.
4. Queue a run with `dataset = live`. Infralume writes `t_alert_hint_ns = t_trigger_ns`, `hint_source = live` ([03 §2.1](03-contracts.md#21-case_manifestjson)); core's alert step turns the hint into `alert.json` ([02 §5.1](02-architecture.md#51-alert-time-and-windows)).

**Live profile (#685; ADR [live-profile](adr/20261204-ak-live-profile.md)).** Fixes that suit live telemetry but would change benchmark output go into a live profile, not into the base config.
- **How it applies.** For every run with `dataset = live`, core's config resolver merges `config/profiles/live/<section>.yaml` over the base files, before the overrides (the gateway's `core.alert.protocol=live` included). Mappings merge key by key, and other values replace the base value.
- **Who reads it.** The gateway's job runner, its alert watcher (which loads Anomara's section with `dataset = live`), the MCP server and `veyltrace diagnose --dataset live` all resolve through the resolver, so they agree on a live run's config and run id.
- **What the lock records.** A live run's `config.lock.json` holds the merged values and `core.profile: live`. Replay reads only the lock, so it needs no profile file.
- **Every other dataset** reads the base files alone, so its lock is byte for byte what it was (`packages/core/tests/test_profiles.py`).
- **Today's contents.** The profile sets Anomara's two grid guards ([engines/03 §3.1](engines/03-anomara.md#31-effective-step-and-grid)):
  - `grid.min_metric_step_s: 1` floors a metric's step at 1 s;
  - `grid.max_steps: 10000` leaves a series with a longer grid unscored, with a warning and a step note.
- **Why.** In the customer trial, the OpenTelemetry SDK's self-metrics arrived 132 µs apart. A no-fault snapshot then spent more than 25 min in Anomara, and that was the gateway stall which §2's worker process now contains. With the profile, the same snapshot gives its verdict in 5.0 s (§8).
- **Editing it.** The profile lives in the config folder, so a copied config (`VEYLTRACE_CONFIG_DIR`, the desktop app's copy) carries its own. A config copied before v1.0.1 has no `profiles/` folder, and its live runs use the base config, as before.

**Built (X-10b, #469).** "Diagnose now" uses the click time as `t_trigger_ns` and snapshots [`t_trigger_ns` − `before_min`, `t_trigger_ns`], with no settle (`live.manual_settle_s` = 0 is fixed and has no key). For metrics and spans, rows repeated across requests collapse to one; two different rows with one key are 409 `snapshot_conflict`, and an empty window is 409 `buffer_empty`. The case id is `case_id(snapshot_id)`, because the snapshot id is `otlp_live`'s canonical case key (01 §3.2), and `${VEYLTRACE_DATA}/index/live.json` maps it to `live/<snapshot_id>`. The runs are queued with that case id, so they finish once the `otlp_live` adapter is installed (O-07). `live_status` reports receiving, seconds since the last batch, rows and bytes per source, the oldest and newest data time, request counts, buffer drops by reason, scrub counts, snapshot ids, live run ids (both triggers) and the watcher's state. The runs carry `core.alert.protocol=live`. `POST /live/diagnose` checks the `otlp_live` adapter first (503 `adapter_missing` while #508 is open) and then the receiver's converter (503 `converter_missing`); `POST /live/snapshot` checks only the converter. The trigger is capped at the newest buffered data time (#475), so a repeated click with no new data returns the same run (200 once it has finished).

**Alert watcher.** The design (every `watcher.interval_s` = 10 s): call Anomara's public pure function `veyltrace_anomara.alert.detect_alert(telemetry, manifest, config)` ([engines/03 §3.8](engines/03-anomara.md#38-detect_alerttelemetry--entry-service-slo-breach-detected-alert-protocol)) on the buffer's canonical tables, with an in-memory provisional manifest (`system` from `live.system`, services and sources from the buffer) and `config/anomara.yaml`. The live alert and the detected-alert protocol therefore use one definition of "SLO breach" (10 s buckets, trailing baseline, one-sided robust z ≥ `slo.k` for `slo.persist_steps` buckets). The watcher fires when the returned breach start is later than the last alert plus `watcher.cooldown_s` = 900 s; the breach start becomes `t_trig`. Entry services are found by the shared Causalith rule inside `detect_alert`.

**Built (X-10w, #679; `veyltrace_gateway.watcher`).** The watcher starts with the app (lifespan) only when `live.enabled` and stops at shutdown; with `live.enabled: false` it never runs and `live_status.watcher.state` is `off`. `config/anomara.yaml` is loaded at start-up (a bad file stops it, exit 4). Each tick reads the buffer through the snapshot's own window (repeated rows collapse), builds the provisional manifest in memory (`hint_source = none`, never written) and calls `detect_alert`. Because `detect_alert` returns the *first* breach in what it is given, after an alert the watcher passes only data from `last alert + watcher.cooldown_s − slo.window_s − slo.gap_s` on, with that as `data_start_ns`, so the first bucket it can judge is the first the cooldown allows and an old breach still in the buffer cannot hide a new one; before the first alert it passes the whole buffer. On a breach later than the last alert plus the cooldown it publishes `alert_fired` and enters `settling`. The snapshot is written (trigger `watcher`, window [`t_trig` − `live.snapshot_before_min`, `t_trig` + `live.settle_s`]) once the buffer holds `live.settle_s` of data after `t_trig`, or once `live.settle_s` of wall time has passed (data that stopped must not hold the snapshot forever). The runs are then queued exactly as for "Diagnose now" (`veyltrace_gateway.session.LiveSession`, shared by both triggers): AI off first, `core.alert.protocol=live`. Without the `otlp_live` adapter (#508) the snapshot is written, no run is queued and `last_error` says `adapter_missing`. A detector exception or a snapshot conflict is reported in `last_error` and the next tick tries again; the thread never dies. The gateway reads the monotonic clock here only for the settle fallback and the call's cost; `t_trig` is a data time.

**Display series (X-10s, C-03; `veyltrace_gateway.live_series`).** `GET /live/series` shows what the watcher judges, from Anomara's public SLI builders (`veyltrace_anomara.slis`) and Causalith's entry rule with `live.system`'s hints, so the gateway adds no aggregation of its own: `latency` (`sli` `latency_p99`, ms) and `errors` (`error_rate`, ratio) of the entry spans per `slo.bucket_s` bucket, buckets with fewer than `slo.min_spans` entry spans skipped, or the entry services' metric SLIs when the buffer has no spans (`sli` is then the metric name); and `span_rate` (1/s), a plain count of the service's spans per bucket for the chart, which no detector reads. Default service: every entry service; an unknown service gives an empty list. At most `api.series_max_points` points per series (every n-th). Display only: nothing reaches a run.

**Event stream (X-10s, C-04).** `GET /live/events` streams the live session's event log as SSE: `alert_fired` `{t_alert_ns, entry_services, signal, threshold, settle_s}`, `snapshot_written` `{snapshot_id, case_id, t_trigger_ns, trigger, rows}` (either trigger) and `run_progress` (`{run_id, case_id, ai_mode, event: queued, state, snapshot_id}` when a live run is queued, then each of its step events `{run_id, step, step_name, event}` forwarded from the job runner, ending in `done` or `failed`). Every event has an increasing `id`; a client that reconnects with `Last-Event-ID` gets the events it missed while the log holds them (`live.events_max` = 1,000, oldest dropped first); without the header it gets only new events. The stream opens with an SSE comment line and ends when the client disconnects. Polling `/live/status` remains a fallback.

**Which AI mode runs live.** Default `live.ai_modes = [off, record]`: the AI-off run is queued first so a verdict appears quickly, then the AI-on run; the console labels both. On a CPU-only laptop the AI-on run may take minutes (§8). On a single demo laptop the AI-on run uses the 4B model, or `live.ai_modes = [off]` is set; the 9B model and the lab likely exceed 16 GB together, so an AI-on demo with it uses the split or cassette demo ([02 §10](02-architecture.md#10-deployment-shapes)).

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/api/v1/live/status` | — | `live_status` (envelope): `receiving`, `seconds_since_last_batch`, `rows` and `bytes` per source, `oldest_ns`, `newest_ns`, `requests` (`accepted`, `duplicate`, `rejected`), `dropped`, `scrub`, `snapshots`, `run_ids`, `watcher` (`LiveWatcher`: `state` `off` \| `watching` \| `settling`, `interval_s`, `cooldown_s`, `settle_s`, `last_alert_ns`, `pending_trigger_ns`, `alerts`, `checks`, `last_check_ms`, `last_error`) |
| POST | `/api/v1/live/diagnose` | `{before_min?: int}` (1 to `live.buffer_minutes`, else 422) | 202 `run_status` of the first queued run; 200 if that run has finished |
| POST | `/api/v1/live/snapshot` | `{before_min?: int}` | `{snapshot_id}` (snapshot without a run; for debugging) |
| GET | `/api/v1/live/series?service=&signal=` | — | `live_series` `{bucket_s, entry_services, series: [{service, signal (latency \| errors \| span_rate), sli, unit, t_ns: [int], value: [float]}]}`: recent RED series from the buffer, display only; `signal` outside the three is 422 |
| GET | `/api/v1/live/events` | `Last-Event-ID?` header | `text/event-stream`: `alert_fired`, `snapshot_written`, `run_progress` events with increasing ids |

### 3.5 OpenAPI → TypeScript types

1. `uv run python -m veyltrace_gateway.export_openapi` writes `packages/gateway/openapi.json` (committed). Contract objects appear in it as the generated JSON Schemas, so the OpenAPI document and `contracts/schemas/` cannot disagree.
2. The lead's `scripts/gen_contracts.py` generates TypeScript from it with its own renderer (not `openapi-typescript`) into `contracts/generated/ts/api/index.ts` ([03 §14](03-contracts.md#14-api-types-gateway); `contracts/generated/ts` is the only place the console may import types from, [AGENTS.md §5](../AGENTS.md)): one type per `components.schemas` entry, then `export interface paths`, every route in openapi-typescript's layout (`parameters` by place, `requestBody`, `responses` by status with their media types; JSON bodies typed with the component types, other media types as `string`). That is what `openapi-fetch` reads (`createClient<paths>()`), the client the notes chose as types-only with the smallest runtime ([stack_and_market §A5][sm-a5]); the map type-checks against `openapi-fetch` 0.17.0 under the console's strict settings. `console/src/api.ts` keeps one function per route, and each is typed from `paths`: the route string must be a key of the map, its path parameters are checked, and the response type is the route's 200 (else 202) JSON body. The one exception is `/config-lock`, which OpenAPI types as `JsonValue` (recursive schema), so the console casts it to the contract's `ConfigLock`.
3. CI fails when `openapi.json` differs from a fresh export (`packages/gateway/tests/test_openapi.py`) or the generated TS from a fresh generation (`gen_contracts.py --check`), the same drift rule as contracts.

### 3.6 Binding, auth, CORS and the served console

**Binding.**
- Both listeners bind `127.0.0.1` by default.
- A non-loopback `api.host` needs the explicit start flag `--allow-lan`. Without it, the CLI exits with a config error (exit 4) before it opens a socket.
- A non-loopback API bind also needs a paired token (below). `--allow-lan` without one exits 4.
- The OTLP receiver has no auth, so a non-loopback `live.otlp_host` exits 4 even with `--allow-lan`. Telemetry from other machines goes through an OpenTelemetry Collector on this machine that forwards to the loopback receiver.

**Bearer token** (`veyltrace_gateway.auth`). One token per install, for a single user. It keeps other people on the network out; it is not the multi-tenant auth that [02 §11](02-architecture.md#11-out-of-scope-for-v10-do-not-build) leaves out.
- `python -m veyltrace_gateway pair` mints the token with `secrets.token_urlsafe(32)` and stores only its SHA-256, in `${VEYLTRACE_DATA}/gateway/token.sha256` (never in the repo or `runs/`). A malformed file exits 4.
- Pairing always rotates the token, because the old token cannot be shown again. Devices paired before must pair again.
- The token is required whenever the API can be reached from another machine: on any non-loopback bind, and on a loopback bind whose `api.allowed_hosts` holds a name that is not loopback (one `tailscale serve` or a same-host reverse proxy forwards, below). Otherwise, on loopback, it is required only with `api.auth_required: true`. In every case a missing token exits 4.
- While auth is on, every `/api/...` request needs `Authorization: Bearer <token>`. Requests are checked with `hmac.compare_digest` on the hashes. A missing or wrong token gets 401 `unauthorized` with `WWW-Authenticate: Bearer`.
- `GET /api/v1/health` is exempt, so a client can probe a gateway before pairing. The console's static files are exempt too, because they hold no run data. CORS preflights pass, since browsers send no credentials on them. FastAPI's `/openapi.json`, which sits outside `/api`, needs the token like the API.
- `create_app` refuses settings that need auth when it gets no token, so no entry point can serve a LAN bind unauthenticated.
- The token never goes in a URL, and it is never logged. Only `pair` prints it, on purpose.
- The event streams (`/runs/{run_id}/events`, `/live/events`) are `/api` routes too, so with auth on they need the header. A browser `EventSource` cannot send headers, so the console must read these streams with `fetch` and a streamed response body (parsing `text/event-stream` itself and resending `Last-Event-ID` on reconnect), not with `EventSource`.

**Pairing output.**
- `pair` prints the gateway URL and the token as text, plus a terminal QR code (`segno`).
- The QR code holds one compact JSON object with sorted keys: `{"token": "<t>", "url": "<origin>", "veyltrace_pair": 1}`. A client refuses any `veyltrace_pair` version it does not know.
- The URL is `--url` if given. Otherwise it comes from `api.host:api.port` (or `--host`/`--port`): https when TLS keys are set, and a wildcard bind (`0.0.0.0`, `::`) is replaced by this machine's LAN address. When that URL is loopback (the default `api.host`), another device cannot use it, so `pair` warns on stderr and points to `--host` or `--url` (for `tailscale serve`, `--url https://<name>.ts.net`).
- `pair --json` prints one line, `{"pair", "token", "token_file", "url"}`, for a launcher such as the desktop app, which draws its own QR code. `--no-qr` prints the text only.

**Host-header allowlist.** CORS does not stop DNS rebinding, where a page's own name resolves to 127.0.0.1. A Host check does.
- While the API is bound to loopback, a request whose `Host` (port stripped, lower case) is not in `api.allowed_hosts` gets 400 `invalid_host`. The default list is `127.0.0.1`, `localhost` and `[::1]`.
- A request with no `Host` header is not from a browser and passes.
- Behind `tailscale serve` or a reverse proxy, add the forwarded name to `api.allowed_hosts`. Any name there that is not loopback turns the bearer token on (the API is then reachable off the machine), so pair first.
- A non-loopback bind skips this check, because its clients use LAN names and the token guards it.

**TLS.** Over plain HTTP, the token can be read by anyone on the network.
- The gateway speaks HTTPS when `api.tls_cert` and `api.tls_key` (PEM, both or neither) are set. Relative paths are under `${VEYLTRACE_DATA}`, so keys never sit in the repo. A missing file exits 4.
- Without keys, use one of two supported paths:
  1. `tailscale serve`: it gives real HTTPS on the MagicDNS name, and the gateway stays bound to loopback (add that name to `api.allowed_hosts`).
  2. A reverse proxy such as Caddy, with a real certificate.
- In both, the gateway stays on loopback but anyone the forwarder serves can reach it, so adding the forwarded name to `api.allowed_hosts` requires the bearer token (as above): without a paired token start-up exits 4. The MCP streamable HTTP transport, which has no token, never accepts a forwarded name (§4).
- Plain HTTP with `--allow-lan` is for trusted LANs only, and start-up prints a warning.
- Self-signed certificates pinned by fingerprint are not supported: the webviews give no reliable way to pin them.

**CORS.**
- CORS allows only `api.cors_origins` (the Vite dev origin `http://127.0.0.1:5173`) and, while the bearer token is on, `api.app_origins`: the Tauri 2 webview origins of the phone app calling a remote gateway (`tauri://localhost` on macOS and iOS, `http://tauri.localhost` and `https://tauri.localhost` on Windows and Android). Every Tauri 2 app shares these origins, so an open loopback gateway does not trust them.
- **Origin guard** (`veyltrace_gateway.auth.OriginGuard`). CORS only stops a page from reading an answer: a cross-site no-cors POST with no body or a `text/plain` body still reaches the route. So every request other than GET, HEAD and OPTIONS whose `Origin` is neither this origin (its host and port equal the `Host` header) nor an allowed CORS origin, or that carries `Sec-Fetch-Site: cross-site` without an allowed `Origin`, gets 403 `cross_origin`. Requests without either header (curl, the CLI, MCP clients) pass. This stops a page on any site from starting runs, snapshots or replays on the default loopback gateway, which has no token.
- Allowed methods are GET and POST, and allowed headers are `Authorization`, `Content-Type` and `Last-Event-ID` (not CORS-safelisted; the console sends it on every `/live/events` connect).
- A 401 carries the CORS headers, so the console can read it.
- The served console and the desktop app (which loads `http://127.0.0.1:<port>/`) are same-origin and need no CORS.

**Served console** (`veyltrace_gateway.static`). The gateway serves the built console (`pnpm -C console build`) from `api.console_dist` on its own origin, so web, desktop and LAN clients share one code path.
- `api.console_dist` defaults to `console/dist`, relative to the parent of the config directory (the repo root in a checkout). `--console-dist` overrides it, and `null` turns the console off.
- `api.fixtures_dir` resolves the same way. So when a launcher points `VEYLTRACE_CONFIG_DIR` at a writable copy of `config/` (the desktop app does), relative paths resolve against that copy's parent: the launcher must pass `--console-dist <absolute path>` (and `--fixtures <dir>` if it serves fixtures) or place `console/dist` beside the copy.
- The console answers only GET and HEAD outside `/api` and `/openapi.json`. Everything else goes to the API, so unknown API routes keep the JSON 404 envelope.
- A file under the directory is served as is.
- A path whose last segment has no extension is a BrowserRouter route (`/runs/<id>`, `/live`) and gets `index.html`. A missing asset is 404.
- A path that would leave the directory (`..`, a drive or a backslash) is 404.
- Content types come from a fixed table, not `mimetypes`: the Windows registry can map `.js` to `text/plain`, and the browser then refuses the module script.
- `assets/` files, which have content-hashed names, are cached as immutable. `index.html` is sent with `no-cache`.
- When the directory has no `index.html`, non-API GETs get a 404 HTML page saying how to build it. The gateway still starts, and the API still works.

**Middleware order**, outermost first: Host allowlist (loopback only), console files, CORS, bearer token.

**Thread pins.** `python -m veyltrace_gateway` sets `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` to 1 (with setdefault) before anything imports numpy, like core `cli.py`. So runs the gateway starts sum floats in the same order as `veyltrace diagnose`.

**Build commit.** An installed bundle has no `.git`, which would make every run `unknown` and dirty: never reused from cache, with `unknown` in its run id and receipt. When git fails, core `code_commit()` reads a build stamp instead:
- the stamp is `$VEYLTRACE_CODE_COMMIT`, else the git-ignored `veyltrace_core/_build_commit` that `scripts/stamp_build_commit.py` writes before the wheel is built (hatch `artifacts` ships it);
- the stamp is the commit's sha only if the tree was clean, else `<sha>+dirty.<hex>`, so a bundle reports clean exactly when its build was;
- inside a git checkout, git always wins, so `results-v1` runs keep their commit.

**Live demo.** The Collector inside kind reaches the loopback-bound OTLP listener through `host.docker.internal` on Docker Desktop, so the live demo needs no `--allow-lan` (OQ-7, measured on 2026-11-24 for #489). The customer-facing [live setup guide](guide/live-setup.md) gives the endpoint for each place a Collector can run, Linux Docker Engine included, where no such route exists, and a Collector config checked against the receiver (#685).

## 4. MCP server

**Built (X-12, #679; `veyltrace_gateway.mcp`).** It was built for v1.0.0 after the results freeze (`results-code-v1`), so no committed result uses it.

**Why.** Every major vendor ships an AI SRE agent, but independent benchmarks put agents at ≤ 42% (ITBench-AA) and ≈ 21% exact root-cause sets (OpenRCA 2.0), and 60% of surveyed practitioners name trust as the main barrier ([stack_and_market §B1][sm-b1]). MCP is the interoperability layer those agents use (AWS bring-your-own MCP, Causely's MCP server, HolmesGPT toolsets). Exposing Veyltrace as an MCP verification server lets other agents **ask whether their hypothesis survives code-run checks**, which complements them instead of competing ([stack_and_market §B2][sm-b2]). The searches found no product exposing per-claim verifiers with abstention publicly, but that search was not exhaustive; "first deterministic RCA" must not be claimed.

**Transport.** The official MCP Python SDK ([02 §8](02-architecture.md#8-technology-stack-pinned-at-m0-recorded-in-adrs)), `mcp` pinned at 2.3.0 (its server class is `MCPServer`).
- `uv run python -m veyltrace_gateway.mcp` speaks stdio by default (`mcp.transport`), so Claude Code, Codex and Cursor can launch it locally. Only the protocol reaches stdout; Veyltrace and SDK logs go to stderr.
- `--transport streamable-http` (or `mcp.transport: streamable-http`) serves `http://127.0.0.1:<mcp.http_port>/mcp` instead.
  - This transport has no auth, so `mcp.http_host` must be loopback. A LAN host is a config error (exit 4), and there is no `--allow-lan` here.
  - The SDK's DNS-rebinding guard accepts only the loopback names of `api.allowed_hosts` on that port; any other `Host`, a forwarded name included, gets 421.
- The process has its own job runner (one worker, as in §2) over core's runs root, the one the gateway serves. Run ids follow [02 §4.1](02-architecture.md#41-run-directory), so a repeated call reuses a finished run.

**Tools.** Each tool's input JSON Schema comes from its typed signature, and the SDK checks every call against it before the tool runs. Each result is a Pydantic model (`veyltrace_gateway.mcp.models`), published as the tool's `outputSchema`, and its verdict fields reuse the generated contract types. A refused input or a failed run is an MCP tool error whose text starts with a code (`invalid_input`, `dataset_not_found`, `case_not_found`, `run_not_found`, `unknown_entity`, `unknown_predicate`, `bad_args`, `no_cassette`, `live_unavailable`, `timeout`, `run_failed`, `replay_unsupported`, or a code the gateway returned).

| Tool | Input | Behaviour | Output |
|---|---|---|---|
| `diagnose` | either `{dataset, case_id}` or `{window_min}` (live), plus `ai_mode` (default `off`) | case: queue `run_case` as `POST /runs` does, with the same `no_cassette` check for `replay`; window: ask the local gateway at `mcp.gateway_url` for `POST /api/v1/live/diagnose` with `before_min = window_min` (1 to `live.buffer_minutes`, AI off only), then poll its run | `{run_id, status, root, candidate_set, confidence, asks, summary: [text], verdict_hash, receipt_path}`; `summary` is `card.summary[].text` |
| `verify_hypothesis` | `{run_id, service, fault_class, predicates: [{predicate, args}]}` (1 to `mcp.max_claims` claims) | needs a finished base run (its slate and evidence); builds one external proposal; runs FaultLoom's claim pass over the **claim-pass pool** (slate ∪ {service}) and Causentra into a derived run directory | verdict-style result: `{run_id, status, service_in_decision_pool, rank, v, in_candidate_set, trials: [{id, result, reason}], claims: [{predicate, args, holds: {candidate: true \| false \| null}}], verdict_hash, receipt_path}`; `run_id` is the derived run's |
| `get_receipt` | `{run_id, replay?: bool}` (base or derived run id) | read the receipt; optionally run `veyltrace replay` (Causivra's entry point, through the job runner) | `{receipt, replay?: {exit_code, meaning}}` |

A tool call waits for its run or replay at most `mcp.diagnose_timeout_s`. After that it returns `timeout`, and the run goes on. Repeating the same call later returns the finished result.

**`verify_hypothesis` notes.**

- The caller's claims are evaluated **for every pool candidate** (P2). The answer therefore says not only whether the check holds for the caller's service but also for which other candidates it holds, which is exactly the information an agent anchored on one hypothesis lacks ([verified_agents §Q2][va-q2]).
- Every input is checked before anything runs. Ids match their patterns, and `fault_class` and `predicate` are members of 03's enums (already in the input schema). `service` must be a `graph.nodes.node` of the source run. Each claim's `args` must pass FaultLoom's own `validate()` ([engines/06 §3.5](engines/06-faultloom.md#35-predicate-library)): the domain is read with FaultLoom's `read_domain` from the source run's graph, series and locked config. A failing input returns its `validate` reason (`unknown_entity`, `unknown_predicate`, `bad_args`), and no run directory is written.
- The external proposal is written as the derived run's `proposals.json` with `mode = external`, null `model`, zero `budget_used` and `status = complete` ([03 §9.1](03-contracts.md#91-proposalsjson)). It holds one proposal with `rank` 1, the caller's hypothesis (`component` and `indicator` null) and the claims in canonical form. `args` hold only the arguments after the subject (a `subject` key is rejected as `bad_args`); `cites` and `requested_trials` are empty. `proposal_id` follows 03 §9.1.
- **Derived run (OQ-3, decided).** The directory is `runs/<dataset>/<case_id>/<run_id>-x<12 hex>/`, where the suffix is the first 12 hex of the SHA-256 of the canonical external `proposals.json` (`veyltrace_core.ids.derived_run_id`, [02 §4.1](02-architecture.md#41-run-directory)). It sits next to its source run. `run_case` restarts from `faultloom` with the source run as `reuse_dir`, so FaultLoom's main and claim passes, Causatrix, Causentra and Causivra run through their registered entry points, exactly as in any run.
  - It restarts at FaultLoom, not at the claim pass. A finished run's `evidence.parquet` is the claim-pass version, which core refuses as FaultLoom's main output (bench's planted proposals restart there for the same reason).
  - It uses the source run's `config.lock.json`, never `config/`, and AI off, so it makes no model call. The source run is only read: core copies what it reuses and checks the hashes.
  - A finished derived run is reused, so the same hypothesis on the same run always gives the same answer.
- `service` enters the decision pool only if it is already in the slate or at least one of its supporting claims holds; T10 is mandatory only for a proposal-origin candidate, so a false claim never lowers a slate candidate ([02 §6.9](02-architecture.md#69-causentra--the-verifier-decides)). `rank`, `v` and `trials` are null or empty when `service` is not in the decision pool.
- `run_id` is a required input (OQ-4).
- `get_receipt` reads a derived run's receipt, but `replay: true` on it returns `replay_unsupported`. Causivra's replay re-runs steps 5–10a with Relentra's step, which writes no proposals with AI off, so the external hypothesis would be missing and the replay would report a hash mismatch that says nothing about the verdict. Replay the source run instead; teaching `veyltrace replay` the external proposals is open (§11 OQ-9).
- MCP inputs are untrusted text from another agent; they are validated against enums and never executed or interpolated into SQL, paths or shell. The live call sends only `window_min` to the configured loopback gateway, and a run id from it is checked against its pattern before it goes into a URL. With `api.auth_required`, the bearer token comes from the `VEYLTRACE_GATEWAY_TOKEN` environment variable and goes only in the `Authorization` header.

The MCP server was 4th on the cut list ([07 §1.1](07-roadmap.md#11-cut-list-if-a-milestone-slips-by--1-day)) and was cut on 23 Nov ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md)); the lead reversed that cut for v1.0.0 (#679).

## 5. Console

### 5.1 Technology

| Concern | Choice | Source / reason |
|---|---|---|
| Framework | React + TypeScript 5, `strict: true`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes` | 02 §8; AGENTS.md §5 |
| Build | Vite 8 (Rolldown; `@vitejs/plugin-react` v6 without Babel) | [sm §A5][sm-a5] |
| Package manager | pnpm; `pnpm-lock.yaml` touched only by the Explain lane | 08 §6 |
| Time series | ECharts 6.1, pinned (`echarts` 6.1.0), tree-shaken core build (line chart, grid, tooltip, mark line, mark area, aria; canvas renderer) in a lazily loaded chunk; agents trained on v5 examples emit outdated options, so review generated chart code (the option uses v6 grid `outerBounds` defaults, never v5 `containLabel`) | [sm §A5][sm-a5] |
| Graph | Cytoscape.js 3.34.4 (analysis-oriented; React Flow only if users edit graphs), in a lazily loaded chunk; deterministic `breadthfirst` layout | [sm §A5][sm-a5] |
| API client | types from `contracts/generated/ts` only; no `any` (`@typescript-eslint/no-explicit-any: error`). `openapi-fetch` is a dependency, but `console/src/api.ts` is a thin `fetch` wrapper (one place for the runtime origin, the token and the 401 redirect) whose routes, path parameters and response types all come from the generated `paths` map (§3.5) | AGENTS.md §5 |
| Server state | TanStack Query: cache keyed by route and `run_id`; finished-run artifacts are immutable (`staleTime: Infinity`); run status refreshed by the `/runs/{run_id}/events` stream, polling every 2 s whenever the stream is refused, breaks or ends early. The stream is read with `fetch` and a `ReadableStream`, not `EventSource`, because `EventSource` cannot send the `Authorization` header (§5.6) | decision (a priori); avoids a global store |
| UI state | local component state; selection (candidate, atom, tab) in URL search params so a view can be shared | decision |
| Routing | React Router; `BrowserRouter` on http(s), `HashRouter` when a phone shell loads the console from another scheme (no server to fall back to `index.html` for deep links) | decision |
| Design | tokens in `src/styles.css` (§5.4), Inter bundled from `@fontsource-variable/inter` (no CDN), no UI library | decision |

Pinned in `console/package.json`: React 19.3.1, Cytoscape.js 3.34.4, TanStack Query 5.107.1, React Router 8.5.1, Vite 8.3.6, `@vitejs/plugin-react` 6.2.1, TypeScript 5.9.3.

### 5.2 Views

| Route | View | Content |
|---|---|---|
| `/` | Case list | datasets, cases (id, system, sources present, each finished run with its status); dataset choice and pages, opening on the first dataset with cases other than `live`; "Run" button with AI mode, which warns at "AI record" while `/health` reports `ai.reachable: false` |
| `/runs/:runId` | Run view | sections a–i below |
| `/live` | Live view | built (#679): `GET /live/status` every 5 s as four tiles (telemetry receiving or not with the last batch age; buffer rows, bytes and data-time span; the alert watcher's state, checks, alerts and how long the last check took; receiver requests accepted, duplicate, rejected and dropped) and a "Buffer by source" table; the entry services' RED panels (request rate, errors, latency) from `GET /live/series` every 10 s, each with the value of its last complete bucket (the newest bucket is usually still filling), ECharts 6 in a lazy chunk with themed colours, rate and ratio axes from zero, and "Chart \| Table" (`?charts=table`) listing every bucket; the event feed from `GET /live/events` read with `fetch` and a streamed body (the token goes in the header), opened with `Last-Event-ID: 0` so the session's log is listed, and resent with the last id seen on each reconnect (back-off 1 to 15 s), showing alerts, snapshots, each run queued and each run's end in an `aria-live` list; "Diagnose now…" opens a confirmation that says what will be written and takes optional minutes before now, then `POST /live/diagnose` and links the queued run; the live runs list (`GET /runs?dataset=live`: this session's runs newest first, from `/live/status` `run_ids`, then earlier runs by id, since run ids are hashes and `run_status` has no time; step k of 14 while running). With `live.enabled` false (or 503 `live_disabled`) the page calls no live route and says how to turn the receiver on (`live.enabled`, restart, point an OTLP/HTTP exporter at `live.otlp_host:live.otlp_port`), and still lists earlier live runs |
| `/connection` | Connection | gateway URL and access token for this device, a test of both, and the 401 notice (§5.6); beside it a "Pair with a QR code" card (paste the QR text) and an Appearance card with the same light/dark/system choice as the header switch |

Every page shares a header: the Veyltrace mark, navigation (Cases, Live, Connection), a gateway health chip from `GET /health` (status as word and shape; a panel with address, version and commit, AI default mode, provider, model and reachability, and live state) and the light/dark/system theme switch. The case list shows each run as its id, job state, AI mode and, once done, the verdict status read from that run's own `verdict` (one cached request per finished run on the page). The new-run AI mode defaults to the gateway's `jobs.default_ai_mode` (`/health` `ai.default_mode`).

Run view sections (v1.0 builds a–i, a step progress indicator while the run is queued or running, and an AI provenance and telemetry panel for §5.3 rules 4 and 5). Progress lists the 14 sub-steps of `veyltrace_core.steps` as done, current, failed or pending, each with a shape and a word, and announces "Running step k of 14 (name)" in an `aria-live` region:

- **a. Status banner.** Status word in text, then `confidence.level`, set size and margin, AI mode (`off`, `record`, `replay`), alert protocol (`oracle`, `detected`, `live`) and a "windows clamped" note from `alert.json`. `INCONCLUSIVE` reads "No single root cause established" with the asks; a present `root` is labelled "leading candidate, not confirmed". `NO_FAULT` reads "No fault detected; the candidate set is empty".
- **b. Candidate set.** One chip per member with `v` and `nonconformity`; an info line: "Split-conformal set at α = `alpha` (q̂ = `q_hat`): contains the true root in ≥ 1 − α of cases like the calibration cases (marginal guarantee)" ([02 §6.9](02-architecture.md#69-causentra--the-verifier-decides)); a null `q_hat` is shown as ∞. When `verdict.calibration.family = uncalibrated`, the line instead reads "Uncalibrated: set = top candidate only; no coverage guarantee". An empty set is shown as "empty", never hidden.
- **c. Ranked table.** Rank, service, origin (`slate` or `proposal`), fused score, V, fault class, indicator, and one badge per trial T1–T10 (`pass`, `fail`, `untestable`, as text plus shape). A badge opens the evidence drawer (a modal dialog that keeps focus and returns it to the badge on close) with that trial's atoms, its reason in words next to the code, and a one-line description of the trial; the Verdict fields glossary lists T1–T10. The trials line names the mandatory trials that did not pass.
- **d. Evidence table.** Paged atoms with filters (candidate, kind, origin); `claim_check` atoms also as a predicate × candidate matrix of `holds`, which makes the symmetric claim pass visible. Built: the "Claim checks" matrix pivots `GET /evidence?origin=claim_check` (up to `api.page_limit_max` rows) by predicate with its arguments × candidate (ranked order first); each cell says yes, no or n/a with a shape and opens its atom. Display pivoting only.
- **e. Propagation graph** (Cytoscape.js). Nodes from `graph.nodes`, edges from `graph.edges` (anomalous edges marked), candidate-set members and the card path emphasised; deterministic `breadthfirst` layout from the entry services, with an edge between two nodes of one level drawn as an arc above that level, so it never runs through the nodes between them; a table view of the same data. Built: `GET /runs/{id}/graph`; nodes and edges sorted by id, roots = entry services (else nodes nobody calls), layout not animated and sorted by id at each depth, no zoom or pan (the page scrolls); the layout box is sized by the graph's depth and widest level, and the canvas takes the drawing's height at the zoom that fits its width (200 to 560 px), so a small graph keeps readable labels. Meaning never rides on colour: candidate-set members have a double outline, card-path nodes a filled body, anomalous edges are thick and dashed, unknown ones dotted, node kinds have their own shapes, with a legend. The card path is also listed as text. "Graph | Table" (`?graph=table`) switches to node and edge tables; colours come from the theme tokens and follow the light/dark switch.
- **f. Timeline** (ECharts 6). Series for the root (or leading candidate), runner-up and entry service; annotations only from artifacts: alert line (`alert.t_alert_ns`), windows (`alert.windows`), onset (`onsets.t_onset_ns`), changes (`changes`, decoys included). The console computes no statistics of its own. Built: one stacked panel per service on a shared UTC time axis (a runner-up that is also the entry service is one panel). The signal is a display choice from the candidate's `indicator` (cpu → `cpu`; latency → `latency_p99`, then `latency_p90`, `latency_p50`; logs → `log_error_rate`; error → `error_rate`; workload → `rps`; the entry service uses `alert.detector.signal` when the detector fired), taking the first signal with points from `GET /series` (at most `api.series_max_points` per series). Two sources of one signal are drawn solid and dashed. Marks: alert solid, onset dashed, every change dotted, windows shaded; marks at the same instant share one line and label. Animation is off under `prefers-reduced-motion`. "Chart | Table" (`?timeline=table`) lists every mark with its UTC time and change id, and each series' points.
- **g. Proposals** (AI on). Each proposal, its claims and their `claim_check` results, accepted or rejected with the verdict's reason; `rationale` labelled "model rationale, not verified". Built: `GET /proposals` (an AI-off run says "AI off: no proposals" without calling it), Relentra's status, mode, model, GGUF hash and budget used; per proposal the hypothesis, model rank, decision chip (accepted, rejected with `proposals_rejected[].reason`, or not in the verdict), the rationale under that label, requested trials, and a claims table whose last column is the claim_check atom for the hypothesised service (matched on predicate and arguments), linked to the atom; investigator asks.
- **h. Card.** Summary sentences with cite chips; why-not; asks; next steps with playbook ids; narrator line ("template" or "LLM, checked"). Built: title, narrator line ("template (no LLM call)", "template, after n LLM attempts (k checker failures)" or "LLM, checked by <model> (…)"), summary with one chip per cited atom, the card's evidence table with each value linked to its atom, the card timeline, why-not, asks and next steps with playbook-id chips, and a "Download card.md" button that fetches `GET /runs/{id}/card.md` with the token.
- **i. Receipt and replay.** Hashes, model and GGUF SHA-256, prompt and schema hashes, agent-trace chain status; "Replay" button showing the exit code and its meaning, and the first divergent artifact on failure. Built: full hashes from `GET /receipt` (verdict hash, card hash, verdict.json digest, agent-trace head) and `GET /run-manifest` (commit and dirty flag, config, uv.lock and calibration hashes, model, GGUF, prompt, schema and cassette hashes, step statuses); the chain status from `GET /agent-trace` ("chain intact, n lines" or "chain broken"; "AI off: no agent trace"). "Replay" posts `POST /replay`, then polls `GET /replay` every 2 s while queued or running, and shows the exit code, `meaning` with a one-line explanation, the first divergent artifact, environment drift and the replay checks, in an `aria-live` region.

### 5.3 UX rules

1. `INCONCLUSIVE` and `NO_FAULT` get the same prominence as `CONFIRMED`; no view turns an abstention into a "best guess".
2. Every number in the card, evidence, trials and summary links to its atom (`/evidence/{atom_id}` drawer showing the row and its `refs`). Numbers that are verdict fields (fused score, V, margin, q̂) link to the field and a one-line definition.
3. Confidence is shown as level + set + "k of n mandatory trials passed", never as a probability; practitioners find numeric confidences hard to interpret ([verified_agents §Q6][va-q6]). The verdict has no field that marks a trial mandatory, and adding one would change `verdict_hash`, so the console reads the run's own `config.lock.json` (`GET /runs/{run_id}/config-lock`): the mandatory set is `causentra.mandatory`, plus T10 for a proposal-origin root, less `causentra.trials.disabled` (the `mand_ok` rule of [09 §3.9](engines/09-causentra.md)). This counts artifact values for display and decides nothing. When the lock does not load, the banner falls back to "k of n trials passed" and says why.
4. AI provenance is always visible: AI mode, which candidates came from proposals, rejected proposals and reasons, model and GGUF hash, "replayed from cassette" when applicable. Built: the run view's AI provenance panel reads `run_manifest.ai` and the verdict's `proposals_accepted` and `proposals_rejected`.
5. Missing telemetry is visible: sources map, `untestable` trials with reasons, asks. Built: the case list and the run view's telemetry panel show each source as present or "missing" (from `GET /cases/{dataset}/{case_id}`).
6. Colours never carry meaning alone; status uses text and shape as well.
7. The console has no route to answer keys or injection times and does not display `case_manifest.t_alert_hint_ns`.

### 5.4 Accessibility

WCAG 2.1 AA as the target: text contrast ≥ 4.5:1; every control reachable and operable by keyboard with a visible focus ring; semantic landmarks and table headers; `aria-live="polite"` for run progress and live alerts; charts and the graph have table alternatives; `prefers-reduced-motion` disables animations; buttons have text labels.

Built: colour tokens on `:root` in `console/src/styles.css`. The light theme is white and green (`--bg #FFFFFF`, `--brand #00AE42`, `--brand-strong #00873A`, status `--ok`, `--warn`, `--bad` and `--info` with weak fills); the dark theme uses `--bg #0E1110` and `--brand #2CD36B`. Dark follows `prefers-color-scheme` unless the person picks light or dark (§5.6). Measured contrast: every text pair is at least 4.5:1 in both themes. Green text on tinted surfaces uses `--link` (`#007A34`, at least 4.8:1), because `--brand-strong` is 4.35:1 on `--surface`. The light focus ring uses `--brand-strong`, because `--brand` on white is 2.94:1, under the 3:1 non-text minimum. Status chips put the word in `--text` on a weak fill, with a coloured shape and border. The layout works down to 360 px: under 760 px the case table and the ranked table become one card per row, other tables scroll inside their frame, drawers become full-screen sheets, and touch targets are at least 44 px. A skip link leads to `main`.

### 5.5 Console tests

- `pnpm -C console check` = `tsc --noEmit`, `eslint`, `prettier --check`, `vitest run`.
- Vitest + Testing Library on gateway responses of three AI-off `synth` runs and one AI-on run recorded with the scripted `fake` provider (not model output; `console/src/fixtures/README.md`) (`console/src/fixtures/`, captured from a local gateway, served by the fetch stub `src/test/gateway.tsx`): status banner for `CONFIRMED`, `INCONCLUSIVE` and `NO_FAULT`; trial badges; atom links open the right row. Also: the live view (`Live.test.tsx`: the receiver-off text and no live calls, 503 `live_disabled`, the status tiles, one panel per RED signal and the table, the event stream's headers with `Last-Event-ID` and skipped step events, the runs list and Diagnose now behind its confirmation); mandatory trials from the config lock and the fallback without it; AI provenance and sources; progress from the event stream (step events, `done`, polling when the stream is refused); the shell (navigation, health chip, theme switch); the Connection screen (bearer header, 401 and no-gateway routing, URL validation); and sections d–i (`RunSections.test.tsx`): graph model and table, panel choice, artifact marks and the ECharts 6 option, card cite chips and narrator line, claim matrix, proposals panel, receipt hashes, chain status and the replay flow. Cytoscape and ECharts need a canvas, which jsdom lacks, so `src/test/setup.tsx` replaces the two chunks with stand-ins and their inputs are tested directly.
- **Fixture mode** (`veyltrace_gateway.fixtures`). `python -m veyltrace_gateway --fixtures [DIR]` serves the same captured responses (default `api.fixtures_dir` = `console/src/fixtures`), so a demo or a browser smoke test sees exactly what the unit tests see. It answers health (`reachable` null, live off), datasets, the case page and run list of each dataset that has a `cases-<dataset>.json` / `runs-<dataset>.json`, a case manifest per folder with a `case.json`, and per run folder (`status.json`) the run status, every artifact file the folder holds (`verdict`, `card`, `alert`, `graph`, `onsets`, `changes`, `receipt`, `run-manifest`, `config-lock`, `proposals`, `agent-trace` and a recorded `GET /replay`), its `series-<service>-<signal>.json` files on `/series`, and `evidence` (paged and filtered like the real route) with single atoms. `POST /runs` answers 200 with the fixture run of that dataset, case and AI mode, otherwise 409 `fixtures_read_only`; a run artifact the folder lacks is 404 `artifact_missing`, and `POST /replay` and the live routes do not exist. It has no job runner and no OTLP receiver and writes nothing. Every file is validated at start-up against the generated contract models and the API envelopes, so a fixture that drifted from the contracts stops start-up (exit 4). The guards of §3.6 apply unchanged.
- Optional Playwright smoke test against the gateway in fixture mode, run locally, not required in CI. Not built: the spec and the Playwright dev dependency are not added yet.

### 5.6 Connection, token and theme

The console finds its gateway at runtime. It uses the origin saved on the Connection screen, else the build-time `VITE_GATEWAY_ORIGIN`, else the page's own origin, which is what the gateway-served console and the desktop app use. A saved access token goes in an `Authorization: Bearer` header on every call and on the event stream, never in a URL. Origin and token live in `localStorage` (`veyltrace.connection`) on that device only. A **Pairing text** field takes the text of the pairing QR code (`{"token", "url", "veyltrace_pair": 1}`, §3.6; the phone's camera app reads it) and fills in the URL and token; nothing in the console scans a code itself. "Test connection" calls `/health` (reachable, version; exempt from auth) and then `/datasets` (token accepted) before anything is saved. Any 401 from the connection in use opens `/connection?reason=unauthorized`. An API answer that is not JSON means no gateway serves that origin, which is the phone app's first start (its own origin serves only the bundled console, so every path returns `index.html`); it opens `/connection?reason=no-gateway`, which asks for an engine address and token. The theme choice (`light`, `dark`, or `system`, the default) is saved as `veyltrace.theme` and applied as `data-theme` on `<html>` before the first render. These two keys are the console's only runtime state.

## 6. Configuration — `config/gateway.yaml`

Every key the gateway and its MCP server read is required (no hidden defaults).

| Key | Default | Unit | Rationale |
|---|---|---|---|
| `api.host` / `api.port` | `127.0.0.1` / 8000 | — | loopback (§3.6) |
| `api.cors_origins` | `[http://127.0.0.1:5173]` | — | Vite dev server; also the origins the Origin guard accepts on POST (§3.6) |
| `api.app_origins` | `[tauri://localhost, http://tauri.localhost, https://tauri.localhost]` | — | a priori; Tauri 2 phone webview origins, added to CORS only while the bearer token is on (§3.6) |
| `api.console_dist` | `console/dist` | path | §3.6; relative to the config directory's parent; `--console-dist` overrides; `null` serves no console |
| `api.allowed_hosts` | `[127.0.0.1, localhost, "[::1]"]` | — | a priori; Host-header allowlist while bound to loopback (DNS rebinding, §3.6); lower case, no port; a non-loopback (forwarded) name turns the bearer token on |
| `api.auth_required` | `false` | bool | require the bearer token on loopback too; a non-loopback bind or a forwarded name in `api.allowed_hosts` always does (§3.6) |
| `api.tls_cert` / `api.tls_key` | `null` / `null` | path | optional HTTPS, both or neither; relative paths under `${VEYLTRACE_DATA}` (§3.6) |
| `api.series_max_points` | 2,000 | points | a priori; chart size |
| `api.page_limit_max` | 1,000 | rows | a priori |
| `api.evidence_limit` | 200 | rows | a priori; the evidence route's default page (§3.2) |
| `jobs.workers` | 1 | jobs at a time | RAM and single LLM slot; one worker thread, one worker process at a time (§2); any other value is refused |
| `api.events_poll_s` | 0.2 | s | a priori; how often `/runs/{run_id}/events` checks its job |
| `api.health_probe` | `true` | bool | §3.2; `false` reports `ai.reachable` as null |
| `api.health_probe_timeout_s` | 2 | s | a priori; connect and read timeout of the probe's GET, at most 60 |
| `api.health_probe_ttl_s` | 30 | s | a priori; how long one probe answer is reused |
| `api.fixtures_dir` | `console/src/fixtures` | path | §5.5; what `--fixtures` serves without a directory; relative like `api.console_dist` |
| `jobs.default_ai_mode` | `off` | enum | AI on is opt-in; `record` makes an unreachable model runtime degrade `/health` (§3.2), `replay` does not (it reads cassettes) |
| runs root | `runs/` | path | 02 §4.1; read from `config/core.yaml` `paths.runs`, not a gateway key, so the gateway reads the root `run_case` writes (X-04) |
| `live.enabled` | `false` | bool | only on the demo laptop |
| `live.otlp_host` / `live.otlp_port` | `127.0.0.1` / 4319 | — | a priori; not the Collector's own 4318 |
| `live.max_body_mb` | 16 | MiB | a priori |
| `live.buffer_minutes` | 30 | min | 02 §5.1 windows + margin |
| `live.buffer_max_mb` | 512 | MiB | a priori (*estimate*); Arrow bytes, not RSS; a batch over the cap is refused |
| `live.future_tolerance_s` | 300 | s | a priori; a batch more than this ahead of the wall clock is refused (X-10) |
| `live.receiving_s` | 60 | s | a priori; `/health` `live.receiving` while the last OTLP batch is at most this old (X-10) |
| `live.snapshot_before_min` | 20 | min | 02 §5.1 baseline start |
| `live.settle_s` / `live.manual_settle_s` | 120 / 0 | s | a priori; trade-off with the 5-minute demo target (§8). The watcher's snapshot ends `settle_s` after the breach start; "Diagnose now" uses no settle (fixed, no key) |
| `live.system` | `ob` | enum | 03 §2.1 `system`; the watcher's provisional manifest for `detect_alert` and the entry hints of `/live/series` |
| `live.events_max` | 1,000 | events | a priori; the live event log `/live/events` replays after `Last-Event-ID` |
| `live.ai_modes` | `[off, record]` | list | §3.4; only `[off]` or `[off, record]` are accepted; with `live.enabled`, `record` makes an unreachable model runtime degrade `/health` (§3.2) |
| `watcher.interval_s` / `watcher.cooldown_s` | 10 / 900 | s | a priori; runs only when `live.enabled` |
| `mcp.transport` | `stdio` | enum | §4; `stdio` (local agents) or `streamable-http`; `--transport` overrides |
| `mcp.diagnose_timeout_s` | 600 | s | a priori; covers a CPU AI run (§8); how long a tool call waits for its run or replay |
| `mcp.http_host` / `mcp.http_port` | `127.0.0.1` / 8001 | — | a priori; streamable HTTP listener, loopback only (no auth); `--port` overrides |
| `mcp.gateway_url` | `http://127.0.0.1:8000` | URL | the local gateway that holds the live buffer for `diagnose({window_min})`; a loopback http(s) origin only |
| `mcp.poll_s` | 1 | s | a priori; how often a live diagnose asks that gateway for its run's state |
| `mcp.max_claims` | 8 | claims | a priori; claims per `verify_hypothesis` call (the library has 10 predicates) |
| `mcp.gateway_timeout_s` | 30 | s | a priori; one HTTP request from the MCP server to `mcp.gateway_url` (never through a proxy); the live run itself is polled every `mcp.poll_s` up to `mcp.diagnose_timeout_s` |

## 7. Determinism, isolation and safety

- The gateway is not analysis code: it may read the clock. On `main` it does so for the buffer's future limit and "seconds since the last batch", and for the "Diagnose now" click time; retention uses the newest data time, not the clock. The only clock value that enters analysis is the live trigger time, and it enters as a recorded file (`snapshot.json`) hashed into the case inputs, so live verdicts replay like offline ones.
- The gateway imports `veyltrace_llm` ([02 §9](02-architecture.md#9-cross-cutting-rules)) only for the health probe (`veyltrace_gateway.probe`): its settings, localhost guard and stdlib transport, for one GET that sends no prompt. The probe reads the monotonic clock for its cache age. All LLM calls happen inside Relentra and Causivra during runs.
- It writes only snapshots and `index/live.json` under the data root; run directories are written by `run_case` in the job's worker process (§2), and replay reports stay in memory. It has no Kubernetes or Docker client.

## 8. Performance budget

| Item | Budget | Basis |
|---|---|---|
| Artifact GET (p95) | < 200 ms | target, a priori; files are small JSON/Parquet |
| OTLP ingest throughput | measure at X-10 | no source quantifies a Python OTLP receiver ([sm §A3][sm-a3]) |
| Live buffer | ≤ 512 MB | config cap |
| Live end-to-end, AI off | detection ≈ 20–60 s after onset (10 s buckets × `slo.persist_steps`, plus the 10 s watcher interval) + settle 120 s + snapshot ≤ 5 s + deterministic path ≤ 30 s ([02 §9](02-architecture.md#9-cross-cutting-rules)) ≈ 3–3.6 min | *estimate*; M3 target ≤ 5 min. "Diagnose now" skips detection and the settle |
| Live end-to-end, AI on, CPU | add Relentra ≤ 180 s and narration ≤ 60 s ([08](engines/08-relentra.md), [10](engines/10-causivra.md)) ≈ 7–8 min | *estimate*; exceeds the 5-minute target, hence the AI-off run first; the M3 target is AI-off only, and the AI-on result is shown on the split or cassette demo ([02 §10](02-architecture.md#10-deployment-shapes)) |

**Responsiveness while a job runs (#685).** Measured on 4 Dec 2026, one-off, on the dev laptop (Windows 11, 24 logical CPUs). The numbers depend on the machine and are not a paper result. Command: `uv run python scripts/explain/gateway_load.py --label <label> --repo <checkout> [--spans 200]`. "Before" is a v1.0.0 checkout (jobs in the gateway process); "after" is this change (jobs in a worker process).

- **Setup.** A live gateway, AI off, watcher every 2 s. Every 0.1 s it receives one OTLP/JSON trace batch of two services, with 20 spans each (light, 400 spans/s) or 200 spans each (heavy, 4,000 spans/s).
- **Phases.** 45 s of warm-up, 30 s idle, then a busy phase: synth-01 to synth-05 (AI off) and two replays of each, one after another.
- **Measured.** Every OTLP request, as the sender saw it. Every watcher check (`last_check_ms`, from the monotonic clock, whose step on Windows is about 16 ms). A `/live/status` poll every 0.25 s. Values are p50 / p95 / max.

| Load, phase | OTLP request, before → after (ms) | Watcher check, before → after (ms) | `/live/status`, before → after (ms) |
|---|---|---|---|
| light, idle | 36 / 54 / 88 → 32 / 46 / 79 | 15 / 16 / 32 → 8 / 16 / 16 | 18 / 26 / 39 → 14 / 26 / 37 |
| light, busy | 43 / 160 / 229 → 33 / 47 / 80 | 16 / 47 / 47 → 16 / 16 / 16 | 18 / 43 / 95 → 16 / 27 / 33 |
| heavy, idle | 33 / 58 / 156 → 34 / 60 / 173 | 102 / 140 / 157 → 109 / 125 / 125 | 17 / 47 / 100 → 18 / 57 / 126 |
| heavy, busy | 59 / 273 / 558 → 37 / 59 / 293 | 188 / 422 / 422 → 165 / 203 / 235 | 18 / 148 / 252 → 17 / 114 / 187 |

- **What changed.** During an analysis the gateway now answers OTLP about as fast as when idle (heavy-load p95 59 ms, against 273 ms before). The heavy-load watcher checks stay within about 2× of idle (before: 3×). Part of the busy-phase check time is the larger buffer by then: the buffer grows through the session in both arms.
- **No failures.** No request failed in either arm.
- **The trial's stall is not reproduced here.** Synth runs are small (about 1.5 s each, much of it in C code that releases the GIL), so they do not reproduce the trial's 13 s checks. Those came from a live run that spent 25 min in Python.
- **The cost.** The busy phase took longer after the change: 34.5 s against 18.8 s (light) and 31.8 s against 24.6 s (heavy), for 15 jobs. A worker sends its first step event about 0.8 s after it starts, and a whole synth-01 run takes 2.6 s in a worker against 1.4 s warm in process.

**The analysis stall (#685).** A worker process keeps the gateway responsive, but a run can still take too long; the live profile (§3.4) fixes the trial's case.
- **Setup.** Measured on 4 Dec 2026, one-off, on the trial laptop, with `run_case` and AI off. The snapshot is the trial's no-fault window (case `47691f704b23`), whose OpenTelemetry SDK self-metrics arrived 132 µs apart. Both runs read the same snapshot copy.
- **Without the profile** (a config copy without `profiles/`, which is v1.0.0's behaviour): 1,259.9 s end to end, 1,257.6 s of it in Anomara. Other checks ran on the laptop at the same time; in the trial's gateway, the same window ran for more than 25 min.
- **With the live profile:** 5.0 s end to end, 0.64 s of it in Anomara. No series was over the cap.
- **Same answer.** Both runs say NO_FAULT, which is right for that window. Of the 2,392 `anomalies` rows, 4 differ: the BOCPD scores of the four SDK series the floor moves, below threshold in both runs. Evidence, slate and card are identical. The lock and the run id differ, as they must.
- **Replay.** `veyltrace replay` of the profile run's receipt exits 0, with R1–R8 ok.

## 9. Gateway tests

- Contract tests: every artifact route returns JSON that validates against the generated schema, on synth fixtures.
- OpenAPI drift test (§3.5).
- OTLP round trip (`tests/integration/test_explain_live.py`): OTLP/JSON requests → receiver with the test stub converter → buffer → "Diagnose now" → snapshot → runs queued with `dataset = live`. Until the `otlp_live` adapter lands (#508) the test checks that the runs fail at the adapter; protobuf requests built with `opentelemetry-proto` (`packages/gateway/tests/test_live_protobuf.py`): a protobuf request decodes to its JSON mapping, protobuf and JSON bodies buffer identical rows through the real converter, protobuf responses (full and partial success), malformed protobuf is 400.
- Watcher, series and events (`packages/gateway/tests/test_live_watcher.py`): synthetic span streams without a breach (no alert) and with one (alert at the breach start, settling until `live.settle_s` of data, snapshot with `trigger: watcher` and the settled window, two runs queued, events in order); the wall-time settle fallback without the adapter; the cooldown (a second breach inside it is held, one after it fires); a failing detector reported in `last_error`; the thread running only with `live.enabled`; `/live/series` signals, thinning and 422; the event log's ids, bound and `Last-Event-ID` resume; live run step events forwarded.
- Idempotent `POST /runs`; 404 on malformed ids (path traversal attempts).
- Worker processes (`packages/gateway/tests/test_jobs.py`, #685). Real synth runs and replays go through child processes. One test patches `run_case` in the test process, which the child cannot see, and still gets the run, with the same step events and the same bytes in every file as the same run in process. The other tests cover:
  - a worker that dies (its exit code in the job's error);
  - stray output on the pipe, which is skipped;
  - `close`: the running child is killed, the running and queued jobs end cancelled, the queued job never starts, and a later submit fails at once;
  - the app's shutdown closing its runner;
  - the worker exiting at once, with no receipt written, when its stdin closes mid-run;
  - a run that asks git for its code commit, as every gateway run does, finishing (on Windows it hung before the worker gave git the null device as stdin);
  - the refusal of a missing or unknown request;
  - the `-I` command line;
  - the plan encoding (paths, JSON, a lock-built config; anything else refused).

  Tests that patch `run_case` or the replay entry point run the same requests in process through `veyltrace_gateway.testing.InlineWorker`. `test_security.py` checks the worker's thread pins next to the gateway's.
- Health (`packages/gateway/tests/test_probe.py`): the probe's cache and background thread. `degraded` only when the defaults need the model: default AI mode `record`, or live on with `record` (never for `replay`). Otherwise `ok` with `ai.reachable` false and a `reason`; `reason` is null once the runtime answers.
- Security and serving (`packages/gateway/tests/test_security.py`): the bearer token (health exempt, 401 envelope, CORS preflight with `Authorization`), the token file (hash only, rotation, malformed file), `--allow-lan` without a token exits 4, TLS keys passed to uvicorn, the Host allowlist, the served console (SPA fallback, content types, traversal, missing `dist`), `pair` (stored hash, QR payload, no token in a URL) and the thread pins. The build stamp is covered in `packages/core/tests/test_pipeline.py` and `tests/test_stamp_build_commit.py`.
- MCP (`packages/gateway/tests/test_mcp.py`): an in-process MCP client (the SDK's `Client` on the server object) calls `diagnose` and `get_receipt` (with replay, exit 0) on synth, and the finished run is reused. `verify_hypothesis` writes the derived run next to its source with an external `proposals.json`, leaves every source file's hash unchanged, reports `holds` for every claim-pass candidate and reuses the derived run. It rejects unknown services, a `subject` key, out-of-range args, unknown signals and unknown `other_service` without writing a run directory, and the input schema refuses unknown predicates, fault classes, derived source ids and malformed ids. Also covered: the live path against a fake gateway and the HTTP client (URL, header token, error envelope, unreachable gateway), the `mcp.*` key checks, and the stdio entry point launched as a subprocess (tools listed, a refused call).

## 10. Tasks and milestones

| ID | Scope | Milestone |
|---|---|---|
| X-00 | empty gateway app with `/health`; console Vite scaffold; `pnpm -C console check` passes | M0, 3 Nov |
| X-04 | gateway v0: case, run and artifact routes; job runner; OpenAPI → TS | M2, 15 Nov |
| X-05 | console v0: case list, run view (status, candidate set, ranked table, evidence) | M2 — "console shows a verdict" |
| X-10 | live: receiver, buffer, snapshot, watcher; console live view, graph, timeline, receipt view. The watcher, protobuf bodies, `/live/series`, `/live/events`, the console live view (status tiles, RED charts, event feed, live runs and "Diagnose now", §5.2) and the console graph, timeline and receipt view were built for v1.0.0 (#679) | M3, 22 Nov — injected fault → AI-off verdict on screen ≤ 5 min |
| X-12 | MCP server: `diagnose`, `verify_hypothesis`, `get_receipt` over stdio or loopback streamable HTTP. Cut to v1.1 ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md)), then built for v1.0.0 (#679) | v1.0.0 |
| X-13 | demo script, 3-minute video, console polish; script and rehearsal runbook in [06-live-demo](06-live-demo.md) | M4 |

## 11. Open questions

| # | Question | Default |
|---|---|---|
| OQ-1 | CCR: gateway envelopes (`run_request`, `run_status`, `case_summary`, `dataset_summary`, `health`, `live_status`, `replay_report`, error) are not 03 contracts, yet the console may only use types from `contracts/generated/ts` | *Resolved in 03 §14 (2026-10-30):* API types come from `packages/gateway/openapi.json` via `scripts/gen_contracts.py` into `contracts/generated/ts/api/`, under the same change process after M1 |
| OQ-2 | CCR: 03's catalog lists the gateway only for `verdict` and `receipt` and the console only for `card`, but the run view needs `alert`, `slate`, `proposals`, `agent_trace`, `evidence`, `graph.*`, `signal_cube.series`, `onsets`, `changes`, `run_manifest` | *Resolved in 03 §1 (2026-10-30):* the gateway and console may read every run artifact for display and never write them |
| OQ-3 | CCR: `verify_hypothesis` needs an external proposal and a derived run directory outside the `run_id` rule | *Resolved 2026-11-29 (X-12, #679), no CCR needed:* `proposals.mode = external` is in 03 §9.1, and the derived run id `<run_id>-x<12 hex of the proposal hash>` was already in 02 §4.1 and `veyltrace_core.ids` (the run id pattern accepts it). The derived run directory is `runs/<dataset>/<case_id>/<run_id>-x<12 hex>/`, next to its source run, restarted from `faultloom` with the source's locked config and AI off (§4) |
| OQ-4 | The requested `verify_hypothesis(service, fault_class, predicates[])` has no case reference | *Resolved (X-12, #679):* `run_id` of a finished base run is a required input; a derived run is never a source |
| OQ-5 | `detect_alert` scans the whole buffer every 10 s; its cost on 30 min of spans was unmeasured | *Measured 29 Nov 2026, one-off on the dev laptop* (machine-dependent, not a paper result) with `uv run python scripts/explain/oq5_watcher_cost.py` (synthetic two-service span streams, no breach, 5 calls per rate, the call `last_check_ms` times): 30 min at 1 trace/s (3,600 spans) 36–104 ms, at 5 traces/s (18,000 spans) 57–77 ms, at 20 traces/s (72,000 spans) 228–262 ms per call, under the 1 s bound, so the watcher calls it as is (after an alert it passes only the data from the cooldown's end minus the baseline). Not measured on the lab's real stream; `live_status.watcher.last_check_ms` shows it live |
| OQ-6 | `snapshot.json` field names are described as "snapshot id, trigger time" in engines/01 | `snapshot_id`, `t_trigger_ns`, `trigger` (written by `veyltrace_gateway.snapshot`); Observe's `otlp_live` adapter (#508, open) confirms them |
| OQ-7 | ~~Can the Collector in kind reach a gateway bound to Windows loopback through `host.docker.internal`?~~ | *Resolved 2026-11-24 (#489), measured:* yes. Docker Desktop 29.8.2 (WSL2) forwards `host.docker.internal:4319` from the kind pod to the gateway on Windows `127.0.0.1:4319`, with the default `live.otlp_host` and no `--allow-lan`. With `lab/up.py --profile ob --live-export` and Online Boutique running, `/health` showed `live.receiving: true` in every sample over 5 min, and it turned false 60 s after `up` ran again without the flag. The WSL2 and `--allow-lan` fallbacks were not needed |
| OQ-9 | `veyltrace replay` of a derived `verify_hypothesis` run re-runs Relentra's step instead of writing the external proposals, so it would report a hash mismatch | Open. Until Causivra's replay passes the run's own `proposals.json` as external proposals for a derived run id, `get_receipt` refuses `replay: true` on a derived run (`replay_unsupported`, §4); the receipt itself is served |
| OQ-8 | Live demo with AI on cannot meet ≤ 5 min on a CPU-only laptop (§8) | *Resolved in 02 §10 and 07 M3 (2026-10-30):* the ≤ 5 min target is AI-off; the AI-on result is shown on the split or cassette demo |

[sm-a1]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a1-opentelemetry-in-2026-collector-distributions-otlp-ingestion-in-python-semantic-convention-stability-profiles-ebpf-obibeyla-minimal-footprint
[sm-a3]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a3-streaming-vs-batch-one-engine-for-offline-benchmark-cases-and-a-live-sliding-window-queue-options-at-small-scale
[sm-a5]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a5-backendapi-and-ui-choices-for-a-small-team-2026
[sm-b1]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#b1-the-20252026-ai-rca--ai-sre-landscape-claims-pricing-openness-evidence-of-accuracy-practitioner-complaints
[sm-b2]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#b2-what-gap-can-an-open-reproducible-verifier-backed-rca-engine-credibly-own
[va-q2]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/verified_agents_local_llms.md#q2-verification-and-guarding-patterns-what-evidence-shows-they-improve-accuracy-or-trust
[va-q6]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/verified_agents_local_llms.md#q6-calibration-and-abstention-for-rca--aiops
