"""The live alert watcher (06 §3.4): Anomara's `detect_alert` on the buffer, then a settled snapshot.

Why Anomara's function: the live alert and the detected-alert protocol then share one definition
of "SLO breach" (03-anomara §3.8: 10 s buckets, trailing baseline, one-sided robust z ≥ `slo.k` on
`slo.persist_steps` buckets, entry services by the shared Causalith rule). The gateway holds no
analysis logic of its own (package rule 1): it builds an in-memory provisional manifest (`system`
from `live.system`, services and sources from the buffer, never written) and passes the buffer's
canonical tables, cut by `snapshot.window` like a snapshot, and `config/anomara.yaml`.

Every `watcher.interval_s` one `tick`:
1. While an alert is settling, write the snapshot once the buffer holds `live.settle_s` of data
   after the breach start, or once `live.settle_s` of wall time passed since the alert (data that
   stopped arriving must not hold the snapshot forever). The window is [`t_trig` −
   `live.snapshot_before_min`, `t_trig` + settle] with `trigger = watcher`; then queue the runs
   as "Diagnose now" does.
2. Otherwise call `detect_alert`. A breach that starts later than the last alert plus
   `watcher.cooldown_s` fires: `t_trig` is the breach start (data time), `alert_fired` is
   published and step 1 starts.

`detect_alert` returns the *first* breach in what it is given, so after an alert the watcher
passes only data from `last alert + cooldown − slo.window_s − slo.gap_s` on, with that as the
manifest's `data_start_ns`: the first bucket it can judge is then the first one the cooldown
allows, and a breach still in the buffer from the last alert cannot hide a new one. Before the
first alert it passes the whole buffer (06 OQ-5: `last_check_ms` reports each call's cost).

Clock use (06 §7): the monotonic clock for the settle fallback and the call's cost only. The
trigger time is a data time from the buffer, recorded in `snapshot.json` like a click's.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import pyarrow as pa

from veyltrace_anomara.alert import detect_alert
from veyltrace_anomara.settings import anomara_config
from veyltrace_contracts.models import (
    CaseManifest,
    CaseManifestAdapter,
    CaseManifestScrub,
    Sources,
)
from veyltrace_core.adapters import AlertDetection, find_adapter
from veyltrace_core.config import data_root
from veyltrace_core.errors import ContractValidationError
from veyltrace_core.io import TELEMETRY, TelemetryTables, contract_info
from veyltrace_core.log import get_logger
from veyltrace_gateway import __version__
from veyltrace_gateway.api_models import LiveWatcher
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.session import LiveSession
from veyltrace_gateway.settings import GatewaySettings
from veyltrace_gateway.snapshot import LIVE_DATASET, window

__all__ = ["PROVISIONAL_CASE_ID", "AlertWatcher", "Detect", "provisional_manifest"]

_NS_PER_S: Final = 1_000_000_000
_MS_PER_S: Final = 1000.0
#: The provisional manifest's case id: a placeholder no run ever uses (12 hex, 03 §2.1).
PROVISIONAL_CASE_ID: Final = "0" * 12
_ADAPTER: Final = "gateway-watcher"
_LOG: Final = get_logger(__name__)
Detect = Callable[[TelemetryTables, CaseManifest, Any], AlertDetection | None]
State = Literal["off", "watching", "settling"]


@dataclass(frozen=True)
class _Pending:
    t_trigger_ns: int
    fired_at: float


def _services(tables: dict[str, pa.Table]) -> list[str]:
    found: set[str] = set()
    for source in ("metrics", "logs", "spans"):
        found.update(s for s in tables[source].column("service").to_pylist() if s)
    return sorted(found)


def provisional_manifest(
    tables: dict[str, pa.Table], system: Any, start_ns: int, end_ns: int
) -> CaseManifest:
    """The in-memory manifest `detect_alert` reads (`services`, `system`, `data_start_ns`): built
    without validation, never written, never a run's (`hint_source = none`, no inputs)."""
    return CaseManifest.model_construct(
        schema_version=contract_info("case_manifest").version,
        case_id=PROVISIONAL_CASE_ID,
        dataset=LIVE_DATASET,
        system=system,
        t_alert_hint_ns=None,
        hint_source="none",
        data_start_ns=start_ns,
        data_end_ns=end_ns,
        sources=Sources.model_construct(
            metrics=tables["metrics"].num_rows > 0,
            logs=tables["logs"].num_rows > 0,
            traces=tables["spans"].num_rows > 0,
            events=False,
        ),
        services=_services(tables),
        inputs=[],
        adapter=CaseManifestAdapter.model_construct(name=_ADAPTER, version=__version__),
        scrub=CaseManifestScrub.model_construct(rules_version="none", dropped_attributes=0, dropped_rows=0),
    )


