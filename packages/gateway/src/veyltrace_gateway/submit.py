"""`POST /runs` and the run event stream (06 §3.2). The run id is known first (02 §4.1): a queued or
running job is 202 (the same job for a repeated request), a finished run 200; replay without a
finished record run's cassette is 409. "Finished" means the run has its receipt (`finished_run`)."""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Final, cast

from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from veyltrace_core import plugins
from veyltrace_core.config import data_root
from veyltrace_core.errors import ReplayExit
from veyltrace_core.ids import is_case_id, is_run_id
from veyltrace_core.pipeline import CASSETTE_DIR, is_finished, run_dir_for
from veyltrace_gateway.api_models import ReplayCheck, ReplayReport, RunRequest
from veyltrace_gateway.cases import check_dataset
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.jobs import Job, JobRunner, ReplayJob
from veyltrace_gateway.runs import finished_run, finished_status, job_status
from veyltrace_gateway.settings import GatewaySettings

__all__ = ["submit_router"]

_FINAL: Final = frozenset({"done", "failed"})
#: The replay entry point Causivra registers (`veyltrace.commands:replay`, as core's CLI uses).
REPLAY_COMMAND: Final = "replay"


def _report(job: ReplayJob) -> ReplayReport:
    known = {int(e): e.name.lower() for e in ReplayExit}
    meaning = known.get(job.exit_code) if job.exit_code is not None else None
    report = job.report
    return ReplayReport(
        run_id=job.run_id,
        state=job.state,
        exit_code=job.exit_code,
        meaning=meaning,
        error=job.error,
        checks=_checks(report.get("checks")),
        env_drift=[str(d) for d in drift] if isinstance(drift := report.get("env_drift"), list) else [],
        first_divergence=first if isinstance(first := report.get("first_divergence"), str) else None,
    )


def _checks(raw: object) -> list[ReplayCheck]:
    """The report's checks that have the `ReplayCheck` shape; a malformed entry is dropped rather
    than turning `GET /replay` into a 500 (the exit code still says whether the replay passed)."""
    checks: list[ReplayCheck] = []
    for entry in cast(list[object], raw) if isinstance(raw, list) else []:
        try:
            checks.append(ReplayCheck.model_validate(entry))
        except ValidationError:
            continue
    return checks


def _sse(event: str, data: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, sort_keys=True)}\n\n".encode()


def submit_router(settings: GatewaySettings, runs_root: Path, runner: JobRunner) -> APIRouter:
    router = APIRouter()

    @router.post("/runs", status_code=202, responses={200: {"description": "the run already exists"}})
    def post_run(request: RunRequest) -> JSONResponse:
        check_dataset(request.dataset, runs_root, data_root())
        if not is_case_id(request.case_id):
            raise ApiError(404, "case_not_found", f"{request.case_id!r} is not a case id")
        rid = runner.plan_run_id(request.case_id, request.ai_mode, request.dataset)
        pending = runner.get(rid)
        if pending is not None and pending.state in ("queued", "running"):
            return JSONResponse(job_status(pending).model_dump(mode="json"), status_code=202)
        found = finished_run(runs_root, rid)
        if found is not None:
            return JSONResponse(finished_status(found).model_dump(mode="json"), status_code=200)
        if request.ai_mode == "replay":
            record = runner.plan_run_id(request.case_id, "record", request.dataset)
            record_dir = run_dir_for(runs_root, request.dataset, request.case_id, record)
            if not (is_finished(record_dir) and (record_dir / CASSETTE_DIR).is_dir()):
                raise ApiError(409, "no_cassette", "replay needs a finished record run of this case")
        job = runner.submit(request.dataset, request.case_id, request.ai_mode, rid)
        return JSONResponse(job_status(job).model_dump(mode="json"), status_code=202)

    @router.post("/runs/{run_id}/replay", status_code=202, response_model=ReplayReport)
    def post_replay(run_id: str) -> ReplayReport:
        found = finished_run(runs_root, run_id)  # a replay needs the receipt it replays
        if found is None:
            raise ApiError(404, "run_not_found", f"no finished run {run_id!r}")
        if REPLAY_COMMAND not in plugins.names(plugins.COMMANDS):
            raise ApiError(503, "replay_unavailable", "Causivra's replay command is not installed yet")
        command = cast(Callable[[list[str]], int], plugins.load_one(plugins.COMMANDS, REPLAY_COMMAND))
        return _report(runner.submit_replay(run_id, found / "receipt.json", command))

    @router.get("/runs/{run_id}/replay", response_model=ReplayReport)
    def get_replay(run_id: str) -> ReplayReport:
        job = runner.replay(run_id) if is_run_id(run_id) else None
        if job is None:
            raise ApiError(404, "replay_not_found", f"no replay of {run_id!r} was requested")
        return _report(job)

    @router.get("/runs/{run_id}/events", response_class=StreamingResponse)
    async def run_events(run_id: str) -> StreamingResponse:
        job = runner.get(run_id) if is_run_id(run_id) else None
        if job is None and finished_run(runs_root, run_id) is None:
            raise ApiError(404, "run_not_found", f"no run {run_id!r}")
        return StreamingResponse(_events(job, settings.events_poll_s), media_type="text/event-stream")

    return router


async def _events(job: Job | None, poll_s: float) -> AsyncIterator[bytes]:
    """Step events as they happen, then done or failed; a finished run on disk is just `done`."""
    if job is None:
        yield _sse("done", {})
        return
    sent = 0
    while True:
        new, final = job.events[sent:], job.state in _FINAL
        for event in new:
            yield _sse(str(event["event"]), event)
        sent += len(new)
        if final and sent == len(job.events):
            return
        await asyncio.sleep(poll_s)
