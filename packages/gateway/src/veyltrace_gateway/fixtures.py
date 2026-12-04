"""`python -m veyltrace_gateway --fixtures`: the gateway over captured responses (06 §5.5; C-19).

Why: a demo or the console's browser smoke test needs a gateway that answers the console's routes
the same way every time, with no dataset, no run and no model. This app serves the responses in
`console/src/fixtures/` (`api.fixtures_dir`), which were captured from a real gateway and which
the console's unit tests already use, so the browser sees exactly what the tests see.

What it serves, read-only and from memory: health, datasets, the case page and run list of each
dataset with a `cases-<dataset>.json` / `runs-<dataset>.json`, a case manifest per folder with a
`case.json`, and per run folder (one `status.json` each) the run status, every artifact file the
folder holds (`ARTIFACTS`: verdict, card, alert, graph, onsets, changes, receipt, run manifest,
config lock, proposals, agent trace and a recorded `GET /replay`), the series it holds
(`series-<service>-<signal>.json`) and `evidence` (paged and filtered like the real route) with
single atoms, and `GET /search` over those cases and runs (no file times). `POST /runs` answers
200 with a fixture run of that dataset, case and AI mode, and 409 `fixtures_read_only` otherwise.
A run artifact the folder lacks is 404 `artifact_missing`; `POST /replay` and the live routes do
not exist here. No job runner, no OTLP receiver, no writes anywhere.

Every file is checked at start-up against the generated contract models and the API envelopes,
so a fixture that drifted from the contracts stops start-up (exit 4) instead of reaching the
console. The same guards as the real app apply (`add_guards`): Host allowlist, CORS, token.
"""

# No `from __future__ import annotations`: FastAPI resolves the `limit` annotation, which uses the
# settings, at route creation (a string annotation could not see the closure).
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Final, cast

from fastapi import APIRouter, FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError

from veyltrace_contracts.models import (
    Alert,
    Card,
    CaseManifest,
    ChangesRow,
    ConfigLock,
    EvidenceRow,
    Onsets,
    Proposals,
    Receipt,
    RunManifest,
    SignalCubeSeriesRow,
    Verdict,
)
from veyltrace_core.config import load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import is_atom_id, is_run_id
from veyltrace_core.pipeline import code_commit
from veyltrace_gateway import __version__
from veyltrace_gateway.api_models import (
    AgentTrace,
    CasePage,
    DatasetSummary,
    EvidencePage,
    GraphView,
    Health,
    ReplayReport,
    RunRequest,
    RunStatus,
    SearchCase,
    SearchResults,
    SearchRun,
)
from veyltrace_gateway.app import (
    API_PREFIX,
    ERRORS,
    HEALTH_PATH,
    LLM_SECTION,
    add_guards,
    build_health,
    memory_security,
)
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.guard import Security
from veyltrace_gateway.search import search
from veyltrace_gateway.settings import GatewaySettings

__all__ = ["FixtureStore", "create_fixture_app", "load_fixtures"]

#: Run artifacts a fixture folder may hold: file stem (= route segment) -> the body's type, the
#: contract model or API envelope the real route answers with (06 §3.2).
ARTIFACTS: Final[Mapping[str, Any]] = {
    "agent-trace": AgentTrace,
    "alert": Alert,
    "card": Card,
    "changes": list[ChangesRow],
    "config-lock": ConfigLock,
    "graph": GraphView,
    "onsets": Onsets,
    "proposals": Proposals,
    "receipt": Receipt,
    "replay": ReplayReport,
    "run-manifest": RunManifest,
    "verdict": Verdict,
}
_SERIES: Final = list[SignalCubeSeriesRow]
_SERIES_PREFIX: Final = "series-"
CASE: Final = "case.json"
STATUS: Final = "status.json"
EVIDENCE: Final = "evidence.json"
DATASETS: Final = "datasets.json"
_CASES: Final = "cases-{}.json"
_RUNS: Final = "runs-{}.json"


@dataclass
class FixtureRun:
    status: RunStatus
    artifacts: dict[str, Any] = field(default_factory=lambda: {})  # route segment -> JSON body
    series: dict[tuple[str, str], Any] = field(default_factory=lambda: {})  # (service, signal) -> body
    evidence: list[EvidenceRow] | None = None
    case: CaseManifest | None = None


@dataclass
class FixtureStore:
    """Every response the fixture app serves, validated."""

    datasets: list[DatasetSummary]
    cases: dict[str, CasePage]
    runs: dict[str, list[RunStatus]]
    by_id: dict[str, FixtureRun]


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ConfigError(f"fixture {path}: {exc}") from exc


def _valid(model: Any, value: Any, path: Path) -> Any:
    """`value` checked against `model` (a contract model, API envelope or `list[...]` of one)."""
    try:
        return TypeAdapter(model).validate_python(value)
    except ValidationError as exc:
        name = model.__name__ if isinstance(model, type) else str(model)
        raise ConfigError(f"fixture {path} is not a {name}: {exc}") from exc


