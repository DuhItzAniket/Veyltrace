"""`veyltrace replay <receipt.json>`: re-check a verdict from its receipt (10 §3.9; 02 §6.10).

Why: a verdict is only trustworthy if anyone holding the run directory can reproduce it. Replay
checks the receipt (and its minisign signature, when one is present and a public key is
configured), the manifest, locked config and stored step 0–4 inputs, re-runs steps 5–10a into a temp
dir under the locked config (and the recorded cassette when AI was on), and compares the verdict
hash, agent-trace head and card hash. `--full` also re-runs steps 0–4 from the raw data into the
temp dir, bypassing Infralume's convert cache: `case_manifest.inputs` is re-hashed against the
dataset, every step 0–4 output is regenerated and compared with the record, and steps 5–10a then
run on the regenerated files. The analysis config is always the run's `config.lock.json`; of the
repository's `config/`, replay reads only the verifier's trust anchor,
`causivra.signing.public_key_path`. Exit precedence is 1 → 4 → 3 → 5 → 2 → 6 → 0 (R9); environment
drift decides only at the end, so `--allow-env-drift` replays a receipt from another machine.

Alone in Causivra, this module calls core's pipeline: it is the CLI command behind
`veyltrace.commands:replay`, never imported by an engine step.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from veyltrace_causivra.receipt import PREDICATE_TYPE, STATEMENT_TYPE, SigningSettings
from veyltrace_causivra.signing import SIGNATURE_SUFFIX, SigningError, load_public_key, verify
from veyltrace_contracts import models
from veyltrace_contracts.registry import CONTRACTS
from veyltrace_core import io, textio
from veyltrace_core.canonical import canonical_json
from veyltrace_core.config import ResolvedConfig, find_config_dir, load_section_file
from veyltrace_core.errors import ChainBroken, ConfigError, ReplayExit, VeyltraceError, exit_code_for
from veyltrace_core.hashing import manifest_hash, sha256_file, verify_chain
from veyltrace_core.pipeline import UNCALIBRATED_SHA256, RunSummary, env_info, run_case, uv_lock_sha256
from veyltrace_core.steps import FIRST_STEP, STEPS, index_of

__all__ = ["NARRATIVE_FIELDS", "REPLAY_FROM", "Report", "configured_public_key", "main", "replay"]

#: The first sub-step replay re-runs (02 numbering: step 5, FaultLoom); everything before is input.
REPLAY_FROM: Final = "faultloom"
#: The last sub-step replay re-runs: the card (10a). The manifest and receipt are not rewritten.
REPLAY_TO: Final = "causivra.card"
#: The last sub-step whose outputs are replay inputs (step 4, Causalith); `--full` regenerates up to it.
INPUTS_TO: Final = STEPS[index_of(REPLAY_FROM) - 1].name
CASSETTE_DIR: Final = "cassette"
MINISIG: Final = SIGNATURE_SUFFIX
#: Artefacts compared after the three hashes, to name the first that diverged (R8).
_DIAGNOSE: Final = ("evidence.parquet", "slate.json", "proposals.json")
#: Card fields the narrator writes (LLM prose, or template prose after a cassette miss). Every other
#: field is deterministic, so a difference there means template or playbook code changed (10 §3.9).
NARRATIVE_FIELDS: Final = frozenset({"summary", "narrator"})
_CARD: Final = CONTRACTS["card"].path
#: The config section whose `signing` subtree names the verifier's public key (10 §4).
_SIGNING_SECTION: Final = "causivra"


@dataclass
class Report:
    """The replay report (10 §3.9 "Report"), written as canonical JSON."""

    checks: list[dict[str, Any]] = field(default_factory=lambda: [])
    env_drift: list[str] = field(default_factory=lambda: [])
    first_divergence: str | None = None
    hashes: dict[str, dict[str, str | None]] = field(default_factory=lambda: {})
    exit_code: int = int(ReplayExit.OK)

    def check(self, check_id: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"id": check_id, "ok": ok, "detail": detail})
        return ok

    def as_json(self) -> dict[str, Any]:
        empty: dict[str, str | None] = {"expected": None, "actual": None}
        hashes = {k: self.hashes.get(k, empty) for k in ("verdict_hash", "card_hash", "agent_trace_head")}
        out: dict[str, Any] = {
            "exit_code": self.exit_code,
            "checks": self.checks,
            "env_drift": self.env_drift,
        }
        return out | {"first_divergence": self.first_divergence} | hashes


class _Stop(Exception):
    """A check failed with exit code `args[0]`; later checks do not run."""


def _require(report: Report, check_id: str, ok: bool, detail: str, code: ReplayExit) -> None:
    if not report.check(check_id, ok, detail):
        raise _Stop(code)


def _receipt(path: Path, report: Report) -> models.Receipt:
    """R1: the Statement fields of 03 §11.2."""
    try:
        receipt = cast(models.Receipt, io.read_path("receipt", path, validate=True))
    except (VeyltraceError, OSError, ValueError) as exc:
        report.check("R1", False, f"unreadable receipt: {exc}")
        raise _Stop(ReplayExit.ERROR) from exc
    ok = (
        receipt.type_ == STATEMENT_TYPE
        and receipt.predicate_type == PREDICATE_TYPE
        and len(receipt.subject) == 1
        and receipt.subject[0].name == CONTRACTS["verdict"].path
    )
    _require(report, "R1", ok, "Statement type, predicate type and subject", ReplayExit.ERROR)
    return receipt


def configured_public_key(config_dir: Path | None = None) -> Path | None:
    """`causivra.signing.public_key_path` of the verifying machine (10 §4), or None.

    The verifier decides whom it trusts, so the key comes from its own config directory
    (`config_dir`, else `$VEYLTRACE_CONFIG_DIR`, else `config/` above the current directory), never
    from the run's lock. A relative path is resolved against the directory holding `config/`. No
    config directory means no key; a malformed `signing` subtree is a ConfigError.
    """
    try:
        directory = find_config_dir() if config_dir is None else config_dir.resolve()
    except ConfigError:
        return None
    body = load_section_file(_SIGNING_SECTION, config_dir=directory)
    settings = SigningSettings.from_mapping(body.get("signing"))
    if settings.public_key_path is None:
        return None
    path = Path(settings.public_key_path).expanduser()
    return path if path.is_absolute() else directory.parent / path


def _signature(receipt_path: Path, public_key: Path | None, report: Report) -> None:
    """R2: a present signature is verified when a public key is configured; a bad one is exit 3,
    an unreadable public key or a malformed `causivra.signing` exit 4. An explicit `public_key`
    (`--public-key`) asks for a signed receipt, so a missing signature is exit 3 too: deleting the
    `.minisig` must not pass a check the verifier asked for. Otherwise, without a signature or
    without a key, R2 only reports. The verifier's config is read only when a signature exists, so
    an unsigned receipt replays exactly as before signing existed (never reads config/)."""
    signature = receipt_path.with_name(receipt_path.name + MINISIG)
    if not signature.is_file():
        if public_key is not None:
            report.check("R2", False, f"no {signature.name}, but --public-key asks for a signed receipt")
            raise _Stop(ReplayExit.INPUTS_CHANGED)
        report.check("R2", True, "unsigned")
        return
    if public_key is None:
        try:
            public_key = configured_public_key()
        except ConfigError as exc:
            report.check("R2", False, f"causivra.signing: {exc}")
            raise _Stop(ReplayExit.CONFIG) from exc
    if public_key is None:
        report.check("R2", True, "signature present, no public key configured")
        return
    try:
        key = load_public_key(public_key)
    except (OSError, UnicodeDecodeError, SigningError) as exc:
        report.check("R2", False, f"public key {public_key}: {exc}")
        raise _Stop(ReplayExit.CONFIG) from exc
    try:
        comment = verify(receipt_path.read_bytes(), textio.read_text(signature), key)
    except (OSError, UnicodeDecodeError, SigningError) as exc:
        report.check("R2", False, f"{signature.name}: {exc}")
        raise _Stop(ReplayExit.INPUTS_CHANGED) from exc
    detail = f"signature verified with minisign key {key.key_id_hex}; trusted comment: {comment}"
    report.check("R2", True, detail)


def _manifest(receipt: models.Receipt, run_dir: Path, report: Report) -> models.RunManifest:
    """R3: the embedded manifest is the one on disk, and the subject digest is verdict.json's."""
    embedded = receipt.predicate.run_manifest
    on_disk = io.path_of("run_manifest", run_dir)
    same = on_disk.is_file() and on_disk.read_bytes() == canonical_json(embedded) + b"\n"
    _require(report, "R3", same, "embedded run_manifest equals run_manifest.json", ReplayExit.INPUTS_CHANGED)
    verdict = io.path_of("verdict", run_dir)
    ok = verdict.is_file() and sha256_file(verdict) == receipt.subject[0].digest.sha256
    _require(report, "R3", ok, "verdict.json bytes match the subject digest", ReplayExit.INPUTS_CHANGED)
    return embedded


