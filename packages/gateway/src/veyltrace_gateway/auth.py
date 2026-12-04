"""The request guards around the API: per-device tokens, the Host-header allowlist, the cross-site
(CSRF) guard and the rate limits (06 §3.6; ADR 20261204-ak-connections-and-security).

Why per-device tokens: the gateway serves one person, but on several devices; each device holds its
own token (`veyltrace_gateway.devices`), issued by a one-time pairing code (`veyltrace_gateway.pairing`),
so one lost phone is revoked without touching the others. It is not the multi-tenant auth that
02 §11 leaves out: every token reads every run.

- Tokens go only in `Authorization: Bearer <token>`, never in a URL, and are never logged. The
  gateway stores only their SHA-256.
- The token is required on the LAN listener always, and on the loopback listener with
  `api.auth_required`, a forwarded name in `api.allowed_hosts` or a non-loopback `api.public_url`
  (`guard.Security.token_required`).
- Exempt: `GET /api/v1/health` (a client probes before pairing), `POST /api/v1/pairing/claim` (the
  pairing code is the credential there; it has its own rate limit), CORS preflights, and the
  console's static files (they hold no run data). FastAPI's `/openapi.json` is guarded like the API.
- A request refused for its token is audited (`auth_failed`) and counts against the address's
  `auth_failures` bucket; once the bucket is empty, a request whose token is not valid gets 429
  (a valid token still passes, so a noisy neighbour behind the same proxy cannot lock it out).
- `POST /api/v1/pairing/claim` is guarded by `ClaimLimit` instead: the address's `claim` bucket is
  taken before the body is read (so malformed claims count), and a body over
  `security.claim_body_max_bytes` is 413 `payload_too_large`, refused from its Content-Length or
  as soon as the streamed bytes pass the cap, never read further.
- State-changing API requests (any method but GET, HEAD, OPTIONS) count against the `writes` bucket.
  Run, replay, live diagnose/snapshot and imported-case diagnose requests are audited as
  `diagnose_requested`, telemetry imports as `import_requested`.
- `POST /api/v1/imports` carries whole files, so `BodyLimit` caps its body at `imports.max_mb`
  (413 `payload_too_large`) inside the token guard: no import body is read without a valid token.
- The Host-header allowlist applies to the loopback listener: CORS does not stop a page whose own
  name resolves to 127.0.0.1 (DNS rebinding), a Host check does. A request without a Host header is
  not a browser request and passes. The LAN listener has no such check: its clients use LAN names,
  and the token guards it.
- The cross-site guard refuses (403 `cross_origin`) a state-changing request that a browser sent
  from another site: an `Origin` that is neither this origin nor an allowed CORS origin, or
  `Sec-Fetch-Site: cross-site` without an allowed `Origin`. CORS only stops a page from *reading*
  the answer; a no-cors POST still reaches the route. A browser request (one with `Origin` or
  `Sec-Fetch-Site`) must also be *non-simple*: carry `Authorization`, a JSON `Content-Type` or
  `X-Veyltrace-Client`, none of which a form or a no-cors `fetch` can send without a CORS preflight
  that the gateway grants no other site. Requests without either header (curl, the CLI, MCP clients)
  are not from a browser and pass. Tokens never live in cookies, so an authenticated request cannot
  be forged from another site in the first place; this guard protects the open loopback gateway.

The legacy helpers (`token_path`, `store_token`, `load_token_sha256`) read and write the v1.0
per-install `token.sha256`, which `DeviceRegistry` still accepts, with `device` scope (not admin:
v1.0 QR codes carried the token itself, so photos of it may exist).
"""

from __future__ import annotations

import os
import re
from collections.abc import Awaitable, Callable, MutableMapping
from pathlib import Path
from typing import Any, Final, Literal

from veyltrace_core.config import data_root
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.api_models import ErrorBody, ErrorDetail
from veyltrace_gateway.devices import token_sha256
from veyltrace_gateway.guard import ADMIN_KEY, DEVICE_KEY, Security, client_address, retry_after

__all__ = [
    "CLIENT_HEADER",
    "TOKEN_FILE",
    "BodyLimit",
    "ClaimLimit",
    "HostAllowlist",
    "OriginGuard",
    "TokenGuard",
    "load_token_sha256",
    "store_token",
    "token_path",
    "token_sha256",
]

