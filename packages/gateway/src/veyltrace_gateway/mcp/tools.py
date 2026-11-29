"""The MCP tools' logic (06 §4): `diagnose`, `verify_hypothesis` and `get_receipt`.

Why it is thin: the gateway holds no analysis logic (package rule 1). A diagnosis is `run_case`
through the gateway's own job runner, so the run id, the one-run-at-a-time rule and idempotency are
those of `POST /runs`. A hypothesis check is a **derived run** (02 §4.1, 06 OQ-3): the caller's
hypothesis becomes one external proposal (`proposals.mode = external`, null model, 03 §9.1), and
`run_case` restarts from FaultLoom on the source run's upstream outputs, so FaultLoom's claim pass,
Causatrix, Causentra and Causivra run through their registered entry points, exactly as in any
run. The restart is at `faultloom`, not at the claim pass: a finished run's `evidence.parquet` is
the claim-pass version, which core refuses as FaultLoom's main output (bench's planted proposals
restart there for the same reason). The derived run uses the source run's locked config
(`config.lock.json`, never `config/`) and AI off, so it makes no model call, and its directory is
`runs/<dataset>/<case_id>/<run_id>-x<12 hex of the proposals>/` (`ids.derived_run_id`). The
source run is only read; core copies what it reuses.

Inputs are untrusted text from another agent. Every one is checked before anything touches the
filesystem or queues a run: ids against their patterns, the dataset against the known datasets,
`fault_class` and `predicate` against the contract enums, `service` against the source run's
`graph.nodes` and each claim's args with FaultLoom's own `validate` (06 §3.5), the same function
the claim pass and Causentra use. Nothing is executed or interpolated into a path, SQL or a shell.
A refused input is a `ToolFailure` with a code; the server turns it into an MCP tool error.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast, get_args

from veyltrace_contracts.models import Card, FaultClass, Predicate, RunManifest, Verdict
from veyltrace_contracts.registry import CONTRACTS
from veyltrace_core import io, plugins
from veyltrace_core.canonical import canonical_json_str
from veyltrace_core.config import ResolvedConfig, data_root
from veyltrace_core.context import EXTERNAL_PROPOSALS_MODE, RunContext
from veyltrace_core.errors import ReplayExit, VeyltraceError
from veyltrace_core.hashing import sha256_json
from veyltrace_core.ids import AI_MODES, RUN_ID_HEX, AIMode, derived_run_id, is_case_id, is_run_id
from veyltrace_core.pipeline import CASSETTE_DIR, is_finished, run_dir_for
from veyltrace_faultloom.validation import CaseDomain, Rejection, ValidClaim, read_domain, validate
from veyltrace_gateway.cases import check_dataset
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.jobs import Job, JobRunner, ReplayJob
from veyltrace_gateway.mcp.live_client import LiveError, LiveGateway
from veyltrace_gateway.mcp.models import (
    ClaimHolds,
    DiagnoseResult,
    ReceiptResult,
    ReplayOutcome,
    TrialOutcome,
    VerifyResult,
)
from veyltrace_gateway.runs import finished_run
from veyltrace_gateway.settings import GatewaySettings

__all__ = ["RESTART_STEP", "McpTools", "ToolFailure", "external_proposals"]

#: Where a derived run restarts: the last step whose inputs a finished run still holds unchanged.
RESTART_STEP: Final = "faultloom"
#: The FaultLoom section a claim's domain is read with (06 §3.5).
_FAULTLOOM: Final = "faultloom"
#: proposals[].rationale of an external hypothesis (03 §9.1: at most 280 characters).
RATIONALE: Final = "external hypothesis submitted through the MCP verify_hypothesis tool (06 §4)"
_NO_BUDGET: Final = {"turns": 0, "tokens_in": 0, "tokens_out": 0, "wall_ms": 0.0}  # no model call
_REPLAY_COMMAND: Final = "replay"  # Causivra's `veyltrace.commands` entry point (as submit.py)
_SCALARS: Final = (str, int, float, bool)
#: Why a derived run is not replayed (06 §4): Causivra's replay re-runs steps 5-10a with Relentra's
#: step, which writes no proposals with AI off, so the external hypothesis would be missing and
#: the replay would report a hash mismatch that says nothing about the verdict.
_NO_DERIVED_REPLAY: Final = (
    "a verify_hypothesis run cannot be replayed yet: `veyltrace replay` re-runs Relentra's step, "
    "not the external proposals; replay its source run instead, or repeat verify_hypothesis, "
    "which reuses the derived run"
)


class ToolFailure(Exception):
    """A refused input or a failed run: `code` (snake case) and a message for the calling agent."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def external_proposals(
    case_id: str, service: str, fault_class: str, claims: Sequence[ValidClaim]
) -> dict[str, Any]:
    """The derived run's `proposals.json` (03 §9.1): one hypothesis with the caller's claims in
    their canonical form. `proposal_id` = P + 8 hex of sha256({hypothesis, claims without
    claim_id}); no cites, no requested trials, rank 1."""
    hypothesis = {"service": service, "component": None, "fault_class": fault_class, "indicator": None}
    bare = [{"predicate": c.predicate.name, "args": dict(c.args), "cites": []} for c in claims]
    pid = "P" + sha256_json({"hypothesis": hypothesis, "claims": bare})[:8]
    numbered = [{"claim_id": f"{pid}-{i}", **c} for i, c in enumerate(bare, 1)]
    proposal = {
        "proposal_id": pid, "hypothesis": hypothesis, "claims": numbered, "requested_trials": [],
        "rationale": RATIONALE, "rank": 1,
    }  # fmt: skip
    return {
        "schema_version": io.contract_info("proposals").version,
        "case_id": case_id,
        "status": "complete",
        "mode": EXTERNAL_PROPOSALS_MODE,
        "model": None,
        "budget_used": dict(_NO_BUDGET),
        "proposals": [proposal],
        "asks": [],
    }


