"""The live half of `diagnose({window_min})` (06 §4): ask the local gateway, which holds the buffer.

Why over HTTP: the live buffer lives in the gateway process, and the MCP server is a process of its
own (stdio agents launch it). So the MCP server calls the gateway's `POST /api/v1/live/diagnose`
with `before_min = window_min` and polls `GET /api/v1/runs/{run_id}`, as the console does; the
gateway writes the snapshot and queues the runs (06 §3.4). The URL is `mcp.gateway_url`, which
settings accept only as a loopback origin, and nothing from a tool's input goes into it except a
run id that has already matched the run id pattern. A gateway with auth on (`api.auth_required`)
takes the bearer token from the `VEYLTRACE_GATEWAY_TOKEN` environment variable; it is never logged.
Requests never go through a proxy (HTTP(S)_PROXY or the Windows proxy settings), which would carry
the token off this machine: the opener has an empty ProxyHandler.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Final, Protocol, cast

from veyltrace_core.ids import is_run_id

__all__ = ["OPENER", "TOKEN_ENV", "GatewayLive", "LiveError", "LiveGateway"]

#: Environment variable holding the bearer token of a paired gateway (06 §3.6).
TOKEN_ENV: Final = "VEYLTRACE_GATEWAY_TOKEN"
_API: Final = "/api/v1"
#: No proxies at all, whatever the environment or the OS settings say: the gateway is loopback.
OPENER: Final = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LiveError(Exception):
    """A refusal from the gateway (its 06 §3.1 error code) or an unreachable gateway."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class LiveGateway(Protocol):
    """What `diagnose({window_min})` needs from the gateway; tests pass a fake."""

    def diagnose(self, before_min: int) -> str:
        """Snapshot the last `before_min` minutes and queue the runs; returns the AI-off run's id."""
        ...

    def state(self, run_id: str) -> tuple[str, str | None]:
        """The run's `run_status.state` and `error`."""
        ...


class GatewayLive:
    """`LiveGateway` over the local gateway's HTTP API (stdlib urllib, no extra dependency)."""

    def __init__(self, url: str, token: str | None = None, *, timeout_s: float) -> None:
        self._url, self._timeout_s = url.rstrip("/"), timeout_s
        self._token = token if token is not None else os.environ.get(TOKEN_ENV) or None

    def diagnose(self, before_min: int) -> str:
        body = self._call("POST", "/live/diagnose", {"before_min": before_min})
        run_id = body.get("run_id")
        if not is_run_id(run_id):
            raise LiveError("bad_gateway_answer", "live diagnose answered no run id")
        return cast(str, run_id)

    def state(self, run_id: str) -> tuple[str, str | None]:
        if not is_run_id(run_id):
            raise LiveError("invalid_input", f"{run_id!r} is not a run id")
        body = self._call("GET", f"/runs/{run_id}", None)
        error = body.get("error")
        return str(body.get("state")), error if isinstance(error, str) else None

    def _call(self, method: str, path: str, payload: object) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(
            f"{self._url}{_API}{path}", data=data, headers=headers, method=method
        )
        try:
            # The origin is mcp.gateway_url, which settings accept only as loopback http(s).
            with OPENER.open(request, timeout=self._timeout_s) as response:
                return _object(response.read())
        except urllib.error.HTTPError as exc:
            raise _refusal(exc) from None
        except (urllib.error.URLError, OSError) as exc:
            raise LiveError("gateway_unreachable", f"no gateway answers at {self._url}: {exc}") from None


def _object(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(raw)
    except ValueError as exc:
        raise LiveError("bad_gateway_answer", f"the gateway answered no JSON: {exc}") from None
    if not isinstance(found, dict):
        raise LiveError("bad_gateway_answer", "the gateway answered JSON that is not an object")
    return cast(dict[str, Any], found)


def _refusal(exc: urllib.error.HTTPError) -> LiveError:
    """The gateway's own error envelope (06 §3.1), or the bare HTTP status."""
    try:
        error = _object(exc.read()).get("error")
    except LiveError:
        error = None
    if isinstance(error, dict):
        detail = cast(dict[str, Any], error)
        return LiveError(str(detail.get("code")), str(detail.get("message")))
    return LiveError(f"http_{exc.code}", f"the gateway answered HTTP {exc.code}")