def _run(folder: Path) -> FixtureRun:
    run = FixtureRun(_valid(RunStatus, _json(folder / STATUS), folder / STATUS))
    for stem, model in sorted(ARTIFACTS.items()):
        path = folder / f"{stem}.json"
        if path.is_file():
            body = _json(path)
            _valid(model, body, path)
            run.artifacts[stem] = body
    for path in sorted(folder.glob(f"{_SERIES_PREFIX}*.json")):
        rows = _valid(_SERIES, body := _json(path), path)
        keys = {(r.service, r.signal) for r in rows}
        if len(keys) != 1:
            raise ConfigError(f"fixture {path} must hold one service's one signal, got {sorted(keys)}")
        run.series[keys.pop()] = body
    if (folder / CASE).is_file():
        run.case = _valid(CaseManifest, _json(folder / CASE), folder / CASE)
    if (folder / EVIDENCE).is_file():
        page = _valid(EvidencePage, _json(folder / EVIDENCE), folder / EVIDENCE)
        run.evidence = page.items
    return run


def load_fixtures(directory: Path) -> FixtureStore:
    """Read and check every fixture under `directory`; a missing or invalid file is a ConfigError."""
    if not (directory / DATASETS).is_file():
        raise ConfigError(f"--fixtures: no {DATASETS} in {directory} (gateway.api.fixtures_dir)")
    raw = _json(directory / DATASETS)
    if not isinstance(raw, list):
        raise ConfigError(f"fixture {directory / DATASETS} must be a list")
    datasets = [_valid(DatasetSummary, d, directory / DATASETS) for d in cast(list[Any], raw)]
    cases: dict[str, CasePage] = {}
    runs: dict[str, list[RunStatus]] = {}
    for summary in datasets:
        page, listed = directory / _CASES.format(summary.dataset), directory / _RUNS.format(summary.dataset)
        if page.is_file():
            cases[summary.dataset] = _valid(CasePage, _json(page), page)
        if listed.is_file():
            body = _json(listed)
            if not isinstance(body, list):
                raise ConfigError(f"fixture {listed} must be a list")
            runs[summary.dataset] = [_valid(RunStatus, r, listed) for r in cast(list[Any], body)]
    by_id: dict[str, FixtureRun] = {}
    for folder in sorted(p for p in directory.iterdir() if (p / STATUS).is_file()):
        run = _run(folder)
        if run.status.run_id in by_id:
            raise ConfigError(f"fixture run {run.status.run_id} appears twice ({folder})")
        by_id[run.status.run_id] = run
    return FixtureStore(datasets, cases, runs, by_id)


def _found(store: FixtureStore, run_id: str) -> FixtureRun:
    run = store.by_id.get(run_id) if is_run_id(run_id) else None
    if run is None:
        raise ApiError(404, "run_not_found", f"no fixture run {run_id!r}")
    return run


