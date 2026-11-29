"""Tests of the optional TSFM plugin (03-anomara §3.9; O-10): config, pinned weights, the score,
the engine wiring with a fake model, laziness, and a two-run check of the real model.

None of these needs torch: a fake model module stands in for Chronos-Bolt. Two tests need the `tsfm`
extra and are skipped without it: a loader smoke test on a randomly initialised local Chronos-Bolt
(no weights needed), and a real-model test that also needs VEYLTRACE_TSFM_WEIGHTS to name a
Chronos-Bolt-tiny folder as a relative path under VEYLTRACE_DATA (weights are never downloaded or
committed).
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tomllib
import types
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from veyltrace_anomara.api import DETECTORS, TSFM, run
from veyltrace_anomara.settings import NS_PER_S, RobustZConfig, TsfmConfig, anomara_config
from veyltrace_anomara.tsfm import (
    GAUSS_10_90_WIDTH,
    MODELS_PACKAGE,
    Forecaster,
    TsfmModel,
    load_model,
    tsfm_score,
    weights_digest,
)
from veyltrace_core import io
from veyltrace_core.config import DATA_ENV, data_path, load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.testing import make_context, repo_root

PACKAGE = Path(__file__).resolve().parents[1]
FAKE = "fake-flat"
REAL_WEIGHTS_ENV = "VEYLTRACE_TSFM_WEIGHTS"


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw(v) for v in value]
    return value


SECTION: dict[str, Any] = _thaw(load_section_file("anomara"))
RZ = anomara_config(SECTION).robust_z


def _tsfm_section(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True,
        "model": "chronos-bolt-tiny",
        "weights_path": "tsfm/chronos-bolt-tiny",
        "weights_sha256": "0" * 64,
        "max_context": 512,
    }
    return base | changes


# --- config -----------------------------------------------------------------------------------


def test_the_default_config_has_no_tsfm_section_so_the_plugin_is_off() -> None:
    assert "tsfm" not in SECTION
    assert anomara_config(SECTION).tsfm is None


def test_a_full_tsfm_section_parses() -> None:
    cfg = anomara_config(SECTION | {"tsfm": _tsfm_section()}).tsfm
    assert cfg == TsfmConfig(True, "chronos-bolt-tiny", "tsfm/chronos-bolt-tiny", "0" * 64, 512)


def test_a_disabled_section_may_leave_the_weights_unset() -> None:
    off = _tsfm_section(enabled=False, weights_path=None, weights_sha256=None)
    cfg = anomara_config(SECTION | {"tsfm": off}).tsfm
    assert cfg is not None and not cfg.enabled


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"weights_path": None}, "needs weights_path"),
        ({"weights_sha256": None}, "needs weights_path"),
        ({"weights_sha256": "ABC"}, "64 lower-case hex"),
        ({"model": "Chronos Bolt"}, "lower-case model name"),
        ({"enabled": "yes"}, "true or false"),
        ({"max_context": 0}, "integer >= 1"),
        ({"threshold": 3.0}, "unknown \\['threshold'\\]"),
    ],
)
def test_invalid_tsfm_sections_are_config_errors(changes: dict[str, Any], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        anomara_config(SECTION | {"tsfm": _tsfm_section(**changes)})


def test_a_missing_tsfm_key_is_a_config_error() -> None:
    section = _tsfm_section()
    del section["max_context"]
    with pytest.raises(ConfigError, match="missing \\['max_context'\\]"):
        anomara_config(SECTION | {"tsfm": section})


# --- pinned weights ---------------------------------------------------------------------------


def test_weights_digest_of_a_file_is_its_sha256(tmp_path: Path) -> None:
    f = tmp_path / "w.bin"
    f.write_bytes(b"weights")
    assert weights_digest(f) == hashlib.sha256(b"weights").hexdigest()


def test_weights_digest_of_a_folder_depends_on_names_and_bytes_not_listing_order(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root, order in (
        (a, ("config.json", "sub/model.safetensors")),
        (b, ("sub/model.safetensors", "config.json")),
    ):
        for rel in order:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(rel.encode())
    assert weights_digest(a) == weights_digest(b)
    (b / "config.json").write_bytes(b"changed")
    assert weights_digest(a) != weights_digest(b)


def test_weights_digest_of_a_missing_path_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="neither a file nor a folder"):
        weights_digest(tmp_path / "absent")


class _FlatForecaster:
    """q50 = last observed context value, a fixed 10–90% band of ±GAUSS/2 (sigma = 1)."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def quantiles(self, context: Any, horizon: int) -> Any:
        self.calls.append((int(context.size), horizon))
        finite = context[np.isfinite(context)]
        level = float(finite[-1])
        half = GAUSS_10_90_WIDTH / 2.0
        return np.array([[level - half] * horizon, [level] * horizon, [level + half] * horizon])


