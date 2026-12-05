"""Telemetry import (06 §3.7, #685): exported OTLP/JSON files become a case the console can run.

Why the live dataset: a customer's own telemetry has no adapter of its own, and the engines are
frozen at results-v1. The `otlp_live` adapter already reads exactly what an import needs, a folder
of canonical tables with a trigger time, so an import is written as one more snapshot
(`snapshot.write_tables`): `${VEYLTRACE_DATA}/live/<snapshot_id>/`, `snapshot.json` and the entry
in `index/live.json`, the same bytes a "Diagnose now" of the same rows and trigger would write.
Its runs carry `core.alert.protocol=live` like every live run, so `alert.json` records the
person's incident time as a trigger time, and replay works unchanged. No contract changes.

How a file is read: the Collector's `file` exporter writes one `Export{Trace,Metrics,Logs}Service
Request` per line (JSON lines); a file holding one such object, pretty-printed or not, is read too.
Each request goes through Infralume's converter, the same seam the live receiver uses (06 §3.3),
so names are normalised and secrets scrubbed by Infralume's rules; the gateway parses no
telemetry semantics. It only counts, for its messages, how many records a request holds, how many
have a `service.name` and how many a timestamp (`_census`), because the converter drops such
records silently (01 §6). Every problem of every file is collected (up to
`imports.max_problems_per_file` each) before anything is refused, and nothing is written while
any file has one.

The incident time is the person's, else the newest data time (the live trigger rule). Core's alert
step rejects a hint outside the data span (`core.alert.reject_hint_outside_span`) and a case whose
baseline window is empty (D-14), so both are checked here first with plain messages: the time must
lie inside the data, and the data must start before the end of the baseline window
(`core.windows.baseline_s`, resolved for dataset `live`). The case keeps the rows from
`live.snapshot_before_min` before the incident to the end of the incident window
(`core.windows.incident_s`); the rest is counted as left out.

Same files, same incident time → same snapshot id and case id (both derived from the written
bytes). The import's name and file list are a gateway record under `${VEYLTRACE_DATA}/gateway/
imports/`, never read by a run.
"""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import datetime as dt
import importlib.util
import json
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

import pyarrow as pa
import pyarrow.compute as pc
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from veyltrace_core import textio
from veyltrace_core.adapters import find_adapter
from veyltrace_core.canonical import canonical_json
from veyltrace_core.config import data_root
from veyltrace_core.errors import CaseRejected, ConfigError, ContractValidationError
from veyltrace_core.hashing import sha256_bytes
from veyltrace_core.ids import is_case_id
from veyltrace_core.io import TELEMETRY, conform_table, empty_table
from veyltrace_core.log import get_logger
from veyltrace_gateway.api_models import (
    FILE_NAME_MAX,
    IMPORT_NAME_MAX,
    INCIDENT_NS_MAX,
    ErrorBody,
    ErrorDetail,
    ImportDiagnoseRequest,
    ImportedFile,
    ImportFileReport,
    ImportList,
    ImportProblem,
    ImportRecord,
    ImportRejected,
    ImportRequest,
    ImportResult,
    RunStatus,
)
from veyltrace_gateway.buffer import TIME_COLUMN
from veyltrace_gateway.devices import visible_name
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.otlp import Converts, OtlpConverter
from veyltrace_gateway.runs import finished_run, finished_status, job_status
from veyltrace_gateway.session import LIVE_OVERRIDES
from veyltrace_gateway.settings import GatewaySettings
from veyltrace_gateway.snapshot import LIVE_DATASET, distinct_rows, write_tables

__all__ = [
    "IMPORTS_PATH",
    "IMPORT_RECORDS",
    "Windows",
    "import_router",
    "read_records",
    "remember_missing_dateutil",
    "windows_from",
]

