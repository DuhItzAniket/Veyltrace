"""The job runner (06 §2): one worker thread and a FIFO queue in front of `run_case`.

One worker: a run may use 3 GB of RAM and the LLM runtime has one slot (02 §9). The run id is
computed first with core's `plan_run_id` (02 §4.1), so `POST /runs` is idempotent. A job is
`run_case` on disk (package rule 1); a finished run is its directory.

A replay is Causivra's command with `--report` and `--keep` into a temp directory: the report's
detail goes into the job (06 §3.2 `replay_report`), and the kept card is compared field by field
with the run's card, so a narrative-only mismatch says which fields differ (10 §3.9). The temp
directory is deleted when the replay ends; replay results stay in memory.

Listeners (`listen`) see every job event after it is recorded, in the worker thread; the live
session forwards its runs' events to `/live/events` this way (06 §3.4). A listener that raises is
logged and never fails the run.
"""

from __future__ import annotations

import json
import queue
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, cast

from pydantic import ValidationError

from veyltrace_core.ids import AIMode
from veyltrace_core.log import get_logger
from veyltrace_core.pipeline import StepEvent, plan_run_id, run_case
from veyltrace_core.steps import STEPS
from veyltrace_gateway.api_models import ReplayCardDiff, ReplayCheck, ReplayHash

__all__ = [
    "NARRATIVE_CARD_FIELDS",
    "Job",
    "JobListener",
    "JobRunner",
    "JobState",
    "ReplayJob",
    "card_diff",
    "report_detail",
]

JobState = Literal["queued", "running", "done", "failed"]
#: Card fields (03 §11.1) a model may change: the prose and how it was produced (10 §3.9).
NARRATIVE_CARD_FIELDS: Final = frozenset({"summary", "narrator"})
_SELF_HASH: Final = "card_hash"
_CARD: Final = "card.json"
_HASHES: Final = ("verdict_hash", "card_hash", "agent_trace_head")
_LOG: Final = get_logger(__name__)
#: Called with the job and one event it just recorded (`JobRunner.listen`).
JobListener = Callable[["Job", dict[str, Any]], None]


@dataclass
class Job:
    """One requested run. `events` are the step events in order (the SSE stream replays them)."""

    run_id: str
    dataset: str
    case_id: str
    ai_mode: AIMode
    overrides: dict[str, Any] = field(default_factory=lambda: {})  # config overrides (live runs)
    #: Extra `run_case` plan fields: the MCP server's derived verify_hypothesis run (06 §4) passes
    #: its locked config, fixed run id, restart step, source run and external proposals here.
    plan: dict[str, Any] = field(default_factory=lambda: {})
    state: JobState = "queued"
    step: int = 0
    step_name: str = STEPS[0].name
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=lambda: [])
    finished: threading.Event = field(default_factory=threading.Event)


@dataclass
class ReplayJob:
    """One replay of a finished run's receipt (06 §3.2): the replay command's exit code (0-6)."""

    run_id: str
    state: JobState = "queued"
    exit_code: int | None = None
    error: str | None = None
    #: `replay_report` fields from Causivra's report and the card comparison (`report_detail`).
    detail: dict[str, Any] = field(default_factory=lambda: {})
    finished: threading.Event = field(default_factory=threading.Event)


