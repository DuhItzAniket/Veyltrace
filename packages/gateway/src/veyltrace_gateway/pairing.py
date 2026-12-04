"""One-time pairing codes (06 §3.6; ADR 20261204-ak-connections-and-security).

Why a code and not the token: a QR code is shown on a screen, photographed, left open in a window. A
code that is valid for `security.pairing_ttl_s` seconds and works once is worth little after it is
used or has expired, so the long-lived device token never appears on a screen or in a picture.

- A code is 10 characters of Crockford base32 (50 bits from `secrets`), shown as `XXXXX-XXXXX`.
  Reading it back ignores case, spaces and dashes, and maps `I`/`L` to `1` and `O` to `0`, so a code
  typed by hand from the screen works.
- Each pending code is one file, `${VEYLTRACE_DATA}/gateway/pairing/<sha256 of the code>.json`,
  holding its expiry and scope, never the code. So `python -m veyltrace_gateway pair` (another
  process) can create a code that a running gateway accepts. Claiming deletes the file: when two
  claims race, exactly one `unlink` succeeds.
- After `security.pairing_max_failures` wrong codes within `security.pairing_ttl_s` (the lifetime of
  a code), every pending code is cancelled: someone may be guessing. Older failures no longer count,
  so a few typos over months never add up. A flood of wrong codes can cancel a pending code on
  purpose; the person then makes a new one. The per-address rate limit (`guard.py`) bounds the
  guessing speed before that.

A store with no root keeps codes in memory (tests and the in-process API without a data root).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast

from veyltrace_gateway.devices import SCOPES, Scope

__all__ = ["CODE_ALPHABET", "ClaimResult", "PairingCodes", "display_code", "normalise_code"]

#: Crockford base32: no I, L, O or U, so a code read off a screen is unambiguous.
CODE_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH: Final = 10
_HALF: Final = CODE_LENGTH // 2
_READ_AS: Final = str.maketrans({"I": "1", "L": "1", "O": "0"})
_FILE_MODE: Final = 0o600

ClaimOutcome = Literal["ok", "refused", "cancelled"]


@dataclass(frozen=True)
class ClaimResult:
    #: `ok`: the code was valid and is now used; `refused`: wrong, expired or used; `cancelled`:
    #: this failure reached the limit, and every pending code was cancelled.
    outcome: ClaimOutcome
    scope: Scope | None = None


def normalise_code(text: str) -> str | None:
    """The 10 canonical characters of a typed or scanned code, or None when it cannot be one."""
    raw = "".join(ch for ch in text.upper() if ch not in " -\t").translate(_READ_AS)
    if len(raw) != CODE_LENGTH or any(ch not in CODE_ALPHABET for ch in raw):
        return None
    return raw


def display_code(code: str) -> str:
    """`ABCDEFGHJK` -> `ABCDE-FGHJK`."""
    return f"{code[:_HALF]}-{code[_HALF:]}"


def _digest(code: str) -> str:
    return hashlib.sha256(f"veyltrace-pair:{code}".encode("ascii")).hexdigest()


class PairingCodes:
    """Pending pairing codes of one install (module docstring)."""

    def __init__(
        self,
        root: Path | None,
        *,
        ttl_s: float,
        max_failures: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`root` is `<data root>/gateway`, or None for memory only."""
        self._dir = None if root is None else root / "pairing"
        self._ttl, self._max_failures, self._clock = ttl_s, max_failures, clock
        self._memory: dict[str, tuple[float, Scope]] = {}
        self._failures: list[float] = []
        self._lock = threading.Lock()

    def now(self) -> float:
        return self._clock()

    def create(self, scope: Scope = "device") -> tuple[str, float]:
        """A new code (display form) and its expiry (epoch seconds). Expired codes are swept."""
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        expires = self._clock() + self._ttl
        with self._lock:
            self._sweep()
            if self._dir is None:
                self._memory[_digest(code)] = (expires, scope)
            else:
                self._dir.mkdir(parents=True, exist_ok=True)
                body = json.dumps({"expires_at": expires, "scope": scope}, sort_keys=True).encode()
                path = self._dir / f"{_digest(code)}.json"
                fd = os.open(
                    path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), _FILE_MODE
                )
                with os.fdopen(fd, "wb") as handle:
                    handle.write(body)
        return display_code(code), expires

    def claim(self, text: str) -> ClaimResult:
        """Use a code once. Wrong, expired and already-used codes get the same answer."""
        code = normalise_code(text)
        with self._lock:
            entry = self._take(_digest(code)) if code is not None else None
            now = self._clock()
            if entry is not None and entry[0] > now:
                return ClaimResult("ok", entry[1])
            self._failures = [t for t in self._failures if t > now - self._ttl] + [now]
            if len(self._failures) >= self._max_failures:
                self._failures = []
                self._cancel_all()
                return ClaimResult("cancelled")
            return ClaimResult("refused")

    def cancel_all(self) -> int:
        """Cancel every pending code; returns how many there were."""
        with self._lock:
            return self._cancel_all()

    def pending(self) -> int:
        with self._lock:
            self._sweep()
            if self._dir is None:
                return len(self._memory)
            return len(list(self._dir.glob("*.json"))) if self._dir.is_dir() else 0

    # --- internals (caller holds the lock) ---------------------------------------------------

    def _take(self, digest: str) -> tuple[float, Scope] | None:
        if self._dir is None:
            return self._memory.pop(digest, None)
        path = self._dir / f"{digest}.json"
        try:
            raw = path.read_bytes()
            path.unlink()  # the claim: only one unlink of a file succeeds
        except OSError:
            return None
        return _parse(raw)

    def _sweep(self) -> None:
        now = self._clock()
        if self._dir is None:
            self._memory = {k: v for k, v in self._memory.items() if v[0] > now}
            return
        if not self._dir.is_dir():
            return
        for path in sorted(self._dir.glob("*.json")):
            try:
                entry = _parse(path.read_bytes())
            except OSError:
                continue
            if entry is None or entry[0] <= now:
                path.unlink(missing_ok=True)

    def _cancel_all(self) -> int:
        if self._dir is None:
            count = len(self._memory)
            self._memory.clear()
            return count
        count = 0
        if self._dir.is_dir():
            for path in sorted(self._dir.glob("*.json")):
                path.unlink(missing_ok=True)
                count += 1
        return count


def _parse(raw: bytes) -> tuple[float, Scope] | None:
    try:
        body = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    data = cast(dict[str, Any], body)
    expires, scope = data.get("expires_at"), data.get("scope")
    if isinstance(expires, bool) or not isinstance(expires, int | float) or scope not in SCOPES:
        return None
    return float(expires), cast(Scope, scope)
