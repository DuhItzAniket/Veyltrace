"""The job runner (06 §2): one worker thread and a FIFO queue; every job runs in a child process.

One job at a time: a run may use 3 GB of RAM and the LLM runtime has one slot (02 §9). The run id is
computed first with core's `plan_run_id` (02 §4.1), so `POST /runs` is idempotent. A job is
`run_case` on disk (package rule 1); a finished run is its directory.

Where a job runs (#685): never in the gateway process. A run is CPU-bound Python, and in the
gateway it held the GIL against the OTLP receiver, the alert watcher and the API. `ChildWorker`
starts a fresh `python -I -m veyltrace_gateway.worker` per job (protocol in
`veyltrace_gateway.worker`), and the worker thread here only reads the child's progress lines. So
`/runs/{run_id}`, the event streams and the listeners see the same step events as before. The run
directory is byte for byte what `veyltrace diagnose` writes, because the child pins BLAS/OpenMP
threads as the CLI does. `-I` keeps the child to the installed packages, which is also how the
desktop app starts the gateway. Tests that patch `run_case` pass `veyltrace_gateway.testing.InlineWorker`,
which handles the same requests in this process.

`close` (the app's shutdown) stops the runner: no new job starts, and the running child is killed.
Every queued or running job then ends `failed` with `CANCELLED` as its error, so its waiters (MCP
tools, event streams) are released; a submit that races `close` is either queued ahead of the stop
or ends at once, never left queued. A killed run leaves its directory without a receipt. Such a
directory is never served, and the next run of that id clears it. The run's lock dies with the
process.

A replay is Causivra's command with `--report` and `--keep` into a temp directory, also run in the
child. The report's detail goes into the job (06 §3.2 `replay_report`), and the kept card is
compared field by field with the run's card, so a narrative-only mismatch says which fields differ
(10 §3.9). The temp directory is deleted when the replay ends; replay results stay in memory.

Listeners (`listen`) see every job event after it is recorded, in the worker thread. The live
session forwards its runs' events to `/live/events` this way (06 §3.4). A listener that raises is
logged and never fails the run.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, Literal, Protocol, cast

from pydantic import ValidationError

from veyltrace_core.ids import AIMode
from veyltrace_core.log import NAMESPACE, LogFormat, LogLevel, get_logger
from veyltrace_core.pipeline import plan_run_id
from veyltrace_core.steps import STEPS
from veyltrace_gateway.api_models import ReplayCardDiff, ReplayCheck, ReplayHash
from veyltrace_gateway.worker import MODULE as WORKER_MODULE
from veyltrace_gateway.worker import encode_plan

__all__ = [
    "CANCELLED",
    "NARRATIVE_CARD_FIELDS",
    "REPLAY_COMMAND",
    "ChildWorker",
    "Job",
    "JobListener",
    "JobRunner",
    "JobState",
    "ReplayJob",
    "Worker",
    "WorkerStopped",
    "card_diff",
    "report_detail",
    "worker_command",
]

JobState = Literal["queued", "running", "done", "failed"]
#: Card fields (03 §11.1) a model may change: the prose and how it was produced (10 §3.9).
NARRATIVE_CARD_FIELDS: Final = frozenset({"summary", "narrator"})
#: The error of a job that `close` stopped or never started.
CANCELLED: Final = "cancelled: the gateway shut down before the job finished"
#: Causivra's replay entry point, by name (`veyltrace.commands:replay`, as core's CLI uses).
REPLAY_COMMAND: Final = "replay"
#: How long a child that sent its result may take to exit before it is killed, and how long `close`
#: waits for the worker thread to mark the jobs (s; a priori: an interpreter exits in well under 1 s).
EXIT_GRACE_S: Final = 10.0
CLOSE_WAIT_S: Final = 10.0
_SELF_HASH: Final = "card_hash"
_CARD: Final = "card.json"
_HASHES: Final = ("verdict_hash", "card_hash", "agent_trace_head")
_KINDS: Final = frozenset({"progress", "result"})
#: The worker's log level: the gateway's own, rounded to the levels core's log knows.
_LEVELS: Final[tuple[tuple[int, LogLevel], ...]] = (
    (logging.DEBUG, "debug"),
    (logging.INFO, "info"),
    (logging.WARNING, "warning"),
)
_LOG: Final = get_logger(__name__)
#: Called with the job and one event it just recorded (`JobRunner.listen`).
JobListener = Callable[["Job", dict[str, Any]], None]
#: Called with each progress message of a request (`Worker.run`).
Progress = Callable[[Mapping[str, Any]], None]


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


class WorkerStopped(Exception):
    """The worker ended without a result: it crashed, was killed or was cancelled."""


class Worker(Protocol):
    """Where a job's request runs: `ChildWorker`, or `veyltrace_gateway.testing.InlineWorker`."""

    def run(self, request: Mapping[str, Any], progress: Progress) -> Mapping[str, Any]:
        """Run one request (`veyltrace_gateway.worker` protocol), call `progress` with each
        progress message and return the result message; WorkerStopped when there is none."""
        ...

    def cancel(self) -> None:
        """Stop the request running now, if any, and refuse every later one."""
        ...