#: The import route under the API prefix; the guards cap its body and audit it (auth.py).
IMPORTS_PATH: Final = "/api/v1/imports"
#: Import records under the data root, beside the devices and the audit log (never in `runs/`).
IMPORT_RECORDS: Final = ("gateway", "imports")
_NS_PER_S: Final = 1_000_000_000
_NS_PER_MIN: Final = 60 * _NS_PER_S
#: OTLP request kinds: top-level key → (converter function name, canonical source, record noun).
_KINDS: Final = {
    "resourceSpans": ("spans", "spans", "spans"),
    "resourceMetrics": ("metrics", "metrics", "metric points"),
    "resourceLogs": ("logs", "logs", "log records"),
}
#: Per request kind: the scope list, the leaf list and the leaf's time fields (any one nonzero).
_LEAVES: Final = {
    "resourceSpans": ("scopeSpans", "spans", ("startTimeUnixNano",)),
    "resourceMetrics": ("scopeMetrics", "metrics", ("timeUnixNano",)),
    "resourceLogs": ("scopeLogs", "logRecords", ("timeUnixNano", "observedTimeUnixNano")),
}
#: OTLP metric kinds whose `dataPoints` are a metric's points (opentelemetry-proto metrics.proto).
_METRIC_KINDS: Final = ("gauge", "sum", "histogram", "exponentialHistogram", "summary")
_TOO_DEEP: Final = "JSON nested too deeply to read (an OTLP request nests a few levels)"
_UNNAMED_HINT: Final = (
    "set the service.name resource attribute in the SDK (OTEL_SERVICE_NAME) or with the "
    "Collector's resource processor"
)
_UNUSABLE_HINT: Final = (
    "Veyltrace reads spans, log records, gauges and cumulative sums and histograms; delta "
    "metrics, exponential histograms and summaries are skipped"
)
_LOCK: Final = threading.Lock()
#: One conversion at a time: each holds a worker thread and several times its body's size in RAM
#: while it converts (#685 review). FastAPI reads and parses the body (at most `imports.max_mb`,
#: `auth.BodyLimit`) before the route runs, so a second upload is still read once before it gets
#: 409 `import_busy`; refusing it earlier would need the lock in the ASGI middleware.
_BUSY: Final = threading.Lock()
_LOG: Final = get_logger(__name__)

#: The 413 and 422 answers of `POST /imports` in OpenAPI.
_IMPORT_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    201: {"model": ImportResult, "description": "the case was written (or the same one existed)"},
    409: {"model": ErrorBody, "description": "another import is running (`import_busy`); try again after it"},
    413: {"model": ErrorBody, "description": "the files are larger than imports.max_mb together"},
    422: {
        "model": ImportRejected,
        "description": "a file has problems, or the incident time does not fit the data; nothing written",
    },
}
_RUN_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    200: {"model": RunStatus, "description": "the run already exists"},
    202: {"model": RunStatus, "description": "queued, or already queued or running"},
}


@dataclass(frozen=True)
class Windows:
    """`core.windows` in seconds relative to the alert (02 §5.1), as resolved for dataset `live`."""

    baseline_s: tuple[int, int]
    incident_s: tuple[int, int]


def windows_from(core: Mapping[str, Any]) -> Windows:
    """The two windows of core's section; a malformed one is a ConfigError (exit 4 at start-up)."""
    raw = core.get("windows")
    section = cast(Mapping[str, Any], raw) if isinstance(raw, Mapping) else {}

    def pair(key: str) -> tuple[int, int]:
        value: object = section.get(key)
        items = list(cast(list[object], value)) if isinstance(value, list | tuple) else []
        if len(items) != 2 or not all(isinstance(v, int) and not isinstance(v, bool) for v in items):
            raise ConfigError(f"core.windows.{key} must be a [start_s, end_s] pair, got {value!r}")
        return cast(int, items[0]), cast(int, items[1])

    return Windows(pair("baseline_s"), pair("incident_s"))


# --- reading the files ----------------------------------------------------------------------------


@dataclass
class _Census:
    """Records of one kind in one file: all, those with a service name, those also with a time."""

    records: int = 0
    named: int = 0
    timed: int = 0


@dataclass
class _File:
    """What one file gave: per-source tables, per-kind census, and its report so far."""

    name: str
    requests: int = 0
    tables: dict[str, list[pa.Table]] = field(default_factory=lambda: {s: [] for s in TELEMETRY})
    census: dict[str, _Census] = field(default_factory=lambda: {k: _Census() for k in _KINDS})
    problems: list[ImportProblem] = field(default_factory=lambda: [])
    more: int = 0
    warnings: list[str] = field(default_factory=lambda: [])

    def problem(self, line: int | None, message: str, cap: int) -> None:
        if len(self.problems) < cap:
            self.problems.append(ImportProblem(line=line, message=message))
        else:
            self.more += 1

    def rows(self) -> dict[str, int]:
        return {_KINDS[k][1]: sum(t.num_rows for t in self.tables[_KINDS[k][1]]) for k in _KINDS}

    def report(self) -> ImportFileReport:
        return ImportFileReport(
            name=self.name, requests=self.requests, rows=self.rows(), problems=self.problems,
            more=self.more, warnings=self.warnings,
        )  # fmt: skip


