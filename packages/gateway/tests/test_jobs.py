"""The job runner and `POST /runs` (06 §2, §3.2, §9): idempotent by run id, one worker, events."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from veyltrace_core import plugins
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import case_id
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root
from veyltrace_gateway import jobs
from veyltrace_gateway.api_models import ReplayCardDiff
from veyltrace_gateway.app import create_app
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.settings import settings_from

CONFIG = repo_root() / "config"
CASE = case_id("synth-01")
WAIT_S = 300  # a synth run takes seconds; the bound only stops a hung test


def _call(app: Any, method: str, url: str, body: object | None = None) -> tuple[int, bytes]:
    path, _, query = url.partition("?")
    raw = b"" if body is None else json.dumps(body).encode()
    headers = [(b"content-type", b"application/json")] if body is not None else []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []

    requests = [{"type": "http.request", "body": raw, "more_body": False}]

    async def receive() -> dict[str, Any]:
        if requests:
            return requests.pop()
        await asyncio.sleep(WAIT_S)  # the client stays connected; a streaming response must not spin
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m for m in sent if m["type"] == "http.response.start")["status"]
    return status, b"".join(m.get("body", b"") for m in sent[1:])


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Any, JobRunner, Path]:
    root = tmp_path / "runs"
    runner = JobRunner(root, commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    return create_app(config_dir=CONFIG, runs=root, jobs=runner), runner, root


def test_post_runs_queues_once_and_the_planned_id_is_the_run_dir(setup: tuple[Any, JobRunner, Path]) -> None:
    app, runner, root = setup
    request = {"dataset": "synth", "case_id": CASE, "ai_mode": "off"}
    status, body = _call(app, "POST", "/api/v1/runs", request)
    first = json.loads(body)
    assert status == 202 and first["state"] in ("queued", "running")
    job = runner.get(first["run_id"])
    assert job is not None and job.finished.wait(WAIT_S) and job.state == "done", job and job.error
    (run_dir,) = root.glob(f"synth/{CASE}/*")
    assert run_dir.name == first["run_id"]  # 02 §4.1: the id is known before the run
    status, body = _call(app, "POST", "/api/v1/runs", request)
    assert status == 200 and json.loads(body)["state"] == "done"  # idempotent: no second run
    assert json.loads(_call(app, "GET", f"/api/v1/runs/{first['run_id']}")[1])["state"] == "done"
    stream = _call(app, "GET", f"/api/v1/runs/{first['run_id']}/events")[1].decode()
    kinds = [line.removeprefix("event: ") for line in stream.splitlines() if line.startswith("event: ")]
    assert kinds[0] == "started" and kinds[-1] == "done" and "finished" in kinds


def test_replay_without_a_recording_is_409(setup: tuple[Any, JobRunner, Path]) -> None:
    app, _, _ = setup
    status, body = _call(
        app, "POST", "/api/v1/runs", {"dataset": "synth", "case_id": CASE, "ai_mode": "replay"}
    )
    assert (status, json.loads(body)["error"]["code"]) == (409, "no_cassette")


@pytest.mark.parametrize(
    ("request_body", "status", "code"),
    [
        ({"dataset": "nope", "case_id": CASE, "ai_mode": "off"}, 404, "dataset_not_found"),
        ({"dataset": "synth", "case_id": "../x", "ai_mode": "off"}, 404, "case_not_found"),
        ({"dataset": "synth", "case_id": CASE, "ai_mode": "on"}, 422, "invalid_request"),
        ({"dataset": "synth", "case_id": CASE}, 422, "invalid_request"),
    ],
)
def test_bad_run_requests(
    setup: tuple[Any, JobRunner, Path], request_body: dict[str, str], status: int, code: str
) -> None:
    got, body = _call(setup[0], "POST", "/api/v1/runs", request_body)
    assert (got, json.loads(body)["error"]["code"]) == (status, code)
    assert setup[1].jobs() == []


def test_a_failing_run_is_reported_and_can_be_queued_again(
    setup: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, runner, _ = setup

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(jobs, "run_case", broken)
    request = {"dataset": "synth", "case_id": CASE, "ai_mode": "off"}
    rid = json.loads(_call(app, "POST", "/api/v1/runs", request)[1])["run_id"]
    job = runner.get(rid)
    assert job is not None and job.finished.wait(WAIT_S)
    status = json.loads(_call(app, "GET", f"/api/v1/runs/{rid}")[1])
    assert (status["state"], status["error"]) == ("failed", "RuntimeError: disk full")
    assert [s["state"] for s in json.loads(_call(app, "GET", "/api/v1/runs")[1])] == ["failed"]
    stream = _call(app, "GET", f"/api/v1/runs/{rid}/events")[1].decode()
    assert stream.splitlines()[0] == "event: failed"
    assert runner.submit("synth", CASE, "off", rid) is not job  # a failed job may be queued again
    status, body = _call(app, "GET", "/api/v1/runs/0123456789abcdef/events")
    assert (status, json.loads(body)["error"]["code"]) == (404, "run_not_found")


def test_a_repeated_post_while_running_returns_the_same_job(
    setup: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """06 §3.2: a repeated request gets the same job (#281 review). The run directory exists from
    the run's first step, long before its receipt, so it must not be taken for a finished run."""
    app, runner, root = setup
    started, release = threading.Event(), threading.Event()
    request = {"dataset": "synth", "case_id": CASE, "ai_mode": "off"}
    rid = runner.plan_run_id(CASE, "off", "synth")

    def slow(dataset: str, case_id: str, *args: object, **kwargs: object) -> None:
        (root / dataset / case_id / rid).mkdir(parents=True)  # what run_case writes first
        started.set()
        release.wait(WAIT_S)
        raise RuntimeError("stopped by the test")

    monkeypatch.setattr(jobs, "run_case", slow)
    status, body = _call(app, "POST", "/api/v1/runs", request)
    assert (status, json.loads(body)["run_id"]) == (202, rid) and started.wait(WAIT_S)
    try:
        status, body = _call(app, "POST", "/api/v1/runs", request)
        assert (status, json.loads(body)["run_id"], json.loads(body)["state"]) == (202, rid, "running")
        assert json.loads(_call(app, "GET", f"/api/v1/runs/{rid}")[1])["state"] == "running"
        assert len(runner.jobs()) == 1  # no second job was queued
    finally:
        release.set()
    job = runner.get(rid)
    assert job is not None and job.finished.wait(WAIT_S)


def test_a_run_dir_without_a_receipt_is_not_a_finished_run(setup: tuple[Any, JobRunner, Path]) -> None:
    """A crashed run, or one another process is still writing, leaves `<run_id>/` without
    `receipt.json`: no route may report it as done or serve its files (06 §3.1)."""
    app, _, root = setup
    rid = "0123456789abcdef"
    (root / "synth" / CASE / rid).mkdir(parents=True)
    for url in (f"/api/v1/runs/{rid}", f"/api/v1/runs/{rid}/verdict", f"/api/v1/runs/{rid}/events"):
        status, body = _call(app, "GET", url)
        assert (status, json.loads(body)["error"]["code"]) == (404, "run_not_found"), url
    assert json.loads(_call(app, "GET", "/api/v1/runs")[1]) == []


def test_a_run_that_lost_its_receipt_is_run_again_over_its_directory(
    setup: tuple[Any, JobRunner, Path],
) -> None:
    app, runner, root = setup
    request = {"dataset": "synth", "case_id": CASE, "ai_mode": "off"}
    rid = json.loads(_call(app, "POST", "/api/v1/runs", request)[1])["run_id"]
    first = runner.get(rid)
    assert first is not None and first.finished.wait(WAIT_S) and first.state == "done"
    receipt = root / "synth" / CASE / rid / "receipt.json"
    expected = receipt.read_bytes()
    receipt.unlink()  # a done job whose run has since lost its receipt
    status, body = _call(app, "POST", "/api/v1/runs", request)
    assert status == 202 and json.loads(body)["run_id"] == rid
    second = runner.get(rid)
    assert second is not None and second is not first
    assert second.finished.wait(WAIT_S) and second.state == "done", second.error
    assert receipt.read_bytes() == expected  # same inputs, same receipt


@pytest.mark.parametrize(
    ("dotted", "value"), [("jobs.workers", 2), ("api.events_poll_s", 0), ("api.events_poll_s", 60)]
)
def test_job_settings_are_checked(dotted: str, value: object) -> None:
    from veyltrace_core.config import load_section_file

    body = json.loads(json.dumps(load_section_file("gateway", config_dir=CONFIG), default=dict))
    section, key = dotted.split(".")
    body[section][key] = value
    with pytest.raises(ConfigError):
        settings_from(body)


def _card(summary: str, title: str = "T") -> dict[str, object]:
    return {"title": title, "summary": [{"text": summary, "cites": []}], "card_hash": f"{summary}{title}"}


def test_replay_runs_the_causivra_command_on_the_receipt(
    setup: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _, root = setup
    rid = "0123456789abcdef"
    run_dir = root / "synth" / CASE / rid
    run_dir.mkdir(parents=True)
    status, body = _call(app, "POST", f"/api/v1/runs/{rid}/replay")
    assert (status, json.loads(body)["error"]["code"]) == (404, "run_not_found")  # no receipt yet
    (run_dir / "receipt.json").write_text("{}\n", encoding="utf-8")  # finished: only the file counts
    (run_dir / "card.json").write_bytes(json.dumps(_card("recorded")).encode())
    assert _call(app, "GET", f"/api/v1/runs/{rid}/replay")[0] == 404  # nothing requested yet
    monkeypatch.setattr(plugins, "names", lambda group: ())
    status, body = _call(app, "POST", f"/api/v1/runs/{rid}/replay")
    assert (status, json.loads(body)["error"]["code"]) == (503, "replay_unavailable")
    seen: list[list[str]] = []
    hashes = {k: {"expected": "a", "actual": "a"} for k in ("verdict_hash", "agent_trace_head")}
    written = {
        "exit_code": 6, "checks": [{"id": "R8", "ok": False, "detail": "card_hash reproduced"}],
        "env_drift": [], "first_divergence": None, "card_hash": {"expected": "a", "actual": "b"}, **hashes,
    }  # fmt: skip

    def fake_replay(argv: list[str]) -> int:  # Causivra's main: receipt --report FILE --keep DIR
        seen.append(argv)
        assert argv[1::2] == ["--report", "--keep"]
        Path(argv[2]).write_bytes(json.dumps(written).encode())
        Path(argv[4]).mkdir()
        (Path(argv[4]) / "card.json").write_bytes(json.dumps(_card("replayed")).encode())
        return 6  # only the card narrative differs (10 §3.9)

    monkeypatch.setattr(plugins, "names", lambda group: ("replay",))
    monkeypatch.setattr(plugins, "load_one", lambda group, name: fake_replay)
    status, body = _call(app, "POST", f"/api/v1/runs/{rid}/replay")
    assert status == 202 and json.loads(body)["state"] in ("queued", "running", "done")
    job = setup[1].replay(rid)
    assert job is not None and job.finished.wait(WAIT_S)
    report = json.loads(_call(app, "GET", f"/api/v1/runs/{rid}/replay")[1])
    assert report == {
        "run_id": rid,
        "state": "done",
        "exit_code": 6,
        "meaning": "narrative_mismatch",
        "error": None,
        "checks": written["checks"],
        "env_drift": [],
        "first_divergence": None,
        "verdict_hash": hashes["verdict_hash"],
        "card_hash": {"expected": "a", "actual": "b"},
        "agent_trace_head": hashes["agent_trace_head"],
        "card_diff": {"narrative": ["summary"], "deterministic": []},
    }
    (receipt,) = {a[0] for a in seen}
    assert receipt == str(root / "synth" / CASE / rid / "receipt.json")
    assert not Path(seen[0][2]).parent.exists()  # the report and the kept re-run are deleted
    assert _call(app, "POST", "/api/v1/runs/fedcba9876543210/replay")[0] == 404


def test_a_replay_without_a_readable_report_still_reports_its_exit_code(
    setup: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, runner, root = setup
    rid = "0123456789abcdef"
    (root / "synth" / CASE / rid).mkdir(parents=True)
    (root / "synth" / CASE / rid / "receipt.json").write_text("{}\n", encoding="utf-8")

    def broken_report(argv: list[str]) -> int:
        Path(argv[2]).write_bytes(b'{"checks": "no"}')
        return 1

    monkeypatch.setattr(plugins, "names", lambda group: ("replay",))
    monkeypatch.setattr(plugins, "load_one", lambda group, name: broken_report)
    _call(app, "POST", f"/api/v1/runs/{rid}/replay")
    job = runner.replay(rid)
    assert job is not None and job.finished.wait(WAIT_S)
    report = json.loads(_call(app, "GET", f"/api/v1/runs/{rid}/replay")[1])
    assert (report["exit_code"], report["meaning"], report["checks"], report["card_diff"]) == (
        1,
        "error",
        [],
        None,
    )
    assert report["error"] is not None and report["error"].startswith("unreadable replay report")


def test_card_diff_splits_narrative_from_deterministic_fields(tmp_path: Path) -> None:
    recorded, replayed = tmp_path / "a.json", tmp_path / "b.json"
    recorded.write_bytes(json.dumps(_card("x")).encode())
    replayed.write_bytes(json.dumps({**_card("y", title="U"), "narrator": {"path": "template"}}).encode())
    assert jobs.card_diff(recorded, replayed) == ReplayCardDiff(
        narrative=["narrator", "summary"], deterministic=["title"]
    )
    assert jobs.card_diff(recorded, recorded) is None  # same card_hash
    assert jobs.card_diff(recorded, tmp_path / "missing.json") is None
    with pytest.raises(ValueError, match="not a replay report"):
        jobs.report_detail({"checks": []})


def test_a_real_replay_of_a_finished_run_reports_every_check(setup: tuple[Any, JobRunner, Path]) -> None:
    """End to end with Causivra's replay command (10 §3.9): a fresh AI-off synth run replays to 0."""
    app, runner, _ = setup
    rid = json.loads(
        _call(app, "POST", "/api/v1/runs", {"dataset": "synth", "case_id": CASE, "ai_mode": "off"})[1]
    )["run_id"]
    job = runner.get(rid)
    assert job is not None and job.finished.wait(WAIT_S) and job.state == "done", job and job.error
    assert _call(app, "POST", f"/api/v1/runs/{rid}/replay")[0] == 202
    replay = runner.replay(rid)
    assert replay is not None and replay.finished.wait(WAIT_S)
    report = json.loads(_call(app, "GET", f"/api/v1/runs/{rid}/replay")[1])
    assert (report["exit_code"], report["meaning"], report["error"]) == (0, "ok", None), report
    assert [c["id"] for c in report["checks"]][:2] == ["R1", "R2"] and all(c["ok"] for c in report["checks"])
    assert report["first_divergence"] is None and report["card_diff"] is None
    card = report["card_hash"]
    assert card["expected"] == card["actual"] and card["expected"] is not None


@pytest.mark.parametrize(
    "written",
    [
        '{"checks": [{"id": "R1", "ok": tr',  # truncated
        "[1, 2]",  # not an object
        json.dumps({"checks": [{"id": "R1"}], "env_drift": "x", "first_divergence": 3}),  # bad fields
    ],
)
def test_a_malformed_replay_report_still_finishes_the_job(
    setup: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    """A report Causivra could not finish never strands the job in "running" (#679 s7 review)."""
    app, runner, root = setup
    rid = "0123456789abcded"
    run_dir = root / "synth" / CASE / rid
    run_dir.mkdir(parents=True)
    (run_dir / "receipt.json").write_text("{}\n", encoding="utf-8")

    def broken_replay(argv: list[str]) -> int:
        Path(argv[argv.index("--report") + 1]).write_text(written, encoding="utf-8")
        return 2

    monkeypatch.setattr(plugins, "names", lambda group: ("replay",))
    monkeypatch.setattr(plugins, "load_one", lambda group, name: broken_replay)
    assert _call(app, "POST", f"/api/v1/runs/{rid}/replay")[0] == 202
    job = runner.replay(rid)
    assert job is not None and job.finished.wait(WAIT_S)
    status, body = _call(app, "GET", f"/api/v1/runs/{rid}/replay")
    report = json.loads(body)
    assert (status, report["state"], report["exit_code"], report["meaning"]) == (
        200,
        "done",
        2,
        "hash_mismatch",
    )
    assert (report["checks"], report["env_drift"], report["first_divergence"]) == ([], [], None)
    assert report["error"] is not None and report["error"].startswith("unreadable replay report")
