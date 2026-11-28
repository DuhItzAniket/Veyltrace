"""The `sql` tool of `investigate` mode: one read-only SELECT over the run's own artifacts (08 §3.7).

Why DuckDB in memory, locked: the model may ask a question no fixed tool answers, but it must never
read a file, attach a database, change a setting or write. So the connection is in memory with one
thread (deterministic aggregates), the allow-listed tables are copied in through the contract
loaders, and then external access is switched off and the configuration locked. Before a query runs,
code checks it is exactly one SELECT and contains no deny-listed token (defence in depth: the lock
already stops file access). Results are sorted by every column unless the query orders them itself,
then capped in rows, columns, cell and total characters, so they are a pure function of the run.

The wall-clock guard (`tools.sql.timeout_ms`) is only a safety net; a timeout is a recorded tool
error. Tool results are recomputed on replay, so a timeout that does not recur on the replaying host
changes the next prompt and replay stops with a CassetteMiss, never with a silent difference.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, Final, Self, cast

import duckdb

from veyltrace_contracts import models
from veyltrace_core import duck, io
from veyltrace_core.context import RunContext
from veyltrace_relentra.settings import SqlLimits
from veyltrace_relentra.tools import ToolOutcome, finish, sig3

__all__ = ["DENIED_PREFIXES", "DENIED_WORDS", "MAX_QUERY", "VIEWS", "SqlTool", "denied_token"]

#: View name -> contract it is copied from (08 §3.7 view table).
_TABLE_VIEWS: Final[Mapping[str, str]] = {
    "anomalies": "anomalies",
    "changes": "changes",
    "critical_path": "signal_cube.critical_path",
    "edges": "signal_cube.edges",
    "evidence": "evidence",
    "graph_edges": "graph.edges",
    "graph_nodes": "graph.nodes",
    "graph_paths": "graph.paths",
    "series": "signal_cube.series",
    "templates": "signal_cube.templates",
}
_SLATE_DDL: Final = (
    "CREATE TABLE slate_candidates (rank INTEGER, service VARCHAR, mode VARCHAR, "
    "fault_class VARCHAR, indicator VARCHAR, fused_score DOUBLE)"
)
_ONSETS_DDL: Final = (
    "CREATE TABLE onsets_per_service (service VARCHAR, external_onset_ns BIGINT, "
    "external_onset_source VARCHAR, internal_onset_ns BIGINT, internal_onset_source VARCHAR, "
    "silent BOOLEAN)"
)
#: Every view the model may query, in byte order (08 §3.7).
VIEWS: Final[tuple[str, ...]] = tuple(sorted({*_TABLE_VIEWS, "onsets_per_service", "slate_candidates"}))
#: The query length the probe schema allows (08 §3.3 `query` ≤ 600 chars).
MAX_QUERY: Final = 600
#: Words rejected before execution (08 §3.7), plus functions that read settings or run SQL from a
#: string, so the token check cannot be bypassed through a string literal.
DENIED_WORDS: Final = frozenset(
    {"attach", "call", "copy", "current_setting", "export", "getenv", "glob", "install", "load",
     "pragma", "query", "query_table", "set"}
)  # fmt: skip
DENIED_PREFIXES: Final = ("read_", "duckdb_", "pragma_")
_WORD_RE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_LOAD_NAME: Final = "_vt_load"
_ORDER_MODIFIER: Final = "ORDER_MODIFIER"
_MAX_ERROR: Final = 200
_MS_PER_S: Final = 1000.0


def denied_token(query: str) -> str | None:
    """The first deny-listed word of `query` (case-insensitive), or None."""
    for word in _WORD_RE.findall(query):
        lower = word.lower()
        if lower in DENIED_WORDS or lower.startswith(DENIED_PREFIXES):
            return lower
    return None


def _cell(value: object, max_chars: int) -> object:
    """A JSON-safe, capped cell: floats by the tools' formatter, everything else as capped text."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return sig3(value) if math.isfinite(value) else None
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return text[:max_chars]


def _error(exc: Exception) -> str:
    first = (str(exc).splitlines() or [type(exc).__name__])[0]
    return f"sql_error: {first}"[:_MAX_ERROR]