def _config(manifest: models.RunManifest, run_dir: Path, report: Report) -> ResolvedConfig:
    """R4: the locked config is valid and is the one the manifest names."""
    lock = io.path_of("config_lock", run_dir)
    try:
        resolved = ResolvedConfig.from_lock(lock)
    except (VeyltraceError, OSError, ValueError) as exc:
        report.check("R4", False, f"config.lock.json: {exc}")
        raise _Stop(ReplayExit.CONFIG) from exc
    same = sha256_file(lock) == manifest.config_sha256
    _require(report, "R4", same, "config.lock.json hash equals config_sha256", ReplayExit.CONFIG)
    return resolved


def _environment(manifest: models.RunManifest, report: Report) -> None:
    """R5: drift is recorded; the OS and the code commit are reported, never compared."""
    now = env_info()
    major_minor = ".".join(str(now["python"]).split(".")[:2])
    if ".".join(manifest.env.python.split(".")[:2]) != major_minor:
        report.env_drift.append(f"python {manifest.env.python} -> {now['python']}")
    for lib in sorted(set(manifest.env.libs) | set(now["libs"])):
        before, after = manifest.env.libs.get(lib), now["libs"].get(lib)
        if before != after:
            report.env_drift.append(f"{lib} {before} -> {after}")
    if uv_lock_sha256() != manifest.uv_lock_sha256:
        report.env_drift.append("uv.lock differs")
    detail = f"os {manifest.env.os}, commit {manifest.code.commit}; drift: {report.env_drift or 'none'}"
    report.check("R5", True, detail)


