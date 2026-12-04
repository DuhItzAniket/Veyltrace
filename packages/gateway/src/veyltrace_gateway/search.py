"""`GET /search` (06 §3.2; #685): find cases and runs across every dataset in one request.

Why a gateway route: the console could only search by asking for every dataset's case pages, every
dataset's run list and one verdict per finished run, which is many requests on a laptop with a few
hundred runs and far more through a phone's link. The gateway holds the same facts on disk.

What it matches: each word of the query, case-insensitively, against a case's id, dataset and
system, and a run's id, case id, dataset, job state, AI mode (also as "ai <mode>"), verdict status
and root service. Every word must match some field. A result ranks by how well its words match
(a field equal to the word, then a field starting with it, then a field containing it), then by
dataset and id, so the order never depends on the file system or the clock.

Read-only, and fast after the first request: a finished run never changes (06 §5.1), so its
verdict values, AI mode, file time and its case's system are read once and kept in memory. The
verdict values are `verdict.json`'s own (status, root service); the gateway decides nothing. A
run whose artifacts do not read (another contract version) is left out with a log line, as `GET
/runs` does.
"""

# No `from __future__ import annotations`: FastAPI resolves the `limit` annotation, which uses the
# settings, at route creation (as in runs.py).
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, cast

from fastapi import APIRouter, Query

from veyltrace_contracts.models import RunManifest, Status, System, Verdict
from veyltrace_core import io
from veyltrace_core.adapters import find_adapter
from veyltrace_core.config import data_root
from veyltrace_core.errors import ArtifactMissing, ContractValidationError
from veyltrace_core.ids import AIMode
from veyltrace_core.log import get_logger
from veyltrace_gateway.api_models import SearchCase, SearchResults, SearchRun
from veyltrace_gateway.cases import case_ids_of, finished_runs_of, known_datasets, newest_manifest
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.settings import GatewaySettings

__all__ = ["RunFacts", "match_rank", "search", "search_router"]

_LOG: Final = get_logger(__name__)
#: How well one word matches one field: equal, a prefix, contained (lower ranks first).
_EQUAL: Final = 0
_PREFIX: Final = 1
_CONTAINS: Final = 2


def match_rank(terms: Sequence[str], fields: Iterable[str | None]) -> int | None:
    """The sum over `terms` (case-folded words) of each one's best match in `fields`, or None
    when some word matches no field."""
    texts = [f.casefold() for f in fields if f]
    total = 0
    for term in terms:
        best: int | None = None
        for text in texts:
            if term not in text:
                continue
            rank = _EQUAL if text == term else _PREFIX if text.startswith(term) else _CONTAINS
            best = rank if best is None else min(best, rank)
        if best is None:
            return None
        total += best
    return total


def _case_fields(c: SearchCase) -> list[str | None]:
    return [c.case_id, c.dataset, c.system]


def _run_fields(r: SearchRun) -> list[str | None]:
    return [r.run_id, r.case_id, r.dataset, r.state, r.ai_mode, f"ai {r.ai_mode}", r.status, r.root_service]


def search(query: str, limit: int, cases: Iterable[SearchCase], runs: Iterable[SearchRun]) -> SearchResults:
    """The best `limit` of `cases` and of `runs` for `query` (module docstring), with the totals.
    A query of only spaces finds nothing."""
    # Each distinct word once: a query of one word repeated is no more work than the word.
    terms = list(dict.fromkeys(query.casefold().split()))
    found_cases: list[tuple[int, str, str, SearchCase]] = []
    found_runs: list[tuple[int, str, str, str, SearchRun]] = []
    if terms:
        for c in cases:
            rank = match_rank(terms, _case_fields(c))
            if rank is not None:
                found_cases.append((rank, c.dataset, c.case_id, c))
        for r in runs:
            rank = match_rank(terms, _run_fields(r))
            if rank is not None:
                found_runs.append((rank, r.dataset, r.case_id, r.run_id, r))
    found_cases.sort(key=lambda item: item[:3])
    found_runs.sort(key=lambda item: item[:4])
    return SearchResults(
        query=query,
        limit=limit,
        cases=[item[-1] for item in found_cases[:limit]],
        runs=[item[-1] for item in found_runs[:limit]],
        cases_total=len(found_cases),
        runs_total=len(found_runs),
    )


