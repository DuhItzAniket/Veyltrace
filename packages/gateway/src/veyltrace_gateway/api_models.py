"""Gateway-only API envelopes (03 §14; 06 §3.1). Run artifacts are never redefined here.

X-00: the `health` envelope of 06 §3.2. X-04 adds the error envelope (06 §3.1) and the wrappers
of the artifact routes; their items are the generated contract models, unchanged.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from veyltrace_contracts.models import (
    AgentTraceLine,
    EvidenceRow,
    GraphEdgesRow,
    GraphNodesRow,
    GraphPathsRow,
    Sources,
    Status,
    System,
)
from veyltrace_core.ids import AIMode

__all__ = [
    "AgentTrace",
    "CasePage",
    "CaseSummary",
    "DatasetSummary",
    "DeviceInfo",
    "DeviceList",
    "DeviceRenameRequest",
    "ErrorBody",
    "ErrorDetail",
    "EvidencePage",
    "GraphView",
    "Health",
    "HealthAI",
    "HealthLive",
    "ImportDiagnoseRequest",
    "ImportFile",
    "ImportFileReport",
    "ImportList",
    "ImportProblem",
    "ImportRecord",
    "ImportRejected",
    "ImportRequest",
    "ImportResult",
    "ImportedFile",
    "LiveRequest",
    "LiveSeries",
    "LiveSeriesLine",
    "LiveSnapshot",
    "LiveStatus",
    "LiveWatcher",
    "PairingClaim",
    "PairingClaimRequest",
    "PairingCode",
    "PairingRequest",
    "ReplayCardDiff",
    "ReplayCheck",
    "ReplayHash",
    "ReplayReport",
    "RunRequest",
    "RunStatus",
    "SearchCase",
    "SearchResults",
    "SearchRun",
]


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HealthAI(_Envelope):
    """AI defaults the console shows. `reachable`: the LLM runtime answered the health probe
    (`veyltrace_gateway.probe`); null before its first answer, with `api.health_probe: false` and
    for the `fake` provider."""

    default_mode: AIMode
    provider: str
    model: str
    reachable: bool | None


class HealthLive(_Envelope):
    enabled: bool
    receiving: bool


class Health(_Envelope):
    """`GET /api/v1/health` (06 §3.2). `degraded` when the LLM runtime is unreachable and the
    configured defaults need it (`jobs.default_ai_mode` is `record`, or live is on with `record`
    in `live.ai_modes`): AI-off runs and replays still work, AI-on (`record`) runs would not. With
    AI off or replay an unreachable runtime leaves `status` `ok`. `reason`: one plain sentence for
    people while the runtime is unreachable, whether or not that degrades `status`; null otherwise."""

    status: Literal["ok", "degraded"]
    version: str
    code_commit: str
    reason: str | None
    ai: HealthAI
    live: HealthLive


class ErrorDetail(_Envelope):
    code: str
    message: str


class ErrorBody(_Envelope):
    """Every error response (06 §3.1)."""

    error: ErrorDetail


class EvidencePage(_Envelope):
    """`GET /runs/{run_id}/evidence`: one page of evidence rows (03 §7) after the filters."""

    items: list[EvidenceRow]
    total: int
    limit: int
    offset: int


class AgentTrace(_Envelope):
    """`GET /runs/{run_id}/agent-trace`: the trace lines (03 §9.2) and the server-side chain check."""

    lines: list[AgentTraceLine]
    chain_ok: bool


class GraphView(_Envelope):
    """`GET /runs/{run_id}/graph`: the three graph tables (03 §6) as contract rows."""

    nodes: list[GraphNodesRow]
    edges: list[GraphEdgesRow]
    paths: list[GraphPathsRow]


class RunStatus(_Envelope):
    """`run_status` (06 §3.2). `step` is core's step index (0-13), `step_name` its name."""

    run_id: str
    dataset: str
    case_id: str
    ai_mode: AIMode
    state: Literal["queued", "running", "done", "failed"]
    step: int
    step_name: str
    error: str | None


class DatasetSummary(_Envelope):
    """`GET /datasets` (06 §3.2): a dataset this laptop knows and its case count."""

    dataset: str
    cases: int


class CaseSummary(_Envelope):
    """`case_summary` (06 §3.2). `system` and `sources` come from the newest finished run's case
    manifest and are null before the case's first run; never answer keys or hints."""

    case_id: str
    dataset: str
    system: System | None
    sources: Sources | None
    runs: list[str]


