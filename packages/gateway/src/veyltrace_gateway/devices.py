"""Paired devices and their tokens (06 §3.6; ADR 20261204-ak-connections-and-security).

Why one token per device: a lost phone must be cut off without un-pairing every other device, which
the v1.0 per-install token could not do. Each device gets its own `secrets.token_urlsafe(32)` at
pairing; only its SHA-256 is kept.

Storage, under `${VEYLTRACE_DATA}/gateway/`:
- `devices/<device_id>.json`, one file per device: `{device_id, name, scope, token_sha256,
  created_at}`. Revoking deletes the file; renaming rewrites it (a temporary file replaced
  atomically). One file each means the CLI (`python -m veyltrace_gateway devices revoke|rename`) and
  a running gateway never rewrite each other's data. A rename reads the file and writes it back, so
  it and a revoke take `devices.lock` beside the folder: without it a revoke between the rename's
  read and its write would bring the revoked device back (#685, Phase 3).
- `token.sha256`, the v1.0 per-install token, still accepted: it is listed as a device named
  `LEGACY_NAME` with `device` scope, never admin (v1.0 QR codes carried the token itself, so photos
  of it may exist), and revoking it deletes the file (the clean migration of #685).
- `last_seen.json`, `{device_id: unix seconds}`: written when a device pairs (its first sighting),
  then at most every `security.last_seen_flush_s`, when the gateway shuts down, and after a revoke
  (also the CLI's).

The running gateway keeps the devices in memory and reloads them whenever the directory's (or the
legacy file's) modification time changes, which it checks on every authenticated request (one
`stat`). A revoke deletes the device's file first and drops it from memory only then: if the file
cannot be deleted (on Windows another process may hold it open), the device stays paired and the
revoke fails loudly, rather than coming back unannounced at the next reload. Either way a revoked
token fails on its very next request.

A presented token is hashed and looked up by its hash. The lookup's timing can reveal nothing an
attacker can use: they cannot choose the SHA-256 of a guess.

A registry with no root keeps everything in memory (tests, and `create_app(token_sha256=...)`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Final, Literal, cast

from veyltrace_core import textio
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.filelock import FileLock

__all__ = [
    "LEGACY_NAME",
    "Device",
    "DeviceRegistry",
    "NotRenamable",
    "Scope",
    "clean_name",
    "iso",
    "token_sha256",
    "visible_name",
]

Scope = Literal["device", "admin"]
SCOPES: Final = ("device", "admin")
#: The v1.0 per-install token as listed in Devices.
LEGACY_NAME: Final = "Token paired before v1.1"
_DEVICE_ID_RE: Final = re.compile(r"[0-9a-f]{16}")
_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
_TOKEN_BYTES: Final = 32
_NAME_MAX: Final = 64
_FILE_MODE: Final = 0o600
_ID_BYTES: Final = 8


def token_sha256(token: str) -> str:
    """Lower-case hex SHA-256 of the token's UTF-8 bytes."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def iso(epoch_s: float) -> str:
    """`2026-12-04T10:00:00Z`: UTC, whole seconds."""
    return dt.datetime.fromtimestamp(int(epoch_s), dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def visible_name(raw: str) -> str:
    """`raw` with control characters removed, spaces collapsed, at most 64 characters; "" when
    nothing visible is left."""
    printable = "".join(ch if ch.isprintable() else " " for ch in raw)
    return " ".join(printable.split())[:_NAME_MAX].strip()


def clean_name(raw: str) -> str:
    """A device name for display: `visible_name`, and "Unnamed device" when that is empty."""
    return visible_name(raw) or "Unnamed device"


class NotRenamable(Exception):
    """The v1.0 token has no file of its own, so no name to change."""


@dataclass(frozen=True)
class Device:
    device_id: str
    name: str
    scope: Scope
    token_sha256: str
    created_at: str
    #: The v1.0 `token.sha256`, not a file under `devices/`.
    legacy: bool = False


def _legacy_id(sha: str) -> str:
    return hashlib.sha256(f"legacy:{sha}".encode("ascii")).hexdigest()[:16]


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, _FILE_MODE)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        # Retried while Windows holds the target open (a reader), as every other atomic write is.
        textio.atomic_replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _read_device(path: Path) -> Device | None:
    """A device file, or None when it is malformed (skipped, never fatal: one bad file must not
    lock every other device out)."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    data = cast(dict[str, Any], body)
    device_id, name, scope = data.get("device_id"), data.get("name"), data.get("scope")
    sha, created = data.get("token_sha256"), data.get("created_at")
    if (
        not isinstance(device_id, str)
        or _DEVICE_ID_RE.fullmatch(device_id) is None
        or path.stem != device_id
        or not isinstance(name, str)
        or scope not in SCOPES
        or not isinstance(sha, str)
        or _SHA256_RE.fullmatch(sha) is None
        or not isinstance(created, str)
    ):
        return None
    return Device(device_id, clean_name(name), cast(Scope, scope), sha, created)


class DeviceRegistry:
    """The paired devices of one install (module docstring)."""

    def __init__(
        self,
        root: Path | None,
        *,
        legacy_sha256: str | None = None,
        flush_s: float = 60.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`root` is `<data root>/gateway`, or None for memory only; `legacy_sha256` adds a v1.0
        token held in memory (with a root, `token.sha256` is read from disk instead)."""
        self._root, self._clock, self._flush_s = root, clock, flush_s
        self._lock = threading.Lock()
        self._devices: dict[str, Device] = {}
        self._by_hash: dict[str, str] = {}
        self._memory_legacy = legacy_sha256
        self._stamp: tuple[int | None, int | None, tuple[str, ...]] | None = None
        self._seen: dict[str, float] = self._load_seen()
        self._flushed = clock()
        self._dirty = False
        with self._lock:
            self._reload()

    # --- paths -------------------------------------------------------------------------------

    @property
    def _dir(self) -> Path | None:
        return None if self._root is None else self._root / "devices"

    @property
    def _legacy_file(self) -> Path | None:
        return None if self._root is None else self._root / "token.sha256"

    @property
    def _seen_file(self) -> Path | None:
        return None if self._root is None else self._root / "last_seen.json"

    @property
    def _change_lock(self) -> Path | None:
        """Held across a rename's read and write and around a revoke's delete (module docstring)."""
        return None if self._root is None else self._root / "devices.lock"

    # --- loading -----------------------------------------------------------------------------

    def _load_legacy(self) -> str | None:
        if self._root is None:
            return self._memory_legacy
        path = cast(Path, self._legacy_file)
        try:
            value = path.read_bytes().decode("ascii", errors="replace").strip()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ConfigError(f"cannot read the gateway token file {path}: {exc}") from exc
        if _SHA256_RE.fullmatch(value) is None:
            raise ConfigError(f"{path} must hold one lower-case hex SHA-256; delete it or pair again")
        return value

    def _current_stamp(self) -> tuple[int | None, int | None, tuple[str, ...]]:
        """What says the devices on disk changed: the directory's and the legacy file's mtimes and
        the device file names (mtimes alone miss changes within one tick on coarse file systems)."""
        if self._root is None:
            return (None, None, ())
        folder = cast(Path, self._dir)
        try:
            names = tuple(sorted(e.name for e in os.scandir(folder)))
        except OSError:
            names = ()
        return (_mtime(folder), _mtime(cast(Path, self._legacy_file)), names)

    def _reload(self) -> None:
        """Re-read devices from disk (caller holds the lock)."""
        stamp = self._current_stamp()
        if stamp == self._stamp and self._root is not None:
            return
        devices: dict[str, Device] = {}
        if self._root is not None:
            folder = cast(Path, self._dir)
            if folder.is_dir():
                for path in sorted(folder.glob("*.json")):
                    device = _read_device(path)
                    if device is not None:
                        devices[device.device_id] = device
        else:
            devices = {d: dev for d, dev in self._devices.items() if not dev.legacy}
        legacy = self._load_legacy()
        if legacy is not None:
            lid = _legacy_id(legacy)
            # Device scope, not admin: v1.0 QR codes carried this token itself, so photos of it may
            # exist; it must not be able to pair new devices (#685 review).
            devices[lid] = Device(lid, LEGACY_NAME, "device", legacy, "", legacy=True)
        self._devices = devices
        self._by_hash = {dev.token_sha256: dev.device_id for dev in devices.values()}
        self._stamp = stamp

    def _load_seen(self) -> dict[str, float]:
        path = self._seen_file
        if path is None:
            return {}
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(body, dict):
            return {}
        items = cast(dict[str, Any], body).items()
        return {k: float(v) for k, v in items if isinstance(v, int | float) and not isinstance(v, bool)}

    # --- queries -----------------------------------------------------------------------------

    def authenticate(self, token: str) -> Device | None:
        """The device this token belongs to (and mark it seen), or None."""
        digest = token_sha256(token)
        with self._lock:
            self._reload()
            device_id = self._by_hash.get(digest)
            if device_id is None:
                return None
            device = self._devices[device_id]
            self._touch(device_id)
            return device

    def devices(self) -> list[tuple[Device, str | None]]:
        """Every device with its last-seen time (ISO) or None, oldest pairing first, legacy last."""
        with self._lock:
            self._reload()
            items = sorted(self._devices.values(), key=lambda d: (d.legacy, d.created_at, d.device_id))
            return [(d, iso(self._seen[d.device_id]) if d.device_id in self._seen else None) for d in items]

    def get(self, device_id: str) -> Device | None:
        with self._lock:
            self._reload()
            return self._devices.get(device_id)

    def empty(self) -> bool:
        with self._lock:
            self._reload()
            return not self._devices

    # --- changes -----------------------------------------------------------------------------

    def add(self, name: str, scope: Scope) -> tuple[str, Device]:
        """Mint a token for a new device; returns `(token, device)`. The token exists only in
        the return value: it is never stored or logged."""
        token = secrets.token_urlsafe(_TOKEN_BYTES)
        device = Device(
            device_id=secrets.token_hex(_ID_BYTES),
            name=clean_name(name),
            scope=scope,
            token_sha256=token_sha256(token),
            created_at=iso(self._clock()),
        )
        with self._lock:
            if self._root is not None:
                body = {k: v for k, v in asdict(device).items() if k != "legacy"}
                path = cast(Path, self._dir) / f"{device.device_id}.json"
                _write_private(path, (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"))
                self._stamp = None  # force the next reload
            self._devices[device.device_id] = device
            self._by_hash[device.token_sha256] = device.device_id
            self._seen[device.device_id] = self._clock()
            # The claim is the device's first sighting: written at once, not at the next interval,
            # so a device used only in its first minute, or a gateway stopped before the next flush,
            # still shows when it was seen (#685 camera check: "Last seen: Not yet" after a scan).
            self._write_seen()
        return token, device

    def revoke(self, device_id: str) -> Device | None:
        """Forget a device now; its token fails on the next request. None if it is unknown.

        The file goes first: an `OSError` from deleting it (a sharing violation on Windows) is
        raised with the device still paired, in memory and on disk, so the caller reports a failed
        revoke instead of a device that returns at the next reload (#685 review)."""
        if _DEVICE_ID_RE.fullmatch(device_id) is None:
            return None
        with self._lock:
            self._reload()
            device = self._devices.get(device_id)
            if device is None:
                return None
            if self._root is not None:
                target = cast(
                    Path, self._legacy_file if device.legacy else cast(Path, self._dir) / f"{device_id}.json"
                )
                with FileLock(cast(Path, self._change_lock)):
                    target.unlink(missing_ok=True)
                self._stamp = None  # reload next time: a CLI change in between must not be absorbed
            elif device.legacy:
                self._memory_legacy = None
            del self._devices[device_id]
            self._by_hash.pop(device.token_sha256, None)
            self._seen.pop(device_id, None)
            self._dirty = True
        self.flush(force=True)
        return device

    def rename(self, device_id: str, name: str) -> tuple[Device, Device] | None:
        """Give a device another name; returns `(before, after)`, or None if it is unknown (also
        when another process revoked it meanwhile). The name is cleaned (`clean_name`); the token,
        scope and pairing time stay. Raises `ValueError` for a name with nothing visible,
        `NotRenamable` for the v1.0 token, and `OSError` when the file cannot be written (the device
        then keeps its old name, on disk and in memory)."""
        if _DEVICE_ID_RE.fullmatch(device_id) is None:
            return None
        if visible_name(name) == "":
            raise ValueError("a device name needs at least one visible character")
        with self._lock:
            self._reload()
            before = self._devices.get(device_id)
            if before is None:
                return None
            if before.legacy:
                raise NotRenamable(device_id)
            after = replace(before, name=clean_name(name))
            if after == before:
                return before, after
            if self._root is not None:
                path = cast(Path, self._dir) / f"{device_id}.json"
                with FileLock(cast(Path, self._change_lock)):
                    # Read again under the lock: a revoke from the CLI may have deleted the file
                    # since the reload, and writing it back would undo that revoke.
                    on_disk = _read_device(path)
                    if on_disk is None:
                        self._stamp = None
                        self._reload()
                        return None
                    after = replace(on_disk, name=clean_name(name))
                    body = {k: v for k, v in asdict(after).items() if k != "legacy"}
                    _write_private(path, (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"))
                self._stamp = None  # force the next reload
            self._devices[device_id] = after
            return before, after

    def _touch(self, device_id: str) -> None:
        """Record a use (caller holds the lock); flush when the last write is old enough."""
        now = self._clock()
        self._seen[device_id] = now
        self._dirty = True
        if now - self._flushed >= self._flush_s:
            self._write_seen()

    def flush(self, *, force: bool = False) -> None:
        """Write `last_seen.json` if anything changed (and, unless forced, the interval passed)."""
        with self._lock:
            if self._dirty and (force or self._clock() - self._flushed >= self._flush_s):
                self._write_seen()

    def _write_seen(self) -> None:
        path = self._seen_file
        self._flushed, self._dirty = self._clock(), False
        if path is None:
            return
        live = {k: int(v) for k, v in sorted(self._seen.items()) if k in self._devices}
        try:
            _write_private(path, (json.dumps(live, sort_keys=True) + "\n").encode("utf-8"))
        except OSError:
            self._dirty = True  # try again at the next flush; last-seen is informational
