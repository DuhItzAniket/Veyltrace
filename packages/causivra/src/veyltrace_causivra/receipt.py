"""Step 10b: the verdict receipt, an in-toto Statement v1 (10 §3.8 steps 1–5; 03 §11.2).

Why: anyone holding the run directory can re-check a verdict. The receipt binds the run manifest
(inputs, config, environment, every output hash), the exact bytes of `verdict.json`, the verdict
and card self-hashes, and the head of the agent-trace hash chain. It is a pure function of files
in the run directory, written as canonical JSON, so two runs give the same bytes.

Refusals (10 §6): core's manifest must list `verdict.json`, `card.json`, `card.md` and, when the
run has one, `agent_trace.jsonl` (its head goes into the receipt) with the hashes those files
have now; the card must belong to this verdict; and the agent-trace chain must verify. Any
failure stops the run before a receipt exists.

Signing (10 §3.8 step 6) is optional and off by default: with `causivra.signing.enabled`, the
receipt bytes are signed with the minisign secret key named by `VEYLTRACE_MINISIGN_SECRET_KEY` into
`receipt.json.minisig`. The `signing` subtree is environment, not lock config, and the signature is
written after `receipt.json`, so a signed and an unsigned run have byte-identical artefacts. A
missing or unusable key leaves the receipt unsigned with a warning (10 §6): signing never blocks a
diagnosis.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from veyltrace_causivra.signing import SECRET_KEY_ENV, SIGNATURE_SUFFIX, SigningError, load_secret_key, sign
from veyltrace_contracts import models
from veyltrace_contracts.registry import CONTRACTS
from veyltrace_core import io, textio
from veyltrace_core.context import EngineResult, RunContext
from veyltrace_core.errors import ConfigError, ContractValidationError
from veyltrace_core.hashing import sha256_file, verify_chain
from veyltrace_core.log import get_logger

__all__ = [
    "PREDICATE_TYPE",
    "REQUIRED_OUTPUTS",
    "SIGNING_ENV_KEY",
    "STATEMENT_TYPE",
    "SigningSettings",
    "build_receipt",
    "run_receipt",
    "trace_head",
]

_log = get_logger(__name__)

ENGINE: Final = "causivra"
STATEMENT_TYPE: Final = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE: Final = "https://veyltrace.dev/rca-verdict/v1"
CARD_MD: Final = "card.md"
#: Outputs the manifest must list before the receipt may be written (10 §3.8 step 1).
REQUIRED_OUTPUTS: Final = tuple(sorted((CONTRACTS["verdict"].path, CONTRACTS["card"].path, CARD_MD)))
AGENT_TRACE: Final = CONTRACTS["agent_trace"].path
#: ResolvedConfig.environment key of the `causivra.signing` subtree (kept out of the lock by core).
SIGNING_ENV_KEY: Final = "causivra.signing"
SIGNATURE_FILE: Final = CONTRACTS["receipt"].path + SIGNATURE_SUFFIX
UNTRUSTED_COMMENT: Final = "veyltrace receipt signature"


@dataclass(frozen=True)
class SigningSettings:
    """`causivra.signing` (10 §4): whether 10b signs, and the public key replay's R2 trusts."""

    enabled: bool = False
    public_key_path: str | None = None

    @classmethod
    def from_mapping(cls, raw: object, where: str = "causivra.signing") -> SigningSettings:
        """Parse the subtree; absent means off. ConfigError on a wrong type or an unknown key."""
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise ConfigError(f"{where} must be a mapping, got {type(raw).__name__}")
        body = cast("Mapping[str, object]", raw)
        if unknown := sorted(set(body) - {"enabled", "public_key_path"}):
            raise ConfigError(f"{where} has unknown keys {unknown}")
        enabled, key_path = body.get("enabled", False), body.get("public_key_path")
        if not isinstance(enabled, bool):
            raise ConfigError(f"{where}.enabled must be true or false, got {enabled!r}")
        if key_path is not None and (not isinstance(key_path, str) or not key_path):
            raise ConfigError(f"{where}.public_key_path must be null or a non-empty path, got {key_path!r}")
        return cls(enabled=enabled, public_key_path=key_path)


