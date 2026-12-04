"""The MCP server (06 §4, §9; X-12): an in-process MCP client calls the three tools on synth.

`diagnose` and `get_receipt` on a synth case; `verify_hypothesis` in a derived run directory that
leaves its source run unchanged; every refusal of an untrusted input (unknown service, predicate,
args, a `subject` key, ids, enums); the live path against a fake gateway; the settings; the
stdio entry point launched as a subprocess, so nothing but the protocol reaches its stdout; and
the entry point killing a run in progress when the server stops.
"""

from __future__ import annotations

import asyncio
import io as stdio
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from email.message import Message
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer

import veyltrace_gateway.mcp.__main__ as entry
from veyltrace_core import io
from veyltrace_core.errors import ConfigError
from veyltrace_core.hashing import sha256_file
from veyltrace_core.ids import case_id, derived_run_id
from veyltrace_core.steps import STEPS
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root
from veyltrace_gateway import jobs
from veyltrace_gateway.jobs import CANCELLED, Job, JobRunner
from veyltrace_gateway.mcp import live_client
from veyltrace_gateway.mcp.__main__ import http_security
from veyltrace_gateway.mcp.live_client import GatewayLive, LiveError
from veyltrace_gateway.mcp.server import create_server
from veyltrace_gateway.mcp.tools import RATIONALE, McpTools
from veyltrace_gateway.settings import GatewaySettings, load_settings, settings_from

CONFIG = repo_root() / "config"
CASE = case_id("synth-01")
ZSCORE = {"predicate": "zscore_above", "args": {"k": 3.0, "signal": "cpu"}}
WAIT_S = 120  # a fake worker starts in about a second; the bound only stops a hung test
_STARTED = {"kind": "progress", "step": 0, "step_name": STEPS[0].name, "event": "started"}
#: A fake analysis worker that never ends: it marks its case as started (a file in argv[1]), reports
#: its first step, then waits for the kill.
HANG = (
    "import json, pathlib, sys, time\n"
    "request = json.loads(sys.stdin.readline())\n"
    "pathlib.Path(sys.argv[1], request['case_id']).write_text('started')\n"
    f"print({json.dumps(json.dumps(_STARTED))}, flush=True)\n"
    "time.sleep(600)\n"
)


def _call(server: MCPServer, name: str, args: dict[str, Any]) -> Any:
    async def go() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, args)

    return asyncio.run(go())


