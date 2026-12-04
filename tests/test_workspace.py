"""Workspace skeleton invariants (R-02 bootstrap): members, package layout, entry points, config files.

Why: the bootstrap PR turns on every CI job at once. A missing workspace member, an unregistered
engine, a package `__init__` that imports something, or a config file without its owner header
must fail here with a clear message, not as an import error deep inside the pipeline.
These tests read files and installed distribution metadata only; they never import the engine
stubs, which depend on core modules written later in R-02.
"""

from __future__ import annotations

import ast
import os
import tomllib
from importlib.metadata import distribution, entry_points
from pathlib import Path
from typing import Any

import pytest
import yaml

from veyltrace_contracts.predicates import PREDICATES

ROOT = Path(__file__).resolve().parents[1]

# The ten engines in pipeline order (AGENTS §1) and the other workspace packages (02 §8).
ENGINES = (
    "infralume",
    "signalyth",
    "anomara",
    "causync",
    "causalith",
    "faultloom",
    "causatrix",
    "relentra",
    "causentra",
    "causivra",
)
PACKAGES = ("core", *ENGINES, "llm", "gateway")
CONFIG_SECTIONS = ("core", *ENGINES, "llm", "gateway")
VERSION = "1.0.1"  # the release version, one for every workspace package
# Engine-to-engine dependencies a spec allows, beyond core + contracts (at most these).
SPEC_ENGINE_DEPS: dict[str, tuple[str, ...]] = {
    "anomara": ("veyltrace-causalith",),  # 03-anomara §5: the shared entry rule veyltrace_causalith.entry
}
NUMERIC_PARAM_TYPES = ("float", "int")
RUN_STUB_ARITY = 2  # run_stub(ctx, engine_name)

# 03 §7, "Default weight" column of the predicate library table.
DEFAULT_WEIGHTS = {
    "zscore_above": 0.10,
    "onset_before": 0.10,
    "edge_anomalous": 0.10,
    "self_time_share_above": 0.10,
    "change_before_onset": 0.10,
    "template_new_in_incident": 0.05,
    "error_rate_above": 0.05,
    "silent": 0.10,
    "on_critical_path": 0.05,
    "peer_gap_above": 0.10,
}


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_bytes().decode("utf-8"))


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_bytes())


def _package_dir(name: str) -> Path:
    return ROOT / "bench" if name == "bench" else ROOT / "packages" / name


def test_root_is_a_virtual_workspace_with_all_members() -> None:
    root = _toml(ROOT / "pyproject.toml")
    assert "project" not in root, "the root must stay a virtual workspace (nothing is built from it)"
    members = root["tool"]["uv"]["workspace"]["members"]
    expected = [f"packages/{p}" for p in PACKAGES] + ["bench", "contracts/generated/python"]
    assert sorted(members) == sorted(expected)
    for member in members:
        assert (ROOT / member / "pyproject.toml").is_file(), member