def fixture_router(settings: GatewaySettings, store: FixtureStore) -> APIRouter:
    router = APIRouter()

    @router.get("/datasets", response_model=list[DatasetSummary])
    def get_datasets() -> list[DatasetSummary]:
        return store.datasets

    @router.get("/cases", response_model=CasePage)
    def get_cases(
        dataset: str,
        limit: Annotated[int, Query(ge=1, le=settings.page_limit_max)] = settings.page_limit_max,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> CasePage:
        page = store.cases.get(dataset)
        if page is None:
            raise ApiError(404, "dataset_not_found", f"no fixture cases for dataset {dataset!r}")
        items = page.items[offset : offset + limit]
        return CasePage(items=items, total=len(page.items), limit=limit, offset=offset)

    @router.get("/cases/{dataset}/{case_id}", response_model=CaseManifest)
    def get_case(dataset: str, case_id: str) -> CaseManifest:
        for run in store.by_id.values():
            if run.case is not None and (run.case.dataset, run.case.case_id) == (dataset, case_id):
                return run.case
        raise ApiError(404, "case_not_found", f"no fixture case {dataset}/{case_id}")

    @router.get("/runs", response_model=list[RunStatus])
    def list_runs(dataset: str | None = None, case_id: str | None = None) -> list[RunStatus]:
        if dataset is not None and dataset not in store.runs:
            raise ApiError(404, "dataset_not_found", f"no fixture runs for dataset {dataset!r}")
        listed = store.runs[dataset] if dataset is not None else [r for rs in store.runs.values() for r in rs]
        return sorted((r for r in listed if case_id in (None, r.case_id)), key=lambda r: r.run_id)

    @router.post("/runs", response_model=RunStatus)
    def post_run(request: RunRequest) -> RunStatus:
        for run in store.by_id.values():
            s = run.status
            if (s.dataset, s.case_id, s.ai_mode) == (request.dataset, request.case_id, request.ai_mode):
                return s
        raise ApiError(409, "fixtures_read_only", "the fixture gateway serves captured runs only")

    @router.get("/runs/{run_id}", response_model=RunStatus)
    def get_run(run_id: str) -> RunStatus:
        return _found(store, run_id).status

    @router.get("/search", response_model=SearchResults)
    def get_search(
        q: Annotated[str, Query(min_length=1)],
        limit: Annotated[int, Query(ge=1, le=settings.page_limit_max)] = settings.search_limit,
    ) -> SearchResults:
        cases, runs = _searchable(store)
        return search(q, limit, cases, runs)

    @router.get("/runs/{run_id}/evidence", response_model=EvidencePage)
    def get_evidence(
        run_id: str,
        candidate: str | None = None,
        kind: str | None = None,
        origin: str | None = None,
        limit: Annotated[int, Query(ge=1, le=settings.page_limit_max)] = settings.evidence_limit,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> EvidencePage:
        rows = [
            r
            for r in _evidence(_found(store, run_id))
            if candidate in (None, r.candidate) and kind in (None, r.kind) and origin in (None, r.origin)
        ]
        return EvidencePage(items=rows[offset : offset + limit], total=len(rows), limit=limit, offset=offset)

    @router.get("/runs/{run_id}/evidence/{atom_id}", response_model=EvidenceRow)
    def get_atom(run_id: str, atom_id: str) -> EvidenceRow:
        rows = _evidence(_found(store, run_id))
        found = next((r for r in rows if r.atom_id == atom_id), None) if is_atom_id(atom_id) else None
        if found is None:
            raise ApiError(404, "atom_not_found", f"this fixture run has no atom {atom_id!r}")
        return found

    @router.get("/runs/{run_id}/series")
    def get_series(run_id: str, service: str | None = None, signal: str | None = None) -> JSONResponse:
        run = _found(store, run_id)
        rows = [
            row
            for (svc, sig), body in sorted(run.series.items())
            if service in (None, svc) and signal in (None, sig)
            for row in cast(list[Any], body)
        ]
        if not rows and not run.series:
            raise ApiError(404, "artifact_missing", "this fixture run has no series")
        return JSONResponse(rows)

    @router.get("/runs/{run_id}/{artifact}")
    def get_artifact(run_id: str, artifact: str) -> JSONResponse:
        body = _found(store, run_id).artifacts.get(artifact)
        if body is None:
            raise ApiError(404, "artifact_missing", f"this fixture run has no {artifact!r}")
        return JSONResponse(body)

    return router


def _search_run(status: RunStatus, run: FixtureRun | None) -> SearchRun:
    """A fixture run as search shows it: verdict values from its `verdict.json`, no file time."""
    verdict = cast(dict[str, Any], run.artifacts.get("verdict", {})) if run is not None else {}
    root = cast(dict[str, Any] | None, verdict.get("root"))
    return SearchRun(
        run_id=status.run_id, dataset=status.dataset, case_id=status.case_id, ai_mode=status.ai_mode,
        state=status.state, status=verdict.get("status"), root_service=root["service"] if root else None,
        finished_at=None,
    )  # fmt: skip


def _searchable(store: FixtureStore) -> tuple[list[SearchCase], list[SearchRun]]:
    cases = [
        SearchCase(case_id=c.case_id, dataset=c.dataset, system=c.system, runs=len(c.runs), index=index)
        for page in store.cases.values()
        for index, c in enumerate(page.items)
    ]
    statuses = {r.run_id: r for listed in store.runs.values() for r in listed}
    statuses |= {run_id: run.status for run_id, run in store.by_id.items()}
    runs = [_search_run(s, store.by_id.get(run_id)) for run_id, s in sorted(statuses.items())]
    return cases, runs


def _evidence(run: FixtureRun) -> list[EvidenceRow]:
    if run.evidence is None:
        raise ApiError(404, "artifact_missing", "this fixture run has no evidence")
    return run.evidence


def create_fixture_app(
    settings: GatewaySettings,
    fixtures: Path,
    *,
    config_dir: Path | None = None,
    token_sha256: str | None = None,
    security: Security | None = None,
) -> FastAPI:
    """The fixture gateway over `fixtures` (load_fixtures). Health reports `reachable` null and
    live off: nothing here talks to a model or receives telemetry."""
    store = load_fixtures(fixtures)
    llm = load_section_file(LLM_SECTION, config_dir=config_dir)
    health = build_health(settings, llm, code_commit()[0])
    health = health.model_copy(update={"live": health.live.model_copy(update={"enabled": False})})

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            guards.devices.flush(force=True)  # last-seen times since the last interval (#685)

    app = FastAPI(
        title="Veyltrace gateway (fixtures)",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    guards = security if security is not None else memory_security(settings, token_sha256)
    add_guards(app, settings, guards, config_dir)

    @app.get(HEALTH_PATH, response_model=Health)
    def get_health() -> Health:
        return health

    app.include_router(fixture_router(settings, store), prefix=API_PREFIX, responses=ERRORS)
    return app