def _ok(server: MCPServer, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = _call(server, name, args)
    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def _error(server: MCPServer, name: str, args: dict[str, Any]) -> str:
    result = _call(server, name, args)
    assert result.is_error, result.structured_content
    return " ".join(getattr(c, "text", "") for c in result.content)


@pytest.fixture(scope="module")
def settings() -> GatewaySettings:
    return load_settings(CONFIG)


@pytest.fixture(scope="module")
def setup(
    tmp_path_factory: pytest.TempPathFactory, settings: GatewaySettings
) -> tuple[MCPServer, JobRunner, Path]:
    root = tmp_path_factory.mktemp("mcp") / "runs"
    runner = JobRunner(root, commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    return create_server(McpTools(settings, root, runner)), runner, root


@pytest.fixture(scope="module")
def diagnosed(setup: tuple[MCPServer, JobRunner, Path]) -> dict[str, Any]:
    server, _, _ = setup
    return _ok(server, "diagnose", {"dataset": "synth", "case_id": CASE})


def _tree(run_dir: Path) -> dict[str, str]:
    return {
        p.relative_to(run_dir).as_posix(): sha256_file(p) for p in sorted(run_dir.rglob("*")) if p.is_file()
    }


def test_the_three_tools_and_their_enums(setup: tuple[MCPServer, JobRunner, Path]) -> None:
    server, _, _ = setup

    async def go() -> Any:
        async with Client(server) as client:
            return await client.list_tools()

    tools = {t.name: t for t in asyncio.run(go()).tools}
    assert sorted(tools) == ["diagnose", "get_receipt", "verify_hypothesis"]
    schema = json.dumps(tools["verify_hypothesis"].input_schema)
    assert '"zscore_above"' in schema and '"cpu"' in schema  # predicate and fault_class enums
    assert set(tools["diagnose"].input_schema["properties"]["ai_mode"]["enum"]) == {"off", "record", "replay"}
    assert all(t.output_schema is not None for t in tools.values())


def test_diagnose_a_synth_case(setup: tuple[MCPServer, JobRunner, Path], diagnosed: dict[str, Any]) -> None:
    server, runner, root = setup
    rid = diagnosed["run_id"]
    run_dir = root / "synth" / CASE / rid
    verdict = json.loads((run_dir / "verdict.json").read_bytes())
    assert diagnosed["status"] == verdict["status"] and diagnosed["root"] == verdict["root"]
    assert diagnosed["candidate_set"] == verdict["candidate_set"]
    assert diagnosed["verdict_hash"] == verdict["verdict_hash"]
    assert Path(diagnosed["receipt_path"]) == run_dir / "receipt.json"
    card = json.loads((run_dir / "card.json").read_bytes())
    assert diagnosed["summary"] == [s["text"] for s in card["summary"]]
    job = runner.get(rid)
    again = _ok(server, "diagnose", {"dataset": "synth", "case_id": CASE})
    assert again == diagnosed and runner.get(rid) is job  # the finished run is reused, not re-run


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({}, "invalid_input"),
        ({"dataset": "synth"}, "invalid_input"),
        ({"dataset": "synth", "case_id": CASE, "window_min": 5}, "invalid_input"),
        ({"dataset": "nosuchset", "case_id": CASE}, "dataset_not_found"),
        ({"window_min": 5}, "live_unavailable"),
        ({"window_min": 5, "ai_mode": "record"}, "invalid_input"),
    ],
)
def test_diagnose_refuses(setup: tuple[MCPServer, JobRunner, Path], args: dict[str, Any], code: str) -> None:
    assert code in _error(setup[0], "diagnose", args)


@pytest.mark.parametrize(
    "args",
    [
        {"dataset": "synth", "case_id": "../../etc"},  # not 12 hex: refused by the input schema
        {"dataset": "synth", "case_id": CASE, "ai_mode": "investigate"},  # not an AI mode
        {"dataset": "Synth;rm", "case_id": CASE},
    ],
)
def test_diagnose_schema_refuses(setup: tuple[MCPServer, JobRunner, Path], args: dict[str, Any]) -> None:
    assert "validation" in _error(setup[0], "diagnose", args).lower()


def test_verify_hypothesis_runs_a_derived_run_and_leaves_the_source(
    setup: tuple[MCPServer, JobRunner, Path], diagnosed: dict[str, Any]
) -> None:
    server, runner, root = setup
    rid = diagnosed["run_id"]
    source = root / "synth" / CASE / rid
    before = _tree(source)
    got = _ok(
        server,
        "verify_hypothesis",
        {"run_id": rid, "service": "cart", "fault_class": "cpu", "predicates": [ZSCORE]},
    )
    assert _tree(source) == before  # 06 §4: the source run is only read
    derived = source.parent / got["run_id"]
    proposals = json.loads((derived / "proposals.json").read_bytes())
    assert got["run_id"] == derived_run_id(rid, {k: v for k, v in proposals.items()})  # OQ-3 default dir
    assert got["run_id"].startswith(f"{rid}-x") and (derived / "receipt.json").is_file()
    assert proposals["mode"] == "external" and proposals["model"] is None
    (proposal,) = proposals["proposals"]
    assert proposal["hypothesis"]["service"] == "cart" and proposal["rationale"] == RATIONALE
    assert all("subject" not in c["args"] for c in proposal["claims"])
    verdict = json.loads((derived / "verdict.json").read_bytes())
    assert got["verdict_hash"] == verdict["verdict_hash"] and got["status"] == verdict["status"]
    (claim,) = got["claims"]
    pool = sorted(
        {r["candidate"] for r in io.read_table("evidence", derived).to_pylist() if r["kind"] == "claim_check"}
    )
    assert sorted(claim["holds"]) == pool and "cart" in pool  # P2: every pool candidate, the caller's too
    ranked = {r["service"]: r for r in verdict["ranked"]}
    assert got["service_in_decision_pool"] == ("cart" in ranked)
    if "cart" in ranked:
        assert got["rank"] == ranked["cart"]["rank"] and got["v"] == ranked["cart"]["v"]
        assert [t["id"] for t in got["trials"]] == [t["id"] for t in ranked["cart"]["trials"]]
    assert got["in_candidate_set"] == any(c["service"] == "cart" for c in verdict["candidate_set"])
    job = runner.get(got["run_id"])
    again = _ok(
        server,
        "verify_hypothesis",
        {"run_id": rid, "service": "cart", "fault_class": "cpu", "predicates": [ZSCORE]},
    )
    assert again == got and runner.get(got["run_id"]) is job  # the derived run is reused


