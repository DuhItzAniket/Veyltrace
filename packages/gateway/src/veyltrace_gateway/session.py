"""The live session (06 §3.4): snapshot ids, live run ids and the live event log of this process.

Why one object: "Diagnose now" (a request thread) and the alert watcher (its own thread) both
write snapshots and queue runs, and `/live/status` and `/live/events` must see both the same way.
`LiveSession` holds the two id lists and the event log behind one lock, writes snapshots through
`write_snapshot` and queues one run per `live.ai_modes`, AI off first.

Events (`LiveEvents`) have increasing integer ids, so an SSE client that reconnects with
`Last-Event-ID` gets what it missed while the log still holds it (`live.events_max`, oldest
dropped first). Kinds: `alert_fired` (the watcher), `snapshot_written` (either trigger) and
`run_progress` (a live run was queued, or one of its step events, forwarded from the job runner).
Everything is in memory, lost on restart: enough for a demo session.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from veyltrace_gateway.api_models import RunStatus
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.jobs import Job, JobRunner
from veyltrace_gateway.runs import finished_run, finished_status, job_status
from veyltrace_gateway.settings import GatewaySettings
from veyltrace_gateway.snapshot import LIVE_DATASET, Snapshot, Trigger, write_snapshot

__all__ = ["LIVE_OVERRIDES", "EventKind", "LiveEvent", "LiveEvents", "LiveSession"]

#: Config overrides of every live run: the hint is the live trigger (02 §5.1; 03 §2.6).
LIVE_OVERRIDES: Final = {"core.alert.protocol": "live"}

EventKind = Literal["alert_fired", "snapshot_written", "run_progress"]


@dataclass(frozen=True)
class LiveEvent:
    id: int
    event: EventKind
    data: Mapping[str, Any]


class LiveEvents:
    """A bounded, thread-safe event log with increasing ids (the first event has id 1)."""

    def __init__(self, keep: int) -> None:
        self._events: deque[LiveEvent] = deque(maxlen=keep)
        self._last = 0
        self._lock = threading.Lock()

    def publish(self, event: EventKind, data: Mapping[str, Any]) -> LiveEvent:
        with self._lock:
            self._last += 1
            item = LiveEvent(self._last, event, dict(data))
            self._events.append(item)
            return item

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._last

    def after(self, event_id: int) -> list[LiveEvent]:
        """The events still held with an id greater than `event_id`, oldest first."""
        with self._lock:
            return [e for e in self._events if e.id > event_id]


class LiveSession:
    """Snapshots and live runs of this process, and their events (module docstring)."""

    def __init__(self, settings: GatewaySettings, runner: JobRunner, runs_root: Path) -> None:
        self._settings, self._runner, self._root = settings, runner, runs_root
        self.events = LiveEvents(settings.live.events_max)
        self._snapshots: list[str] = []
        self._run_ids: list[str] = []
        self._lock = threading.Lock()
        runner.listen(self._job_event)

    def snapshots(self) -> list[str]:
        with self._lock:
            return list(self._snapshots)

    def run_ids(self) -> list[str]:
        with self._lock:
            return list(self._run_ids)

    def snapshot(
        self,
        buffer: LiveBuffer,
        data_root: Path,
        at_ns: int,
        before_min: int,
        trigger: Trigger,
        settle_ns: int = 0,
    ) -> Snapshot | None:
        """`write_snapshot`, then record its id and publish `snapshot_written`; None when the
        window is empty. ContractValidationError passes through (the routes answer 409)."""
        snap = write_snapshot(buffer, data_root, at_ns, before_min, trigger, settle_ns)
        if snap is None:
            return None
        with self._lock:
            if snap.snapshot_id not in self._snapshots:
                self._snapshots.append(snap.snapshot_id)
        self.events.publish(
            "snapshot_written",
            {
                "snapshot_id": snap.snapshot_id, "case_id": snap.case_id,
                "t_trigger_ns": snap.t_trigger_ns, "trigger": trigger, "rows": snap.rows,
            },
        )  # fmt: skip
        return snap

    def queue_runs(self, snap: Snapshot) -> RunStatus:
        """One run per `live.ai_modes`, AI off first (06 §3.4); a run that already finished (the
        same snapshot twice) is not queued again. Returns the first run's status."""
        first: RunStatus | None = None
        for mode in self._settings.live.ai_modes:
            rid = self._runner.plan_run_id(snap.case_id, mode, LIVE_DATASET, LIVE_OVERRIDES)
            with self._lock:  # before submit, so the job's first event is already forwarded
                if rid not in self._run_ids:
                    self._run_ids.append(rid)
            done = finished_run(self._root, rid)
            if done:
                status = finished_status(done)
            else:
                status = job_status(
                    self._runner.submit(LIVE_DATASET, snap.case_id, mode, rid, LIVE_OVERRIDES)
                )
            self.events.publish(
                "run_progress",
                {
                    "run_id": rid, "case_id": snap.case_id, "ai_mode": mode, "event": "queued",
                    "state": status.state, "snapshot_id": snap.snapshot_id,
                },
            )  # fmt: skip
            first = first or status
        assert first is not None  # live.ai_modes is never empty (settings)
        return first

    def _job_event(self, job: Job, event: Mapping[str, Any]) -> None:
        """Forward a live run's step event (`JobRunner.listen`); other runs are not live."""
        with self._lock:
            live = job.run_id in self._run_ids
        if live:
            self.events.publish("run_progress", {"run_id": job.run_id, **event})
