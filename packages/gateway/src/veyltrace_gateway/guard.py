"""Per-request security state: listeners, rate limits and the objects the guards share (06 §3.6;
ADR 20261204-ak-connections-and-security).

**Listeners.** The gateway may serve two listeners from one app: the loopback one (plain HTTP, this
machine) and the LAN one (HTTPS, other devices; `--lan-port`, or a non-loopback `api.host`).
`ListenerTag` marks every request of the LAN server with `scope["veyltrace.listener"] = "lan"`; an
untagged request is on the main listener, which is `lan` exactly when `api.host` is not loopback.
The guards decide per listener: the token is always required on `lan`, and on `loopback` only with
`api.auth_required`, a forwarded name in `api.allowed_hosts` (as in v1.0) or an `api.public_url` off
this machine (`settings.loopback_auth`).

**Rate limits.** `RateLimiter` holds token buckets keyed by (bucket name, client address), in memory:
`burst` requests at once, refilled at `per_min` per minute. At most `MAX_KEYS` buckets are kept,
the least recently used dropped first, so a flood of addresses cannot grow memory without bound (it
can reset other addresses' buckets; pairing stays bounded by the code failure counter). A request
over the limit gets 429 `rate_limited` with `Retry-After`. Clients behind `tailscale serve` or a
reverse proxy all have the proxy's address and share its buckets; `X-Forwarded-For` is not trusted,
since any client can send it, and uvicorn runs with `proxy_headers=False` (`__main__.py`).

**Scope keys** the guards set for the routes: `veyltrace.device` (the `Device` whose token was
presented, or None) and `veyltrace.admin` (may manage devices and pairing: an admin token, or the
loopback listener while it needs no token, which is the local user exactly as in v1.0).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from veyltrace_gateway.audit import AuditLog, Event
from veyltrace_gateway.devices import Device, DeviceRegistry
from veyltrace_gateway.pairing import PairingCodes
from veyltrace_gateway.settings import GatewaySettings, RateLimit, is_loopback, loopback_auth

__all__ = [
    "ADMIN_KEY",
    "DEVICE_KEY",
    "LISTENER_KEY",
    "LanInfo",
    "Listener",
    "ListenerTag",
    "RateLimiter",
    "Security",
    "client_address",
]

Listener = Literal["loopback", "lan"]
LISTENER_KEY: Final = "veyltrace.listener"
DEVICE_KEY: Final = "veyltrace.device"
ADMIN_KEY: Final = "veyltrace.admin"
#: Buckets kept at most (a priori: far more clients than one person's devices).
MAX_KEYS: Final = 4096
_MINUTE: Final = 60.0

Scope = Mapping[str, Any]


def client_address(scope: Scope) -> str:
    """The peer address of the connection (never a forwarded header), or "unknown"."""
    client = scope.get("client")
    if isinstance(client, list | tuple) and client:
        return str(client[0])
    return "unknown"


class RateLimiter:
    """Token buckets per (name, key) (module docstring)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = MAX_KEYS) -> None:
        self._clock, self._max = clock, max_keys
        self._buckets: OrderedDict[tuple[str, str], tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def _level(self, name: str, key: str, limit: RateLimit, now: float) -> float:
        tokens, stamp = self._buckets.get((name, key), (float(limit.burst), now))
        return min(float(limit.burst), tokens + (now - stamp) * limit.per_min / _MINUTE)

    def check(self, name: str, key: str, limit: RateLimit) -> float | None:
        """None when a request may proceed now, else the seconds until it may; consumes nothing."""
        with self._lock:
            level = self._level(name, key, limit, self._clock())
        return None if level >= 1.0 else self._wait(level, limit)

    def take(self, name: str, key: str, limit: RateLimit) -> float | None:
        """Consume one request: None when allowed, else the seconds until the next is."""
        with self._lock:
            now = self._clock()
            level = self._level(name, key, limit, now)
            if level < 1.0:
                return self._wait(level, limit)
            self._buckets[(name, key)] = (level - 1.0, now)
            self._buckets.move_to_end((name, key))
            while len(self._buckets) > self._max:
                self._buckets.popitem(last=False)
            return None

    @staticmethod
    def _wait(level: float, limit: RateLimit) -> float:
        return (1.0 - level) * _MINUTE / limit.per_min


def retry_after(seconds: float) -> bytes:
    """A `Retry-After` value: whole seconds, at least 1."""
    return str(max(1, math.ceil(seconds))).encode("ascii")


@dataclass(frozen=True)
class LanInfo:
    """How other devices reach this gateway: the URL for the pairing QR code, and the SHA-256 of
    the certificate it serves (None for a publicly trusted certificate or plain loopback HTTP)."""

    url: str
    fingerprint: str | None


class Security:
    """What the guards and the pairing and device routes share for one app."""

    def __init__(
        self,
        settings: GatewaySettings,
        devices: DeviceRegistry,
        codes: PairingCodes,
        audit: AuditLog,
        *,
        lan: LanInfo | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.settings, self.devices, self.codes, self.audit, self.lan = settings, devices, codes, audit, lan
        self.limiter = limiter if limiter is not None else RateLimiter()

    def listener(self, scope: Scope) -> Listener:
        tagged = scope.get(LISTENER_KEY)
        if tagged in ("lan", "loopback"):
            return tagged
        return "loopback" if is_loopback(self.settings.host) else "lan"

    def token_required(self, listener: Listener) -> bool:
        return listener == "lan" or loopback_auth(self.settings)

    def is_admin(self, scope: Scope) -> bool:
        return bool(scope.get(ADMIN_KEY))

    def audit_refusal(self, event: Event, address: str, **details: str | int | bool | None) -> None:
        """Audit a refusal anyone can provoke, at most `security.rate_limits.audit_refusals` lines
        per address (module docstring of `audit.py`)."""
        limit = self.settings.security.audit_refusal_limit
        if self.limiter.take("audit_refusals", address, limit) is None:
            self.audit.write(event, client=address, **details)

    def device(self, scope: Scope) -> Device | None:
        value = scope.get(DEVICE_KEY)
        return value if isinstance(value, Device) else None


class ListenerTag:
    """Tag every request of one server with its listener (module docstring)."""

    def __init__(self, app: Callable[..., Any], listener: Listener) -> None:
        self._app, self._listener = app, listener

    async def __call__(self, scope: Scope, receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, LISTENER_KEY: self._listener}
        await self._app(scope, receive, send)
