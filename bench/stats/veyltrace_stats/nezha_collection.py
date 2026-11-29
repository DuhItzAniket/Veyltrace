"""Per-case counts of the Nezha collection-start effect (#514 finding 1, lead decision on #514).

Usage:

    uv run python -m veyltrace_stats.nezha_collection [--runs-root DIR] [--regenerate]
        [--work DIR] [--workers N] [--out FILE.csv]

Why: on Nezha, logs and traces exist only from about 1.5 min before each fault, while metrics cover
the whole slice. Signalyth zero-fills count series from the start of the data (02-signalyth §3.1),
so where log and trace collection starts scores as an anomaly. The paper states this limit, and
its numbers may be printed only from a committed source: this script and the CSV it writes.

Which runs: the `veyltrace:off` runs of the committed `nezha-oracle-rq1-v1` manifest (one per case,
oracle protocol, AI off; the counted steps are the same for every method of the experiment).

- `--runs-root DIR`: read the experiment's run directories `<DIR>/<dataset>/<case_id>/<run_id>/`.
- `--regenerate`: a case whose run directory is not there is run again, steps infralume to
  anomara only, with the experiment's own overrides (`veyltrace_bench.runner.overrides_for`), from
  the data under `${VEYLTRACE_DATA}` (default `~/veyltrace-data`) into `--work` (a temporary
  directory by default). The engines are frozen at `results-v1` (code paths added since are off
  by default), so these steps write what the frozen runs wrote. Two checks make that claim
  checkable, and either failing is exit 1: before any run, `config/` at the manifest's
  `code.commit` (read with `git archive`) must resolve to the manifest's `configs[].config_sha256`
  for `veyltrace:off` per dataset, and the sections these steps read (`STEP_SECTIONS`) must hash
  the same in the current `config/`; and each regenerated case must have the manifest's
  `inputs_sha256`, so the same raw files were read.

Columns (one row per case, sorted by dataset and case id): `run_outcome` and `reason`; `source`
(`runs` or `regenerated`); counts of `robust_z` rows above threshold for log series
(`rz_logs`, of which `rz_logs_tmpl` are `tmpl:*` series and `rz_logs_log_rate` the `log_rate`
series), trace series (`rz_traces`, of which `rz_traces_rps`) and metric series (`rz_metrics`);
`silence_rows` (`silence` rows above threshold); `onset_method` and `onset_fallback` (1 when
`t_onset` fell back to `t_alert`); and, in seconds relative to `t_alert`, where each source starts
(`metrics_start_s`, `logs_start_s`, `spans_start_s`) and the earliest onset of an above-threshold
log series (`first_log_onset_s`). Empty cells: the case was rejected, or the value does not exist.

A `<out>.json` next to the CSV gives the per-dataset totals (the table of #514) and how the rows
were produced (commit, data root kind, which cases were regenerated). Nothing is read from
`answer_key` files: the counts are about telemetry, not about the fault.

Exit codes: 0 written, 1 a case failed or its inputs differ, 2 usage, 3 the data or runs are absent.
"""

from __future__ import annotations

import argparse
import csv
import io as stdio
import json
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

EXPERIMENT_ID: Final = "nezha-oracle-rq1-v1"
METHOD: Final = "veyltrace:off"
LAST_STEP: Final = "anomara"  # anomalies and onsets are written here (02 §5.1)
NS_PER_S: Final = 1_000_000_000
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_ABSENT = 0, 1, 2, 3
COLUMNS: Final = (
    "case_id", "dataset", "run_outcome", "reason", "source",
    "rz_logs", "rz_logs_tmpl", "rz_logs_log_rate", "rz_traces", "rz_traces_rps", "rz_metrics",
    "silence_rows", "onset_method", "onset_fallback",
    "metrics_start_s", "logs_start_s", "spans_start_s", "first_log_onset_s",
)  # fmt: skip
#: Count columns summed per dataset in the JSON summary.
COUNTS: Final = (*COLUMNS[5:12], "onset_fallback")
TEMPLATE_PREFIX: Final = "tmpl:"  # Signalyth's template-count signals (02-signalyth §3)
#: Config sections steps infralume..anomara read: their own, core's (the alert protocol) and
#: causalith's (Anomara's entry-service rule, 03-anomara §3.8).
STEP_SECTIONS: Final = ("anomara", "causalith", "core", "infralume", "signalyth")


def repo_root() -> Path:
    """The work tree holding bench/results (found from this file: bench/stats/veyltrace_stats)."""
    return Path(__file__).resolve().parents[3]


