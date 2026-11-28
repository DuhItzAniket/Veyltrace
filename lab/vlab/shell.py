"""Run lab commands, or only print them under ``--dry-run`` (05 §8.1: a dry run touches no cluster)."""

from __future__ import annotations

import http.client
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TextIO

#: A wall-clock jump this much longer than one sleep step means the host was suspended (a priori:
#: far above scheduler jitter, far below a phase). On 2026-11-09 Windows Modern Standby froze a
#: fault window for ~20 min; the cluster freezes with it, so such a capture has holes.
SUSPEND_TOLERANCE_S = 30.0
SLEEP_STEP_S = 5.0


class HostSuspended(RuntimeError):
    """The host slept during a timed phase, so the case's timings and telemetry are broken."""


class CommandError(RuntimeError):
    """A lab command exited non-zero."""

    def __init__(self, line: str, code: int, stderr: str) -> None:
        super().__init__(f"{line!r} exited {code}: {stderr.strip()[-2000:]}")
        self.code = code


@dataclass
class Runner:
    """Executes argv lists, or prints them prefixed with ``+`` when ``dry_run`` is set.

    Every command, wait and HTTP probe goes through here, so a dry run is exactly the list of what a
    live run would do, and tests can assert on ``log``.
    """

    dry_run: bool
    out: TextIO = field(default_factory=lambda: sys.stdout)
    log: list[str] = field(default_factory=list[str])
    clock: Callable[[], float] = time.time
    pause: Callable[[float], None] = time.sleep

    def _note(self, line: str) -> None:
        self.log.append(line)
        if self.dry_run:
            print(f"+ {line}", file=self.out)

    def step(self, line: str) -> None:
        """Record a step the caller performs itself (a host file operation), so a dry run lists it."""
        self._note(line)

    def run(self, argv: Sequence[str], *, stdin: str | None = None, check: bool = True) -> str:
        """Run ``argv`` and return its stdout ("" in a dry run)."""
        line = shlex.join(argv) + (" <<stdin" if stdin is not None else "")
        self._note(line)
        if self.dry_run:
            return ""
        proc = subprocess.run(
            list(argv), input=stdin, capture_output=True, text=True, encoding="utf-8", check=False
        )
        if check and proc.returncode != 0:
            raise CommandError(line, proc.returncode, proc.stderr)
        return proc.stdout

    def sleep(self, seconds: float, reason: str) -> None:
        """Wait ``seconds`` of wall-clock time in short steps; raise HostSuspended on a clock jump."""
        self._note(f"sleep {seconds:g}  # {reason}")
        if self.dry_run:
            return
        last = self.clock()
        end = last + seconds
        while last < end:
            self.pause(min(SLEEP_STEP_S, end - last))
            now = self.clock()
            if now - last > SLEEP_STEP_S + SUSPEND_TOLERANCE_S:
                raise HostSuspended(f"wall clock jumped {now - last:.0f} s during {reason}")
            last = now

    def http_ok(self, url: str, timeout_s: float = 10.0) -> bool:
        """True if ``url`` answers HTTP 2xx (always True in a dry run)."""
        self._note(f"GET {url}")
        return True if self.dry_run else _get(url, timeout_s)

    def probe(self, url: str, count: int, interval_s: float, timeout_s: float = 10.0) -> list[float | None]:
        """GET ``url`` ``count`` times, ``interval_s`` apart: each response time in ms, or None for a
        request that failed or did not answer 2xx ([] in a dry run)."""
        self._note(f"probe GET {url} x{count} every {interval_s:g} s")
        if self.dry_run:
            return []
        out: list[float | None] = []
        for i in range(count):
            start = time.perf_counter()
            ok = _get(url, timeout_s)
            out.append((time.perf_counter() - start) * 1000 if ok else None)
            if i < count - 1:
                self.pause(interval_s)
        return out

    def time_ns(self) -> int:
        """Host wall clock in ns. Lab code may read the clock; analysis code may not (AGENTS §4.4)."""
        return time.time_ns()


def _get(url: str, timeout_s: float) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return 200 <= resp.status < 300
    # RemoteDisconnected, ConnectionResetError and friends mean the service is not up (#225).
    except (urllib.error.URLError, http.client.HTTPException, OSError):
        return False