# 09 §2.1 and §5 (allowed imports): Causentra imports Causatrix's rank(), classify() and views, and
# FaultLoom's predicate library, validate() and atom_sources(); beside the #98 table above.
SPEC_ENGINE_DEPS["causentra"] = ("veyltrace-causatrix", "veyltrace-faultloom")
# 06 §3.6 step 6 and 05 §3.7: FaultLoom's claim pass calls Causalith's pure intervention_test() for T8.
SPEC_ENGINE_DEPS["faultloom"] = ("veyltrace-causalith",)
# 08 §2.1, §5.4: Relentra uses FaultLoom's cards, predicate library and validate(), and the LLM client.
SPEC_ENGINE_DEPS["relentra"] = ("veyltrace-faultloom", "veyltrace-llm")
# 10 §3.2 and §5 item 5: Causivra narrates the card summary through the LLM client (#460).
SPEC_ENGINE_DEPS["causivra"] = ("veyltrace-llm",)
# 04 §5.4 item 6, 09 §3.8: bench fits tau_nf on Causentra's NO_FAULT statistic M with Causentra's own
# code (no second implementation, #373); bench imports engines only outside the isolation scope.
# The Nezha answer keys (#451) take case keys, fault order and service names from Infralume's Nezha
# layout and name rules, so key and run share one id and one service name (#436 review).
SPEC_ENGINE_DEPS["bench"] = ("veyltrace-causentra", "veyltrace-infralume")
# 06 §3.3: the live receiver decodes OTLP through Infralume's converter veyltrace_infralume.otlp (O-07, #24);
# the gateway passes it to create_otlp_app instead of the test stub (X-10, #43; G2 in docs/06-live-demo.md).
# 06 §3.2, §7: the /health probe uses veyltrace_llm's settings, localhost guard and transport (no
# prompt). 06 §3.4: the alert watcher calls Anomara's public detect_alert on the buffer, and
# /live/series shows Anomara's entry SLIs with Causalith's shared entry rule (#679). 06 §4: the MCP
# verify_hypothesis tool checks a caller's claims with FaultLoom's public validate (X-12, #679).
SPEC_ENGINE_DEPS["gateway"] = (
    "veyltrace-anomara",
    "veyltrace-causalith",
    "veyltrace-faultloom",
    "veyltrace-infralume",
    "veyltrace-llm",
)
WHEEL_EXTRA = {"bench": ["decoys/veyltrace_decoys", "stats/veyltrace_stats"]}  # Observe's (#326, #357)


