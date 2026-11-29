"""05 §6 catalog completion: F03, F09, F11 target-port, F12, F13 stress, and the plan-level F15
(multi-fault), F16 (benign noise) and decoy changes (05 §7)."""

import json
import re
from typing import Any

import pytest
from vlab import variants
from vlab.cluster import load_pins, service_target_ports, vendored_images
from vlab.faults import CATALOG, CHAOS_KINDS, FAULTS, MULTI_ROOT_FAULTS, get_fault, has_variants, injection
from vlab.package import DENY
from vlab.plan import DECOY_AFTER_S, NOISE_GAP_S, NOISE_S, Decoy, Noise, Root, parse
from vlab.plan_gen import GRIDS, MULTI_CASES, MULTI_OFFSET_S, grid, night, plan_document, share

PINS = load_pins()
IMAGE = vendored_images(PINS)["productcatalogservice"]


def _inj(fault_id: str, target: str, severity: str = "L1", variant: str = "", **kw: Any) -> Any:
    fault = get_fault(fault_id, target, severity, variant)
    return injection(fault, target=target, severity=severity, name="n", namespace="ns", duration_s=600, **kw)


def _plan(*entries: dict[str, Any], **over: Any) -> Any:
    return parse({"profile": "ob", "seed": 7, "entries": list(entries), **over})


def test_reset_and_sweep_cover_the_new_chaos_kinds() -> None:
    kinds = set(CHAOS_KINDS.split(","))
    used = {f.tool.split("/", 1)[1].lower() for f in FAULTS if f.tool.startswith("chaos-mesh/")}
    assert used <= kinds and {"iochaos", "httpchaos"} <= kinds


def test_f03_delays_every_operation_on_the_redis_volume() -> None:
    (m,) = _inj("F03", "redis-cart", "L2").manifests
    assert m["kind"] == "IOChaos"
    assert m["spec"] | {"selector": None} == {
        "mode": "all", "selector": None, "action": "latency", "containerNames": ["redis"],
        "volumePath": "/data", "delay": "500ms", "percent": 100, "duration": "600s",
    }  # fmt: skip
    with pytest.raises(ValueError):
        get_fault("F03", "cartservice", "L1")  # OB services mount no volume


def test_f03_volume_is_the_vendored_redis_mount() -> None:
    from vlab.cluster import manifest_path

    text = manifest_path(PINS).read_text(encoding="utf-8")
    assert re.search(r"- mountPath: /data\n\s+name: redis-data", text)


def test_f09_aborts_frontend_http_on_a_route_subset_then_everywhere() -> None:
    l1, l2 = (_inj("F09", "frontend", s).manifests[0] for s in ("L1", "L2"))
    assert l1["kind"] == "HTTPChaos" and l1["spec"]["port"] == 8080
    assert (l1["spec"]["path"], l2["spec"]["path"]) == ("/cart*", "*")
    assert l1["spec"]["abort"] is True and l1["spec"]["target"] == "Request"
    with pytest.raises(ValueError):
        get_fault("F09", "cartservice", "L1")  # gRPC services are not targets


def test_f11_target_port_breaks_and_restores_the_vendored_port() -> None:
    port = service_target_ports(PINS)["cartservice"]
    assert port == 7070
    inj = _inj("F11", "cartservice", variant="target-port", target_port=port)
    assert inj.manifests == ()
    (apply_,), (revert,) = inj.apply_args, inj.revert_args
    assert apply_[:6] == ("-n", "ns", "patch", "service", "cartservice", "--type=json")
    assert json.loads(apply_[-1]) == [{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 7071}]
    assert json.loads(revert[-1])[0]["value"] == 7070
    with pytest.raises(ValueError):
        _inj("F11", "cartservice", variant="target-port")  # no vendored port, no revert
    assert set(get_fault("F11", "cartservice", "L1", "target-port").levels) == {"L1"}


