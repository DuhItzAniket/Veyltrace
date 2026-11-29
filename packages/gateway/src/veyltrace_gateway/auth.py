"""The per-install bearer token and the request guards around the API (06 §3.6).

Why a single token: the gateway serves one user, so one shared secret per install is enough to
keep a LAN or phone client out of reach of other people on the network. It is not the
multi-tenant auth that 02 §11 leaves out of v1.0.

- The token is minted with `secrets.token_urlsafe(32)` by `python -m veyltrace_gateway pair` and
  only its SHA-256 is kept, at `${VEYLTRACE_DATA}/gateway/token.sha256` (never in the repo or
  `runs/`). Requests are checked with `hmac.compare_digest` on the hashes.
- `GET /api/v1/health` is exempt, so a client can probe the gateway before it is paired; the
  console's static files are exempt too (they hold no run data). FastAPI's `/openapi.json` is
  guarded like the API.
- The Host-header allowlist applies while the bind is loopback: CORS does not stop a page whose
  own name resolves to 127.0.0.1 (DNS rebinding), a Host check does. A request without a Host
  header is not a browser request and passes.
- The Origin guard refuses a state-changing request (any method but GET, HEAD, OPTIONS) that a
  browser sent from another site. CORS only stops a page from *reading* the answer: a no-cors
  POST with no body or a text/plain body still reaches the route and would start a run or a
  replay on a loopback gateway without a token. Browsers always send `Origin` on such a POST, so
  one that is neither this origin nor in the CORS list (or `Sec-Fetch-Site: cross-site` without an
  allowed `Origin`) is refused; requests without either header (curl, the CLI, MCP clients) pass.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from pathlib import Path
from typing import Any, Final

from veyltrace_core.config import data_root
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.api_models import ErrorBody, ErrorDetail
from veyltrace_gateway.settings import GatewaySettings, auth_needed, forwarded_hosts, is_loopback

__all__ = [
    "TOKEN_FILE",
    "BearerAuth",
    "HostAllowlist",
    "OriginGuard",
    "load_token_sha256",
    "mint_token",
    "resolve_token",
    "store_token",
    "token_path",
    "token_sha256",
]

#: Where the token's hash lives, relative to the data root (06 §3.6).
TOKEN_FILE: Final = ("gateway", "token.sha256")
#: secrets.token_urlsafe(32): 32 random bytes, 43 URL-safe characters.
TOKEN_BYTES: Final = 32
_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
_BEARER: Final = b"bearer "
_TOKEN_FILE_MODE: Final = 0o600

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def token_path(root: Path | None = None) -> Path:
    """`<data root>/gateway/token.sha256`."""
    return (root if root is not None else data_root()).joinpath(*TOKEN_FILE)


def token_sha256(token: str) -> str:
    """Lower-case hex SHA-256 of the token's UTF-8 bytes."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_token() -> str:
    """A fresh random token (the gateway may use entropy; it is not analysis code)."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def store_token(token: str, path: Path | None = None) -> Path:
    """Replace the stored hash with this token's (older pairings stop working) and return the file."""
    target = path if path is not None else token_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    # Created owner-only where the OS has mode bits (Windows ignores them; the data root is per user).
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), _TOKEN_FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        handle.write((token_sha256(token) + "\n").encode("ascii"))
    os.replace(tmp, target)
    return target


def load_token_sha256(path: Path | None = None) -> str | None:
    """The stored hash, or None when no token has been paired yet; a malformed file is exit 4."""
    target = path if path is not None else token_path()
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"cannot read the gateway token file {target}: {exc}") from exc
    value = raw.decode("ascii", errors="replace").strip()
    if _SHA256_RE.fullmatch(value) is None:
        msg = f"{target} must hold one lower-case hex SHA-256; run `python -m veyltrace_gateway pair` again"
        raise ConfigError(msg)
    return value


def resolve_token(settings: GatewaySettings, path: Path | None = None) -> str | None:
    """The hash the API must check, or None when auth is off (loopback without api.auth_required).

    A bind that needs auth (06 §3.6) without a paired token is a ConfigError (exit 4).
    """
    if not auth_needed(settings):
        return None
    stored = load_token_sha256(path)
    if stored is None:
        where = path if path is not None else token_path()
        why = _why_auth(settings)
        msg = f"{why} but no token is paired ({where}); run `python -m veyltrace_gateway pair` first"
        raise ConfigError(msg)
    return stored


