"""The job runner and `POST /runs` (06 §2, §3.2, §9): idempotent by run id, one worker, events.

Jobs run in child processes (`ChildWorker`, the default; #685). Tests that patch `run_case` or the
replay entry point use `InlineWorker`, the same requests in this process (`inline` fixture). The
child-process tests are at the end: byte-identical outputs, a crashed worker, stray output, a
worker that does not exit after its result, cancel at shutdown, a submit that races the shutdown
and a worker whose gateway goes away.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from veyltrace_core import plugins
from veyltrace_core.config import ResolvedConfig
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import case_id
from veyltrace_core.log import NAMESPACE
from veyltrace_core.steps import STEPS
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root
from veyltrace_gateway import jobs, worker
from veyltrace_gateway.api_models import ReplayCardDiff
from veyltrace_gateway.app import create_app
from veyltrace_gateway.jobs import (
    CANCELLED,
    ChildWorker,
    Job,
    JobRunner,
    ReplayJob,
    WorkerStopped,
    worker_command,
)
from veyltrace_gateway.settings import settings_from
from veyltrace_gateway.testing import InlineWorker

CONFIG = repo_root() / "config"
CASE = case_id("synth-01")
WAIT_S = 300  # a synth run takes seconds; the bound only stops a hung test
GIT_WAIT_S = 120  # the git regression: a hang must fail, not hold the suite for WAIT_S
#: The shutdown race: how long `close` may try to overtake a held put, and how long its job may take
#: to end once released (a regression fails after RACE_END_S, not WAIT_S).
RACE_S = 0.5
RACE_END_S = 30
#: EXIT_GRACE_S in the lingering-worker test: long enough for the child to start, short for the suite.
LINGER_GRACE_S = 1.0
FIRST = STEPS[0].name
_PROGRESS = f"json.dumps({{'kind': 'progress', 'step': 0, 'step_name': {FIRST!r}, 'event': 'started'}})"
#: A fake worker: reads the request, prints a stray line, one progress message, then a failure.
STRAY = (
    "import json, sys\n"
    "sys.stdin.readline()\n"
    "print('not a protocol line', flush=True)\n"
    f"print({_PROGRESS}, flush=True)\n"
    "result = {'kind': 'result', 'ok': False, 'run_id': None, 'error': 'fake failure'}\n"
    "print(json.dumps(result), flush=True)\n"
)
#: A fake worker that never ends: it marks its case as started (a file in argv[1]), then waits.
HANG = (
    "import json, pathlib, sys, time\n"
    "request = json.loads(sys.stdin.readline())\n"
    "pathlib.Path(sys.argv[1], request['case_id']).write_text('started')\n"
    f"print({_PROGRESS}, flush=True)\n"
    "time.sleep(600)\n"
)
#: A fake worker that sends its result and then does not exit (a stuck thread or exit hook).
LINGER = (
    "import json, sys, time\n"
    "sys.stdin.readline()\n"
    "result = {'kind': 'result', 'ok': False, 'run_id': None, 'error': 'fake failure'}\n"
    "print(json.dumps(result), flush=True)\n"
    "time.sleep(600)\n"
)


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
    """The app over a runner with its default worker: every job in a child process."""
    root = tmp_path / "runs"
    runner = JobRunner(root, commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    return create_app(config_dir=CONFIG, runs=root, jobs=runner), runner, root


@pytest.fixture
def inline(tmp_path: Path) -> tuple[Any, JobRunner, Path]:
    """The app over a runner whose jobs run in this process, so patches reach them."""
    root = tmp_path / "runs"
    runner = JobRunner(root, commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG, worker=InlineWorker())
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
    inline: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, runner, _ = inline

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(worker, "run_case", broken)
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
    inline: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """06 §3.2: a repeated request gets the same job (#281 review). The run directory exists from
    the run's first step, long before its receipt, so it must not be taken for a finished run."""
    app, runner, root = inline
    started, release = threading.Event(), threading.Event()
    request = {"dataset": "synth", "case_id": CASE, "ai_mode": "off"}
    rid = runner.plan_run_id(CASE, "off", "synth")

    def slow(dataset: str, case_id: str, *args: object, **kwargs: object) -> None:
        (root / dataset / case_id / rid).mkdir(parents=True)  # what run_case writes first
        started.set()
        release.wait(WAIT_S)
        raise RuntimeError("stopped by the test")

    monkeypatch.setattr(worker, "run_case", slow)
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
    inline: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, runner, root = inline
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
    job = runner.replay(rid)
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
    inline: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, runner, root = inline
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
    inline: tuple[Any, JobRunner, Path], monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    """A report Causivra could not finish never strands the job in "running" (#679 s7 review)."""
    app, runner, root = inline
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


# --- child processes (#685) -------------------------------------------------------------------


def _files(run_dir: Path) -> dict[str, bytes]:
    return {
        p.relative_to(run_dir).as_posix(): p.read_bytes() for p in sorted(run_dir.rglob("*")) if p.is_file()
    }


def test_a_child_run_matches_an_in_process_run_byte_for_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child runs `run_case` itself (a patch here cannot reach it), sends every step event, and
    writes the same bytes as the same run in this process."""
    here = JobRunner(tmp_path / "here", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG, worker=InlineWorker())
    rid = here.plan_run_id(CASE, "off", "synth")
    done = here.submit("synth", CASE, "off", rid)
    assert done.finished.wait(WAIT_S) and done.state == "done", done.error

    def not_here(*args: object, **kwargs: object) -> None:
        raise AssertionError("run_case ran in the gateway process")

    monkeypatch.setattr(worker, "run_case", not_here)
    child = JobRunner(tmp_path / "child", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG)
    assert child.plan_run_id(CASE, "off", "synth") == rid
    job = child.submit("synth", CASE, "off", rid)
    assert job.finished.wait(WAIT_S) and job.state == "done", job.error
    assert [e["event"] for e in job.events] == [e["event"] for e in done.events]
    assert job.events[-1] == {"step": STEPS[-1].index, "step_name": STEPS[-1].name, "event": "done"}
    ours, theirs = (_files(tmp_path / root / "synth" / CASE / rid) for root in ("child", "here"))
    assert sorted(ours) == sorted(theirs) and "receipt.json" in ours
    assert [name for name in ours if ours[name] != theirs[name]] == []


def test_a_worker_that_dies_fails_its_job(tmp_path: Path) -> None:
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG,
        worker=ChildWorker([sys.executable, "-c", "import sys; sys.exit(7)"]),
    )  # fmt: skip
    job = runner.submit("synth", CASE, "off", "0123456789abcdef")
    assert job.finished.wait(WAIT_S) and job.state == "failed"
    assert (job.error or "").startswith("the analysis worker stopped (exit code 7)"), job.error
    assert job.events[-1]["event"] == "failed"


def test_stray_output_is_skipped_and_progress_and_errors_reach_the_job(tmp_path: Path) -> None:
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG,
        worker=ChildWorker([sys.executable, "-c", STRAY]),
    )  # fmt: skip
    job = runner.submit("synth", CASE, "off", "0123456789abcdef")
    assert job.finished.wait(WAIT_S)
    assert (job.state, job.error) == ("failed", "fake failure")
    assert job.events == [
        {"step": 0, "step_name": FIRST, "event": "started"},
        {"step": 0, "step_name": FIRST, "event": "failed"},
    ]


def _spy_popen(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[bytes]]:
    """Every process `ChildWorker` starts from now on, in order."""
    started: list[subprocess.Popen[bytes]] = []
    popen = subprocess.Popen

    def spy(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        proc = cast("subprocess.Popen[bytes]", popen(*args, **kwargs))  # Popen is the spy now
        started.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", spy)  # the module jobs.py calls it through
    return started


def test_a_worker_that_does_not_exit_after_its_result_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A child that sent its result but does not exit is killed after EXIT_GRACE_S with a
    `worker_exit_slow` warning, and its job ends with that result instead of waiting on it."""
    started = _spy_popen(monkeypatch)
    monkeypatch.setattr(jobs, "EXIT_GRACE_S", LINGER_GRACE_S)
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG,
        worker=ChildWorker([sys.executable, "-c", LINGER]),
    )  # fmt: skip
    with caplog.at_level(logging.WARNING, logger=NAMESPACE):
        job = runner.submit("synth", CASE, "off", "0123456789abcdef")
        assert job.finished.wait(WAIT_S)
    assert (job.state, job.error) == ("failed", "fake failure")
    assert len(started) == 1 and started[0].poll() is not None  # killed, not left running
    slow = [r for r in caplog.records if r.getMessage() == "worker_exit_slow"]
    assert len(slow) == 1, [r.getMessage() for r in caplog.records]
    fields = getattr(slow[0], "veyltrace_fields", {})
    assert (fields["pid"], fields["effect"]) == (started[0].pid, "killed")


