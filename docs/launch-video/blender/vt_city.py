"""The city of services: layout, pipes, packets and the night lighting. Used by shots 1-3 and 10."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import bpy
from vt_assets import Link, Service, connect, lab_block, packets, tree
from vt_lib import PAL, area_light, mat_emit

# The layout mirrors the shape of the console's synthetic demo case: an entry service in front
# (it carries the alert beacon), the services it calls behind it. Buildings carry no names in the
# film; the shapes are only "a city of services".
LAYOUT = [
    # name, loc, size, (unused), style, beacon
    ("frontend", (0.0, -1.2, 0.0), (2.2, 1.7, 1.6), "", "cube", True),
    ("catalog", (-3.6, 0.6, 0.0), (1.4, 1.4, 1.2), "", "dome", False),
    ("recommend", (3.7, 0.4, 0.0), (1.2, 1.2, 2.2), "", "tall", False),
    ("checkout", (0.2, 2.8, 0.0), (1.6, 1.5, 1.4), "", "cube", False),
    ("cart", (-3.0, 4.5, 0.0), (1.3, 1.3, 1.7), "", "tall", False),
    ("payment", (3.2, 5.2, 0.0), (1.6, 1.5, 1.2), "", "dome", False),
]
EDGES = [
    ("frontend", "catalog"),
    ("frontend", "recommend"),
    ("frontend", "checkout"),
    ("checkout", "cart"),
    ("checkout", "payment"),
    ("recommend", "catalog"),
]


@dataclass
class City:
    services: dict[str, Service]
    links: dict[tuple[str, str], Link]
    packets: dict[tuple[str, str], list[bpy.types.Object]]


def build_city(f0: int = 1, f1: int = 240, with_packets: bool = True) -> City:
    services: dict[str, Service] = {}
    for i, (name, loc, size, _roof, style, beacon) in enumerate(LAYOUT):
        rot = -math.atan2(loc[0], loc[1] + 8) * 0.6  # each block turns a little toward the plaza
        services[name] = lab_block(name, loc, size, style, seed=i + 3, beacon=beacon, rot_z=rot)
    links = {}
    pk = {}
    for k, (a, b) in enumerate(EDGES):
        ln = connect(services[a], services[b], lift=0.35 + 0.2 * (k % 3))
        links[(a, b)] = ln
        if with_packets:
            m = mat_emit(f"pk_{a}_{b}", PAL["packet"], 2.2)
            pk[(a, b)] = packets(
                ln.curve, 3, f0, f1, PAL["packet"], name=f"pk_{a}_{b}_", travel=54 + 6 * k, seed=k, mat=m
            )
    # scatter: trees and lamp posts, fixed positions (no RNG at layout level: shots must match)
    for i, (x, y, h) in enumerate(
        [
            (-6.2, -2.0, 1.0),
            (-5.6, 2.6, 0.9),
            (6.0, -1.6, 1.1),
            (6.4, 3.0, 0.8),
            (-1.6, 6.8, 1.0),
            (1.4, 7.4, 0.9),
            (-7.2, 0.4, 0.7),
            (5.4, 6.6, 1.0),
            (-4.6, -4.4, 0.8),
            (4.8, -4.6, 0.9),
            (-2.0, -5.6, 0.7),
            (2.4, -6.0, 0.8),
        ]
    ):
        tree(f"tree{i}", (x, y, 0), h, seed=i)
    perch((-1.7, -3.2, 0))
    paths()
    return City(services, links, pk)


def perch(loc: tuple[float, float, float]) -> None:
    """The guide's home: a lamp post with a little round platform instead of a lamp."""
    from vt_lib import cyl, mat_plastic, torus

    cyl("perch_post", 0.035, 1.05, (loc[0], loc[1], 0.525), mat_plastic("post", PAL["cream_dark"], 0.4))
    cyl(
        "perch_dish",
        0.2,
        0.06,
        (loc[0], loc[1], 1.08),
        mat_plastic("perch", PAL["green"], 0.35, coat=0.4),
        bevel=0.025,
    )
    torus("perch_ring", 0.2, 0.018, (loc[0], loc[1], 1.11), mat_emit("perch_glow", PAL["packet"], 2.0))


