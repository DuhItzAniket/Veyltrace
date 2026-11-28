"""05 §4: the `otel` profile (OpenTelemetry Demo 3.1.0 on Compose) — vendoring, overlay, Collector
layer, up/down, mutual exclusion and capture, without Docker."""

from __future__ import annotations

import io
import json
import subprocess
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import up
import yaml
from vlab import LAB_DIR
from vlab import compose as otel
from vlab.shell import Runner

PINS = otel.load_pins()


class _ComposeLoader(yaml.SafeLoader):
    """Reads Compose's `!reset` / `!override` merge tags as plain values."""


def _sequence(loader: yaml.SafeLoader, node: yaml.Node) -> list[Any]:
    assert isinstance(node, yaml.SequenceNode)  # the overlay tags only lists
    return loader.construct_sequence(node)


_ComposeLoader.add_constructor("!reset", _sequence)
_ComposeLoader.add_constructor("!override", _sequence)


def _yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data: dict[str, Any] = yaml.load(fh, Loader=_ComposeLoader)
    return data


def _env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if "=" in line:
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    return out


class FakeRunner(Runner):
    """Records commands and answers them from ``answers`` (first matching substring)."""

    def __init__(self, answers: dict[str, str] | None = None) -> None:
        super().__init__(dry_run=False)
        self.answers = answers or {}

    def run(self, argv: Sequence[str], *, stdin: str | None = None, check: bool = True) -> str:
        line = " ".join(argv)
        self.log.append(line)
        return next((out for key, out in self.answers.items() if key in line), "")


