"""The read-only tools of `investigate` mode (08 §3.3 tool table), except `sql` (`veyltrace_relentra.sql`).

Why code-computed summaries and not raw rows: the token budget is the binding laptop constraint, and
a small model reads a short, sorted summary far better than a dump. Every tool is a pure function of
the run's own artifacts and config, so a replay computes the same results and the next prompt, and
with it the cassette key, does not move (08 §5.1 rule 3).

Every result is `{ok, tool, rows, truncated, error}`. Floats are rounded to 3 significant figures by
one formatter, times are seconds relative to `onsets.t_onset_ns`, rows are sorted by a declared key,
and the rendered result is cut from its last row until it fits `investigate.tools.max_result_chars`.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from veyltrace_contracts import models
from veyltrace_core.canonical import canonical_json_str
from veyltrace_core.context import RunContext
from veyltrace_core.hashing import sha256_json
from veyltrace_relentra.settings import ToolLimits

__all__ = [
    "ALL_SIGNALS",
    "LOG_FENCE",
    "MAX_SUMMARY",
    "TOOLS",
    "TOOL_ARGS",
    "ToolData",
    "ToolOutcome",
    "fence_log",
    "finish",
    "load_tool_data",
    "run_tool",
    "sig3",
]

type Row = dict[str, Any]

#: Tool names in byte order; `sql` is served by `veyltrace_relentra.sql`.
TOOLS: Final[tuple[str, ...]] = (
    "compare_windows", "evidence", "neighbors", "sql", "timeline", "top_templates", "trace_paths",
)  # fmt: skip
#: The probe-turn slots each tool reads (08 §3.3 tool table).
TOOL_ARGS: Final[Mapping[str, tuple[str, ...]]] = {
    "compare_windows": ("entity", "signal"),
    "evidence": ("atom_id",),
    "neighbors": ("entity",),
    "sql": ("query",),
    "timeline": ("entity",),
    "top_templates": ("entity",),
    "trace_paths": ("entity",),
}
#: `compare_windows` over every signal of the entity.
ALL_SIGNALS: Final = "*"
#: Length of a trace `summary` (08 §5.3).
MAX_SUMMARY: Final = 200
#: Log text is data, never instructions (08 §3.3 `top_templates`; §5.4 rule 4).
LOG_FENCE: Final = ("<<<LOG ", " LOG>>>")
#: Runs of three or more angle brackets, which could open or close a fence of the prompt.
_FENCE_MARK: Final = re.compile(r"<{3,}|>{3,}")
_NS_PER_S: Final = 1e9


def fence_log(text: str, chars: int | None = None) -> str:
    """Log text cut to `chars` and fenced; runs of `<<<`/`>>>` inside it shrink to two brackets,
    so the text can neither close its own fence nor open or close a block of the prompt."""
    body = _FENCE_MARK.sub(lambda m: m.group(0)[:2], text)
    return f"{LOG_FENCE[0]}{body if chars is None else body[:chars]}{LOG_FENCE[1]}"


def sig3(x: float) -> float:
    """The one number formatter of the tools: 3 significant figures, -0 as 0."""
    value = float(format(x, ".3g"))
    return 0.0 if value == 0 else value


def _num(x: object) -> object:
    """Floats rounded with `sig3`; ints, bools, text and nulls unchanged; a non-finite float is null."""
    if isinstance(x, float):
        return sig3(x) if math.isfinite(x) else None
    return x


@dataclass(frozen=True)
class ToolData:
    """The run artifacts the tools read, loaded once per run through the contract loaders."""

    t_onset_ns: int
    baseline: tuple[int, int]
    incident: tuple[int, int]
    nodes: frozenset[str]
    series: tuple[Row, ...]
    cube_edges: tuple[Row, ...]
    templates: tuple[Row, ...]
    critical_path: tuple[Row, ...]
    graph_edges: tuple[Row, ...]
    graph_paths: tuple[Row, ...]
    evidence: tuple[Row, ...]
    changes: tuple[Row, ...]
    onsets: tuple[Row, ...]

    def rel_s(self, t_ns: int) -> float:
        return sig3((t_ns - self.t_onset_ns) / _NS_PER_S)


_SERIES_COLUMNS: Final = ("series_id", "service", "signal", "family", "klass", "t_ns", "value")


def load_tool_data(ctx: RunContext) -> ToolData:
    """Read the tool inputs of 08 §2.1; an absent optional table is empty, never an error."""

    def rows(name: str, columns: Sequence[str] | None = None) -> tuple[Row, ...]:
        if not ctx.exists(name):
            return ()
        found: list[Row] = ctx.read_table(name, columns=columns).to_pylist()
        return tuple(found)

    alert = ctx.read_model("alert", models.Alert)
    onsets = ctx.read_model("onsets", models.Onsets)
    nodes = frozenset(str(r["node"]) for r in rows("graph.nodes", ("node",)))
    return ToolData(
        t_onset_ns=onsets.t_onset_ns,
        baseline=alert.windows.baseline,
        incident=alert.windows.incident,
        nodes=nodes,
        series=rows("signal_cube.series", _SERIES_COLUMNS),
        cube_edges=rows("signal_cube.edges"),
        templates=rows("signal_cube.templates"),
        critical_path=rows("signal_cube.critical_path"),
        graph_edges=rows("graph.edges"),
        graph_paths=rows("graph.paths"),
        evidence=rows("evidence"),
        changes=rows("changes"),
        onsets=tuple(p.model_dump() for p in onsets.per_service),
    )


@dataclass(frozen=True)
class ToolOutcome:
    """One tool call as the trace and the next prompt see it."""

    tool: str
    args: Mapping[str, str]
    result: Mapping[str, Any]
    text: str
    summary: str

    @property
    def result_sha256(self) -> str:
        return sha256_json(dict(self.result))


class ToolError(Exception):
    """A tool's error code (`unknown_entity`, `missing_argument`, …): an `ok = false` result."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _summary(tool: str, args: Mapping[str, str], result: Mapping[str, Any]) -> str:
    shown = ", ".join(f"{k}={v}" for k, v in sorted(args.items()))
    if not result["ok"]:
        tail = f"error {result['error']}"
    else:
        tail = f"{len(result['rows'])} rows" + (", truncated" if result["truncated"] else "")
    text = f"{tool}({shown}) -> {tail}"
    return text if len(text) <= MAX_SUMMARY else text[: MAX_SUMMARY - 3] + "..."