def worker_command() -> list[str]:
    """`python -I [-X utf8] [-B] -m veyltrace_gateway.worker` with this interpreter. `-I` ignores
    PYTHONPATH, the user site and the current directory, as in the desktop app's own start, and
    also PYTHONUTF8 and PYTHONDONTWRITEBYTECODE, so their effects are passed on as flags."""
    if not sys.executable:
        raise RuntimeError("sys.executable is empty: no interpreter to start the analysis worker with")
    flags = ["-I"]
    if sys.flags.utf8_mode:
        flags += ["-X", "utf8"]
    if sys.flags.dont_write_bytecode:
        flags.append("-B")
    return [sys.executable, *flags, "-m", WORKER_MODULE]


def _message(raw: bytes) -> dict[str, Any] | None:
    """One protocol line, or None (logged) for anything else on the pipe."""
    try:
        found: object = json.loads(raw)
    except ValueError:
        found = None
    if isinstance(found, dict) and cast(dict[str, Any], found).get("kind") in _KINDS:
        return cast(dict[str, Any], found)
    _LOG.warning("worker_stray_output", line=raw[:200].decode("utf-8", "replace"))
    return None


class ChildWorker:
    """Each request in a fresh `python -I -m veyltrace_gateway.worker` (module docstring).

    The request goes in on stdin, which stays open until the child has exited: the child treats
    EOF as "the gateway is gone" and exits. The child's stderr is this process's, so its log lines
    land in the gateway's log. `command` replaces `worker_command()` (tests start fake workers).
    """

    def __init__(self, command: Sequence[str] | None = None) -> None:
        self._command = list(command) if command is not None else None
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._cancelled = False

    def run(self, request: Mapping[str, Any], progress: Progress) -> Mapping[str, Any]:
        command = self._command if self._command is not None else worker_command()
        with self._lock:  # so `cancel` either sees this child or stops it from starting
            if self._cancelled:
                raise WorkerStopped("the analysis worker was cancelled before it started")
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self._proc = proc
        stdin, stdout = cast(IO[bytes], proc.stdin), cast(IO[bytes], proc.stdout)
        result: dict[str, Any] | None = None
        try:
            try:
                stdin.write(json.dumps(request, ensure_ascii=True, sort_keys=True).encode("ascii") + b"\n")
                stdin.flush()
            except OSError:  # the child already ended (start-up failure); its exit code says so
                pass
            for raw in stdout:
                message = _message(raw)
                if message is not None and message["kind"] == "progress":
                    progress(message)
                elif message is not None:
                    result = message
                    break
            try:
                proc.wait(EXIT_GRACE_S)
            except subprocess.TimeoutExpired:
                _LOG.warning("worker_exit_slow", pid=proc.pid, effect="killed")
                proc.kill()
                proc.wait()
        finally:
            with self._lock:
                self._proc = None
            for pipe in (stdin, stdout):
                with contextlib.suppress(OSError):
                    pipe.close()
            if proc.poll() is None:  # an exception above (a listener cannot raise here): no orphan
                proc.kill()
                proc.wait()
        if result is None:
            raise WorkerStopped(
                f"the analysis worker stopped (exit code {proc.returncode}) before it reported a "
                "result; the gateway's log has its error output"
            )
        return result

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()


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


