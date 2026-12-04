"""Health's LLM runtime probe (06 §3.2, §7; C-16): does the runtime of `config/llm.yaml` answer?

Why a background thread: a request handler never waits on the network (package Never list), and
start-up must not wait for a runtime that may be down or still loading a model. `reachable()`
returns the last answer at once and, when that answer is older than `api.health_probe_ttl_s`,
starts one GET in a daemon thread; the next health request sees its result.

What "reachable" means: the runtime answered HTTP at all, on the provider's version route (the
chat route when it has none). Any status counts, because a 404 still proves the server is up;
only a refused or timed-out connection is unreachable. The probe never sends a prompt, never
retries and never logs a header. It goes through `veyltrace_llm`'s localhost guard and
transport, so it can reach only the endpoint the runs would use (02 §9; AGENTS §4.3). A config
the guard refuses is unreachable too, since an AI-on run would stop on it.

`fake` has no runtime to ask, so its answer is null, as with the probe switched off.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Final

from veyltrace_core.errors import ConfigError
from veyltrace_core.log import get_logger
from veyltrace_llm.guard import Endpoint
from veyltrace_llm.http_provider import HttpProvider
from veyltrace_llm.providers import provider_for
from veyltrace_llm.settings import settings_from
from veyltrace_llm.transport import HttpTransport, Transport, TransportError

__all__ = ["ProviderProbe"]

_LOG: Final = get_logger(__name__)


class ProviderProbe:
    """The cached, non-blocking reachability of one LLM runtime."""

    def __init__(
        self,
        llm: Mapping[str, Any],
        *,
        timeout_s: float,
        ttl_s: float,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timeout_s, self._ttl_s, self._clock = timeout_s, ttl_s, clock
        self._transport: Transport = transport if transport is not None else HttpTransport()
        self._lock = threading.Lock()
        self._reachable: bool | None = None
        self._checked: float | None = None  # clock value of the last answer
        self._thread: threading.Thread | None = None
        self._target: tuple[Endpoint, str] | None = None
        self._fixed: bool | None = None  # an answer no probe can change (fake, refused config)
        try:
            settings = settings_from(llm)
        except ConfigError as exc:
            _LOG.warning("health_probe_config", error=str(exc), effect="ai.reachable is false")
            self._fixed = self._reachable = False
            return
        provider = provider_for(settings)
        if isinstance(provider, HttpProvider):
            route = provider.version_route if provider.version_route is not None else provider.chat_route
            self._target = (settings.endpoint, route)

    def reachable(self) -> bool | None:
        """The last answer (null before the first); starts a refresh in the background when stale."""
        with self._lock:
            if self._fixed is not None or self._target is None:
                return self._fixed
            stale = self._checked is None or self._clock() - self._checked >= self._ttl_s
            if stale and self._thread is None:
                self._thread = threading.Thread(target=self._run, name="veyltrace-health-probe", daemon=True)
                self._thread.start()
            return self._reachable

    def join(self, timeout_s: float | None = None) -> None:
        """Wait for a probe in flight (tests and start-up diagnostics only)."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout_s)

    def check(self) -> bool | None:
        """Ask the runtime now, in this thread, and cache the answer."""
        if self._target is None:
            return self._fixed
        endpoint, route = self._target
        try:
            self._transport.request("GET", endpoint, route, None, {}, self._timeout_s, self._timeout_s)
            found = True
        except TransportError as exc:
            _LOG.info("health_probe_unreachable", url=endpoint.url(route), kind=exc.kind)
            found = False
        except Exception as exc:  # a probe must never take the gateway down
            _LOG.warning("health_probe_failed", url=endpoint.url(route), error=f"{type(exc).__name__}: {exc}")
            found = False
        with self._lock:
            self._reachable, self._checked = found, self._clock()
        return found

    def _run(self) -> None:
        try:
            self.check()
        finally:
            with self._lock:
                self._thread = None