def test_close_kills_the_running_worker_and_cancels_the_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = _spy_popen(monkeypatch)
    marks = tmp_path / "marks"
    marks.mkdir()
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG,
        worker=ChildWorker([sys.executable, "-c", HANG, str(marks)]),
    )  # fmt: skip
    first = runner.submit("synth", "aaaaaaaaaaaa", "off", "0123456789abcdef")
    queued = runner.submit("synth", "bbbbbbbbbbbb", "off", "fedcba9876543210")
    deadline = time.monotonic() + WAIT_S
    while not first.events and time.monotonic() < deadline:
        time.sleep(0.05)
    assert first.state == "running" and first.events and queued.state == "queued"
    begun = time.monotonic()
    runner.close()
    assert time.monotonic() - begun < jobs.CLOSE_WAIT_S
    for job in (first, queued):
        assert job.finished.is_set() and (job.state, job.error) == ("failed", CANCELLED)
    assert len(started) == 1 and started[0].poll() is not None  # killed, and the queued job never started
    assert sorted(p.name for p in marks.iterdir()) == ["aaaaaaaaaaaa"]
    late = runner.submit("synth", CASE, "off", "00000000000000aa")
    assert late.finished.is_set() and (late.state, late.error) == ("failed", CANCELLED)
    replay = runner.submit_replay("00000000000000aa", tmp_path / "receipt.json")
    assert replay.finished.is_set() and (replay.state, replay.error) == ("failed", CANCELLED)
    runner.close()  # a second close does nothing