@pytest.mark.parametrize(
    ("service", "claim", "code"),
    [
        ("no-such-service", ZSCORE, "unknown_entity"),
        (
            "cart",
            {"predicate": "zscore_above", "args": {"k": 3.0, "signal": "cpu", "subject": "cart"}},
            "bad_args",
        ),
        ("cart", {"predicate": "zscore_above", "args": {"k": 1e9, "signal": "cpu"}}, "bad_args"),
        ("cart", {"predicate": "zscore_above", "args": {"k": 3.0, "signal": "no_such_signal"}}, "bad_args"),
        ("cart", {"predicate": "onset_before", "args": {"other_service": "nobody"}}, "unknown_entity"),
    ],
)
def test_verify_hypothesis_refuses_and_runs_nothing(
    setup: tuple[MCPServer, JobRunner, Path],
    diagnosed: dict[str, Any],
    service: str,
    claim: dict[str, Any],
    code: str,
) -> None:
    server, _, root = setup
    before = sorted(p.name for p in (root / "synth" / CASE).iterdir())
    args = {"run_id": diagnosed["run_id"], "service": service, "fault_class": "cpu", "predicates": [claim]}
    assert code in _error(server, "verify_hypothesis", args)
    assert sorted(p.name for p in (root / "synth" / CASE).iterdir()) == before


@pytest.mark.parametrize(
    "change",
    [
        {"predicates": [{"predicate": "rm -rf", "args": {}}]},  # not in the predicate library enum
        {"fault_class": "meltdown"},
        {"run_id": "0123456789abcdef-x0123456789ab"},  # a derived run is never a source
        {"predicates": []},
        {"service": "Cart; DROP TABLE"},
    ],
)
def test_verify_hypothesis_schema_refuses(
    setup: tuple[MCPServer, JobRunner, Path], diagnosed: dict[str, Any], change: dict[str, Any]
) -> None:
    args = {
        "run_id": diagnosed["run_id"],
        "service": "cart",
        "fault_class": "cpu",
        "predicates": [ZSCORE],
    } | change
    assert "validation" in _error(setup[0], "verify_hypothesis", args).lower()


def test_verify_hypothesis_needs_a_finished_run_and_few_claims(
    setup: tuple[MCPServer, JobRunner, Path], settings: GatewaySettings, diagnosed: dict[str, Any]
) -> None:
    server = setup[0]
    args = {"run_id": "0123456789abcdef", "service": "cart", "fault_class": "cpu", "predicates": [ZSCORE]}
    assert "run_not_found" in _error(server, "verify_hypothesis", args)
    many = [ZSCORE] * (settings.mcp.max_claims + 1)
    args = {"run_id": diagnosed["run_id"], "service": "cart", "fault_class": "cpu", "predicates": many}
    assert "invalid_input" in _error(server, "verify_hypothesis", args)


