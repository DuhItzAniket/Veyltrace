"""Fault catalog for the `ob` profile (05 §6): F01–F09, F11–F13, plus the F14 control.

Parameters are the catalog's a-priori L1/L2 levels; every value used is written into the answer
key's ``injection_json``. Three faults have variants (05 §6 "Tool" column): F11 cuts a CPU limit
or breaks a Service ``targetPort``, F12 deploys one of two locally built images, F13 delays the
datastore's network or stresses its CPU. F15 (multi-fault) and F16 (benign noise) are plan-level:
`vlab.plan` combines catalog roots and adds the load spike. F10 needs the `otel` profile, whose faults are
not built yet (05 §4), and lives in `vlab.flags`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from vlab import variants

#: OB application services that may be fault targets (05 §6 "Targets"; loadgenerator never is).
OB_SERVICES = (
    "adservice",
    "cartservice",
    "checkoutservice",
    "currencyservice",
    "emailservice",
    "frontend",
    "paymentservice",
    "productcatalogservice",
    "recommendationservice",
    "shippingservice",
)
#: The datastore target of F03 and F13.
DATASTORES = ("redis-cart",)
#: Container name per Deployment (root_component in the answer key).
CONTAINER = {**{s: "server" for s in OB_SERVICES}, "redis-cart": "redis"}
CHAOS_API = "chaos-mesh.org/v1alpha1"
#: Chaos Mesh kinds the campaign may leave behind; reset deletes them all (05 §8.1).
CHAOS_KINDS = "stresschaos,networkchaos,podchaos,iochaos,httpchaos,schedules.chaos-mesh.org"
#: How long a chaos object's delete may wait for Chaos Mesh to recover it (a priori: a healthy
#: recovery takes seconds). Without a limit `kubectl delete` waits forever on an object whose apply
#: keeps failing, because Chaos Mesh never releases its finalizer (live check 2026-11-29, 05 §14.1).
CHAOS_DELETE_TIMEOUT = "--timeout=120s"
#: F14 (05 §6): a no-fault control. It has no target and injects nothing; the case records the same
#: phases so the 05 §8.2 rule can confirm that nothing moved.
NO_FAULT = "F14"
#: F15 (05 §6): two overlapping roots, each one of these faults at L1 on its own service.
MULTI_FAULT = "F15"
MULTI_ROOT_FAULTS = ("F01", "F04", "F05")
#: Repeat period of the L2 kill faults (05 §6 F06/F07: "every 120 s").
REPEAT_S = 120
#: redis-cart's emptyDir `redis-data` mount in the vendored manifest: F03's only volume target,
#: because the OB application services mount no volume (05 §6 F03 "To verify").
REDIS_VOLUME = "/data"
#: The frontend container's HTTP port in the vendored manifest (F09's HTTPChaos listens there).
FRONTEND_PORT = 8080


@dataclass(frozen=True)
class Fault:
    fault_id: str
    fault_class: str  # 03 §1 fault_class vocabulary
    indicator: str  # 03 §1 indicator vocabulary
    mode: str | None  # 03 §1 mode vocabulary by mechanism (synth's pairs); None: no value fits
    tool: str  # "chaos-mesh/<Kind>" or "kubectl/<verb>"
    levels: Mapping[str, Mapping[str, Any]]
    targets: tuple[str, ...] = OB_SERVICES
    #: Name of this variant when a fault has more than one (05 §6); "" for single-variant faults.
    variant: str = ""
    #: Kind of the change record the injection itself produces (05 §7): F11's `set resources` is a
    #: `config` row and F12's `set image` a `deploy` row; None when it makes none (a Service patch
    #: is not watched by the Collector's k8s_objects receiver).
    change_kind: str | None = None


_STRESS_CPU = {"L1": {"workers": 2, "load": 80}, "L2": {"workers": 2, "load": 100}}
_DELAY = {"L1": {"latency_ms": 200, "jitter_pct": 10}, "L2": {"latency_ms": 1000, "jitter_pct": 10}}

#: Every catalog entry; the first entry of a fault id is its default variant.
FAULTS: tuple[Fault, ...] = (
    Fault("F01", "cpu", "cpu", "resource", "chaos-mesh/StressChaos", _STRESS_CPU),
    Fault("F02", "mem", "mem", "resource", "chaos-mesh/StressChaos",
          {"L1": {"workers": 1, "size_mb": 256}, "L2": {"workers": 1, "size_mb": 512}}),
    Fault("F03", "disk", "diskio", "resource", "chaos-mesh/IOChaos",
          {"L1": {"delay_ms": 100, "percent": 100, "volume_path": REDIS_VOLUME},
           "L2": {"delay_ms": 500, "percent": 100, "volume_path": REDIS_VOLUME}},
          targets=DATASTORES),
    Fault("F04", "delay", "latency", "network", "chaos-mesh/NetworkChaos", _DELAY),
    Fault("F05", "loss", "latency", "network", "chaos-mesh/NetworkChaos",  # 04 §7: loss -> latency
          {"L1": {"loss_pct": 10}, "L2": {"loss_pct": 50}}),
    Fault("F06", "availability", "error", None, "chaos-mesh/PodChaos",
          {"L1": {"action": "pod-kill", "repeat_s": 0},
           "L2": {"action": "pod-kill", "repeat_s": REPEAT_S}}),
    Fault("F07", "availability", "error", None, "chaos-mesh/PodChaos",
          {"L1": {"action": "container-kill", "repeat_s": 0},
           "L2": {"action": "container-kill", "repeat_s": REPEAT_S}}),
    Fault("F08", "availability", "error", None, "chaos-mesh/PodChaos",
          {"L1": {"action": "pod-failure", "duration_s": 200},
           "L2": {"action": "pod-failure", "duration_s": 600}}),
    # HTTPChaos has no request percentage, so the 10% / 50% levels of 05 §6 become a route subset
    # (the cart pages) and every route; it intercepts the frontend's HTTP port only, because it is
    # not expected to work on OB's gRPC services (ADR 20261129-ak-lab-catalog-completion).
    Fault("F09", "error", "error", "network", "chaos-mesh/HTTPChaos",
          {"L1": {"target": "Request", "port": FRONTEND_PORT, "path": "/cart*", "abort": True},
           "L2": {"target": "Request", "port": FRONTEND_PORT, "path": "*", "abort": True}},
          targets=("frontend",)),
    Fault("F11", "config", "cpu", "change", "kubectl/set-resources",
          {"L1": {"cpu_divisor": 4}, "L2": {"cpu_divisor": 10}}, variant="cpu-limit", change_kind="config"),
    # A wrong port has one level: the Service sends traffic to a port nothing listens on.
    Fault("F11", "config", "error", "change", "kubectl/patch-service",
          {"L1": {"target_port_offset": 1}}, variant="target-port"),
    # Bad deploys (`vlab.variants` builds the images): one adds latency, one makes lookups fail.
    Fault("F12", "delay", "latency", "change", "kubectl/set-image",
          {"L1": {"image_variant": "latency", "extra_latency": "200ms"},
           "L2": {"image_variant": "latency", "extra_latency": "1s"}},
          targets=variants.TARGETS, variant="latency", change_kind="deploy"),
    Fault("F12", "error", "error", "change", "kubectl/set-image",
          {"L1": {"image_variant": "empty-catalog"}},
          targets=variants.TARGETS, variant="empty-catalog", change_kind="deploy"),
    Fault("F13", "dependency", "latency", "dependency", "chaos-mesh/NetworkChaos", _DELAY,
          targets=DATASTORES, variant="delay"),
    Fault("F13", "dependency", "latency", "dependency", "chaos-mesh/StressChaos", _STRESS_CPU,
          targets=DATASTORES, variant="stress"),
)  # fmt: skip

#: Default variant per fault id (the first entry of each id in FAULTS).
CATALOG: Mapping[str, Fault] = {f.fault_id: f for f in reversed(FAULTS)}
#: Every variant, keyed by (fault id, variant name).
VARIANTS: Mapping[tuple[str, str], Fault] = {(f.fault_id, f.variant): f for f in FAULTS}


def variants_of(fault_id: str) -> tuple[Fault, ...]:
    return tuple(f for f in FAULTS if f.fault_id == fault_id)


def has_variants(fault_id: str) -> bool:
    return len(variants_of(fault_id)) > 1


def get_fault(fault_id: str, target: str, severity: str, variant: str = "") -> Fault:
    """The catalog entry, after checking that variant, target and severity are allowed
    (``variant`` "" is the fault's default)."""
    if fault_id not in CATALOG:
        raise ValueError(f"fault {fault_id!r} is not in the catalog (have {sorted(CATALOG)})")
    fault = VARIANTS.get((fault_id, variant)) if variant else CATALOG[fault_id]
    if fault is None:
        names = [f.variant for f in variants_of(fault_id)]
        raise ValueError(f"variant {variant!r} is not one of {fault_id}'s {names}")
    if target not in fault.targets:
        raise ValueError(f"target {target!r} is not allowed for {fault_id} (allowed: {list(fault.targets)})")
    if severity not in fault.levels:
        raise ValueError(f"severity {severity!r} not in {sorted(fault.levels)} for {fault_id}")
    return fault


@dataclass(frozen=True)
class Injection:
    """How to inject and remove one fault: Chaos Mesh objects to apply, or kubectl argument lists."""

    manifests: tuple[dict[str, Any], ...]
    apply_args: tuple[tuple[str, ...], ...]
    revert_args: tuple[tuple[str, ...], ...]
    #: Images `vlab.variants` must build and load into kind before the injection (F12).
    images: tuple[variants.Image, ...] = ()


def _selector(namespace: str, target: str) -> dict[str, Any]:
    return {"namespaces": [namespace], "labelSelectors": {"app": target}}


def _delay(params: Mapping[str, Any]) -> dict[str, str]:
    latency = int(params["latency_ms"])
    return {"latency": f"{latency}ms", "jitter": f"{latency * int(params['jitter_pct']) // 100}ms",
            "correlation": "0"}  # fmt: skip


def _chaos_spec(
    fault: Fault, target: str, params: Mapping[str, Any], namespace: str, duration_s: int
) -> dict[str, Any]:
    spec: dict[str, Any] = {"mode": "all", "selector": _selector(namespace, target)}
    kind = fault.tool.split("/", 1)[1]
    if kind == "StressChaos":  # F01, F02, F13 stress
        spec["containerNames"] = [CONTAINER[target]]
        spec["stressors"] = (
            {"memory": {"workers": params["workers"], "size": f"{params['size_mb']}MB"}}
            if fault.fault_id == "F02"
            else {"cpu": {"workers": params["workers"], "load": params["load"]}}
        )
    elif kind == "IOChaos":  # F03: no `path` or `methods`, so every operation on every file
        spec |= {"action": "latency", "containerNames": [CONTAINER[target]],
                 "volumePath": params["volume_path"], "delay": f"{params['delay_ms']}ms",
                 "percent": params["percent"]}  # fmt: skip
    elif kind == "HTTPChaos":  # F09
        spec |= {"target": params["target"], "port": params["port"], "path": params["path"],
                 "abort": params["abort"]}  # fmt: skip
    elif fault.fault_id in {"F04", "F13"}:
        spec |= {"action": "delay", "direction": "to", "delay": _delay(params)}
    elif fault.fault_id == "F05":
        spec |= {
            "action": "loss",
            "direction": "to",
            "loss": {"loss": str(params["loss_pct"]), "correlation": "0"},
        }
    else:  # PodChaos F06-F08
        spec["action"] = params["action"]
        if params["action"] == "container-kill":
            spec["containerNames"] = [CONTAINER[target]]
        if params["action"] == "pod-failure":
            duration_s = min(duration_s, int(params["duration_s"]))
    # One-shot kills have no duration; everything else ends by itself even if the orchestrator dies.
    if fault.fault_id not in {"F06", "F07"}:
        spec["duration"] = f"{duration_s}s"
    return spec


def cpu_millicores(limit: str) -> int:
    """'200m' -> 200, '1' -> 1000, '0.5' -> 500."""
    return int(limit[:-1]) if limit.endswith("m") else round(float(limit) * 1000)


def injection(
    fault: Fault,
    *,
    target: str,
    severity: str,
    name: str,
    namespace: str,
    duration_s: int,
    cpu_limit: str | None = None,
    cpu_request: str | None = None,
    target_port: int | None = None,
    image: str | None = None,
) -> Injection:
    """The injection for one plan entry.

    The keyword values come from the vendored manifest and overlay, so every revert restores what
    the lab deployed, never what the live cluster happens to hold: ``cpu_limit`` and
    ``cpu_request`` for F11's limit cut (the request is cut with the limit, because Kubernetes
    rejects a limit below the request, seen live on 2026-11-09), ``target_port`` for F11's Service
    variant and ``image`` (name@digest) for F12.
    """
    params = fault.levels[severity]
    deploy, ns = f"deploy/{target}", ("-n", namespace)
    if fault.tool == "kubectl/set-resources":
        if cpu_limit is None:
            raise ValueError("F11 needs the target's CPU limit")
        cut = max(1, cpu_millicores(cpu_limit) // int(params["cpu_divisor"]))
        container = f"--containers={CONTAINER[target]}"
        apply_, revert = [f"--limits=cpu={cut}m"], [f"--limits=cpu={cpu_limit}"]
        if cpu_request is not None and cpu_millicores(cpu_request) > cut:
            apply_.append(f"--requests=cpu={cut}m")
            revert.append(f"--requests=cpu={cpu_request}")
        return Injection(
            (),
            ((*ns, "set", "resources", deploy, container, *apply_),),
            ((*ns, "set", "resources", deploy, container, *revert),),
        )
    if fault.tool == "kubectl/patch-service":
        if target_port is None:
            raise ValueError("F11 target-port needs the target Service's targetPort")
        wrong = target_port + int(params["target_port_offset"])
        patch = ("patch", "service", target, "--type=json", "-p")
        return Injection((), ((*ns, *patch, _port_patch(wrong)),), ((*ns, *patch, _port_patch(target_port)),))
    if fault.tool == "kubectl/set-image":
        if image is None:
            raise ValueError("F12 needs the target's vendored image (name@digest)")
        built = variants.image(str(params["image_variant"]), target=target, base=image, params=params)
        container = CONTAINER[target]
        return Injection(
            (),
            ((*ns, "set", "image", deploy, f"{container}={built.tag}"),),
            ((*ns, "set", "image", deploy, f"{container}={image}"),),
            (built,),
        )
    kind = fault.tool.split("/", 1)[1]
    spec = _chaos_spec(fault, target, params, namespace, duration_s)
    objects = [(kind, name, spec)]
    if int(params.get("repeat_s", 0)):
        # A Schedule fires first one period after it is created (measured 2026-11-09: 120 s), so the
        # one-shot object above kills at t_inject and the Schedule repeats it; the Schedule owns (and
        # deletes) the PodChaos objects it creates.
        every = f"@every {params['repeat_s']}s"
        repeat = {"schedule": every, "type": "PodChaos", "historyLimit": 1, "concurrencyPolicy": "Forbid",
                  "podChaos": spec}  # fmt: skip
        objects.append(("Schedule", f"{name}-r", repeat))
    manifests = tuple(
        {"apiVersion": CHAOS_API, "kind": k, "metadata": {"name": n, "namespace": namespace}, "spec": s}
        for k, n, s in objects
    )
    reverts = tuple(
        ("-n", namespace, "delete", "schedules.chaos-mesh.org" if k == "Schedule" else k.lower(), n,
         "--ignore-not-found", CHAOS_DELETE_TIMEOUT)
        for k, n, _ in reversed(objects)
    )  # fmt: skip
    return Injection(manifests, (), reverts)


def _port_patch(port: int) -> str:
    """JSON patch of the Service's port; every OB Service exposes exactly one."""
    return json.dumps([{"op": "replace", "path": "/spec/ports/0/targetPort", "value": port}])