class CasePage(_Envelope):
    """`GET /cases`: one page of case summaries, sorted by case id."""

    items: list[CaseSummary]
    total: int
    limit: int
    offset: int


class SearchCase(_Envelope):
    """One case `GET /search` found (06 §3.2): what the case list shows of it."""

    case_id: str
    dataset: str
    #: From the newest finished run's case manifest, as in `case_summary`; null before a run.
    system: System | None
    #: How many finished runs the case has.
    runs: int
    #: The case's place in its dataset's case list (`GET /cases`, sorted by case id, from 0), so a
    #: client can open the page that holds it.
    index: int


class SearchRun(_Envelope):
    """One run `GET /search` found (06 §3.2): its job state and, once done, verdict values read
    from its own `verdict.json` (never computed by the gateway)."""

    run_id: str
    dataset: str
    case_id: str
    ai_mode: AIMode
    state: Literal["queued", "running", "done", "failed"]
    #: `verdict.status`; null until the run is done.
    status: Status | None
    #: `verdict.root.service`: the root cause, or the leading candidate of an INCONCLUSIVE
    #: verdict; null when the verdict names none or the run is not done.
    root_service: str | None
    #: UTC `YYYY-MM-DDThh:mm:ssZ` when the run's receipt was written (its file time, display
    #: only); null until the run is done.
    finished_at: str | None


class SearchResults(_Envelope):
    """`GET /search`: the best `limit` cases and runs for `query`, each list in a fixed order
    (best match first, then by id), with how many matched in all."""

    query: str
    limit: int
    cases: list[SearchCase]
    runs: list[SearchRun]
    cases_total: int
    runs_total: int


class RunRequest(_Envelope):
    """`POST /runs` body (06 §3.2)."""

    dataset: str
    case_id: str
    ai_mode: AIMode


class ReplayCheck(_Envelope):
    """One replay check of Causivra's report (10 §3.9 R1-R9), in the order it ran."""

    id: str
    ok: bool
    detail: str


class ReplayHash(_Envelope):
    """A hash the receipt records (`expected`) and the replay recomputed (`actual`); null when the
    replay stopped before it, or the run has no such hash (no agent trace with AI off)."""

    expected: str | None
    actual: str | None


class ReplayCardDiff(_Envelope):
    """Top-level card fields (03 §11.1) whose replayed value differs from the run's card, sorted
    and split: `narrative` is the prose and how it was made (`summary`, `narrator`), which a
    model may change; `deterministic` is everything else, and a change there means template or
    playbook code changed (10 §3.9 "Narrative-only mismatch"). `card_hash` is not listed."""

    narrative: list[str]
    deterministic: list[str]


class ReplayReport(_Envelope):
    """`replay_report` (06 §3.2; 10 §3.9): the replay's state and exit code with its meaning
    (`veyltrace_core.errors.ReplayExit`, e.g. 0 ok, 2 hash_mismatch, 6 narrative_mismatch), and
    the detail of Causivra's report once it finished: the checks, environment drift, the first
    divergent artifact and the three hashes. The lists are empty and the rest null until then,
    or when the command wrote no report. `card_diff` is the gateway's comparison of the replayed
    card with the run's card, present when both cards exist and their hashes differ."""

    run_id: str
    state: Literal["queued", "running", "done", "failed"]
    exit_code: int | None
    meaning: str | None
    error: str | None
    checks: list[ReplayCheck]
    env_drift: list[str]
    first_divergence: str | None
    verdict_hash: ReplayHash | None
    card_hash: ReplayHash | None
    agent_trace_head: ReplayHash | None
    card_diff: ReplayCardDiff | None


class LiveRequest(_Envelope):
    """`POST /live/diagnose` and `/live/snapshot` body (06 §3.4): minutes of data before the
    trigger, default `live.snapshot_before_min`."""

    before_min: int | None = Field(default=None, ge=1)


class LiveSnapshot(_Envelope):
    """`POST /live/snapshot` (06 §3.4): the content-derived id of the snapshot written."""

    snapshot_id: str