def _inputs(manifest: models.RunManifest, resolved: ResolvedConfig, run_dir: Path, report: Report) -> None:
    """R6: step 0–4 outputs, the calibration and the cassette are byte-identical to the record."""
    earlier = {s.name for s in STEPS[: index_of(REPLAY_FROM)]}
    want = {f.name: f.sha256 for s in manifest.steps if s.name in earlier for f in s.outputs}
    changed = sorted(
        name for name, digest in want.items()
        if not (run_dir / name).is_file() or sha256_file(run_dir / name) != digest
    )  # fmt: skip
    changed_input = ReplayExit.INPUTS_CHANGED
    _require(report, "R6", not changed, f"step 0-4 outputs changed: {changed or 'none'}", changed_input)
    calibration = UNCALIBRATED_SHA256 if resolved.calibration is None else resolved.calibration.sha256
    ok = calibration == manifest.calibration_sha256
    _require(report, "R6", ok, "the locked calibration is the manifest's", changed_input)
    if manifest.ai.mode != "off":
        cassette = run_dir / CASSETTE_DIR
        files = sorted(p for p in cassette.rglob("*") if p.is_file()) if cassette.is_dir() else []
        entries = [(p.relative_to(cassette).as_posix(), sha256_file(p)) for p in files]
        ok = (manifest_hash(entries) if entries else None) == manifest.ai.cassette_sha256
        _require(report, "R6", ok, "the cassette is the recorded one", changed_input)


def _run_steps(
    check_id: str,
    manifest: models.RunManifest,
    resolved: ResolvedConfig,
    run_dir: Path,
    out_dir: Path,
    report: Report,
    **steps: Any,
) -> RunSummary:
    """Re-run some sub-steps into `out_dir` under the locked config, AI replayed from the recorded
    cassette; a failure stops replay with the error's replay code, reported under `check_id`."""
    ai_mode = "off" if manifest.ai.mode == "off" else "replay"
    try:
        summary = run_case(
            manifest.dataset, manifest.case_id, ai_mode, {},
            config=resolved, run_id=manifest.run_id, out_dir=out_dir,
            write_manifest=False, write_receipt=False,
            cassette_dir=run_dir / CASSETTE_DIR if ai_mode == "replay" else None,
            code_commit=manifest.code.commit, **steps,
        )  # fmt: skip
    except (VeyltraceError, OSError, ValueError) as exc:
        report.check(check_id, False, f"{type(exc).__name__}: {exc}")
        raise _Stop(ReplayExit(exit_code_for(exc, "replay"))) from exc
    # A step error comes back wrapped; a cassette miss means the agent asked something new (2).
    code = ReplayExit(exit_code_for(summary.error, "replay")) if summary.error else ReplayExit.ERROR
    detail = f"re-run {summary.outcome} at {summary.failed_step}: {summary.reason}"
    if check_id != "R7":  # R7 keeps its v1.0 wording; the --full re-run names its steps
        detail = f"steps 0-4 from the raw data: {detail}"
    _require(report, check_id, summary.outcome == "ok", detail, code)
    return summary