def report_detail(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The `replay_report` fields of Causivra's report (10 §3.9 "Report"); ValueError when it is
    not that shape."""
    try:
        checks = [ReplayCheck.model_validate(c) for c in cast(list[Any], raw["checks"])]
        drift = cast(list[Any], raw["env_drift"])
        if not isinstance(drift, list) or not all(isinstance(d, str) for d in drift):
            raise ValueError(f"env_drift must be a list of strings, got {drift!r}")
        divergence = raw["first_divergence"]
        if divergence is not None and not isinstance(divergence, str):
            raise ValueError(f"first_divergence must be a string or null, got {divergence!r}")
        hashes = {k: ReplayHash.model_validate(raw[k]) for k in _HASHES}
    except (KeyError, TypeError, ValidationError) as exc:
        raise ValueError(f"not a replay report: {exc}") from exc
    return {"checks": checks, "env_drift": [str(d) for d in drift], "first_divergence": divergence, **hashes}


def card_diff(recorded: Path, replayed: Path) -> ReplayCardDiff | None:
    """The top-level fields where the replayed card differs from the run's, or None when either
    card is missing or unreadable, or the two card hashes agree."""
    try:
        before, after = (json.loads(p.read_bytes()) for p in (recorded, replayed))
    except (OSError, ValueError):
        return None
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    old, new = cast(dict[str, Any], before), cast(dict[str, Any], after)
    if old.get(_SELF_HASH) == new.get(_SELF_HASH):
        return None
    changed = sorted(k for k in old.keys() | new.keys() if k != _SELF_HASH and old.get(k) != new.get(k))
    return ReplayCardDiff(
        narrative=[k for k in changed if k in NARRATIVE_CARD_FIELDS],
        deterministic=[k for k in changed if k not in NARRATIVE_CARD_FIELDS],
    )


class JobRunner:
    """FIFO runner with one worker thread, started on the first submit."""

    def __init__(self, runs_root: Path, *, commit: str | None = None, config_dir: Path | None = None) -> None:
        self._root, self._commit, self._config_dir = runs_root, commit, config_dir
        self._queue: queue.Queue[Callable[[], None]] = queue.Queue()  # runs and replays, in order
        self._jobs: dict[str, Job] = {}
        self._replays: dict[str, ReplayJob] = {}
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._listeners: list[JobListener] = []

    def listen(self, listener: JobListener) -> None:
        """Call `listener(job, event)` after each run event is recorded (module docstring)."""
        with self._lock:
            self._listeners.append(listener)

    def _emit(self, job: Job, event: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(job, event)
            except Exception as exc:  # a listener never fails the run
                _LOG.warning("job_listener_failed", run_id=job.run_id, error=f"{type(exc).__name__}: {exc}")

    def plan_run_id(
        self, case_id: str, ai_mode: AIMode, dataset: str, overrides: Mapping[str, Any] | None = None
    ) -> str:
        """The run id `run_case` will use for this job (02 §4.1)."""
        return plan_run_id(dataset, case_id, ai_mode, dict(overrides or {}), **self._plan())

    def _plan(self) -> dict[str, Any]:
        """The `run_case` plan of every job; `plan_run_id` needs the same one."""
        plan: dict[str, Any] = {"runs_root": self._root, "config_dir": self._config_dir}
        if self._commit is not None:
            plan["code_commit"] = self._commit
        return plan

    def get(self, run_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(run_id)

    def jobs(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.run_id)

    def submit(
        self,
        dataset: str,
        case_id: str,
        ai_mode: AIMode,
        run_id: str,
        overrides: Mapping[str, Any] | None = None,
        plan: Mapping[str, Any] | None = None,
    ) -> Job:
        """Queue a run, or return the job already queued or running under `run_id`. An ended job is
        replaced: the caller found no finished run, so it failed or its directory lost the receipt.
        `plan` adds `run_case` plan fields to the runner's own (`Job.plan`)."""
        with self._lock:
            job = self._jobs.get(run_id)
            if job is not None and job.state in ("queued", "running"):
                return job
            job = Job(run_id, dataset, case_id, ai_mode, dict(overrides or {}), dict(plan or {}))
            self._jobs[run_id] = job
            self._start()
        self._queue.put(lambda: self._run(job))
        return job

    def replay(self, run_id: str) -> ReplayJob | None:
        with self._lock:
            return self._replays.get(run_id)

    def submit_replay(self, run_id: str, receipt: Path, command: Callable[[list[str]], int]) -> ReplayJob:
        """Queue the replay entry point on `receipt` unless one is queued or running; it gets
        `[receipt, --report, <file>, --keep, <dir>]` (Causivra's `replay.main` arguments)."""
        with self._lock:
            job = self._replays.get(run_id)
            if job is not None and job.state in ("queued", "running"):
                return job
            job = ReplayJob(run_id=run_id)
            self._replays[run_id] = job
            self._start()
        self._queue.put(lambda: self._replay(job, receipt, command))
        return job

    def _start(self) -> None:
        if self._worker is None:  # caller holds the lock
            self._worker = threading.Thread(target=self._work, name="veyltrace-jobs", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while True:
            self._queue.get()()

    def _replay(self, job: ReplayJob, receipt: Path, command: Callable[[list[str]], int]) -> None:
        with self._lock:
            job.state = "running"
        detail: dict[str, Any] = {}
        with tempfile.TemporaryDirectory(prefix="veyltrace-replay-", ignore_cleanup_errors=True) as tmp:
            report, kept = Path(tmp) / "report.json", Path(tmp) / "rerun"
            try:
                code = int(command([str(receipt), "--report", str(report), "--keep", str(kept)]))
                error = None
            except Exception as exc:  # any failure is the replay's, never the worker thread's
                code, error = None, f"{type(exc).__name__}: {exc}"
            if report.is_file():
                try:
                    detail = report_detail(json.loads(report.read_bytes()))
                except (OSError, ValueError) as exc:  # a bad report must not strand the job
                    error = error or f"unreadable replay report: {exc}"
            detail["card_diff"] = card_diff(receipt.parent / _CARD, kept / _CARD)
        with self._lock:
            job.state, job.exit_code, job.error = ("done" if code is not None else "failed"), code, error
            job.detail = detail
        job.finished.set()

    def _run(self, job: Job) -> None:
        def progress(event: StepEvent) -> None:
            record: dict[str, Any] = {"step": event.index, "step_name": event.name, "event": event.event}
            with self._lock:
                job.step, job.step_name = event.index, event.name
                job.events.append(record)
            self._emit(job, record)

        with self._lock:
            job.state = "running"
        try:
            summary = run_case(
                job.dataset, job.case_id, job.ai_mode, job.overrides, progress=progress,
                **(self._plan() | job.plan),
            )  # fmt: skip
            ok, error = summary.outcome == "ok", summary.reason
            if ok and summary.run_id != job.run_id:  # the id contract of 02 §4.1 broke: say so
                ok, error = False, f"run id {summary.run_id} differs from the planned {job.run_id}"
        except Exception as exc:  # any failure is the job's, never the worker thread's
            ok, error = False, f"{type(exc).__name__}: {exc}"
        with self._lock:
            job.state, job.error = ("done", None) if ok else ("failed", error or "the run failed")
            final: dict[str, Any] = {"step": job.step, "step_name": job.step_name, "event": job.state}
            job.events.append(final)
        self._emit(job, final)
        job.finished.set()