def _register_fake(monkeypatch: pytest.MonkeyPatch, name: str = FAKE, model_name: str | None = None) -> None:
    """Put a model module `veyltrace_anomara.tsfm.<name>` in sys.modules (the real resolution path)."""
    module = types.ModuleType(f"{MODELS_PACKAGE}.{name.replace('-', '_')}")
    loader: Callable[[Path], Forecaster] = lambda _path: _FlatForecaster()  # noqa: E731 - a one-line fake
    module.__dict__["MODEL"] = TsfmModel(name=model_name or name, load=loader)
    monkeypatch.setitem(sys.modules, module.__name__, module)


def _weights(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """Fake weights at `tsfm/fake` under a data root in tmp_path: (weights_path, weights_sha256)."""
    root = tmp_path / "data"
    folder = root / "tsfm" / "fake"
    folder.mkdir(parents=True)
    (folder / "model.bin").write_bytes(b"fake weights")
    monkeypatch.setenv(DATA_ENV, str(root))
    return "tsfm/fake", weights_digest(folder)


def test_load_model_checks_the_pinned_digest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _register_fake(monkeypatch)
    path, digest = _weights(tmp_path, monkeypatch)
    assert isinstance(load_model(TsfmConfig(True, FAKE, path, digest, 8)), _FlatForecaster)
    with pytest.raises(ConfigError, match="hashes to"):
        load_model(TsfmConfig(True, FAKE, path, "f" * 64, 8))
    with pytest.raises(ConfigError, match="does not exist"):
        load_model(TsfmConfig(True, FAKE, "tsfm/absent", digest, 8))


def test_load_model_rejects_unknown_and_misnamed_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path, digest = _weights(tmp_path, monkeypatch)
    with pytest.raises(ConfigError, match="no such model module"):
        load_model(TsfmConfig(True, "no-such-model", path, digest, 8))
    _register_fake(monkeypatch, "fake-misnamed", model_name="other")
    with pytest.raises(ConfigError, match="must be a TsfmModel named"):
        load_model(TsfmConfig(True, "fake-misnamed", path, digest, 8))
    with pytest.raises(ConfigError, match=r"needs tsfm.enabled"):
        load_model(TsfmConfig(False, FAKE, path, digest, 8))


def test_every_registered_model_entry_point_resolves_to_its_module() -> None:
    pyproject = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))
    models = pyproject["project"]["entry-points"]["veyltrace.tsfm_models"]
    assert models == {"chronos-bolt-tiny": "veyltrace_anomara.tsfm.chronos_bolt_tiny:MODEL"}
    for name, target in models.items():
        module_name, attr = target.split(":")
        assert module_name == f"{MODELS_PACKAGE}.{name.replace('-', '_')}"
        model = getattr(importlib.import_module(module_name), attr)  # imports no torch (lazy)
        assert isinstance(model, TsfmModel) and model.name == name


# --- the score --------------------------------------------------------------------------------

STEP = 10 * NS_PER_S
BASELINE = (0, 300 * NS_PER_S)
INCIDENT = (300 * NS_PER_S, 600 * NS_PER_S)


def _series(values: list[float]) -> tuple[Any, Any]:
    t = np.arange(len(values), dtype=np.int64) * STEP
    return t, np.asarray(values, dtype=np.float64)


def _rz(**changes: Any) -> RobustZConfig:
    return RobustZConfig(**({f: getattr(RZ, f) for f in RZ.__dataclass_fields__} | changes))


def test_a_persistent_step_scores_up_from_its_first_bucket() -> None:
    t, x = _series([1.0] * 30 + [1.0] * 5 + [10.0] * 25)
    fc = _FlatForecaster()
    score = tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, fc, 512)
    # sigma = 1 from the band; the floor max(ε, 2% of |median 1|) = 0.02 does not bind.
    assert score.score == pytest.approx(9.0) and score.direction == "up"
    assert score.onset_ns == 350 * NS_PER_S and score.above_threshold
    assert score.score_norm == math.log1p(score.score) and score.threshold == RZ.threshold
    assert fc.calls == [(30, 30)]