class LiveWatcher(_Envelope):
    """The alert watcher's state in `live_status` (06 §3.4). `off`: not running (`live.enabled`
    false, or an app built without it); `watching`: calling `detect_alert` every `interval_s`;
    `settling`: an alert fired at `pending_trigger_ns` (the breach start, data time) and the
    snapshot waits for `settle_s` of data after it. `last_alert_ns` is the breach start of the
    last alert fired, `alerts` how many fired and `checks` how many `detect_alert` calls ran since
    start; `last_check_ms` is the last call's wall time (06 OQ-5) and `last_error` the last
    failure (a detector exception, a snapshot conflict, a missing adapter), else null."""

    state: Literal["off", "watching", "settling"]
    interval_s: int
    cooldown_s: int
    settle_s: int
    last_alert_ns: int | None
    pending_trigger_ns: int | None
    alerts: int
    checks: int
    last_check_ms: float | None
    last_error: str | None


class LiveSeriesLine(_Envelope):
    """One display series of `GET /live/series` (06 §3.4): bucket starts (ns, data time) and
    values, at most `api.series_max_points` of them. `signal` is the RED letter (`latency`,
    `errors`, `span_rate`); `sli` names the series behind it (`latency_p99`, `error_rate`, a
    metric name when the buffer has no spans, or `span_rate`)."""

    service: str
    signal: Literal["latency", "errors", "span_rate"]
    sli: str
    unit: str
    t_ns: list[int]
    value: list[float]


class LiveSeries(_Envelope):
    """`GET /live/series` (06 §3.4): recent RED series of the buffer, display only. `latency` and
    `errors` are Anomara's entry-service SLIs, the series the watcher's `detect_alert` judges;
    `span_rate` is a plain count of the service's spans per bucket, per second. `entry_services`
    are the services the shared entry rule picks."""

    bucket_s: int
    entry_services: list[str]
    series: list[LiveSeriesLine]


class LiveStatus(_Envelope):
    """`live_status` (06 §3.4). Rows and bytes are per source; data times are ns; `requests`
    counts the receiver's accepted, duplicate and rejected bodies, `dropped` the batches the buffer
    refused by reason, `scrub` the converter's counters, and `watcher` the alert watcher's state."""

    receiving: bool
    seconds_since_last_batch: float | None
    rows: dict[str, int]
    bytes: dict[str, int]
    oldest_ns: int | None
    newest_ns: int | None
    requests: dict[str, int]
    dropped: dict[str, int]
    scrub: dict[str, int]
    snapshots: list[str]
    run_ids: list[str]
    watcher: LiveWatcher


# --- devices and pairing (06 §3.6; ADR 20261204-ak-connections-and-security) --------------------

DeviceScope = Literal["device", "admin"]


class DeviceInfo(_Envelope):
    """A paired device as the Devices view lists it. Never its token or the token's hash."""

    device_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    name: str
    #: `admin` may pair and revoke devices; `device` may use everything else.
    scope: DeviceScope
    #: UTC `YYYY-MM-DDThh:mm:ssZ`; empty for the v1.0 token, whose pairing time was not recorded.
    created_at: str
    last_seen_at: str | None
    #: The v1.0 per-install token (`gateway/token.sha256`), migrated as a device with `device`
    #: scope: v1.0 QR codes carried the token itself, so it may not pair or revoke devices.
    legacy: bool
    #: The device whose token made this request.
    current: bool


class DeviceList(_Envelope):
    items: list[DeviceInfo]
    #: The URL other devices pair with (the LAN listener), or null when the gateway listens on
    #: loopback only.
    pairing_url: str | None
    #: SHA-256 of the LAN listener's certificate (64 lower-case hex), which phones pin; null with
    #: no LAN listener or a publicly trusted certificate.
    fingerprint: str | None


class DeviceRenameRequest(_Envelope):
    #: The device's new name in the Devices list. The gateway cleans it as at pairing (control
    #: characters removed, spaces collapsed, at most 64 characters kept); it needs one visible
    #: character. Names may repeat: the console then adds the first digits of each device's id.
    name: str = Field(min_length=1, max_length=200)


class PairingRequest(_Envelope):
    #: `admin` pairs a device that may itself pair and revoke (a second computer's browser).
    scope: DeviceScope = "device"


class PairingCode(_Envelope):
    """A one-time pairing code and how to show it. Short-lived; never logged."""

    #: `XXXXX-XXXXX`, Crockford base32.
    code: str
    #: The gateway origin the device should use.
    url: str
    fingerprint: str | None
    scope: DeviceScope
    #: UTC `YYYY-MM-DDThh:mm:ssZ` and seconds from now.
    expires_at: str
    expires_in_s: int
    #: The QR code's text: compact JSON `{"code","fp","url","veyltrace_pair":2}`.
    payload: str
    #: The same as an SVG document (dark modules on a light background), for an `<img>`.
    qr_svg: str
    #: Whether `url` is reachable from other devices (false: loopback only, e.g. adb reverse).
    reachable_off_machine: bool


