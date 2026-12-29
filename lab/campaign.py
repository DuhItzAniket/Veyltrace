"""Run a fault campaign from a plan file (05 §8).

    uv run python lab/campaign.py --plan lab/plans/x02-smoke.yaml [--dry-run]

Setup: build and load the F12 image variants the plan uses, then measure the entry service's
reference p95 at each load profile of the plan. Per entry: reset (every 10th case recreates the
app namespace) → warm-up → baseline check → baseline (decoy change and F16 load spike if
planned) → fault (F15's second root at its offset) → recovery → export. Each case writes
``lab/captures/<capture_id>/`` (OTLP files + orchestrator.json), its answer key under
``lab/captures/answer_keys/`` and one line in ``lab/captures/attempts.jsonl``. A dry run prints
every command and writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from vlab import CAPTURES_DIR, answer_key, capture, validate, variants
from vlab.cluster import (
    OB_DIR,
    cpu_limits,
    deployments,
    kubectl,
    load_pins,
    manifest_problem,
    service_target_ports,
    vendored_images,
)
from vlab.faults import (
    CHAOS_DELETE_TIMEOUT,
    CHAOS_KINDS,
    CONTAINER,
    MULTI_FAULT,
    NO_FAULT,
    Fault,
    Injection,
    get_fault,
    has_variants,
    injection,
)
from vlab.plan import Entry, Plan, Root, load
from vlab.shell import CommandError, HostSuspended, Runner

ENTRY_URL = "http://127.0.0.1:8080/"
#: The page the baseline check times: a product page calls most services and is steady, while the home
#: page is slow in about half of its healthy requests (ADR 20261229-ak-lab-page-slo).
PROBE_URL = "http://127.0.0.1:8080/product/OLJCESPC7Z"
#: Baseline check retry (05 §8.1: wait 2 min and retry once).
BASELINE_RETRY_S = 120
RESET_TIMEOUT = "--timeout=300s"
#: How long Chaos Mesh may take to report a chaos object injected into every selected pod (a priori:
#: the daemon injects in seconds; 60 s also covers a slow first toda or FUSE start).
INJECT_TIMEOUT = "--timeout=60s"
#: Load-generator users of the overlay (05 §3.2 default); other profiles are set per case.
DEFAULT_USERS = 10
LOADGENERATOR = "deploy/loadgenerator"
#: 05 §8.1 baseline check (a priori): over ≈ 30 s of probes of the entry service, p95 latency at
#: most P95_RATIO x the reference p95 of the same load profile (or P95_MARGIN_MS above it, if that is
#: more), and at most MAX_ERROR_RATE failed.
PROBES = 30
PROBE_INTERVAL_S = 1.0
P95_RATIO = 1.5
P95_MARGIN_MS = 10.0
MAX_ERROR_RATE = 0.01
#: 05 §8.1 Reset: every 10th case deletes and recreates the app namespace (a priori).
RECREATE_EVERY = 10
#: The decoy change's environment variable (05 §7; a neutral name on purpose, 05 §11).
REVISION_ENV = "APP_REVISION"
#: Merge patch that drops a chaos object's finalizers, for one Chaos Mesh cannot recover.
NO_FINALIZERS = '{"metadata":{"finalizers":[]}}'

RootInjection = tuple[Root, Fault, Injection]


@dataclass
class Protocol:
    """Campaign-wide state of the 05 §8.1 protocol: the reference p95 (ms) per load profile,
    measured at setup, and the case counter for the periodic namespace recreate. Without one,
    `run_case` checks only that the entry service answers and never recreates the namespace."""

    references: dict[int, float | None] = field(default_factory=dict[int, float | None])
    cases: int = 0

    def next_case_recreates(self) -> bool:
        self.cases += 1
        return self.cases % RECREATE_EVERY == 0


def reset(
    runner: Runner, pins: Mapping[str, Any], users: int = DEFAULT_USERS, *, recreate: bool = False
) -> None:
    """Remove leftover faults, restore config and images from the overlay, set the load profile and
    restart every app Deployment, or recreate the whole namespace (05 §8.1 Reset)."""
    names = deployments(pins)
    if not names:  # waiting on nothing would pass the reset unchecked (#230 review)
        raise CommandError("rollout status", 1, manifest_problem(pins) or "no Deployments in the manifest")
    app = str(pins["app_namespace"])
    delete_all_chaos(runner, pins)
    if recreate:  # also drops what the overlay does not own (a leftover decoy env, a stray pod)
        runner.run(
            kubectl(pins, "delete", "namespace", app, "--ignore-not-found", "--wait=true", RESET_TIMEOUT)
        )
    runner.run(kubectl(pins, "apply", "-k", str(OB_DIR / "overlay")))
    if users != DEFAULT_USERS:
        runner.run(kubectl(pins, "-n", app, "set", "env", LOADGENERATOR, f"USERS={users}"))
    if not recreate:  # a recreated namespace starts fresh pods anyway
        runner.run(kubectl(pins, "-n", app, "rollout", "restart", "deploy"))
    # `wait --for=condition=available` returns at once: with 1 replica and maxUnavailable 0 the old
    # pod stays Available for the whole rollout (#225). Wait for each rollout to finish instead; a
    # CommandError here means the case is reset_failed (05 §8.1).
    for name in names:
        runner.run(kubectl(pins, "-n", app, "rollout", "status", f"deploy/{name}", RESET_TIMEOUT))


def sli_check(samples: Sequence[float | None], reference_p95_ms: float | None) -> tuple[bool, dict[str, Any]]:
    """The 05 §8.1 thresholds over probe samples (ms; None = failed). No samples (a dry run) pass;
    without a reference only the error rate is checked."""
    if not samples:
        return True, {"probes": 0}
    answered = [s for s in samples if s is not None]
    error_rate = 1 - len(answered) / len(samples)
    p95_ms = validate.p95(answered) if answered else None
    info = {
        "probes": len(samples),
        "error_rate": round(error_rate, 4),
        "p95_ms": None if p95_ms is None else round(p95_ms, 1),
        "reference_p95_ms": reference_p95_ms,
    }
    if error_rate > MAX_ERROR_RATE or p95_ms is None:
        return False, info
    if reference_p95_ms is None:
        return True, info
    return p95_ms <= max(P95_RATIO * reference_p95_ms, reference_p95_ms + P95_MARGIN_MS), info


def baseline_ok(
    runner: Runner,
    protocol: Protocol | None = None,
    users: int = DEFAULT_USERS,
    record: dict[str, Any] | None = None,
) -> bool:
    """05 §8.1 baseline check, retried once after BASELINE_RETRY_S. With a protocol it probes the
    entry service against the reference p95; without one it only checks that the service answers."""

    def check() -> bool:
        if protocol is None:
            return runner.http_ok(ENTRY_URL)
        samples = runner.probe(PROBE_URL, PROBES, PROBE_INTERVAL_S)
        ok, info = sli_check(samples, protocol.references.get(users))
        if record is not None:
            record.setdefault("baseline_check", []).append(info)
        return ok

    if check():
        return True
    runner.sleep(BASELINE_RETRY_S, "baseline check retry")
    return check()


def measure_reference(runner: Runner, pins: Mapping[str, Any], users: int, warmup_s: int) -> float | None:
    """The entry service's p95 at ``users`` on a freshly reset, warmed-up lab (05 §8.1 "reference
    p95 measured at setup"); None in a dry run or if more than MAX_ERROR_RATE of the probes fail."""
    reset(runner, pins, users)
    runner.sleep(warmup_s, f"warm-up before the reference p95 at {users} users")
    ok, info = sli_check(runner.probe(PROBE_URL, PROBES, PROBE_INTERVAL_S), None)
    return info.get("p95_ms") if ok else None