def _regenerate(
    manifest: models.RunManifest, resolved: ResolvedConfig, run_dir: Path, out_dir: Path, report: Report
) -> None:
    """R6 with `--full`: steps 0–4 again from the raw data into `out_dir`, convert cache bypassed.

    The raw inputs Infralume hashed must be the recorded `case_manifest.inputs` (else 3). Every
    regenerated step 0–4 output must then be byte-identical to the record: a difference is exit 3,
    unless R5 found environment drift, which explains it (a pyarrow upgrade rewrites Parquet bytes,
    03 §1) and is decided at R9 (5, or under `--allow-env-drift` the verdict's own result).
    """
    summary = _run_steps(
        "R6", manifest, resolved, run_dir, out_dir, report,
        from_step=FIRST_STEP, to_step=INPUTS_TO, convert_cache=False,
    )  # fmt: skip
    recorded = io.read_model("case_manifest", run_dir, models.CaseManifest)
    regenerated = io.read_model("case_manifest", out_dir, models.CaseManifest)
    before = {i.name: (i.sha256, i.bytes) for i in recorded.inputs}
    after = {i.name: (i.sha256, i.bytes) for i in regenerated.inputs}
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    detail = f"{len(after)} raw inputs re-hashed against the dataset; changed: {changed or 'none'}"
    _require(report, "R6", not changed, detail, ReplayExit.INPUTS_CHANGED)
    earlier = {s.name for s in STEPS[: index_of(REPLAY_FROM)]}
    want = [(f.name, f.sha256) for s in manifest.steps if s.name in earlier for f in s.outputs]
    got = dict(summary.outputs)
    differ = [name for name, digest in want if got.get(name) != digest]
    differ += sorted(set(got) - {name for name, _ in want})
    if not differ:
        report.check("R6", True, "steps 0-4 regenerated from the raw data are byte-identical")
        return
    report.first_divergence = differ[0]
    detail = f"steps 0-4 regenerated from the raw data differ: {differ}"
    if report.env_drift:
        report.check("R6", True, f"{detail}; explained by environment drift (decided at R9)")
        return
    _require(report, "R6", False, detail, ReplayExit.INPUTS_CHANGED)


def _rerun(
    manifest: models.RunManifest,
    resolved: ResolvedConfig,
    run_dir: Path,
    out_dir: Path,
    report: Report,
    *,
    full: bool = False,
) -> None:
    """R7: steps 5–10a into `out_dir`. Their step 0–4 inputs are copied from the run dir, or with
    `full` are the files `_regenerate` already wrote into `out_dir`."""
    _run_steps(
        "R7", manifest, resolved, run_dir, out_dir, report,
        from_step=REPLAY_FROM, to_step=REPLAY_TO, reuse_dir=None if full else run_dir,
    )  # fmt: skip


def _card_difference(manifest: models.RunManifest, run_dir: Path, out_dir: Path) -> str:
    """The R8 detail of a narrative mismatch: which card fields changed, narrative ones apart."""
    recorded = run_dir / _CARD
    listed = {o.name: o.sha256 for o in manifest.outputs}.get(_CARD)
    if not recorded.is_file() or sha256_file(recorded) != listed:
        return f"card_hash differs; the run dir's {_CARD} is not the manifest's, so fields are not compared"
    before = cast("dict[str, Any]", json.loads(textio.read_text(recorded)))
    after = cast("dict[str, Any]", json.loads(textio.read_text(out_dir / _CARD)))
    keys = before.keys() | after.keys()
    fields = sorted(k for k in keys if k != "card_hash" and before.get(k) != after.get(k))
    if not fields:
        return f"card_hash differs, but {_CARD} reproduced: the receipt's card_hash is not the card's"
    narrative = [f for f in fields if f in NARRATIVE_FIELDS]
    deterministic = [f for f in fields if f not in NARRATIVE_FIELDS]
    note = " (template or playbook code changed)" if deterministic else ""
    return (
        f"card fields differ: narrative {narrative or 'none'}; deterministic {deterministic or 'none'}{note}"
    )