def test_get_receipt_and_replay(setup: tuple[MCPServer, JobRunner, Path], diagnosed: dict[str, Any]) -> None:
    server = setup[0]
    rid = diagnosed["run_id"]
    got = _ok(server, "get_receipt", {"run_id": rid})
    assert (
        got["receipt"] == json.loads(Path(diagnosed["receipt_path"]).read_bytes()) and got["replay"] is None
    )
    replayed = _ok(server, "get_receipt", {"run_id": rid, "replay": True})
    assert replayed["replay"] == {"exit_code": 0, "meaning": "ok"}
    assert "run_not_found" in _error(server, "get_receipt", {"run_id": "0123456789abcdef"})
    assert "validation" in _error(server, "get_receipt", {"run_id": "../receipt"}).lower()


def test_a_derived_run_has_a_receipt_but_is_not_replayed(
    setup: tuple[MCPServer, JobRunner, Path], diagnosed: dict[str, Any]
) -> None:
    server = setup[0]
    args = {"run_id": diagnosed["run_id"], "service": "cart", "fault_class": "cpu", "predicates": [ZSCORE]}
    derived = _ok(server, "verify_hypothesis", args)["run_id"]
    assert _ok(server, "get_receipt", {"run_id": derived})["receipt"]
    assert "replay_unsupported" in _error(server, "get_receipt", {"run_id": derived, "replay": True})


class _FakeGateway:
    """`LiveGateway` that answers with a run already on disk, after `polls` running answers."""

    def __init__(self, run_id: str, final: str = "done", polls: int = 2) -> None:
        self.run_id, self.final, self.polls = run_id, final, polls
        self.asked: list[int] = []

    def diagnose(self, before_min: int) -> str:
        self.asked.append(before_min)
        return self.run_id

    def state(self, run_id: str) -> tuple[str, str | None]:
        self.polls -= 1
        if self.polls > 0:
            return "running", None
        return self.final, None if self.final == "done" else "the adapter failed"


def _live_server(
    setup: tuple[MCPServer, JobRunner, Path], settings: GatewaySettings, gateway: Any
) -> MCPServer:
    _, runner, root = setup
    fast = replace(settings, mcp=replace(settings.mcp, poll_s=0.01))
    return create_server(McpTools(fast, root, runner, gateway))


def test_live_diagnose_asks_the_gateway_and_reads_the_run(
    setup: tuple[MCPServer, JobRunner, Path], settings: GatewaySettings, diagnosed: dict[str, Any]
) -> None:
    gateway = _FakeGateway(diagnosed["run_id"])
    got = _ok(_live_server(setup, settings, gateway), "diagnose", {"window_min": 7})
    assert gateway.asked == [7] and got == diagnosed
    failed = _FakeGateway(diagnosed["run_id"], final="failed")
    assert "run_failed" in _error(_live_server(setup, settings, failed), "diagnose", {"window_min": 7})
    too_long = {"window_min": settings.live.buffer_minutes + 1}
    assert "invalid_input" in _error(_live_server(setup, settings, gateway), "diagnose", too_long)


def test_live_diagnose_passes_the_gateway_refusal_on(
    setup: tuple[MCPServer, JobRunner, Path], settings: GatewaySettings
) -> None:
    class Refusing(_FakeGateway):
        def diagnose(self, before_min: int) -> str:
            raise LiveError("buffer_empty", "no live data in the last 7 min")

    assert "buffer_empty" in _error(
        _live_server(setup, settings, Refusing("0" * 16)), "diagnose", {"window_min": 7}
    )


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[urllib.request.Request]]:
    requests: list[urllib.request.Request] = []

    def fake(request: urllib.request.Request, timeout: float) -> _Response:
        requests.append(request)
        if request.full_url.endswith("/live/diagnose"):
            return _Response(json.dumps({"run_id": "0123456789abcdef", "state": "queued"}).encode())
        if request.full_url.endswith("/runs/fedcba9876543210"):
            body = json.dumps({"error": {"code": "run_not_found", "message": "no run"}}).encode()
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), stdio.BytesIO(body))
        return _Response(json.dumps({"run_id": "0123456789abcdef", "state": "done", "error": None}).encode())

    monkeypatch.setattr(live_client.OPENER, "open", fake)  # the client's own opener, no urlopen
    yield requests