class _UntilCancelled:
    """A worker whose request runs until `cancel`, as a child does until `close` kills it."""

    def __init__(self) -> None:
        self.cancelled = threading.Event()

    def run(
        self, request: Mapping[str, Any], progress: Callable[[Mapping[str, Any]], None]
    ) -> Mapping[str, Any]:
        self.cancelled.wait(WAIT_S)
        raise WorkerStopped("stopped by the test")

    def cancel(self) -> None:
        self.cancelled.set()


@pytest.mark.parametrize("kind", ["run", "replay"])
def test_a_submit_that_races_close_still_ends(tmp_path: Path, kind: str) -> None:
    """Regression (#685 review): `submit` and `submit_replay` queued the job after releasing the
    lock, so a `close` in that gap queued its stop first. The worker thread then stopped before the
    job, which stayed `queued` and never released its waiters. Here the job's put is held open
    while `close` runs in another thread: the job must still end `failed` with CANCELLED."""
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG, worker=_UntilCancelled()
    )
    closer = threading.Thread(target=runner.close, name="closer", daemon=True)
    raced: list[bool] = []

    class Racing(queue.Queue[Any]):
        def put(self, item: Any, block: bool = True, timeout: float | None = None) -> None:
            if item is not None and not raced:  # the job, not close's stop
                raced.append(True)
                closer.start()
                closer.join(RACE_S)  # time for close to overtake this put, if the lock allows it
            super().put(item, block, timeout)

    runner._queue = Racing()  # pyright: ignore[reportPrivateUsage] # hold the job's put open
    rid = "0123456789abcdef"
    job: Job | ReplayJob = (
        runner.submit("synth", CASE, "off", rid)
        if kind == "run"
        else runner.submit_replay(rid, tmp_path / "receipt.json")
    )
    assert raced and job.finished.wait(RACE_END_S), job.state
    assert (job.state, job.error) == ("failed", CANCELLED)
    closer.join(RACE_END_S)
    assert not closer.is_alive()
    late = runner.submit("synth", CASE, "off", "fedcba9876543210")  # after close: ends at once
    assert late.finished.is_set() and (late.state, late.error) == ("failed", CANCELLED)


