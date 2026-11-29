"""The MCP tool results (06 §4): Pydantic models the server publishes as each tool's outputSchema.

Why here and not in `api_models`: they are MCP results, not HTTP envelopes, so they are not in
`openapi.json` (03 §14). Every verdict field reuses the generated contract type, so a result never
redefines a run artifact; the only gateway-made fields are the joins (`in_candidate_set`, `holds`
per candidate) and the paths.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from veyltrace_contracts.models import (
    Confidence,
    Root,
    Status,
    TrialId,
    TrialResult,
    VerdictAsks,
    VerdictCandidateSet,
)

__all__ = ["ClaimHolds", "DiagnoseResult", "ReceiptResult", "ReplayOutcome", "TrialOutcome", "VerifyResult"]

_FROZEN = ConfigDict(extra="forbid", frozen=True)


class DiagnoseResult(BaseModel):
    """`diagnose`: the verdict's decision fields, the card's checked summary and the receipt."""

    model_config = _FROZEN

    run_id: str
    status: Status
    root: Root | None
    candidate_set: list[VerdictCandidateSet]
    confidence: Confidence
    asks: list[VerdictAsks]
    #: card.summary[].text: prose that passed Causivra's claim checker (deterministic with AI off).
    summary: list[str]
    verdict_hash: str
    receipt_path: str


class TrialOutcome(BaseModel):
    """One trial of the hypothesis' service in the derived verdict (verdict.ranked[].trials[])."""

    model_config = _FROZEN

    id: TrialId
    result: TrialResult
    reason: str | None


class ClaimHolds(BaseModel):
    """One caller claim, with its canonical args and whether it holds for each claim-pass pool
    candidate (true, false, or null when it cannot be evaluated)."""

    model_config = _FROZEN

    predicate: str
    args: dict[str, str | int | float | bool]
    holds: dict[str, bool | None]


class VerifyResult(BaseModel):
    """`verify_hypothesis`: the derived run's verdict as seen from the caller's service."""

    model_config = _FROZEN

    #: The derived run (`<source run_id>-x<12 hex>`); `get_receipt` takes it.
    run_id: str
    status: Status
    service_in_decision_pool: bool
    rank: int | None
    v: float | None
    in_candidate_set: bool
    trials: list[TrialOutcome]
    claims: list[ClaimHolds]
    verdict_hash: str
    receipt_path: str


class ReplayOutcome(BaseModel):
    """`veyltrace replay` of the receipt: its exit code (02 §6.10) and the code's name."""

    model_config = _FROZEN

    exit_code: int
    meaning: str | None


class ReceiptResult(BaseModel):
    """`get_receipt`: the receipt file's JSON unchanged, and the replay outcome when asked for."""

    model_config = _FROZEN

    receipt: dict[str, Any]
    replay: ReplayOutcome | None