def test_gateway_client_calls_the_live_routes(sent: list[urllib.request.Request]) -> None:
    gateway = GatewayLive("http://127.0.0.1:8000/", token="t0ken", timeout_s=30.0)
    assert gateway.diagnose(5) == "0123456789abcdef"
    assert gateway.state("0123456789abcdef") == ("done", None)
    post, get = sent
    assert post.full_url == "http://127.0.0.1:8000/api/v1/live/diagnose" and post.get_method() == "POST"
    assert json.loads(cast(bytes, post.data)) == {"before_min": 5}
    assert get.full_url == "http://127.0.0.1:8000/api/v1/runs/0123456789abcdef"
    assert post.get_header("Authorization") == "Bearer t0ken"  # a header, never the URL
    assert "t0ken" not in post.full_url
    with pytest.raises(LiveError) as refused:
        gateway.state("fedcba9876543210")
    assert refused.value.code == "run_not_found"
    with pytest.raises(LiveError):
        gateway.state("../../x")  # never put into a URL


def test_gateway_client_reports_an_unreachable_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: urllib.request.Request, timeout: float) -> _Response:
        raise urllib.error.URLError(ConnectionRefusedError(10061, "refused"))

    monkeypatch.setattr(live_client.OPENER, "open", refuse)
    with pytest.raises(LiveError) as err:
        GatewayLive("http://127.0.0.1:8000", timeout_s=30.0).diagnose(5)
    assert err.value.code == "gateway_unreachable"


def test_gateway_client_never_uses_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTP(S)_PROXY must not carry the bearer token off the machine (06 §3.6)."""
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")

    def proxied(opener: urllib.request.OpenerDirector) -> list[object]:
        handlers = cast(list[object], getattr(opener, "handlers", []))
        return [
            h for h in handlers if isinstance(h, urllib.request.ProxyHandler) and getattr(h, "proxies", {})
        ]

    assert proxied(urllib.request.build_opener())  # a default opener would follow the variables
    assert not proxied(live_client.OPENER)  # the client's has no proxy at all
    seen: list[float] = []

    def fake(request: urllib.request.Request, timeout: float) -> _Response:
        seen.append(timeout)
        return _Response(json.dumps({"run_id": "0123456789abcdef", "state": "queued"}).encode())

    monkeypatch.setattr(live_client.OPENER, "open", fake)
    GatewayLive("http://127.0.0.1:8000", timeout_s=7.5).diagnose(5)
    assert seen == [7.5]  # mcp.gateway_timeout_s, not a constant in code


def test_mcp_http_guard_accepts_only_loopback_names(settings: GatewaySettings) -> None:
    """The streamable HTTP transport has no token: a forwarded name stays the API's (06 §4)."""
    forwarded = replace(settings, allowed_hosts=(*settings.allowed_hosts, "box.tail1234.ts.net"))
    guard = http_security(forwarded, 8001)
    assert guard.allowed_hosts == ["127.0.0.1:8001", "localhost:8001", "[::1]:8001"]
    assert all("ts.net" not in o for o in guard.allowed_origins)