class McpTools:
    """The three tools over one runs root and one job runner (shared with nothing else in this
    process, so one run at a time, 06 §2). `live` is the gateway client of `diagnose({window_min})`,
    or None when this server has none; `replay_command` defaults to Causivra's entry point."""

    def __init__(
        self,
        settings: GatewaySettings,
        runs_root: Path,
        runner: JobRunner,
        live: LiveGateway | None = None,
        *,
        replay_command: Callable[[list[str]], int] | None = None,
    ) -> None:
        self._settings, self._root, self._runner, self._live = settings, runs_root, runner, live
        self._replay_command = replay_command
        self._timeout_s = settings.mcp.diagnose_timeout_s

    # --- diagnose ------------------------------------------------------------------------------
    def diagnose(
        self, dataset: str | None, case_id: str | None, window_min: int | None, ai_mode: str
    ) -> DiagnoseResult:
        """Either `{dataset, case_id}` (queue `run_case`) or `{window_min}` (live snapshot)."""
        if ai_mode not in AI_MODES:
            raise ToolFailure("invalid_input", f"ai_mode must be one of {AI_MODES}, got {ai_mode!r}")
        case_given = dataset is not None or case_id is not None
        if case_given == (window_min is not None):
            raise ToolFailure("invalid_input", "give either dataset and case_id, or window_min")
        if window_min is not None:
            return self._diagnose_live(window_min, cast(AIMode, ai_mode))
        if dataset is None or case_id is None:
            raise ToolFailure("invalid_input", "a case needs both dataset and case_id")
        return self._diagnose_case(dataset, case_id, cast(AIMode, ai_mode))

    def _diagnose_case(self, dataset: str, case_id: str, ai_mode: AIMode) -> DiagnoseResult:
        if not is_case_id(case_id):
            raise ToolFailure("case_not_found", f"{case_id!r} is not a 12-hex case id")
        try:
            check_dataset(dataset, self._root, data_root())
        except ApiError as exc:
            raise ToolFailure(exc.code, exc.message) from None
        rid = self._runner.plan_run_id(case_id, ai_mode, dataset)
        found = finished_run(self._root, rid)
        if found is None:
            if ai_mode == "replay":
                record = self._runner.plan_run_id(case_id, "record", dataset)
                record_dir = run_dir_for(self._root, dataset, case_id, record)
                if not (is_finished(record_dir) and (record_dir / CASSETTE_DIR).is_dir()):
                    raise ToolFailure("no_cassette", "replay needs a finished record run of this case")
            found = self._wait(self._runner.submit(dataset, case_id, ai_mode, rid))
        return _diagnosis(found)

    def _diagnose_live(self, window_min: int, ai_mode: AIMode) -> DiagnoseResult:
        if ai_mode != "off":
            raise ToolFailure(
                "invalid_input",
                "a live diagnose returns the AI-off run; the gateway queues the others per live.ai_modes",
            )
        limit = self._settings.live.buffer_minutes
        if isinstance(window_min, bool) or not 1 <= window_min <= limit:
            raise ToolFailure(
                "invalid_input", f"window_min must be an int in 1..{limit} (live.buffer_minutes)"
            )
        if self._live is None:
            raise ToolFailure("live_unavailable", "this MCP server has no gateway for live diagnoses")
        deadline = time.monotonic() + self._timeout_s
        try:
            rid = self._live.diagnose(window_min)
            state, error = self._live.state(rid)
            while state in ("queued", "running"):
                if time.monotonic() >= deadline:
                    raise ToolFailure("timeout", _still_running(rid, "diagnose"))
                time.sleep(self._settings.mcp.poll_s)
                state, error = self._live.state(rid)
        except LiveError as exc:
            raise ToolFailure(exc.code, exc.message) from None
        if state != "done":
            raise ToolFailure("run_failed", f"live run {rid} {state}: {error or 'no detail'}")
        found = finished_run(self._root, rid)
        if found is None:
            raise ToolFailure("run_not_found", f"run {rid} finished, but not under this server's runs root")
        return _diagnosis(found)

    # --- verify_hypothesis ---------------------------------------------------------------------
    def verify_hypothesis(
        self, run_id: str, service: str, fault_class: str, predicates: Sequence[Mapping[str, Any]]
    ) -> VerifyResult:
        """Check one hypothesis against a finished run in a derived run (module docstring)."""
        if not (is_run_id(run_id) and len(run_id) == RUN_ID_HEX):
            raise ToolFailure("invalid_input", f"run_id must be a base 16-hex run id, got {run_id!r}")
        if fault_class not in get_args(FaultClass):
            raise ToolFailure("invalid_input", f"fault_class must be one of {get_args(FaultClass)}")
        limit = self._settings.mcp.max_claims
        if not 1 <= len(predicates) <= limit:
            raise ToolFailure("invalid_input", f"give 1 to {limit} predicates (mcp.max_claims)")
        source = finished_run(self._root, run_id)
        if source is None:
            raise ToolFailure("run_not_found", f"no finished run {run_id!r}")
        try:
            manifest = io.read_model("run_manifest", source, RunManifest)
            resolved = ResolvedConfig.from_lock(source / CONTRACTS["config_lock"].path)
            domain = _domain(manifest, source, resolved)
        except (VeyltraceError, OSError, ValueError) as exc:
            raise ToolFailure("artifact_invalid", f"run {run_id} cannot be read: {exc}") from None
        if service not in domain.nodes:
            raise ToolFailure("unknown_entity", f"service {service!r} is not a graph node of run {run_id}")
        claims = [_claim(i, item, domain) for i, item in enumerate(predicates)]
        proposals = external_proposals(manifest.case_id, service, fault_class, claims)
        derived = derived_run_id(run_id, proposals)
        found = finished_run(self._root, derived)
        if found is None:
            plan = {
                "config": resolved, "run_id": derived, "from_step": RESTART_STEP,
                "reuse_dir": source, "external_proposals": proposals,
            }  # fmt: skip
            job = self._runner.submit(manifest.dataset, manifest.case_id, "off", derived, plan=plan)
            found = self._wait(job)
        return _verification(found, derived, service, claims)

    # --- get_receipt ---------------------------------------------------------------------------
    def get_receipt(self, run_id: str, replay: bool) -> ReceiptResult:
        """The finished run's receipt (base or derived run id), optionally replayed."""
        if not is_run_id(run_id):
            raise ToolFailure("invalid_input", f"{run_id!r} is not a run id")
        found = finished_run(self._root, run_id)
        if found is None:
            raise ToolFailure("run_not_found", f"no finished run {run_id!r}")
        path = io.path_of("receipt", found)
        try:
            io.read("receipt", found)  # the contract version check, as the HTTP route does
            receipt = cast(dict[str, Any], json.loads(path.read_bytes()))
        except (VeyltraceError, OSError, ValueError) as exc:
            raise ToolFailure("artifact_invalid", f"the receipt of {run_id} cannot be read: {exc}") from None
        if not replay:
            return ReceiptResult(receipt=receipt, replay=None)
        if len(run_id) != RUN_ID_HEX:
            raise ToolFailure("replay_unsupported", _NO_DERIVED_REPLAY)
        job = self._runner.submit_replay(run_id, path, self._command())
        if not job.finished.wait(self._timeout_s):
            raise ToolFailure("timeout", _still_running(run_id, "replay"))
        return ReceiptResult(receipt=receipt, replay=_replayed(job))

    # --- helpers -------------------------------------------------------------------------------
    def _wait(self, job: Job) -> Path:
        if not job.finished.wait(self._timeout_s):
            raise ToolFailure("timeout", _still_running(job.run_id, "call"))
        if job.state != "done":
            raise ToolFailure("run_failed", f"run {job.run_id} failed: {job.error or 'no detail'}")
        found = finished_run(self._root, job.run_id)
        if found is None:
            raise ToolFailure("run_failed", f"run {job.run_id} ended without its receipt")
        return found

    def _command(self) -> Callable[[list[str]], int]:
        if self._replay_command is not None:
            return self._replay_command
        if _REPLAY_COMMAND not in plugins.names(plugins.COMMANDS):
            raise ToolFailure("replay_unavailable", "Causivra's replay command is not installed")
        return cast(Callable[[list[str]], int], plugins.load_one(plugins.COMMANDS, _REPLAY_COMMAND))


