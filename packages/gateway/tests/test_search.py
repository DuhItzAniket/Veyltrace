"""`GET /search` (06 §3.2; #685): words, ranking and order, the limit, verdict values read from the
run's own verdict, jobs not yet finished, bad queries and the token. Requests go through ASGI
in-process, on one AI-off synth-01 run made per module with `run_case`."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI

from veyltrace_core.config import DATA_ENV
from veyltrace_core.ids import case_id
from veyltrace_core.pipeline import run_case
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, SYNTH_CASES, repo_root
from veyltrace_gateway.api_models import SearchCase, SearchRun
from veyltrace_gateway.app import API_PREFIX, ERRORS, create_app
from veyltrace_gateway.auth import token_sha256
from veyltrace_gateway.errors import add_error_handlers
from veyltrace_gateway.jobs import Job, JobRunner
from veyltrace_gateway.search import search, search_router
from veyltrace_gateway.settings import GatewaySettings, load_settings

CONFIG = repo_root() / "config"
RUN_CASE = case_id("synth-01")
TOKEN = "correct-horse-battery-staple-0123456789abcd"
UTC_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("gw-search") / "runs"
    run_case("synth", RUN_CASE, "off", {}, runs_root=root, code_commit=FIXTURE_CODE_COMMIT)
    return root


@pytest.fixture(scope="module")
def run_dir(runs: Path) -> Path:
    (found,) = runs.glob("synth/*/*")
    return found


@pytest.fixture(autouse=True)
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(DATA_ENV, str(tmp_path / "data"))  # an empty data root: synth only
    return tmp_path / "data"


def _settings(**changes: Any) -> GatewaySettings:
    return dataclasses.replace(load_settings(CONFIG), **{"health_probe": False, **changes})


def _get(app: Any, url: str, headers: list[tuple[bytes, bytes]] | None = None) -> tuple[int, Any]:
    path, _, query = url.partition("?")
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "root_path": "", "headers": headers or [], "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 18720),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m for m in sent if m["type"] == "http.response.start")["status"]
    return status, json.loads(b"".join(m.get("body", b"") for m in sent[1:]))


def _app(runs: Path) -> Any:
    return create_app(_settings(), config_dir=CONFIG, runs=runs)


# --- matching, ranking and order (the pure function) ---------------------------------------------


def _case(cid: str, dataset: str, system: Any = "ob") -> SearchCase:
    return SearchCase(case_id=cid, dataset=dataset, system=system, runs=0, index=0)


def _run(rid: str, **fields: Any) -> SearchRun:
    base: dict[str, Any] = {
        "run_id": rid, "dataset": "synth", "case_id": "0123456789ab", "ai_mode": "off", "state": "done",
        "status": "CONFIRMED", "root_service": "payment", "finished_at": None,
    }  # fmt: skip
    return SearchRun.model_validate(base | fields)


CASES = [
    _case("0123456789ab", "synth"),
    _case("ab0123456789", "re2-ob"),
    _case("ffffffffffff", "synth", system=None),
]
RUNS = [
    _run("aaaaaaaaaaaaaaaa"),
    _run("bbbbbbbbbbbbbbbb", ai_mode="record", state="queued", status=None, root_service=None),
    _run("cccccccccccccccc", status="INCONCLUSIVE", root_service="frontend"),
]


def test_a_better_match_ranks_first_then_dataset_and_id() -> None:
    found = search("AB", 10, CASES, [])
    # A prefix ("ab0123…") before a match inside ("…89ab"); a case with neither is left out.
    assert [c.case_id for c in found.cases] == ["ab0123456789", "0123456789ab"]
    assert (found.cases_total, found.runs_total, found.query, found.limit) == (2, 0, "AB", 10)
    # Equal matches (system "ob" in both) are ordered by dataset, then id.
    assert [c.dataset for c in search("ob", 10, CASES, []).cases] == ["re2-ob", "synth"]


def test_every_word_must_match_some_field() -> None:
    assert [c.case_id for c in search("ob synth", 10, CASES, []).cases] == ["0123456789ab"]
    assert [r.run_id for r in search("confirmed payment", 10, [], RUNS).runs] == ["aaaaaaaaaaaaaaaa"]
    assert [r.run_id for r in search("ai record", 10, [], RUNS).runs] == ["bbbbbbbbbbbbbbbb"]
    assert [r.run_id for r in search("inconclusive front", 10, [], RUNS).runs] == ["cccccccccccccccc"]
    assert search("payment nowhere", 10, CASES, RUNS).runs == []


def test_the_limit_cuts_each_group_and_the_totals_count_all() -> None:
    found = search("synth", 1, CASES, RUNS)
    assert len(found.cases) == 1 and found.cases_total == 2
    assert [r.run_id for r in found.runs] == ["aaaaaaaaaaaaaaaa"] and found.runs_total == 3


def test_a_query_of_spaces_finds_nothing() -> None:
    found = search("   ", 10, CASES, RUNS)
    assert (found.cases, found.runs, found.cases_total, found.runs_total) == ([], [], 0, 0)


# --- the route over a real run -------------------------------------------------------------------


def test_finds_a_run_by_its_id_with_its_own_verdict_values(runs: Path, run_dir: Path) -> None:
    verdict = json.loads((run_dir / "verdict.json").read_text(encoding="utf-8"))
    status, body = _get(_app(runs), f"/api/v1/search?q={run_dir.name[:8]}")
    assert status == 200
    (found,) = body["runs"]
    assert found == {
        "run_id": run_dir.name, "dataset": "synth", "case_id": RUN_CASE, "ai_mode": "off", "state": "done",
        "status": verdict["status"],
        "root_service": verdict["root"]["service"] if verdict["root"] is not None else None,
        "finished_at": found["finished_at"],
    }  # fmt: skip
    assert UTC_TIME.match(found["finished_at"])
    # The verdict's status word finds it too, in any case.
    words = _get(_app(runs), f"/api/v1/search?q={verdict['status'].lower()}")[1]
    assert run_dir.name in [r["run_id"] for r in words["runs"]]


def test_finds_a_case_with_its_system_and_run_count(runs: Path, run_dir: Path) -> None:
    manifest = json.loads((run_dir / "case_manifest.json").read_text(encoding="utf-8"))
    body = _get(_app(runs), f"/api/v1/search?q={RUN_CASE}")[1]
    index = sorted(case_id(n) for n in SYNTH_CASES).index(RUN_CASE)
    assert body["cases"][0] == {
        "case_id": RUN_CASE, "dataset": "synth", "system": manifest["system"], "runs": 1, "index": index,
    }  # fmt: skip
    assert [r["run_id"] for r in body["runs"]] == [run_dir.name]


def test_every_case_of_a_dataset_in_id_order_with_the_limit(runs: Path) -> None:
    app = _app(runs)
    status, body = _get(app, "/api/v1/search?q=synth&limit=2")
    assert status == 200 and body["limit"] == 2
    assert [c["case_id"] for c in body["cases"]] == sorted(case_id(n) for n in SYNTH_CASES)[:2]
    assert body["cases_total"] == len(SYNTH_CASES) and body["runs_total"] == 1
    assert _get(app, "/api/v1/search?q=synth&limit=2")[1] == body  # the same answer every time
    default = _get(app, "/api/v1/search?q=synth")[1]
    assert default["limit"] == load_settings(CONFIG).search_limit  # config/gateway.yaml api.search_limit


@pytest.mark.parametrize(
    "query",
    [
        "", "q=", "q=synth&limit=0", f"q=synth&limit={load_settings(CONFIG).page_limit_max + 1}",
        "q=" + "a" * 201,  # longer than SEARCH_QUERY_MAX (#685 review)
    ],
)  # fmt: skip
def test_a_missing_query_or_a_bad_limit_is_422(runs: Path, query: str) -> None:
    status, body = _get(_app(runs), f"/api/v1/search?{query}")
    assert status == 422 and body["error"]["code"]


class _Jobs:
    """The one method search asks a job runner for."""

    def __init__(self, jobs: list[Job]) -> None:
        self._jobs = jobs

    def jobs(self) -> list[Job]:
        return self._jobs


def test_queued_running_and_failed_jobs_are_found_without_verdict_values(runs: Path, run_dir: Path) -> None:
    jobs = [
        Job(run_id="0123456789abcdef", dataset="synth", case_id=RUN_CASE, ai_mode="record", state="queued"),
        Job(run_id=run_dir.name, dataset="synth", case_id=RUN_CASE, ai_mode="off", state="done"),
    ]
    app = FastAPI()
    add_error_handlers(app)
    app.include_router(
        search_router(_settings(), runs, cast(JobRunner, _Jobs(jobs))), prefix=API_PREFIX, responses=ERRORS
    )
    body = _get(app, f"/api/v1/search?q={RUN_CASE}")[1]
    # One entry per run: the done job is its run folder. Equal matches are ordered by run id.
    assert [(r["run_id"], r["state"]) for r in body["runs"]] == sorted(
        [("0123456789abcdef", "queued"), (run_dir.name, "done")]
    )
    (queued,) = [r for r in body["runs"] if r["state"] == "queued"]
    assert queued == {
        "run_id": "0123456789abcdef", "dataset": "synth", "case_id": RUN_CASE, "ai_mode": "record",
        "state": "queued", "status": None, "root_service": None, "finished_at": None,
    }  # fmt: skip
    assert [r["run_id"] for r in _get(app, "/api/v1/search?q=queued")[1]["runs"]] == ["0123456789abcdef"]


def test_search_needs_the_token_when_auth_is_on(runs: Path) -> None:
    app = create_app(
        _settings(auth_required=True), config_dir=CONFIG, runs=runs, token_sha256=token_sha256(TOKEN)
    )
    assert _get(app, "/api/v1/search?q=synth")[0] == 401
    status, body = _get(app, "/api/v1/search?q=synth", [(b"authorization", f"Bearer {TOKEN}".encode())])
    assert status == 200 and body["cases_total"] == len(SYNTH_CASES)