def trace_head(ctx: RunContext) -> str | None:
    """The last line_hash of a verified agent trace; None when the trace is absent or has no
    lines (AI off, or Relentra skipped; #20 spec note). A broken chain raises ChainBroken."""
    if not ctx.exists("agent_trace"):
        return None
    return verify_chain(io.read_lines("agent_trace", ctx.run_dir, models.AgentTraceLine))


def _check_manifest(ctx: RunContext, manifest: models.RunManifest) -> None:
    listed = {o.name: o.sha256 for o in manifest.outputs}
    has_trace = AGENT_TRACE in listed or ctx.exists("agent_trace")
    attested = [*REQUIRED_OUTPUTS, *([AGENT_TRACE] if has_trace else [])]
    missing = [name for name in attested if name not in listed]
    if missing:
        msg = f"outputs lack {missing}; core writes the manifest after step 10a (02 §6.10)"
        raise ContractValidationError("run_manifest", msg)
    changed = [
        name
        for name in attested
        if not (ctx.run_dir / name).is_file() or sha256_file(ctx.run_dir / name) != listed[name]
    ]
    if changed:
        raise ContractValidationError("run_manifest", f"{changed} changed after the manifest was written")


def build_receipt(
    manifest: models.RunManifest,
    verdict_file_sha256: str,
    verdict_hash: str,
    card_hash: str,
    agent_trace_head: str | None,
) -> dict[str, Any]:
    """The Statement exactly as 03 §11.2: one subject, the constant name `verdict.json`."""
    return {
        "_type": STATEMENT_TYPE,
        "subject": [{"name": CONTRACTS["verdict"].path, "digest": {"sha256": verdict_file_sha256}}],
        "predicateType": PREDICATE_TYPE,
        "predicate": {
            "run_manifest": manifest.model_dump(mode="json", by_alias=True),
            "verdict_hash": verdict_hash,
            "card_hash": card_hash,
            "agent_trace_head": agent_trace_head,
        },
    }


def _sign(ctx: RunContext, receipt_path: Path) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """10 §3.8 step 6: (outputs, notes). Off unless `causivra.signing.enabled`."""
    raw: object = ctx.resolved.environment.get(SIGNING_ENV_KEY) if ctx.resolved is not None else None
    if not SigningSettings.from_mapping(raw).enabled:
        return (), ()
    key_file = os.environ.get(SECRET_KEY_ENV, "")
    if not key_file:
        note = f"receipt unsigned: signing is enabled but {SECRET_KEY_ENV} is not set"
        _log.warning("causivra.signing.no_key", run_id=ctx.run_id, env=SECRET_KEY_ENV)
        return (), (note,)
    try:
        key = load_secret_key(Path(key_file))
    except (OSError, SigningError) as exc:
        _log.warning("causivra.signing.bad_key", run_id=ctx.run_id, error=str(exc))
        return (), (f"receipt unsigned: the key named by {SECRET_KEY_ENV} is unusable: {exc}",)
    comment = f"file:{receipt_path.name}\thashed\trun_id:{ctx.run_id}"
    text = sign(receipt_path.read_bytes(), key, trusted_comment=comment, untrusted_comment=UNTRUSTED_COMMENT)
    target = ctx.run_dir / SIGNATURE_FILE
    textio.write_bytes(target, text.encode("ascii"))
    return ((SIGNATURE_FILE, sha256_file(target)),), (f"receipt signed with minisign key {key.key_id_hex}",)


def run_receipt(ctx: RunContext) -> EngineResult:
    """Write `receipt.json` (10 §3.8 steps 1–5) and, when enabled, its signature (step 6)."""
    manifest = ctx.read_model("run_manifest", models.RunManifest)
    _check_manifest(ctx, manifest)
    verdict = ctx.read_model("verdict", models.Verdict)
    card = ctx.read_model("card", models.Card)
    if card.verdict_hash != verdict.verdict_hash:
        msg = (
            f"card is for verdict {card.verdict_hash[:12]}, the run's verdict is {verdict.verdict_hash[:12]}"
        )
        raise ContractValidationError("card", msg)
    receipt = build_receipt(
        manifest,
        sha256_file(ctx.path("verdict")),
        verdict.verdict_hash,
        card.card_hash,
        trace_head(ctx),
    )
    digest = ctx.write("receipt", receipt)
    signed, notes = _sign(ctx, ctx.path("receipt"))
    return EngineResult(engine=ENGINE, status="ok", outputs=(("receipt", digest), *signed), notes=notes)