@pytest.mark.parametrize("name", [*PACKAGES, "bench"])
def test_package_metadata(name: str) -> None:
    meta = _toml(_package_dir(name) / "pyproject.toml")
    project = meta["project"]
    assert project["name"] == f"veyltrace-{name}"
    assert project["version"] == VERSION
    assert project["requires-python"] == ">=3.12"
    assert meta["build-system"]["build-backend"] == "hatchling.build"
    allow = meta["tool"]["veyltrace"]["isolation"]["allow"]  # the lane fills it; test_isolation checks it
    assert isinstance(allow, list) and all(isinstance(a, str) and a for a in allow)
    deps = {d for d in project["dependencies"] if d.startswith("veyltrace-")}
    base = {"veyltrace-contracts"} if name == "core" else {"veyltrace-core", "veyltrace-contracts"}
    assert base <= deps <= base | set(SPEC_ENGINE_DEPS.get(name, ())), sorted(deps)
    sources = meta["tool"]["uv"]["sources"]
    assert all(sources[d] == {"workspace": True} for d in deps)
    module = _package_dir(name) / "src" / f"veyltrace_{name}"
    wheel = meta["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]
    assert wheel == [f"src/veyltrace_{name}", *WHEEL_EXTRA.get(name, [])]
    assert (module / "py.typed").is_file()


@pytest.mark.parametrize("name", [*PACKAGES, "bench"])
def test_package_init_is_import_free(name: str) -> None:
    path = _package_dir(name) / "src" / f"veyltrace_{name}" / "__init__.py"
    tree = ast.parse(path.read_bytes().decode("utf-8"))
    assert ast.get_docstring(tree), f"{path}: missing module docstring"
    imports = [n for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not imports, f"{path}: package __init__ must stay import-free (02 §9 isolation)"
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    assert constants.get("__version__") == VERSION
    if name != "core":
        assert isinstance(constants.get("ALGO_VERSION"), str)


def test_engine_entry_points_are_registered() -> None:
    found = {ep.name: ep.value for ep in entry_points(group="veyltrace.engines")}
    assert found == {e: f"veyltrace_{e}.api:run" for e in ENGINES}


@pytest.mark.parametrize("engine", ENGINES)
def test_engine_api_stub_shape(engine: str) -> None:
    path = ROOT / "packages" / engine / "src" / f"veyltrace_{engine}" / "api.py"
    tree = ast.parse(path.read_bytes().decode("utf-8"))
    runs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"]
    assert len(runs) == 1, f"{path}: exactly one top-level run()"
    assert [a.arg for a in runs[0].args.args] == ["ctx"]
    core_stubs = [
        n
        for n in ast.walk(tree)
        if (isinstance(n, ast.ImportFrom) and n.module == "veyltrace_core.stubs")
        or (isinstance(n, ast.Import) and any(a.name == "veyltrace_core.stubs" for a in n.names))
    ]
    if not core_stubs:
        return  # the package's own implementation (R-00 Reason stubs #9, or the lane's real engine)
    # Still core's R-02 bootstrap placeholder: it must be wired to its own engine name.
    names = [
        n.args[1].value
        for n in ast.walk(runs[0])
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "run_stub"
        and len(n.args) == RUN_STUB_ARITY
        and isinstance(n.args[1], ast.Constant)
    ]
    assert names == [engine], f"{path}: run_stub must receive its own engine name"


def test_cli_script_is_registered() -> None:
    scripts = {ep.name: ep.value for ep in distribution("veyltrace-core").entry_points}
    assert scripts.get("veyltrace") == "veyltrace_core.cli:app"


def test_config_files_exist_with_owner_header_and_no_wrapper_key() -> None:
    stems = sorted(p.stem for p in (ROOT / "config").glob("*.yaml"))
    assert stems == sorted(CONFIG_SECTIONS)
    for stem in CONFIG_SECTIONS:
        path = ROOT / "config" / f"{stem}.yaml"
        text = path.read_bytes().decode("utf-8")
        assert "\r" not in text, f"{path}: LF line endings only"
        header = text.split("\n\n", 1)[0]
        assert header.startswith(f"# config/{stem}.yaml"), path
        assert "Owner:" in header and "Spec:" in header, f"{path}: header must name owner lane and spec"
        body = _yaml(path)
        assert isinstance(body, dict), f"{path}: the section body must be a mapping"
        assert stem not in body, f"{path}: the file stem is the section; no wrapper key"


def test_core_defaults_match_02_section_5_1() -> None:
    core = _yaml(ROOT / "config" / "core.yaml")
    assert core["alert"] == {"protocol": "oracle", "shift_s": 0, "reject_hint_outside_span": True}
    # 02 §5.1: baseline [t_alert - 20 min, t_alert - 2 min], incident [t_alert - 2 min, t_alert + 8 min].
    assert core["windows"] == {"baseline_s": [-1200, -120], "incident_s": [-120, 480]}
    assert core["thresholds"]["anomaly_z"] == 3.0
    assert core["universe"]["include_external"] is False
    assert "ai" not in core, "ai.mode is a run parameter, not a config key (03 §12.2)"


def test_causentra_weights_cover_the_predicate_library() -> None:
    weights = _yaml(ROOT / "config" / "causentra.yaml")["predicates"]
    assert sorted(weights) == sorted(p.name for p in PREDICATES)
    assert {name: entry["weight"] for name, entry in weights.items()} == DEFAULT_WEIGHTS


def test_faultloom_ranges_cover_every_numeric_param_with_matching_types() -> None:
    ranges = _yaml(ROOT / "config" / "faultloom.yaml")["predicates"]
    expected = {
        (p.name, param.name): param.type
        for p in PREDICATES
        for param in p.params
        if param.type in NUMERIC_PARAM_TYPES
    }
    found = {(pred, param) for pred, params in ranges.items() for param in params}
    assert found == set(expected)
    for (pred, param), kind in sorted(expected.items()):
        bounds = ranges[pred][param]
        assert sorted(bounds) == ["max", "min"]
        py_type = float if kind == "float" else int
        assert all(type(v) is py_type for v in bounds.values()), (pred, param, bounds)
        assert bounds["min"] <= bounds["max"]


def test_root_conftest_isolates_data_root_and_pins_threads() -> None:
    data = Path(os.environ["VEYLTRACE_DATA"]).resolve()
    assert data.is_dir()
    assert not data.is_relative_to(ROOT)
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        assert var in os.environ