def root_injection(
    pins: Mapping[str, Any], root: Root, *, name: str, duration_s: int
) -> tuple[Fault, Injection]:
    """The catalog entry and injection of one root; every restore value comes from the vendored files."""
    fault = get_fault(root.fault, root.target, root.severity, root.variant)
    return fault, injection(
        fault, target=root.target, severity=root.severity, name=name, namespace=str(pins["app_namespace"]),
        duration_s=duration_s, cpu_limit=cpu_limits(pins).get(root.target),
        cpu_request=cpu_limits(pins, "requests").get(root.target),
        target_port=service_target_ports(pins).get(root.target), image=vendored_images(pins).get(root.target),
    )  # fmt: skip


def _roots(pins: Mapping[str, Any], entry: Entry, capture_id: str, fault_s: int) -> list[RootInjection]:
    """Every root of the entry with its injection; each one ends with the fault window."""
    name = f"vl-{capture_id[:8]}"
    out: list[RootInjection] = []
    for k, root in enumerate(entry.roots):
        fault, inj = root_injection(
            pins, root, name=name if k == 0 else f"{name}-{k + 1}", duration_s=fault_s - root.offset_s
        )
        out.append((root, fault, inj))
    return out


def run_case(
    runner: Runner,
    pins: Mapping[str, Any],
    plan: Plan,
    entry: Entry,
    captures_dir: Path,
    protocol: Protocol | None = None,
) -> str:
    """Run one plan entry, log the attempt and return its outcome."""
    capture_id = capture.new_capture_id()
    attempt: dict[str, Any] = {"capture_id": capture_id, "fault": entry.fault, "target": entry.target,
                               "severity": entry.severity, "users": entry.users,
                               "t_ns": runner.time_ns(), "validated": None}  # fmt: skip
    if entry.variant:
        attempt["variant"] = entry.variant
    what = "(no fault)" if entry.fault == NO_FAULT else f"{entry.severity} -> {entry.target}"
    print(f"campaign: {entry.fault} {what} as {capture_id}")
    cleanup: list[tuple[str, ...]] = []  # undoes benign changes once the capture is out
    try:
        outcome = _phases(runner, pins, plan, entry, capture_id, captures_dir, attempt, protocol, cleanup)
    except HostSuspended as exc:  # timings and telemetry have holes: no answer key, no capture
        attempt["error"], outcome = str(exc), "host_suspended"
    except Exception as exc:  # any other failure ends this case, not the night (#225; 05 §8.2 rule 5)
        attempt["error"], outcome = f"{type(exc).__name__}: {exc}", "case_failed"
    finally:  # whatever happened, no chaos object or benign change outlives the case
        for args in cleanup:
            try:
                runner.run(kubectl(pins, *args))
            except CommandError as exc:
                attempt.setdefault("cleanup_errors", []).append(str(exc))
        _sweep(runner, pins, attempt)
    attempt["outcome"] = outcome
    if not runner.dry_run:
        capture.log_attempt(captures_dir, attempt)
    print(f"campaign: {capture_id} {outcome}")
    return outcome


