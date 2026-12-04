"""The analysis worker (06 §2): `python -I -m veyltrace_gateway.worker` runs one job, then exits.

Why a child process (#685): a run is CPU-bound Python for seconds to minutes. Inside the gateway it
held the GIL against the OTLP receiver, the alert watcher and the API, so in the customer trial
watcher checks grew from 16 ms to 13 s and the Collector's exports timed out. A child has its own
interpreter, and the gateway only waits on its pipe. A fresh process per job also starts every run
from a clean interpreter, as `veyltrace diagnose` does, and gives the run's memory back when it ends.

Protocol: one JSON object per line on each pipe. The other end is
`veyltrace_gateway.jobs.ChildWorker`.

- **stdin** carries the request, then stays open. EOF means the gateway is gone: it closed the pipe,
  crashed or was killed. The worker then exits at once (`os._exit`), so no run outlives the gateway.
  It waits for that EOF on a private copy of the pipe, and file descriptor 0 reads the null device
  from then on, so the run's own subprocesses (core's git calls for the code commit) never share
  the pipe: on Windows a pending read on it would stall their start-up.
- **stdout** carries one `{"kind": "progress", "step", "step_name", "event"}` per step event, then one
  `{"kind": "result", ...}`. File descriptor 1 is pointed at stderr before the request is read, so a
  stray print (Causivra's replay prints its report) cannot corrupt the protocol.
- **stderr** is the gateway's own, so the run's log lines land where the gateway's do, in the level
  and format the request names.

Requests:

- `run`: `run_case(dataset, case_id, ai_mode, overrides, **plan)`. Result: `{ok, run_id, error}`.
  Plan values cross as tagged JSON (`encode_plan`). A ResolvedConfig crosses as its lock bytes, so
  the child rebuilds exactly the config the parent planned with. Only a lock-built config may cross,
  because a lock does not hold a config's environment keys.
- `replay`: a `veyltrace.commands` entry point by name (Causivra's `replay`) with the given argv.
  Result: `{exit_code, error}`.

Thread pins come first, before anything imports numpy or pyarrow. They have the values of core's
CLI and the gateway's `__main__`, set with setdefault so the gateway's environment wins:
BLAS/OpenMP thread counts change the float summation order, and a run must match
`veyltrace diagnose` byte for byte. SIGINT is ignored, because Ctrl+C in the gateway's terminal
reaches the whole console or process group, and the gateway stops its worker itself
(`JobRunner.close`).
"""

from __future__ import annotations

import os

#: The same pins as core cli.py and the gateway's __main__ (test_security.py checks them).
THREAD_ENV = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
for _var in THREAD_ENV:
    os.environ.setdefault(_var, "1")

import io  # noqa: E402  (after the thread pins on purpose)
import json  # noqa: E402
import signal  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
from collections.abc import Callable, Mapping  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any, Final, cast, get_args  # noqa: E402

from veyltrace_core import plugins  # noqa: E402
from veyltrace_core.config import ResolvedConfig  # noqa: E402
from veyltrace_core.ids import AI_MODES  # noqa: E402
from veyltrace_core.log import LogFormat, LogLevel  # noqa: E402
from veyltrace_core.log import configure as configure_logging  # noqa: E402
from veyltrace_core.pipeline import StepEvent, run_case  # noqa: E402

__all__ = [
    "EXIT_BAD_REQUEST",
    "EXIT_PARENT_GONE",
    "MODULE",
    "THREAD_ENV",
    "Emit",
    "decode_plan",
    "encode_plan",
    "handle",
    "main",
]

#: The `python -m` name `ChildWorker` starts.
MODULE: Final = "veyltrace_gateway.worker"
#: Exit codes when no result was sent: stdin held no request line, or the gateway went away.
EXIT_BAD_REQUEST: Final = 2
EXIT_PARENT_GONE: Final = 3
#: Bytes per read of stdin (a request is a few KiB; a priori).
_CHUNK: Final = 65536
#: Tags of `encode_plan`: a path, a lock-built ResolvedConfig, or a plain JSON value.
_PATH, _LOCK, _JSON = "path", "lock", "json"
#: Called with one protocol message.
Emit = Callable[[dict[str, Any]], None]


