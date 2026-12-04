"""`/api/v1/live/*` (06 §3.4): status, snapshot, "Diagnose now", display series and the event stream.

"Diagnose now" takes the click time as `t_trigger_ns` (02 §5.1 "Live"), writes the snapshot,
hashed, before any run starts (package rule 6), then queues one run per `live.ai_modes` with
`dataset = live`, AI off first (`LiveSession`, shared with the alert watcher). Infralume's
`otlp_live` adapter reads the snapshot and writes the hint (`hint_source = live`), and core's alert
step turns it into `alert.json`, so the gateway holds no analysis logic. The runs carry
`core.alert.protocol=live`, so `alert.json` records the live protocol (03 §2.6). A missing
converter or adapter is 503 before anything is written, as for the replay route's command. The
clock is injected so tests fix the trigger. `/live/series` is display only
(`veyltrace_gateway.live_series`); `/live/events` streams the session's event log as SSE and
resumes after `Last-Event-ID`. The snapshot and run id lists live in memory only (lost on restart,
never pruned): enough for a demo session.
"""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from veyltrace_core.adapters import find_adapter
from veyltrace_core.config import data_root, load_config
from veyltrace_core.errors import ContractValidationError
from veyltrace_gateway.api_models import (
    LiveRequest,
    LiveSeries,
    LiveSnapshot,
    LiveStatus,
    LiveWatcher,
    RunStatus,
)
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.live_series import Signal, live_series
from veyltrace_gateway.otlp import ReceiverCounters
from veyltrace_gateway.session import LIVE_OVERRIDES, LiveEvents, LiveSession
from veyltrace_gateway.settings import GatewaySettings
from veyltrace_gateway.snapshot import LIVE_DATASET, Snapshot
from veyltrace_gateway.watcher import AlertWatcher

__all__ = ["EVENT_STREAM", "LIVE_OVERRIDES", "live_event_stream", "live_router", "resume_from"]

#: OpenAPI of the live event stream (as `/runs/{run_id}/events`).
EVENT_STREAM: Final[dict[int | str, dict[str, Any]]] = {
    200: {
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
        "description": "alert_fired, snapshot_written and run_progress events with increasing ids",
    }
}
_OPENED: Final = b": live events\n\n"
_KEEPALIVE: Final = b": keep-alive\n\n"


def _sse(event_id: int, event: str, data: object) -> bytes:
    return f"id: {event_id}\nevent: {event}\ndata: {json.dumps(data, sort_keys=True)}\n\n".encode()


async def live_event_stream(
    events: LiveEvents,
    after: int,
    poll_s: float,
    disconnected: Callable[[], Awaitable[bool]],
    keepalive_s: float | None = None,
) -> AsyncIterator[bytes]:
    """The events after id `after`, then each new one as it is published, until the client goes.
    A comment line comes first, so the client sees the stream open before the first event, and
    another after every `keepalive_s` without an event, so a phone watching for alerts notices a
    dead connection and a router keeps an idle one open (`live.events_keepalive_s`, #685)."""
    yield _OPENED
    sent = after
    idle = 0.0
    while not await disconnected():
        for item in events.after(sent):
            yield _sse(item.id, item.event, item.data)
            sent, idle = item.id, 0.0
        await asyncio.sleep(poll_s)
        idle += poll_s
        if keepalive_s is not None and idle >= keepalive_s:
            yield _KEEPALIVE
            idle = 0.0


def resume_from(header: str | None, last: int) -> int:
    """`Last-Event-ID` as the id to resume after; absent, malformed or ahead of the log: only
    events published from now on."""
    if header is None or not header.strip().isdigit():
        return last
    return min(int(header.strip()), last)