@dataclass(frozen=True)
class Action:
    """One timed step inside the capture, ``offset_s`` after t_inject (negative: in the baseline)."""

    offset_s: int
    label: str
    run: Callable[[], object]
    change: tuple[str, str] | None = None  # (entity, kind) of the change record it makes (05 §7)
    required: bool = False  # a failing required step (a root) fails the injection


def _actions(
    runner: Runner,
    pins: Mapping[str, Any],
    entry: Entry,
    roots: Sequence[RootInjection],
    cleanup: list[tuple[str, ...]],
) -> list[Action]:
    """The entry's timed steps besides the first root: decoy, load spike, later roots."""
    app = ("-n", str(pins["app_namespace"]))

    def step(*args: str) -> Callable[[], object]:
        return lambda: runner.run(kubectl(pins, *app, *args))

    acts: list[Action] = []
    if (d := entry.decoy) is not None:  # 05 §7: a real rolling restart of a non-root service
        env = ("set", "env", f"deploy/{d.target}")
        acts.append(
            Action(d.offset_s, "decoy", step(*env, f"{REVISION_ENV}={d.revision}"), (d.target, "config"))
        )
        cleanup.append((*app, *env, f"{REVISION_ENV}-"))
    if (n := entry.noise) is not None:  # F16: scaled, so the running generator keeps its traffic
        spike, calm = (
            step("scale", LOADGENERATOR, f"--replicas={n.replicas}"),
            step("scale", LOADGENERATOR, "--replicas=1"),
        )
        acts.append(Action(n.offset_s, "noise_start", spike, ("loadgenerator", "scale")))
        acts.append(Action(n.offset_s + n.duration_s, "noise_end", calm, ("loadgenerator", "scale")))
        cleanup.append((*app, "scale", LOADGENERATOR, "--replicas=1"))
    for k, (root, _, inj) in enumerate(roots[1:], start=2):
        acts.append(
            Action(
                root.offset_s,
                f"root_{k}",
                lambda inj=inj: inject(runner, pins, inj, confirm=True),
                required=True,
            )
        )
    return sorted(acts, key=lambda a: a.offset_s)