def paths() -> None:
    """A round plaza in front of the entry service; the white page stays otherwise clean."""
    from vt_lib import cyl, mat_plastic, torus

    cyl("plaza", 1.6, 0.04, (0, -3.6, 0.0), mat_plastic("plaza", PAL["green_weak"], 0.6), bevel=0.02, segs=64)
    torus("plaza_rim", 1.6, 0.05, (0, -3.6, 0.03), mat_plastic("path", PAL["cream_dark"], 0.8))


def night_lights() -> None:
    """Studio daylight on the white page: a big soft key, a gentle rim, white bounce from the world."""
    area_light("key", (-8, -9, 11), (0, 1, 0), 2600, (1.0, 0.98, 0.95, 1), size=8)
    area_light("rim", (7, 12, 7), (0, 1, 0.5), 500, (0.95, 1.0, 0.97, 1), size=8)


def fault(city: City, root: str, path: list[str], frame: int, ripple_frames: int = 10) -> None:
    """The root service's windows flicker to coral; the fault rides its pipes up to the entry."""
    win = city.services[root].window_mat
    b = win.node_tree.nodes["Principled BSDF"]
    col = b.inputs["Emission Color"]
    stren = b.inputs["Emission Strength"]
    for f, on in (
        (frame - 1, 1.6),
        (frame, 0.2),
        (frame + 2, 1.8),
        (frame + 3, 0.1),
        (frame + 5, 1.6),
        (frame + 6, 0.2),
        (frame + 8, 1.5),
        (frame + 30, 0.6),
        (frame + 33, 1.5),
        (frame + 60, 0.5),
        (frame + 63, 1.5),
    ):
        stren.default_value = on
        stren.keyframe_insert("default_value", frame=f)
    base = b.inputs["Base Color"]
    for inp in (col, base):
        inp.default_value = PAL["window"]
        inp.keyframe_insert("default_value", frame=frame + 1)
        inp.default_value = PAL["fault"]
        inp.keyframe_insert("default_value", frame=frame + 2)
    # ripple: each pipe on the path turns coral in turn, root first
    f = frame + 8
    for a, b2 in pairwise(path):
        key = (b2, a) if (b2, a) in city.links else (a, b2)
        ln = city.links[key]
        pb = ln.mat.node_tree.nodes["Principled BSDF"]
        pb.inputs["Emission Color"].default_value = PAL["packet"]
        pb.inputs["Emission Color"].keyframe_insert("default_value", frame=f)
        pb.inputs["Emission Strength"].default_value = 0.0
        pb.inputs["Emission Strength"].keyframe_insert("default_value", frame=f)
        pb.inputs["Emission Color"].default_value = PAL["fault"]
        pb.inputs["Emission Color"].keyframe_insert("default_value", frame=f + ripple_frames)
        pb.inputs["Emission Strength"].default_value = 0.8
        pb.inputs["Emission Strength"].keyframe_insert("default_value", frame=f + ripple_frames)
        pb.inputs["Base Color"].default_value = PAL["cream"]
        pb.inputs["Base Color"].keyframe_insert("default_value", frame=f)
        pb.inputs["Base Color"].default_value = PAL["fault"]
        pb.inputs["Base Color"].keyframe_insert("default_value", frame=f + ripple_frames)
        for o in city.packets.get(key, []):
            m = o.active_material
            mb = m.node_tree.nodes["Principled BSDF"]
            for nm in ("Emission Color", "Base Color"):
                mb.inputs[nm].default_value = PAL["packet"]
                mb.inputs[nm].keyframe_insert("default_value", frame=f)
                mb.inputs[nm].default_value = PAL["fault"]
                mb.inputs[nm].keyframe_insert("default_value", frame=f + ripple_frames)
            break  # packets of one link share a material
        f += ripple_frames
    entry = city.services[path[-1]]
    if entry.beacon_mat is not None:
        bb = entry.beacon_mat.node_tree.nodes["Principled BSDF"]
        bb.inputs["Emission Color"].default_value = PAL["green"]
        bb.inputs["Emission Color"].keyframe_insert("default_value", frame=f)
        bb.inputs["Emission Color"].default_value = PAL["amber"]
        bb.inputs["Emission Color"].keyframe_insert("default_value", frame=f + 4)
        for k in range(0, 48, 12):  # the alert beacon pulses: the alert watcher fires
            bb.inputs["Emission Strength"].default_value = 2.5
            bb.inputs["Emission Strength"].keyframe_insert("default_value", frame=f + 4 + k)
            bb.inputs["Emission Strength"].default_value = 0.8
            bb.inputs["Emission Strength"].keyframe_insert("default_value", frame=f + 10 + k)