#: Where the v1.0 token's hash lives, relative to the data root (06 §3.6).
TOKEN_FILE: Final = ("gateway", "token.sha256")
#: The header the console sends on every request, which makes it non-simple (module docstring).
CLIENT_HEADER: Final = b"x-veyltrace-client"
_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
_BEARER: Final = b"bearer "
_TOKEN_FILE_MODE: Final = 0o600
#: Methods that never change state (RFC 9110 §9.2.1 safe methods); everything else is guarded.
_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
#: Routes whose POST starts an analysis or a snapshot, audited as `diagnose_requested`.
_DIAGNOSE_RE: Final = re.compile(
    r"/api/v1/(runs|live/diagnose|live/snapshot|runs/[0-9a-f]{16}/replay|imports/[0-9a-f]{12}/diagnose)"
)
#: The telemetry import (06 §3.7), audited as `import_requested`.
_IMPORT_PATH: Final = "/api/v1/imports"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


# --- the v1.0 per-install token file ------------------------------------------------------------


def token_path(root: Path | None = None) -> Path:
    """`<data root>/gateway/token.sha256`."""
    return (root if root is not None else data_root()).joinpath(*TOKEN_FILE)


def store_token(token: str, path: Path | None = None) -> Path:
    """Write a v1.0 token hash (tests and migration fixtures; pairing no longer does this)."""
    target = path if path is not None else token_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), _TOKEN_FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        handle.write((token_sha256(token) + "\n").encode("ascii"))
    os.replace(tmp, target)
    return target


def load_token_sha256(path: Path | None = None) -> str | None:
    """The stored v1.0 hash, or None when there is none; a malformed file is exit 4."""
    target = path if path is not None else token_path()
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"cannot read the gateway token file {target}: {exc}") from exc
    value = raw.decode("ascii", errors="replace").strip()
    if _SHA256_RE.fullmatch(value) is None:
        raise ConfigError(f"{target} must hold one lower-case hex SHA-256; delete it or pair again")
    return value


# --- helpers ------------------------------------------------------------------------------------


def _header(scope: Scope, name: bytes) -> bytes | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return bytes(value)
    return None


def _host_name(raw: bytes) -> str:
    """The Host header without its port, lower case: `[::1]:8000` -> `[::1]`, `a:1` -> `a`."""
    host = raw.decode("latin-1").strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1] if "]" in host else host
    return host.rsplit(":", 1)[0] if ":" in host else host


def _unsafe(scope: Scope) -> bool:
    return scope["type"] == "http" and str(scope.get("method", "")).upper() not in _SAFE_METHODS