def _list(node: object, key: str) -> list[Mapping[str, Any]]:
    """`node[key]` as its list of objects; anything else counts as none (the converter reports
    a malformed request itself)."""
    if not isinstance(node, Mapping):
        return []
    value: object = cast(Mapping[str, object], node).get(key)
    if not isinstance(value, list):
        return []
    return [cast(Mapping[str, Any], v) for v in cast(list[object], value) if isinstance(v, Mapping)]


def _named(resource: Mapping[str, Any]) -> bool:
    """Whether a resource has a non-empty `service.name` string (01 §3.9: the service)."""
    for attribute in _list(resource.get("resource"), "attributes"):
        if attribute.get("key") == "service.name":
            value = attribute.get("value")
            text = (
                cast(Mapping[str, object], value).get("stringValue") if isinstance(value, Mapping) else None
            )
            return isinstance(text, str) and bool(text.strip())
    return False


def _nonzero(record: Mapping[str, Any], keys: tuple[str, ...]) -> bool:
    for key in keys:
        value = record.get(key)
        if (
            isinstance(value, int | str)
            and not isinstance(value, bool)
            and str(value).strip() not in ("", "0")
        ):
            return True
    return False


def _census(request: Mapping[str, Any], top: str) -> _Census:
    """Count the leaf records of one request (module docstring: for messages only)."""
    scope_key, leaf_key, times = _LEAVES[top]
    found = _Census()
    for resource in _list(request, top):
        named = _named(resource)
        for scope in _list(resource, scope_key):
            for leaf in _list(scope, leaf_key):
                points = (
                    [p for kind in _METRIC_KINDS for p in _list(leaf.get(kind), "dataPoints")]
                    if top == "resourceMetrics"
                    else [leaf]
                )
                found.records += len(points)
                if named:
                    found.named += len(points)
                    found.timed += sum(1 for p in points if _nonzero(p, times))
    return found


def _lines(content: str) -> Iterator[tuple[int, str]]:
    """(1-based line number, line) of every non-blank line, without copying the whole text."""
    start, number = 0, 0
    while start <= len(content):
        end = content.find("\n", start)
        end = len(content) if end == -1 else end
        number += 1
        line = content[start:end].strip()
        if line:
            yield number, line
        start = end + 1


def _requests(content: str, sheet: _File, cap: int) -> Iterator[tuple[int | None, object]]:
    """The file's export requests with their line (None: the file is one JSON object). Lines that
    are not JSON are recorded as problems and skipped."""
    text = content.removeprefix("﻿")
    if not text.strip():
        sheet.problem(None, "the file is empty", cap)
        return
    try:
        whole: object = json.loads(text)
    except RecursionError:
        sheet.problem(None, _TOO_DEEP, cap)
        return
    except json.JSONDecodeError as exc:
        # A pretty-printed object starts with a line of its own brace: report the file as a whole.
        pretty = text.lstrip().split("\n", 1)[0].strip() in ("{", "[")
        if exc.msg != "Extra data" and pretty:
            sheet.problem(
                None, f"the file is not valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}", cap
            )
            return
    else:
        if isinstance(whole, list):
            sheet.problem(
                None, "the file is a JSON array; export one request object per line (the Collector's "
                "file exporter does) or a single request object", cap,
            )  # fmt: skip
            return
        yield None, whole
        return
    for number, line in _lines(text):
        try:
            parsed: object = json.loads(line)
        except RecursionError:
            sheet.problem(number, f"line {number}: {_TOO_DEEP}", cap)
            continue
        except json.JSONDecodeError as exc:
            sheet.problem(number, f"line {number} is not JSON ({exc.msg} at column {exc.colno})", cap)
            continue
        yield number, parsed


def _where(line: int | None) -> str:
    return "the file" if line is None else f"line {line}"


@dataclass
class _Budget:
    """Export requests the whole import may still read (`imports.max_requests`)."""

    limit: int
    used: int = 0