def _still_running(run_id: str, what: str) -> str:
    return (
        f"run {run_id} is still running after mcp.diagnose_timeout_s; repeat the same {what} later "
        "and it returns the finished result"
    )


def _domain(manifest: RunManifest, source: Path, resolved: ResolvedConfig) -> CaseDomain:
    """The claim domain of the source run (graph nodes, series signals, the locked FaultLoom
    ranges), read through FaultLoom's own `read_domain` on a read-only context."""
    ctx = RunContext(
        case_id=manifest.case_id, run_id=manifest.run_id, dataset=manifest.dataset, run_dir=source,
        ai_mode="off", engine=_FAULTLOOM, config=resolved.engine(_FAULTLOOM), resolved=resolved,
    )  # fmt: skip
    return read_domain(ctx)


def _claim(index: int, item: Mapping[str, Any], domain: CaseDomain) -> ValidClaim:
    """One `{predicate, args}` checked with FaultLoom's `validate`; a rejection names its reason."""
    if not isinstance(item, Mapping) or set(item) != {"predicate", "args"}:
        raise ToolFailure("invalid_input", f"predicates[{index}] must be exactly {{predicate, args}}")
    name, args = item["predicate"], item["args"]
    if name not in get_args(Predicate):
        raise ToolFailure(
            "unknown_predicate", f"predicates[{index}].predicate {name!r} is not in the library"
        )
    if not isinstance(args, Mapping) or not all(
        isinstance(k, str) and isinstance(v, _SCALARS) for k, v in cast(Mapping[object, object], args).items()
    ):
        raise ToolFailure("bad_args", f"predicates[{index}].args must map names to scalars")
    got = validate(cast(str, name), args, domain)
    if isinstance(got, Rejection):
        raise ToolFailure(got.reason, f"predicates[{index}]: {got.detail}")
    return got


