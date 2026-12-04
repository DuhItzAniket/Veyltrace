"""Anomara under the live profile (#685; ADR 20261204-ak-live-profile; 03-anomara §3.1, §6).

The customer trial's stall: an OTel SDK self-metric whose attribute sets arrive 132 microseconds
apart got a 132 microsecond step, a grid of 12.7 million buckets over the 1,680 s span, and a BOCPD
pass of more than 25 min. Under the live profile its step is floored at 1 s, so the run finishes in
well under a second; and a series whose grid still exceeds `grid.max_steps` is not scored, with a
warning and an EngineResult note. Default runs are untouched: the handmade and synth goldens pin
them.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from veyltrace_anomara import api
from veyltrace_anomara.api import DETECTORS, run
from veyltrace_anomara.bocpd import bocpd
from veyltrace_anomara.series import effective_step, grid_steps, split_series
from veyltrace_anomara.settings import anomara_config
from veyltrace_core import io
from veyltrace_core.testing import make_context, repo_root

HANDMADE = Path(__file__).resolve().parents[1] / "fixtures" / "handmade" / "anomara-run" / "inputs.json"
NS = 1_000_000_000
#: The flattened SDK self-metric of the trial (its signal is a sanitised raw name, family other).
SDK = "checkout|checkout|otel_sdk_exporter_operation_duration_count|metrics"
CPU = "checkout|checkout|cpu|metrics"
LATENCY = "checkout|checkout|latency_p99|traces"
SPAN_S = 1680  # [baseline start, incident end) of the handmade alert: data_start + 120 s to + 1800 s
BURST_GAP_NS = 132_000  # the trial's median spacing of otel.sdk.exporter.operation.duration_*


def _row(sid: str, family: str, klass: str, unit: str | None, t_ns: int, value: float) -> dict[str, Any]:
    service, component, signal, source = sid.split("|")
    return {
        "series_id": sid, "service": service, "component": component, "signal": signal, "family": family,
        "klass": klass, "source": source, "unit": unit, "t_ns": t_ns, "value": value,
    }  # fmt: skip


def _inputs(run_dir: Path, *, with_sdk: bool = True) -> Path:
    """The handmade case's manifest, alert and edges, a CPU series that jumps at t_alert, a quiet
    latency series and, with `with_sdk`, the microsecond-spaced SDK series (8 values per 10 s export)."""
    inputs = json.loads(HANDMADE.read_bytes())
    for name in ("case_manifest", "alert", "signal_cube.edges"):
        io.write(name, inputs[name], run_dir)
    start = int(inputs["case_manifest"]["data_start_ns"])
    rows = [
        _row(
            CPU, "cpu", "internal", "cores", start + s * NS, 0.9 if s >= 1320 else 0.2 + 0.01 * (s // 15 % 3)
        )
        for s in range(0, 1920, 15)
    ]
    rows += [
        _row(LATENCY, "latency", "external", "ms", start + s * NS, 5.0 + s // 10 % 3)
        for s in range(0, 1920, 10)
    ]
    if with_sdk:
        rows += [
            _row(
                SDK,
                "other",
                "context",
                None,
                start + s * NS + k * BURST_GAP_NS,
                float((s // 10 + 3 * k) % 11),
            )
            for s in range(0, 1920, 10)
            for k in range(8)
        ]
    io.write("signal_cube.series", rows, run_dir)
    return run_dir


def _anomalies(run_dir: Path) -> dict[tuple[str, str], dict[str, Any]]:
    rows = io.read_table("anomalies", run_dir, validate=True).to_pylist()
    return {(str(r["series_id"]), str(r["detector"])): r for r in rows}


def test_without_the_floor_the_sdk_series_has_millions_of_steps(tmp_path: Path) -> None:
    """What the profile fixes, shown without running it (that run takes about 15 min)."""
    run_dir = _inputs(tmp_path)
    series = {s.series_id: s for s in split_series(io.read_table("signal_cube.series", run_dir))}
    default = anomara_config(make_context("anomara", run_dir, dataset="handmade").config).grid
    step = effective_step(series[SDK], default.bucket_ns, default.min_metric_step_ns)
    assert (step, default.max_steps) == (BURST_GAP_NS, None)
    assert grid_steps(step, (0, SPAN_S * NS)) == 12_727_273


def test_a_microsecond_series_finishes_fast_under_the_live_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = _inputs(tmp_path)
    grids: list[int] = []

    def spy(series: Any, incident: Any, persist_steps: int, cfg: Any) -> Any:
        grids.extend(s.grid.starts.size for s in series)
        return bocpd(series, incident, persist_steps, cfg)

    monkeypatch.setattr(api, "bocpd", spy)
    started = time.perf_counter()
    result = run(make_context("anomara", run_dir, dataset="live"))
    elapsed = time.perf_counter() - started
    assert result.status == "ok" and result.notes == ()
    assert result.metrics["series_not_scored"] == 0
    assert max(grids) <= SPAN_S  # every grid at least 1 s per step: no BOCPD walk longer than 1,680
    assert elapsed < 60, f"took {elapsed:.1f} s"  # generous: about 0.2 s here, 15 min without the floor
    rows = _anomalies(run_dir)
    assert {d for sid, d in rows if sid == SDK} == set(DETECTORS)  # still scored, on a 1 s grid
    assert rows[CPU, "robust_z"]["above_threshold"]


def test_a_series_over_the_cap_is_not_scored_and_says_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The backstop alone (a profile with the cap and no floor): the SDK series' 12.7 million steps
    exceed `grid.max_steps`, so it gets flat rows instead of a BOCPD walk; the others are scored."""
    config = tmp_path / "config"
    config.mkdir()
    for path in sorted((repo_root() / "config").glob("*.yaml")):
        shutil.copyfile(path, config / path.name)
    profile = config / "profiles" / "live"
    profile.mkdir(parents=True)
    (profile / "anomara.yaml").write_text("grid:\n  max_steps: 10000\n", encoding="utf-8", newline="\n")
    run_dir = _inputs(tmp_path / "run")
    with caplog.at_level(logging.WARNING, logger="veyltrace"):
        result = run(make_context("anomara", run_dir, dataset="live", config_dir=config))
    assert result.metrics["series_not_scored"] == 1
    (note,) = result.notes
    assert f"{SDK} (12727273 steps)" in note and "anomara.grid.max_steps = 10000" in note
    rows = _anomalies(run_dir)
    sdk = {d: r for (sid, d), r in rows.items() if sid == SDK}
    assert sorted(sdk) == sorted(DETECTORS)
    assert all(r["score"] == 0.0 and r["onset_ns"] is None and not r["above_threshold"] for r in sdk.values())
    assert sdk["silence"]["direction"] == "down" and sdk["robust_z"]["direction"] == "flat"
    assert rows[CPU, "robust_z"]["above_threshold"]  # the others were scored
    logged = [r for r in caplog.records if getattr(r, "veyltrace_event", None) == "series_not_scored"]
    assert len(logged) == 1
    fields = getattr(logged[0], "veyltrace_fields", {})
    assert (fields["series_id"], fields["grid_steps"], fields["max_steps"]) == (SDK, 12_727_273, 10000)


def test_default_runs_have_no_cap_and_no_counter(tmp_path: Path) -> None:
    run_dir = _inputs(tmp_path, with_sdk=False)
    result = run(make_context("anomara", run_dir, dataset="handmade"))
    assert result.notes == () and "series_not_scored" not in result.metrics