def _timeline(
    runner: Runner,
    actions: Sequence[Action],
    span_s: tuple[int, int],
    reason: str,
    done: list[dict[str, Any]],
    attempt: dict[str, Any],
) -> None:
    """Sleep through ``span_s`` (seconds relative to t_inject), running each action at its offset.
    Without actions this is one sleep, as it was before decoys and noise existed."""
    now, end = span_s
    for act in actions:
        if act.offset_s > now:
            runner.sleep(act.offset_s - now, reason)
            now = act.offset_s
        try:
            act.run()
        except CommandError as exc:
            if act.required:
                raise
            attempt.setdefault("action_errors", []).append(f"{act.label}: {exc}")
            continue
        done.append(
            {"label": act.label, "offset_s": act.offset_s, "t_ns": runner.time_ns(), "change": act.change}
        )
    if end > now:
        runner.sleep(end - now, reason)


def _phases(
    runner: Runner,
    pins: Mapping[str, Any],
    plan: Plan,
    entry: Entry,
    capture_id: str,
    captures_dir: Path,
    attempt: dict[str, Any],
    protocol: Protocol | None,
    cleanup: list[tuple[str, ...]],
) -> str:
    """Reset → … → export for one entry (05 §8.1); returns the outcome."""
    no_fault = entry.fault == NO_FAULT
    d = plan.durations_s
    capture_dir = captures_dir / capture_id
    roots = _roots(pins, entry, capture_id, d["fault"])
    recreate = protocol.next_case_recreates() if protocol is not None else False
    if recreate:
        attempt["namespace_recreated"] = True
    try:
        reset(runner, pins, entry.users, recreate=recreate)
    except CommandError as exc:
        attempt["error"] = str(exc)
        return "reset_failed"
    runner.sleep(d["warmup"], "warm-up")
    if not baseline_ok(runner, protocol, entry.users, attempt):
        return "baseline_unrecovered"
    capture.start(runner, pins)
    t_capture_ns = runner.time_ns()
    actions = _actions(runner, pins, entry, roots, cleanup)
    done: list[dict[str, Any]] = []
    _timeline(runner, [a for a in actions if a.offset_s < 0], (-d["baseline"], 0), "baseline", done, attempt)
    clock = capture.clock_sample(runner, pins)
    t_inject_ns: int | None = None
    try:
        if roots:  # t_inject is the apply; the confirmation only decides whether the case counts
            inject(runner, pins, roots[0][2])
            t_applied_ns = runner.time_ns()
            confirm_injected(runner, pins, roots[0][2])
            t_inject_ns = t_applied_ns
        else:
            t_inject_ns = runner.time_ns()
        window = "control window" if no_fault else "fault window"
        _timeline(runner, [a for a in actions if a.offset_s >= 0], (0, d["fault"]), window, done, attempt)
    except CommandError as exc:
        attempt["error"] = str(exc)
    finally:  # the faults never outlive the case, whatever failed above
        for _, _, inj in reversed(roots):
            for args in inj.revert_args:
                try:
                    runner.run(kubectl(pins, *args))
                except CommandError as exc:  # e.g. a chaos object Chaos Mesh cannot recover
                    attempt.setdefault("revert_errors", []).append(str(exc))
        if attempt.get("revert_errors"):
            delete_all_chaos(runner, pins, attempt)
    t_end_ns = runner.time_ns()
    runner.sleep(d["recovery"], "recovery")
    files = capture.stop_and_collect(runner, pins, capture_dir)
    later = [
        next((s["t_ns"] for s in done if s["label"] == f"root_{k}"), None) for k in range(2, len(roots) + 1)
    ]
    if runner.dry_run:
        return "dry_run"
    if t_inject_ns is None or None in later:
        return "inject_failed"
    if attempt.get("revert_errors"):  # the recovery phase may still hold the fault: no key
        return "case_failed"
    versions = capture.versions(runner, pins)
    t_roots = [t_inject_ns, *(t for t in later if t is not None)]
    key = _key(plan, entry, roots, capture_id, versions, pins, t_roots, t_end_ns)
    changes = [{"t_ns": s["t_ns"], "entity": s["change"][0], "kind": s["change"][1], "is_true": False}
               for s in done if s["change"] is not None]  # fmt: skip
    if roots and roots[0][1].change_kind is not None:  # the root's own change, in every case (05 §7)
        changes.append({"t_ns": t_inject_ns, "entity": entry.target, "kind": roots[0][1].change_kind,
                        "is_true": True})  # fmt: skip
    if changes:  # 03 §13.1: canonical [{t_ns, entity, kind, is_true}]
        changes.sort(key=lambda c: (c["t_ns"], c["entity"], c["kind"]))
        key["decoy_changes_json"] = answer_key.canonical_json(changes)
    capture.write_orchestrator(capture_dir, {
        "capture_id": capture_id, "profile": plan.profile, "durations_s": d, "users": entry.users,
        "t_capture_start_ns": t_capture_ns, "t_inject_ns": t_inject_ns, "t_end_ns": t_end_ns,
        "clock": clock, "versions": versions, "host": capture.host_spec(),
        "injection": {"manifests": [m for _, _, i in roots for m in i.manifests],
                      "apply": [a for _, _, i in roots for a in i.apply_args],
                      "revert": [a for _, _, i in roots for a in i.revert_args]},
        "timeline": [{k: v for k, v in s.items() if k != "change"} for s in done],
        "baseline_check": attempt.get("baseline_check"),
    }, files)  # fmt: skip
    # The key goes to disk first, so a capture that cannot be validated is still on record.
    answer_key.write(key, capture_id=capture_id, captures_dir=captures_dir)
    # 05 §8.1 Export: run validation; the result goes into the key and the attempt log. An F15 case
    # is judged like any fault case, from its first root's t_inject.
    try:
        result = validate.validate_capture(capture_dir, key)
    except (ValueError, OSError) as exc:  # e.g. a truncated spool line
        attempt["reason"] = f"validation_error: {type(exc).__name__}: {exc}"
    else:
        key["validated"], key["sli_impact_json"] = result.validated, result.sli_impact_json
        answer_key.write(key, capture_id=capture_id, captures_dir=captures_dir)
        attempt["validated"], attempt["reason"] = result.validated, result.reason
    return "captured"


