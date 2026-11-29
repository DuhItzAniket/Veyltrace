"""veyltrace_stats.nezha_collection (#514): the counts of one run directory, the CSV and summary
shape, the committed manifest's case list, the message when data is absent, and the check that
regeneration uses the frozen run's config. Synthetic run directories only (the synth-01 fixtures);
the real counts need the Nezha data."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from veyltrace_core.config import data_root
from veyltrace_core.testing import fixture_run_dir
from veyltrace_stats import nezha_collection as nc


def test_manifest_lists_one_run_per_case() -> None:
    cases = nc.manifest_cases(nc.results_dir())
    assert len(cases) == len({(c.dataset, c.case_id) for c in cases}) == 101  # 56 OB + 45 TT (01 §3.3)
    assert {c.dataset for c in cases} == {"nezha-ob", "nezha-tt"}
    assert sum(c.run_outcome == "rejected" for c in cases) == 5  # #514 finding 2: empty_window
    assert cases == sorted(cases, key=lambda c: (c.dataset, c.case_id))


def test_counts_of_a_run_directory(tmp_path: Path) -> None:
    run_dir = fixture_run_dir("synth-01", tmp_path, through="anomara")
    counts = nc.count_run(run_dir)
    assert set(counts) == set(nc.COLUMNS[5:])
    n = {k: int(str(v)) for k, v in counts.items() if k.startswith("rz_")}
    assert n["rz_logs"] >= n["rz_logs_tmpl"] + n["rz_logs_log_rate"] and n["rz_traces"] >= n["rz_traces_rps"]
    assert counts["onset_fallback"] == int(counts["onset_method"] == "t_alert_fallback")
    assert counts == nc.count_run(run_dir)  # reading is deterministic


def test_csv_and_summary() -> None:
    ok = {"case_id": "b" * 12, "dataset": "nezha-ob", "run_outcome": "ok", "reason": "", "source": "runs",
          "rz_logs": 5, "rz_logs_tmpl": 4, "rz_logs_log_rate": 1, "rz_traces": 2, "rz_traces_rps": 2,
          "rz_metrics": 0, "silence_rows": 1, "onset_method": "t_alert_fallback", "onset_fallback": 1,
          "metrics_start_s": "-249.000", "logs_start_s": "-69.395", "spans_start_s": "",
          "first_log_onset_s": ""}  # fmt: skip
    rejected = {"case_id": "a" * 12, "dataset": "nezha-ob", "run_outcome": "rejected",
                "reason": "empty_window", "source": "regenerated"}  # fmt: skip
    data = nc.to_csv([ok, rejected])
    assert b"\r" not in data
    rows = list(csv.DictReader(io.StringIO(data.decode())))
    assert [r["case_id"] for r in rows] == ["a" * 12, "b" * 12]  # sorted
    assert list(rows[0]) == list(nc.COLUMNS) and rows[0]["rz_logs"] == ""
    summary = nc.summarise([ok, rejected])["nezha-ob"]
    assert summary == {
        "cases": 2, "ok": 1, "cases_without_metric_anomaly": 1, "cases_with_silence": 1,
        "totals": {"rz_logs": 5, "rz_logs_tmpl": 4, "rz_logs_log_rate": 1, "rz_traces": 2, "rz_traces_rps": 2,
                   "rz_metrics": 0, "silence_rows": 1, "onset_fallback": 1},
        "median_per_case": {"rz_logs": 5, "rz_logs_tmpl": 4, "rz_logs_log_rate": 1, "rz_traces": 2,
                            "rz_traces_rps": 2, "rz_metrics": 0},
    }  # fmt: skip


def test_absent_data_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert not (data_root() / "index" / "nezha-ob.json").exists()  # the test data root is empty
    assert nc.main(["--regenerate", "--out", str(tmp_path / "x.csv")]) == nc.EXIT_ABSENT
    assert "Nezha data is absent under VEYLTRACE_DATA" in capsys.readouterr().err
    assert nc.main(["--runs-root", str(tmp_path)]) == nc.EXIT_ABSENT
    assert "no Nezha run directories" in capsys.readouterr().err
    assert not (tmp_path / "x.csv").exists()


def _frozen_commit_or_skip() -> None:
    commit = json.loads((nc.results_dir() / "manifest.json").read_text(encoding="utf-8"))["code"]["commit"]
    known = subprocess.run(
        ["git", "-C", str(nc.repo_root()), "cat-file", "-e", f"{commit}^{{commit}}"], check=False
    )
    if known.returncode != 0:
        pytest.skip(f"the frozen commit {commit} is not in this clone (shallow?)")


def test_the_frozen_config_check_passes_for_the_current_step_sections(tmp_path: Path) -> None:
    _frozen_commit_or_skip()
    checked = nc.check_frozen_config(["nezha-ob", "nezha-tt"], tmp_path)
    assert checked["sections"] == list(nc.STEP_SECTIONS)
    assert set(cast("dict[str, Any]", checked["config_sha256"])) == {"nezha-ob", "nezha-tt"}


def test_a_changed_step_section_fails_the_frozen_config_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _frozen_commit_or_skip()
    config = tmp_path / "config"
    shutil.copytree(nc.repo_root() / "config", config)
    path = config / "anomara.yaml"
    text = path.read_text(encoding="utf-8")
    assert "  bucket_s: 10\n" in text
    path.write_bytes(text.replace("  bucket_s: 10\n", "  bucket_s: 20\n", 1).encode())
    monkeypatch.setenv("VEYLTRACE_CONFIG_DIR", str(config))
    with pytest.raises(RuntimeError, match=r"\['anomara'\] differ"):
        nc.check_frozen_config(["nezha-ob"], tmp_path / "frozen")
