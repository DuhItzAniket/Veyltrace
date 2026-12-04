"""The gateway's security audit log (06 §3.6; ADR 20261204-ak-connections-and-security).

Why: after a phone is lost, or when something looks wrong, the person needs to see who paired, who
was refused and who started analyses. The log is local, append-only and outside every run artefact.

- `${VEYLTRACE_DATA}/gateway/audit.log`: one JSON object per line, opened for appending only. At
  `security.audit_max_mb` it is renamed to `audit.1.log` (replacing an older one) and a new file
  starts; the chain carries on across the rename.
- Each line holds `prev`, the SHA-256 of the previous line's bytes (64 zeros for the very first), so
  a line that was edited or removed breaks the chain (`verify`; `python -m veyltrace_gateway audit
  verify`). It shows tampering by someone who did not rewrite the rest; it is not a signature.
- Fields: `t` (UTC, seconds), `event`, and the event's details: `client` (address), `listener`,
  `device_id`, `device_name`, `route`, `outcome`, `reason`. Callers pass only these names; values are
  strings, ints or bools. **Never** a token, a pairing code, a request body or a header value.
- It lives under `gateway/`, never under `runs/`: no receipt, replay or benchmark reads it.
- More than one process writes it: the gateway, and `python -m veyltrace_gateway pair` or `devices
  revoke` (from `docker exec` on a server). So every append takes an exclusive lock on
  `audit.lock` beside it and reads the previous line from the file itself, never from memory; a
  cached hash broke the chain the first time the CLI wrote between two gateway lines (#685, found
  in the Docker check).
- A write that fails (disk full, permissions, a lock not granted) is dropped; the request it
  describes still proceeds.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final, Literal, get_args

__all__ = ["AUDIT_FIELDS", "EVENTS", "AuditLog", "Event", "verify"]

Event = Literal[
    "pairing_code_created",
    "pairing_claimed",
    "pairing_refused",
    "pairing_cancelled",
    "device_revoked",
    "auth_failed",
    "rate_limited",
    "cross_site_refused",
    "diagnose_requested",
    "tls_certificate_created",
]
EVENTS: Final = frozenset(get_args(Event))
#: The only detail keys a line may carry (module docstring); anything else is a programming error.
AUDIT_FIELDS: Final = frozenset(
    {"client", "listener", "device_id", "device_name", "route", "outcome", "reason", "scope", "count"}
)
_GENESIS: Final = "0" * 64
_MIB: Final = 1024 * 1024
_ROTATED: Final = "audit.1.log"

Value = str | int | bool | None


def _now_iso(epoch_s: float) -> str:
    return dt.datetime.fromtimestamp(int(epoch_s), dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _last_line_hash(path: Path) -> str | None:
    """SHA-256 of the file's last line (with its newline), or None for no file / no line."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size == 0:
                return None
            back = min(size, 64 * 1024)
            handle.seek(size - back)
            tail = handle.read()
    except OSError:
        return None
    lines = tail.splitlines(keepends=True)
    return hashlib.sha256(lines[-1]).hexdigest() if lines else None


class _FileLock:
    """An exclusive lock on one byte of a lock file, across processes (`msvcrt` on Windows,
    `flock` elsewhere). On Windows a held lock is retried for about 10 s, then OSError."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._fd = -1

    def __enter__(self) -> None:
        self._fd = os.open(self._path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self._fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_EX)
        except OSError:
            os.close(self._fd)
            raise

    def __exit__(self, *_: object) -> None:
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)


class AuditLog:
    """Append-only, hash-chained JSON lines (module docstring). `path` None disables it."""

    def __init__(
        self, path: Path | None, *, max_mb: int = 10, clock: Callable[[], float] = time.time
    ) -> None:
        self._path, self._max, self._clock = path, max_mb * _MIB, clock
        self._lock = threading.Lock()

    @property
    def path(self) -> Path | None:
        return self._path

    def write(self, event: Event, **details: Value) -> None:
        if self._path is None:
            return
        unknown = set(details) - AUDIT_FIELDS
        if unknown or event not in EVENTS:
            msg = f"audit: unknown event {event!r} or fields {sorted(unknown)}"
            raise ValueError(msg)
        with self._lock:
            try:
                self._append(event, {k: v for k, v in details.items() if v is not None})
            except OSError:
                return

    def _append(self, event: Event, details: dict[str, Value]) -> None:
        path = self._path
        assert path is not None
        path.parent.mkdir(parents=True, exist_ok=True)
        with _FileLock(path.with_name("audit.lock")):
            prev = _last_line_hash(path) or _last_line_hash(path.with_name(_ROTATED)) or _GENESIS
            try:
                if path.stat().st_size >= self._max:
                    os.replace(path, path.with_name(_ROTATED))
            except FileNotFoundError:
                pass
            record = {"t": _now_iso(self._clock()), "event": event, **details, "prev": prev}
            line = (json.dumps(record, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
            fd = os.open(path, flags, 0o600)
            with os.fdopen(fd, "ab") as handle:
                handle.write(line)


VerifyResult = tuple[Literal["ok", "broken"], int, int | None]


def verify(path: Path) -> VerifyResult:
    """Check the chain of `audit.1.log` (if present) followed by `audit.log`. Returns `(status,
    lines checked, first broken line number or None)`; line numbers count across both files."""
    files = [p for p in (path.with_name(_ROTATED), path) if p.is_file()]
    prev: str | None = None
    count = 0
    for file in files:
        for raw in file.read_bytes().splitlines(keepends=True):
            count += 1
            try:
                body = json.loads(raw)
            except ValueError:
                return "broken", count, count
            stated = body.get("prev") if isinstance(body, dict) else None
            if prev is not None and stated != prev:
                return "broken", count, count
            if prev is None and count == 1 and file.name == path.name and stated != _GENESIS:
                return "broken", count, count
            prev = hashlib.sha256(raw).hexdigest()
    return "ok", count, None