def _diagnosis(run_dir: Path) -> DiagnoseResult:
    verdict = io.read_model("verdict", run_dir, Verdict)
    card = io.read_model("card", run_dir, Card)
    return DiagnoseResult(
        run_id=verdict.run_id, status=verdict.status, root=verdict.root,
        candidate_set=list(verdict.candidate_set), confidence=verdict.confidence, asks=list(verdict.asks),
        summary=[s.text for s in card.summary], verdict_hash=verdict.verdict_hash,
        receipt_path=str(io.path_of("receipt", run_dir)),
    )  # fmt: skip


def _verification(run_dir: Path, run_id: str, service: str, claims: Sequence[ValidClaim]) -> VerifyResult:
    """The derived verdict seen from `service`, and each claim's holds per pool candidate."""
    verdict = io.read_model("verdict", run_dir, Verdict)
    mine = sorted((r for r in verdict.ranked if r.service == service), key=lambda r: r.rank)
    entry = mine[0] if mine else None
    rows = io.read_table(
        "evidence", run_dir, columns=("kind", "candidate", "predicate", "args_json", "holds")
    ).to_pylist()
    checks: dict[tuple[str, str], dict[str, bool | None]] = {}
    for row in rows:
        if row["kind"] == "claim_check":
            key = (str(row["predicate"]), str(row["args_json"]))
            checks.setdefault(key, {})[str(row["candidate"])] = row["holds"]
    seen: set[tuple[str, str]] = set()
    held: list[ClaimHolds] = []
    for claim in claims:
        key = (claim.predicate.name, canonical_json_str(dict(claim.args)))
        if key not in seen:
            seen.add(key)
            holds = dict(sorted(checks.get(key, {}).items()))
            held.append(ClaimHolds(predicate=key[0], args=dict(claim.args), holds=holds))
    return VerifyResult(
        run_id=run_id,
        status=verdict.status,
        service_in_decision_pool=entry is not None,
        rank=entry.rank if entry is not None else None,
        v=entry.v if entry is not None else None,
        in_candidate_set=any(c.service == service for c in verdict.candidate_set),
        trials=[TrialOutcome(id=t.id, result=t.result, reason=t.reason) for t in entry.trials]
        if entry
        else [],
        claims=held,
        verdict_hash=verdict.verdict_hash,
        receipt_path=str(io.path_of("receipt", run_dir)),
    )


def _replayed(job: ReplayJob) -> ReplayOutcome:
    if job.exit_code is None:
        raise ToolFailure("replay_failed", job.error or "the replay command failed")
    known = {int(e): e.name.lower() for e in ReplayExit}
    return ReplayOutcome(exit_code=job.exit_code, meaning=known.get(job.exit_code))