def _root_record(
    root: Root, fault: Fault, inj: Injection, versions: Mapping[str, Any], pins: Mapping[str, Any]
) -> dict[str, Any]:
    """05 §6: every value used, so the level's parameters plus what was applied (#225)."""
    tool_version = (
        capture.kubectl_client_version(versions)
        if fault.tool.startswith("kubectl/")
        else str(pins["chaos_mesh"]["version"])
    )
    applied: dict[str, Any] = {"manifests": [{"kind": m["kind"], "spec": m["spec"]} for m in inj.manifests],
                               "kubectl": [list(a) for a in inj.apply_args]}  # fmt: skip
    if inj.images:
        applied["images"] = [
            {"tag": i.tag, "base": i.base, "build_args": dict(i.build_args)} for i in inj.images
        ]
    params: dict[str, Any] = {**fault.levels[root.severity], "applied": applied}
    if has_variants(fault.fault_id):
        params["variant"] = fault.variant
    return {"fault_id": fault.fault_id, "tool": fault.tool, "tool_version": tool_version, "params": params,
            "severity": root.severity}  # fmt: skip


def _key(
    plan: Plan,
    entry: Entry,
    roots: Sequence[RootInjection],
    capture_id: str,
    versions: Mapping[str, Any],
    pins: Mapping[str, Any],
    t_roots: Sequence[int],
    t_end_ns: int,
) -> dict[str, Any]:
    """The 03 §13.1 answer key. F15 is keyed by its first root; the second goes to extra_roots_json."""
    if not roots:
        return answer_key.build_no_fault(capture_id=capture_id, dataset=plan.dataset)
    records = [_root_record(r, f, i, versions, pins) for r, f, i in roots]
    root, fault, _ = roots[0]
    if entry.fault == MULTI_FAULT:
        per_root = [
            {**rec, "target": r.target, "offset_s": r.offset_s}
            for rec, (r, _, _) in zip(records, roots, strict=True)
        ]
        injected = {"fault_id": MULTI_FAULT, "tool": "+".join(sorted({r["tool"] for r in records})),
                    "tool_version": "+".join(sorted({r["tool_version"] for r in records})),
                    "params": {"roots": per_root}, "severity": root.severity, "seed": plan.seed}  # fmt: skip
    else:
        injected = {**records[0], "seed": plan.seed}
    key = answer_key.build(
        capture_id=capture_id, dataset=plan.dataset, root_service=root.target,
        root_component=CONTAINER[root.target], fault_id=entry.fault, fault_class=fault.fault_class,
        indicator=fault.indicator, mode=fault.mode, t_inject_ns=t_roots[0], t_end_ns=t_end_ns,
        injection=injected,
    )  # fmt: skip
    if entry.fault == MULTI_FAULT:
        key["extra_roots_json"] = answer_key.canonical_json([
            {"root_service": r.target, "root_component": CONTAINER[r.target], "fault_class": f.fault_class,
             "fault_label": f.fault_id, "indicator": f.indicator, "mode": f.mode, "t_inject_ns": t,
             "t_end_ns": t_end_ns}
            for (r, f, _), t in zip(roots[1:], t_roots[1:], strict=True)
        ])  # fmt: skip
    return key


