"""`veyltrace replay` (10 §3.9): every exit code on real synth runs, AI off and with a recording."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from veyltrace_causivra.replay import _card_difference, configured_public_key, main, replay
from veyltrace_causivra.signing import SecretKey, sign
from veyltrace_contracts import models
from veyltrace_core import io
from veyltrace_core.canonical import canonical_json
from veyltrace_core.config import CONFIG_DIR_ENV, data_root
from veyltrace_core.errors import CassetteMiss, ReplayExit, StepFailed
from veyltrace_core.hashing import sha256_file
from veyltrace_core.ids import AIMode, case_id
from veyltrace_core.pipeline import env_info, run_case
from veyltrace_core.testing import FIXTURE_CODE_COMMIT, repo_root

CONFIG = repo_root() / "config"


def _run(root: Path, ai_mode: Any, overrides: dict[str, Any]) -> Path:
    summary = run_case(
        "synth", case_id("synth-01"), ai_mode, overrides,
        runs_root=root, config_dir=CONFIG, code_commit=FIXTURE_CODE_COMMIT,
    )  # fmt: skip
    assert summary.outcome == "ok", (summary.failed_step, summary.reason)
    return summary.run_dir


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("replay") / "runs"
    return {"off": _run(root, "off", {}), "record": _run(root, "record", {"llm.provider": "fake"})}


@pytest.fixture
def copy(runs: dict[str, Path], tmp_path: Path) -> Path:
    """A run dir the test may damage."""
    target = tmp_path / "run"
    shutil.copytree(runs["off"], target)
    return target


def _edit_receipt(run_dir: Path, **predicate: Any) -> None:
    path = run_dir / "receipt.json"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    receipt["predicate"].update(predicate)
    path.write_bytes(canonical_json(receipt) + b"\n")


@pytest.mark.parametrize("mode", ["off", "record"])
def test_a_fresh_run_replays(runs: dict[str, Path], mode: str) -> None:
    report = replay(runs[mode] / "receipt.json")
    assert report.exit_code == ReplayExit.OK, report.as_json()
    assert report.hashes["verdict_hash"]["expected"] == report.hashes["verdict_hash"]["actual"]
    if mode == "record":  # the recorded failed brief call replays from the cassette
        assert report.hashes["agent_trace_head"]["actual"] is not None


def test_main_prints_the_report_and_returns_the_exit_code(
    runs: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "report.json"
    assert main([str(runs["off"] / "receipt.json"), "--report", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == json.loads(out.read_text(encoding="utf-8")) and printed["exit_code"] == 0
    assert {c["id"] for c in printed["checks"]} >= {"R1", "R3", "R4", "R5", "R6", "R7", "R8"}
    assert main([str(runs["off"] / "receipt.json"), "--full"]) == ReplayExit.OK


def test_a_malformed_receipt_is_exit_1(copy: Path) -> None:
    (copy / "receipt.json").write_text("{}", encoding="utf-8")
    assert replay(copy / "receipt.json").exit_code == ReplayExit.ERROR


@pytest.mark.parametrize("name", ["alert.json", "verdict.json"])  # a step 0-4 output; the subject
def test_a_changed_file_is_exit_3(copy: Path, name: str) -> None:
    (copy / name).write_bytes((copy / name).read_bytes() + b" ")
    report = replay(copy / "receipt.json")
    assert report.exit_code == ReplayExit.INPUTS_CHANGED and name in report.checks[-1]["detail"]


def test_a_changed_config_lock_is_exit_4(copy: Path) -> None:
    lock = copy / "config.lock.json"
    lock.write_bytes(lock.read_bytes().replace(b'"k_default":6', b'"k_default":5'))
    assert replay(copy / "receipt.json").exit_code == ReplayExit.CONFIG


def test_environment_drift_is_exit_5_unless_allowed(copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = env_info()
    monkeypatch.setattr("veyltrace_causivra.replay.env_info", lambda: {**real, "python": "9.99.0"})
    report = replay(copy / "receipt.json")
    assert report.exit_code == ReplayExit.ENV_DRIFT and report.env_drift[0].startswith("python")
    assert replay(copy / "receipt.json", allow_env_drift=True).exit_code == ReplayExit.OK


def test_a_different_verdict_hash_is_exit_2(copy: Path) -> None:
    _edit_receipt(copy, verdict_hash="0" * 64)
    report = replay(copy / "receipt.json")
    got = report.hashes["verdict_hash"]
    assert report.exit_code == ReplayExit.HASH_MISMATCH and got["expected"] == "0" * 64 != got["actual"]


def test_a_card_only_difference_is_exit_6(copy: Path) -> None:
    _edit_receipt(copy, card_hash="0" * 64)
    assert replay(copy / "receipt.json").exit_code == ReplayExit.NARRATIVE_MISMATCH


def test_a_missing_recording_is_exit_3(runs: dict[str, Path], tmp_path: Path) -> None:
    target = tmp_path / "run"
    shutil.copytree(runs["record"], target)
    shutil.rmtree(target / "cassette")
    assert replay(target / "receipt.json").exit_code == ReplayExit.INPUTS_CHANGED


@pytest.mark.parametrize(("drift", "allow", "code"), [(False, False, 2), (True, False, 5), (True, True, 2)])
def test_a_cassette_miss_in_the_rerun_is_exit_2_after_drift(
    runs: dict[str, Path], monkeypatch: Any, drift: bool, allow: bool, code: int
) -> None:
    real = env_info()
    if drift:  # R9: unallowed drift (5) outranks a cassette miss (2), review of #434
        monkeypatch.setattr("veyltrace_causivra.replay.env_info", lambda: {**real, "python": "9.99.0"})

    def miss(*args: Any, **kwargs: Any) -> Any:  # the step error comes back wrapped, as run_case does
        error = StepFailed("relentra", CassetteMiss("a request the recording never saw"))
        return dataclasses.replace(
            run_case(*args, **kwargs), outcome="failed", failed_step="relentra", error=error
        )

    monkeypatch.setattr("veyltrace_causivra.replay.run_case", miss)
    assert replay(runs["record"] / "receipt.json", allow_env_drift=allow).exit_code == code


def _config_before_narration(tmp_path: Path) -> Path:
    """config/ as locked at results-code-v1: causivra.yaml without the checker and narration keys."""
    target = tmp_path / "config"
    shutil.copytree(CONFIG, target)
    path = target / "causivra.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: text.index("\n# Claim checker")] + "\n", encoding="utf-8")
    return target


@pytest.mark.parametrize("mode", ["off", "record"])
def test_a_receipt_locked_before_narration_replays(tmp_path: Path, mode: AIMode) -> None:
    """#467 review: main must replay results-code-v1 receipts, whose config.lock has no narration."""
    summary = run_case(
        "synth", case_id("synth-01"), mode, {"llm.provider": "fake"} if mode == "record" else {},
        runs_root=tmp_path / "runs", config_dir=_config_before_narration(tmp_path),
        code_commit=FIXTURE_CODE_COMMIT,
    )  # fmt: skip
    assert summary.outcome == "ok", (summary.failed_step, summary.reason)
    assert '"narration"' not in (summary.run_dir / "config.lock.json").read_text(encoding="utf-8")
    report = replay(summary.run_dir / "receipt.json")
    assert report.exit_code == ReplayExit.OK, report.as_json()


