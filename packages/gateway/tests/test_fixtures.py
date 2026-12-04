"""`--fixtures` (06 §5.5; C-19): the read-only gateway over the console's captured responses."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from veyltrace_core.errors import ConfigError
from veyltrace_core.testing import repo_root
from veyltrace_gateway import __main__ as cli
from veyltrace_gateway.fixtures import create_fixture_app, load_fixtures
from veyltrace_gateway.settings import load_settings

CONFIG = repo_root() / "config"
FIXTURES = repo_root() / "console" / "src" / "fixtures"
CONFIRMED, NO_FAULT = "30900e236dd01848", "6b03f0a625e826b4"  # console/src/fixtures/README.md


def _call(app: Any, method: str, url: str, body: object | None = None) -> tuple[int, Any]:
    path, _, query = url.partition("?")
    raw = b"" if body is None else json.dumps(body).encode()
    headers = [(b"content-type", b"application/json")] if body is not None else []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m for m in sent if m["type"] == "http.response.start")["status"]
    return status, json.loads(b"".join(m.get("body", b"") for m in sent[1:]))


@pytest.fixture(scope="module")
def app() -> Any:
    return create_fixture_app(load_settings(CONFIG), FIXTURES, config_dir=CONFIG)


def _file(*parts: str) -> Any:
    return json.loads(FIXTURES.joinpath(*parts).read_bytes())


def test_every_console_fixture_matches_the_contracts() -> None:
    store = load_fixtures(FIXTURES)  # validates every file against the generated models
    assert {CONFIRMED, NO_FAULT} <= set(store.by_id)
    assert store.by_id[CONFIRMED].evidence and store.by_id[NO_FAULT].evidence is None


def test_case_list_and_run_routes_serve_the_captured_bodies(app: Any) -> None:
    assert _call(app, "GET", "/api/v1/datasets") == (200, _file("datasets.json"))
    assert _call(app, "GET", "/api/v1/cases?dataset=synth&limit=50") == (200, _file("cases-synth.json"))
    status, page = _call(app, "GET", "/api/v1/cases?dataset=synth&limit=2&offset=1")
    assert status == 200 and page["items"] == _file("cases-synth.json")["items"][1:3]
    assert (page["total"], page["limit"], page["offset"]) == (5, 2, 1)
    assert _call(app, "GET", "/api/v1/runs?dataset=synth") == (200, _file("runs-synth.json"))
    status, runs = _call(app, "GET", "/api/v1/runs?case_id=067c1ba0c360")
    assert status == 200 and [r["run_id"] for r in runs] == [CONFIRMED]
    for name in ("verdict", "card", "alert"):
        assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/{name}") == (
            200,
            _file("synth-confirmed", f"{name}.json"),
        )
    assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}") == (200, _file("synth-confirmed", "status.json"))


def test_evidence_pages_filter_and_single_atoms(app: Any) -> None:
    rows = _file("synth-confirmed", "evidence.json")["items"]
    status, page = _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/evidence?limit=3&offset=2")
    assert status == 200 and page["items"] == rows[2:5] and page["total"] == len(rows)
    candidate = rows[0]["candidate"]
    status, page = _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/evidence?candidate={candidate}&limit=1000")
    assert status == 200 and page["items"] == [r for r in rows if r["candidate"] == candidate]
    assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/evidence/{rows[0]['atom_id']}") == (200, rows[0])
    assert (
        _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/evidence/E0000000000")[1]["error"]["code"]
        == "atom_not_found"
    )
    assert _call(app, "GET", f"/api/v1/runs/{NO_FAULT}/evidence")[1]["error"]["code"] == "artifact_missing"


def test_search_finds_the_captured_cases_and_runs(app: Any) -> None:
    verdict = _file("synth-confirmed", "verdict.json")
    status, body = _call(app, "GET", "/api/v1/search?q=confirmed+payment")
    assert status == 200 and [r["run_id"] for r in body["runs"]] == [CONFIRMED]
    (run,) = body["runs"]
    assert (run["status"], run["root_service"], run["finished_at"]) == (
        verdict["status"],
        verdict["root"]["service"],
        None,
    )
    cases = _call(app, "GET", "/api/v1/search?q=synth&limit=2")[1]
    assert [c["case_id"] for c in cases["cases"]] == ["067c1ba0c360", "0ad66f75c9ac"]
    assert cases["cases_total"] == len(_file("cases-synth.json")["items"])


def test_it_is_read_only_and_refuses_what_it_does_not_hold(app: Any) -> None:
    request = {"dataset": "synth", "case_id": "067c1ba0c360", "ai_mode": "off"}
    assert _call(app, "POST", "/api/v1/runs", request) == (200, _file("synth-confirmed", "status.json"))
    status, body = _call(app, "POST", "/api/v1/runs", {**request, "ai_mode": "record"})
    assert (status, body["error"]["code"]) == (409, "fixtures_read_only")
    assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/slate")[1]["error"]["code"] == "artifact_missing"
    assert _call(app, "GET", "/api/v1/runs/../verdict")[0] == 404
    assert _call(app, "GET", "/api/v1/runs/0123456789abcdef")[1]["error"]["code"] == "run_not_found"
    assert _call(app, "GET", "/api/v1/cases?dataset=nope")[1]["error"]["code"] == "dataset_not_found"
    assert _call(app, "GET", "/api/v1/live/status")[1]["error"]["code"] == "not_found"
    assert _call(app, "POST", f"/api/v1/runs/{CONFIRMED}/replay")[0] in (404, 405)
    status, health = _call(app, "GET", "/api/v1/health")
    assert status == 200 and health["ai"]["reachable"] is None and health["live"]["enabled"] is False


def test_a_drifted_fixture_stops_start_up(tmp_path: Path) -> None:
    copy = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, copy)
    verdict = copy / "synth-no-fault" / "verdict.json"
    verdict.write_bytes(json.dumps({**json.loads(verdict.read_bytes()), "invented": 1}).encode())
    with pytest.raises(ConfigError, match="not a Verdict"):
        load_fixtures(copy)
    with pytest.raises(ConfigError, match=r"no datasets.json"):
        load_fixtures(tmp_path)


def test_the_cli_flag_defaults_to_the_configured_directory() -> None:
    assert cli._parse(["--fixtures"]).fixtures == cli.FIXTURES_DEFAULT  # pyright: ignore[reportPrivateUsage]
    assert cli._parse(["--fixtures", "x"]).fixtures == "x"  # pyright: ignore[reportPrivateUsage]
    assert cli._parse([]).fixtures is None  # pyright: ignore[reportPrivateUsage]
    assert load_settings(CONFIG).fixtures_dir == "console/src/fixtures"


def test_the_run_view_artifacts_are_served_as_captured(app: Any) -> None:
    """Every artifact the console's run view reads (sections a-i) answers from its fixture file."""
    for name in ("graph", "onsets", "changes", "receipt", "run-manifest", "config-lock"):
        assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/{name}") == (
            200,
            _file("synth-confirmed", f"{name}.json"),
        )
    ai = _file("synth-ai-record", "status.json")["run_id"]
    for name in ("proposals", "agent-trace", "replay"):
        assert _call(app, "GET", f"/api/v1/runs/{ai}/{name}") == (
            200,
            _file("synth-ai-record", f"{name}.json"),
        )
    series = _file("synth-confirmed", "series-frontend-latency_p99.json")
    assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/series?service=frontend&signal=latency_p99") == (
        200,
        series,
    )
    assert _call(app, "GET", f"/api/v1/runs/{CONFIRMED}/series?service=nope")[1] == []
    assert _call(app, "GET", f"/api/v1/runs/{NO_FAULT}/series")[1]["error"]["code"] == "artifact_missing"
    assert _call(app, "GET", "/api/v1/cases/synth/067c1ba0c360") == (
        200,
        _file("synth-confirmed", "case.json"),
    )
    assert _call(app, "GET", "/api/v1/cases/synth/000000000000")[1]["error"]["code"] == "case_not_found"
