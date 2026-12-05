"""The opt-in portable path of Anomara's detectors on synth-01 (#256).

The digest below was recorded on macOS arm64. The portable path uses only basic IEEE operations, so
every machine must reproduce it; a failure of `test_portable_scores_are_the_recorded_bits` on
another platform means something outside `veyltrace_anomara.portable` still depends on the machine.
The default path is not touched: its goldens are the existing fixtures.
"""

from __future__ import annotations

import hashlib
import struct
from functools import partial
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from veyltrace_anomara import api
from veyltrace_core import cli
from veyltrace_core.pipeline import run_case

# sha256 over "series_id|detector|score bits|score_norm bits" of synth-01, sorted (macOS arm64, 4 Dec 2026)
PORTABLE_SYNTH_01 = "898b24cf4f8ad6982cfff6b9359b43b87d6ba32c4eaaf4e923cb495f86cc2847"


def _digest(path: Path) -> tuple[str, list[dict[str, Any]]]:
    rows = sorted(pq.read_table(path).to_pylist(), key=lambda r: (r["series_id"], r["detector"]))
    h = hashlib.sha256()
    for r in rows:
        bits = [struct.unpack("<q", struct.pack("<d", r[f]))[0] for f in ("score", "score_norm")]
        h.update(f"{r['series_id']}|{r['detector']}|{bits[0]}|{bits[1]}\n".encode())
    return h.hexdigest(), rows


def _portable_run(monkeypatch: pytest.MonkeyPatch, runs_root: Path) -> Path:
    for name in ("robust_z", "nsigma", "silence", "bocpd"):
        monkeypatch.setattr(api, name, partial(getattr(api, name), portable=True))
    summary = run_case("synth", "synth-01", "off", runs_root=runs_root)
    assert summary.outcome == "ok"
    return summary.run_dir / "anomalies.parquet"


def test_portable_scores_are_the_recorded_bits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main(["data", "fetch", "synth"]) == 0
    first, rows = _digest(_portable_run(monkeypatch, tmp_path / "a"))
    second, _ = _digest(_portable_run(monkeypatch, tmp_path / "b"))
    assert first == second  # same bytes run twice
    assert first == PORTABLE_SYNTH_01
    assert len(rows) == 408


def test_portable_scores_stay_close_to_the_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main(["data", "fetch", "synth"]) == 0
    default = run_case("synth", "synth-01", "off", runs_root=tmp_path / "d")
    _, base = _digest(default.run_dir / "anomalies.parquet")
    _, rows = _digest(_portable_run(monkeypatch, tmp_path / "p"))
    for r, b in zip(rows, base, strict=True):
        assert (r["series_id"], r["detector"]) == (b["series_id"], b["detector"])
        assert r["score"] == pytest.approx(b["score"], rel=1e-9, abs=1e-12)
        assert r["score_norm"] == pytest.approx(b["score_norm"], rel=1e-9, abs=1e-12)
        assert (r["onset_ns"], r["direction"], r["above_threshold"]) == (
            b["onset_ns"],
            b["direction"],
            b["above_threshold"],
        )