def results_dir() -> Path:
    return repo_root() / "bench" / "results" / EXPERIMENT_ID


def default_out() -> Path:
    return repo_root() / "bench" / "results" / "nezha-collection-start" / f"{EXPERIMENT_ID}.csv"


@dataclass(frozen=True)
class Case:
    """One `veyltrace:off` run of the committed manifest."""

    dataset: str
    case_id: str
    run_id: str
    inputs_sha256: str | None
    run_outcome: str


def manifest_cases(folder: Path) -> list[Case]:
    """The experiment's `veyltrace:off` runs with their committed outcome, sorted."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    with (folder / "per_case.csv").open(encoding="utf-8", newline="") as fh:
        outcome = {
            (r["dataset"], r["case_id"]): r["run_outcome"]
            for r in csv.DictReader(fh)
            if r["method"] == METHOD
        }
    runs = [r for r in manifest["runs"] if r["method"] == METHOD]
    cases = [
        Case(
            r["dataset"],
            r["case_id"],
            r["run_id"],
            r.get("inputs_sha256"),
            outcome[(r["dataset"], r["case_id"])],
        )
        for r in runs
    ]
    return sorted(cases, key=lambda c: (c.dataset, c.case_id))


def _frozen_config_dir(commit: str, into: Path) -> Path:
    """`config/` as committed at `commit`, extracted under `into` (git archive, no checkout)."""
    done = subprocess.run(
        ["git", "-C", str(repo_root()), "archive", "--format=tar", commit, "config"],
        capture_output=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        msg = f"git archive {commit} config failed: {done.stderr.decode(errors='replace').strip()}"
        raise RuntimeError(msg)
    with tarfile.open(fileobj=stdio.BytesIO(done.stdout)) as tar:
        tar.extractall(into, filter="data")
    return into / "config"


def check_frozen_config(datasets: Sequence[str], into: Path) -> dict[str, object]:
    """Check that regenerating uses the frozen run's config for the steps it re-runs.

    Per dataset: `config/` at the manifest's commit, with the experiment's overrides, must hash to
    the manifest's `veyltrace:off` config_sha256 (so the export is the locked config), and every
    STEP_SECTIONS section must hash the same in the current config. Raises RuntimeError otherwise;
    returns what was checked for the JSON summary.
    """
    from veyltrace_bench.experiment import load_experiment
    from veyltrace_bench.runner import overrides_for
    from veyltrace_core.config import config_sha256, resolve_config, section_sha256

    manifest = json.loads((results_dir() / "manifest.json").read_text(encoding="utf-8"))
    commit = str(manifest["code"]["commit"])
    locked = {c["dataset"]: c["config_sha256"] for c in manifest["configs"] if c["method"] == METHOD}
    exp = load_experiment(repo_root() / "bench" / "experiments" / f"{EXPERIMENT_ID}.yaml")
    overrides = overrides_for(exp, next(m for m in exp.methods if m.id == METHOD))
    frozen_dir = _frozen_config_dir(commit, into)
    for dataset in sorted(set(datasets)):
        frozen = resolve_config(overrides, config_dir=frozen_dir, dataset=dataset, ai_mode="off")
        if config_sha256(frozen) != locked.get(dataset):
            msg = f"{dataset}: config/ at {commit} does not hash to the manifest's config_sha256"
            raise RuntimeError(msg)
        current = resolve_config(overrides, dataset=dataset, ai_mode="off")
        differ = [s for s in STEP_SECTIONS if section_sha256(frozen, s) != section_sha256(current, s)]
        if differ:
            msg = (
                f"{dataset}: config sections {differ} differ from the frozen run's ({commit}); the "
                "regenerated counts would not be the frozen run's"
            )
            raise RuntimeError(msg)
    return {"commit": commit, "sections": list(STEP_SECTIONS), "config_sha256": dict(sorted(locked.items()))}


def _seconds(t_ns: int | None, t_alert_ns: int) -> str:
    return "" if t_ns is None else f"{(t_ns - t_alert_ns) / NS_PER_S:.3f}"


def count_run(run_dir: Path) -> dict[str, object]:
    """The count columns of one run directory that holds anomalies, onsets, alert and telemetry."""
    import pyarrow.compute as pc

    from veyltrace_core import io

    alert = cast("Any", io.read("alert", run_dir))
    onsets = cast("Any", io.read("onsets", run_dir))
    t_alert = int(alert.t_alert_ns)
    table = io.read_table("anomalies", run_dir)
    rows = [r for r in table.to_pylist() if r["above_threshold"]]
    rz = [r for r in rows if r["detector"] == "robust_z"]

    def signal(r: Mapping[str, Any]) -> str:
        return str(r["series_id"]).split("|")[2]

    logs = [r for r in rz if r["source"] == "logs"]
    traces = [r for r in rz if r["source"] == "traces"]
    log_onsets = [int(r["onset_ns"]) for r in logs if r["onset_ns"] is not None]
    starts: dict[str, int | None] = {}
    for source, column in (("metrics", "t_ns"), ("logs", "t_ns"), ("spans", "start_ns")):
        times = io.read_table(f"telemetry.{source}", run_dir, columns=[column]).column(column)
        starts[source] = None if len(times) == 0 else int(cast("Any", pc).min(times).as_py())
    return {
        "rz_logs": len(logs),
        "rz_logs_tmpl": sum(signal(r).startswith(TEMPLATE_PREFIX) for r in logs),
        "rz_logs_log_rate": sum(signal(r) == "log_rate" for r in logs),
        "rz_traces": len(traces),
        "rz_traces_rps": sum(signal(r) == "rps" for r in traces),
        "rz_metrics": sum(r["source"] == "metrics" for r in rz),
        "silence_rows": sum(r["detector"] == "silence" for r in rows),
        "onset_method": str(onsets.method),
        "onset_fallback": int(onsets.method == "t_alert_fallback"),
        "metrics_start_s": _seconds(starts["metrics"], t_alert),
        "logs_start_s": _seconds(starts["logs"], t_alert),
        "spans_start_s": _seconds(starts["spans"], t_alert),
        "first_log_onset_s": _seconds(min(log_onsets) if log_onsets else None, t_alert),
    }


def regenerate(case: Case, work: Path) -> dict[str, object]:
    """Run steps infralume..anomara for `case` with the experiment's overrides; the counts, or the
    rejection. Raises RuntimeError when the run fails or read other raw files than the manifest's."""
    from veyltrace_bench.experiment import load_experiment
    from veyltrace_bench.runner import overrides_for
    from veyltrace_core import io
    from veyltrace_core.context import RunPlan
    from veyltrace_core.hashing import manifest_hash
    from veyltrace_core.pipeline import execute

    exp = load_experiment(repo_root() / "bench" / "experiments" / f"{EXPERIMENT_ID}.yaml")
    method = next(m for m in exp.methods if m.id == METHOD)
    plan = RunPlan(
        dataset=case.dataset, case=case.case_id, ai_mode="off", overrides=overrides_for(exp, method),
        to_step=LAST_STEP, runs_root=work,
    )  # fmt: skip
    summary = execute(plan)
    if summary.outcome == "rejected":
        return {"run_outcome": "rejected", "reason": summary.reason or ""}
    if summary.outcome != "ok":
        raise RuntimeError(f"{case.dataset} {case.case_id}: outcome {summary.outcome} ({summary.reason})")
    manifest = cast("Any", io.read("case_manifest", summary.run_dir))
    inputs = manifest_hash((i.name, i.sha256) for i in manifest.inputs)
    if case.inputs_sha256 is not None and inputs != case.inputs_sha256:
        raise RuntimeError(f"{case.dataset} {case.case_id}: inputs_sha256 {inputs} is not the manifest's")
    return {"run_outcome": "ok", "reason": ""} | count_run(summary.run_dir)


