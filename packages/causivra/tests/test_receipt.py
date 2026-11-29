"""Step 10b, the receipt (10 §3.8 steps 1–5; 03 §11.2; 10 §7 "Receipt" row)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from veyltrace_causivra import api
from veyltrace_causivra.receipt import PREDICATE_TYPE, SIGNATURE_FILE, STATEMENT_TYPE, SigningSettings
from veyltrace_causivra.signing import SECRET_KEY_ENV, SecretKey, verify
from veyltrace_contracts import models
from veyltrace_core import io
from veyltrace_core.canonical import canonical_json
from veyltrace_core.config import resolve_config
from veyltrace_core.context import EngineResult
from veyltrace_core.errors import ArtifactMissing, ChainBroken, ConfigError, ContractValidationError
from veyltrace_core.hashing import sha256_file
from veyltrace_core.testing import (
    SYNTH_CASES,
    VARIANTS,
    assert_golden,
    fixture_run_dir,
    make_context,
    repo_root,
)

CASES = (*SYNTH_CASES, *sorted(VARIANTS))
CONFIG = repo_root() / "config"
_LINE: dict[str, object] = {
    "seq": None,
    "type": "state",
    "prev_hash": None,
    "line_hash": None,
    "request_sha256": None,
    "response_sha256": None,
    "tool": None,
    "args": None,
    "result_sha256": None,
    "summary": None,
    "state": "start",
    "detail": None,
}
#: The receipt runs after core's manifest step (02 §6.10).
THROUGH = "manifest"


def _run_dir(case: str, tmp_path: Path) -> Path:
    try:
        return fixture_run_dir(case, tmp_path, through=THROUGH)
    except ArtifactMissing as exc:
        pytest.skip(f"upstream fixtures for {case} are not committed yet: {exc}")


def _relist(run_dir: Path, *names: str) -> None:
    """Stand in for core's manifest step after a test edits outputs: list `names` at their current hash."""
    raw = json.loads(io.path_of("run_manifest", run_dir).read_text(encoding="utf-8"))
    outputs = {o["name"]: o["sha256"] for o in raw["outputs"]}
    outputs.update({n: sha256_file(run_dir / n) for n in names})
    raw["outputs"] = [{"name": n, "sha256": s} for n, s in sorted(outputs.items())]
    io.write("run_manifest", raw, run_dir)


def _trace(run_dir: Path, *states: str) -> str | None:
    """Write a valid chained agent trace of state lines; return its head."""
    with io.JsonlWriter("agent_trace", run_dir) as writer:
        for state in states:
            writer.append({**_LINE, "state": state})
        return writer.head


def _receipt(case: str, run_dir: Path) -> models.Receipt:
    variant = VARIANTS.get(case)
    ctx = make_context(
        "causivra",
        run_dir,
        phase="receipt",
        ai_mode=variant.ai_mode if variant is not None else "off",
        overrides=variant.overrides if variant is not None else {},
    )
    result = api.run(ctx)
    assert result.status == "ok"
    return io.read_model("receipt", run_dir, models.Receipt, validate=True)


@pytest.mark.parametrize("case", CASES)
def test_receipt_matches_golden(case: str, tmp_path: Path) -> None:
    run_dir = _run_dir(case, tmp_path)
    _receipt(case, run_dir)
    assert_golden(io.read("receipt", run_dir), "receipt", case)


def test_receipt_fields(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    receipt = _receipt("synth-01", run_dir)
    raw = json.loads(io.path_of("receipt", run_dir).read_text(encoding="utf-8"))
    assert raw["_type"] == STATEMENT_TYPE and raw["predicateType"] == PREDICATE_TYPE
    assert [s["name"] for s in raw["subject"]] == ["verdict.json"]
    assert receipt.subject[0].digest.sha256 == sha256_file(io.path_of("verdict", run_dir))
    manifest = io.read_model("run_manifest", run_dir, models.RunManifest)
    assert receipt.predicate.run_manifest == manifest
    verdict = io.read_model("verdict", run_dir, models.Verdict)
    card = io.read_model("card", run_dir, models.Card)
    assert receipt.predicate.verdict_hash == verdict.verdict_hash
    assert receipt.predicate.card_hash == card.card_hash
    assert receipt.predicate.agent_trace_head is None  # AI off: no trace


def test_two_receipts_are_byte_identical(tmp_path: Path) -> None:
    blobs = []
    for sub in ("a", "b"):
        run_dir = _run_dir("synth-01", tmp_path / sub)
        _receipt("synth-01", run_dir)
        blobs.append(io.path_of("receipt", run_dir).read_bytes())
    assert blobs[0] == blobs[1]


def test_tampered_verdict_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    path = io.path_of("verdict", run_dir)
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ContractValidationError, match="changed after the manifest"):
        _receipt("synth-01", run_dir)


def test_manifest_without_card_outputs_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    raw = json.loads(io.path_of("run_manifest", run_dir).read_text(encoding="utf-8"))
    raw["outputs"] = [o for o in raw["outputs"] if o["name"] != "card.md"]
    io.write("run_manifest", raw, run_dir)
    with pytest.raises(ContractValidationError, match=r"card\.md"):
        _receipt("synth-01", run_dir)