class PairingClaimRequest(_Envelope):
    #: As shown or scanned; case, spaces and dashes do not matter.
    code: str = Field(min_length=1, max_length=64)
    #: The device's name in the Devices list, e.g. "Pixel 8".
    name: str = Field(min_length=1, max_length=200)


class PairingClaim(_Envelope):
    """The new device's token: shown once, stored by the device, never again by the gateway."""

    token: str
    device: DeviceInfo


# --- telemetry import (06 §3.7, #685) -------------------------------------------------------------

#: Longest import name kept (as a device name, devices.clean_name).
IMPORT_NAME_MAX = 64
#: Longest file name kept in a report (a priori: a path's last part, never more).
FILE_NAME_MAX = 255
#: The latest incident time an import accepts (Unix ns): int64 with room for the windows added to it,
#: so arithmetic in Arrow's int64 never overflows (#685 review). About the year 2262.
INCIDENT_NS_MAX = 2**63 - 1 - 10**15


class ImportFile(_Envelope):
    """One file of an import: its name as the person chose it (display only, never a path on the
    engine's machine) and its text, OTLP/JSON as the Collector's `file` exporter writes it."""

    name: str = Field(min_length=1, max_length=FILE_NAME_MAX)
    content: str


class ImportRequest(_Envelope):
    """`POST /imports` body. `incident_ns`: when the problem started or was noticed (Unix ns);
    absent, the newest data time is used, as for "Diagnose now". `name` labels the import in the
    list of imports; it never reaches a run."""

    files: list[ImportFile] = Field(min_length=1)
    name: str | None = Field(default=None, max_length=IMPORT_NAME_MAX)
    incident_ns: int | None = Field(default=None, ge=1, le=INCIDENT_NS_MAX)


class ImportProblem(_Envelope):
    """One problem in one file: `line` is the 1-based line of a JSON-lines file, null for the file
    as a whole; `message` is one plain sentence."""

    line: int | None
    message: str


class ImportFileReport(_Envelope):
    """What the import found in one file: export requests read, rows per signal after conversion
    (`spans`, `metrics`, `logs`), its problems (at most `imports.max_problems_per_file`; `more`
    counts the rest) and notes that do not stop the import."""

    name: str
    requests: int
    rows: dict[str, int]
    problems: list[ImportProblem]
    more: int
    warnings: list[str]


class ImportedFile(_Envelope):
    """A file of a finished import: name, size in bytes (UTF-8) and SHA-256 of its text."""

    name: str
    bytes: int
    sha256: str


class ImportRecord(_Envelope):
    """An imported case (06 §3.7): a case of dataset `live` like a "Diagnose now" snapshot.
    `incident_given` says whether `incident_ns` came from the person or is the newest data time;
    `data_start_ns` and `data_end_ns` bound the data kept; `rows` per canonical table;
    `imported_at` is UTC `YYYY-MM-DDThh:mm:ssZ`, the last time these files were imported."""

    case_id: str
    dataset: str
    snapshot_id: str
    name: str | None
    incident_ns: int
    incident_given: bool
    data_start_ns: int
    data_end_ns: int
    rows: dict[str, int]
    files: list[ImportedFile]
    imported_at: str


class ImportResult(_Envelope):
    """`POST /imports` (201): the case, whether the same files were imported before (the same case
    id: the id is derived from the data), rows outside the case's time window (left out), notes,
    and the per-file reports."""

    case: ImportRecord
    already_imported: bool
    rows_outside: int
    warnings: list[str]
    files: list[ImportFileReport]


class ImportRejected(_Envelope):
    """`POST /imports` 422 `import_invalid`: the error envelope of 06 §3.1 plus the per-file
    reports, so every problem of every file is shown at once. Nothing was written."""

    error: ErrorDetail
    files: list[ImportFileReport]


class ImportList(_Envelope):
    """`GET /imports`: the limits a client checks before sending, and the imports on this
    machine, newest first."""

    max_bytes: int
    max_files: int
    items: list[ImportRecord]


class ImportDiagnoseRequest(_Envelope):
    """`POST /imports/{case_id}/diagnose` body: the AI mode of the run (default
    `jobs.default_ai_mode`); replay needs a recorded run, so it is not offered here."""

    ai_mode: Literal["off", "record"] | None = None