def _why_auth(settings: GatewaySettings) -> str:
    if not is_loopback(settings.host):
        return f"{settings.host!r} is not loopback"
    forwarded = forwarded_hosts(settings)
    if forwarded:
        return f"api.allowed_hosts holds forwarded names {list(forwarded)} (reachable off this machine)"
    return "api.auth_required is true"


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


async def _send_error(
    send: Send, status: int, code: str, message: str, extra: list[tuple[bytes, bytes]]
) -> None:
    body = ErrorBody(error=ErrorDetail(code=code, message=message)).model_dump_json().encode("utf-8")
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *extra]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class HostAllowlist:
    """Refuse (400 `invalid_host`) an HTTP request whose Host header is not in the allowlist."""

    def __init__(self, app: ASGIApp, *, allowed: tuple[str, ...]) -> None:
        self._app, self._allowed = app, frozenset(allowed)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raw = _header(scope, b"host")
            if raw is not None and _host_name(raw) not in self._allowed:
                await _send_error(send, 400, "invalid_host", "Host header not allowed (06 §3.6)", [])
                return
        await self._app(scope, receive, send)


#: Methods that never change state (RFC 9110 §9.2.1 safe methods); everything else is guarded.
_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})


def _netloc(origin: str) -> str | None:
    """`scheme://host[:port]` of an Origin header -> `host[:port]` lower case; None if malformed."""
    scheme, sep, rest = origin.partition("://")
    if not sep or not scheme or not rest or "/" in rest:
        return None
    return rest.lower()


class OriginGuard:
    """Refuse (403 `cross_origin`) a state-changing request that a browser sent from another site.

    Same origin means the Origin's host and port equal the Host header (a TLS-terminating proxy
    may change the scheme, so the scheme is not compared); `allowed` are the CORS origins.
    """

    def __init__(self, app: ASGIApp, *, allowed: tuple[str, ...]) -> None:
        self._app, self._allowed = app, frozenset(o.lower().rstrip("/") for o in allowed)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        unsafe = scope["type"] == "http" and str(scope.get("method", "")).upper() not in _SAFE_METHODS
        if unsafe and not self._permitted(scope):
            await _send_error(
                send, 403, "cross_origin",
                "a state-changing request from another site is refused (06 §3.6)", [],
            )  # fmt: skip
            return
        await self._app(scope, receive, send)

    def _permitted(self, scope: Scope) -> bool:
        raw_origin = _header(scope, b"origin")
        if raw_origin is None:
            site = _header(scope, b"sec-fetch-site")
            return site is None or site.strip().lower() != b"cross-site"
        origin = raw_origin.decode("latin-1").strip().lower().rstrip("/")
        if origin in self._allowed:
            return True
        host = _header(scope, b"host")
        netloc = _netloc(origin)
        return host is not None and netloc is not None and netloc == host.decode("latin-1").strip().lower()


class BearerAuth:
    """Require `Authorization: Bearer <token>` on `/api/...` except the exempt paths, and on the
    paths in `also` (FastAPI's `/openapi.json`), with 401 otherwise.

    CORS preflights (OPTIONS) pass, because a browser never sends credentials on them; the CORS
    middleware outside this one answers them.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        token_sha256: str,
        prefix: str,
        exempt: frozenset[str],
        also: frozenset[str] = frozenset(),
    ) -> None:
        self._app, self._hash, self._prefix, self._exempt = app, token_sha256, prefix, exempt
        self._also = also

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self._guarded(scope) and not self._authorized(scope):
            await _send_error(
                send, 401, "unauthorized", "missing or wrong bearer token (06 §3.6)",
                [(b"www-authenticate", b'Bearer realm="veyltrace"')],
            )  # fmt: skip
            return
        await self._app(scope, receive, send)

    def _guarded(self, scope: Scope) -> bool:
        path = str(scope.get("path", ""))
        if scope.get("method") == "OPTIONS" or path in self._exempt:
            return False
        return path == self._prefix or path.startswith(self._prefix + "/") or path in self._also

    def _authorized(self, scope: Scope) -> bool:
        raw = _header(scope, b"authorization")
        if raw is None or raw[: len(_BEARER)].lower() != _BEARER:
            return False
        presented = raw[len(_BEARER) :].strip().decode("latin-1")
        return hmac.compare_digest(token_sha256(presented), self._hash)