@dataclass(frozen=True)
class RunFacts:
    """What search shows of a finished run, from its own artifacts."""

    ai_mode: AIMode
    status: Status
    root_service: str | None
    finished_at: str


def _file_time(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_facts(run_dir: Path) -> RunFacts | None:
    try:
        manifest = cast(RunManifest, io.read("run_manifest", run_dir))
        verdict = cast(Verdict, io.read("verdict", run_dir))
    except (ContractValidationError, ArtifactMissing) as exc:
        _LOG.warning("run_unreadable", run_id=run_dir.name, error=str(exc))
        return None
    return RunFacts(
        ai_mode=manifest.ai.mode,
        status=verdict.status,
        root_service=verdict.root.service if verdict.root is not None else None,
        finished_at=_file_time(io.path_of("receipt", run_dir)),
    )


#: Longest query read, in characters (a priori: a few ids and words; bounds the work per request).
SEARCH_QUERY_MAX: Final = 200


def _mtime_ns(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class _Memory:
    """Facts of finished runs and the system of each case, read once (module docstring). Two
    requests that read the same run at once both store the same value, so no lock is needed."""

    def __init__(self) -> None:
        # Keyed on the receipt's mtime too: a run recorded again (`--force-record`) is read again.
        self._runs: dict[tuple[Path, int | None], RunFacts | None] = {}
        self._systems: dict[Path, System | None] = {}

    def run(self, run_dir: Path) -> RunFacts | None:
        key = (run_dir, _mtime_ns(io.path_of("receipt", run_dir)))
        if key not in self._runs:
            self._runs[key] = _read_facts(run_dir)
        return self._runs[key]

    def system(self, runs: list[Path]) -> System | None:
        """The case's system from its newest readable case manifest; `runs` sorted, not empty."""
        newest = runs[-1]
        if newest not in self._systems:
            manifest = newest_manifest(runs)
            self._systems[newest] = manifest.system if manifest is not None else None
        return self._systems[newest]


def search_router(settings: GatewaySettings, runs_root: Path, runner: JobRunner | None = None) -> APIRouter:
    """`GET /search?q=&limit=` over every known dataset's cases and runs under `runs_root`, plus
    `runner`'s queued, running and failed jobs."""
    router = APIRouter()
    memory = _Memory()

    def everything() -> tuple[list[SearchCase], list[SearchRun]]:
        data = data_root()
        cases: list[SearchCase] = []
        runs: dict[str, SearchRun] = {}
        for dataset in known_datasets(runs_root, data):
            adapter = find_adapter(dataset)
            assert adapter is not None  # known_datasets keeps only names an adapter accepts
            for index, case_id in enumerate(case_ids_of(adapter, dataset, runs_root, data)):
                run_dirs = finished_runs_of(runs_root, dataset, case_id)
                system = memory.system(run_dirs) if run_dirs else None
                cases.append(
                    SearchCase(
                        case_id=case_id, dataset=dataset, system=system, runs=len(run_dirs), index=index
                    )
                )
                for run_dir in run_dirs:
                    facts = memory.run(run_dir)
                    if facts is None:
                        continue
                    runs[run_dir.name] = SearchRun(
                        run_id=run_dir.name, dataset=dataset, case_id=case_id, ai_mode=facts.ai_mode,
                        state="done", status=facts.status, root_service=facts.root_service,
                        finished_at=facts.finished_at,
                    )  # fmt: skip
        for job in runner.jobs() if runner is not None else []:
            if job.state != "done" and job.run_id not in runs:
                runs[job.run_id] = SearchRun(
                    run_id=job.run_id, dataset=job.dataset, case_id=job.case_id, ai_mode=job.ai_mode,
                    state=job.state, status=None, root_service=None, finished_at=None,
                )  # fmt: skip
        return cases, list(runs.values())

    @router.get("/search", response_model=SearchResults)
    def get_search(
        q: Annotated[str, Query(min_length=1, max_length=SEARCH_QUERY_MAX)],
        limit: Annotated[int, Query(ge=1, le=settings.page_limit_max)] = settings.search_limit,
    ) -> SearchResults:
        cases, runs = everything()
        return search(q, limit, cases, runs)

    return router