def _body() -> dict[str, Any]:
    import yaml

    return yaml.safe_load((CONFIG / "gateway.yaml").read_bytes())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("transport", "sse"),
        ("http_host", "0.0.0.0"),  # the HTTP transport has no auth: loopback only
        ("http_port", 0),
        ("gateway_url", "http://192.168.1.5:8000"),
        ("gateway_url", "http://127.0.0.1:8000/api?x=1"),
        ("gateway_url", "file:///etc/passwd"),
        ("diagnose_timeout_s", 0),
        ("max_claims", 0),
        ("poll_s", 0),
        ("gateway_timeout_s", 0),
    ],
)
def test_mcp_settings_are_checked(key: str, value: object) -> None:
    body = _body()
    body["mcp"][key] = value
    with pytest.raises(ConfigError):
        settings_from(body)


def test_mcp_settings_defaults(settings: GatewaySettings) -> None:
    mcp = settings.mcp
    assert (mcp.transport, mcp.diagnose_timeout_s, mcp.http_host, mcp.gateway_url) == (
        "stdio", 600.0, "127.0.0.1", "http://127.0.0.1:8000",
    )  # fmt: skip


def test_stdio_entry_point_speaks_only_the_protocol_on_stdout() -> None:
    """`python -m veyltrace_gateway.mcp` over stdio: tools list and a refused call, no stray output."""
    params = StdioServerParameters(
        command=sys.executable, args=["-X", "utf8", "-m", "veyltrace_gateway.mcp"], cwd=str(repo_root())
    )

    async def go() -> tuple[list[str], Any]:
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            return names, await client.call_tool("get_receipt", {"run_id": "0123456789abcdef"})

    names, refused = asyncio.run(go())
    assert names == ["diagnose", "get_receipt", "verify_hypothesis"]
    assert refused.is_error and "run_not_found" in " ".join(getattr(c, "text", "") for c in refused.content)


@pytest.mark.parametrize("ends", ["returns", "raises"])
def test_the_entry_point_kills_a_running_worker_when_the_server_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: GatewaySettings, ends: str
) -> None:
    """#685: `main` closes its job runner however the server stops (the stdio client hung up, or the
    transport failed), so a run in progress is killed and ends failed as cancelled; no analysis
    worker outlives the MCP server."""
    marks = tmp_path / "marks"
    marks.mkdir()
    started: list[subprocess.Popen[bytes]] = []
    popen = subprocess.Popen

    def spy(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        proc = cast("subprocess.Popen[bytes]", popen(*args, **kwargs))  # Popen is the spy now
        started.append(proc)
        return proc

    runners: list[JobRunner] = []
    running: list[Job] = []

    class Recording(JobRunner):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            runners.append(self)

    class Server:
        """The MCP server's `run`: a client's diagnose starts a run, then the server stops."""

        def run(self, transport: str, **kwargs: Any) -> None:
            (runner,) = runners
            job = runner.submit("synth", CASE, "off", "0123456789abcdef")
            deadline = time.monotonic() + WAIT_S
            while not job.events and time.monotonic() < deadline:
                time.sleep(0.05)
            assert job.state == "running", job.error
            running.append(job)
            if ends == "raises":
                raise RuntimeError("transport failed")

    monkeypatch.setattr(subprocess, "Popen", spy)  # the module jobs.py calls it through
    monkeypatch.setattr(jobs, "worker_command", lambda: [sys.executable, "-c", HANG, str(marks)])
    monkeypatch.setattr(entry, "configure_logging", lambda **kwargs: None)  # keep pytest's logging
    monkeypatch.setattr(entry, "load_settings", lambda: settings)
    monkeypatch.setattr(entry, "runs_root", lambda: tmp_path / "runs")
    monkeypatch.setattr(entry, "JobRunner", Recording)
    monkeypatch.setattr(entry, "create_server", lambda tools: Server())
    if ends == "returns":
        assert entry.main([]) == 0
    else:
        with pytest.raises(RuntimeError, match="transport failed"):
            entry.main([])
    (job,) = running
    assert job.finished.is_set() and (job.state, job.error) == ("failed", CANCELLED)
    assert len(started) == 1 and started[0].poll() is not None  # killed when main ended
    assert [p.name for p in marks.iterdir()] == [CASE]