def inject(runner: Runner, pins: Mapping[str, Any], inj: Injection, *, confirm: bool = False) -> None:
    """Apply the fault: its Chaos Mesh objects, or its kubectl commands (F11, F12); with ``confirm``,
    also wait until Chaos Mesh reports it injected."""
    for manifest in inj.manifests:
        runner.run(kubectl(pins, "apply", "-f", "-"), stdin=yaml.safe_dump(manifest, sort_keys=True))
    for args in inj.apply_args:
        runner.run(kubectl(pins, *args))
    if confirm:
        confirm_injected(runner, pins, inj)


def confirm_injected(runner: Runner, pins: Mapping[str, Any], inj: Injection) -> None:
    """Wait for every chaos object's ``AllInjected`` condition. `kubectl apply` succeeds even when the
    daemon cannot inject (F03's IOChaos on a read-only root, 05 §14.1), and such a case would get an
    answer key for a fault that never ran; a CommandError here makes it ``inject_failed``. A Schedule
    is skipped: it creates its first object one period later, and the one-shot object next to it is
    the one checked (05 §6 F06/F07)."""
    for manifest in inj.manifests:
        if manifest["kind"] == "Schedule":
            continue
        meta = manifest["metadata"]
        ref = f"{str(manifest['kind']).lower()}.chaos-mesh.org/{meta['name']}"
        runner.run(kubectl(pins, "-n", str(meta["namespace"]), "wait", "--for=condition=AllInjected", ref,
                           INJECT_TIMEOUT))  # fmt: skip


