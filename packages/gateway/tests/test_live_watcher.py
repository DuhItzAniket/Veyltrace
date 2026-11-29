"""The live alert watcher, `/live/series` and `/live/events` (06 §3.4; X-10w, X-10s): synthetic span
streams with and without an entry-service breach, the cooldown, the settle and the event log."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from veyltrace_core.config import load_config
from veyltrace_core.io import TELEMETRY, arrow_schema
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root
from veyltrace_gateway import watcher as watcher_module
from veyltrace_gateway.app import create_app
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.jobs import Job, JobRunner
from veyltrace_gateway.live import live_event_stream, resume_from
from veyltrace_gateway.live_series import live_series
from veyltrace_gateway.session import LiveEvents, LiveSession
from veyltrace_gateway.settings import GatewaySettings, load_settings
from veyltrace_gateway.watcher import AlertWatcher

CONFIG = repo_root() / "config"
S = 1_000_000_000
T0 = 1_700_000_000 * S  # epoch-aligned to the 10 s bucket
BUCKET = 10 * S
PER_BUCKET = 10  # traces per bucket: above slo.min_spans (5)


def _spans(start: int, end: int, slow_from: int | None = None, slow_ms: int = 400) -> pa.Table:
    """Online-Boutique-like traces: a frontend server span calling cart, PER_BUCKET per 10 s bucket.
    From `slow_from` on, frontend takes `slow_ms` instead of 20-29 ms (an entry-service breach)."""
    rows: list[dict[str, Any]] = []
    n = 0
    for bucket in range(start, end, BUCKET):
        for i in range(PER_BUCKET):
            t = bucket + i * (BUCKET // PER_BUCKET)
            slow = slow_from is not None and t >= slow_from
            ms = slow_ms if slow else 20 + (n % 10)
            trace = f"{n:032x}"
            common = {
                "trace_id": trace,
                "kind": "server",
                "status": "unset",
                "status_code": None,
                "attrs_json": None,
            }
            rows.append({
                **common, "span_id": f"{2 * n:016x}", "parent_span_id": None, "service": "frontend",
                "component": "frontend", "operation": "GET /", "start_ns": t, "end_ns": t + ms * 1_000_000,
            })  # fmt: skip
            rows.append({
                **common, "span_id": f"{2 * n + 1:016x}", "parent_span_id": f"{2 * n:016x}",
                "service": "cart", "component": "cart", "operation": "Get", "start_ns": t + 1_000_000,
                "end_ns": t + 6_000_000,
            })  # fmt: skip
            n += 1
    return pa.Table.from_pylist(rows, schema=arrow_schema(TELEMETRY["spans"]))


def _buffer(*tables: pa.Table) -> LiveBuffer:
    buffer = LiveBuffer(60, 512, 10**9)
    for i, table in enumerate(tables):
        assert buffer.add("spans", table, f"batch-{i}") == "accepted"
    return buffer


def _settings() -> GatewaySettings:
    return replace(load_settings(CONFIG), live_enabled=True)


class _Rig:
    """A watcher over `buffer` with a fake monotonic clock and a stub `otlp_live` adapter."""

    def __init__(
        self, buffer: LiveBuffer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter: bool = True
    ):
        monkeypatch.setattr(watcher_module, "find_adapter", lambda dataset: object() if adapter else None)
        self.now = [0.0]
        self.settings = _settings()
        self.runner = JobRunner(tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
        self.queued: list[str] = []
        monkeypatch.setattr(self.runner, "submit", self._submit)  # no real runs in unit tests
        self.session = LiveSession(self.settings, self.runner, tmp_path / "runs")
        self.watcher = AlertWatcher(
            buffer, self.session, self.settings, load_config("anomara", config_dir=CONFIG, dataset="live"),
            root=lambda: tmp_path / "data", clock=lambda: self.now[0],
        )  # fmt: skip

    def _submit(self, dataset: str, case_id: str, ai_mode: Any, run_id: str, overrides: Any = None) -> Any:
        self.queued.append(run_id)
        return Job(run_id, dataset, case_id, ai_mode, dict(overrides or {}))

    def events(self) -> list[tuple[str, dict[str, Any]]]:
        return [(e.event, dict(e.data)) for e in self.session.events.after(0)]


def test_no_breach_no_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(_buffer(_spans(T0, T0 + 15 * 60 * S)), tmp_path, monkeypatch)
    rig.watcher.tick()
    status = rig.watcher.status()
    assert (status.state, status.alerts, status.checks, status.last_alert_ns) == ("watching", 0, 1, None)
    assert status.last_check_ms is not None and status.last_error is None
    assert rig.events() == [] and rig.session.snapshots() == []


def test_a_breach_fires_settles_and_snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    breach = T0 + 10 * 60 * S
    buffer = _buffer(_spans(T0, breach + 60 * S, slow_from=breach))
    rig = _Rig(buffer, tmp_path, monkeypatch)
    rig.watcher.tick()
    status = rig.watcher.status()
    assert (status.state, status.alerts, status.last_alert_ns, status.pending_trigger_ns) == (
        "settling", 1, breach, breach,
    )  # fmt: skip
    kind, alert = rig.events()[0]
    assert kind == "alert_fired" and alert["t_alert_ns"] == breach and alert["entry_services"] == ["frontend"]
    rig.watcher.tick()  # 60 s of data after the breach, 0 s of wall time: still settling
    assert rig.watcher.status().state == "settling" and rig.session.snapshots() == []
    buffer.add("spans", _spans(breach + 60 * S, breach + 130 * S, slow_from=breach), "more")
    rig.watcher.tick()  # the buffer now holds settle_s (120 s) after the breach
    status = rig.watcher.status()
    assert (status.state, status.pending_trigger_ns, status.last_error) == ("watching", None, None)
    [snapshot_id] = rig.session.snapshots()
    meta = json.loads((tmp_path / "data" / "live" / snapshot_id / "snapshot.json").read_bytes())
    assert meta == {"snapshot_id": snapshot_id, "t_trigger_ns": breach, "trigger": "watcher"}
    spans = pq.read_table(tmp_path / "data" / "live" / snapshot_id / "spans.parquet")
    starts = cast(list[int], spans.column("start_ns").to_pylist())
    newest = cast(list[int], buffer.tables("spans")[-1].column("start_ns").to_pylist())
    assert min(starts) == T0  # 20 min before the breach is before the data starts
    assert max(starts) <= breach + 120 * S < max(newest)  # the window ends at the settle
    kinds = [k for k, _ in rig.events()]
    assert kinds == ["alert_fired", "snapshot_written", "run_progress", "run_progress"]  # off, then record
    assert len(rig.queued) == 2 and rig.session.run_ids() == rig.queued


def test_settle_falls_back_to_wall_time_when_data_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    breach = T0 + 10 * 60 * S
    rig = _Rig(_buffer(_spans(T0, breach + 40 * S, slow_from=breach)), tmp_path, monkeypatch, adapter=False)
    rig.watcher.tick()
    rig.now[0] += rig.settings.live.settle_s - 1
    rig.watcher.tick()
    assert rig.watcher.status().state == "settling"
    rig.now[0] += 1
    rig.watcher.tick()
    status = rig.watcher.status()
    assert status.state == "watching" and len(rig.session.snapshots()) == 1
    assert status.last_error is not None and status.last_error.startswith("adapter_missing")
    assert rig.queued == []  # without the otlp_live adapter the snapshot is written, no run queued


def test_cooldown_holds_a_second_breach_and_a_later_one_fires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = T0 + 10 * 60 * S
    cooldown = _settings().watcher.cooldown_s * S
    calm = first + 5 * 60 * S
    buffer = _buffer(_spans(T0, first + 130 * S, slow_from=first))
    rig = _Rig(buffer, tmp_path, monkeypatch)
    rig.watcher.tick()
    rig.watcher.tick()  # settled: snapshot written
    assert rig.watcher.status().alerts == 1
    # Calm again, then a second breach inside the cooldown, then a third one after it.
    buffer.add("spans", _spans(first + 130 * S, calm), "calm")
    second = calm + 3 * 60 * S
    buffer.add("spans", _spans(calm, second), "calm-2")
    buffer.add("spans", _spans(second, first + cooldown - 6 * 60 * S, slow_from=second), "second")
    rig.watcher.tick()
    assert rig.watcher.status().alerts == 1  # starts within cooldown_s of the first alert: held
    third = first + cooldown + 60 * S
    buffer.add("spans", _spans(first + cooldown - 6 * 60 * S, third), "calm-3")
    buffer.add("spans", _spans(third, third + 60 * S, slow_from=third), "third")
    rig.watcher.tick()
    status = rig.watcher.status()
    assert (status.alerts, status.last_alert_ns, status.state) == (2, third, "settling")


def test_a_detector_failure_is_reported_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(_buffer(_spans(T0, T0 + 10 * 60 * S)), tmp_path, monkeypatch)

    def broken(*_: Any) -> None:
        raise RuntimeError("boom")

    rig.watcher._detect = broken  # pyright: ignore[reportPrivateUsage] # inject a failing detector
    rig.watcher.tick()
    status = rig.watcher.status()
    assert status.last_error == "detect_failed: RuntimeError: boom" and status.checks == 1


def test_the_watcher_thread_starts_with_the_app_only_when_live_is_enabled(tmp_path: Path) -> None:
    buffer = _buffer(_spans(T0, T0 + 60 * S))
    off = create_app(load_settings(CONFIG), config_dir=CONFIG, runs=tmp_path, live=buffer)
    on = create_app(_settings(), config_dir=CONFIG, runs=tmp_path, live=buffer)

    async def lifespan(app: Any) -> list[str]:
        states: list[str] = []
        async with app.router.lifespan_context(app):
            states.append((await _aget(app, "/api/v1/live/status"))["watcher"]["state"])
        return states

    assert asyncio.run(lifespan(off)) == ["off"]
    assert asyncio.run(lifespan(on)) == ["watching"]


def _get(app: Any, path: str, query: bytes = b"") -> Any:
    return asyncio.run(_aget(app, path, query))


async def _aget(app: Any, path: str, query: bytes = b"") -> Any:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": query, "root_path": "", "headers": [],
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return json.loads(b"".join(m.get("body", b"") for m in sent[1:]))


def test_live_series_shows_the_entry_slis_and_span_rate() -> None:
    breach = T0 + 10 * 60 * S
    buffer = _buffer(_spans(T0, breach + 60 * S, slow_from=breach))
    anomara = load_config("anomara", config_dir=CONFIG, dataset="live")
    series = live_series(buffer, anomara, "ob", None, None, 2000)
    assert series.bucket_s == 10 and series.entry_services == ["frontend"]
    lines = {(s.service, s.signal): s for s in series.series}
    assert sorted(lines) == [("frontend", "errors"), ("frontend", "latency"), ("frontend", "span_rate")]
    latency = lines["frontend", "latency"]
    assert (latency.sli, latency.unit, latency.t_ns[0], latency.t_ns[-1]) == (
        "latency_p99",
        "ms",
        T0,
        breach + 50 * S,
    )
    assert latency.value[-1] == pytest.approx(400.0) and latency.value[0] < 30
    assert set(lines["frontend", "span_rate"].value) == {PER_BUCKET / 10}
    cart = live_series(buffer, anomara, "ob", "cart", "span_rate", 3)
    assert [(s.service, s.signal, len(s.t_ns)) for s in cart.series] == [("cart", "span_rate", 3)]  # thinned
    assert live_series(buffer, anomara, "ob", "nobody", None, 2000).series == []
    assert live_series(LiveBuffer(30, 512, 300), anomara, "ob", None, None, 2000).series == []


def test_live_series_route_validates_the_signal(tmp_path: Path) -> None:
    app = create_app(
        load_settings(CONFIG), config_dir=CONFIG, runs=tmp_path, live=_buffer(_spans(T0, T0 + 60 * S))
    )
    body = _get(app, "/api/v1/live/series", b"service=frontend&signal=span_rate")
    assert [s["signal"] for s in body["series"]] == ["span_rate"]
    assert _get(app, "/api/v1/live/series", b"signal=throughput")["error"]["code"] == "invalid_request"
    no_live = create_app(load_settings(CONFIG), config_dir=CONFIG, runs=tmp_path)
    assert _get(no_live, "/api/v1/live/series")["error"]["code"] == "live_disabled"


def test_event_log_ids_resume_and_bound() -> None:
    events = LiveEvents(2)
    for i in range(3):
        events.publish("snapshot_written", {"i": i})
    assert [e.id for e in events.after(0)] == [2, 3]  # the oldest dropped past live.events_max
    assert resume_from(None, 3) == 3 and resume_from("x", 3) == 3 and resume_from("9", 3) == 3
    assert resume_from("1", 3) == 1


def test_event_stream_sends_the_backlog_then_new_events() -> None:
    events = LiveEvents(10)
    events.publish("alert_fired", {"t_alert_ns": 1})
    polls = [0]

    async def disconnected() -> bool:
        polls[0] += 1
        if polls[0] == 2:
            events.publish("run_progress", {"run_id": "r", "event": "queued"})
        return polls[0] > 3

    async def collect() -> list[bytes]:
        return [chunk async for chunk in live_event_stream(events, 0, 0.0, disconnected)]

    chunks = asyncio.run(collect())
    assert chunks[0].startswith(b":")
    assert chunks[1] == b'id: 1\nevent: alert_fired\ndata: {"t_alert_ns": 1}\n\n'
    assert chunks[2] == b'id: 2\nevent: run_progress\ndata: {"event": "queued", "run_id": "r"}\n\n'
    assert len(chunks) == 3


def test_live_run_step_events_are_forwarded(tmp_path: Path) -> None:
    runner = JobRunner(tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    session = LiveSession(_settings(), runner, tmp_path / "runs")
    live_job, other = Job("a" * 16, "live", "b" * 12, "off"), Job("c" * 16, "synth", "d" * 12, "off")
    session._run_ids.append(live_job.run_id)  # pyright: ignore[reportPrivateUsage] # as queue_runs does
    runner._emit(live_job, {"step": 1, "step_name": "ingest", "event": "started"})  # pyright: ignore[reportPrivateUsage]
    runner._emit(other, {"step": 1, "step_name": "ingest", "event": "started"})  # pyright: ignore[reportPrivateUsage]
    assert [dict(e.data) for e in session.events.after(0)] == [
        {"run_id": live_job.run_id, "step": 1, "step_name": "ingest", "event": "started"}
    ]