def test_f11_default_is_still_the_cpu_cut() -> None:
    assert get_fault("F11", "frontend", "L1").variant == "cpu-limit"
    assert _inj("F11", "frontend", cpu_limit="200m").apply_args[0][-1] == "--limits=cpu=50m"


def test_f13_stress_variant_loads_the_redis_container() -> None:
    (m,) = _inj("F13", "redis-cart", "L1", "stress").manifests
    assert m["kind"] == "StressChaos"
    assert m["spec"]["containerNames"] == ["redis"]
    assert m["spec"]["stressors"] == {"cpu": {"workers": 2, "load": 80}}
    assert _inj("F13", "redis-cart").manifests[0]["kind"] == "NetworkChaos"  # default unchanged


def test_f12_deploys_a_neutral_tag_and_reverts_to_the_vendored_digest() -> None:
    assert IMAGE.startswith("us-central1-docker.pkg.dev/") and "@sha256:" in IMAGE
    inj = _inj("F12", "productcatalogservice", "L2", image=IMAGE)
    (img,) = inj.images
    assert re.fullmatch(r"veyllab/productcatalogservice:r-[0-9a-f]{8}", img.tag)
    assert inj.apply_args == (
        ("-n", "ns", "set", "image", "deploy/productcatalogservice", f"server={img.tag}"),
    )
    assert inj.revert_args == (
        ("-n", "ns", "set", "image", "deploy/productcatalogservice", f"server={IMAGE}"),
    )
    assert dict(img.build_args) == {"BASE": IMAGE, "EXTRA_LATENCY": "1s"}


def test_f12_tags_differ_per_variant_and_level_and_never_leak() -> None:
    tags = {
        _inj("F12", "productcatalogservice", s, v, image=IMAGE).images[0].tag
        for v, s in (("latency", "L1"), ("latency", "L2"), ("empty-catalog", "L1"))
    }
    assert len(tags) == 3
    assert all(DENY.search(t) is None for t in tags)  # 05 §11: neutral image tags
    assert tags == {
        _inj("F12", "productcatalogservice", s, v, image=IMAGE).images[0].tag
        for v, s in (("latency", "L1"), ("latency", "L2"), ("empty-catalog", "L1"))
    }  # same context and arguments, same tag


def test_f12_build_commands_and_workdir() -> None:
    img = _inj("F12", "productcatalogservice", "L1", "empty-catalog", image=IMAGE).images[0]
    with pytest.raises(ValueError):
        variants.build_commands(img, cluster="veyllab")
    build, load = variants.build_commands(img, cluster="veyllab", workdir="/src/")
    assert build[:4] == ["docker", "build", "--tag", img.tag]
    assert "CATALOG_DIR=/src" in build and f"BASE={IMAGE}" in build
    assert build[-1] == str(variants.VARIANTS_DIR / "empty-catalog")
    assert load == ["kind", "load", "docker-image", img.tag, "--name", "veyllab"]
    for name in variants.SPECS:
        assert (variants.VARIANTS_DIR / name / "Dockerfile").is_file()


def test_variant_faults_record_their_variant_name() -> None:
    assert {f.fault_id for f in FAULTS if has_variants(f.fault_id)} == {"F11", "F12", "F13"}


# --- plans: F15, F16, decoys -------------------------------------------------------------


def test_f15_entry_has_two_roots_and_keys_the_first() -> None:
    roots = [
        {"fault": "F01", "target": "cartservice"},
        {"fault": "F04", "target": "frontend", "offset_s": 60},
    ]
    plan = _plan({"fault": "F15", "roots": roots})
    (e,) = plan.entries
    assert (e.fault, e.target, e.severity) == ("F15", "cartservice", "L1")
    assert e.roots == (Root("F01", "cartservice", "L1"), Root("F04", "frontend", "L1", offset_s=60))


def test_single_fault_entries_have_their_own_root() -> None:
    (e,) = _plan({"fault": "F11", "target": "frontend", "variant": "target-port"}).entries
    assert e.variant == "target-port"
    assert e.roots == (Root("F11", "frontend", "L1", "target-port"),)
    assert _plan({"fault": "F14"}).entries[0].roots == ()


