"""The investigate `sql` tool: allow-list, locked connection, canonical order and caps (08 §3.7, §7)."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path

import pytest

from veyltrace_contracts import models
from veyltrace_core import io
from veyltrace_core.testing import VARIANTS, fixture_run_dir, make_context
from veyltrace_relentra.settings import SqlLimits, investigate_settings
from veyltrace_relentra.sql import VIEWS, SqlTool, denied_token

CASE = "synth-01@fake"


@pytest.fixture(scope="module")
def run_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return fixture_run_dir(CASE, tmp_path_factory.mktemp("sql"), through="causatrix")


def _tool(run_dir: Path, **changes: int) -> SqlTool:
    ctx = make_context("relentra", run_dir, ai_mode="record", overrides=VARIANTS[CASE].overrides)
    limits: SqlLimits = dataclasses.replace(investigate_settings(ctx.config).tools.sql, **changes)
    slate = io.read_model("slate", run_dir, models.Slate)
    onsets = io.read_model("onsets", run_dir, models.Onsets)
    return SqlTool(ctx, slate, onsets, limits)


@pytest.fixture
def sql(run_dir: Path) -> Iterator[SqlTool]:
    with _tool(run_dir) as tool:
        yield tool


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("ATTACH 'other.db' AS o", "denied_token: attach"),
        ("COPY series TO 'out.csv'", "denied_token: copy"),
        ("SELECT * FROM read_parquet('evidence.parquet')", "denied_token: read_parquet"),
        ("PRAGMA version", "denied_token: pragma"),
        ("SET threads = 4", "denied_token: set"),
        ("SELECT * FROM glob('*')", "denied_token: glob"),
        ("SELECT * FROM duckdb_settings()", "denied_token: duckdb_settings"),
        ("SELECT * FROM query('SELECT 1')", "denied_token: query"),
        ("SELECT 1; SELECT 2", "multiple_statements"),
        ("INSERT INTO graph_nodes VALUES ('x', 'service', false, [])", "not_select"),
        ("DROP TABLE series", "not_select"),
        ("", "missing_argument"),
        ("SELECT " + "1, " * 300 + "1", "query_too_long"),
    ],
)
def test_rejected_queries_never_run(sql: SqlTool, query: str, error: str) -> None:
    outcome = sql.run(query)
    assert outcome.result["ok"] is False and outcome.result["error"] == error
    assert outcome.result["rows"] == [] and outcome.result["columns"] == []


def test_a_parse_error_is_reported(sql: SqlTool) -> None:
    error = sql.run("SELEC node FROM graph_nodes").result["error"]
    assert isinstance(error, str) and error.startswith("parse_error:")


def test_file_access_is_off_even_without_a_denied_token(sql: SqlTool, run_dir: Path) -> None:
    path = io.path_of("evidence", run_dir).as_posix()
    outcome = sql.run(f"SELECT * FROM '{path}'")  # a file path literal names no denied word
    assert outcome.result["ok"] is False
    assert "Permission" in str(outcome.result["error"])


def test_every_view_is_queryable(sql: SqlTool) -> None:
    for view in VIEWS:
        assert sql.run(f"SELECT count(*) AS n FROM {view}").result["ok"], view


def test_rows_are_sorted_by_all_columns_unless_the_query_orders_them(sql: SqlTool) -> None:
    rows = sql.run("SELECT kind, node FROM graph_nodes").result["rows"]
    assert rows == sorted(rows)
    desc = sql.run("SELECT node FROM graph_nodes ORDER BY node DESC").result["rows"]
    assert desc == sorted(desc, reverse=True)
    slate = sql.run("SELECT rank, service FROM slate_candidates ORDER BY rank").result
    assert slate["columns"] == ["rank", "service"] and [r[0] for r in slate["rows"]][:2] == [1, 2]


def test_caps_rows_columns_and_cells(run_dir: Path) -> None:
    with _tool(run_dir, max_rows=2, max_cols=2, max_cell_chars=3) as tool:
        result = tool.run("SELECT node, kind, is_entry FROM graph_nodes").result
    assert result["truncated"] and len(result["rows"]) == 2 and result["columns"] == ["node", "kind"]
    assert all(len(cell) <= 3 for row in result["rows"] for cell in row)


def test_total_size_is_capped(run_dir: Path) -> None:
    with _tool(run_dir, max_result_chars=200) as tool:
        outcome = tool.run("SELECT series_id, t_ns, value FROM series")
    assert outcome.result["truncated"] and len(outcome.text) <= 200


def test_a_runaway_query_times_out(run_dir: Path) -> None:
    with _tool(run_dir, timeout_ms=1) as tool:
        outcome = tool.run("SELECT count(*) FROM series a, series b, series c")
    assert outcome.result["ok"] is False and outcome.result["error"] == "timeout"


def test_denied_token_ignores_case_and_matches_words_only() -> None:
    assert denied_token("select * from Graph_Nodes OFFSET 1") is None  # OFFSET is not SET
    assert denied_token("SELECT calls FROM edges") is None  # calls is not CALL
    assert denied_token("select * from READ_CSV('x')") == "read_csv"