class SqlTool:
    """The connection of one investigate run, opened at the first `sql` call and closed at the end."""

    def __init__(
        self, ctx: RunContext, slate: models.Slate, onsets: models.Onsets, limits: SqlLimits
    ) -> None:
        self._ctx = ctx
        self._slate = slate
        self._onsets = onsets
        self._limits = limits
        self._con: duckdb.DuckDBPyConnection | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    def _connect(self) -> duckdb.DuckDBPyConnection:
        if self._con is not None:
            return self._con
        cfg = {duck.SECTION: {"threads": 1, "memory_limit": self._limits.memory_limit}}
        con = duck.connect(cfg, self._ctx.run_dir)
        try:
            for view, contract in sorted(_TABLE_VIEWS.items()):
                table = (
                    self._ctx.read_table(contract) if self._ctx.exists(contract) else io.empty_table(contract)
                )
                con.register(_LOAD_NAME, table)
                con.execute(f"CREATE TABLE {view} AS SELECT * FROM {_LOAD_NAME}")  # constant names
                con.unregister(_LOAD_NAME)
            con.execute(_SLATE_DDL)
            slate = [
                (c.rank, c.service, c.mode, c.fault_class, c.indicator, c.fused_score)
                for c in self._slate.candidates
            ]
            if slate:
                con.executemany("INSERT INTO slate_candidates VALUES (?, ?, ?, ?, ?, ?)", slate)
            con.execute(_ONSETS_DDL)
            onsets = [
                (o.service, o.external_onset_ns, o.external_onset_source, o.internal_onset_ns,
                 o.internal_onset_source, o.silent)
                for o in self._onsets.per_service
            ]  # fmt: skip
            if onsets:
                con.executemany("INSERT INTO onsets_per_service VALUES (?, ?, ?, ?, ?, ?)", onsets)
            con.execute("SET enable_external_access = false")
            con.execute("SET lock_configuration = true")
        except BaseException:
            con.close()
            raise
        self._con = con
        return con

    def _ordered(self, con: duckdb.DuckDBPyConnection, body: str) -> bool:
        """True when the statement's top-level node has its own ORDER BY."""
        found = con.execute("SELECT json_serialize_sql(?)", [body]).fetchone()
        tree: dict[str, Any] = json.loads(str(found[0])) if found is not None else {}
        statements = cast("list[dict[str, Any]]", tree.get("statements") or [{}])
        node = cast("dict[str, Any]", statements[0].get("node") or {})
        modifiers = cast("list[dict[str, Any]]", node.get("modifiers") or [])
        return any(m.get("type") == _ORDER_MODIFIER for m in modifiers)

    def _execute(self, con: duckdb.DuckDBPyConnection, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
        timer = threading.Timer(self._limits.timeout_ms / _MS_PER_S, con.interrupt)
        timer.start()
        try:
            cursor = con.execute(sql)
            rows = cursor.fetchall()
            columns = [str(d[0]) for d in cursor.description or ()]
        finally:
            timer.cancel()
        return columns, rows

    def run(self, query: str) -> ToolOutcome:
        """Check and run one query; every refusal or failure is an `ok = false` result."""
        limits, args = self._limits, {"query": query}

        def fail(code: str) -> ToolOutcome:
            extra: dict[str, Any] = {"columns": []}
            return finish(
                "sql", args, [], truncated=False, error=code, max_chars=limits.max_result_chars, extra=extra
            )

        if not query.strip():
            return fail("missing_argument")
        if len(query) > MAX_QUERY:
            return fail("query_too_long")
        token = denied_token(query)
        if token is not None:
            return fail(f"denied_token: {token}")
        con = self._connect()
        try:
            statements = con.extract_statements(query)
        except duckdb.Error as exc:
            return fail(_error(exc).replace("sql_error", "parse_error", 1))
        if len(statements) != 1:
            return fail("multiple_statements")
        statement = statements[0]
        if statement.type != duckdb.StatementType.SELECT:
            return fail("not_select")
        body = statement.query.strip().rstrip(";")
        try:
            order = "" if self._ordered(con, body) else "ORDER BY ALL "
            columns, rows = self._execute(con, f"SELECT * FROM ({body}) {order}LIMIT {limits.max_rows + 1}")
        except duckdb.InterruptException:
            return fail("timeout")
        except duckdb.Error as exc:
            return fail(_error(exc))
        truncated = len(rows) > limits.max_rows or len(columns) > limits.max_cols
        shown: Sequence[str] = columns[: limits.max_cols]
        cells = [
            [_cell(v, limits.max_cell_chars) for v in row[: limits.max_cols]]
            for row in rows[: limits.max_rows]
        ]
        return finish(
            "sql",
            args,
            cells,
            truncated=truncated,
            error=None,
            max_chars=limits.max_result_chars,
            extra={"columns": list(shown)},
        )