def test_decoys_are_drawn_from_the_seed_inside_the_window() -> None:
    entries = [{"fault": "F01", "target": "frontend", "decoy": True}] * 40
    a, b = _plan(*entries).entries, _plan(*entries).entries
    assert a == b  # same plan, same decoys
    decoys = [e.decoy for e in a]
    assert all(isinstance(d, Decoy) for d in decoys)
    assert all(d is not None and d.target not in {"frontend", "loadgenerator"} for d in decoys)
    assert all(d is not None and -600 <= d.offset_s <= DECOY_AFTER_S for d in decoys)
    assert len({d.target for d in decoys if d is not None}) > 3  # not always the same service
    short = _plan(entries[0], durations_s={"baseline": 60, "fault": 60}).entries[0].decoy
    assert short is not None and -60 <= short.offset_s <= 60  # clipped to the phases


def test_explicit_decoy_and_f15_decoy_avoids_both_roots() -> None:
    (e,) = _plan({"fault": "F14", "decoy": {"target": "emailservice", "offset_s": -30}}).entries
    assert e.decoy is not None and (e.decoy.target, e.decoy.offset_s) == ("emailservice", -30)
    roots = [{"fault": "F01", "target": "cartservice"}, {"fault": "F05", "target": "frontend"}]
    for f15 in _plan(*[{"fault": "F15", "roots": roots, "decoy": True}] * 20).entries:
        assert f15.decoy is not None and f15.decoy.target not in {"cartservice", "frontend"}


def test_noise_is_a_two_minute_spike_that_ends_before_the_fault() -> None:
    for e in _plan(*[{"fault": "F14", "noise": True}] * 30).entries:
        assert isinstance(e.noise, Noise)
        assert (e.noise.duration_s, e.noise.replicas) == (NOISE_S, 3)  # 30 users
        assert e.noise.offset_s >= -600 and e.noise.offset_s + NOISE_S <= -NOISE_GAP_S


# --- grids ---------------------------------------------------------------------------------


def test_x11_grid_is_frozen() -> None:
    """Nights still to be dealt from an X-11 seed must not change (regression: values computed with
    the grid as it was before the catalog grew)."""
    import hashlib

    g = grid(1)
    assert len(g) == 136
    digest = hashlib.sha256(json.dumps(g, sort_keys=True).encode()).hexdigest()
    assert digest == "e0b658cd694e7ed707e3552639565515b292882f8e65eba1bba9afd6001edcdb"


def test_full_grid_covers_every_variant_multi_fault_noise_and_decoys() -> None:
    g = grid(3, name="full")
    singles = {(e["fault"], e.get("variant", "")) for e in g if "target" in e}
    assert {(f.fault_id, "" if f is CATALOG[f.fault_id] else f.variant) for f in FAULTS} <= singles
    multi = [e for e in g if e["fault"] == "F15"]
    assert len(multi) == MULTI_CASES
    for e in multi:
        (a, b) = e["roots"]
        assert {a["fault"], b["fault"]} <= set(MULTI_ROOT_FAULTS) and a["target"] != b["target"]
        assert b["offset_s"] == MULTI_OFFSET_S
    noisy = [e for e in g if e.get("noise")]
    assert 0.09 <= len(noisy) / len(g) <= 0.11 and all(e.get("users", 10) == 10 for e in noisy)
    assert 0.35 <= sum(bool(e.get("decoy")) for e in g) / len(g) <= 0.65
    assert grid(3, name="full") == g
    with pytest.raises(ValueError):
        grid(3, name="nope")
    assert GRIDS == ("x11", "full")


def test_every_full_grid_night_is_a_valid_plan() -> None:
    mine = share(grid(5, name="full"), laptops=3, laptop=2)
    for n in range(1, 4):
        if entries := night(mine, night=n):
            assert parse(plan_document(entries, seed=5)).entries
