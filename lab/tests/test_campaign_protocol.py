"""05 §8.1 protocol gaps (SLI baseline check, periodic namespace recreate) and the campaign side of
F12, F15, F16 and decoy changes, on a fake cluster."""

import json
import subprocess
from pathlib import Path
from typing import Any

import campaign
import pytest
from test_campaign_errors import InstantRunner
from vlab import LAB_DIR
from vlab.cluster import load_pins
from vlab.plan import load, parse

from veyltrace_contracts.models import AnswerKeyRow

PINS = load_pins()


class ProbeRunner(InstantRunner):
    """Instant sleeps; each probe returns the next scripted sample list."""

    scripted: list[list[float | None]]

    def probe(self, url: str, count: int, interval_s: float, timeout_s: float = 10.0) -> list[float | None]:
        self.log.append(f"probe GET {url} x{count}")
        return self.scripted.pop(0) if self.scripted else [100.0] * count


def _runner(*samples: list[float | None]) -> ProbeRunner:
    runner = ProbeRunner(dry_run=False)
    runner.scripted = list(samples)
    return runner


@pytest.fixture
def fake_cluster(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)


def test_sli_check_thresholds() -> None:
    assert campaign.sli_check([], 100.0)[0]  # dry run
    assert campaign.sli_check([100.0] * 30, 100.0)[0]
    assert campaign.sli_check([150.0] * 30, 100.0)[0]  # exactly 1.5 x
    ok, info = campaign.sli_check([151.0] * 30, 100.0)
    assert not ok and info["p95_ms"] == 151.0
    assert campaign.sli_check([19.0] * 30, 10.0)[0]  # within the 10 ms margin of a fast page
    assert not campaign.sli_check([21.0] * 30, 10.0)[0]
    ok, info = campaign.sli_check([100.0] * 29 + [None], 100.0)
    assert not ok and info["error_rate"] == pytest.approx(1 / 30, abs=1e-4)
    assert campaign.sli_check([900.0] * 30, None)[0]  # no reference: errors only
    assert not campaign.sli_check([None] * 30, None)[0]


def test_baseline_check_probes_retries_once_and_records() -> None:
    protocol = campaign.Protocol({10: 100.0})
    record: dict[str, Any] = {}
    runner = _runner([400.0] * 30, [110.0] * 30)
    assert campaign.baseline_ok(runner, protocol, 10, record)
    assert [i["p95_ms"] for i in record["baseline_check"]] == [400.0, 110.0]
    assert any("baseline check retry" in line for line in runner.log)
    # #704: the home page is slow in half of its healthy requests, so the check times a product page.
    assert all("/product/" in line for line in runner.log if line.startswith("probe"))
    assert not campaign.baseline_ok(_runner([400.0] * 30, [400.0] * 30), protocol, 10, {})


def test_without_a_protocol_the_check_only_needs_an_answer() -> None:
    runner = _runner([None] * 30)
    assert campaign.baseline_ok(runner)
    assert not any(line.startswith("probe") for line in runner.log)


def test_every_tenth_case_recreates_the_namespace() -> None:
    protocol = campaign.Protocol()
    assert [protocol.next_case_recreates() for _ in range(20)] == ([False] * 9 + [True]) * 2
    runner = InstantRunner(dry_run=True)
    campaign.reset(runner, PINS, recreate=True)
    log = " | ".join(runner.log)
    assert "delete namespace veyllab-app --ignore-not-found --wait=true" in log
    assert log.index("delete namespace") < log.index("apply -k")
    assert "rollout restart" not in log and log.count("rollout status deploy/") == 12


@pytest.mark.usefixtures("fake_cluster")
def test_the_tenth_case_of_a_campaign_is_marked_recreated(tmp_path: Path) -> None:
    plan = parse({"profile": "ob", "seed": 1, "entries": [{"fault": "F14"}]})
    protocol = campaign.Protocol({10: 100.0}, cases=9)
    runner = _runner()
    assert campaign.run_case(runner, PINS, plan, plan.entries[0], tmp_path, protocol) == "captured"
    (attempt,) = (json.loads(x) for x in (tmp_path / "attempts.jsonl").read_text("utf-8").splitlines())
    assert attempt["namespace_recreated"] is True and attempt["baseline_check"][0]["p95_ms"] == 100.0