def test_broken_agent_trace_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    line = {
        "seq": 0,
        "type": "state",
        "prev_hash": "0" * 64,
        "line_hash": "f" * 64,
        "request_sha256": None,
        "response_sha256": None,
        "tool": None,
        "args": None,
        "result_sha256": None,
        "summary": None,
        "state": "start",
        "detail": None,
    }
    io.path_of("agent_trace", run_dir).write_bytes(json.dumps(line).encode("utf-8") + b"\n")
    _relist(run_dir, "agent_trace.jsonl")  # listed, so the refusal comes from the chain itself
    with pytest.raises(ChainBroken):
        _receipt("synth-01", run_dir)


def test_non_empty_trace_gives_its_head(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    head = _trace(run_dir, "start", "done")
    _relist(run_dir, "agent_trace.jsonl")
    assert head is not None and _receipt("synth-01", run_dir).predicate.agent_trace_head == head


def test_trace_not_in_the_manifest_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    _trace(run_dir, "start")  # its head would go into the receipt without a manifest hash
    with pytest.raises(ContractValidationError, match=r"agent_trace\.jsonl"):
        _receipt("synth-01", run_dir)


def test_trace_changed_after_the_manifest_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    _trace(run_dir, "start")
    _relist(run_dir, "agent_trace.jsonl")
    _trace(run_dir, "start", "done")  # a valid chain, but not the one the manifest hashed
    with pytest.raises(ContractValidationError, match="changed after the manifest"):
        _receipt("synth-01", run_dir)


def test_card_for_another_verdict_is_refused(tmp_path: Path) -> None:
    run_dir = _run_dir("synth-01", tmp_path)
    raw = json.loads(io.path_of("card", run_dir).read_text(encoding="utf-8"))
    raw["verdict_hash"] = "0" * 64
    io.path_of("card", run_dir).write_bytes(canonical_json(raw))
    _relist(run_dir, "card.json")
    with pytest.raises(ContractValidationError, match="card is for verdict"):
        _receipt("synth-01", run_dir)


# --- optional signing (10 §3.8 step 6) ---------------------------------------------------------
SIGNING = {"causivra.signing.enabled": True}
SEED, KEY_ID = bytes(range(32)), bytes.fromhex("0123456789abcdef")


def _signed(run_dir: Path, overrides: Mapping[str, object]) -> EngineResult:
    ctx = make_context("causivra", run_dir, phase="receipt", overrides=overrides)
    result = api.run(ctx)
    assert result.status == "ok"
    return result


def test_signing_is_off_by_default_and_outside_the_lock(tmp_path: Path) -> None:
    """The signing subtree is environment: enabling it changes neither the lock nor the run id."""
    plain = resolve_config({}, config_dir=CONFIG, ai_mode="off")
    signing = resolve_config(SIGNING, config_dir=CONFIG, ai_mode="off")
    assert plain.lock_bytes() == signing.lock_bytes() and b'"signing"' not in plain.lock_bytes()
    assert SigningSettings.from_mapping(plain.environment["causivra.signing"]) == SigningSettings()
    assert SigningSettings.from_mapping(signing.environment["causivra.signing"]).enabled
    run_dir = _run_dir("synth-01", tmp_path)
    result = _signed(run_dir, {})
    assert not (run_dir / SIGNATURE_FILE).exists() and result.notes == ()


def test_a_signed_receipt_is_byte_identical_and_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = SecretKey.from_seed(SEED, KEY_ID)
    key_file = tmp_path / "keys" / "veyltrace.key"
    key_file.parent.mkdir()
    key_file.write_bytes(key.to_text().encode("ascii"))
    monkeypatch.setenv(SECRET_KEY_ENV, str(key_file))
    unsigned = _run_dir("synth-01", tmp_path / "a")
    _signed(unsigned, {})
    signed = _run_dir("synth-01", tmp_path / "b")
    result = _signed(signed, SIGNING)
    receipt = io.path_of("receipt", signed).read_bytes()
    assert receipt == io.path_of("receipt", unsigned).read_bytes()
    signature = (signed / SIGNATURE_FILE).read_text(encoding="ascii")
    assert dict(result.outputs)[SIGNATURE_FILE] == sha256_file(signed / SIGNATURE_FILE)
    comment = verify(receipt, signature, key.public_key())
    assert comment.startswith("file:receipt.json\thashed\trun_id:")
    assert result.notes == (f"receipt signed with minisign key {key.key_id_hex}",)


@pytest.mark.parametrize("key_text", [None, "not a key\n"])
def test_signing_without_a_usable_key_leaves_the_receipt_unsigned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_text: str | None
) -> None:
    """10 §6: a missing or unusable key never blocks the receipt."""
    if key_text is None:
        monkeypatch.delenv(SECRET_KEY_ENV, raising=False)
    else:
        (tmp_path / "bad.key").write_text(key_text, encoding="ascii")
        monkeypatch.setenv(SECRET_KEY_ENV, str(tmp_path / "bad.key"))
    run_dir = _run_dir("synth-01", tmp_path / "run")
    result = _signed(run_dir, SIGNING)
    assert io.path_of("receipt", run_dir).is_file() and not (run_dir / SIGNATURE_FILE).exists()
    assert len(result.notes) == 1 and result.notes[0].startswith("receipt unsigned")


@pytest.mark.parametrize(
    ("raw", "match"),
    [("yes", "mapping"), ({"enabled": "yes"}, "true or false"), ({"public_key_path": ""}, "non-empty"),
     ({"enabled": True, "key": 1}, "unknown keys")],
)  # fmt: skip
def test_bad_signing_settings_are_config_errors(raw: object, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        SigningSettings.from_mapping(raw)