def live_router(
    settings: GatewaySettings,
    buffer: LiveBuffer | None,
    counters: ReceiverCounters | None,
    runs_root: Path,
    runner: JobRunner,
    clock: Callable[[], int] = time.time_ns,
    *,
    session: LiveSession | None = None,
    watcher: AlertWatcher | None = None,
    anomara: Any = None,
) -> APIRouter:
    """`session` defaults to a new one over `runner`; `watcher` is the running alert watcher, or
    None (its status then reads `off`); `anomara` is the Anomara EngineConfig `/live/series`
    reads, loaded from `config/` on first use when not given."""
    router = APIRouter()
    state = session if session is not None else LiveSession(settings, runner, runs_root)
    engine: list[Any] = [anomara] if anomara is not None else []

    def anomara_config() -> Any:
        if not engine:
            engine.append(load_config("anomara", dataset=LIVE_DATASET))
        return engine[0]

    def watcher_status() -> LiveWatcher:
        if watcher is not None:
            return watcher.status()
        return LiveWatcher(
            state="off", interval_s=settings.watcher.interval_s, cooldown_s=settings.watcher.cooldown_s,
            settle_s=settings.live.settle_s, last_alert_ns=None, pending_trigger_ns=None, alerts=0,
            checks=0, last_check_ms=None, last_error=None,
        )  # fmt: skip

    def live() -> LiveBuffer:
        if buffer is None:
            raise ApiError(503, "live_disabled", "the live receiver is off (gateway.live.enabled)")
        return buffer

    def snapshot(request: LiveRequest | None) -> Snapshot:
        if counters is None or not counters.converter_installed:
            raise ApiError(503, "converter_missing", "Infralume's OTLP converter (O-07) is not installed")
        before = request.before_min if request and request.before_min else settings.live.snapshot_before_min
        if before > settings.live.buffer_minutes:
            raise ApiError(422, "invalid_request", f"before_min exceeds live.buffer_minutes ({before})")
        try:
            snap = state.snapshot(live(), data_root(), clock(), before, "manual")
        except ContractValidationError as exc:
            raise ApiError(409, "snapshot_conflict", str(exc)) from None
        if snap is None:
            raise ApiError(409, "buffer_empty", f"no live data in the last {before} min")
        return snap

    @router.get("/live/status", response_model=LiveStatus)
    def get_status() -> LiveStatus:
        stats = live().stats()
        tally = counters or ReceiverCounters()
        return LiveStatus(
            receiving=live().receiving(settings.live.receiving_s),
            seconds_since_last_batch=stats.seconds_since_last,
            rows=stats.rows,
            bytes=stats.bytes,
            oldest_ns=stats.oldest_ns,
            newest_ns=stats.newest_ns,
            requests={"accepted": tally.accepted, "duplicate": tally.duplicate, "rejected": tally.rejected},
            dropped=stats.dropped,
            scrub=dict(tally.scrub),
            snapshots=state.snapshots(),
            run_ids=state.run_ids(),
            watcher=watcher_status(),
        )

    @router.post("/live/snapshot", response_model=LiveSnapshot)
    def post_snapshot(request: LiveRequest | None = None) -> LiveSnapshot:
        return LiveSnapshot(snapshot_id=snapshot(request).snapshot_id)

    @router.post("/live/diagnose", status_code=202, response_model=RunStatus)
    def post_diagnose(request: LiveRequest | None = None) -> JSONResponse:
        live()
        if find_adapter(LIVE_DATASET) is None:
            raise ApiError(503, "adapter_missing", "Infralume's otlp_live adapter (O-07) is not installed")
        first = state.queue_runs(snapshot(request))  # AI off first (06 §3.4)
        code = 200 if first.state == "done" else 202  # as POST /runs for a finished run
        return JSONResponse(first.model_dump(mode="json"), status_code=code)

    @router.get("/live/series", response_model=LiveSeries)
    def get_series(service: str | None = None, signal: Signal | None = None) -> LiveSeries:
        return live_series(
            live(), anomara_config(), settings.live.system, service, signal, settings.series_max_points
        )

    @router.get("/live/events", response_class=StreamingResponse, responses=EVENT_STREAM)
    async def get_events(request: Request) -> StreamingResponse:
        live()
        after = resume_from(request.headers.get("last-event-id"), state.events.last_id)
        stream = live_event_stream(
            state.events, after, settings.events_poll_s, request.is_disconnected,
            settings.live.events_keepalive_s,
        )  # fmt: skip
        return StreamingResponse(
            stream, media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    return router