@pytest.mark.usefixtures("fake_cluster")
def test_baseline_failure_is_baseline_unrecovered(tmp_path: Path) -> None:
    plan = parse({"profile": "ob", "seed": 1, "entries": [{"fault": "F01", "target": "frontend"}]})
    runner = _runner([None] * 30, [None] * 30)
    outcome = campaign.run_case(runner, PINS, plan, plan.entries[0], tmp_path, campaign.Protocol({10: 100.0}))
    assert outcome == "baseline_unrecovered"
    assert not any("apply -f -" in c for c in runner.log)


def _key(tmp_path: Path) -> dict[str, Any]:
    (path,) = (tmp_path / "answer_keys").glob("*.json")
    key = json.loads(path.read_text(encoding="utf-8"))
    AnswerKeyRow.model_validate(key)
    return key


@pytest.mark.usefixtures("fake_cluster")
def test_multi_fault_with_decoy_and_noise(tmp_path: Path) -> None:
    plan = parse({"profile": "ob", "seed": 4, "entries": [{
        "fault": "F15", "decoy": {"target": "emailservice", "offset_s": -100}, "noise": True,
        "roots": [{"fault": "F01", "target": "cartservice"},
                  {"fault": "F04", "target": "frontend", "offset_s": 60}]}]})  # fmt: skip
    entry = plan.entries[0]
    assert entry.noise is not None
    runner = _runner()
    assert (
        campaign.run_case(runner, PINS, plan, entry, tmp_path, campaign.Protocol({10: 100.0})) == "captured"
    )
    log = runner.log
    # Order: spike up and down and the decoy in the baseline; the first root at t_inject, the second
    # 60 s into the fault window; both removed; the decoy undone after export, then the sweep.
    order = [
        "--replicas=3", "--replicas=1", "apply -f -", "sleep 60  # fault window", "apply -f -",
        "delete networkchaos", "delete stresschaos", "docker cp", "APP_REVISION-", "delete stresschaos,",
    ]  # fmt: skip
    at, pos = 0, []
    for marker in order:
        at = next(i for i in range(at, len(log)) if marker in log[i])
        pos.append(at)
    assert pos == sorted(pos)
    decoy = next(i for i, c in enumerate(log) if "APP_REVISION=" in c)
    assert decoy < pos[2] and "deploy/emailservice" in log[decoy]
    key = _key(tmp_path)
    assert (key["fault_label"], key["root_service"], key["fault_class"]) == ("F15", "cartservice", "cpu")
    (extra,) = json.loads(key["extra_roots_json"])
    assert (extra["root_service"], extra["fault_label"], extra["fault_class"]) == ("frontend", "F04", "delay")
    assert extra["t_inject_ns"] >= key["t_inject_ns"]
    injected = json.loads(key["injection_json"])
    assert [r["fault_id"] for r in injected["params"]["roots"]] == ["F01", "F04"]
    changes = json.loads(key["decoy_changes_json"])
    assert sorted((c["entity"], c["kind"], c["is_true"]) for c in changes) == [
        ("emailservice", "config", False),
        ("loadgenerator", "scale", False),
        ("loadgenerator", "scale", False),
    ]
    assert [c["t_ns"] for c in changes] == sorted(c["t_ns"] for c in changes)
    orch = json.loads((tmp_path / key_capture(tmp_path) / "orchestrator.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in orch["timeline"]][-1] == "root_2"
    assert "decoy" in {s["label"] for s in orch["timeline"]}


def key_capture(tmp_path: Path) -> str:
    (path,) = (tmp_path / "answer_keys").glob("*.json")
    return path.stem


@pytest.mark.usefixtures("fake_cluster")
def test_a_change_fault_lists_its_own_change_as_true(tmp_path: Path) -> None:
    decoy = {"target": "adservice", "offset_s": 30}
    plan = parse(
        {"profile": "ob", "seed": 4, "entries": [{"fault": "F11", "target": "frontend", "decoy": decoy}]}
    )
    assert campaign.run_case(_runner(), PINS, plan, plan.entries[0], tmp_path) == "captured"
    key = _key(tmp_path)
    changes = json.loads(key["decoy_changes_json"])
    # Sorted by t_ns (the instant runner may stamp both with the same coarse Windows clock tick).
    assert sorted((c["entity"], c["is_true"]) for c in changes) == [("adservice", False), ("frontend", True)]
    true, decoy = (next(c for c in changes if c["is_true"] is v) for v in (True, False))
    assert true["t_ns"] <= decoy["t_ns"] and true["kind"] == decoy["kind"] == "config"
    assert key["extra_roots_json"] is None


@pytest.mark.usefixtures("fake_cluster")
def test_a_change_fault_without_decoy_still_lists_its_own_change(tmp_path: Path) -> None:
    """Every F11/F12 key has the same shape: its true change is listed with or without decoys."""
    plan = parse({"profile": "ob", "seed": 4, "entries": [{"fault": "F11", "target": "frontend"}]})
    assert campaign.run_case(_runner(), PINS, plan, plan.entries[0], tmp_path) == "captured"
    changes = json.loads(_key(tmp_path)["decoy_changes_json"])
    assert [(c["entity"], c["kind"], c["is_true"]) for c in changes] == [("frontend", "config", True)]


@pytest.mark.usefixtures("fake_cluster")
def test_plain_cases_keep_null_decoy_columns(tmp_path: Path) -> None:
    plan = parse({"profile": "ob", "seed": 4, "entries": [{"fault": "F03", "target": "redis-cart"}]})
    assert campaign.run_case(_runner(), PINS, plan, plan.entries[0], tmp_path) == "captured"
    key = _key(tmp_path)
    assert key["decoy_changes_json"] is None and key["fault_class"] == "disk"
    assert key["indicator"] == "diskio"


@pytest.mark.usefixtures("fake_cluster")
def test_f12_key_records_the_built_image(tmp_path: Path) -> None:
    plan = parse({"profile": "ob", "seed": 4, "entries": [
        {"fault": "F12", "target": "productcatalogservice", "variant": "empty-catalog"}]})  # fmt: skip
    assert campaign.run_case(_runner(), PINS, plan, plan.entries[0], tmp_path) == "captured"
    params = json.loads(_key(tmp_path)["injection_json"])["params"]
    assert params["variant"] == "empty-catalog"
    (image,) = params["applied"]["images"]
    assert image["tag"].startswith("veyllab/productcatalogservice:r-")


def test_committed_v1_catalog_plan_dry_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = LAB_DIR / "plans" / "v1-catalog.yaml"
    plan = load(path)
    faults = {(e.fault, e.variant) for e in plan.entries}
    assert {("F03", ""), ("F09", ""), ("F11", "target-port"), ("F12", "latency"), ("F12", "empty-catalog"),
            ("F13", "stress"), ("F15", "")} <= faults  # fmt: skip
    assert any(e.decoy for e in plan.entries) and any(e.noise for e in plan.entries)
    assert campaign.main(["--plan", str(path), "--dry-run", "--captures", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    cmds = [line[2:] for line in out.splitlines() if line.startswith("+ ")]
    assert list(tmp_path.iterdir()) == []
    builds = [c for c in cmds if c.startswith("docker build")]
    loads = [c for c in cmds if c.startswith("kind load docker-image veyllab/productcatalogservice:r-")]
    assert len(builds) == len(loads) == 2  # one image per F12 variant in the plan, built once
    assert cmds.index(builds[0]) < next(i for i, c in enumerate(cmds) if "rollout restart" in c)
    assert sum(c.startswith("probe GET") for c in cmds) >= len(plan.entries) + 1
    assert any("set image deploy/productcatalogservice server=veyllab/" in c for c in cmds)


def test_committed_live_smoke_plan_dry_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The short live check (05 §14.1) covers F03, F09 and one F16 spike and touches nothing dry."""
    path = LAB_DIR / "plans" / "v1-live-smoke.yaml"
    plan = load(path)
    assert {e.fault for e in plan.entries} >= {"F03", "F09"}
    assert sum(bool(e.noise) for e in plan.entries) == 1
    assert campaign.main(["--plan", str(path), "--dry-run", "--captures", str(tmp_path)]) == 0
    cmds = [line[2:] for line in capsys.readouterr().out.splitlines() if line.startswith("+ ")]
    assert list(tmp_path.iterdir()) == []
    assert any("delete iochaos" in c for c in cmds) and any("delete httpchaos" in c for c in cmds)
    assert any("scale deploy/loadgenerator --replicas=3" in c for c in cmds)
