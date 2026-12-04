"""The telemetry import (06 §3.7, #685): `GET /imports`, `POST /imports` and
`POST /imports/{case_id}/diagnose`, through the whole app (guards included) with Infralume's real
converter. The files are small synthetic OTLP/JSON, built here; no real telemetry.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from veyltrace_core.adapters import find_adapter
from veyltrace_core.config import load_config
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root
from veyltrace_gateway import imports
from veyltrace_gateway.__main__ import load_converter
from veyltrace_gateway.app import create_app, disk_security
from veyltrace_gateway.audit import AuditLog
from veyltrace_gateway.devices import DeviceRegistry, token_sha256
from veyltrace_gateway.guard import Security
from veyltrace_gateway.jobs import Job, JobRunner
from veyltrace_gateway.pairing import PairingCodes
from veyltrace_gateway.session import LIVE_OVERRIDES
from veyltrace_gateway.settings import GatewaySettings, ImportSettings, load_settings

CONFIG = repo_root() / "config"
T0 = 1_765_000_000_000_000_000  # 2025-12-06 05:46:40 UTC
S = 1_000_000_000
MIN = 60 * S
TOKEN = "import-test-token-0123456789abcdef0123456789"
Headers = list[tuple[bytes, bytes]]
JSON_HEADERS: Headers = [(b"content-type", b"application/json")]


# --- synthetic OTLP/JSON (the Collector file exporter's shape: one request per line) -------------


def _resource(service: str | None) -> dict[str, Any]:
    attrs = [] if service is None else [{"key": "service.name", "value": {"stringValue": service}}]
    return {"attributes": attrs}


def _spans(start_ns: int, count: int, service: str | None = "frontend", step_s: int = 10) -> dict[str, Any]:
    spans = [
        {
            "traceId": f"{start_ns // S + i:032x}", "spanId": f"{start_ns // S + i:016x}",
            "name": "GET /cart", "kind": 2, "startTimeUnixNano": str(start_ns + i * step_s * S),
            "endTimeUnixNano": str(start_ns + i * step_s * S + 50_000_000), "status": {"code": 0},
        }
        for i in range(count)
    ]  # fmt: skip
    return {"resourceSpans": [{"resource": _resource(service), "scopeSpans": [{"spans": spans}]}]}


def _gauge(start_ns: int, count: int, service: str = "cart", step_s: int = 15) -> dict[str, Any]:
    points = [{"timeUnixNano": str(start_ns + i * step_s * S), "asDouble": 0.5 + i % 3} for i in range(count)]
    metric = {"name": "process.cpu.utilization", "unit": "1", "gauge": {"dataPoints": points}}
    return {"resourceMetrics": [{"resource": _resource(service), "scopeMetrics": [{"metrics": [metric]}]}]}


def _logs(start_ns: int, count: int, service: str = "cart", step_s: int = 30) -> dict[str, Any]:
    records = [
        {
            "timeUnixNano": str(start_ns + i * step_s * S),
            "severityNumber": 9,
            "body": {"stringValue": f"ok {i}"},
        }
        for i in range(count)
    ]
    return {"resourceLogs": [{"resource": _resource(service), "scopeLogs": [{"logRecords": records}]}]}


def _jsonl(requests: Sequence[object]) -> str:
    return "".join(json.dumps(r) + "\n" for r in requests)


def _good_files() -> list[dict[str, str]]:
    """25 minutes of traces (JSON lines, 5 requests), metrics (one pretty-printed object) and logs."""
    traces = _jsonl([_spans(T0 + k * 5 * MIN, 30) for k in range(5)])
    metrics = json.dumps(_gauge(T0, 100), indent=2)
    logs = _jsonl([_logs(T0, 50)])
    return [
        {"name": "traces.jsonl", "content": traces},
        {"name": "metrics.json", "content": metrics},
        {"name": "logs.jsonl", "content": logs},
    ]


# --- the app, in process --------------------------------------------------------------------------


def _settings(**changes: Any) -> GatewaySettings:
    return dataclasses.replace(
        load_settings(CONFIG), **{"console_dist": None, "health_probe": False, **changes}
    )


def _app(
    tmp_path: Path, settings: GatewaySettings | None = None, *, converter: bool = True, **kw: Any
) -> Any:
    runner = JobRunner(tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    return create_app(
        settings or _settings(), config_dir=CONFIG, runs=tmp_path / "runs", jobs=runner,
        converter=load_converter() if converter else None, **kw,
    )  # fmt: skip


async def _call(app: Any, method: str, path: str, body: bytes, headers: Headers) -> tuple[int, Any]:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 18710),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    chunks = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, Any]:
        return chunks.pop() if chunks else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], json.loads(raw) if raw else None


def _post(app: Any, path: str, body: object, headers: Headers | None = None) -> tuple[int, Any]:
    raw = json.dumps(body).encode()
    return asyncio.run(_call(app, "POST", path, raw, JSON_HEADERS if headers is None else headers))


def _get(app: Any, path: str) -> tuple[int, Any]:
    return asyncio.run(_call(app, "GET", path, b"", []))


def _import(app: Any, files: list[dict[str, str]], **extra: object) -> tuple[int, Any]:
    return _post(app, "/api/v1/imports", {"files": files, **extra})


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    monkeypatch.setenv("VEYLTRACE_DATA", str(root))
    return root


def _problems(body: Any) -> dict[str, list[tuple[int | None, str]]]:
    return {f["name"]: [(p["line"], p["message"]) for p in f["problems"]] for f in body["files"]}


# --- good files -------------------------------------------------------------------------------------


def test_good_files_become_a_live_case_the_adapter_reads(tmp_path: Path, data: Path) -> None:
    app = _app(tmp_path)
    status, body = _import(app, _good_files(), name="  Checkout   outage ")
    assert status == 201, body
    case = body["case"]
    assert case["dataset"] == "live" and len(case["case_id"]) == 12 and len(case["snapshot_id"]) == 32
    assert case["name"] == "Checkout outage" and case["incident_given"] is False
    assert case["rows"] == {"metrics": 80, "logs": 40, "spans": 121, "events": 0}  # the window's rows
    newest = T0 + 4 * 5 * MIN + 29 * 10 * S
    assert case["incident_ns"] == newest  # the newest data time, like "Diagnose now"
    assert case["data_start_ns"] == newest - 20 * MIN and case["data_end_ns"] == newest
    assert [f["name"] for f in case["files"]] == ["traces.jsonl", "metrics.json", "logs.jsonl"]
    assert body["already_imported"] is False and body["rows_outside"] > 0
    assert [f["requests"] for f in body["files"]] == [5, 1, 1]
    assert body["files"][0]["rows"] == {"spans": 150, "metrics": 0, "logs": 0}
    assert any("newest data time" in w for w in body["warnings"])
    # Laid out and indexed exactly like a live snapshot.
    folder = data / "live" / case["snapshot_id"]
    assert sorted(p.name for p in folder.iterdir()) == [
        "events.parquet", "logs.parquet", "metrics.parquet", "snapshot.json", "spans.parquet",
    ]  # fmt: skip
    meta = json.loads((folder / "snapshot.json").read_text(encoding="utf-8"))
    assert meta == {"snapshot_id": case["snapshot_id"], "t_trigger_ns": newest, "trigger": "manual"}
    index = json.loads((data / "index" / "live.json").read_text(encoding="utf-8"))
    assert index == {case["case_id"]: f"live/{case['snapshot_id']}"}
    adapter = find_adapter("live")
    assert adapter is not None
    ref = adapter.resolve("live", case["case_id"], data)
    converted = adapter.convert(ref, load_config("infralume", config_dir=CONFIG, dataset="live"))
    assert converted.t_alert_hint_ns == newest and converted.hint_source == "live"
    assert converted.tables.spans.num_rows == 121
    # Listed, with the limits a client checks first.
    status, listing = _get(app, "/api/v1/imports")
    assert status == 200 and listing["max_files"] == 20 and listing["max_bytes"] == 64 * 1024 * 1024
    assert [i["case_id"] for i in listing["items"]] == [case["case_id"]]


def test_same_files_give_the_same_case(tmp_path: Path, data: Path) -> None:
    app = _app(tmp_path)
    first = _import(app, _good_files(), name="first")[1]
    second = _import(app, list(reversed(_good_files())), name="second")[1]
    assert second["case"]["case_id"] == first["case"]["case_id"]
    assert second["case"]["snapshot_id"] == first["case"]["snapshot_id"]
    assert second["already_imported"] is True and second["case"]["name"] == "second"
    assert len(_get(app, "/api/v1/imports")[1]["items"]) == 1


def test_a_given_incident_time_is_the_trigger(tmp_path: Path, data: Path) -> None:
    incident = T0 + 21 * MIN
    status, body = _import(_app(tmp_path), _good_files(), incident_ns=incident)
    assert status == 201, body
    case = body["case"]
    assert case["incident_ns"] == incident and case["incident_given"] is True
    assert case["data_end_ns"] <= incident + 8 * MIN  # the incident window's end (core.windows)
    assert not any("newest data time" in w for w in body["warnings"])


# --- refusals ---------------------------------------------------------------------------------------


def test_each_file_problem_is_named(tmp_path: Path, data: Path) -> None:
    bad_lines = _jsonl([_spans(T0, 3)]) + "{not json\n" + _jsonl([{"hello": 1}, [1, 2]]) + "\n"
    files = [
        {"name": "C:\\exports\\bad-lines.jsonl", "content": bad_lines},
        {"name": "unnamed.jsonl", "content": _jsonl([_spans(T0, 5, service=None)])},
        {"name": "zero.json", "content": json.dumps(_logs(0, 3, step_s=0))},
        {"name": "empty.jsonl", "content": "\n\n"},
        {"name": "array.json", "content": json.dumps([_spans(T0, 1)])},
        {"name": "broken.json", "content": '{\n  "resourceSpans": [\n'},
        {"name": "mixed.jsonl", "content": _jsonl([{**_spans(T0, 1), **_logs(T0, 1)}])},
        {"name": "good.jsonl", "content": _jsonl([_spans(T0, 3)])},
    ]
    status, body = _import(_app(tmp_path), files)
    assert status == 422 and body["error"]["code"] == "import_invalid"
    problems = _problems(body)
    assert problems["bad-lines.jsonl"] == [
        (2, "line 2 is not JSON (Expecting property name enclosed in double quotes at column 2)"),
        (3, "line 3 has no resourceSpans, resourceMetrics or resourceLogs"),
        (4, "line 4 is not a JSON object"),
    ]
    assert problems["unnamed.jsonl"][0][0] is None
    assert problems["unnamed.jsonl"][0][1].startswith("the spans have no service.name")
    assert problems["zero.json"] == [
        (None, "all log records have timestamp 0 (or none), so they cannot be placed in time")
    ]
    assert problems["empty.jsonl"] == [(None, "the file is empty")]
    assert "JSON array" in problems["array.json"][0][1]
    assert problems["broken.json"][0][1].startswith("the file is not valid JSON")
    assert "mixes resourceSpans and resourceLogs" in problems["mixed.jsonl"][0][1]
    assert problems["good.jsonl"] == []
    assert "nothing was imported" in body["error"]["message"]
    assert not (data / "live").exists() and not (data / "index").exists()


def test_problems_are_capped_per_file(tmp_path: Path, data: Path) -> None:
    settings = _settings(
        imports=ImportSettings(max_mb=64, max_files=20, max_problems_per_file=2, max_requests=20000)
    )
    status, body = _import(_app(tmp_path, settings), [{"name": "x.jsonl", "content": "x\n" * 7}])
    assert status == 422
    report = body["files"][0]
    assert [p["line"] for p in report["problems"]] == [1, 2] and report["more"] == 5


def test_too_little_data_before_the_incident(tmp_path: Path, data: Path) -> None:
    files = [{"name": "short.jsonl", "content": _jsonl([_spans(T0, 5)])}]  # 40 s of spans
    status, body = _import(_app(tmp_path), files)
    assert status == 422 and body["error"]["code"] == "not_enough_data"
    assert "cover only 40 s before the newest data" in body["error"]["message"]
    assert "more than 2 min" in body["error"]["message"]
    assert body["files"][0]["rows"]["spans"] == 5


@pytest.mark.parametrize("incident", [T0 - MIN, T0 + 60 * MIN])
def test_an_incident_time_outside_the_data(tmp_path: Path, data: Path, incident: int) -> None:
    status, body = _import(_app(tmp_path), _good_files(), incident_ns=incident)
    assert status == 422 and body["error"]["code"] == "incident_outside_data"
    assert "choose a time inside that span" in body["error"]["message"]


def test_an_incident_time_in_a_gap_of_the_data(tmp_path: Path, data: Path) -> None:
    gap = _jsonl([_spans(T0, 60), _spans(T0 + 60 * MIN, 60)])  # 10 min, 50 min gap, 10 min
    status, body = _import(_app(tmp_path), [{"name": "gap.jsonl", "content": gap}], incident_ns=T0 + 30 * MIN)
    assert status == 422 and body["error"]["code"] == "incident_outside_data"
    assert "a gap in the export" in body["error"]["message"]


def test_size_and_file_limits(tmp_path: Path, data: Path) -> None:
    settings = _settings(
        imports=ImportSettings(max_mb=1, max_files=2, max_problems_per_file=20, max_requests=20000)
    )
    app = _app(tmp_path, settings)
    big = [{"name": "big.jsonl", "content": "x" * (1024 * 1024)}]
    status, body = _import(app, big)
    assert status == 413 and body["error"]["code"] == "payload_too_large"
    assert "larger than 1 MiB together (imports.max_mb)" in body["error"]["message"]
    status, body = _import(app, _good_files())
    assert status == 422 and body["error"]["code"] == "too_many_files"
    assert _import(app, [])[0] == 422  # at least one file


def test_inputs_that_once_gave_500_are_named_problems(tmp_path: Path, data: Path) -> None:
    # #685 review: a lone surrogate (it failed after the case was written), deep nesting, an int64
    # overflow of the incident time. Each is a 422 now, and nothing is written.
    app = _app(tmp_path)
    # The file's own text holds a lone surrogate (the request body's JSON spells it as an escape).
    lone = _jsonl([_spans(T0, 3)]).replace("{", '{"note": "' + chr(0xD800) + '", ', 1)
    status, body = _import(app, [{"name": "odd.jsonl", "content": lone}])
    assert status == 422 and "not valid Unicode" in _problems(body)["odd.jsonl"][0][1]
    deep = "[" * 100_000 + "]" * 100_000
    files = [{"name": "deep.json", "content": deep}, {"name": "deep.jsonl", "content": "{}\n" + deep}]
    status, body = _import(app, files)
    assert status == 422
    assert "nested too deeply" in _problems(body)["deep.json"][0][1]
    assert _problems(body)["deep.jsonl"][-1][0] == 2
    status, body = _import(app, _good_files(), incident_ns=2**63)
    assert status == 422 and body["error"]["code"]
    assert not (data / "live").exists() and not (data / "index").exists()


def test_names_lose_invisible_characters_and_far_future_times_are_a_problem(
    tmp_path: Path, data: Path
) -> None:
    # #685 review: bidi and control characters must not reach the console or the record, and times
    # near int64's end overflow the case windows (a 500 before).
    app = _app(tmp_path)
    rlo, bell = chr(0x202E), chr(7)
    files = [{"name": f"C:\\exports\\evil{rlo}lmth.jsonl", "content": _good_files()[0]["content"]}]
    status, body = _import(app, files + _good_files()[1:], name=f"Checkout{bell}  {rlo}outage")
    assert status == 201, body
    assert body["case"]["name"] == "Checkout outage"
    assert body["case"]["files"][0]["name"] == "evil lmth.jsonl"
    far = _jsonl([_spans(2**63 - 10**12, 3)])
    status, body = _import(app, [{"name": "far.jsonl", "content": far}])
    assert status == 422
    assert _problems(body)["far.jsonl"] == [
        (None, "the file has timestamps after the year 2262, which cannot be placed in time")
    ]


def test_an_import_reads_at_most_max_requests(tmp_path: Path, data: Path) -> None:
    limits = ImportSettings(max_mb=64, max_files=20, max_problems_per_file=20, max_requests=3)
    lines = _jsonl([_spans(T0 + i * MIN, 1) for i in range(5)])
    status, body = _import(
        _app(tmp_path, _settings(imports=limits)), [{"name": "many.jsonl", "content": lines}]
    )
    assert status == 422
    assert _problems(body)["many.jsonl"] == [
        (4, "the import holds more than 3 export requests (imports.max_requests); import a shorter "
         "stretch around the problem")
    ]  # fmt: skip


def test_one_import_at_a_time(tmp_path: Path, data: Path) -> None:
    from veyltrace_gateway import imports

    held = imports._BUSY  # pyright: ignore[reportPrivateUsage] -- stands for an import in progress
    assert held.acquire(blocking=False)
    try:
        status, body = _import(_app(tmp_path), _good_files())
    finally:
        held.release()
    assert status == 409 and body["error"]["code"] == "import_busy"


def test_no_converter_is_503(tmp_path: Path, data: Path) -> None:
    status, body = _import(_app(tmp_path, converter=False), _good_files())
    assert status == 503 and body["error"]["code"] == "converter_missing"


# --- guards -----------------------------------------------------------------------------------------


def test_import_needs_the_token_and_refuses_other_sites(tmp_path: Path, data: Path) -> None:
    settings = _settings(auth_required=True)
    sec = settings.security
    security = Security(
        settings,
        DeviceRegistry(None, legacy_sha256=token_sha256(TOKEN), flush_s=sec.last_seen_flush_s),
        PairingCodes(None, ttl_s=sec.pairing_ttl_s, max_failures=sec.pairing_max_failures),
        AuditLog(data / "audit.log"),
    )
    app = _app(tmp_path, settings, security=security)
    files = {"files": _good_files()}
    status, body = _post(app, "/api/v1/imports", files)
    assert status == 401 and body["error"]["code"] == "unauthorized"
    origin = (b"origin", b"https://evil.example")
    bearer = (b"authorization", f"Bearer {TOKEN}".encode())
    cross = _post(app, "/api/v1/imports", files, [*JSON_HEADERS, bearer, origin])
    assert cross[0] == 403 and cross[1]["error"]["code"] == "cross_origin"
    simple = _post(app, "/api/v1/imports", files, [(b"content-type", b"text/plain"), origin])
    assert simple[0] == 403 and simple[1]["error"]["code"] == "cross_origin"
    events = [json.loads(x)["event"] for x in (data / "audit.log").read_text(encoding="utf-8").splitlines()]
    assert events == ["auth_failed", "cross_site_refused", "cross_site_refused"]  # refused before the route
    assert _post(app, "/api/v1/imports", files, [*JSON_HEADERS, bearer])[0] == 201


def test_an_import_is_audited(tmp_path: Path, data: Path) -> None:
    settings = _settings()
    app = _app(tmp_path, settings, security=disk_security(settings, data))
    assert _import(app, _good_files())[0] == 201
    lines = [json.loads(x) for x in (data / "gateway" / "audit.log").read_text(encoding="utf-8").splitlines()]
    assert [(x["event"], x["route"]) for x in lines] == [("import_requested", "/api/v1/imports")]


# --- running an imported case -----------------------------------------------------------------------


def test_diagnose_queues_a_live_protocol_run(
    tmp_path: Path, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = JobRunner(tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    queued: list[tuple[Any, ...]] = []

    def submit(dataset: str, case_id: str, ai_mode: Any, run_id: str, overrides: Any = None) -> Job:
        queued.append((dataset, case_id, ai_mode, run_id, dict(overrides or {})))
        return Job(run_id, dataset, case_id, ai_mode, dict(overrides or {}))

    monkeypatch.setattr(runner, "submit", submit)
    app = create_app(
        _settings(), config_dir=CONFIG, runs=tmp_path / "runs", jobs=runner, converter=load_converter()
    )
    assert _post(app, "/api/v1/imports/0123456789ab/diagnose", {})[1]["error"]["code"] == "import_not_found"
    assert _post(app, "/api/v1/imports/..%2F/diagnose", {})[0] == 404
    case_id = _import(app, _good_files())[1]["case"]["case_id"]
    status, body = _post(app, f"/api/v1/imports/{case_id}/diagnose", {})
    assert status == 202 and body["dataset"] == "live" and body["ai_mode"] == "off"
    expected = runner.plan_run_id(case_id, "off", "live", LIVE_OVERRIDES)
    assert queued == [("live", case_id, "off", expected, dict(LIVE_OVERRIDES))]
    assert body["run_id"] == expected
    assert _post(app, f"/api/v1/imports/{case_id}/diagnose", {"ai_mode": "replay"})[0] == 422


def test_a_missing_dateutil_is_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    # pyarrow tries to import dateutil on every array conversion and Python never caches a miss, so
    # the converter spent 90% of its time on path lookups (#685, found on the end-to-end import).
    monkeypatch.delitem(sys.modules, "dateutil.relativedelta", raising=False)
    imports.remember_missing_dateutil(lambda name: None)
    assert "dateutil.relativedelta" in sys.modules and sys.modules["dateutil.relativedelta"] is None
    with pytest.raises(ModuleNotFoundError):
        __import__("dateutil.relativedelta")
    monkeypatch.delitem(sys.modules, "dateutil.relativedelta")
    imports.remember_missing_dateutil(lambda name: object())  # installed: nothing changes
    assert "dateutil.relativedelta" not in sys.modules