def _compare(
    receipt: models.Receipt, manifest: models.RunManifest, run_dir: Path, out_dir: Path, report: Report
) -> ReplayExit:
    """R8: the verdict and trace decide; the card alone is a narrative mismatch."""
    verdict = io.read_model("verdict", out_dir, models.Verdict)
    card = io.read_model("card", out_dir, models.Card)
    try:
        traced = io.exists("agent_trace", out_dir)
        head = verify_chain(io.read_lines("agent_trace", out_dir, models.AgentTraceLine)) if traced else None
    except ChainBroken as exc:
        head = f"broken: {exc}"
    pred = receipt.predicate
    pairs = {
        "verdict_hash": (pred.verdict_hash, verdict.verdict_hash),
        "agent_trace_head": (pred.agent_trace_head, head),
        "card_hash": (pred.card_hash, card.card_hash),
    }
    report.hashes = {k: {"expected": e, "actual": a} for k, (e, a) in pairs.items()}
    recorded = {o.name: o.sha256 for o in manifest.outputs}
    for name in _DIAGNOSE if report.first_divergence is None else ():  # --full may have found one
        path = out_dir / name
        if name in recorded and (not path.is_file() or sha256_file(path) != recorded[name]):
            report.first_divergence = name
            break
    decision = pairs["verdict_hash"][0] == pairs["verdict_hash"][1] and pairs["agent_trace_head"][0] == head
    report.check("R8", decision, "verdict_hash and agent_trace_head reproduced")
    if not decision:
        return ReplayExit.HASH_MISMATCH
    card_ok = pairs["card_hash"][0] == pairs["card_hash"][1]
    report.check(
        "R8", card_ok, "card_hash reproduced" if card_ok else _card_difference(manifest, run_dir, out_dir)
    )
    return ReplayExit.OK if card_ok else ReplayExit.NARRATIVE_MISMATCH


def replay(
    receipt_path: Path,
    *,
    run_dir: Path | None = None,
    allow_env_drift: bool = False,
    keep: Path | None = None,
    full: bool = False,
    public_key: Path | None = None,
) -> Report:
    """Replay one receipt; `keep` keeps the re-run directory there instead of deleting it.

    `full` also regenerates steps 0–4 from the raw data (R6). `public_key` is the minisign public
    key R2 checks a signature against; None takes `configured_public_key()`, read only when
    `receipt.json.minisig` exists.
    """
    report = Report()
    work = Path(tempfile.mkdtemp(prefix="veyltrace-replay-"))
    out_dir = keep if keep is not None else work / "run"
    try:
        receipt = _receipt(receipt_path, report)
        _signature(receipt_path, public_key, report)
        directory = run_dir if run_dir is not None else receipt_path.parent
        manifest = _manifest(receipt, directory, report)
        resolved = _config(manifest, directory, report)
        _environment(manifest, report)
        _inputs(manifest, resolved, directory, report)
        if full:
            _regenerate(manifest, resolved, directory, out_dir, report)
        _rerun(manifest, resolved, directory, out_dir, report, full=full)
        outcome = _compare(receipt, manifest, directory, out_dir, report)
    except _Stop as stop:
        outcome = ReplayExit(stop.args[0])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # R9: unallowed drift (5) outranks 2, 6 and 0, however the re-run ended; 1, 4 and 3 outrank it.
    drift = bool(report.env_drift) and not allow_env_drift
    late = outcome in (ReplayExit.HASH_MISMATCH, ReplayExit.NARRATIVE_MISMATCH, ReplayExit.OK)
    report.exit_code = int(ReplayExit.ENV_DRIFT if drift and late else outcome)
    return report


def main(argv: Sequence[str]) -> int:
    """`veyltrace.commands:replay`: core's CLI forwards its arguments verbatim."""
    ap = argparse.ArgumentParser(prog="veyltrace replay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("receipt", type=Path)
    ap.add_argument("--run-dir", type=Path)
    ap.add_argument(
        "--full",
        action="store_true",
        help="also re-hash the raw inputs and re-run steps 0-4 from the raw data",
    )
    ap.add_argument("--allow-env-drift", action="store_true")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--keep", type=Path, help="keep the re-run directory here")
    ap.add_argument(
        "--public-key",
        type=Path,
        help="minisign public key for R2 (default: causivra.signing.public_key_path)",
    )
    args = ap.parse_args(list(argv))
    report = replay(
        args.receipt, run_dir=args.run_dir, allow_env_drift=args.allow_env_drift, keep=args.keep,
        full=args.full, public_key=args.public_key,
    )  # fmt: skip
    text = canonical_json(report.as_json()) + b"\n"
    sys.stdout.write(text.decode("utf-8"))
    if args.report is not None:
        args.report.write_bytes(text)
    return report.exit_code