@pytest.fixture
def no_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError(f"dry run started a process: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)


def _commands(out: str) -> list[str]:
    return [line[2:] for line in out.splitlines() if line.startswith("+ ")]


# --- vendoring -------------------------------------------------------------------------------


def test_committed_vendored_files_match_sha256sums() -> None:
    assert otel.vendor_problem(PINS) is None
    assert not (otel.UPSTREAM_DIR / ".env").exists()  # AGENTS.md §4.6: vendored as demo.env


def _archive(files: dict[str, bytes], commit: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(
        fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": commit}
    ) as tar:
        for name, body in files.items():
            info = tarfile.TarInfo(f"opentelemetry-demo-3.1.0/{name}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _pins(files: list[str]) -> dict[str, Any]:
    return {"demo": {"commit": "c0ffee", "files": files, "rename": {".env": "demo.env"}}}


def test_extract_vendors_listed_files_renames_env_and_writes_sums(tmp_path: Path) -> None:
    archive = _archive({".env": b"A=1\n", "src/x.yml": b"x: 1\n", "other.txt": b"no"}, "c0ffee")
    sums = otel.extract_vendored(archive, _pins([".env", "src/x.yml"]), tmp_path)
    assert sorted(sums) == ["demo.env", "src/x.yml"]
    assert (tmp_path / "demo.env").read_bytes() == b"A=1\n"
    assert not (tmp_path / ".env").exists() and not (tmp_path / "other.txt").exists()
    lines = (tmp_path / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert [line.split()[1] for line in lines] == ["demo.env", "src/x.yml"]


def test_extract_refuses_another_commit(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="commit"):
        otel.extract_vendored(_archive({".env": b""}, "moved-tag"), _pins([".env"]), tmp_path)


def test_extract_refuses_a_path_outside_the_archive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="relative"):
        otel.extract_vendored(_archive({".env": b""}, "c0ffee"), _pins(["../escape"]), tmp_path)


# --- overlay and Collector layer ---------------------------------------------------------------


def test_overlay_pins_every_upstream_service_by_digest_at_the_tag() -> None:
    upstream = _yaml(otel.UPSTREAM_DIR / "compose.yaml")["services"]
    overlay = _yaml(otel.OVERLAY_FILE)["services"]
    env = _env(otel.UPSTREAM_DIR / "demo.env") | _env(otel.ENV_FILE)
    assert env["DEMO_VERSION"] == env["IMAGE_VERSION"] == PINS["demo"]["version"]
    assert sorted(overlay) == sorted(upstream)
    for name, svc in upstream.items():
        tag = str(svc["image"])
        for key, value in env.items():
            tag = tag.replace(f"${{{key}}}", value)
        ref = str(overlay[name]["image"])
        assert ref.startswith(f"{tag}@sha256:") and len(ref.split("@sha256:")[1]) == 64, name


def test_overlay_publishes_only_the_frontend_on_loopback() -> None:
    overlay = _yaml(otel.OVERLAY_FILE)["services"]
    published = {name: svc.get("ports") for name, svc in overlay.items() if svc.get("ports")}
    assert published == {"frontend-proxy": ["127.0.0.1:8080:8080"]}
    assert all("ports" in svc for svc in overlay.values())  # every other one is !reset []
    assert PINS["frontend_url"] == "http://127.0.0.1:8080/"


def test_overlay_mounts_spool_and_a_writable_flag_copy() -> None:
    overlay = _yaml(otel.OVERLAY_FILE)["services"]
    base = otel.UPSTREAM_DIR

    def mounts(svc: str) -> dict[str, Path]:
        return {m.split(":")[1]: (base / m.split(":")[0]).resolve() for m in overlay[svc]["volumes"]}

    assert mounts("otel-collector") == {"/veyllab/spool": otel.SPOOL_DIR.resolve()}
    assert mounts("flagd") == {"/etc/flagd": otel.FLAGD_DIR.resolve()}
    assert mounts("flagd-ui") == {"/app/data": otel.FLAGD_DIR.resolve()}
    assert "LOCUST_BROWSER_TRAFFIC_ENABLED=false" in overlay["load-generator"]["environment"]
    extras = (base / _env(otel.ENV_FILE)["OTEL_COLLECTOR_CONFIG_EXTRAS"]).resolve()
    assert extras == (otel.OTEL_DIR / "collector-extras.yaml").resolve()


def _ob_collector() -> dict[str, Any]:
    with (LAB_DIR / "ob" / "collector.yaml").open(encoding="utf-8") as fh:
        cm = next(d for d in yaml.safe_load_all(fh) if d and d["kind"] == "ConfigMap")
    config: dict[str, Any] = yaml.safe_load(cm["data"]["config.yaml"])
    return config


def test_collector_layer_uses_the_ob_spool_exporters_and_keeps_upstream_processors() -> None:
    extras = _yaml(otel.OTEL_DIR / "collector-extras.yaml")
    base = _yaml(otel.UPSTREAM_DIR / "src" / "otel-collector" / "otelcol-config.yml")
    ob = _ob_collector()
    files = {k: v for k, v in ob["exporters"].items() if k.startswith("file/")}
    assert extras["exporters"] == files
    for signal, pipeline in extras["service"]["pipelines"].items():
        upstream = base["service"]["pipelines"][signal]["processors"]
        assert pipeline["processors"][: len(upstream)] == upstream, signal
        assert f"file/{signal}" in pipeline["exporters"]
        assert "debug" not in pipeline["exporters"]
        assert {"filter/scrub", "transform/scrub"} <= set(pipeline["processors"])
    assert extras["service"]["pipelines"]["traces"]["exporters"][0] == "span_metrics"  # keeps the connector
    receivers = extras["service"]["pipelines"]["metrics"]["receivers"]
    assert set(receivers) == set(base["service"]["pipelines"]["metrics"]["receivers"]) - {"host_metrics"}


def test_collector_scrub_drops_flagd_and_flag_names() -> None:
    extras = _yaml(otel.OTEL_DIR / "collector-extras.yaml")
    scrub = json.dumps(extras["processors"]["filter/scrub"])
    for needle in ("^(flagd|otelcol|otel-collector)", "rpc.service", "//flagd[:/]", "event_name"):
        assert needle in scrub
    statements = json.dumps(extras["processors"]["transform/scrub"])
    assert statements.count('delete_matching_keys(attributes, \\"feature_flag\\")') == 7


# --- up / down -------------------------------------------------------------------------------


def test_otel_dry_run_up_checks_the_kind_node_then_starts_compose(
    no_processes: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(otel, "SPOOL_DIR", tmp_path / "spool")
    monkeypatch.setattr(otel, "FLAGD_DIR", tmp_path / "flagd")
    assert up.main(["--profile", "otel", "--dry-run"]) == 0
    cmds = _commands(capsys.readouterr().out)
    assert cmds[0].startswith("docker ps --all --filter 'name=^/veyllab-control-plane$'")
    assert cmds[1].startswith("mkdir ")
    start = cmds[2]
    assert start.startswith("docker compose --project-name opentelemetry-demo ")
    for part in ("compose.veyllab.yaml", "veyllab.env", "demo.env", "up --detach --no-build", "--wait"):
        assert part in start
    assert not any(c.startswith(("kind", "kubectl", "helm")) for c in cmds)
    assert list(tmp_path.iterdir()) == []  # a dry run writes nothing


def test_otel_dry_run_down_removes_project_volumes(
    no_processes: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert up.main(["--profile", "otel", "--down", "--dry-run"]) == 0
    (cmd,) = _commands(capsys.readouterr().out)
    assert cmd.startswith("docker compose --project-name opentelemetry-demo ")
    assert cmd.endswith("down --remove-orphans --volumes")


def test_otel_refuses_while_the_kind_node_exists(monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setattr(otel, "kind_node_exists", lambda runner, node: True)
    monkeypatch.setattr(otel, "up", lambda runner, pins: pytest.fail("must not start"))
    assert up.main(["--profile", "otel", "--dry-run"]) == 1
    assert "profile ob" in capsys.readouterr().err


def test_otel_refuses_unvendored_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(otel, "vendor_problem", lambda pins: "not vendored")
    assert up.main(["--profile", "otel", "--dry-run"]) == 1
    assert "not vendored" in capsys.readouterr().err


def test_otel_has_no_live_export(capsys: pytest.CaptureFixture[str]) -> None:
    assert up.main(["--profile", "otel", "--dry-run", "--live-export"]) == 1
    assert "profile ob only" in capsys.readouterr().err


def test_ob_refuses_while_the_demo_project_runs(monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setattr(up, "manifest_problem", lambda pins: None)
    runner = FakeRunner({"compose ls": json.dumps([{"Name": "opentelemetry-demo", "Status": "running(20)"}])})
    assert up.up_ob(runner, up.load_pins()) == 1
    assert "opentelemetry-demo" in capsys.readouterr().err
    assert not any(c.startswith("kind create") for c in runner.log)


def test_otel_needs_only_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(up.shutil, "which", lambda tool: None if tool != "docker" else "/bin/docker")
    assert up.missing_tools(profile="otel") == []
    assert up.missing_tools(down=True, profile="otel") == []
    assert "kind" in up.missing_tools()


def test_kind_node_check_matches_the_exact_name() -> None:
    assert otel.kind_node_exists(
        FakeRunner({"docker ps": "veyllab-control-plane\n"}), "veyllab-control-plane"
    )
    assert not otel.kind_node_exists(FakeRunner({"docker ps": ""}), "veyllab-control-plane")


# --- capture ---------------------------------------------------------------------------------


def test_capture_empties_the_spool_then_copies_it_in_the_ob_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spool = tmp_path / "spool"
    spool.mkdir()
    (spool / "traces.jsonl").write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(otel, "SPOOL_DIR", spool)
    runner = FakeRunner()
    otel.start_capture(runner, PINS)
    assert list(spool.iterdir()) == []
    assert runner.log[0] == "docker stop otel-collector" and runner.log[-1] == "docker start otel-collector"
    for signal in ("traces", "metrics", "logs"):
        (spool / f"{signal}.jsonl").write_text("{}\n", encoding="utf-8")
    files = otel.stop_and_collect(runner, PINS, tmp_path / "cap")
    assert [f.relative_to(tmp_path / "cap").as_posix() for f in files] == [
        "otlp/logs.jsonl", "otlp/metrics.jsonl", "otlp/traces.jsonl",
    ]  # fmt: skip
    stop = runner.log.index("docker stop otel-collector", 2)
    assert runner.log[stop + 1].startswith("copy ") and runner.log[-1] == "docker start otel-collector"


def test_versions_record_each_project_image_digest() -> None:
    runner = FakeRunner({
        "docker ps --filter": "img/b:1\nimg/a:1\nimg/a:1\n",
        "image inspect": '["img/a@sha256:aa"]\n["img/b@sha256:bb"]\n',
        "version --format": "29.8.2\n",
        "compose version": "5.6.0\n",
    })  # fmt: skip
    got = otel.versions(runner, PINS)
    assert got["images"] == ['img/a:1\t["img/a@sha256:aa"]', 'img/b:1\t["img/b@sha256:bb"]']
    assert got["docker_server"] == "29.8.2" and got["docker_compose"] == "5.6.0"
    assert got["otel_demo"] == "3.1.0"
    assert any("label=com.docker.compose.project=opentelemetry-demo" in c for c in runner.log)