def encode_plan(plan: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """`run_case` plan fields as tagged JSON for the request. TypeError for a value that cannot
    cross the pipe, ValueError for a config whose environment a lock would lose."""
    out: dict[str, dict[str, Any]] = {}
    for key, value in sorted(plan.items()):
        if isinstance(value, Path):
            out[key] = {_PATH: str(value)}
        elif isinstance(value, ResolvedConfig):
            if value.environment:
                raise ValueError(f"plan field {key!r}: only a lock-built config can cross to the worker")
            out[key] = {_LOCK: value.lock_bytes().decode("utf-8")}
        elif value is None or isinstance(value, str | int | float | bool | list | dict):
            out[key] = {_JSON: value}
        else:
            raise TypeError(f"plan field {key!r} cannot cross to the worker: {type(value).__name__}")
    return out


def decode_plan(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The plan fields of `encode_plan`, rebuilt; ValueError for an unknown tag."""
    out: dict[str, Any] = {}
    for key, item in raw.items():
        if not isinstance(item, Mapping) or len(cast(Mapping[str, Any], item)) != 1:
            raise ValueError(f"plan field {key!r} is not one tagged value")
        ((tag, value),) = cast(Mapping[str, Any], item).items()
        if tag == _PATH:
            out[key] = Path(str(value))
        elif tag == _LOCK:
            out[key] = ResolvedConfig.from_lock_bytes(str(value).encode("utf-8"), where=f"plan.{key}")
        elif tag == _JSON:
            out[key] = value
        else:
            raise ValueError(f"plan field {key!r} has an unknown tag {tag!r}")
    return out


def handle(request: Mapping[str, Any], emit: Emit) -> dict[str, Any]:
    """Run one request (module docstring) and return its result. A failed run or replay is a result
    too; only a request of an unknown kind raises (ValueError)."""
    kind = request.get("kind")
    if kind == "run":
        return _run(request, emit)
    if kind == "replay":
        return _replay(request)
    raise ValueError(f"unknown worker request kind {kind!r}")


def _run(request: Mapping[str, Any], emit: Emit) -> dict[str, Any]:
    def progress(event: StepEvent) -> None:
        emit({"kind": "progress", "step": event.index, "step_name": event.name, "event": event.event})

    try:
        mode = request["ai_mode"]
        if mode not in AI_MODES:
            raise ValueError(f"ai_mode must be one of {AI_MODES}, got {mode!r}")
        summary = run_case(
            str(request["dataset"]), str(request["case_id"]), mode, dict(request["overrides"]),
            progress=progress, **decode_plan(request["plan"]),
        )  # fmt: skip
    except Exception as exc:  # any failure is the job's (as in the gateway's own worker thread)
        return {"ok": False, "run_id": None, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": summary.outcome == "ok", "run_id": summary.run_id, "error": summary.reason}


def _replay(request: Mapping[str, Any]) -> dict[str, Any]:
    try:
        entry = plugins.load_one(plugins.COMMANDS, str(request["command"]))
        code = int(cast(Callable[[list[str]], int], entry)([str(a) for a in request["argv"]]))
    except Exception as exc:  # the replay's failure, reported like a run's
        return {"exit_code": None, "error": f"{type(exc).__name__}: {exc}"}
    return {"exit_code": code, "error": None}


def _read_line(fd: int) -> bytes:
    """Bytes from `fd` up to the first newline, or all of them at EOF. Raw `os.read`, not
    sys.stdin, so the watcher thread below never holds a Python buffer lock at shutdown."""
    data = b""
    while b"\n" not in data:
        chunk = os.read(fd, _CHUNK)
        if not chunk:
            break
        data += chunk
    return data.split(b"\n", 1)[0]


def _detach_stdin() -> int:
    """A private, non-inheritable copy of the gateway's stdin pipe for `_watch_parent`; file
    descriptor 0 then reads the null device. Why: on Windows a thread blocked in a synchronous read
    blocks every other use of that pipe's file object, so a subprocess that inherited stdin (core's
    git calls for the code commit) would hang at start-up while `_watch_parent` waits."""
    private = os.dup(0)  # not inheritable (PEP 446)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)  # also the process's standard input handle on Windows (CRT `_dup2`)
    os.close(null)
    return private


def _watch_parent(fd: int) -> None:
    """Exit the process when the gateway's end of stdin closes (module docstring)."""
    try:
        while os.read(fd, _CHUNK):
            pass
    except OSError:
        pass
    os._exit(EXIT_PARENT_GONE)


def _protocol_stream() -> io.BufferedWriter:
    """The original stdout, for protocol lines only; fd 1 then points at stderr (or nowhere)."""
    stream = os.fdopen(os.dup(1), "wb")
    try:
        os.dup2(2, 1)
    except OSError:  # no stderr (a windowless parent): stray output is dropped
        sink = os.open(os.devnull, os.O_WRONLY)
        os.dup2(sink, 1)
        os.close(sink)
    sys.stdout = sys.stderr
    return stream


def _configure_logging(raw: object) -> None:
    """The gateway's log level and format (the request's `log`), else none at all."""
    if not isinstance(raw, Mapping):
        return
    log = cast(Mapping[str, object], raw)
    level, fmt = log.get("level"), log.get("format")
    if level in get_args(LogLevel) and fmt in get_args(LogFormat):
        configure_logging(level=cast(LogLevel, level), fmt=cast(LogFormat, fmt))


def main() -> int:
    """The child's entry: one request in, progress and one result out (module docstring)."""
    proto = _protocol_stream()
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        raw: object = json.loads(_read_line(0).decode("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("the request is not a JSON object")
    except ValueError as exc:
        sys.stderr.write(f"veyltrace worker: no request on stdin ({exc})\n")
        return EXIT_BAD_REQUEST
    request = cast(dict[str, Any], raw)
    watched = _detach_stdin()
    threading.Thread(
        target=_watch_parent, args=(watched,), name="veyltrace-worker-parent", daemon=True
    ).start()
    _configure_logging(request.get("log"))
    lock = threading.Lock()

    def emit(message: dict[str, Any]) -> None:
        data = json.dumps(message, ensure_ascii=True, sort_keys=True).encode("ascii") + b"\n"
        with lock:  # a step event and the result never interleave
            proto.write(data)
            proto.flush()

    try:
        result = handle(request, emit)
    except ValueError as exc:
        sys.stderr.write(f"veyltrace worker: {exc}\n")
        return EXIT_BAD_REQUEST
    emit({"kind": "result", **result})
    proto.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