def _unicode_problem(content: str) -> str | None:
    """Why `content` cannot be stored as UTF-8 (a lone surrogate such as U+D800, which a JSON escape
    can spell), or None."""
    try:
        content.encode("utf-8")
    except UnicodeEncodeError as exc:
        return f"the file holds text that is not valid Unicode (character {exc.start + 1})"
    return None


def _read_file(
    name: str,
    content: str,
    functions: Mapping[str, Converts],
    convert_settings: Mapping[str, Any],
    cap: int,
    budget: _Budget,
) -> _File:
    """Convert one file through Infralume's converter, collecting its problems (module docstring).
    Once the file has a problem nothing more is converted (the import is refused anyway, so only
    its problems matter), and past the import's request budget reading stops."""
    sheet = _File(name)
    unicode = _unicode_problem(content)
    if unicode is not None:
        sheet.problem(None, unicode, cap)
        return sheet
    for line, request in _requests(content, sheet, cap):
        budget.used += 1
        if budget.used > budget.limit:
            sheet.problem(
                line, f"the import holds more than {budget.limit} export requests (imports.max_requests); "
                "import a shorter stretch around the problem", cap,
            )  # fmt: skip
            break
        if not isinstance(request, Mapping):
            sheet.problem(line, f"{_where(line)} is not a JSON object", cap)
            continue
        body = cast(Mapping[str, Any], request)
        tops = [k for k in _KINDS if k in body]
        if not tops:
            sheet.problem(line, f"{_where(line)} has no resourceSpans, resourceMetrics or resourceLogs", cap)
            continue
        if len(tops) > 1:
            sheet.problem(
                line, f"{_where(line)} mixes {' and '.join(tops)}; one export request holds one", cap
            )
            continue
        top = tops[0]
        sheet.requests += 1
        if sheet.problems or sheet.more:
            continue  # refused anyway: keep finding problems, convert nothing more
        counted = _census(body, top)
        for attr in ("records", "named", "timed"):
            setattr(sheet.census[top], attr, getattr(sheet.census[top], attr) + getattr(counted, attr))
        function, source, _ = _KINDS[top]
        try:
            table, _scrub = functions[function](body, convert_settings)
            sheet.tables[source].append(conform_table(TELEMETRY[source], table))
        except CaseRejected as exc:
            detail = (exc.detail or str(exc)).removeprefix("malformed OTLP request: ")
            sheet.problem(line, f"{_where(line)} could not be read: {detail}", cap)
        except Exception as exc:  # a converter bug: name it, keep reading the other lines
            _LOG.warning("import_conversion_failed", file=name, line=line, error=type(exc).__name__)
            sheet.problem(line, f"{_where(line)} could not be converted ({type(exc).__name__}: {exc})", cap)
    _judge(sheet, cap)
    return sheet


def _judge(sheet: _File, cap: int) -> None:
    """File-level problems and notes from the census (module docstring)."""
    if sheet.problems or sheet.more:
        return
    if not sheet.requests:
        return  # every line already had a problem, or the file was empty
    total = sum(c.records for c in sheet.census.values())
    if total == 0:
        sheet.problem(None, "the file holds no spans, metric points or log records", cap)
        return
    for top, counted in sheet.census.items():
        noun = _KINDS[top][2]
        if not counted.records:
            continue
        if not counted.named:
            sheet.problem(
                None, f"the {noun} have no service.name, so Veyltrace cannot tell which service sent "
                f"them; {_UNNAMED_HINT}", cap,
            )  # fmt: skip
        elif not counted.timed:
            sheet.problem(
                None, f"all {noun} have timestamp 0 (or none), so they cannot be placed in time", cap
            )
        else:
            if counted.named < counted.records:
                sheet.warnings.append(
                    f"{counted.records - counted.named} {noun} have no service.name and were left out"
                )
            if counted.timed < counted.named:
                sheet.warnings.append(
                    f"{counted.named - counted.timed} {noun} have no timestamp and were left out"
                )
    if not sheet.problems and not any(sheet.rows().values()):
        sheet.problem(None, f"none of the data in the file could be used; {_UNUSABLE_HINT}", cap)
    if not sheet.problems:
        # Times this close to int64's end overflow once the case's windows are added (a 500 before
        # the #685 review); no real export has them.
        found = [_bounds({source: table}) for source, tables in sheet.tables.items() for table in tables]
        newest = max((b[1] for b in found if b is not None), default=None)
        if newest is not None and newest > INCIDENT_NS_MAX:
            sheet.problem(
                None, "the file has timestamps after the year 2262, which cannot be placed in time", cap
            )