async def send_error(
    send: Send, status: int, code: str, message: str, extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    body = ErrorBody(error=ErrorDetail(code=code, message=message)).model_dump_json().encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _rate_limited(send: Send, seconds: float) -> None:
    await send_error(
        send, 429, "rate_limited", "too many requests from this address; try again later (06 §3.6)",
        [(b"retry-after", retry_after(seconds))],
    )  # fmt: skip


# --- guards -------------------------------------------------------------------------------------


class HostAllowlist:
    """Refuse (400 `invalid_host`) a loopback-listener request whose Host is not in the allowlist."""

    def __init__(self, app: ASGIApp, *, allowed: tuple[str, ...], security: Security) -> None:
        self._app, self._allowed, self._security = app, frozenset(allowed), security

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self._security.listener(dict(scope)) == "loopback":
            raw = _header(scope, b"host")
            if raw is not None and _host_name(raw) not in self._allowed:
                await send_error(send, 400, "invalid_host", "Host header not allowed (06 §3.6)")
                return
        await self._app(scope, receive, send)


def _netloc(origin: str) -> str | None:
    """`scheme://host[:port]` of an Origin header -> `host[:port]` lower case; None if malformed."""
    scheme, sep, rest = origin.partition("://")
    if not sep or not scheme or not rest or "/" in rest:
        return None
    return rest.lower()


def _json_content(scope: Scope) -> bool:
    raw = _header(scope, b"content-type")
    if raw is None:
        return False
    media = raw.decode("latin-1").split(";", 1)[0].strip().lower()
    return media == "application/json" or (media.startswith("application/") and media.endswith("+json"))


class OriginGuard:
    """Refuse (403 `cross_origin`) a state-changing browser request from another site, or one that a
    form could have sent (module docstring).

    Same origin means the Origin's host and port equal the Host header (a TLS-terminating proxy
    may change the scheme, so the scheme is not compared); `allowed` are the CORS origins.
    """

    def __init__(self, app: ASGIApp, *, allowed: tuple[str, ...], security: Security | None = None) -> None:
        self._app, self._allowed = app, frozenset(o.lower().rstrip("/") for o in allowed)
        self._security = security

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if _unsafe(scope):
            reason = self._refusal(scope)
            if reason is not None:
                if self._security is not None:
                    self._security.audit_refusal(
                        "cross_site_refused", client_address(dict(scope)),
                        listener=self._security.listener(dict(scope)), route=str(scope.get("path", "")),
                        reason=reason,
                    )  # fmt: skip
                await send_error(
                    send, 403, "cross_origin",
                    "a state-changing request from another site, or one a web form could send, is "
                    "refused (06 §3.6)",
                )  # fmt: skip
                return
        await self._app(scope, receive, send)

    def _refusal(self, scope: Scope) -> str | None:
        raw_origin = _header(scope, b"origin")
        site = _header(scope, b"sec-fetch-site")
        if raw_origin is None and site is None:
            return None  # not a browser: curl, the CLI, MCP clients
        if raw_origin is None:
            if site is not None and site.strip().lower() == b"cross-site":
                return "cross_site"
        elif not self._same_or_allowed(scope, raw_origin):
            return "foreign_origin"
        simple = not (
            _header(scope, b"authorization") is not None
            or _json_content(scope)
            or _header(scope, CLIENT_HEADER) is not None
        )
        return "simple_request" if simple else None

    def _same_or_allowed(self, scope: Scope, raw_origin: bytes) -> bool:
        origin = raw_origin.decode("latin-1").strip().lower().rstrip("/")
        if origin in self._allowed:
            return True
        host = _header(scope, b"host")
        netloc = _netloc(origin)
        return host is not None and netloc is not None and netloc == host.decode("latin-1").strip().lower()


class ClaimLimit:
    """Rate limit and size cap of the pairing claim, before routing (module docstring). The claim is
    the one route a token-required listener serves without a token, so this runs before FastAPI
    reads and parses its body (#685 review: a 200 MiB claim body peaked at 600 MiB of memory)."""

    def __init__(self, app: ASGIApp, *, security: Security, path: str) -> None:
        self._app, self._security, self._path = app, security, path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") != self._path or scope.get("method") == "OPTIONS":
            await self._app(scope, receive, send)
            return
        sec = self._security
        view = dict(scope)
        address, listener = client_address(view), sec.listener(view)
        limit, cap = sec.settings.security.claim_limit, sec.settings.security.claim_body_max_bytes
        wait = sec.limiter.take("claim", address, limit)
        if wait is not None:  # an ongoing lockout: its line was written when it began
            await send_error(
                send, 429, "rate_limited", "too many pairing attempts from this address; wait a minute",
                [(b"retry-after", retry_after(wait))],
            )  # fmt: skip
            return
        if sec.limiter.check("claim", address, limit) is not None:
            # This claim emptied the bucket: one line per lockout, within the refusal budget.
            sec.audit_refusal("rate_limited", address, listener=listener, route=self._path, reason="claim")
        declared = _header(scope, b"content-length")
        if declared is not None and not declared.strip().isdigit():
            await send_error(send, 400, "invalid_request", "Content-Length is not a number")
            return
        if declared is not None and int(declared) > cap:
            await _too_large(send, cap)
            return
        body = await _read_capped(receive, cap)
        if isinstance(body, bytes):
            await self._app(scope, _replay(body, receive), send)
        elif body == "too_large":
            await _too_large(send, cap)
        # else the client left mid-body: there is no one to answer


async def _read_capped(receive: Receive, cap: int) -> bytes | Literal["too_large", "gone"]:
    """The whole request body; `too_large` as soon as it passes `cap` bytes (nothing more is
    read), `gone` when the client disconnects first."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return "gone"
        chunk = bytes(message.get("body", b""))
        size += len(chunk)
        if size > cap:
            return "too_large"
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes, receive: Receive) -> Receive:
    """`receive` that hands the app the already-read body once, then defers to the client's."""
    sent = False

    async def replayed() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replayed


async def _too_large(send: Send, cap: int) -> None:
    await send_error(send, 413, "payload_too_large", f"a pairing claim is at most {cap} bytes (06 §3.6)")


class BodyLimit:
    """A size cap on one POST route's body, before FastAPI reads it: refused from its
    Content-Length or as soon as the streamed bytes pass `cap` (413 `payload_too_large` with
    `message`). The telemetry import carries whole files (06 §3.7), so it gets one; it sits inside
    the token guard, so only a client with a valid token gets this far."""

    def __init__(self, app: ASGIApp, *, path: str, cap: int, message: str) -> None:
        self._app, self._path, self._cap, self._message = app, path, cap, message

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") != self._path or scope.get("method") != "POST":
            await self._app(scope, receive, send)
            return
        declared = _header(scope, b"content-length")
        if declared is not None and not declared.strip().isdigit():
            await send_error(send, 400, "invalid_request", "Content-Length is not a number")
            return
        if declared is not None and int(declared) > self._cap:
            await send_error(send, 413, "payload_too_large", self._message)
            return
        body = await _read_capped(receive, self._cap)
        if isinstance(body, bytes):
            await self._app(scope, _replay(body, receive), send)
        elif body == "too_large":
            await send_error(send, 413, "payload_too_large", self._message)
        # else the client left mid-body: there is no one to answer


def _revocable(receive: Receive, sec: Security, device_id: str) -> Receive:
    """`receive` that reports a disconnect once the device is revoked, so a long-lived stream
    (`/live/events` and `/runs/{run_id}/events`, which poll `request.is_disconnected`) ends for a
    revoked phone instead of carrying on until the network drops (#685 review)."""

    async def guarded() -> Message:
        if sec.devices.get(device_id) is None:
            return {"type": "http.disconnect"}
        return await receive()

    return guarded


class TokenGuard:
    """Check the device token on `/api/...` (and the paths in `also`), set the scope keys of
    `guard.py`, apply the auth-failure and write rate limits, and audit (module docstring)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        security: Security,
        prefix: str,
        exempt: frozenset[str],
        also: frozenset[str] = frozenset(),
    ) -> None:
        self._app, self._security, self._prefix, self._exempt = app, security, prefix, exempt
        self._also = also

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        sec = self._security
        view = dict(scope)
        listener = sec.listener(view)
        address = client_address(view)
        limits = sec.settings.security
        scope[DEVICE_KEY], scope[ADMIN_KEY] = None, False
        if self._guarded(scope):
            if sec.token_required(listener):
                # A valid token always passes (a 256-bit secret cannot be guessed), so a noisy
                # neighbour behind the same proxy address cannot lock paired devices out; the
                # lockout applies to failures only (#685 review).
                presented = self._presented(scope)
                device = sec.devices.authenticate(presented) if presented is not None else None
                if device is None:
                    wait = sec.limiter.check("auth_failures", address, limits.auth_failure_limit)
                    if wait is not None:
                        await _rate_limited(send, wait)
                        return
                    sec.limiter.take("auth_failures", address, limits.auth_failure_limit)
                    sec.audit_refusal(
                        "auth_failed", address, listener=listener, route=str(scope.get("path", "")),
                        reason="no_token" if presented is None else "unknown_token",
                    )  # fmt: skip
                    if sec.limiter.check("auth_failures", address, limits.auth_failure_limit) is not None:
                        # This failure emptied the bucket: one line per lockout, not per refused
                        # request, and within the address's refusal budget (#685 review).
                        sec.audit_refusal("rate_limited", address, listener=listener, reason="auth_failures")
                    await send_error(
                        send, 401, "unauthorized", "missing, wrong or revoked device token (06 §3.6)",
                        [(b"www-authenticate", b'Bearer realm="veyltrace"')],
                    )  # fmt: skip
                    return
                scope[DEVICE_KEY], scope[ADMIN_KEY] = device, device.scope == "admin"
                receive = _revocable(receive, sec, device.device_id)
            else:
                scope[ADMIN_KEY] = True  # the local user on an open loopback listener (v1.0 model)
            if _unsafe(scope):
                wait = sec.limiter.take("writes", address, limits.write_limit)
                if wait is not None:
                    sec.audit_refusal(
                        "rate_limited", address, listener=listener, route=str(scope.get("path", "")),
                        reason="writes",
                    )  # fmt: skip
                    await _rate_limited(send, wait)
                    return
                path = str(scope.get("path", ""))
                audited = (
                    "diagnose_requested" if _DIAGNOSE_RE.fullmatch(path)
                    else "import_requested" if path == _IMPORT_PATH
                    else None
                )  # fmt: skip
                if audited is not None:
                    device = sec.device(dict(scope))
                    sec.audit.write(
                        audited, client=address, listener=listener, route=path,
                        device_id=device.device_id if device else None,
                        device_name=device.name if device else None,
                    )  # fmt: skip
        await self._app(scope, receive, send)

    def _guarded(self, scope: Scope) -> bool:
        path = str(scope.get("path", ""))
        if scope.get("method") == "OPTIONS" or path in self._exempt:
            return False
        return path == self._prefix or path.startswith(self._prefix + "/") or path in self._also

    @staticmethod
    def _presented(scope: Scope) -> str | None:
        raw = _header(scope, b"authorization")
        if raw is None or raw[: len(_BEARER)].lower() != _BEARER:
            return None
        token = raw[len(_BEARER) :].strip().decode("latin-1")
        return token or None