def _one(args: tuple[Case, Path | None, bool, Path]) -> dict[str, object]:
    case, runs_root, allow_regen, work = args
    base: dict[str, object] = {"case_id": case.case_id, "dataset": case.dataset}
    run_dir = runs_root / case.dataset / case.case_id / case.run_id if runs_root is not None else None
    if run_dir is not None and run_dir.is_dir():
        if case.run_outcome != "ok":
            return base | {"run_outcome": case.run_outcome, "reason": "", "source": "runs"}
        return base | {"run_outcome": "ok", "reason": "", "source": "runs"} | count_run(run_dir)
    if not allow_regen:
        raise FileNotFoundError(f"no run directory for {case.dataset} {case.case_id} ({run_dir})")
    return base | {"source": "regenerated"} | regenerate(case, work)


def summarise(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Per dataset: cases, ok cases, the summed counts and the median per ok case (#514's table)."""
    out: dict[str, object] = {}
    for dataset in sorted({str(r["dataset"]) for r in rows}):
        mine = [r for r in rows if r["dataset"] == dataset]
        ok = [r for r in mine if r["run_outcome"] == "ok"]
        totals = {c: sum(int(cast("int", r[c])) for r in ok) for c in COUNTS}
        medians = {
            c: statistics.median(int(cast("int", r[c])) for r in ok) if ok else None for c in COUNTS[:6]
        }
        no_metric = sum(int(cast("int", r["rz_metrics"])) == 0 for r in ok)
        out[dataset] = {
            "cases": len(mine), "ok": len(ok), "totals": totals, "median_per_case": medians,
            "cases_without_metric_anomaly": no_metric,
            "cases_with_silence": sum(int(cast("int", r["silence_rows"])) > 0 for r in ok),
        }  # fmt: skip
    return out


def to_csv(rows: Sequence[Mapping[str, object]]) -> bytes:
    """The CSV bytes: LF line ends, the fixed column order, empty cells for absent values."""
    buf = stdio.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    for row in sorted(rows, key=lambda r: (str(r["dataset"]), str(r["case_id"]))):
        writer.writerow({c: row.get(c, "") for c in COLUMNS})
    return buf.getvalue().encode("utf-8")


def data_absent(runs_root: Path | None, regen: bool) -> str | None:
    """Why the script cannot run here, or None."""
    from veyltrace_core.config import data_root

    if runs_root is not None and (runs_root / "nezha-ob").is_dir():
        return None
    if not regen:
        where = runs_root if runs_root is not None else "(no --runs-root)"
        return f"no Nezha run directories under {where}; pass --runs-root, or --regenerate"
    root = data_root()
    missing = [d for d in ("nezha-ob", "nezha-tt") if not (root / "index" / f"{d}.json").is_file()]
    if missing:
        return (
            f"Nezha data is absent under VEYLTRACE_DATA ({root}): no index for {', '.join(missing)}; "
            "fetch it with `uv run veyltrace data fetch nezha`"
        )
    return None


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m veyltrace_stats.nezha_collection", description=(__doc__ or "").splitlines()[0]
    )
    ap.add_argument(
        "--runs-root", type=Path, default=None, help="the experiment's runs root (finished run dirs)"
    )
    ap.add_argument(
        "--regenerate", action="store_true", help="run infralume..anomara for cases without a run dir"
    )
    ap.add_argument(
        "--work", type=Path, default=None, help="with --regenerate: runs root for regenerated runs"
    )
    ap.add_argument("--workers", type=int, default=1, help="cases in parallel (counts do not depend on it)")
    ap.add_argument(
        "--out", type=Path, default=None, help="CSV path (default bench/results/nezha-collection-start/)"
    )
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.workers < 1 or (args.work is not None and not args.regenerate):
        ap.error("--workers must be >= 1; --work needs --regenerate")
    why = data_absent(args.runs_root, args.regenerate)
    if why is not None:
        print(f"nezha_collection: {why}", file=sys.stderr)
        return EXIT_ABSENT
    cases = manifest_cases(results_dir())
    out = args.out if args.out is not None else default_out()
    frozen_config: dict[str, object] | None = None
    with tempfile.TemporaryDirectory(prefix="vt-nezha-") as tmp:
        work = args.work if args.work is not None else Path(tmp)
        jobs = [(c, args.runs_root, args.regenerate, work) for c in cases]
        try:
            if args.regenerate:
                frozen_config = check_frozen_config([c.dataset for c in cases], Path(tmp) / "frozen")
            if args.workers == 1:
                rows = [_one(job) for job in jobs]
            else:
                with ProcessPoolExecutor(max_workers=args.workers) as pool:
                    rows = list(pool.map(_one, jobs))
        except (RuntimeError, FileNotFoundError) as exc:
            print(f"nezha_collection: {exc}", file=sys.stderr)
            return EXIT_FAILED
    from veyltrace_bench.experiment import code_state
    from veyltrace_core import textio

    textio.write_bytes(out, to_csv(rows))
    summary = {
        "experiment_id": EXPERIMENT_ID,
        "method": METHOD,
        "code": code_state(repo_root()),
        "regenerated": sum(r["source"] == "regenerated" for r in rows),
        "frozen_config_checked": frozen_config,
        "from_run_dirs": sum(r["source"] == "runs" for r in rows),
        "per_dataset": summarise(rows),
        "script": "bench/stats/veyltrace_stats/nezha_collection.py",
    }
    textio.write_bytes(
        out.with_suffix(".json"), (json.dumps(summary, indent=1, sort_keys=True) + "\n").encode()
    )
    print(f"nezha_collection: {len(rows)} cases -> {out}", flush=True)
    print(json.dumps(summary["per_dataset"], indent=1, sort_keys=True), flush=True)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
