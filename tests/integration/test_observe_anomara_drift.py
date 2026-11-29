"""scripts/observe/anomara_drift.py (#256 item 3): byte drift is reported, drift beyond the agreed
claim fails, and the committed synth goldens regenerate within the claim on this machine."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "observe" / "anomara_drift.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("veyltrace_anomara_drift", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("veyltrace_anomara_drift", module)
    spec.loader.exec_module(module)
    return module


drift = _load()
#: #256's example row: the committed value and the one an arm64 Mac wrote.
COMMITTED, ARM64 = 0.02879857474500592, 0.028798574745004933


def _anomalies(path: Path, score: float, detector: str = "bocpd") -> Path:
    table = pa.table(
        {"series_id": ["cart|cart-1|latency_p99|metrics"], "detector": [detector], "score": [score]}
    )
    pq.write_table(table, path)
    return path


def test_identical_files_pass(tmp_path: Path) -> None:
    a = _anomalies(tmp_path / "a.parquet", COMMITTED)
    report = drift.compare("synth-01", "anomalies.parquet", a, a)
    assert report.identical and not report.beyond


def test_last_digit_drift_is_reported_not_failed(tmp_path: Path) -> None:
    report = drift.compare(
        "synth-01", "anomalies.parquet",
        _anomalies(tmp_path / "a.parquet", COMMITTED), _anomalies(tmp_path / "b.parquet", ARM64),
    )  # fmt: skip
    assert not report.identical and not report.beyond
    assert report.drift_values == 1 and 1e-14 < report.max_rel < drift.CLAIM_RTOL
    assert "cart|cart-1|latency_p99|metrics|bocpd score" in report.examples[0]


@pytest.mark.parametrize(
    ("new", "detector"), [(COMMITTED * (1 + 1e-9), "bocpd"), (COMMITTED, "robust_z"), (float("nan"), "bocpd")]
)
def test_beyond_the_claim_fails(tmp_path: Path, new: float, detector: str) -> None:
    report = drift.compare(
        "synth-01", "anomalies.parquet",
        _anomalies(tmp_path / "a.parquet", COMMITTED), _anomalies(tmp_path / "b.parquet", new, detector),
    )  # fmt: skip
    assert report.beyond


def test_json_numbers_use_the_same_rule(tmp_path: Path) -> None:
    old, new = tmp_path / "a.json", tmp_path / "b.json"
    old.write_text(json.dumps({"t_onset_ns": 5, "x": [COMMITTED]}), encoding="utf-8")
    new.write_text(json.dumps({"t_onset_ns": 5, "x": [ARM64]}), encoding="utf-8")
    assert not drift.compare("synth-01", "onsets.json", old, new).beyond
    new.write_text(json.dumps({"t_onset_ns": 6, "x": [COMMITTED]}), encoding="utf-8")
    assert drift.compare("synth-01", "onsets.json", old, new).beyond


def test_committed_goldens_regenerate_within_the_claim() -> None:
    reports = drift.check_case("synth-01")
    assert not isinstance(reports, str), reports
    assert {r.rel for r in reports} >= {"anomalies.parquet", "onsets.json"}
    assert all(not r.beyond for r in reports), [r.beyond[:3] for r in reports]
