"""`POST /runs` and the run event stream (06 §3.2). The run id is known first (02 §4.1): a queued or
running job is 202 (the same job for a repeated request), a finished run 200; replay without a
finished record run's cassette is 409. "Finished" means the run has its receipt (`finished_run`)."""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from veyltrace_core import plugins
from veyltrace_core.config import data_root
from veyltrace_core.errors import ReplayExit
from veyltrace_core.ids import is_case_id, is_run_id
from veyltrace_core.pipeline import CASSETTE_DIR, is_finished, run_dir_for
from veyltrace_gateway.api_models import ReplayReport, RunRequest, RunStatus
from veyltrace_gateway.cases import check_dataset
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.jobs import REPLAY_COMMAND, Job, JobRunner, ReplayJob
from veyltrace_gateway.runs import finished_run, finished_status, job_status
from veyltrace_gateway.settings import GatewaySettings

__all__ = ["REPLAY_COMMAND", "submit_router"]

_FINAL: Final = frozenset({"done", "failed"})
#: Both answers of `POST /runs` carry a `run_status`, so OpenAPI (and the generated `paths` map)
#: types the 200 like the 202 (C-17).
_RUN_RESPONSES: Final[dict[int | str, dict[str, object]]] = {
    200: {"model": RunStatus, "description": "the run already exists"},
    202: {"model": RunStatus, "description": "queued, or already queued or running"},
}
_EVENT_STREAM: Final[dict[int | str, dict[str, object]]] = {
    200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}, "description": "step events"}
}
_NO_DETAIL: Final[dict[str, object]] = {
    "checks": [], "env_drift": [], "first_divergence": None,
    "verdict_hash": None, "card_hash": None, "agent_trace_head": None, "card_diff": None,
}  # fmt: skip


def _report(job: ReplayJob) -> ReplayReport:
    known = {int(e): e.name.lower() for e in ReplayExit}
    meaning = known.get(job.exit_code) if job.exit_code is not None else None
    base = {"run_id": job.run_id, "state": job.state, "exit_code": job.exit_code, "meaning": meaning}
    return ReplayReport.model_validate({**base, "error": job.error, **_NO_DETAIL, **job.detail})


def _sse(event: str, data: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, sort_keys=True)}\n\n".encode()


def submit_router(settings: GatewaySettings, runs_root: Path, runner: JobRunner) -> APIRouter:
    router = APIRouter()

    @router.post("/runs", status_code=202, response_model=RunStatus, responses=_RUN_RESPONSES)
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
        if REPLAY_COMMAND not in plugins.names(plugins.COMMANDS):  # the worker loads it by name
            raise ApiError(503, "replay_unavailable", "Causivra's replay command is not installed yet")
        return _report(runner.submit_replay(run_id, found / "receipt.json", REPLAY_COMMAND))

    @router.get("/runs/{run_id}/replay", response_model=ReplayReport)
    def get_replay(run_id: str) -> ReplayReport:
        job = runner.replay(run_id) if is_run_id(run_id) else None
        if job is None:
            raise ApiError(404, "replay_not_found", f"no replay of {run_id!r} was requested")
        return _report(job)

    @router.get("/runs/{run_id}/events", response_class=StreamingResponse, responses=_EVENT_STREAM)
    async def run_events(run_id: str, request: Request) -> StreamingResponse:
        job = runner.get(run_id) if is_run_id(run_id) else None
        if job is None and finished_run(runs_root, run_id) is None:
            raise ApiError(404, "run_not_found", f"no run {run_id!r}")
        stream = _events(job, settings.events_poll_s, request.is_disconnected)
        return StreamingResponse(stream, media_type="text/event-stream")

    return router


async def _events(
    job: Job | None, poll_s: float, disconnected: Callable[[], Awaitable[bool]]
) -> AsyncIterator[bytes]:
    """Step events as they happen, then done or failed; a finished run on disk is just `done`. It
    stops when the client goes, which includes a revoked device (`auth._revocable` reports its
    disconnect), so a revoked phone does not keep receiving a long run's events (#685 review)."""
    if job is None:
        yield _sse("done", {})
        return
    sent = 0
    while not await disconnected():
        new, final = job.events[sent:], job.state in _FINAL
        for event in new:
            yield _sse(str(event["event"]), event)
        sent += len(new)
        if final and sent == len(job.events):
            return
        await asyncio.sleep(poll_s)