def test_the_app_shutdown_closes_its_job_runner(tmp_path: Path) -> None:
    runner = JobRunner(
        tmp_path / "runs", commit=FIXTURE_CODE_COMMIT, config_dir=CONFIG, worker=InlineWorker()
    )
    app = create_app(config_dir=CONFIG, runs=tmp_path / "runs", jobs=runner)

    async def lifespan() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(lifespan())
    job = runner.submit("synth", CASE, "off", runner.plan_run_id(CASE, "off", "synth"))
    assert job.finished.is_set() and (job.state, job.error) == ("failed", CANCELLED)


def test_the_worker_exits_when_its_gateway_goes(tmp_path: Path) -> None:
    """EOF on the worker's stdin (the gateway closed it, crashed or was killed) ends a run at once."""
    plan = {"runs_root": tmp_path / "runs", "config_dir": CONFIG, "code_commit": FIXTURE_CODE_COMMIT}
    request = {
        "kind": "run", "dataset": "synth", "case_id": CASE, "ai_mode": "off", "overrides": {},
        "plan": worker.encode_plan(plan), "log": None,
    }  # fmt: skip
    proc = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(request).encode() + b"\n")
    proc.stdin.flush()
    first = json.loads(proc.stdout.readline())
    assert (first["kind"], first["step_name"], first["event"]) == ("progress", FIRST, "started")
    proc.stdin.close()
    assert proc.wait(WAIT_S) == worker.EXIT_PARENT_GONE
    proc.stdout.close()
    assert list((tmp_path / "runs").rglob("receipt.json")) == []


def test_the_worker_refuses_a_missing_or_unknown_request() -> None:
    for given in (b"", b"[1, 2]\n"):  # no request: refused before stdin is watched
        done = subprocess.run(worker_command(), input=given, capture_output=True, check=False)
        assert (done.returncode, done.stdout) == (worker.EXIT_BAD_REQUEST, b""), given
    proc = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(b'{"kind": "nope"}\n')  # stdin stays open, as the gateway keeps it
    proc.stdin.flush()
    assert proc.wait(WAIT_S) == worker.EXIT_BAD_REQUEST and proc.stdout.read() == b""
    proc.stdin.close()
    proc.stdout.close()


def test_the_worker_command_is_isolated_and_keeps_utf8_mode() -> None:
    command = worker_command()
    assert command[0] == sys.executable and command[-2:] == ["-m", worker.MODULE] and "-I" in command
    assert ("-X" in command and command[command.index("-X") + 1] == "utf8") == bool(sys.flags.utf8_mode)


def test_plan_fields_cross_the_pipe(setup: tuple[Any, JobRunner, Path]) -> None:
    """Paths, JSON values and a lock-built config come back equal; other values are refused."""
    _, runner, root = setup
    job = runner.submit("synth", CASE, "off", runner.plan_run_id(CASE, "off", "synth"))
    assert job.finished.wait(WAIT_S) and job.state == "done", job.error
    lock = ResolvedConfig.from_lock(root / "synth" / CASE / job.run_id / "config.lock.json")
    plan = {"config": lock, "reuse_dir": root, "run_id": job.run_id, "external_proposals": {"a": [1, 2.5]}}
    assert worker.decode_plan(json.loads(json.dumps(worker.encode_plan(plan)))) == plan
    with pytest.raises(ValueError, match="lock-built"):
        worker.encode_plan({"config": dataclasses.replace(lock, environment={"core.paths": {"runs": "x"}})})
    with pytest.raises(TypeError, match="cannot cross"):
        worker.encode_plan({"when": object()})
    with pytest.raises(ValueError, match="unknown tag"):
        worker.decode_plan({"x": {"pickle": "..."}})
    with pytest.raises(ValueError, match="unknown worker request kind"):
        worker.handle({"kind": "nope"}, lambda message: None)


def test_a_run_that_asks_git_for_its_code_commit_finishes(tmp_path: Path) -> None:
    """Regression (#685, Windows): without a fixed commit, as in the gateway, `run_case` starts git.
    The worker waits for its gateway on the stdin pipe, and a git that inherited that pipe hung at
    start-up; the worker now gives its subprocesses the null device as stdin."""
    runner = JobRunner(tmp_path / "runs", config_dir=CONFIG)  # no commit: core asks git, as in the gateway
    job = runner.submit("synth", CASE, "off", runner.plan_run_id(CASE, "off", "synth"))
    assert job.finished.wait(GIT_WAIT_S) and job.state == "done", job.error