# --- checking the time and writing ---------------------------------------------------------------


def _utc(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // _NS_PER_S, dt.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _duration(seconds: int) -> str:
    """`40 s`, `2 min`, `6 min 40 s`, `1 h 5 min`: plain durations for messages."""
    hours, rest = divmod(max(seconds, 0), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours} h"] if hours else []
    parts += [f"{minutes} min"] if minutes else []
    parts += [f"{secs} s"] if secs and not hours else []
    return " ".join(parts) or "0 s"


def _bounds(tables: Mapping[str, pa.Table]) -> tuple[int, int] | None:
    """Oldest and newest data time over all tables (spans by their start, as the live buffer)."""
    lows: list[int] = []
    highs: list[int] = []
    for source, table in tables.items():
        if table.num_rows:
            found = cast(dict[str, int | None], pc.min_max(table.column(TIME_COLUMN[source])).as_py())
            low, high = found["min"], found["max"]
            if low is not None and high is not None:
                lows.append(low)
                highs.append(high)
    return (min(lows), max(highs)) if lows else None


def _cut(source: str, table: pa.Table, start_ns: int, end_ns: int) -> pa.Table:
    when = table.column(TIME_COLUMN[source])
    low, high = pa.scalar(start_ns, pa.int64()), pa.scalar(end_ns, pa.int64())
    return table.filter(pc.and_(pc.greater_equal(when, low), pc.less_equal(when, high)))


class _Refused(Exception):
    """A 422 of `POST /imports` with the per-file reports (`ImportRejected`)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _incident(
    given: int | None,
    overall: tuple[int, int],
    kept: tuple[int, int] | None,
    window: tuple[int, int],
    windows: Windows,
) -> list[str]:
    """Notes on the incident time, or `_Refused` when core's alert step would reject the case:
    a time outside the files (`hint_outside_span`), no data at or after it in the case's window
    (the same, for the kept rows), or no data before the end of the baseline window (D-14).
    `overall` bounds the files, `kept` the rows inside `window`, the case's time window."""
    first, newest = overall
    t = newest if given is None else given
    span = f"{_utc(first)} to {_utc(newest)}"
    if given is not None and not first <= given <= newest:
        side = "before the oldest" if given < first else "after the newest"
        raise _Refused(
            "incident_outside_data",
            f"the incident time {_utc(given)} is {side} data in the files ({span}); choose a time "
            "inside that span, or leave it empty to use the newest data time",
        )
    if kept is None or kept[1] < t:
        raise _Refused(
            "incident_outside_data",
            f"the files hold no data from the incident time {_utc(t)} to {_utc(window[1])} (a gap in "
            f"the export?); choose a time when data was being recorded ({span})",
        )
    have_s = (t - kept[0]) // _NS_PER_S
    need_s = -windows.baseline_s[1]  # the baseline ends this long before the incident
    full_s = -windows.baseline_s[0]
    if kept[0] >= t - need_s * _NS_PER_S:
        when = "the incident time" if given is not None else "the newest data, used as the incident time"
        raise _Refused(
            "not_enough_data",
            f"the files cover only {_duration(have_s)} before {when} ({span}); Veyltrace needs more "
            f"than {_duration(need_s)} of data before the incident to compare against (its baseline "
            f"ends {_duration(need_s)} before it and starts up to {_duration(full_s)} before it). "
            "Export a longer stretch that starts well before the problem",
        )
    notes: list[str] = []
    if have_s < full_s:
        notes.append(
            f"the files hold {_duration(have_s)} of data before the incident; the baseline uses up to "
            f"{_duration(full_s)}, so the comparison rests on less data"
        )
    if given is None:
        notes.append(f"no incident time was given, so the newest data time ({_utc(newest)}) is used")
    return notes


def _clean_name(raw: str, limit: int) -> str:
    """A display name: the last path part, nothing invisible (control and bidi characters, as for a
    device name, `devices.visible_name`), at most `limit` characters."""
    last = re.split(r"[\\/]", raw)[-1]
    printable = "".join(ch if ch.isprintable() else " " for ch in last)
    return " ".join(printable.split())[:limit].strip() or "unnamed file"


def _imported(name: str, content: str) -> ImportedFile:
    raw = content.encode()
    return ImportedFile(name=name, bytes=len(raw), sha256=sha256_bytes(raw))


def _records_dir(data: Path) -> Path:
    return data.joinpath(*IMPORT_RECORDS)


def _now_iso(clock: Callable[[], float]) -> str:
    return dt.datetime.fromtimestamp(int(clock()), dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_records(data: Path) -> list[ImportRecord]:
    """Every import record on this machine, newest first (then by case id); unreadable ones are
    logged and left out."""
    folder = _records_dir(data)
    found: list[ImportRecord] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            found.append(ImportRecord.model_validate_json(textio.read_text(path)))
        except (OSError, ValueError, ValidationError) as exc:
            _LOG.warning("import_record_unreadable", file=path.name, error=type(exc).__name__)
    return sorted(found, key=lambda r: (r.imported_at, r.case_id), reverse=True)


def remember_missing_dateutil(
    find_spec: Callable[[str], object | None] = importlib.util.find_spec,
) -> None:
    """Make a missing `dateutil` fail fast. pyarrow tries `import dateutil.relativedelta` on every
    conversion of Python values to an array, and Python never caches a failed import, so each try
    walks every `sys.path` entry again: on Windows, with the workspace's many paths, that was 90% of
    the converter's time (12 tries and about 85 ms per OTLP request, measured 5 Dec 2026). A `None`
    entry in `sys.modules` is Python's documented "not importable" marker (importlib: import raises
    ModuleNotFoundError at once). Only looked up, never imported; nothing changes where dateutil is
    installed. `find_spec` is replaceable for tests."""
    if find_spec("dateutil") is None:
        sys.modules.setdefault("dateutil.relativedelta", None)  # pyright: ignore[reportArgumentType]  (the documented None marker)


def import_router(
    settings: GatewaySettings,
    runs_root: Path,
    runner: JobRunner,
    converter: OtlpConverter | None,
    convert_settings: Mapping[str, Any],
    windows: Windows,
    clock: Callable[[], float] = time.time,
) -> APIRouter:
    """`GET /imports`, `POST /imports` and `POST /imports/{case_id}/diagnose` (06 §3.7)."""
    remember_missing_dateutil()
    router = APIRouter()
    limits = settings.imports

    def rejected(code: str, message: str, files: list[_File]) -> JSONResponse:
        body = ImportRejected(
            error=ErrorDetail(code=code, message=message), files=[f.report() for f in files]
        )
        return JSONResponse(body.model_dump(mode="json"), status_code=422)

    @router.get("/imports", response_model=ImportList)
    def list_imports() -> ImportList:
        return ImportList(
            max_bytes=limits.max_bytes, max_files=limits.max_files, items=read_records(data_root())
        )

    @router.post("/imports", status_code=201, response_model=ImportResult, responses=_IMPORT_RESPONSES)
    def post_import(request: ImportRequest) -> JSONResponse:
        if not _BUSY.acquire(blocking=False):
            raise ApiError(409, "import_busy", "another import is running; try again when it is done")
        try:
            return run_import(request)
        finally:
            _BUSY.release()

    def run_import(request: ImportRequest) -> JSONResponse:
        if converter is None:
            raise ApiError(503, "converter_missing", "Infralume's OTLP converter (O-07) is not installed")
        if len(request.files) > limits.max_files:
            raise ApiError(
                422, "too_many_files",
                f"{len(request.files)} files; an import takes at most {limits.max_files} (imports.max_files)",
            )  # fmt: skip
        functions: dict[str, Converts] = {
            "spans": converter.spans, "metrics": converter.metrics, "logs": converter.logs,
        }  # fmt: skip
        cap = limits.max_problems_per_file
        budget = _Budget(limits.max_requests)
        files = [
            _read_file(
                _clean_name(f.name, FILE_NAME_MAX), f.content, functions, convert_settings, cap, budget
            )
            for f in request.files
        ]
        broken = [f for f in files if f.problems or f.more]
        if broken:
            count = sum(len(f.problems) + f.more for f in broken)
            names = ", ".join(f.name for f in broken)
            noun = "problem" if count == 1 else "problems"
            return rejected("import_invalid", f"{count} {noun} in {names}; nothing was imported", files)
        merged = {
            s: pa.concat_tables([empty_table(TELEMETRY[s]), *(t for f in files for t in f.tables[s])])
            for s in TELEMETRY
        }
        bounds = _bounds(merged)
        if bounds is None:  # every file passed, so this needs files whose rows all vanished
            return rejected("no_data", "the files hold no usable rows", files)
        t = bounds[1] if request.incident_ns is None else request.incident_ns
        start = t - settings.live.snapshot_before_min * _NS_PER_MIN
        end = t + windows.incident_s[1] * _NS_PER_S
        cut = {s: _cut(s, table, start, end) for s, table in merged.items()}
        kept = _bounds(cut)
        try:
            notes = _incident(request.incident_ns, bounds, kept, (start, end), windows)
        except _Refused as exc:
            return rejected(exc.code, exc.message, files)
        assert kept is not None  # _incident refuses an empty window
        outside = sum(merged[s].num_rows - cut[s].num_rows for s in TELEMETRY)
        if outside:
            notes.append(
                f"{outside} rows outside {_utc(start)} to {_utc(end)} were left out: the case keeps "
                f"{settings.live.snapshot_before_min} min before the incident and "
                f"{_duration(windows.incident_s[1])} after it"
            )
        tables = {s: distinct_rows(s, table) for s, table in cut.items()}
        # Everything the record needs, before anything is written: a failure after write_tables would
        # leave a case in the index with no import record (#685 review).
        imported = [_imported(f.name, raw.content) for f, raw in zip(files, request.files, strict=True)]
        data = data_root()
        try:
            known = {r.case_id for r in read_records(data)}
            snap = write_tables(data, tables, t, "manual")
        except ContractValidationError as exc:
            return rejected(
                "duplicate_rows",
                f"two different rows share one key, so the case cannot be written: {exc}",
                files,
            )
        assert snap is not None  # kept is not None: the window holds rows
        name = visible_name(request.name or "")[:IMPORT_NAME_MAX] or None
        record = ImportRecord(
            case_id=snap.case_id, dataset=LIVE_DATASET, snapshot_id=snap.snapshot_id, name=name,
            incident_ns=t, incident_given=request.incident_ns is not None, data_start_ns=kept[0],
            data_end_ns=kept[1], rows=snap.rows,
            files=imported,
            imported_at=_now_iso(clock),
        )  # fmt: skip
        with _LOCK:
            textio.write_bytes(
                _records_dir(data) / f"{snap.case_id}.json",
                canonical_json(record.model_dump(mode="json")) + b"\n",
            )
        _LOG.info("telemetry_imported", case_id=snap.case_id, files=len(files), rows=sum(snap.rows.values()))
        result = ImportResult(
            case=record, already_imported=snap.case_id in known, rows_outside=outside,
            warnings=notes, files=[f.report() for f in files],
        )  # fmt: skip
        return JSONResponse(result.model_dump(mode="json"), status_code=201)

    @router.post(
        "/imports/{case_id}/diagnose", status_code=202, response_model=RunStatus, responses=_RUN_RESPONSES
    )
    def post_diagnose(case_id: str, request: ImportDiagnoseRequest | None = None) -> JSONResponse:
        if not is_case_id(case_id) or case_id not in {r.case_id for r in read_records(data_root())}:
            raise ApiError(404, "import_not_found", f"no imported case {case_id!r} on this machine")
        if find_adapter(LIVE_DATASET) is None:
            raise ApiError(503, "adapter_missing", "Infralume's otlp_live adapter (O-07) is not installed")
        default = settings.default_ai_mode if settings.default_ai_mode != "replay" else "off"
        mode = request.ai_mode if request is not None and request.ai_mode is not None else default
        rid = runner.plan_run_id(case_id, mode, LIVE_DATASET, LIVE_OVERRIDES)
        pending = runner.get(rid)
        if pending is not None and pending.state in ("queued", "running"):
            return JSONResponse(job_status(pending).model_dump(mode="json"), status_code=202)
        found = finished_run(runs_root, rid)
        if found is not None:
            return JSONResponse(finished_status(found).model_dump(mode="json"), status_code=200)
        job = runner.submit(LIVE_DATASET, case_id, mode, rid, LIVE_OVERRIDES)
        return JSONResponse(job_status(job).model_dump(mode="json"), status_code=202)

    return router
