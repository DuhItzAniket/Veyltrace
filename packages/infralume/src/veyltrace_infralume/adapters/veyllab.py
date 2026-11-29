"""The `veyllab` dataset adapter (entry point `veyltrace.adapters:veyllab`; 01 §3.3, 05 §9).

A VeylLab case is a packaged capture, written by `lab/package.py` under the data root:
`${VEYLTRACE_DATA}/veyllab/<dataset>/<capture_id>/` with `otlp/{traces,metrics,logs}.jsonl` (one
OTLP/JSON export request per line, already scrubbed by the packager), `events.jsonl` (rows in
`telemetry.events` shape), `oracle_alert.json` (`{"t_alert_ns": …}`) and `capture.json`
(`{"capture_id", "system"}`). Those four names are the allow-list: nothing else in the folder is
opened. Raw captures and answer keys stay under `lab/captures/`, which Infralume never reads.

Why no index file: the folder name is the capture id, 32 random hex characters set by the lab,
so the path carries no label and the dataset folder is its own index (an index exists to keep a
label-carrying path out of run directories, 01 §2). The capture id is the canonical case key, and
`case_id` is the first 12 hex of its SHA-256 (05 §9).

Each request goes through the OTLP converter (§3.9). The converter applies no per-system alias,
because one request does not name its system; the capture does (`capture.json`), so the name rules
of that system and the scrub rules with the capture id as folder token are applied again over the
whole case (both idempotent, as for `otlp_live`). Requests of one file may overlap, so exact
repeats of a metric point are dropped, a remaining repeat of a metric key is combined by the
converter's rule (counters summed, gauges averaged, 01 §3.9) and repeated span ids keep the first
in key order (01 §6). The oracle hint is `oracle_alert.json`; Infralume blanks it under the
detected protocol (01 §3.7).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast, get_args

import pyarrow as pa

from veyltrace_contracts.models import System
from veyltrace_core import io, textio
from veyltrace_core.adapters import CanonicalCase, CaseRef, TelemetryTables
from veyltrace_core.errors import CaseRejected, ContractValidationError, UsageError
from veyltrace_core.hashing import sha256_file
from veyltrace_core.ids import case_id as make_case_id
from veyltrace_core.ids import is_case_id
from veyltrace_infralume import otlp
from veyltrace_infralume.adapters.otlp_live import reapply
from veyltrace_infralume.adapters.rcaeval_tables import distinct_spans
from veyltrace_infralume.names import NameRules
from veyltrace_infralume.scrub import Scrubber, ScrubRules

if TYPE_CHECKING:
    from collections.abc import Callable

    from veyltrace_core.config import EngineConfig

__all__ = [
    "CAPTURE_FILE",
    "DATASETS",
    "EVENTS_FILE",
    "ORACLE_FILE",
    "OTLP_FILES",
    "ROOT_DIR",
    "VeyllabAdapter",
    "capture_dir",
]

#: Dataset ids this adapter reads (03 §2.1: `veyllab-ob`, `veyllab-otel`).
DATASETS: Final = ("veyllab-*",)
#: Packaged captures live under `<data root>/veyllab/<dataset>/` (05 §9).
ROOT_DIR: Final = "veyllab"
CAPTURE_FILE: Final = "capture.json"
ORACLE_FILE: Final = "oracle_alert.json"
EVENTS_FILE: Final = "events.jsonl"
#: Table -> (`case_manifest.sources` name, packaged file); the order is the converter's.
OTLP_FILES: Final = {
    "metrics": ("metrics", "otlp/metrics.jsonl"),
    "logs": ("logs", "otlp/logs.jsonl"),
    "spans": ("traces", "otlp/traces.jsonl"),
}
_CONVERT: Final[Mapping[str, Callable[[Any, Any], tuple[pa.Table, Mapping[str, int]]]]] = {
    "metrics": otlp.metrics, "logs": otlp.logs, "spans": otlp.spans,
}  # fmt: skip
_CAPTURE_ID: Final = re.compile(r"[0-9a-f]{32}")  # 05 §9: 32 random hex characters
#: `veyllab-<slug>`: the shape of core's dataset rule (make_context), checked here as well because
#: the adapter can be called directly and the id becomes a folder name.
_DATASET_ID: Final = re.compile(r"veyllab(?:-[a-z0-9]+)+")
_SYSTEMS: Final[tuple[str, ...]] = get_args(System)
_METRIC_KEY: Final = ("service", "component", "name", "t_ns")  # 03 §2.2


def capture_dir(data_root: Path, dataset: str, capture_id: str) -> Path:
    """`<data root>/veyllab/<dataset>/<capture_id>/`; both parts are checked, so the path never
    leaves `<data root>/veyllab/` (a `..` or `/` in either is a UsageError)."""
    _check_dataset(dataset)
    if _CAPTURE_ID.fullmatch(capture_id) is None:
        raise UsageError(f"{capture_id!r} is not a 32-hex capture id (05 §9)")
    return Path(data_root) / ROOT_DIR / dataset / capture_id


def _check_dataset(dataset: str) -> None:
    """A dataset id matches DATASETS and is a slug (core's dataset rule), because fnmatch's `*` also
    matches `/` and `..` and the id becomes a folder name."""
    if _DATASET_ID.fullmatch(dataset) is None or not any(
        fnmatchcase(dataset, pattern) for pattern in DATASETS
    ):
        raise UsageError(f"unknown VeylLab dataset {dataset!r}; expected one of {DATASETS} as a slug")


def _captures(data_root: Path, dataset: str) -> list[Path]:
    """Every packaged capture folder of `dataset`, sorted by name (01 §5)."""
    folder = Path(data_root) / ROOT_DIR / dataset
    if not folder.is_dir():
        return []
    names = sorted(p.name for p in folder.iterdir())
    return [folder / n for n in names if _CAPTURE_ID.fullmatch(n) and (folder / n / CAPTURE_FILE).is_file()]


def _json_file(path: Path) -> dict[str, object]:
    """A JSON object file; a missing or unreadable one rejects the case, naming the file."""
    try:
        raw: object = json.loads(textio.read_text(path))
    except (OSError, ValueError) as exc:
        raise CaseRejected("invalid_capture", f"{path.name}: {type(exc).__name__}") from None
    if not isinstance(raw, dict):
        raise CaseRejected("invalid_capture", f"{path.name}: expected a JSON object")
    return cast("dict[str, object]", raw)


def _system(folder: Path) -> str:
    """`capture.json`'s system, after checking that the file belongs to this folder (05 §9)."""
    meta = _json_file(folder / CAPTURE_FILE)
    system = meta.get("system")
    if meta.get("capture_id") != folder.name or system not in _SYSTEMS:
        raise CaseRejected(
            "invalid_capture", f"{CAPTURE_FILE}: needs this capture's id and a system in {_SYSTEMS}"
        )
    return cast("str", system)


def _hint(folder: Path) -> int | None:
    """`oracle_alert.json`'s `t_alert_ns`, or None when the capture publishes none (01 §3.7). A
    file whose value is not an integer rejects the case, as RCAEval's `inject_time.txt` does."""
    path = folder / ORACLE_FILE
    if not path.is_file():
        return None
    value = _json_file(path).get("t_alert_ns")
    if isinstance(value, bool) or not isinstance(value, int):
        raise CaseRejected("no_hint", f"{ORACLE_FILE}: t_alert_ns must be an integer")
    return value


def _lines(path: Path) -> Iterator[tuple[int, object]]:
    """(line number, decoded JSON) for every non-blank line; bad JSON rejects the case."""
    for number, line in enumerate(textio.read_text(path).splitlines(), 1):
        if not line.strip():
            continue
        try:
            yield number, json.loads(line)
        except ValueError:
            raise CaseRejected("invalid_capture", f"{path.name}:{number}: not JSON") from None


def _signal(path: Path, source: str, cfg: EngineConfig) -> tuple[pa.Table, int, int]:
    """Every request of one OTLP file through the converter, concatenated, plus its scrub counts."""
    convert = _CONVERT[source]
    tables: list[pa.Table] = []
    attributes = rows = 0
    for number, request in _lines(path):
        try:
            table, counts = convert(cast("Mapping[str, Any]", request), cfg)  # not a Mapping: rejected
        except CaseRejected as exc:  # 01 §6: name the file and line, no partial output
            raise CaseRejected(
                "invalid_capture", f"{path.parent.name}/{path.name}:{number}: {exc.detail}"
            ) from None
        tables.append(table)
        attributes += counts["dropped_attributes"]
        rows += counts["dropped_rows"]
    table = pa.concat_tables(tables) if tables else io.empty_table(f"telemetry.{source}")
    return table, attributes, rows


def _combine_metrics(table: pa.Table) -> pa.Table:
    """Exact repeats dropped, then one row per metric key (03 §2.2): requests of one capture can
    repeat a point, and aliases can fold two names into one. Repeats are combined as the
    converter combines them inside one request (01 §3.9): counters summed, gauges averaged, the
    other columns from the first row in canonical order."""
    if table.num_rows == 0:
        return table
    schema = table.schema
    table = table.group_by(schema.names, use_threads=False).aggregate([]).select(schema.names).cast(schema)
    rows = sorted(table.to_pylist(), key=lambda r: tuple(_sort_key(r[c]) for c in schema.names))
    groups: dict[tuple[object, ...], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(row[c] for c in _METRIC_KEY), []).append(row)
    if all(len(group) == 1 for group in groups.values()):
        return table
    out: list[dict[str, Any]] = []
    for group in groups.values():
        first = dict(group[0])
        values = [float(r["value"]) for r in group]
        total = math.fsum(values)  # exact, so the result does not depend on row order
        first["value"] = total if first["metric_type"] == "counter" else total / len(values)
        out.append(first)
    return pa.Table.from_pylist(out, schema=schema)


def _sort_key(value: object) -> tuple[int, object]:
    """Nulls first (03 §1), then the value itself."""
    return (0, "") if value is None else (1, value)


@dataclass(frozen=True)
class VeyllabAdapter:
    """Adapter protocol implementation for the datasets `veyllab-*` (Adapter, core)."""

    name: str = "veyllab"
    version: str = "1"  # per-adapter revision (D-21): bump when converted tables change
    datasets: tuple[str, ...] = DATASETS
    # A capture id is random and never reused; after re-packaging a capture, delete its cache
    # directory (01 §3.1: the cache key does not cover raw bytes).
    cacheable: bool = True

    def resolve(self, dataset: str, case: str, data_root: Path) -> CaseRef:
        """A case id, or a capture id (the canonical key), to its packaged capture folder."""
        _check_dataset(dataset)
        if _CAPTURE_ID.fullmatch(case) is not None:
            folder = capture_dir(data_root, dataset, case)
            if not (folder / CAPTURE_FILE).is_file():
                raise UsageError(f"capture {case!r} is not packaged under {folder.parent}")
            return CaseRef(dataset=dataset, case_id=make_case_id(case), canonical_key=case, location=folder)
        if not is_case_id(case):
            raise UsageError(f"{case!r} is neither a 12-hex case id nor a 32-hex capture id")
        for folder in _captures(data_root, dataset):
            if make_case_id(folder.name) == case:
                return CaseRef(dataset=dataset, case_id=case, canonical_key=folder.name, location=folder)
        raise UsageError(f"case {case!r} is not a packaged {dataset} capture (package it first, 05 §10)")

    def list_cases(self, dataset: str, data_root: Path) -> list[str]:
        """Every packaged capture's case id, sorted."""
        _check_dataset(dataset)
        return sorted(make_case_id(folder.name) for folder in _captures(data_root, dataset))

    def convert(self, ref: CaseRef, cfg: EngineConfig) -> CanonicalCase:
        """Convert the capture's OTLP files and events to canonical tables (01 §3.3)."""
        if ref.location is None:
            raise UsageError(f"VeylLab case {ref.case_id} has no location")
        folder = ref.location
        system = _system(folder)
        hint = _hint(folder)
        rules = NameRules.from_config(cfg, system)
        scrub = Scrubber(ScrubRules.from_config(cfg), (ref.canonical_key,))
        tables: dict[str, pa.Table] = {}
        used: list[tuple[str, Path]] = []
        for source, (manifest_name, rel) in OTLP_FILES.items():
            path = folder.joinpath(*rel.split("/"))
            if not path.is_file():  # 01 §6: a missing source is an empty one
                continue
            raw, attributes, rows = _signal(path, source, cfg)
            scrub.dropped_attributes += attributes
            scrub.dropped_rows += rows
            table = reapply(raw, source, rules, scrub)
            tables[source] = (
                _combine_metrics(table)
                if source == "metrics"
                else (distinct_spans(table) if source == "spans" else table)
            )
            if tables[source].num_rows:
                used.append((f"{manifest_name}/{path.name}", path))
        events = folder / EVENTS_FILE
        if events.is_file():
            tables["events"] = reapply(self._events(events), "events", rules, scrub)
            if tables["events"].num_rows:
                used.append((f"events/{events.name}", events))
        try:
            bundle = TelemetryTables.from_tables(**tables)
        except (ContractValidationError, pa.ArrowException, ValueError) as exc:
            raise CaseRejected("invalid_capture", f"capture {ref.case_id}: {exc}") from None
        present = {
            {"spans": "traces"}.get(source, source): table.num_rows > 0 for source, table in bundle.items()
        }
        if not any(present.values()):
            raise CaseRejected("no_telemetry", f"capture of case {ref.case_id} has no rows")
        return CanonicalCase(
            system=cast("System", system),
            tables=bundle,
            sources_present=present,
            inputs=tuple(sorted((name, sha256_file(path), path.stat().st_size) for name, path in used)),
            adapter_name=self.name,
            adapter_version=self.version,
            scrub=scrub.counts,
            t_alert_hint_ns=hint,
            hint_source="none" if hint is None else "oracle",
        )

    @staticmethod
    def _events(path: Path) -> pa.Table:
        """`events.jsonl` rows as a `telemetry.events` table; a row of another shape rejects the case."""
        schema = io.arrow_schema("telemetry.events")
        rows: list[dict[str, object]] = []
        for number, row in _lines(path):
            if not isinstance(row, dict) or set(cast("dict[str, object]", row)) != set(schema.names):
                raise CaseRejected("invalid_capture", f"{path.name}:{number}: not a telemetry.events row")
            rows.append(cast("dict[str, object]", row))
        try:
            return pa.Table.from_pylist(rows, schema=schema)
        except (pa.ArrowException, TypeError, ValueError) as exc:
            raise CaseRejected("invalid_capture", f"{path.name}: {exc}") from None

    def alert_hint(self, ref: CaseRef) -> tuple[int | None, str]:
        """`oracle_alert.json`'s time in ns, `oracle`; null and `none` without one (01 §3.7)."""
        if ref.location is None:
            return None, "none"
        hint = _hint(ref.location)
        return (None, "none") if hint is None else (hint, "oracle")
