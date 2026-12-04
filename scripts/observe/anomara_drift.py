"""Regenerate Anomara's synth goldens in a temporary directory and compare them with the committed
ones (#256 acceptance item 3).

Usage: `uv run python scripts/observe/anomara_drift.py [--case synth-01]... [--rows N]`
(also `uv run python scripts/check.py --anomara-drift`).

Why: the golden tests compare with a tolerance and the determinism gate compares two runs on one
machine, so neither notices when another machine writes different `anomalies.parquet` bytes. The
v1.0 claim, agreed on #256, is per-machine determinism, with `bocpd` and `robust_z` scores that
agree across platforms to about the 15th significant digit, not bit for bit. This check makes
both halves visible:

- bytes: every fixture file Anomara writes is regenerated from the committed upstream fixtures, as
  `--update-golden` would, and compared byte for byte. A difference is reported (file, rows,
  columns, the first rows with both values) but does not fail the check: it is the documented
  cross-machine limit (03-anomara §11, #256, deferred to v1.1).
- claim: a float that differs by more than `CLAIM_RTOL` (relative), or any difference in a
  non-float value, the row count or the schema, is beyond the claim and fails (exit 1).

Nothing is written to the work tree. Exit 0 identical or within the claim, 1 beyond it or a step
failed, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

from veyltrace_core.context import RunPlan
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import case_id as make_case_id
from veyltrace_core.pipeline import execute
from veyltrace_core.steps import STEPS, Step
from veyltrace_core.testing import VARIANTS, fixture_dir, fixture_run_dir
from veyltrace_core.testing.fixtures import FIXTURE_CODE_COMMIT, repo_root, split_case
from veyltrace_core.testing.rundir import step_fixture_files
from veyltrace_core.testing.update_golden import FIXTURE_DATASET, FIXTURE_ENV, all_cases, steps_of

#: The agreed claim as a number (#256, lead decision): scores agree across platforms to about the
#: 15th significant digit. The largest difference measured on #256 (arm64 Mac vs the recording
#: host) is 3.4e-14 relative (bocpd score 0.02879857474500592 vs 0.028798574745004933), so 1e-13
#: admits what was measured, with a factor of 3 headroom, and fails anything ten times the
#: rounding of a few float64 operations (a priori). A check constant, not a config key: a new key
#: in config/anomara.yaml would change every run's config hash.
CLAIM_RTOL: Final = 1e-13
PACKAGE: Final = "anomara"
SHOW_ROWS: Final = 5  # differing rows printed per file (a priori)
EXIT_OK, EXIT_BEYOND, EXIT_USAGE = 0, 1, 2


@dataclass
class FileReport:
    """How one regenerated fixture file compares with the committed one."""

    case: str
    rel: str
    identical: bool = True
    drift_values: int = 0  # floats that differ but within CLAIM_RTOL
    beyond: list[str] = field(default_factory=lambda: [])
    max_rel: float = 0.0
    examples: list[str] = field(default_factory=lambda: [])


def _rel(a: float, b: float) -> float:
    """Relative difference; 0 for equal values (both NaN included), inf when one side is 0 or NaN."""
    if a == b or (math.isnan(a) and math.isnan(b)):
        return 0.0
    scale = max(abs(a), abs(b))
    if scale == 0 or math.isnan(a) or math.isnan(b) or math.isinf(scale):
        return math.inf
    return abs(a - b) / scale


def _compare_value(report: FileReport, where: str, old: object, new: object, rows: int) -> None:
    """Record one committed vs regenerated value."""
    if isinstance(old, float) and isinstance(new, float):
        rel = _rel(old, new)
        if rel == 0.0:
            return
        report.max_rel = max(report.max_rel, rel)
        if rel > CLAIM_RTOL:
            report.beyond.append(f"{where}: {old!r} -> {new!r} (relative {rel:.2e})")
        else:
            report.drift_values += 1
        if len(report.examples) < rows:
            report.examples.append(f"{where}: {old!r} -> {new!r} (relative {rel:.2e})")
    elif old != new:
        report.beyond.append(f"{where}: {old!r} -> {new!r}")


def _compare_parquet(report: FileReport, old: Path, new: Path, rows: int) -> None:
    a, b = pq.read_table(old), pq.read_table(new)
    if a.schema != b.schema or a.num_rows != b.num_rows:
        report.beyond.append(f"schema or row count: {a.num_rows} rows -> {b.num_rows} rows")
        return
    key = "series_id" if "series_id" in a.column_names else None
    for name in a.column_names:
        col_a, col_b = a.column(name).to_pylist(), b.column(name).to_pylist()
        floats = pa.types.is_floating(a.schema.field(name).type)
        for i, (x, y) in enumerate(zip(col_a, col_b, strict=True)):
            label = (
                f"row {i}" if key is None else f"{a.column(key)[i].as_py()}|{a.column('detector')[i].as_py()}"
            )
            if floats and x is not None and y is not None:
                _compare_value(report, f"{label} {name}", float(x), float(y), rows)
            elif x != y:
                report.beyond.append(f"{label} {name}: {x!r} -> {y!r}")


def _walk(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(value, dict):
        for k in sorted(value):  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]  (json)
            yield from _walk(value[k], f"{path}.{k}")  # pyright: ignore[reportUnknownArgumentType]  (json)
    elif isinstance(value, list):
        for i, item in enumerate(value):  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]  (json)
            yield from _walk(item, f"{path}[{i}]")
    else:
        yield path, value


def _compare_json(report: FileReport, old: Path, new: Path, rows: int) -> None:
    a = list(_walk(json.loads(old.read_text(encoding="utf-8"))))
    b = list(_walk(json.loads(new.read_text(encoding="utf-8"))))
    if [p for p, _ in a] != [p for p, _ in b]:
        report.beyond.append("JSON structure differs")
        return
    for (where, x), (_, y) in zip(a, b, strict=True):
        numbers = isinstance(x, (int, float)) and isinstance(y, (int, float))
        if numbers and (isinstance(x, float) or isinstance(y, float)):
            _compare_value(report, where, float(x), float(y), rows)  # pyright: ignore[reportArgumentType]  (narrowed above)
            continue
        if x != y:
            report.beyond.append(f"{where}: {x!r} -> {y!r}")


def compare(case: str, rel: str, old: Path, new: Path, rows: int = SHOW_ROWS) -> FileReport:
    """Compare a committed fixture file with its regenerated twin."""
    report = FileReport(case, rel)
    if old.is_file() and new.is_file() and old.read_bytes() == new.read_bytes():
        return report
    report.identical = False
    if not old.is_file() or not new.is_file():
        report.beyond.append("missing " + ("committed" if not old.is_file() else "regenerated") + " file")
    elif rel.endswith(".parquet"):
        _compare_parquet(report, old, new, rows)
    elif rel.endswith(".json"):
        _compare_json(report, old, new, rows)
    else:
        report.beyond.append("bytes differ")
    return report


def _regenerate(step: Step, name: str, work: Path) -> Path:
    """Run `step` for fixture case `name` on the committed upstream fixtures, as update_golden
    does (same case id, overrides, pinned commit and environment); returns the run directory."""
    base, _ = split_case(name)
    variant = VARIANTS.get(name)
    key = name if variant is not None and variant.generator is not None else base
    reuse = fixture_run_dir(name, work / "upstream", through=STEPS[step.index - 1].name)
    plan = RunPlan(
        dataset=FIXTURE_DATASET,
        case=make_case_id(key),
        ai_mode=variant.ai_mode if variant is not None else "off",
        overrides=variant.overrides if variant is not None else {},
        from_step=step.name,
        to_step=step.name,
        reuse_dir=reuse,
        out_dir=work / "out",
        runs_root=work / "runs",
        config_dir=repo_root() / "config",
        code_commit=FIXTURE_CODE_COMMIT,
        env=FIXTURE_ENV,
    )
    summary = execute(plan)
    if summary.outcome != "ok":
        raise RuntimeError(f"{name} {step.name}: outcome {summary.outcome} ({summary.reason})")
    return summary.run_dir


def check_case(name: str, rows: int = SHOW_ROWS) -> list[FileReport] | str:
    """Every Anomara fixture file of `name` compared, or the reason the case was skipped."""
    reports: list[FileReport] = []
    for step in steps_of(PACKAGE):
        with tempfile.TemporaryDirectory(prefix="vt-drift-") as tmp:
            try:
                run_dir = _regenerate(step, name, Path(tmp))
            except ConfigError as exc:  # a plugin of this case is not installed (as update_golden)
                return f"SKIP {name} {step.name}: {exc}"
            for producer, rel, run_rel, _required in step_fixture_files(step, name):
                if producer != PACKAGE:
                    continue
                old = fixture_dir(producer, name) / rel
                if not old.exists():
                    continue
                reports.append(compare(name, rel, old, run_dir / run_rel, rows))
    return reports


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="anomara_drift.py", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--case", action="append", default=[], help="only this fixture case (repeatable)")
    ap.add_argument("--rows", type=int, default=SHOW_ROWS, help="differing values shown per file")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    cases = tuple(args.case) or all_cases()
    unknown = sorted(set(cases) - set(all_cases()))
    if unknown:
        print(f"anomara_drift: unknown fixture case(s) {unknown}", file=sys.stderr)
        return EXIT_USAGE
    files = identical = beyond = drift = 0
    worst = 0.0
    for name in cases:
        try:
            result = check_case(name, args.rows)
        except Exception as exc:  # a failed step is reported, then the check fails
            print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)
            beyond += 1
            continue
        if isinstance(result, str):
            print(result, flush=True)
            continue
        for report in result:
            files += 1
            worst = max(worst, report.max_rel)
            if report.identical:
                identical += 1
                continue
            state = "BEYOND" if report.beyond else "DRIFT"
            beyond += bool(report.beyond)
            drift += not report.beyond
            print(f"{state} {name} {report.rel}: {report.drift_values} value(s) within {CLAIM_RTOL:g}, "
                  f"{len(report.beyond)} beyond; max relative {report.max_rel:.2e}", flush=True)  # fmt: skip
            for line in (report.beyond or report.examples)[: args.rows]:
                print(f"    {line}", flush=True)
    print(
        f"anomara drift: {files} file(s), {identical} byte-identical, {drift} within the #256 claim "
        f"(relative {CLAIM_RTOL:g}), {beyond} beyond; max relative difference {worst:.2e}",
        flush=True,
    )
    return EXIT_BEYOND if beyond else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