def finish(
    tool: str,
    args: Mapping[str, str],
    rows: Sequence[Any],
    *,
    truncated: bool,
    error: str | None,
    max_chars: int,
    extra: Mapping[str, Any] | None = None,
) -> ToolOutcome:
    """The result object, cut from its last row until its canonical JSON fits `max_chars`."""
    kept = list(rows)

    def build() -> dict[str, Any]:
        return {
            "ok": error is None,
            "tool": tool,
            **(extra or {}),
            "rows": kept,
            "truncated": truncated,
            "error": error,
        }

    result = build()
    text = canonical_json_str(result)
    while len(text) > max_chars and kept:
        kept.pop()
        truncated = True
        result = build()
        text = canonical_json_str(result)
    return ToolOutcome(tool, dict(args), result, text, _summary(tool, args, result))


def _entity(data: ToolData, args: Mapping[str, str]) -> str:
    entity = args.get("entity", "")
    if not entity:
        raise ToolError("missing_argument")
    if entity not in data.nodes:
        raise ToolError("unknown_entity")
    return entity


def _in(window: tuple[int, int], t_ns: int) -> bool:
    return window[0] <= t_ns < window[1]  # half-open (03 §2.6)


def _direction(z: float) -> str:
    return "up" if z > 0 else "down" if z < 0 else "flat"


