"""Per-turn schemas and checks of `investigate` mode (08 §3.3 per-turn schema table).

Why one small flat schema per state: code owns the loop, so the model can only choose among the
actions code allows in that state. Every field is required and `""` means "not applicable", as in
brief mode. A provider may ignore the schema, so the reply is checked again in code; entity, signal
and atom values are left to the tools, which answer an unknown one with an `ok = false` result the
model sees (08 §3.3 "a tool error ... counts as one tool call").
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from veyltrace_relentra.reply import Problem
from veyltrace_relentra.schema import EMPTY, CaseEnums, build_schema
from veyltrace_relentra.settings import BriefSettings
from veyltrace_relentra.sql import MAX_QUERY
from veyltrace_relentra.tools import ALL_SIGNALS, TOOL_ARGS, TOOLS

__all__ = [
    "MAX_WHY",
    "Emit",
    "Pick",
    "Stop",
    "ToolRequest",
    "check_pick",
    "check_probe",
    "emit_schema",
    "pick_schema",
    "probe_schema",
]

#: `why` of the pick and probe turns (08 §3.3: ≤ 200 chars).
MAX_WHY: Final = 200
_PICK_KEYS: Final = frozenset({"action", "service", "fault_class", "why"})
_PROBE_KEYS: Final = frozenset({"action", "tool", "entity", "signal", "atom_id", "query", "why"})


def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(properties),
        "properties": properties,
    }


def _why() -> dict[str, Any]:
    return {"type": "string", "maxLength": MAX_WHY}


def pick_schema(remaining: Sequence[str], enums: CaseEnums) -> dict[str, Any]:
    """`pick`: a service not picked yet and a fault class, or `stop` (with both slots `""`)."""
    return _closed(
        {
            "action": {"enum": ["pick", "stop"]},
            "service": {"enum": [*sorted(remaining), EMPTY]},
            "fault_class": {"enum": [*enums.fault_classes, EMPTY]},
            "why": _why(),
        }
    )


def probe_schema(enums: CaseEnums) -> dict[str, Any]:
    """`probe`: run one tool with the slots it uses, or `emit` the current hypothesis."""
    return _closed(
        {
            "action": {"enum": ["emit", "tool"]},
            "tool": {"enum": [*TOOLS, EMPTY]},
            "entity": {"enum": [*enums.nodes, EMPTY]},
            "signal": {"enum": [*enums.signals, ALL_SIGNALS, EMPTY]},
            "atom_id": {"enum": [*enums.atom_ids, EMPTY]},
            "query": {"type": "string", "maxLength": MAX_QUERY},
            "why": _why(),
        }
    )


def emit_schema(enums: CaseEnums, service: str, settings: BriefSettings) -> dict[str, Any]:
    """`emit`: one proposal item exactly as in brief mode (08 §3.4), for the picked service only;
    `enums.atom_ids` already holds this hypothesis's `tc:<seq>` ids."""
    item = copy.deepcopy(build_schema(enums, settings)["properties"]["proposals"]["items"])
    item["properties"]["service"] = {"enum": [service]}
    return cast("dict[str, Any]", item)


@dataclass(frozen=True)
class Pick:
    service: str
    fault_class: str


@dataclass(frozen=True)
class Stop:
    pass


@dataclass(frozen=True)
class ToolRequest:
    tool: str
    args: Mapping[str, str]


@dataclass(frozen=True)
class Emit:
    pass


def _object(value: object, keys: frozenset[str], path: str) -> Mapping[str, Any] | Problem:
    if not isinstance(value, Mapping):
        return Problem(path, "must be an object")
    item = cast("Mapping[str, Any]", value)
    if set(item) ^ keys:
        missing, extra = sorted(keys - set(item)), sorted(map(str, set(item) - keys))
        return Problem(path, f"missing keys {missing}, unknown keys {extra}")
    return item


def _text(item: Mapping[str, Any], key: str, limit: int, path: str) -> Problem | None:
    value = item[key]
    if not isinstance(value, str) or len(value) > limit:
        return Problem(path, f"{key} must be text of at most {limit} characters")
    return None


def check_pick(value: object, remaining: Sequence[str], enums: CaseEnums) -> Pick | Stop | Problem:
    """The pick reply, or the first problem with it."""
    item = _object(value, _PICK_KEYS, "pick")
    if isinstance(item, Problem):
        return item
    found = _text(item, "why", MAX_WHY, "pick")
    if found is not None:
        return found
    if item["action"] == "stop":
        return Stop()
    if item["action"] != "pick":
        return Problem("pick", f"unknown action {item['action']!r}")
    if item["service"] not in remaining:
        return Problem("pick", f"service {item['service']!r} is unknown or already picked")
    if item["fault_class"] not in enums.fault_classes:
        return Problem("pick", f"unknown fault_class {item['fault_class']!r}")
    return Pick(str(item["service"]), str(item["fault_class"]))


def check_probe(value: object) -> ToolRequest | Emit | Problem:
    """The probe reply, or the first problem with it. Argument values are the tool's to judge."""
    item = _object(value, _PROBE_KEYS, "probe")
    if isinstance(item, Problem):
        return item
    for key in ("tool", "entity", "signal", "atom_id"):
        if not isinstance(item[key], str):
            return Problem("probe", f"{key} must be text")
    for key, limit in (("query", MAX_QUERY), ("why", MAX_WHY)):
        found = _text(item, key, limit, "probe")
        if found is not None:
            return found
    if item["action"] == "emit":
        return Emit()
    if item["action"] != "tool":
        return Problem("probe", f"unknown action {item['action']!r}")
    if item["tool"] not in TOOLS:
        return Problem("probe", f"unknown tool {item['tool']!r}")
    tool = str(item["tool"])
    return ToolRequest(tool, {k: str(item[k]) for k in TOOL_ARGS[tool]})
