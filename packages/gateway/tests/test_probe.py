"""Health's LLM runtime probe (06 §3.2, §7; C-16): cached, in the background, never blocking; and the
`degraded` rule (#685): only when the configured defaults need the model."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Literal

import pytest

from veyltrace_core.config import load_section_file
from veyltrace_core.testing import repo_root
from veyltrace_gateway.app import ai_needed, create_app
from veyltrace_gateway.probe import ProviderProbe
from veyltrace_gateway.settings import load_settings
from veyltrace_llm.guard import Endpoint
from veyltrace_llm.transport import HttpResponse, TransportError

CONFIG = repo_root() / "config"
LLM = load_section_file("llm", config_dir=CONFIG)
WAIT_S = 10


class FakeTransport:
    """Answers each GET with `status`, or raises a connection error when `status` is None; a GET
    waits for `gate` first, so a test can hold a probe in flight."""

    def __init__(self, status: int | None = 200) -> None:
        self.status = status
        self.calls: list[tuple[str, str, float]] = []
        self.gate = threading.Event()
        self.gate.set()

    def request(
        self,
        method: Literal["GET", "POST"],
        endpoint: Endpoint,
        route: str,
        body: bytes | None,
        headers: Mapping[str, str],
        connect_timeout_s: float,
        timeout_s: float,
    ) -> HttpResponse:
        self.gate.wait(WAIT_S)
        self.calls.append((method, endpoint.url(route), connect_timeout_s))
        if self.status is None:
            raise TransportError("connection", "refused")
        return HttpResponse(self.status, b"{}")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_first_answer_is_null_then_the_cached_result_until_it_is_stale() -> None:
    transport, clock = FakeTransport(), Clock()
    probe = ProviderProbe(LLM, timeout_s=2, ttl_s=30, transport=transport, clock=clock)
    assert probe.reachable() is None  # returns at once; the GET runs in the background
    probe.join(WAIT_S)
    assert probe.reachable() is True
    assert transport.calls == [("GET", "http://127.0.0.1:11434/api/version", 2)]  # ollama's version route
    clock.now = 29.0
    probe.reachable()
    probe.join(WAIT_S)
    assert len(transport.calls) == 1  # cached
    transport.status, clock.now = None, 30.0
    assert probe.reachable() is True  # stale: still the old answer while the new probe runs
    probe.join(WAIT_S)
    assert probe.reachable() is False and len(transport.calls) == 2


def test_any_http_status_is_reachable_and_one_probe_runs_at_a_time() -> None:
    transport = FakeTransport(status=404)
    transport.gate.clear()
    probe = ProviderProbe(LLM, timeout_s=2, ttl_s=30, transport=transport)
    for _ in range(5):
        assert probe.reachable() is None  # never waits on the held GET
    transport.gate.set()
    probe.join(WAIT_S)
    assert probe.reachable() is True and len(transport.calls) == 1


def test_fake_has_no_runtime_and_a_refused_config_is_unreachable() -> None:
    transport = FakeTransport()
    assert (
        ProviderProbe({**LLM, "provider": "fake"}, timeout_s=2, ttl_s=30, transport=transport).reachable()
        is None
    )
    remote = ProviderProbe(
        {**LLM, "base_url": "http://192.0.2.1:11434"}, timeout_s=2, ttl_s=30, transport=transport
    )
    assert remote.reachable() is False  # the localhost guard refuses it, as an AI-on run would
    assert transport.calls == []
    compat = ProviderProbe({**LLM, "provider": "openai_compat"}, timeout_s=2, ttl_s=30, transport=transport)
    assert compat.check() is True and transport.calls[-1][1].endswith("/v1/chat/completions")


def _health(app: Any) -> dict[str, Any]:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": "/api/v1/health", "raw_path": b"/api/v1/health", "query_string": b"",
        "root_path": "", "headers": [], "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return json.loads(b"".join(m.get("body", b"") for m in sent[1:]))


def _settings(mode: str = "off", live: bool = False, modes: tuple[str, ...] = ("off", "record")) -> Any:
    loaded = load_settings(CONFIG)
    return replace(
        loaded,
        default_ai_mode=mode,
        live_enabled=live,
        live=replace(loaded.live, ai_modes=modes),
    )


@pytest.mark.parametrize(
    ("mode", "live", "modes", "needed"),
    [
        ("off", False, ("off", "record"), False),  # the shipped default: live off, AI off
        ("off", True, ("off",), False),
        ("off", True, ("off", "record"), True),
        ("record", False, ("off",), True),
        ("replay", False, ("off", "record"), False),  # replay reads cassettes, never the model
        ("replay", True, ("off",), False),
        ("replay", True, ("off", "record"), True),  # but live record runs still need it
    ],
)
def test_ai_is_needed_only_when_the_defaults_call_the_model(
    mode: str, live: bool, modes: tuple[str, ...], needed: bool
) -> None:
    assert ai_needed(_settings(mode, live, modes)) is needed


def test_ai_replay_by_default_is_not_degraded() -> None:
    """#685 review: the cassette demo (02 §10, AI replay by default) needs no model runtime, so an
    unreachable one is a reason, not a degraded gateway, and the reason does not contradict itself."""
    probe = ProviderProbe(LLM, timeout_s=2, ttl_s=30, transport=FakeTransport(status=None))
    assert probe.check() is False
    health = _health(create_app(_settings("replay"), config_dir=CONFIG, probe=probe))
    assert (health["status"], health["ai"]["default_mode"], health["ai"]["reachable"]) == (
        "ok",
        "replay",
        False,
    )
    runtime = f"its model runtime ({LLM['provider']}) does not answer"
    assert health["reason"] == (
        f"AI replays recorded answers by default (jobs.default_ai_mode: replay); {runtime}, which "
        "only AI record runs need."
    )


def test_health_degrades_only_when_the_ai_is_needed() -> None:
    """#685 W-02/D5: with AI off an unreachable runtime is a reason, not a degraded gateway."""
    transport = FakeTransport(status=None)
    probe = ProviderProbe(LLM, timeout_s=2, ttl_s=30, transport=transport)
    app = create_app(config_dir=CONFIG, probe=probe)  # AI off, live off
    first = _health(app)
    assert (first["status"], first["ai"]["reachable"], first["reason"]) == ("ok", None, None)
    probe.join(WAIT_S)
    second = _health(app)
    assert (second["status"], second["ai"]["reachable"]) == ("ok", False)
    runtime = f"its model runtime ({LLM['provider']}) does not answer"
    assert second["reason"] == f"AI is off; {runtime}, which only AI record runs need."
    transport.status = 200
    assert probe.check() is True
    third = _health(app)
    assert (third["status"], third["ai"]["reachable"], third["reason"]) == ("ok", True, None)


@pytest.mark.parametrize(
    ("mode", "live", "says"),
    [
        ("record", False, "jobs.default_ai_mode: record"),
        ("off", True, "live.ai_modes: record"),
        ("replay", True, "live.ai_modes: record"),
    ],
)
def test_health_is_degraded_when_needed_ai_is_unreachable(mode: str, live: bool, says: str) -> None:
    probe = ProviderProbe(LLM, timeout_s=2, ttl_s=30, transport=FakeTransport(status=None))
    assert probe.check() is False
    health = _health(create_app(_settings(mode, live), config_dir=CONFIG, probe=probe))
    assert (health["status"], health["ai"]["reachable"]) == ("degraded", False)
    assert says in health["reason"] and health["reason"].endswith("AI-off runs and replays still work.")