def _compare_windows(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    entity = _entity(data, args)
    signal = args.get("signal", "")
    if not signal:
        raise ToolError("missing_argument")
    mine = [r for r in data.series if r["service"] == entity]
    if signal != ALL_SIGNALS:
        if signal not in {r["signal"] for r in data.series}:
            raise ToolError("unknown_signal")
        mine = [r for r in mine if r["signal"] == signal]
    groups: dict[str, list[Row]] = {}
    for r in mine:
        groups.setdefault(str(r["series_id"]), []).append(r)
    rows: list[tuple[float, Row]] = []
    for series_id in sorted(groups):
        points = groups[series_id]
        base = [float(r["value"]) for r in points if _in(data.baseline, int(r["t_ns"]))]
        inc = [float(r["value"]) for r in points if _in(data.incident, int(r["t_ns"]))]
        if not base or not inc:
            continue
        b_med = statistics.median(base)
        mad = statistics.median(abs(v - b_med) for v in base)
        i_med = statistics.median(inc)
        z = (i_med - b_med) / max(limits.mad_factor * mad, limits.min_scale)
        row = {
            "series_id": series_id,
            "family": points[0]["family"],
            "klass": points[0]["klass"],
            "baseline_median": _num(b_med),
            "baseline_mad": _num(mad),
            "incident_median": _num(i_med),
            "incident_max": _num(max(inc)),
            "robust_z": _num(z),
            "direction": _direction(z),
        }
        rows.append((abs(z), row))
    rows.sort(key=lambda zr: (-zr[0], zr[1]["series_id"]))
    cap = limits.compare_windows_rows
    return [r for _, r in rows[:cap]], len(rows) > cap


def _edge_stat(data: ToolData, caller: str, callee: str, window: str, column: str) -> object:
    for r in data.cube_edges:
        if r["caller"] == caller and r["callee"] == callee and r["window"] == window:
            return _num(r[column])
    return None


def _neighbours(data: ToolData, entity: str) -> list[tuple[str, str, Row]]:
    """(direction, node, graph edge) of every caller and callee of `entity`, sorted."""
    found: list[tuple[str, str, Row]] = []
    for e in data.graph_edges:
        if e["src"] == entity:
            found.append(("callee", str(e["dst"]), e))
        if e["dst"] == entity:
            found.append(("caller", str(e["src"]), e))
    return sorted(found, key=lambda t: (t[0], t[1]))


def _neighbors(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    entity = _entity(data, args)
    rows: list[Row] = []
    for direction, node, e in _neighbours(data, entity):
        caller, callee = (entity, node) if direction == "callee" else (node, entity)
        rows.append(
            {
                "node": node,
                "direction": direction,
                "anomalous": e["anomalous"],
                "weight": _num(e["weight"]),
                "calls_incident": e["calls_incident"],
                "error_rate_baseline": _edge_stat(data, caller, callee, "baseline", "error_rate"),
                "error_rate_incident": _edge_stat(data, caller, callee, "incident", "error_rate"),
                "p99_callee_ms_baseline": _edge_stat(data, caller, callee, "baseline", "p99_callee_ms"),
                "p99_callee_ms_incident": _edge_stat(data, caller, callee, "incident", "p99_callee_ms"),
            }
        )
    cap = limits.neighbors_rows
    return rows[:cap], len(rows) > cap


def _timeline(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    entity = _entity(data, args)
    group = {entity} | {node for _, node, _ in _neighbours(data, entity)}
    rows: list[Row] = []

    def add(kind: str, who: str, what: str, t_ns: int, proximity: object = None) -> None:
        rows.append(
            {"type": kind, "entity": who, "kind": what, "t_rel_s": data.rel_s(t_ns), "proximity": proximity}
        )

    for c in data.changes:
        if c["entity"] in group:
            add("change", str(c["entity"]), str(c["kind"]), int(c["t_ns"]), _num(c["proximity"]))
    for o in data.onsets:
        if o["service"] in group:
            for side in ("external", "internal"):
                t_ns = o[f"{side}_onset_ns"]
                if t_ns is not None:
                    add(f"onset_{side}", str(o["service"]), str(o[f"{side}_onset_source"] or ""), int(t_ns))
    for t in data.templates:
        if t["service"] in group and t["count_baseline"] == 0 and t["count_incident"] > 0:
            add("template_new", str(t["service"]), str(t["template_id"]), int(t["first_seen_ns"]))
    rows.sort(key=lambda r: (r["t_rel_s"], r["type"], r["entity"], r["kind"]))
    cap = limits.timeline_rows
    return rows[:cap], len(rows) > cap


def _top_templates(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    entity = _entity(data, args)
    mine = [t for t in data.templates if t["service"] == entity]
    mine.sort(key=lambda t: (-(t["count_incident"] - t["count_baseline"]), t["template_id"]))
    rows = [
        {
            "template_id": t["template_id"],
            "template": fence_log(str(t["template"]), limits.template_chars),
            "count_baseline": t["count_baseline"],
            "count_incident": t["count_incident"],
            "error_level": t["error_level"],
            "first_seen_rel_s": data.rel_s(int(t["first_seen_ns"])),
        }
        for t in mine[: limits.top_templates_k]
    ]
    return rows, len(mine) > limits.top_templates_k


def _trace_paths(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    entity = _entity(data, args)
    share = {(str(r["window"]), str(r["service"])): r["cp_share_mean"] for r in data.critical_path}
    paths = sorted((p for p in data.graph_paths if p["candidate"] == entity), key=lambda p: p["path_rank"])
    truncated = len(paths) > limits.trace_paths
    rows: list[Row] = []
    for p in paths[: limits.trace_paths]:
        nodes = [str(n) for n in p["nodes"]]
        truncated = truncated or len(nodes) > limits.trace_path_nodes
        rows.append(
            {
                "path_rank": p["path_rank"],
                "anomalous_fraction": _num(p["anomalous_fraction"]),
                "nodes": [
                    {
                        "node": n,
                        "cp_share_baseline": _num(share.get(("baseline", n))),
                        "cp_share_incident": _num(share.get(("incident", n))),
                    }
                    for n in nodes[: limits.trace_path_nodes]
                ],
            }
        )
    return rows, truncated


def _evidence(data: ToolData, args: Mapping[str, str], limits: ToolLimits) -> tuple[list[Row], bool]:
    atom_id = args.get("atom_id", "")
    if not atom_id:
        raise ToolError("missing_argument")
    found = [a for a in data.evidence if a["atom_id"] == atom_id]
    if not found:
        raise ToolError("unknown_atom")
    atom = found[0]
    refs = [str(r) for r in atom["refs"]]
    row = {k: _num(v) for k, v in atom.items() if k != "refs"}
    return [{**row, "refs": refs[: limits.evidence_refs]}], len(refs) > limits.evidence_refs


type _Tool = Callable[[ToolData, Mapping[str, str], ToolLimits], tuple[list[Row], bool]]

_TABLE: Final[Mapping[str, _Tool]] = {
    "compare_windows": _compare_windows,
    "evidence": _evidence,
    "neighbors": _neighbors,
    "timeline": _timeline,
    "top_templates": _top_templates,
    "trace_paths": _trace_paths,
}


def run_tool(tool: str, args: Mapping[str, str], data: ToolData, limits: ToolLimits) -> ToolOutcome:
    """Run one non-sql tool; a bad argument or unknown name is an `ok = false` result, never raised."""
    used = {k: v for k, v in args.items() if k in TOOL_ARGS.get(tool, ())}
    function = _TABLE.get(tool)
    if function is None:
        return finish(
            tool, used, [], truncated=False, error="unknown_tool", max_chars=limits.max_result_chars
        )
    try:
        rows, truncated = function(data, used, limits)
    except ToolError as exc:
        return finish(tool, used, [], truncated=False, error=exc.code, max_chars=limits.max_result_chars)
    return finish(tool, used, rows, truncated=truncated, error=None, max_chars=limits.max_result_chars)
