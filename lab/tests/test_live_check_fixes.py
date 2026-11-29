"""Bugs found by the 2026-11-29 live check of the `ob` profile (05 §14.1): F03's IOChaos could not
inject into redis-cart's read-only root, and the campaign still keyed the case as injected."""

import json
import subprocess
from pathlib import Path
from typing import Any

import campaign
import pytest
import yaml
from test_campaign_errors import InstantRunner, _attempts, _cluster
from vlab.cluster import OB_DIR, load_pins
from vlab.faults import CHAOS_DELETE_TIMEOUT, get_fault, injection
from vlab.plan import parse

PINS = load_pins()
F11 = parse({"profile": "ob", "seed": 1, "entries": [{"fault": "F11", "target": "cartservice"}]})
F03 = parse(
    {"profile": "ob", "seed": 1, "entries": [{"fault": "F03", "target": "redis-cart", "severity": "L2"}]}
)


def _injection(fault_id: str, target: str, severity: str = "L1") -> Any:
    fault = get_fault(fault_id, target, severity, "")
    return injection(fault, target=target, severity=severity, name="vl-test", namespace="veyllab-app",
                     duration_s=600)  # fmt: skip


def test_confirm_waits_for_all_injected_on_every_chaos_object() -> None:
    runner = InstantRunner(dry_run=True)
    campaign.inject(runner, PINS, _injection("F03", "redis-cart", "L2"), confirm=True)
    (wait,) = [c for c in runner.log if " wait " in c]
    assert "-n veyllab-app wait --for=condition=AllInjected iochaos.chaos-mesh.org/vl-test" in wait
    assert wait.endswith(campaign.INJECT_TIMEOUT)
    assert runner.log.index(wait) > next(i for i, c in enumerate(runner.log) if "apply -f -" in c)


def test_a_schedule_is_not_waited_on_but_its_one_shot_object_is() -> None:
    inj = _injection("F06", "cartservice", "L2")  # one-shot PodChaos + a repeating Schedule
    assert {m["kind"] for m in inj.manifests} == {"PodChaos", "Schedule"}
    runner = InstantRunner(dry_run=True)
    campaign.confirm_injected(runner, PINS, inj)
    (wait,) = runner.log
    assert "podchaos.chaos-mesh.org/vl-test " in wait


def test_kubectl_faults_have_nothing_to_confirm() -> None:
    runner = InstantRunner(dry_run=True)
    fault, inj = campaign.root_injection(PINS, F11.entries[0].roots[0], name="vl-test", duration_s=600)
    assert fault.tool.startswith("kubectl/") and not inj.manifests
    campaign.confirm_injected(runner, PINS, inj)
    assert runner.log == []


def test_a_fault_chaos_mesh_never_injects_is_inject_failed_without_a_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Before the fix the F03 smoke case was `captured` with an answer key although toda never
    started; now the case fails, no key is written and the IOChaos is still deleted."""
    _cluster(monkeypatch, fail_when="--for=condition=AllInjected")
    runner = InstantRunner(dry_run=False)
    outcome = campaign.run_case(runner, PINS, F03, F03.entries[0], tmp_path)
    assert outcome == "inject_failed"
    assert not list(tmp_path.glob("answer_keys/*.json"))
    (attempt,) = _attempts(tmp_path)
    assert "AllInjected" in attempt["error"]
    wait = next(i for i, c in enumerate(runner.log) if "AllInjected" in c)
    assert any("delete iochaos" in c for c in runner.log[wait:])


def test_redis_cart_root_is_writable_in_every_case() -> None:
    """toda moves the volume's mount aside next to it, so redis-cart's `/` must be writable; the
    overlay sets it for every case, not only F03's (05 §11: the spec must not give the fault away)."""
    with (OB_DIR / "overlay" / "kustomization.yaml").open(encoding="utf-8") as fh:
        kust = yaml.safe_load(fh)
    patch = next(p for p in kust["patches"] if p["path"] == "redis-cart.yaml")
    assert "target" not in patch  # applies by name, to the one redis-cart Deployment
    with (OB_DIR / "overlay" / "redis-cart.yaml").open(encoding="utf-8") as fh:
        dep = yaml.safe_load(fh)
    assert (dep["kind"], dep["metadata"]["name"]) == ("Deployment", "redis-cart")
    (container,) = dep["spec"]["template"]["spec"]["containers"]
    assert container == {"name": "redis", "securityContext": {"readOnlyRootFilesystem": False}}
    assert json.dumps(dep).count("readOnlyRootFilesystem") == 1  # nothing else of upstream changes


def test_every_chaos_revert_has_a_delete_timeout() -> None:
    for fault_id, target, severity in (("F03", "redis-cart", "L2"), ("F06", "cartservice", "L2"),
                                       ("F09", "frontend", "L1")):  # fmt: skip
        for args in _injection(fault_id, target, severity).revert_args:
            assert args[2] == "delete" and args[-1] == CHAOS_DELETE_TIMEOUT, (fault_id, args)


class StuckChaos:
    """A fake cluster whose IOChaos never goes: every chaos delete times out until its finalizers
    are patched away, as Chaos Mesh 2.8.7 behaved on 2026-11-29 (05 §14.1)."""

    def __init__(self) -> None:
        self.stuck = True
        self.calls: list[str] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        line = " ".join(argv)
        self.calls.append(line)
        if " get " in line and "-o name" in line:
            return subprocess.CompletedProcess(
                argv, 0, "iochaos.chaos-mesh.org/vl-stuck\n" if self.stuck else "", ""
            )
        if " patch iochaos.chaos-mesh.org/vl-stuck " in line and "finalizers" in line:
            self.stuck = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        if " delete " in line and "chaos" in line and self.stuck:
            return subprocess.CompletedProcess(argv, 1, "", "timed out waiting for the condition")
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_a_chaos_object_that_never_recovers_is_forced_out(monkeypatch: pytest.MonkeyPatch) -> None:
    cluster = StuckChaos()
    monkeypatch.setattr(subprocess, "run", cluster)
    attempt: dict[str, Any] = {}
    campaign.delete_all_chaos(InstantRunner(dry_run=False), PINS, attempt)
    assert attempt["forced_removal"] == ["iochaos.chaos-mesh.org/vl-stuck"]
    assert not cluster.stuck
    delete = next(c for c in cluster.calls if " delete " in c)
    assert delete.endswith(CHAOS_DELETE_TIMEOUT)


def test_a_stuck_revert_no_longer_hangs_the_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Regression: the F03 case's `kubectl delete iochaos` waited 36 min until the finalizer was
    removed by hand. Now the delete times out, the finalizer is removed, the case ends without a
    key and the next case can run."""
    cluster = StuckChaos()
    cluster.stuck = False  # the reset's sweep finds nothing; the IOChaos gets stuck once applied

    def run(argv: list[str], **kwargs: Any) -> Any:
        if "apply -f -" in " ".join(argv) and kwargs.get("input", "").find("IOChaos") >= 0:
            cluster.stuck = True
        return cluster(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    runner = InstantRunner(dry_run=False)
    assert campaign.run_case(runner, PINS, F03, F03.entries[0], tmp_path) == "case_failed"
    (attempt,) = _attempts(tmp_path)
    assert attempt["revert_errors"] and attempt["forced_removal"] == ["iochaos.chaos-mesh.org/vl-stuck"]
    assert (
        not list((tmp_path / "answer_keys").glob("*.json")) if (tmp_path / "answer_keys").exists() else True
    )
    assert not cluster.stuck
