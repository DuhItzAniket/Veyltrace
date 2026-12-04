# 01 · Infralume — ingest any source into one canonical telemetry store and scrub leakage

> Status: built (O-01, O-07 converter, `otlp_live` and `veyllab`, O-08, O-09), checked against the code at `results-code-v1`; the `veyllab` adapter was added for v1.0.0 (#679) · Lane: Observe · Master: [docs/02-architecture.md §6.1](../02-architecture.md), §4 (step 0), §5.1 · Contracts: [docs/03-contracts.md §2.1–2.5](../03-contracts.md) · Last updated: 2026-11-29

## 1. Purpose and scope

Infralume is the only engine that touches raw data. It reads one case from a benchmark folder, a lab capture or a live snapshot, and writes the canonical tables every other engine reads, over the **full available time span** (pipeline step 0; no windows exist yet). It is also the leakage firewall (P7): after Infralume, no artefact may carry a folder name, an injection label or a fault-injection attribute. The one deliberate exception is the alert hint `t_alert_hint_ns`, written only under the oracle or live protocol and read only by core's alert step (§3.7).

**In scope**

- Adapters: `rcaeval` (RE1, RE2, RE3) and `nezha` are built. `otlp_live` is built (#508, O-07), for the live demo. `veyllab` is built (#679, for v1.0.0; it had been moved to v1.1 on 23 Nov 2026), so packaged VeylLab captures ingest; no committed result uses one (the VeylLab experiments stay "not run" at `results-v1`). `fse26_tt` is cut (07 §1.1 cut item 2): no module, adapter or fetcher.
- The dataset fetchers behind `veyltrace data fetch <name>` (`rcaeval`, `nezha`).
- Canonical table construction, service-name normalisation, the span error-status rule.
- Leakage scrubbing, the opaque `case_id`, the `sources` map.
- The alert hint: `t_alert_hint_ns` (null under the detected protocol) and `hint_source` in `case_manifest`.
- Robustness hooks (O-09): `sources.drop`, the change-event overlay used by RCAEval-C (§3.10), and the config key `alert.shift_s`, which core's alert step applies.
- The OTLP → canonical converter library for the gateway and `veyllab` (§3.9), built under O-07 (#24).

**Out of scope**

- Choosing `t_alert` and the windows: core's alert step writes `alert.json` (03 §2.6), using Anomara's `detect_alert` under the detected protocol ([03-anomara §3.8](03-anomara.md)).
- Synthetic cases: the `synth` adapter (dataset `synth`) lives in `veyltrace_core.synth` and writes canonical tables and `case_manifest` directly ([02 §6.1](../02-architecture.md)); it registers under the same `veyltrace.adapters` group.
- Any derived signal (rates, quantiles, templates): Signalyth.
- Clock alignment: Causync. Infralume writes source times as given.
- Answer keys. Infralume never writes root-cause service, fault class or injection parameters anywhere, and never reads files under `bench/` or `lab/` ([02 §9](../02-architecture.md), rule 3).

## 2. Inputs and outputs

**Inputs**

| Input | Read by | Notes |
|---|---|---|
| Raw case folder or capture under `${VEYLTRACE_DATA}` | adapter only | located through the private index `${VEYLTRACE_DATA}/index/<dataset>.json` (`case_id → relative path`; one file per dataset id, e.g. `re2-ob`, `nezha-tt`), written by the fetcher, or by the gateway for `live` (#24); `veyllab` needs none, as its folder names are opaque capture ids (§3.3); never copied into a run directory |
| `config/infralume.yaml` | all steps | §4 |
| Optional events overlay file under `${VEYLTRACE_DATA}/overlays/` | §3.10 | written by the RCAEval-C generator (O-13); path given through `events.overlay_path` |

**Outputs** (all fields from [03 §2.1–2.5](../03-contracts.md); writers from `veyltrace_core.io` sort and stamp versions)

| Artefact | Fields written |
|---|---|
| `case_manifest.json` | every field in 03 §2.1: `schema_version`, `case_id`, `dataset`, `system`, `t_alert_hint_ns?`, `hint_source`, `data_start_ns`, `data_end_ns`, `sources`, `services`, `inputs`, `adapter`, `scrub` |
| `telemetry/metrics.parquet` | `t_ns, service, component, name, metric_type?, attrs_json?, value, unit?, source_system` |
| `telemetry/logs.parquet` | `t_ns, service, component, severity?, body, trace_id?, span_id?, attrs_json?` |
| `telemetry/spans.parquet` | `trace_id, span_id, parent_span_id?, service, component?, operation, kind, start_ns, end_ns, status, status_code?, attrs_json?` |
| `telemetry/events.parquet` | `t_ns, entity, kind, source_system, detail_json, actor?` |

A source that is absent or dropped is written as a schema-valid table with zero rows, and its flag in `sources` is `false`. Downstream engines must not be able to tell "absent" from "dropped".

## 3. Algorithm

### 3.1 Two phases

1. **Convert (first time per case).** Adapter reads raw files, builds canonical tables, normalises names, scrubs, and writes them to the cache `${VEYLTRACE_DATA}/cache/<dataset>/<case_id>/<key>/`. This phase is excluded from the 30 s budget ([02 §9](../02-architecture.md)); its own target is ≤ 10 s per RE2 case (O-01).
2. **Materialise (every run).** Copy cached tables into the run directory, apply `sources.drop` and the events overlay, ask the adapter for the alert hint (kept only when `alert.protocol` is `oracle` or `live`, §3.7), write `case_manifest.json`. Tables cover the full available span; core's alert step then writes `alert.json`.

**Cache key.** `<key>` is the first 16 hex of the hash of: the adapter name and version, the convert config sections (`normalise`, `rcaeval`, `scrub`, `status`, and `nezha` when the config has it; `scrub.rules_version` is covered through `scrub`) and the `<major>.<minor>` of the four telemetry contracts, so a contract minor bump is a cache miss (#349). A changed key forces re-conversion. `sources` and `events` act at materialise and are not in the key; neither is `duckdb`, which ingest does not use at all (§5). The key does not cover the raw files' bytes: after a re-fetch that changes a case, delete its cache directory or bump the adapter version.

**Cache entry.** The four tables after normalisation and scrubbing, plus `case.json` (system, sources, inputs, adapter, scrub counts), written last: an entry without it, or one that cannot be read, is converted again. The hint is never cached. An adapter with `cacheable = false` (`synth`) is converted on every run, and so is every case of a run with `RunContext.convert_cache = False` (`veyltrace replay --full`, which re-hashes the raw inputs; the cache is then neither read nor written, [10 §3.9](10-causivra.md)).

### 3.2 Opaque `case_id`

`case_id` = first 12 hex of SHA-256 of the **canonical case key** (03 §1). The canonical key is layout-independent, so the same case gets the same ID whichever mirror was downloaded:

| Adapter | Canonical case key |
|---|---|
| `rcaeval` | Hugging Face case name `{release}{system}_{service}_{fault}_{rep}`, lowercase, e.g. `re2ob_checkoutservice_cpu_1` (the HF directory name). A Zenodo path `RE2/RE2-OB/<svc>_<fault>/<rep>` is converted to the same string. One mislabelled Zenodo folder (RE3-TT `ts-route-service_f6`, really F3) is relabelled first, so both mirrors give one id. |
| `nezha` | `nezha-{system}-{date}-{index}` (index = 0-based order of the fault in the day's fault list, by `inject_time`), e.g. `nezha-ob-2022-08-22-0` |
| `veyllab` | the capture id (32 random hex characters set by the lab packager, already opaque) |
| `otlp_live` | the snapshot id written by the gateway |

The canonical key encodes ground truth for RCAEval (the folder name is the label, [rcaeval_facts §Dataset layout][rf-layout]). It exists only inside the adapter and the private index. `case_id` hides it from engines; it is not a secret against a deliberate brute-force over 735 names, and it is not meant to be.

### 3.3 Adapters

Each adapter is a class in a module under `veyltrace_infralume.adapters`, registered under the entry-point group `veyltrace.adapters`, and implements core's `Adapter` protocol: `name`, `version`, `datasets` (patterns of the dataset ids it reads), `cacheable`, `resolve(dataset, case, data_root) -> CaseRef` (`case` is a `case_id` or a canonical key), `list_cases(dataset, data_root)`, `convert(ref, cfg) -> CanonicalCase` and `alert_hint(ref) -> tuple[int | None, str]` (`t_alert_hint_ns`, `hint_source`). Registered: `rcaeval` (`re1-*`, `re2-*`, `re3-*`), `nezha` (`nezha-*`), `otlp_live` (`live`) and `veyllab` (`veyllab-*`). `veyltrace_core.synth` registers the `synth` adapter in the same group (§1).

**`rcaeval`** — layouts from [rcaeval_facts §Dataset layout][rf-layout]. Detect layout by its metrics file: HF Parquet (`metrics.parquet`), tried first, or Zenodo CSV (`simple_metrics.csv`, else `data.csv` for RE1); `rcaeval.layout` can force one. A case directory with no metrics file of the wanted layout is rejected (`unsupported_format`). The figshare JSON layout is not supported.

| Raw | Canonical mapping |
|---|---|
| metrics, wide (`time` + one column per `{service}_{metric}`) | Unpivot. Split the column name at the **first** `_`: prefix → service (normalised, §3.4), remainder → `name` (e.g. `cpu`, `mem`, `diskio`, `socket`, `workload`, `error`, `latency-50`, `latency-90`). `t_ns = time` rounded to whole seconds `× 10⁹`. Every other column whose name starts with `time` is skipped (the duplicate `time.1`). A column with no `{service}_` prefix is not a service metric: dropped and logged. Drop NaN and ±inf points (never forward-fill; RCAEval stores unobserved points as NaN). `unit`: `mem` → `bytes`, `latency-*` → `s`, others null (CPU unit is unverified). `metric_type` and `attrs_json` null (not published). `source_system = prom` (data came from Prometheus queries, [rcaeval_facts §Metric step and windows][rf-step]). Default table: `simple_metrics` / HF `metrics.parquet`; raw Zenodo `metrics.csv` is not read. |
| logs (`timestamp`, `container_name`, `message`, optional `level`, `pod_name`, `req_path`, …) | `t_ns = timestamp` in ns, the epoch unit read from the column's magnitude (s, ms, µs or ns): the Hugging Face mirror stores Unix **seconds** (checked on RE2-OB/SS/TT and RE3-OB, O-01), not the nanoseconds the notebooks show. A null `message` becomes an empty `body` (the line still counts). service from `container_name`; `component = pod_name` normalised if present, else service. `severity` from `level`, trimmed and lowercased (map `warn/warning→WARN`, `err/error→ERROR`, `critical/fatal→FATAL`, `debug→DEBUG`, `info→INFO`, `trace→TRACE`, else null). `body = message` unchanged (multi-line stack traces stay in one row). `req_path` and other unknown columns → `attrs_json`. The dataset's own `cluster_id` and `log_template` columns are dropped: Signalyth mines its own templates. Never use the `time` "HH:MM" string. |
| traces (`traceID, spanID, parentSpanID, serviceName, methodName, operationName, startTime` µs, `duration` µs, `statusCode`) | `start_ns = startTime × 1000` (fallback `startTimeMillis × 10⁶`); `end_ns = start_ns + duration × 1000`. `parent_span_id` = null when NaN or empty. `operation = methodName` if non-empty else `operationName` (TraceRCA convention). `kind = unspecified` (no kind column). `component` = null unless it says more than `service` (e.g. `carts-db`). `status_code` = `statusCode` cast to int32, null if NaN. `status` by §3.5. IDs kept as strings (leading zeros preserved). |
| events | none in RCAEval → zero rows, `sources.events = false` |
| `inject_time.txt` | read **only** by `alert_hint()`: line 1 as integer seconds, `t_alert_hint_ns = seconds × 10⁹`, `hint_source = oracle` (§3.7). No file: null, `none`. Not an integer: the case is rejected (`no_hint`) |

Never opened by the adapter (enforced by an allow-list of readable file names per layout; any other name raises `ForbiddenFile`): `cases.parquet`, `root_cause.txt`, `pod-node-*.csv`, any `*.png`, `*.log`. A header-only `logs.csv` or `traces.csv` means the source is absent ([rcaeval_facts §Data quirks][rf-quirks]).

Hint sanity: if the hint lies outside `[data_start_ns, data_end_ns]` (two RE1-OB cases have broken inject times, [rcaeval_facts §Data quirks][rf-quirks]), Infralume still writes it unchanged and logs a warning (`infralume.hint_outside_span`; not under `detected`, where the hint is blanked). Core's alert step then rejects the case by default (§11, question 8).

**`nezha`** — format verified on the repository at commit `d8140101` (O-08, 22 Nov 2026). `rca_data/<date>/` holds one collection day: `<date>-fault_list.json`, `metric/<pod>_metric.csv` (one row per minute for the whole day), and `log/HH_MM_log.csv`, `trace/HH_MM_trace.csv`, which exist only for the fault's minute and the two after it. Four days, 101 faults: 2022-08-22 and -23 are Online Boutique (56), 2023-01-29 and -30 Train Ticket (45); the system is read from the pod names (`ts-` = Train Ticket). Datasets `nezha-ob`, `nezha-tt`. The fetcher extracts the days to `${VEYLTRACE_DATA}/nezha/src/rca_data/`.

- **Case and slice.** One case per fault-list entry; slice `[t_fault − 12 min, t_fault + 12 min)` clipped to the midpoint between neighbouring faults of the day (mirrors RCAEval's 12 + 12 min shape, [rcaeval_facts §Metric step and windows][rf-step]), so no row belongs to two cases. The index entry of a case is `<day directory>/<index>`.
- **Minute files read.** Every log and trace file of the day named after a minute in `[lo − 1 min, hi + 1 min]`, then filtered to the slice: a file named `HH_MM` holds rows from about 41 s before that minute to 20 s after it, so a fault's last file can hold rows that belong to the next case. On the published data every case ends up with exactly its own three files.
- **Duplicate log rows.** Neighbouring minute files overlap by a second or two: of the 4,175,406 published log rows (4.2 million; 4,175,405 well-formed, see the next item), 24,717 repeat across minute files and 88 more inside one file. Rows of a case that are equal in every column are dropped and logged (§6); spans are de-duplicated by the shared span rule.
- **Malformed rows.** A CSV row with the wrong number of columns is skipped and logged (§6): exactly one row in all published minute files is two lines spliced together, a log row (`2023-01-29/log/10_06_log.csv`, 10 fields where the header has 8). The files hold 8,299,354 rows (8.3 million): 4,175,406 log rows in 303 files and 4,123,948 trace rows in 303 files. Counted on 27 Nov 2026 on the fetched copy of the pinned commit `d8140101`, with Python's `csv` reader over every `rca_data/*/log/*.csv` and `rca_data/*/trace/*.csv`, header rows excluded; no trace row is malformed.
- **Input names.** `case_manifest.inputs` names minute files by their position among the case's files (`logs/minute-0.csv`, `traces/minute-0.csv`, …), never by their real `HH_MM` name, which is the clock minute around the fault and would reveal the fault time where the hint is blanked. Pod metric files keep their names; the fault list is not an input.
- **Fault time.** `inject_time` (UTC) only. `inject_timestamp` is not used: on the Train Ticket days it is eight hours off and repeats between entries. Entries are ordered by that time, and two entries may not share it. The fault list is read only for these times (slice bounds and the oracle hint); `inject_pod`, `inject_type` and `root_cause_*.json` are never read.
- **Metrics.** Pod files only; time from the `Time` text in whole seconds, which must be marked `+0000 UTC` (the `TimeStamp` column is 2·10^8 s off in some pod files); a row whose `Time` does not parse or lacks the mark is dropped. Service = the pod file name without its generated suffix, `component` = the service, `source_system = prom`. Names: `cpu`, `cpu_usage_rate`, `mem` (Mi converted to bytes), `memory_usage_rate`, `syscall_read`, `syscall_write`, `network_receive_bytes`, `network_transmit_bytes`, `latency-90/95/99` (server side), `client_p90/95/99` (client side, kept outside the latency family), `workload`, `success_rate`. Node-level columns are not service metrics and are not read.
- **Logs.** Body = the `log` field of the container's JSON line, or its inner `message` when that is JSON (Online Boutique); severity from the inner `severity` or the level word in the first 64 characters of a plain line (Train Ticket); service = pod name without its generated suffix, `component` = the pod name; trace and span ids go to `attrs_json`, and the `trace_id` and `span_id` columns stay null.
- **Spans.** Service = pod name without its generated suffix; `root` parents are null; times in microseconds; Nezha records no status code, so every span is `unset` and the error-rate signals are empty.
- **Not read** (outside the allow-list): `front_service.csv`, `dependency.csv`, `source_50.csv`, `destination_50.csv`, `traceid/`, and `construct_data/` (open question 6).
- **Known limit.** A case has at most 12 min of metrics before the fault at one point a minute (median 4 min, because faults are 4–9 min apart), and its logs and traces start about 1.5 min before the fault. With core's default baseline window `[t_alert − 20 min, t_alert − 2 min]`, 86 of the 101 cases have fewer than 3 baseline metric points and none has baseline logs or spans.

**`fse26_tt`** — cut ([07 §1.1](../07-roadmap.md) cut item 2): no module, adapter or fetcher. The dataset (Zenodo DOI 10.5281/zenodo.17105974, 1,430 cases) was never verified for size, file format, injection tool or licence ([benchmarks_and_testbed §Q1][bt]).

**`veyllab`** — built (#679, v1.0.0; it had been moved to v1.1 on 23 Nov 2026, ADR 20261124-as-observe-cuts-v1-1). It reads a packaged capture from `${VEYLTRACE_DATA}/veyllab/<dataset>/<capture_id>/`, the layout `lab/package.py` writes ([05 §9](../05-fault-lab-and-dataset.md)): `otlp/{traces,metrics,logs}.jsonl` (one export request per line in the protobuf-JSON mapping, already scrubbed by the packager), `events.jsonl` (rows in `telemetry.events` shape), `oracle_alert.json` (`{"t_alert_ns": …}`) and `capture.json` (`capture_id`, `system`). Those four names are its allow-list; raw captures and answer keys stay under `lab/captures/`, which Infralume never reads. Datasets `veyllab-ob`, `veyllab-otel` (pattern `veyllab-*`).

- **Case key and lookup.** The capture id is the canonical key and the folder name. It is random and carries no label, so the dataset folder is its own index: no `index/<dataset>.json` is needed, and none is written (the packager writes none). `resolve` takes a case id or a capture id; `list_cases` lists every folder with a 32-hex name and a `capture.json`.
- **Conversion.** Every request goes through the OTLP converter (§3.9), then the name rules of the capture's system (`capture.json`; the converter applies no alias because one request does not name its system) and the scrub rules with the capture id as folder token are applied again over the whole case (both idempotent, as for `otlp_live`). Requests of one file can overlap, so exact repeats of a metric point are dropped, a remaining repeat of a metric key (also one an alias makes) is combined by the converter's rule (counters summed, gauges averaged, §3.9), and repeated span ids keep the first in key order (§6). `events.jsonl` rows keep their `source_system` (`k8s` for the `ob` profile) and pass the event scrub rules.
- **Hint.** `oracle_alert.json` → `t_alert_hint_ns`, `hint_source = oracle`; no file → null, `none` (only the detected protocol can run); a value that is not an integer rejects the case (`no_hint`). Infralume blanks it under the detected protocol (§3.7).
- **Rejections.** A `capture.json` that names another capture or a system outside 03 §2.1, a line that is not JSON, a request of the wrong signal, or an `events.jsonl` row of another shape rejects the case as `invalid_capture`, naming the file and line (§6).
- **Cache.** Cacheable like `rcaeval`: after re-packaging a capture, delete its cache directory (§3.1).
- **OQ-3 of 05.** The layout is the one 05 §9 states, so no `veyllab_capture` contract is proposed (05 OQ-3 default); the adapter's tests and its handmade fixture (`fixtures/handmade/veyllab/`) pin it.

**`otlp_live`** — built (#508, O-07), for the live demo. It reads a gateway snapshot: canonical-shape Parquet for the four sources plus `snapshot.json` (`snapshot_id`, trigger time). It re-applies normalisation and scrubbing (both idempotent) and writes `t_alert_hint_ns` = trigger time, `hint_source = live`, `dataset = live`. The snapshot id is the canonical case key, found through `index/live.json`; `system` is `other` and no per-system alias applies, because a snapshot does not name its system; a missing, unreadable or foreign `snapshot.json`, or a Parquet file that fails its contract, rejects the case as `invalid_capture`. `synth` cases do not go through this reader: `veyltrace_core.synth` registers its own adapter (§1).

### 3.4 Service-name normalisation

Applied to every service, component and entity value, in this order:

1. Trim; lowercase.
2. If the value came from a pod-name field (`pod_name`, `k8s.pod.name`): strip Kubernetes generated suffixes. Deployment pods: `-[bcdfghjklmnpqrstvwxz2456789]{6,10}-[bcdfghjklmnpqrstvwxz2456789]{5}$`; DaemonSet/Job pods: `-[bcdfghjklmnpqrstvwxz2456789]{5}$`; StatefulSet: `-\d+$`. (A priori, from the Kubernetes name generator's vowel-free alphabet; checked against real `pod_name` values at O-01.) The patterns are tried in that order and the first one that matches and leaves a non-empty name is applied, once; a pattern that would empty the name is skipped and the next one tried (`names.strip_pod_suffix`). The unstripped pod name (with `_` replaced by `-`) is kept as `component`.
3. Drop the row if the name, before or after step 2, is in `normalise.drop_containers` (sidecars such as `istio-proxy`; compared in lowercase). The test is repeated on the service that steps 4–6 give, so a name that aliases or folds into a dropped container is dropped too.
4. Apply the per-system alias map, e.g. OB `frontendservice → frontend` (trace vs metric naming, [rcaeval_facts §Dataset layout][rf-layout]).
5. Fold component suffixes: a name ending in a listed suffix (default `-db`) becomes `service = base`, `component` = the name before folding (after its alias and step 6). This matches RCAEval's scorer, which strips `-db` ([rcaeval_facts §Ground truth and scoring][rf-scoring]).
6. Replace `_` with `-`. RCAEval ranks use `_` as the service/indicator separator, so a service name must not contain it ([rcaeval_facts §Ground truth and scoring][rf-scoring]). Steps 4–6 are repeated until the name stops changing.
7. Validate against `^[a-z0-9][a-z0-9.-]*$`; anything else raises `InvalidName` (adapter bug, not data).

Normalisation is idempotent: `n(n(x)) = n(x)` (property test).

### 3.5 Span error-status rule

Let `C` be the set of non-null, non-NaN `status_code` values over all spans of the case.

1. If `C ⊆ {0, 1, 2}`: interpret codes as OTel status (0 unset, 1 ok, 2 error). A span is `error` iff its code is 2.
2. Otherwise, per span: if `code ≥ 100`, HTTP: `error` iff `code ≥ 500`. If `1 ≤ code < 100`, gRPC: `error` (any non-zero gRPC code).
3. `code` null, NaN or 0 is never an error.

`status` = `error` when the rule says so; `ok` when a code is present and not an error (and, under rule 1, the code is 1); `unset` otherwise. For OTLP sources (§3.9) the native OTel status wins: `STATUS_CODE_ERROR → error`; for `UNSET` spans the HTTP/gRPC rule is applied to `http.response.status_code`, else `http.status_code` (the name before semconv 1.21, which older SDKs still send; lead decision on #24), else `rpc.grpc.status_code`.

Known limit: under rule 1, gRPC `CANCELLED` (1) is read as OTel ok. Rule 1 only fires when no other code appears in the whole case.

Micro-example: codes `{0, 2}` → rule 1, code 2 is error. Codes `{0, 2, 14}` → rule 2, codes 2 and 14 are errors. Codes `{200, 503, 0}` → rule 2, 503 is error, 0 is not.

### 3.6 Leakage scrubbing (P7)

Rules version `scrub.rules_version` (default `scrub-1`); counts go to `case_manifest.scrub`.

| Rule | Applies to | Action |
|---|---|---|
| Deny-listed attribute keys: key starts with `feature_flag.`, or any dot-separated key segment matches `chaos*`, `fault*`, `inject*` (case-insensitive) | `attrs_json`, `detail_json`, OTLP resource and span attributes | drop the attribute; count `dropped_attributes` |
| Fault-tool services: `flagd`, `flagd-ui`, Chaos Mesh components (`scrub.drop_services`) | all telemetry rows | drop rows; count `dropped_rows` |
| Chaos objects in events (any detail key or value containing `chaos`, case-insensitive) | events | drop row; count `dropped_rows` |
| Folder tokens: the canonical case key, the case path relative to the data root, and each directory name in it that contains `_` (RCAEval's `{service}_{fault}`); for `nezha` the canonical key only at conversion (at materialise, the overlay scrubber's tokens are built from the case path as for every adapter, so they also hold that path and its directory name `rca_data`). Matched case-insensitively | every string column and JSON value, attribute keys included | replace by `<case>`; a service or pod name that holds one rejects the case (`invalid_name`), since `<case>` makes no valid name |
| Flag-change events (`kind = flag`) | events | keep; any flag key in `detail_json` that is not already an 8-hex digest is replaced by the first 8 hex of its SHA-256, the same rule the lab packager applies ([05 §7](../05-fault-lab-and-dataset.md)); kept as decided in [02 §6.1](../02-architecture.md) |

Log bodies are not rewritten except for folder tokens: rewriting words like "fault" would destroy legitimate evidence.

`dropped_rows` also counts the rows of dropped containers (`normalise.drop_containers`, §3.4 step 3). Rows dropped for missing data (no name, no timestamp, §6) are log lines only, never scrub counts.

**Scrub test** (O-01, `tests/test_scrub.py`; the rules alone in `tests/test_scrub_rules.py`). Builds a raw fixture with planted tokens in attribute keys, bodies, file names, service names and events; runs the adapter; then reads every output (Parquet string columns and JSON) and asserts: (a) no folder token appears anywhere; (b) no key in any `attrs_json`/`detail_json` matches the deny-list; (c) no row has a service, component or entity in `scrub.drop_services`; (d) `scrub` counts equal the planted counts; (e) scrubbing twice equals scrubbing once. The same assertions (a)–(c) run on one real RCAEval case per suite of the real-data smoke test (five, §7), with the real directory names as tokens.

### 3.7 Alert hint and how the alert step uses it

Infralume reads the run's protocol (shared key `alert.protocol` in `config/core.yaml`, via `ctx.config`) only to decide whether the hint may be written. Under `oracle` and `live` it writes what the dataset publishes (first table); under `detected` it writes `t_alert_hint_ns = null` and `hint_source = none`, so the injection time never reaches engines in detected runs ([03 §2.1](../03-contracts.md)). Core's alert step (pipeline step 1, [02 §5.1](../02-architecture.md)) then sets `t_alert` (second table):

| Dataset | `t_alert_hint_ns` (oracle or live protocol) | `hint_source` |
|---|---|---|
| `rcaeval` | `inject_time.txt` × 10⁹ | `oracle` |
| `nezha` | fault-list `inject_time` (UTC) of the case | `oracle` |
| `veyllab` | `oracle_alert.json` | `oracle` |
| `otlp_live` | watcher breach time or "Diagnose now" time | `live` |
| `synth` | as written by the generator | as written |
| no published time | null | `none` |

| Protocol (alert step) | `alert.t_alert_ns` |
|---|---|
| `oracle` | the hint, copied by core |
| `detected` | Anomara's `detect_alert(telemetry)` on the full-span `telemetry.*` ([03-anomara §3.8](03-anomara.md)); the hint is ignored |
| `live` | the hint |

Core then adds `alert.shift_s` (recorded as `alert.shift_ns`) and computes the clamped windows. Writing telemetry over the full available span is what lets `detect_alert` scan for the first breach.

**Who may read the hint.** Only core's alert step. No Observe engine reads `t_alert_hint_ns`; every engine uses `alert.json`. An Observe test checks the five packages' sources for the field name; under the detected protocol the field is null anyway ([03 §2.1](../03-contracts.md)).

**Why the oracle protocol is not leakage.** It is the RCAEval literature protocol: every published method receives the injection time ([rcaeval_facts §Ground truth and scoring][rf-scoring]). Engines learn one fact — the incident started near `t_alert` — which an on-call alert also gives. They never learn the service, fault class or parameters. The raw injection value appears only as the hint, and under `alert.shift_s` engines cannot tell whether `t_alert` equals the injection time. Onset sensitivity is real (a 2-minute late shift dropped N-Sigma from 0.80 to 0.07 AC@1 on RE2 in one 2026 preprint, [benchmarks_and_testbed §Q2][bt]), which is why both protocols and the shift test are reported.

### 3.8 Manifest fields

- `data_start_ns`, `data_end_ns`: min/max timestamp over the case's own non-dropped sources (span `start_ns`/`end_ns` included). Overlay events (§3.10) are merged into `events` but never extend the span.
- `services`: sorted union of normalised services in metrics, logs and spans, after `sources.drop` (events entities that are not telemetry services are excluded).
- `inputs`: one entry (`name`, `sha256`, `bytes`) per raw file that contributed to a non-empty emitted table, named `<source>/<basename>` (e.g. `traces/traces.parquet`; Nezha minute files get position names, §3.3), never containing a folder name; plus `overlay/events.parquet` when an overlay is used.
- `system`: from the adapter (`ob | ss | tt | otel | other`).

### 3.9 OTLP → canonical converter (O-07)

Module `veyltrace_infralume.otlp`: pure functions `spans`, `metrics` and `logs`, each `(request, settings) -> (table, scrub counts)`. `request` is one decoded `ExportTraceServiceRequest`, `ExportMetricsServiceRequest` or `ExportLogsServiceRequest` in the protobuf-JSON mapping ([stack_and_market §A1][sm]): lowerCamelCase fields, hex ids, 64-bit integers as strings; the gateway decodes protobuf itself, so Infralume has no protobuf dependency. `settings` is the `infralume` config section. The table is in canonical shape, already normalised and scrubbed; the counts are `dropped_attributes` and `dropped_rows` (interface agreed on #24). No I/O, no sockets, no clock, no state between calls. Used by `veyllab` and by the gateway's live buffer (X-10).

| OTLP | Canonical |
|---|---|
| resource `service.name` | `service` (§3.4) |
| `k8s.pod.name`, else `service.instance.id`, else service | `component` |
| span ids (bytes) | lowercase hex; empty parent → null |
| `SPAN_KIND_*` | `kind` lowercase |
| span name | `operation` |
| status + `http.response.status_code`, else `http.status_code`, else `rpc.grpc.status_code` | `status`, `status_code` (§3.5) |
| span attributes (scrubbed) | `attrs_json` (canonical JSON) |
| Gauge point | `value`; `metric_type = gauge` |
| monotonic cumulative Sum | `value`; `metric_type = counter`; name gets suffix `_total` if missing (Prometheus naming, so Signalyth's counter rule applies) |
| Histogram | two series `<name>_count`, `<name>_sum` (`metric_type = counter`); buckets dropped |
| metric point attributes | keys in `otlp.metric_label_keys` are encoded into the name as `name{k=v,…}` (sorted keys) and written to `attrs_json` (scrubbed, canonical JSON); other attributes are dropped and points with equal (`service, component, name, t_ns`) are combined (sum for counters, mean for gauges) |
| log `time_unix_nano` (or `observed_time_unix_nano` if 0) | `t_ns` |
| `severity_number` 1–4/5–8/9–12/13–16/17–20/21–24 | `TRACE/DEBUG/INFO/WARN/ERROR/FATAL` |
| log body (non-string → canonical JSON) | `body` |

Built as agreed on #24, where the table is silent: no per-system alias is applied (a request does not name its system); a resource without a usable `service.name` is dropped and logged; the HTTP/gRPC rule for UNSET spans never uses §3.5 rule 1; a non-monotonic cumulative Sum is a gauge; delta Sums and Histograms, exponential Histograms and Summaries are skipped and logged; a request that is not OTLP/JSON (ids must be 32 and 16 hex characters) raises `CaseRejected("invalid_capture")`; a field proto3 JSON leaves out reads as its default, so a span, point or log record without a time is dropped and logged (§6), and an enum name this code does not know reads as unspecified. `otlp.metric_label_keys` is a named constant in the module until the key can be added to `config/infralume.yaml` without regenerating the golden verdicts (#256).

The name encoding stays even with `attrs_json?`, because the 03 key (`service, component, name, t_ns`) does not include `attrs_json` and must stay unique (open question 1).

### 3.10 Robustness hooks (O-09)

| Hook | Effect |
|---|---|
| `sources.drop: [logs, …]` | materialise step writes zero-row tables for those sources and sets `sources.<s> = false`; their raw files leave `inputs`, and their services and times no longer count for `services`, `data_start_ns` and `data_end_ns`. Valid names: `metrics`, `logs`, `traces`, `events`; any other name is a config error |
| `alert.shift_s: <int>` | shared key in `config/core.yaml` (next to `alert.protocol`); O-09 maps the experiment's `protocol.shift_s` ([04 §5.2](../04-evaluation-protocol.md)) to it; **applied by core's alert step**, which records it as `alert.shift_ns`. Infralume does not read it |
| `events.overlay_path` | merges an events file (03 §2.5 shape) produced by the RCAEval-C generator in `bench/decoys/` (O-13). The generator writes overlays under `${VEYLTRACE_DATA}`, never under `bench/` or `lab/`, because Infralume may not read there. Every overlay row gets `source_system = synthetic` and `actor = null`, so no column separates true changes from decoys; `sources.events = true` if any row survives. Rules below |

All three come from config, so they change the config hash and therefore `run_id`.

**Overlay rules (O-09).**

- *Path.* `events.overlay_path` is a relative POSIX path resolved under `${VEYLTRACE_DATA}` (core rejects absolute paths, `~`, `$` and `..` in every `*_path` key), e.g. `overlays/<experiment_id>/<case_id>/events.parquet`. A missing file, or one that is not a valid `telemetry.events` table, is a config error (`ConfigError`, exit 4), not a rejected case (exit 3).
- *Untrusted rows.* Each overlay row goes through the case's name rules (aliases, suffix folding; the component name is kept as `entity`) and through the scrubber: deny-listed detail keys are removed, flag keys hashed, folder tokens replaced. Rows on a dropped container or a fault-tool service, and rows whose detail names a chaos object, are dropped. Both counts are added to `scrub.dropped_attributes` and `scrub.dropped_rows`.
- *Merge.* Overlay rows are appended to the case's own events (which are not changed) and the writer sorts the table. Every overlay row is kept, including rows before `data_start_ns` or after `data_end_ns`, but the span stays that of the case's own telemetry (lead decision, #323): RE2 has 12 min of data before the injection and RCAEval-C decoys start 30 min before it, so a stretched span would move the clamped baseline window and Signalyth's series grid in the cells with decoys. `services` is unchanged too, as for any event entity (§3.8).
- *With `sources.drop: [events]`* the overlay is dropped with the case's events: no rows, no `overlay/events.parquet` input.
- *Inputs.* `overlay/events.parquet` is listed whenever an overlay is read, even one with zero rows, so the manifest always records which file a run used.

### 3.11 Dataset fetcher

`veyltrace data fetch <name> [--suite re2-ob] [--source hf] [--cases N]` (`<name>` = `rcaeval` or `nezha`) downloads into `${VEYLTRACE_DATA}` (default `~/veyltrace-data`; the fetcher refuses a target inside the git work tree, so data cannot be committed and nothing lands under `bench/` or `lab/`). It writes one private index per dataset id (`index/re2-ob.json`, `index/nezha-tt.json`, …) and a lock file with the SHA-256 and size of every file: `rcaeval/fetch.lock.json`, and `nezha/fetch.lock.json`, which also records the repository and the commit. A verified file that is already present is not downloaded again. Exit codes: 0 done, 1 a download or a check failed, 2 usage.

`rcaeval` (O-01b2): Hugging Face cases land in `rcaeval/hf/<case>/` (allow-listed files and `inject_time.txt` only; `root_cause.txt` is not fetched), and each file is checked against the tree API's size and LFS SHA-256 (git blob id for plain files). Without `--suite` all nine suites are fetched; `--cases N` keeps the first N cases of each suite, by name. `--source zenodo` is not built: a usage error (exit 2).

| Dataset | Source (from [rcaeval_facts §Downloads and licence][rf-downloads], [benchmarks_and_testbed §Q1][bt]) | Size |
|---|---|---|
| `rcaeval` (default `--source hf`) | Hugging Face `phamquiluan/RCAEval`, file list from the tree API `https://huggingface.co/api/datasets/phamquiluan/RCAEval/tree/main?recursive=true`; (pages followed through the `Link` header, only on huggingface.co); files from `https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/main/<path>` | 3.44 GB total; RE2-SS ≈ 101 MB, RE2-OB ≈ 923 MB, RE2-TT ≈ 1.97 GB |
| `rcaeval --source zenodo` (not built) | Zenodo record 14590730, `https://zenodo.org/records/14590730/files/RE2-OB.zip?download=1` pattern | ≈ 5.2 GB zips, ≈ 38 GB extracted |
| `nezha` | GitHub `IntelligentDDS/Nezha` (MIT), the tar archive of the pinned commit, streamed; file list, sizes and git blob ids from the tree API of that commit, and every extracted file is verified against its blob id. Fetched: per day the fault list and the adapter's allow-listed files (`metric/*_metric.csv`, `log/`, `trace/`); not `traceid/`, the other metric files or `construct_data/`. Whole archive only: `--suite`, `--source`, `--cases` are refused. A dropped connection keeps the verified files, so the next run resumes | 722 files, 2.8 GB extracted |

`cases.parquet` (the HF ground-truth index) is downloaded only into `${VEYLTRACE_DATA}/rcaeval/answers/` for bench; the adapter's allow-list never opens it. Licence: code MIT; dataset MIT on HF/figshare, CC BY 4.0 on Zenodo — cite the RCAEval paper either way ([rcaeval_facts §Downloads and licence][rf-downloads]).

Isolation: the fetcher needs HTTP, which engines 1–7 must not import (AGENTS §4.3). It lives in `veyltrace_infralume.fetch`, uses only stdlib `urllib.request`, is registered under a `veyltrace.fetchers` entry point consumed by the core CLI, and is never imported by `api.py` or any adapter. It is the single network exemption ([02 §6.1, §9](../02-architecture.md)); the isolation test enforces both rules.

## 4. Configuration — `config/infralume.yaml`

| Key | Default | Unit | Rationale / source |
|---|---|---|---|
| `alert.protocol` | `oracle` (in `config/core.yaml`) | — | shared core key; Infralume reads it only to blank the hint under `detected` (§3.7) |
| `alert.shift_s` | `0` (in `config/core.yaml`) | s | O-09 hook; shared core key, read and applied by core's alert step, not by Infralume; grid −120…+120 s ([04 §5.2](../04-evaluation-protocol.md)) |
| `sources.drop` | `[]` | — | O-09 telemetry ablation ([04 §5.2](../04-evaluation-protocol.md)) |
| `events.overlay_path` | `null` | path | RCAEval-C overlay from O-13; must be under `${VEYLTRACE_DATA}` |
| `rcaeval.layout` | `auto` | — | `auto \| hf \| zenodo` |
| `rcaeval.metrics_table` | `simple` | — | the table RCAEval's own runner reads ([rcaeval_facts §Dataset layout][rf-layout]); `simple` is the only accepted value |
| `nezha.half_window_s` | absent (`720`) | s | optional (#448); half width of a Nezha case's slice around the fault; a priori, RCAEval's 12 + 12 min shape ([rcaeval_facts §Metric step and windows][rf-step]). `config/infralume.yaml` does not set it, so the benchmark path's config lock is unchanged |
| `nezha.clip` | absent (`midpoint`) | — | optional (#448); `midpoint \| none`: end a slice halfway to the neighbouring fault so no row is in two cases (§3.3); a priori. Not set in `config/infralume.yaml` |
| `normalise.aliases` | `{ob: {frontendservice: frontend}}` | — | [rcaeval_facts §Dataset layout][rf-layout] |
| `normalise.component_suffixes` | `["-db"]` | — | RCAEval scorer convention ([rcaeval_facts §Ground truth and scoring][rf-scoring]) |
| `normalise.drop_containers` | `[istio-proxy, istio-init, POD]` | — | a priori; sidecars are not services; verified on RE2 (`istio-init` appears in RE2-TT metrics) |
| `scrub.rules_version` | `scrub-1` | — | bump on any rule change |
| `scrub.deny_key_patterns` | `["feature_flag.*", "chaos*", "fault*", "inject*"]` | — | [02 §6.1](../02-architecture.md) |
| `scrub.drop_services` | `[flagd, flagd-ui, chaos-controller-manager, chaos-daemon, chaos-dashboard, chaos-dns-server]` | — | [02 §6.1](../02-architecture.md); flag-key leak risk [benchmarks_and_testbed §Q3][bt] |
| `status.otel_code_set` | `[0, 1, 2]` | — | §3.5 |
| `status.http_error_min` | `500` | — | §3.5 |
| `otlp.metric_label_keys` | `[http.response.status_code, http.route, rpc.method]` | — | not a key of the file: the named constant `METRIC_LABEL_KEYS` in `otlp.py`, until a new key can be added without regenerating goldens on another machine (#256, lead decision on #24); a priori; HTTP stable semconv, RPC release candidate ([stack_and_market §A1][sm]) |
| `duckdb.threads` | `1` | — | deterministic aggregates ([rcaeval_facts §Engineering][rf-eng]); read by `veyltrace_core.duck.connect`, which ingest does not call today (§5) |
| `duckdb.memory_limit` | `1GB` | — | share of the 3 GB budget (§8) |
| `fetch.rcaeval.hf_repo` | `phamquiluan/RCAEval` | — | [rcaeval_facts §Downloads and licence][rf-downloads]; a constant in `fetch/rcaeval.py`, not a key of the file, as `data fetch` has no run config |
| `fetch.nezha.commit` | `d8140101fdb4e7dfb60d3ef9f64706f382b68470` | — | pinned at O-08 (22 Nov 2026); a constant in `fetch/nezha.py`, for the same reason |

The Zenodo record (14590730) has no key or constant: `--source zenodo` is not built (§3.11). A change in `normalise`, `rcaeval`, `scrub` or `status` converts the case again (§3.1), also for a Nezha case.

## 5. Determinism and isolation

- No wall clock: times come from data; the cache key has no timestamps.
- File discovery: list, then sort by relative path (byte order). Never iterate an unsorted glob or `os.listdir`.
- Ingest uses no DuckDB today (Arrow and NumPy only, §8). Any later aggregate goes through `veyltrace_core.duck.connect` with `threads = 1`; exact functions only (no `approx_*`).
- Output order is the 03 key; ties (e.g. identical log rows) are broken by all remaining columns.
- `canonical_json` for `attrs_json`, `detail_json` and the manifest.
- Allowed imports: `duckdb`, `pyarrow`, `numpy`, stdlib. The converter takes the protobuf-JSON mapping as plain dicts, so there is no protobuf dependency (§3.9). Banned: any HTTP client, `socket`, LLM clients, `torch`, `transformers`. The `fetch` subpackage is the only network code and is unreachable from `api.py`.
- Infralume never reads `answer_key` files, `cases.parquet`, `root_cause*` files, or fault-list root-cause fields, and never opens a path under `bench/` or `lab/` ([02 §9](../02-architecture.md), rule 3; the isolation test scans for those path literals). Data roots come only from `${VEYLTRACE_DATA}`.

## 6. Missing data and failure behaviour

| Situation | Behaviour |
|---|---|
| Logs or traces file missing or header-only | zero-row table, `sources.<s> = false` |
| RCAEval case with no metrics file of the wanted layout | `CaseRejected("unsupported_format")` |
| All four sources empty (in the raw case, or after `sources.drop`) | `CaseRejected("no_telemetry")` (exit 3) |
| Service or pod name that holds a folder token | `CaseRejected("invalid_name")` (§3.6) |
| `inject_time.txt` whose first line is not an integer | `CaseRejected("no_hint")` |
| Unknown name in `sources.drop`; overlay file missing or invalid | `ConfigError` (exit 4) |
| Cache entry incomplete or unreadable | converted again (§3.1) |
| Metric value NaN/inf | point dropped |
| Metric column with no `{service}_` prefix | dropped, logged |
| Log or span row with no service name | dropped, logged |
| Row of a dropped container (`normalise.drop_containers`) | dropped, counted in `scrub.dropped_rows` |
| Nezha CSV row with the wrong number of columns | skipped, logged |
| Nezha metric row whose `Time` does not parse or is not marked `+0000 UTC` | dropped |
| Nezha log row repeated in every column | kept once, count logged |
| Span with `end < start` | dropped, counted in a structured log line (not an artefact) |
| Span with unknown parent | kept; `parent_span_id` stays as given (Signalyth treats it as an orphan) |
| Duplicate span id within a trace | keep the first in key order, drop the rest, log count |
| Log without timestamp | dropped |
| Unknown severity string | `severity = null` |
| Hint outside the data span | written unchanged, warning logged; core's alert step rejects the case by default (§11, question 8) |
| No published alert time | `t_alert_hint_ns = null`, `hint_source = none` (only the detected protocol can run) |
| `alert.protocol = detected` | `t_alert_hint_ns = null`, `hint_source = none`, whatever the dataset publishes |
| Malformed OTLP payload (§3.9) | rejected (`invalid_capture`) naming the file; no partial output |
| VeylLab capture: `capture.json` foreign or with an unknown system; a line that is not JSON or not a request of its signal; an `events.jsonl` row of another shape | rejected (`invalid_capture`) naming the file and line |
| VeylLab `oracle_alert.json` without an integer `t_alert_ns` | `CaseRejected("no_hint")` |
| Unknown columns | metrics: every column not named `time*` is read as a metric; logs: stored in `attrs_json`; spans: not read |

## 7. Tests

**Unit**: layout detection; wide→long unpivot and first-`_` split; unit mapping; severity map; error-status rule table (every row of §3.5, including the micro-examples); pod-suffix regexes on real-looking names (and non-matches such as `frontend-proxy`, `ts-ui-dashboard`); alias and `-db` folding; `_`→`-`; canonical case key from HF and Zenodo paths gives one `case_id`; allow-list refuses `cases.parquet`/`root_cause.txt`; hint and `hint_source` per adapter, and both blanked under `alert.protocol = detected`; overlay rewrite of `source_system`/`actor`; flag-key hashing leaves already-hashed keys alone; no Observe package source mentions `t_alert_hint_ns` outside Infralume, or a `bench/`/`lab/` path literal.

**Scrub test**: §3.6.

**`veyllab`** (`tests/test_veyllab_adapter.py`, on the handmade capture `fixtures/handmade/veyllab/`): the canonical rows, inputs, scrub counts and hint equal the reviewed `expected.json`; resolve by case id and capture id; only the allow-listed files are opened (an extra file beside them is never read); reversing the request order gives byte-identical tables; an engine run writes the hint under `oracle` and blanks it under `detected`, and no run file holds the capture id; every rejection of §6.

**Golden (synth-01…05)** through the `synth` adapter: manifest equals the reviewed fixture; `sources` matches what the generator declares; tables are byte-identical to fixtures. FR-4: for each single-source variant of `synth-01` (built with `sources.drop`), the manifest flags are correct and the run completes.

**Property (hypothesis)**: normalisation idempotent; scrub idempotent; error rule — null/NaN/0 never error, 5xx always error when any code ≥ 100; permuting raw row order leaves outputs byte-identical; outputs do not depend on `alert.shift_s` (Infralume ignores it).

**Real-case smoke** (marked `real_data`, skipped without `${VEYLTRACE_DATA}`): one RE2 case per system (OB, SS, TT), one RE3 case, one RE1 case; checks: schema-valid, `sources` correct (SS has no traces, [rcaeval_facts §Datasets and telemetry][rf-data]), scrub assertions, convert ≤ 10 s, two runs hash-identical. CI's determinism job uses one RE2-SS case (≈ 1.1 MB on HF, [rcaeval_facts §Downloads and licence][rf-downloads]) fetched with `--cases 1`.

## 8. Performance budget

Per RE2 case: materialise ≤ 2 s and ≤ 0.5 GB peak RSS (*estimate*, allocation from the 30 s / 3 GB budget). Convert (excluded from the budget) ≤ 10 s (O-01 criterion). RE2-TT is the stress case: median ≈ 778k spans, max 1.54 M ([rcaeval_facts §Metric step and windows][rf-step]); read traces with column pruning, never pandas `read_csv` of the whole file. Built (O-01): the pyarrow Parquet/CSV readers prune columns and the conversion is vectorised Arrow/NumPy; DuckDB is not needed for ingest. Measured with `scripts/observe/ingest_check.py --expect-cases 90` on all 270 RE2 cases (one 16 GB Windows laptop, 2026-11-09; the time includes resolve and the contract encode, so it bounds convert from above): median 2.43 s (max 2.75 s) for RE2-OB, 0.48 s (max 0.60 s) for RE2-SS, 5.04 s (max 7.84 s) for RE2-TT.

## 9. Evaluation hooks and ablations

| Hook | Bench measures |
|---|---|
| hint (oracle) vs `detect_alert` (detected), set in the alert step | AC@k, Retrieval@K per protocol (M2) |
| `alert.shift_s` ∈ {−120, −60, −30, +30, +60, +120} (applied by core) | accuracy vs shift curve ([04 §5.2](../04-evaluation-protocol.md)) |
| `sources.drop` (each source; metrics only) | accuracy, set size, abstention per pattern (NFR-8) |
| `events.overlay_path` | RCAEval-C decoy robustness (O-13) |
| Infralume itself | convert time, materialise time, peak RSS, `scrub` counts per dataset |

## 10. Tasks and milestones

| ID | When | Scope | Acceptance (summary) |
|---|---|---|---|
| O-00 | done (planned by M0, Tue 3 Nov) | stub `run(ctx)` (runs the `synth` adapter from `veyltrace_core.synth`); fixtures | e2e on `synth-01` through Observe |
| O-01 | done (planned Phase 1, by M1 Sun 8 Nov) | fetcher for `rcaeval`; `rcaeval` adapter (RE1 metrics; RE2/RE3 metrics, logs, traces); scrub + test; manifest with alert hint; error rule | all RE2 cases ingest; scrub test passes; ≤ 10 s/case |
| O-07 | converter (#500, #501), `otlp_live` (#508) and `veyllab` (#679) done (planned Phase 2, by M2 Sun 15 Nov) | OTLP converter and `otlp_live`, for the live demo; the `veyllab` adapter ([05 §9](../05-fault-lab-and-dataset.md) layout), moved to v1.1 on 23 Nov and built for v1.0.0 | live snapshots and packaged captures ingest |
| O-08 | done (planned Phase 3, by M3 Sun 22 Nov) | `nezha` adapter and fetcher. `fse26_tt` is cut | Nezha cases ingest |
| O-09 | done (planned Phase 3) | `sources.drop`; `alert.shift_s` wiring (applied by core); `events.overlay_path` (for O-13) | bench can drive all hooks |
| O-13 | Phase 3 (Observe-owned, in `bench/decoys/`) | RCAEval-C generator writing overlays; see [04-causync §3.6](04-causync.md) | decoys reproducible from seed |
| O-11 | Phase 3 | performance pass with the other Observe engines | ≤ 30 s, ≤ 3 GB on the slowest laptop |
| O-12 | Phase 4 | final docs, fixtures | reviewed by lead |

## 11. Open questions

| # | Question | Default if unresolved |
|---|---|---|
| 1 | ~~CCR: add `metric_type?` and `attrs_json?` to `telemetry.metrics`.~~ **Resolved in 03 §2.2 (2026-10-30)**: both added. Remaining: the 03 key does not include `attrs_json`. | §3.9: converter fills both and keeps label keys in `name` for key uniqueness |
| 2 | ~~Isolation exemption and entry-point group for the fetcher.~~ **Resolved in 02 §6.1, §9 and 08 §3.1 (2026-10-30)**: `veyltrace_infralume.fetch` is the single network exemption; `veyltrace.fetchers` is a listed group. | — |
| 3 | ~~Keep flagd flag-change events?~~ **Resolved in 02 §6.1 (2026-10-30)**: flagd telemetry dropped, flag-change events kept with hashed keys. | bench reports flag-fault cases with and without `events` |
| 4 | ~~Is `frontend-external` (RCAEval OB metrics) its own service or an alias of `frontend`?~~ **Resolved in `config/infralume.yaml`**: `normalise.aliases` has no entry for it, so it is its own service. | own service (faithful to source and to RCAEval's candidate count) |
| 5 | ~~Overlay hook missing from O-09.~~ **Resolved in 07 (2026-10-30)**: O-09 provides `events.overlay_path`. | — |
| 6 | Use Nezha `construct_data` as no-fault cases for `NO_FAULT` calibration? | no: 02 §6.9 and 03 §12.1 fix the normal-window sources (`synth-05`, VeylLab, RCAEval pre-injection); adding Nezha needs a CCR |
| 7 | ~~No `synth` dataset or adapter.~~ **Resolved in 02 §6.1 and 03 §2.1 (2026-10-30)**: `veyltrace_core.synth` registers adapter `synth`, dataset `synth`. | — |
| 8 | ~~A hint outside the data span (broken RE1-OB cases): reject, or run?~~ **Resolved in core's alert step**: under `oracle` and `live` the case is rejected (`hint_outside_span`) while `alert.reject_hint_outside_span` in `config/core.yaml` is `true` (the default). | bench reports the case as "not run" |
| 9 | ~~Hint visible under the detected protocol.~~ **Resolved in 03 §2.1 (2026-10-30)**: the hint is null under `detected` and only core's alert step reads it (§3.7). | — |

## 12. References

- Master and contracts: [02 §4, §5.1, §6.1, §9](../02-architecture.md); [03 §1–2](../03-contracts.md); [04 §5.2](../04-evaluation-protocol.md) (perturbation hooks); [05 §7, §9](../05-fault-lab-and-dataset.md) (lab changes, capture layout); [07](../07-roadmap.md); [08](../08-collaboration-and-git.md)
- RCAEval layouts, units, sizes, quirks, licence: [rcaeval_facts][rf-all]
- Other datasets, onset sensitivity, flagd leak risk: [benchmarks_and_testbed §Q1–Q3][bt]
- OTLP ingestion, semantic-convention stability: [stack_and_market §A1][sm]; DuckDB/ASOF: [stack_and_market §A2][sm]
- DuckDB determinism and ingest pattern: [rcaeval_facts §Engineering][rf-eng]
- RCAEval paper: arXiv 2412.17015 · HF dataset `phamquiluan/RCAEval` · Zenodo 14590730 · OTLP protocol (opentelemetry-proto)

[rf-all]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md
[rf-data]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#datasets-and-telemetry-per-system
[rf-layout]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#dataset-layout
[rf-scoring]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#ground-truth-and-scoring
[rf-step]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#metric-step-and-windows
[rf-downloads]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#downloads-and-licence
[rf-quirks]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#data-quirks
[rf-eng]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/rcaeval_facts.md#engineering-duckdb-and-drain3

[bt]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/benchmarks_and_testbed.md
[sm]: ../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md