def test_a_fake_ai_run_reports_narration_in_run_manifest_ai(runs: dict[str, Path]) -> None:
    """#467 review: the card step's AIManifest reaches run_manifest.ai through the full pipeline."""
    ai = json.loads((runs["record"] / "run_manifest.json").read_text(encoding="utf-8"))["ai"]
    assert ai["provider"] == "fake" and ai["model"] is not None
    assert ai["prompt_sha256"] is not None and ai["schema_sha256"] is not None
    assert (runs["record"] / "cassette" / "narration" / "index.json").is_file()


# --- --full: steps 0-4 from the raw data (10 §3.9 R6) ------------------------------------------
@pytest.mark.parametrize("mode", ["off", "record"])
def test_a_full_replay_regenerates_steps_0_to_4(runs: dict[str, Path], mode: str) -> None:
    report = replay(runs[mode] / "receipt.json", full=True)
    assert report.exit_code == ReplayExit.OK, report.as_json()
    details = [c["detail"] for c in report.checks if c["id"] == "R6"]
    assert "0 raw inputs re-hashed against the dataset; changed: none" in details  # synth is generated
    assert "steps 0-4 regenerated from the raw data are byte-identical" in details
    assert report.first_divergence is None


def test_full_bypasses_the_convert_cache_and_default_replay_does_not(
    runs: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return run_case(*args, **kwargs)

    monkeypatch.setattr("veyltrace_causivra.replay.run_case", spy)
    assert replay(runs["off"] / "receipt.json").exit_code == ReplayExit.OK
    assert [(c["from_step"], c.get("convert_cache", True)) for c in calls] == [("faultloom", True)]
    assert calls[0]["reuse_dir"] == runs["off"]
    calls.clear()
    assert replay(runs["off"] / "receipt.json", full=True).exit_code == ReplayExit.OK
    steps = [(c["from_step"], c["to_step"], c.get("convert_cache", True), c.get("reuse_dir")) for c in calls]
    assert steps == [("infralume", "causalith", False, None), ("faultloom", "causivra.card", True, None)]


Row = tuple[
    int, str, str, str, str, str | None
]  # telemetry.events: t_ns, entity, kind, source, detail, actor
OVERLAY = "overlays/replay/events.parquet"


def _overlay(rows: list[Row]) -> Path:
    schema = io.arrow_schema("telemetry.events")
    cols = list(zip(*rows, strict=True)) if rows else [[]] * len(schema.names)
    path = data_root() / OVERLAY
    io.write_path(
        "telemetry.events", pa.table(dict(zip(schema.names, cols, strict=True)), schema=schema), path
    )
    return path


def test_a_changed_raw_input_is_exit_3_only_with_full(tmp_path: Path) -> None:
    """The stored outputs still match the record, so only --full sees that a raw file changed."""
    _overlay([])
    run_dir = _run(tmp_path / "runs", "off", {"infralume.events.overlay_path": OVERLAY})
    manifest = io.read_model("case_manifest", run_dir, models.CaseManifest)
    assert [i.name for i in manifest.inputs] == ["overlay/events.parquet"]
    assert replay(run_dir / "receipt.json", full=True).exit_code == ReplayExit.OK
    path = _overlay([(manifest.data_start_ns, "cart", "deploy", "k8s", "{}", "ci")])
    assert replay(run_dir / "receipt.json").exit_code == ReplayExit.OK
    report = replay(run_dir / "receipt.json", full=True)
    assert report.exit_code == ReplayExit.INPUTS_CHANGED, report.as_json()
    changed = "1 raw inputs re-hashed against the dataset; changed: ['overlay/events.parquet']"
    assert report.checks[-1] == {"id": "R6", "ok": False, "detail": changed}
    path.unlink()  # Infralume's own error decides: an overlay the locked config names is a ConfigError
    gone = replay(run_dir / "receipt.json", full=True)
    assert (
        gone.exit_code == ReplayExit.CONFIG and "overlays/replay/events.parquet" in gone.checks[-1]["detail"]
    )


@pytest.mark.parametrize(("drift", "allow", "code"), [(False, False, 3), (True, False, 5), (True, True, 0)])
def test_a_regenerated_output_that_differs_is_3_or_drift(
    runs: dict[str, Path], monkeypatch: pytest.MonkeyPatch, drift: bool, allow: bool, code: int
) -> None:
    """03 §1: a regenerated file that differs is a mismatch, unless environment drift explains it."""
    real = env_info()
    if drift:
        drifted = {**real, "libs": {**real["libs"], "pyarrow": "0.0.0"}}
        monkeypatch.setattr("veyltrace_causivra.replay.env_info", lambda: drifted)

    def regenerate_differently(*args: Any, **kwargs: Any) -> Any:
        summary = run_case(*args, **kwargs)
        if kwargs["from_step"] == "infralume":  # stands in for a reader or writer that changed
            alert = kwargs["out_dir"] / "alert.json"
            alert.write_bytes(alert.read_bytes() + b" ")
            outputs = tuple((n, sha256_file(kwargs["out_dir"] / n)) for n, _ in summary.outputs)
            return dataclasses.replace(summary, outputs=outputs)
        return summary

    monkeypatch.setattr("veyltrace_causivra.replay.run_case", regenerate_differently)
    report = replay(runs["off"] / "receipt.json", full=True, allow_env_drift=allow)
    assert report.exit_code == code, report.as_json()
    assert report.first_divergence == "alert.json"


# --- R2: optional minisign signature (10 §3.9) -------------------------------------------------
KEY = SecretKey.from_seed(bytes(range(32)), bytes.fromhex("0123456789abcdef"))


def _sign_copy(copy: Path, tmp_path: Path, data: bytes | None = None) -> Path:
    """Sign the copy's receipt (or other bytes) and return the public key file."""
    receipt = copy / "receipt.json"
    signed = receipt.read_bytes() if data is None else data
    text = sign(signed, KEY, trusted_comment="file:receipt.json\thashed", untrusted_comment="test")
    (copy / "receipt.json.minisig").write_bytes(text.encode("ascii"))
    public = tmp_path / "veyltrace.pub"
    public.write_bytes(KEY.public_key().to_text().encode("ascii"))
    return public


def test_a_signature_is_verified_with_a_public_key(copy: Path, tmp_path: Path) -> None:
    public = _sign_copy(copy, tmp_path)
    report = replay(copy / "receipt.json", public_key=public)
    assert report.exit_code == ReplayExit.OK
    assert report.checks[1]["detail"].startswith(f"signature verified with minisign key {KEY.key_id_hex}")
    unchecked = replay(copy / "receipt.json")  # the repository config names no public key
    assert unchecked.checks[1]["detail"] == "signature present, no public key configured"
    assert main([str(copy / "receipt.json"), "--public-key", str(public)]) == ReplayExit.OK


def test_a_bad_signature_is_exit_3_and_a_bad_key_exit_4(copy: Path, tmp_path: Path) -> None:
    public = _sign_copy(copy, tmp_path, data=b"another receipt")
    report = replay(copy / "receipt.json", public_key=public)
    assert report.exit_code == ReplayExit.INPUTS_CHANGED and report.checks[-1]["id"] == "R2"
    assert replay(copy / "receipt.json", public_key=tmp_path / "missing.pub").exit_code == ReplayExit.CONFIG


def test_a_missing_signature_fails_when_a_public_key_is_given(copy: Path, tmp_path: Path) -> None:
    """Final review of #679: deleting receipt.json.minisig must not pass `--public-key`."""
    public = _sign_copy(copy, tmp_path)
    (copy / "receipt.json.minisig").unlink()
    report = replay(copy / "receipt.json", public_key=public)
    assert report.exit_code == ReplayExit.INPUTS_CHANGED and report.checks[-1]["id"] == "R2"
    assert "asks for a signed receipt" in report.checks[-1]["detail"]
    assert main([str(copy / "receipt.json"), "--public-key", str(public)]) == ReplayExit.INPUTS_CHANGED
    assert replay(copy / "receipt.json").exit_code == ReplayExit.OK  # no key asked for: "unsigned"


def test_the_public_key_comes_from_the_verifiers_config(tmp_path: Path) -> None:
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    path = config / "causivra.yaml"
    text = path.read_text(encoding="utf-8")
    assert "public_key_path: null" in text
    path.write_text(text.replace("public_key_path: null", "public_key_path: keys/v.pub"), encoding="utf-8")
    assert configured_public_key(config) == tmp_path / "keys" / "v.pub"
    assert configured_public_key(CONFIG) is None


def test_an_unsigned_receipt_never_reads_the_verifiers_config(
    copy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#679 review: a stale or malformed causivra.yaml only matters when a signature is present."""
    config = tmp_path / "config"
    config.mkdir()
    shutil.copy(CONFIG / "core.yaml", config / "core.yaml")
    (config / "causivra.yaml").write_bytes(b"signing: [not, a, mapping]\n")
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config))
    assert replay(copy / "receipt.json").exit_code == ReplayExit.OK
    _sign_copy(copy, tmp_path)
    report = replay(copy / "receipt.json")
    assert report.exit_code == ReplayExit.CONFIG and report.checks[-1]["id"] == "R2"


# --- exit 6 detail: which card fields changed (10 §3.9 "Narrative-only mismatch") ---------------
DETERMINISTIC = (
    "card fields differ: narrative none; deterministic ['title'] (template or playbook code changed)"
)


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("summary", [], "card fields differ: narrative ['summary']; deterministic none"),
        ("title", "another title", DETERMINISTIC),
    ],
)
def test_a_narrative_mismatch_names_the_card_fields(
    runs: dict[str, Path], tmp_path: Path, field: str, value: Any, expected: str
) -> None:
    manifest = io.read_model("run_manifest", runs["off"], models.RunManifest)
    card: dict[str, Any] = json.loads((runs["off"] / "card.json").read_text(encoding="utf-8"))
    (tmp_path / "card.json").write_bytes(canonical_json({**card, field: value}))
    assert _card_difference(manifest, runs["off"], tmp_path) == expected


def test_a_receipt_card_hash_edit_says_the_card_reproduced(copy: Path) -> None:
    _edit_receipt(copy, card_hash="0" * 64)
    report = replay(copy / "receipt.json")
    assert report.exit_code == ReplayExit.NARRATIVE_MISMATCH
    assert "card.json reproduced" in report.checks[-1]["detail"]
