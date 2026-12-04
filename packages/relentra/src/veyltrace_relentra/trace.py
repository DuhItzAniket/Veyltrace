"""The trace and budget bookkeeping both modes share (08 §5.3; 03 §9.1 `budget_used`).

Why one module: `brief` and `investigate` must write `agent_trace.jsonl` lines of the same shape and
sum `budget_used` the same way, from what the cassette records (usage and `latency_ms`), so a
replay makes the same budget decisions as the recording (08 §5.1 rule 1).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from veyltrace_core import io
from veyltrace_llm.request import Completion

__all__ = ["Budget", "Trace"]

_LINE_FIELDS: Final = (
    "request_sha256", "response_sha256", "tool", "args", "result_sha256", "summary", "state", "detail",
)  # fmt: skip


class Trace:
    """Lines of `agent_trace.jsonl`; the writer fills `seq` and the hash chain (08 §5.3)."""

    def __init__(self, writer: io.JsonlWriter) -> None:
        self._writer = writer
        self._seq = 0

    @property
    def next_seq(self) -> int:
        """The `seq` the next line gets: a `tool_call` line's seq is its `tc:<seq>` id."""
        return self._seq

    def _append(self, line: Mapping[str, Any]) -> None:
        self._writer.append({**dict.fromkeys(_LINE_FIELDS), **line})
        self._seq += 1

    def state(self, name: str, detail: str | None = None) -> None:
        self._append({"type": "state", "state": name, "detail": detail})

    def call(self, key: str, response_sha256: str) -> None:
        self._append({"type": "llm_call", "request_sha256": key, "response_sha256": response_sha256})

    def tool(self, tool: str, args: Mapping[str, str], result_sha256: str, summary: str) -> int:
        """Write a `tool_call` line and return its seq, the id claims cite as `tc:<seq>`."""
        seq = self._seq
        line = {"tool": tool, "args": dict(args), "result_sha256": result_sha256, "summary": summary}
        self._append({"type": "tool_call", **line})
        return seq


@dataclass
class Budget:
    """`budget_used`, summed from what the cassette records (03 §9.1)."""

    turns: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    wall_ms: float = 0.0

    def add(self, completion: Completion | None) -> None:
        self.turns += 1
        if completion is not None:
            self.tokens_in += completion.usage.tokens_in
            self.tokens_out += completion.usage.tokens_out
            self.wall_ms += completion.latency_ms

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def as_json(self) -> dict[str, Any]:
        return {
            "turns": self.turns,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "wall_ms": self.wall_ms,
        }