def _step_record(message: Mapping[str, Any]) -> dict[str, Any] | None:
    """A progress message as the job's event record, or None when it is malformed."""
    step, name, event = message.get("step"), message.get("step_name"), message.get("event")
    if isinstance(step, bool) or not isinstance(step, int) or not isinstance(name, str):
        return None
    if not isinstance(event, str):
        return None
    return {"step": step, "step_name": name, "event": event}


def _run_outcome(result: Mapping[str, Any], planned: str) -> tuple[bool, str | None]:
    ok, error, run_id = result.get("ok") is True, result.get("error"), result.get("run_id")
    if ok and run_id != planned:  # the id contract of 02 §4.1 broke: say so
        return False, f"run id {run_id} differs from the planned {planned}"
    return ok, None if ok else (str(error) if error else None)


def _replay_outcome(result: Mapping[str, Any]) -> tuple[int | None, str | None]:
    code, error = result.get("exit_code"), result.get("error")
    exit_code = code if isinstance(code, int) and not isinstance(code, bool) else None
    return exit_code, str(error) if error is not None else None


def _ignore(_: Mapping[str, Any]) -> None:
    """A replay reports no step events."""


class JobRunner:
    """FIFO runner with one worker thread, started on the first submit. Jobs run in `worker`
    (default `ChildWorker`, a fresh process per job). `log_format` is the format of the worker's
    log lines, the one the gateway's entry point configured (its level is read at each job)."""

    def __init__(
        self,
        runs_root: Path,
        *,
        commit: str | None = None,
        config_dir: Path | None = None,
        worker: Worker | None = None,
        log_format: LogFormat = "text",
    ) -> None:
        self._root, self._commit, self._config_dir = runs_root, commit, config_dir
        self._worker: Worker = worker if worker is not None else ChildWorker()
        self._log_format: LogFormat = log_format
        self._queue: queue.Queue[Callable[[], None] | None] = queue.Queue()  # runs, replays, stop
        self._jobs: dict[str, Job] = {}
        self._replays: dict[str, ReplayJob] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._listeners: list[JobListener] = []
        self._closed = False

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

    def _log(self) -> dict[str, str]:
        """The worker's log settings: this process's `veyltrace` level and the runner's format."""
        level = logging.getLogger(NAMESPACE).getEffectiveLevel()
        for threshold, name in _LEVELS:
            if level <= threshold:
                return {"level": name, "format": self._log_format}
        return {"level": "error", "format": self._log_format}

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
        `plan` adds `run_case` plan fields to the runner's own (`Job.plan`). After `close` the job
        ends at once, `failed` with CANCELLED."""
        with self._lock:
            job = self._jobs.get(run_id)
            if job is not None and job.state in ("queued", "running"):
                return job
            job = Job(run_id, dataset, case_id, ai_mode, dict(overrides or {}), dict(plan or {}))
            self._jobs[run_id] = job
            closed = self._closed
            if not closed:
                self._enqueue(lambda: self._run(job))
        if closed:
            self._end(job, False, CANCELLED)
        return job

    def replay(self, run_id: str) -> ReplayJob | None:
        with self._lock:
            return self._replays.get(run_id)

    def submit_replay(self, run_id: str, receipt: Path, command: str = REPLAY_COMMAND) -> ReplayJob:
        """Queue the `veyltrace.commands` entry point `command` on `receipt` unless a replay is
        queued or running; it gets `[receipt, --report, <file>, --keep, <dir>]` (Causivra's
        `replay.main` arguments) in the worker."""
        with self._lock:
            job = self._replays.get(run_id)
            if job is not None and job.state in ("queued", "running"):
                return job
            job = ReplayJob(run_id=run_id)
            self._replays[run_id] = job
            closed = self._closed
            if not closed:
                self._enqueue(lambda: self._replay(job, receipt, command))
        if closed:
            self._end_replay(job, None, CANCELLED, {})
        return job

    def close(self, timeout_s: float = CLOSE_WAIT_S) -> None:
        """Stop for shutdown (module docstring): later submits end at once, the running job's
        worker is cancelled, and queued jobs end `failed` with CANCELLED. Waits up to `timeout_s`
        for the worker thread to mark them. Calling it again does nothing."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            thread = self._thread
        self._worker.cancel()
        if thread is not None:
            # After every queued job (`_enqueue` puts under the lock), so each is marked first.
            self._queue.put(None)
            thread.join(timeout_s)

    def _enqueue(self, item: Callable[[], None]) -> None:
        """Queue `item` and start the worker thread if needed; the caller holds the lock and has seen
        the runner open. Putting under the lock is what keeps `close` correct: it sets `_closed`
        under the same lock, so every job queued before it is ahead of its stop sentinel, and the
        worker thread marks each one. The queue is unbounded, so `put` never blocks."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="veyltrace-jobs", daemon=True)
            self._thread.start()
        self._queue.put(item)

    def _work(self) -> None:
        while (item := self._queue.get()) is not None:
            item()

    def _begin(self, job: Job | ReplayJob) -> bool:
        """Mark `job` running unless the runner is closed; True when it should run."""
        with self._lock:
            if self._closed:
                return False
            job.state = "running"
            return True

    def _replay(self, job: ReplayJob, receipt: Path, command: str) -> None:
        if not self._begin(job):
            self._end_replay(job, None, CANCELLED, {})
            return
        detail: dict[str, Any] = {}
        with tempfile.TemporaryDirectory(prefix="veyltrace-replay-", ignore_cleanup_errors=True) as tmp:
            report, kept = Path(tmp) / "report.json", Path(tmp) / "rerun"
            request = {
                "kind": "replay", "command": command, "log": self._log(),
                "argv": [str(receipt), "--report", str(report), "--keep", str(kept)],
            }  # fmt: skip
            try:
                code, error = _replay_outcome(self._worker.run(request, _ignore))
            except WorkerStopped as exc:
                code, error = None, CANCELLED if self._closed else str(exc)
            except Exception as exc:  # any failure is the replay's, never the worker thread's
                code, error = None, f"{type(exc).__name__}: {exc}"
            if report.is_file():
                try:
                    detail = report_detail(json.loads(report.read_bytes()))
                except (OSError, ValueError) as exc:  # a bad report must not strand the job
                    error = error or f"unreadable replay report: {exc}"
            detail["card_diff"] = card_diff(receipt.parent / _CARD, kept / _CARD)
        self._end_replay(job, code, error, detail)

    def _end_replay(
        self, job: ReplayJob, code: int | None, error: str | None, detail: dict[str, Any]
    ) -> None:
        with self._lock:
            job.state, job.exit_code, job.error = ("done" if code is not None else "failed"), code, error
            job.detail = detail
        job.finished.set()

    def _run(self, job: Job) -> None:
        def progress(message: Mapping[str, Any]) -> None:
            record = _step_record(message)
            if record is None:
                _LOG.warning("worker_bad_progress", run_id=job.run_id, message=dict(message))
                return
            with self._lock:
                job.step, job.step_name = record["step"], record["step_name"]
                job.events.append(record)
            self._emit(job, record)

        if not self._begin(job):
            self._end(job, False, CANCELLED)
            return
        try:
            request = {
                "kind": "run", "dataset": job.dataset, "case_id": job.case_id, "ai_mode": job.ai_mode,
                "overrides": dict(job.overrides), "plan": encode_plan(self._plan() | job.plan),
                "log": self._log(),
            }  # fmt: skip
            ok, error = _run_outcome(self._worker.run(request, progress), job.run_id)
        except WorkerStopped as exc:
            ok, error = False, CANCELLED if self._closed else str(exc)
        except Exception as exc:  # any failure is the job's, never the worker thread's
            ok, error = False, f"{type(exc).__name__}: {exc}"
        self._end(job, ok, error)

    def _end(self, job: Job, ok: bool, error: str | None) -> None:
        """Record the job's final state and event, tell the listeners, then release its waiters."""
        with self._lock:
            job.state, job.error = ("done", None) if ok else ("failed", error or "the run failed")
            final: dict[str, Any] = {"step": job.step, "step_name": job.step_name, "event": job.state}
            job.events.append(final)
        self._emit(job, final)
        job.finished.set()