def setup(runner: Runner, pins: Mapping[str, Any], plan: Plan) -> Protocol:
    """Build the plan's F12 images and measure the reference p95 per load profile (05 §8.1)."""
    images = [
        img
        for e in plan.entries
        for _, _, inj in _roots(pins, e, "0" * 32, plan.durations_s["fault"])
        for img in inj.images
    ]
    variants.prepare(runner, images, cluster=str(pins["cluster_name"]))
    protocol = Protocol()
    for users in sorted({e.users for e in plan.entries}):
        try:
            protocol.references[users] = measure_reference(runner, pins, users, plan.durations_s["warmup"])
        except CommandError as exc:  # cases still run; their check then covers errors only
            print(f"campaign: no reference p95 at {users} users: {exc}", file=sys.stderr)
            protocol.references[users] = None
        print(f"campaign: reference p95 at {users} users: {protocol.references[users]} ms")
    return protocol


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lab/campaign.py", description=__doc__.splitlines()[0])
    ap.add_argument("--plan", type=Path, help="required unless --cleanup")
    ap.add_argument("--dry-run", action="store_true", help="print every command; touch nothing")
    ap.add_argument("--captures", type=Path, default=CAPTURES_DIR, help=argparse.SUPPRESS)
    ap.add_argument("--cleanup", action="store_true", help="only remove leftover faults and restore config")
    args = ap.parse_args(argv)
    if args.cleanup:
        runner, pins = Runner(dry_run=args.dry_run), load_pins()
        _sweep(runner, pins, {})
        _restore_overlay(runner, pins)
        return 0
    if args.plan is None:
        ap.error("--plan is required unless --cleanup is given")
    try:
        plan = load(args.plan)
    except (OSError, ValueError) as exc:
        print(f"campaign: bad plan {args.plan}: {exc}", file=sys.stderr)
        return 2
    runner = Runner(dry_run=args.dry_run)
    pins = load_pins()
    _sweep(runner, pins, {})  # leftovers of an earlier, killed campaign (#225 item 10)
    _restore_overlay(runner, pins)
    try:
        try:
            protocol = setup(runner, pins, plan)
        except (CommandError, ValueError) as exc:  # e.g. an F12 image that does not build
            print(f"campaign: setup failed: {exc}", file=sys.stderr)
            return 2
        outcomes = [run_case(runner, pins, plan, entry, args.captures, protocol) for entry in plan.entries]
    finally:  # leave the cluster clean even if a case left a config change behind (F11, F12)
        _sweep(runner, pins, {})
        _restore_overlay(runner, pins)
    return 0 if all(o in {"captured", "dry_run"} for o in outcomes) else 1


def delete_all_chaos(runner: Runner, pins: Mapping[str, Any], attempt: dict[str, Any] | None = None) -> None:
    """Delete every chaos object in the app namespace. If that times out, Chaos Mesh is holding an
    object it cannot recover (it retries a failed apply forever and keeps its finalizer, 05 §14.1),
    so the finalizers of what is left are removed; the next reset restarts every pod, which drops
    anything the daemon did inject. Raises CommandError only if the removal itself fails."""
    app = ("-n", str(pins["app_namespace"]))
    try:
        runner.run(
            kubectl(pins, *app, "delete", CHAOS_KINDS, "--all", "--ignore-not-found", CHAOS_DELETE_TIMEOUT)
        )
    except CommandError as exc:
        left = sorted(runner.run(kubectl(pins, *app, "get", CHAOS_KINDS, "-o", "name")).split())
        for ref in left:
            runner.run(kubectl(pins, *app, "patch", ref, "--type=merge", "-p", NO_FINALIZERS))
        print(f"campaign: removed the finalizers of {', '.join(left) or 'nothing'}: {exc}", file=sys.stderr)
        if attempt is not None:
            attempt.setdefault("forced_removal", []).extend(left)


def _sweep(runner: Runner, pins: Mapping[str, Any], attempt: dict[str, Any]) -> None:
    """Delete every chaos object in the app namespace; a failure is recorded, not raised."""
    try:
        delete_all_chaos(runner, pins, attempt)
    except CommandError as exc:
        attempt["sweep_error"] = str(exc)


def _restore_overlay(runner: Runner, pins: Mapping[str, Any]) -> None:
    """Re-apply the overlay, which undoes a CPU cut or Service port (F11) or an image (F12) that a
    failed revert left behind."""
    try:
        runner.run(kubectl(pins, "apply", "-k", str(OB_DIR / "overlay")))
    except CommandError as exc:
        print(f"campaign: final overlay restore failed: {exc}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