def test_one_spike_does_not_persist_and_scores_flat() -> None:
    t, x = _series([1.0] * 40 + [50.0] + [1.0] * 19)
    score = tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, _FlatForecaster(), 512)
    assert (score.score, score.direction, score.onset_ns) == (0.0, "flat", None)


def test_the_context_is_capped_and_a_gap_between_windows_is_forecast_then_skipped() -> None:
    t, x = _series([2.0] * 60)
    fc = _FlatForecaster()
    tsfm_score(t, x, (0, 200 * NS_PER_S), INCIDENT, STEP, 1e-6, RZ, fc, 8)
    assert fc.calls == [(8, 40)]  # 10 gap buckets + 30 incident buckets


def test_a_short_baseline_or_no_incident_point_is_flat_without_calling_the_model() -> None:
    fc = _FlatForecaster()
    t, x = _series([1.0] * 3)
    assert tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, fc, 512).direction == "flat"
    t, x = _series([1.0] * 30)
    assert tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, fc, 512).direction == "flat"
    assert fc.calls == []


def test_the_scale_floor_binds_when_the_band_collapses() -> None:
    class Zero:
        def quantiles(self, context: Any, horizon: int) -> Any:
            return np.zeros((3, horizon))

    t, x = _series([100.0] * 30 + [104.0] * 30)
    score = tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, Zero(), 512)
    assert score.score == pytest.approx(104.0 / 2.0)  # floor = 2% of |median 100| = 2


def test_a_malformed_forecast_is_an_error() -> None:
    class Bad:
        def quantiles(self, context: Any, horizon: int) -> Any:
            return np.zeros((2, horizon))

    t, x = _series([1.0] * 60)
    with pytest.raises(ValueError, match="finite \\(3, 30\\) quantiles"):
        tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, Bad(), 512)


# --- the engine wiring ------------------------------------------------------------------------


