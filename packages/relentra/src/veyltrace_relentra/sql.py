"""The `sql` tool of `investigate` mode: one read-only SELECT over the run's own artifacts (08 §3.7).

Why DuckDB in memory, locked: the model may ask a question no fixed tool answers, but it must never
read a file, attach a database, change a setting or write. So the connection is in memory with one
thread (deterministic aggregates), the allow-listed tables are copied in through the contract
loaders, and then external access is switched off and the configuration locked. Before a query runs,
code checks it is exactly one SELECT, contains no deny-listed token, and, on DuckDB's parse tree,
reads only the allow-listed views (or its own CTEs), calls only generator table functions, calls no
function whose value depends on the host, the clock or a random source, and has no SAMPLE. The
catalog views (`pg_catalog`, `information_schema`, `sqlite_master`, ...) expose host paths and
settings, so they are refused like files are. Results are sorted by every column unless the query
orders them itself, then capped in rows, columns, cell and total characters, so they are a pure
function of the run.

The wall-clock guard (`investigate.tools.sql.timeout_ms`) is only a safety net; a timeout is a recorded tool
error. Tool results are recomputed on replay, so a timeout that does not recur on the replaying host
changes the next prompt and replay stops with a CassetteMiss, never with a silent difference.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from types import TracebackType
from typing import Any, Final, Self, cast

import duckdb

from veyltrace_contracts import models
from veyltrace_core import duck, io
from veyltrace_core.context import RunContext
from veyltrace_relentra.settings import SqlLimits
from veyltrace_relentra.tools import LOG_FENCE, ToolOutcome, fence_log, finish, sig3

__all__ = [
    "ALLOWED_TABLE_FUNCTIONS",
    "DENIED_FUNCTIONS",
    "DENIED_PREFIXES",
    "DENIED_WORDS",
    "MAX_QUERY",
    "VIEWS",
    "SqlTool",
    "denied_token",
    "tree_problem",
]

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
#: The only table functions a query may call: generators over their own arguments (a priori).
ALLOWED_TABLE_FUNCTIONS: Final = frozenset({"generate_series", "range", "unnest"})
#: Scalar functions refused on the parse tree: their value depends on the host, its settings, the
#: clock or a random source, or they run SQL from a value (a priori; 08 §3.7 pure-function rule).
DENIED_FUNCTIONS: Final = frozenset(
    {"current_date", "current_localtime", "current_localtimestamp", "current_setting",
     "current_time", "current_timestamp", "gen_random_uuid", "get_current_time",
     "get_current_timestamp", "getenv", "getvariable", "json_execute_serialized_sql", "localtime",
     "localtimestamp", "now", "random", "setseed", "today", "transaction_timestamp",
     "txid_current", "uuid", "uuidv4", "uuidv7", "version", "which_secret"}
)  # fmt: skip
#: Schema and catalog qualifiers that name the run's own tables (the in-memory database).
_SCHEMAS: Final = frozenset({"", "main"})
_CATALOGS: Final = frozenset({"", "memory"})
#: Table-reference node types of the parse tree that read nothing by themselves.
_PLAIN_REFS: Final = frozenset({"EMPTY", "EXPRESSION_LIST", "JOIN", "PIVOT", "SUBQUERY"})
#: `DESCRIBE <query>` and `SUMMARIZE <query>`; the other SHOW forms list the catalog.
_SHOW_TYPES: Final = frozenset({"DESCRIBE", "SUMMARY"})
_WORD_RE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_LOAD_NAME: Final = "_vt_load"
#: Columns of free log text, stored fenced so that no query returns them unfenced (08 §5.4 rule 4).
_LOG_COLUMNS: Final[Mapping[str, str]] = {"templates": "template"}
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


def _walk(node: object) -> Iterator[dict[str, Any]]:
    """Every object of a `json_serialize_sql` tree, depth first in document order."""
    stack: list[object] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            mapping = cast("dict[str, Any]", item)
            yield mapping
            stack.extend(reversed(list(mapping.values())))
        elif isinstance(item, list):
            stack.extend(reversed(cast("list[object]", item)))


def _is_table_ref(node: Mapping[str, Any]) -> bool:
    """Table references carry `alias` and `sample` and no expression `class`."""
    return isinstance(node.get("type"), str) and "class" not in node and "alias" in node and "sample" in node


def _ref_problem(node: Mapping[str, Any], ctes: frozenset[str], catalog: frozenset[str]) -> str | None:
    kind = str(node["type"])
    if kind == "BASE_TABLE":
        name = str(node.get("table_name", "")).lower()
        schema = str(node.get("schema_name", "")).lower()
        database = str(node.get("catalog_name", "")).lower()
        own = name in VIEWS or (name in ctes and name not in catalog)
        if schema in _SCHEMAS and database in _CATALOGS and own:
            return None
        return f"denied_table: {'.'.join(p for p in (database, schema, name) if p)}"
    if kind == "TABLE_FUNCTION":
        function = cast("Mapping[str, Any]", node.get("function") or {})
        name = str(function.get("function_name", "")).lower()
        return None if name in ALLOWED_TABLE_FUNCTIONS else f"denied_table_function: {name}"
    if kind == "SHOW_REF":
        ok = node.get("show_type") in _SHOW_TYPES and not node.get("table_name")
        return None if ok else "denied_table: show"
    return None if kind in _PLAIN_REFS else f"denied_table: {kind.lower()}"


def _cte_names(nodes: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    names: set[str] = set()
    for node in nodes:
        cte_map = node.get("cte_map")
        if isinstance(cte_map, dict):
            entries = cast("list[dict[str, Any]]", cast("dict[str, Any]", cte_map).get("map") or [])
            names.update(str(entry.get("key", "")).lower() for entry in entries)
    return frozenset(names)


def _function_problem(node: Mapping[str, Any]) -> str | None:
    name = ""
    if node.get("class") == "FUNCTION":
        name = str(node.get("function_name", "")).lower()
    elif node.get("class") == "COLUMN_REF":  # `SELECT current_date` parses as a column
        parts = cast("list[str]", node.get("column_names") or [])
        name = parts[0].lower() if len(parts) == 1 else ""
    return f"denied_function: {name}" if name in DENIED_FUNCTIONS else None


def tree_problem(tree: Mapping[str, Any], catalog: frozenset[str]) -> str | None:
    """Why a parsed SELECT may not run, or None (the parse-tree allow-list of 08 §3.7).

    `catalog` is every table and view name of the connection outside the allow-listed views. A
    CTE may not take one of those names: a bare reference outside the CTE's scope would then
    reach the catalog object.
    """
    if tree.get("error"):
        return "not_select"
    nodes = list(_walk(tree.get("statements") or []))
    ctes = _cte_names(nodes)
    for node in nodes:
        problem = _function_problem(node)
        if problem is None and _is_table_ref(node):
            problem = _ref_problem(node, ctes, catalog)
        if problem is None and node.get("sample") is not None:
            problem = "denied_clause: sample"  # a sample draws its rows at random
        if problem is not None:
            return problem
    return None


def _cell(value: object, max_chars: int) -> object:
    """A JSON-safe, capped cell: floats by the tools' formatter, everything else as capped text."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return sig3(value) if math.isfinite(value) else None
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    if len(text) > max_chars and text.startswith(LOG_FENCE[0]) and text.endswith(LOG_FENCE[1]):
        return text[: max(0, max_chars - len(LOG_FENCE[1]))] + LOG_FENCE[1]  # a cut keeps its fence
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
        self._catalog: frozenset[str] = frozenset()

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
            for view, column in sorted(_LOG_COLUMNS.items()):
                cells = con.execute(f"SELECT rowid, {column} FROM {view} WHERE {column} IS NOT NULL")
                fenced = [(fence_log(str(text)), rowid) for rowid, text in cells.fetchall()]
                if fenced:
                    con.executemany(f"UPDATE {view} SET {column} = ? WHERE rowid = ?", fenced)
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
            names = con.execute(
                "SELECT lower(table_name) FROM duckdb_tables() "
                "UNION SELECT lower(view_name) FROM duckdb_views()"
            ).fetchall()
            self._catalog = frozenset(str(n[0]) for n in names) - frozenset(VIEWS)
            con.execute("SET enable_external_access = false")
            con.execute("SET lock_configuration = true")
        except BaseException:
            con.close()
            raise
        self._con = con
        return con

    @staticmethod
    def _tree(con: duckdb.DuckDBPyConnection, body: str) -> dict[str, Any]:
        """DuckDB's own parse tree of one SELECT."""
        found = con.execute("SELECT json_serialize_sql(?)", [body]).fetchone()
        return cast("dict[str, Any]", json.loads(str(found[0]))) if found is not None else {"error": True}

    @staticmethod
    def _ordered(tree: Mapping[str, Any]) -> bool:
        """True when the statement's top-level node has its own ORDER BY."""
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
            tree = self._tree(con, body)
        except duckdb.Error as exc:
            return fail(_error(exc).replace("sql_error", "parse_error", 1))
        problem = tree_problem(tree, self._catalog)
        if problem is not None:
            return fail(problem)
        try:
            order = "" if self._ordered(tree) else "ORDER BY ALL "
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