class AlertWatcher:
    """One watcher per live buffer; `tick` is one step (tests call it), `start` runs it every
    `watcher.interval_s` in a daemon thread until `stop`."""

    def __init__(
        self,
        buffer: LiveBuffer,
        session: LiveSession,
        settings: GatewaySettings,
        anomara: Any,
        *,
        converter_installed: Callable[[], bool] = lambda: True,
        root: Callable[[], Path] = data_root,
        clock: Callable[[], float] = time.monotonic,
        detect: Detect = detect_alert,
    ) -> None:
        """`anomara` is the Anomara EngineConfig (`load_config("anomara")`), as core passes it."""
        slo = anomara_config(anomara).slo
        self._lookback_ns = slo.window_ns + slo.gap_ns
        self._buffer, self._session, self._settings, self._anomara = buffer, session, settings, anomara
        self._converter_installed, self._root, self._clock, self._detect = (
            converter_installed,
            root,
            clock,
            detect,
        )
        self._cooldown_ns = settings.watcher.cooldown_s * _NS_PER_S
        self._settle_ns = settings.live.settle_s * _NS_PER_S
        self._lock = threading.Lock()
        self._state: State = "off"
        self._pending: _Pending | None = None
        self._last_alert: int | None = None
        self._alerts = self._checks = 0
        self._check_ms: float | None = None
        self._error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def status(self) -> LiveWatcher:
        with self._lock:
            return LiveWatcher(
                state=self._state,
                interval_s=self._settings.watcher.interval_s,
                cooldown_s=self._settings.watcher.cooldown_s,
                settle_s=self._settings.live.settle_s,
                last_alert_ns=self._last_alert,
                pending_trigger_ns=None if self._pending is None else self._pending.t_trigger_ns,
                alerts=self._alerts,
                checks=self._checks,
                last_check_ms=self._check_ms,
                last_error=self._error,
            )

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._state = "watching"
            self._thread = threading.Thread(target=self._loop, name="veyltrace-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join()
        with self._lock:
            self._state, self._thread = "off", None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # the watcher thread never dies
                self._fail("tick_failed", exc)
            self._stop.wait(self._settings.watcher.interval_s)

    def tick(self) -> None:
        """One watcher step (module docstring)."""
        with self._lock:
            pending = self._pending
            if self._state == "off":
                self._state = "watching"
        if pending is not None:
            self._settle(pending)
        else:
            self._check()

    def _check(self) -> None:
        stats = self._buffer.stats()
        if stats.newest_ns is None or stats.oldest_ns is None:
            return
        start = stats.oldest_ns
        with self._lock:
            last = self._last_alert
        if last is not None:
            start = max(start, last + self._cooldown_ns - self._lookback_ns)
        tables = {s: window(self._buffer, s, start, stats.newest_ns) for s in TELEMETRY}
        if not tables["spans"].num_rows and not tables["metrics"].num_rows:
            return
        manifest = provisional_manifest(tables, self._settings.live.system, start, stats.newest_ns)
        began = self._clock()
        try:
            found = self._detect(TelemetryTables(**tables), manifest, self._anomara)
        except Exception as exc:  # a detector failure is reported, and the next tick tries again
            self._fail("detect_failed", exc)
            return
        finally:
            with self._lock:
                self._checks += 1
                self._check_ms = (self._clock() - began) * _MS_PER_S
        if found is None or (last is not None and found.t_alert_ns <= last + self._cooldown_ns):
            return
        with self._lock:
            self._last_alert, self._alerts = found.t_alert_ns, self._alerts + 1
            self._pending, self._state = _Pending(found.t_alert_ns, self._clock()), "settling"
        _LOG.info("live_alert_fired", t_alert_ns=found.t_alert_ns, signal=found.signal)
        self._session.events.publish(
            "alert_fired",
            {
                "t_alert_ns": found.t_alert_ns, "entry_services": list(found.entry_services),
                "signal": found.signal, "threshold": found.threshold,
                "settle_s": self._settings.live.settle_s,
            },
        )  # fmt: skip

    def _settle(self, pending: _Pending) -> None:
        newest = self._buffer.stats().newest_ns
        settled = newest is not None and newest >= pending.t_trigger_ns + self._settle_ns
        if not settled and self._clock() - pending.fired_at < self._settings.live.settle_s:
            return
        with self._lock:
            self._pending, self._state = None, "watching"
        before = self._settings.live.snapshot_before_min
        try:
            snap = self._session.snapshot(
                self._buffer, self._root(), pending.t_trigger_ns, before, "watcher", self._settle_ns
            )
        except ContractValidationError as exc:
            self._fail("snapshot_conflict", exc)
            return
        if snap is None:
            self._note(f"buffer_empty: no live data in the {before} min before the alert")
            return
        if not self._converter_installed() or find_adapter(LIVE_DATASET) is None:
            self._note(f"adapter_missing: snapshot {snap.snapshot_id} written, no run queued")
            return
        self._session.queue_runs(snap)
        self._note(None)

    def _note(self, error: str | None) -> None:
        with self._lock:
            self._error = error
        if error is not None:
            _LOG.warning("live_watcher", error=error)

    def _fail(self, code: str, exc: Exception) -> None:
        self._note(f"{code}: {type(exc).__name__}: {exc}")