def _handmade_run_dir(tmp_path: Path) -> Path:
    """The hand-made case's inputs, built by test_handmade's own helper."""
    spec = importlib.util.spec_from_file_location(
        "anomara_test_handmade", PACKAGE / "tests" / "test_handmade.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    return module._run_dir("anomara-run", run_dir)


def _config_with_tsfm(tmp_path: Path, path: str, digest: str) -> Path:
    config_dir = tmp_path / "config"
    shutil.copytree(repo_root() / "config", config_dir)
    block = (
        "\ntsfm:\n  enabled: true\n  model: fake-flat\n"
        f"  weights_path: {json.dumps(path)}\n  weights_sha256: {digest}\n  max_context: 512\n"
    )
    anomara = config_dir / "anomara.yaml"
    anomara.write_bytes(anomara.read_bytes() + block.encode("utf-8"))
    return config_dir


def _detector_rows(run_dir: Path) -> list[dict[str, Any]]:
    return io.read_table("anomalies", run_dir, validate=True).to_pylist()


def test_enabled_plugin_adds_one_tsfm_row_per_series_and_is_stable_across_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _register_fake(monkeypatch)
    path, digest = _weights(tmp_path, monkeypatch)
    config_dir = _config_with_tsfm(tmp_path, path, digest)

    default_dir = _handmade_run_dir(tmp_path / "default")
    run(make_context("anomara", default_dir, dataset="handmade"))
    default_rows = _detector_rows(default_dir)
    assert {r["detector"] for r in default_rows} == set(DETECTORS)

    outputs: list[bytes] = []
    for k in range(2):  # the plugin's own two-run determinism check (03-anomara §5)
        run_dir = _handmade_run_dir(tmp_path / f"on{k}")
        assert run(make_context("anomara", run_dir, dataset="handmade", config_dir=config_dir)).status == "ok"
        outputs.append(io.path_of("anomalies", run_dir).read_bytes())
        rows = _detector_rows(run_dir)
        tsfm = [r for r in rows if r["detector"] == TSFM]
        assert len(tsfm) == len({r["series_id"] for r in default_rows})
        assert [r for r in rows if r["detector"] != TSFM] == default_rows  # the other rows are unchanged
        assert io.path_of("onsets", run_dir).read_bytes() == io.path_of("onsets", default_dir).read_bytes()
    assert outputs[0] == outputs[1]
    by_id = {r["series_id"]: r for r in _detector_rows(tmp_path / "on0" / "run") if r["detector"] == TSFM}
    assert by_id["checkout|checkout|cpu|metrics"]["above_threshold"] is True


def test_importing_the_engine_and_the_model_module_loads_no_torch() -> None:
    probe = (
        "import sys, veyltrace_anomara.api, veyltrace_anomara.tsfm.chronos_bolt_tiny\n"
        "bad = sorted(m for m in ('torch', 'transformers', 'chronos') if m in sys.modules)\n"
        "print(','.join(bad))\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == ""


# --- the real model (optional extra and local weights) ----------------------------------------


def _real_weights() -> str:
    for module in ("torch", "chronos"):
        if importlib.util.find_spec(module) is None:
            pytest.skip(f"the tsfm extra is not installed ({module} missing): uv sync --extra tsfm")
    raw = os.environ.get(REAL_WEIGHTS_ENV)
    if not raw:
        pytest.skip(f"set {REAL_WEIGHTS_ENV} to a Chronos-Bolt-tiny folder under VEYLTRACE_DATA (relative)")
    return raw


def test_the_real_model_scores_a_step_and_gives_the_same_score_twice() -> None:
    weights = _real_weights()
    cfg = TsfmConfig(True, "chronos-bolt-tiny", weights, weights_digest(data_path(weights)), 512)
    t, x = _series([1.0, 1.1, 0.9, 1.0, 1.05, 0.95] * 5 + [1.0] * 5 + [10.0] * 25)
    scores = [
        tsfm_score(t, x, BASELINE, INCIDENT, STEP, 1e-6, RZ, load_model(cfg), cfg.max_context)
        for _ in range(2)
    ]
    assert scores[0] == scores[1]
    assert scores[0].direction == "up" and scores[0].above_threshold


def _tiny_chronos_bolt(folder: Path) -> None:
    """Save a randomly initialised two-layer Chronos-Bolt under `folder`: the real loader, pipeline
    and output shape without downloading weights (its forecasts mean nothing)."""
    torch: Any = importlib.import_module("torch")
    transformers: Any = importlib.import_module("transformers")
    bolt: Any = importlib.import_module("chronos.chronos_bolt")
    config = transformers.T5Config(
        d_model=16, d_kv=8, d_ff=32, num_layers=2, num_decoder_layers=2, num_heads=2,
        dense_act_fn="relu", is_gated_act=False, feed_forward_proj="relu", vocab_size=1,
        decoder_start_token_id=0, pad_token_id=0, eos_token_id=1,
    )  # fmt: skip
    config.chronos_pipeline_class = "ChronosBoltPipeline"
    config.chronos_config = {
        "context_length": 64, "prediction_length": 16, "input_patch_size": 16,
        "input_patch_stride": 16, "quantiles": [0.1, 0.5, 0.9], "use_reg_token": True,
    }  # fmt: skip
    torch.manual_seed(0)
    bolt.ChronosBoltModelForForecasting(config).save_pretrained(str(folder))


def test_the_real_loader_loads_a_local_chronos_bolt_and_restores_torch_state(tmp_path: Path) -> None:
    """Smoke test of the locked chronos/transformers versions: the from_pretrained kwargs, the
    (batch, horizon, levels) quantile shape, and process-wide torch state left as it was."""
    for module in ("torch", "chronos"):
        if importlib.util.find_spec(module) is None:
            pytest.skip(f"the tsfm extra is not installed ({module} missing): uv sync --extra tsfm")
    torch: Any = importlib.import_module("torch")
    from veyltrace_anomara.tsfm import chronos_bolt_tiny

    _tiny_chronos_bolt(tmp_path / "bolt")
    before = (torch.get_num_threads(), torch.are_deterministic_algorithms_enabled())
    forecaster = chronos_bolt_tiny.MODEL.load(tmp_path / "bolt")
    context = np.array([1.0, 1.1, np.nan, 0.9] * 10, dtype=np.float64)
    first, second = forecaster.quantiles(context, 12), forecaster.quantiles(context, 12)
    assert first.shape == (3, 12) and first.dtype == np.float64 and np.isfinite(first).all()
    assert np.array_equal(first, second)
    assert (torch.get_num_threads(), torch.are_deterministic_algorithms_enabled()) == before
