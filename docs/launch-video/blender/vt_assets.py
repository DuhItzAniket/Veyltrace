"""Characters and sets of the Veyltrace launch video, all procedural (self-made, no external assets).

* ``LanternBot``: the guide. A small hovering robot whose antenna lantern carries the signal.
* ``city``: the "city of services": cottages joined by pipes that carry packets of light.
* Station builders for the ten engines live in ``vt_stations.py``.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from itertools import pairwise

import bpy
from vt_lib import (
    PAL,
    RGBA,
    Vec3,
    cyl,
    ease_trip,
    empty,
    mat_emit,
    mat_glass,
    mat_plastic,
    parent,
    pipe,
    point_light,
    rbox,
    sphere,
    torus,
)

# ----------------------------------------------------------------------------------- the guide


EMOTES = {
    # eye openness (L, R), eye x-scale, eye lift, look (x, y), head tilt (deg about Y, about X)
    "sleep": ((0.1, 0.1), 1.0, -0.6, (0.0, -0.6), (-6.0, 10.0)),
    "neutral": ((1.0, 1.0), 1.0, 0.0, (0.0, 0.0), (0.0, 0.0)),
    "surprise": ((1.4, 1.4), 1.15, 0.5, (0.0, 0.6), (0.0, -6.0)),
    "curious": ((1.15, 0.85), 1.0, 0.2, (0.4, 0.1), (-14.0, 0.0)),
    "doubt": ((0.55, 0.8), 1.05, 0.0, (0.5, -0.2), (12.0, 4.0)),
    "happy": ((0.38, 0.38), 1.2, 0.9, (0.0, 0.4), (0.0, -8.0)),
    "focus": ((0.75, 0.75), 1.1, 0.0, (0.0, 0.0), (0.0, 6.0)),
}


@dataclass
class LanternBot:
    """The guide's rig. Hierarchy: root (travel, yaw) > squash (volume-keeping scale at the base)
    > body (head tilt) > parts; the antenna pivot lags the body for overlapping action."""

    root: bpy.types.Object
    squash_pv: bpy.types.Object
    body: bpy.types.Object
    antenna: bpy.types.Object
    eye_l: bpy.types.Object
    eye_r: bpy.types.Object
    lantern: bpy.types.Object
    lantern_mat: bpy.types.Material
    eye_mat: bpy.types.Material
    hand_l: bpy.types.Object
    hand_r: bpy.types.Object
    light: bpy.types.Object
    parts: list[bpy.types.Object] = field(default_factory=list)

    # -- basic keys ------------------------------------------------------------------------------
    def at(self, frame: int, loc: Vec3 | None = None, yaw: float | None = None) -> None:
        """Keyframe travel (world location) and/or heading (degrees) at ``frame``."""
        if loc is not None:
            self.root.location = loc
            self.root.keyframe_insert("location", frame=frame)
        if yaw is not None:
            self.root.rotation_euler = (0, 0, math.radians(yaw))
            self.root.keyframe_insert("rotation_euler", frame=frame)

    def squash(self, frame: int, s: float = 1.0) -> None:
        """Squash (<1) or stretch (>1) on Z, keeping volume."""
        w = 1.0 / math.sqrt(s)
        self.squash_pv.scale = (w, w, s)
        self.squash_pv.keyframe_insert("scale", frame=frame)

    def emote(
        self, frame: int, kind: str, look: tuple[float, float] | None = None, tilt: bool = True
    ) -> None:
        """Key an emotion: eye shapes (openness, width, lift, look) and the matching head tilt."""
        (ol, orr), wx, lift, lk, (ty, tx) = EMOTES[kind]
        lk = look or lk
        for e, x0, o in ((self.eye_l, -0.058, ol), (self.eye_r, 0.058, orr)):
            e.scale = (0.95 * wx, 0.4, 1.3 * max(o, 0.06))
            e.location.x = x0 + lk[0] * 0.03
            e.location.z = 0.012 + lk[1] * 0.022 + lift * 0.02 - (1 - min(o, 1.0)) * 0.012
            e.keyframe_insert("scale", frame=frame)
            e.keyframe_insert("location", frame=frame)
        if tilt:
            self.body.rotation_euler = (math.radians(tx), math.radians(ty), 0)
            self.body.keyframe_insert("rotation_euler", frame=frame)

    def blink(self, frame: int, dur: int = 6) -> None:
        """A quick blink around ``frame``: the eyes close and reopen to whatever is keyed around it."""
        for e in (self.eye_l, self.eye_r):
            bpy.context.scene.frame_set(frame)
            sz = e.matrix_basis.to_scale()
            e.keyframe_insert("scale", frame=frame)
            e.scale = (sz.x * 1.08, sz.y, max(sz.z * 0.06, 0.02))
            e.keyframe_insert("scale", frame=frame + dur // 2)
            e.scale = sz
            e.keyframe_insert("scale", frame=frame + dur)

    def lantern_glow(self, frame: int, color: RGBA, strength: float) -> None:
        b = self.lantern_mat.node_tree.nodes["Principled BSDF"]
        b.inputs["Emission Color"].default_value = color
        b.inputs["Base Color"].default_value = color
        b.inputs["Emission Strength"].default_value = strength
        for n in ("Emission Color", "Base Color", "Emission Strength"):
            b.inputs[n].keyframe_insert("default_value", frame=frame)
        self.light.data.color = color[:3]
        self.light.data.keyframe_insert("color", frame=frame)

    # -- composite motions ---------------------------------------------------------------------------
    def breathe(self, f0: int, f1: int, period: int = 48, amp: float = 0.03) -> None:
        """Idle hover: a slow bob with a soft squash at the bottom of each breath."""
        f = f0
        while f <= f1:
            self.squash_pv.location.z = 0.0
            self.squash_pv.keyframe_insert("location", frame=f)
            self.squash(f, 0.97)
            mid = f + period // 2
            self.squash_pv.location.z = amp
            self.squash_pv.keyframe_insert("location", frame=mid)
            self.squash(mid, 1.02)
            f += period

    def hop(self, f: int, height: float = 0.25, dur: int = 16) -> None:
        """Anticipation squash, stretch on the way up, overshoot, squash on landing, settle."""
        z = self.squash_pv
        z.location.z = 0.0
        z.keyframe_insert("location", frame=f)
        self.squash(f, 1.0)
        self.squash(f + 3, 0.78)  # anticipation
        z.location.z = -0.03
        z.keyframe_insert("location", frame=f + 3)
        self.squash(f + 6, 1.18)  # launch stretch
        z.location.z = height
        z.keyframe_insert("location", frame=f + dur // 2)
        self.squash(f + dur // 2, 1.0)
        z.location.z = 0.0
        z.keyframe_insert("location", frame=f + dur)
        self.squash(f + dur, 0.85)  # landing squash
        self.squash(f + dur + 4, 1.04)  # follow-through
        self.squash(f + dur + 8, 1.0)

    def antenna_follow(self, f0: int, f1: int, gain: float = 6.0, lag: int = 3, step: int = 2) -> None:
        """Overlapping action: the antenna swings against the body's acceleration, a few frames late."""
        sc = bpy.context.scene
        pos = {}
        for f in range(f0 - 2 * step, f1 + 2 * step + 1, step):
            sc.frame_set(f)
            pos[f] = self.body.matrix_world.translation.copy()
        for f in range(f0, f1 + 1, step):
            src = f - lag - (f - lag - f0) % step if f - lag >= f0 else f0
            a = pos.get(src + step, pos[src]) - 2 * pos[src] + pos.get(src - step, pos[src])
            inv = self.body.matrix_world.to_3x3().inverted()
            al = inv @ a
            rx = max(min(al.y * gain * 10, 0.6), -0.6)
            ry = max(min(-al.x * gain * 10, 0.6), -0.6)
            self.antenna.rotation_euler = (rx, ry, 0)
            self.antenna.keyframe_insert("rotation_euler", frame=f)


def lantern_bot(name: str = "Bot", loc: Vec3 = (0, 0, 0), scale: float = 1.0) -> LanternBot:
    """Build the guide. Height about 0.62 m at scale 1, face toward -Y."""
    shell = mat_plastic("bot_shell", PAL["cream"], rough=0.32, sss=0.15, coat=0.6, sheen=0.1)
    trim = mat_plastic("bot_trim", PAL["roof_teal"], rough=0.35, coat=0.3)
    face = mat_plastic("bot_face", PAL["ink"], rough=0.15, coat=1.0)
    eye = mat_emit("bot_eye", PAL["green_hi"], strength=2.5)
    lamp = mat_emit("bot_lantern", PAL["lantern"], strength=2.5)
    glass = mat_glass("bot_glass", (1.0, 0.97, 0.9, 1.0), rough=0.05)
    ring = mat_emit("bot_hover", PAL["packet"], strength=1.6)

    root = empty(f"{name}_root", loc)
    root.scale = (scale, scale, scale)
    sq = empty(f"{name}_squash", (0, 0, 0))
    parent(sq, root)
    body = empty(f"{name}_body", (0, 0, 0.28))
    parent(body, sq)

    head = sphere(f"{name}_head", 0.21, (0, 0, 0), shell, scale=(1.0, 0.92, 1.0), segs=48)
    parent(head, body)
    belly = sphere(f"{name}_belly", 0.13, (0, 0, -0.16), shell, scale=(1.0, 0.95, 0.75))
    parent(belly, body)
    band = torus(f"{name}_band", 0.175, 0.018, (0, 0, -0.105), trim)
    band.scale = (1.0, 0.93, 1.0)
    parent(band, body)
    visor = sphere(f"{name}_visor", 0.168, (0, -0.1, 0.015), face, scale=(1.0, 0.62, 0.8), segs=48)
    parent(visor, body)
    eye_l = sphere(f"{name}_eyeL", 0.041, (-0.058, -0.2, 0.012), eye, scale=(0.95, 0.4, 1.3))
    eye_r = sphere(f"{name}_eyeR", 0.041, (0.058, -0.2, 0.012), eye, scale=(0.95, 0.4, 1.3))
    for e in (eye_l, eye_r):
        parent(e, body)
    for side in (-1, 1):
        ear = cyl(
            f"{name}_ear{side}", 0.055, 0.04, (side * 0.205, 0, 0.0), trim, rot=(0, math.radians(90), 0)
        )
        parent(ear, body)
    antenna = empty(f"{name}_antenna", (0, 0.0, 0.19))
    parent(antenna, body)
    stem = cyl(f"{name}_stem", 0.008, 0.16, (0, 0.02, 0.08), mat_plastic("bot_stem", PAL["steel"], 0.3))
    stem.rotation_euler = (math.radians(-12), 0, 0)
    parent(stem, antenna)
    lantern = empty(f"{name}_lantern", (0, 0.04, 0.18))
    parent(lantern, antenna)
    bulb = sphere(f"{name}_bulb", 0.045, (0, 0, 0), glass, segs=32)
    parent(bulb, lantern)
    core = sphere(f"{name}_core", 0.026, (0, 0, 0), lamp)
    parent(core, lantern)
    cap = cyl(f"{name}_cap", 0.03, 0.02, (0, 0, -0.045), trim)
    parent(cap, lantern)
    hand_l = sphere(f"{name}_handL", 0.045, (-0.27, -0.02, -0.12), shell)
    hand_r = sphere(f"{name}_handR", 0.045, (0.27, -0.02, -0.12), shell)
    for h in (hand_l, hand_r):
        parent(h, body)
    glow = torus(f"{name}_hover", 0.08, 0.012, (0, 0, -0.26), ring)
    parent(glow, body)
    light = point_light(f"{name}_lanternLight", (0, 0, 0), 4.0, PAL["lantern"], radius=0.05)
    parent(light, lantern)
    return LanternBot(root, sq, body, antenna, eye_l, eye_r, lantern, lamp, eye, hand_l, hand_r, light)


# ---------------------------------------------------------------------------------- the city


ROOFS = ("roof_teal", "roof_coral", "roof_mustard", "roof_plum", "roof_sky")


@dataclass
class Service:
    """One building of the city; ``window_mat`` is per-building so a fault can recolour just it."""

    name: str
    root: bpy.types.Object
    port: Vec3
    window_mat: bpy.types.Material
    beacon_mat: bpy.types.Material | None = None


def service_house(
    name: str,
    loc: Vec3,
    size: Vec3 = (1.4, 1.2, 1.1),
    roof: str = "roof_teal",
    style: str = "cottage",
    seed: int = 0,
    beacon: bool = False,
    rot_z: float = 0.0,
) -> Service:
    """A plump, friendly building. ``style``: cottage (pitched roof), dome, or tower."""
    rnd = random.Random(seed)
    root = empty(f"{name}_root", loc)
    root.rotation_euler = (0, 0, rot_z)
    wall = mat_plastic(
        f"wall_{name}", PAL["cream"] if rnd.random() < 0.7 else PAL["cream_dark"], 0.55, sss=0.05
    )
    roofm = mat_plastic(ROOFS[0] if roof not in PAL else roof, PAL[roof], 0.4, coat=0.25)
    win = mat_emit(f"win_{name}", PAL["window"], strength=7.0, base=PAL["window"])
    door = mat_plastic("door", PAL["ink"], 0.5)
    w, d, h = size
    if style == "tower":
        body = cyl(f"{name}_body", w * 0.5, h, (0, 0, h / 2), wall, bevel=0.06)
        dome = sphere(f"{name}_dome", w * 0.55, (0, 0, h), roofm, scale=(1, 1, 0.85))
        top = h + w * 0.45
    elif style == "dome":
        body = cyl(f"{name}_body", w * 0.5, h * 0.55, (0, 0, h * 0.275), wall, bevel=0.06)
        dome = sphere(f"{name}_dome", w * 0.52, (0, 0, h * 0.55), roofm, scale=(1, 1, 0.9))
        top = h * 0.55 + w * 0.45
    else:
        body = rbox(f"{name}_body", (w, d, h), (0, 0, h / 2), wall, bevel=0.12)
        # pitched roof: a rounded wedge made from a rotated rounded box, clipped by its own size
        dome = rbox(
            f"{name}_roof",
            (w * 1.12, d * 0.78, d * 0.78),
            (0, 0, h + 0.02),
            roofm,
            bevel=0.1,
            rot=(math.radians(45), 0, 0),
        )
        dome.scale = (1.0, 1.0, 1.0)
        top = h + d * 0.55
    parent(body, root)
    parent(dome, root)
    # windows: warm, slightly inset pills on the front (-Y) face
    cols = 2 if w < 1.3 else 3
    rows = 1 if h < 1.0 else 2
    fy = -(d / 2 if style == "cottage" else w * 0.5) - 0.005
    for i in range(cols):
        for j in range(rows):
            x = (i - (cols - 1) / 2) * (w / (cols + 0.4))
            z = h * (0.42 + 0.33 * j) if style != "dome" else h * 0.28
            if style == "dome" and j > 0:
                continue
            if rows == 1 and cols == 2 and i == 0 and style == "cottage":
                continue  # room for the door
            wn = rbox(f"{name}_win{i}{j}", (0.2, 0.06, 0.26), (x, fy, z), win, bevel=0.06)
            fr = rbox(f"{name}_frame{i}{j}", (0.27, 0.04, 0.33), (x, fy + 0.012, z), roofm, bevel=0.05)
            sill = rbox(f"{name}_sill{i}{j}", (0.32, 0.1, 0.05), (x, fy - 0.02, z - 0.16), roofm, bevel=0.02)
            for o in (wn, fr, sill):
                parent(o, root)
            if (i + j + seed) % 2 == 0:
                box = rbox(
                    f"{name}_flowers{i}{j}",
                    (0.26, 0.09, 0.07),
                    (x, fy - 0.05, z - 0.21),
                    mat_plastic("planter", PAL["cream_dark"], 0.6),
                    bevel=0.02,
                )
                parent(box, root)
                for k in range(3):
                    fl = sphere(
                        f"{name}_fl{i}{j}{k}",
                        0.035,
                        (x - 0.08 + 0.08 * k, fy - 0.06, z - 0.16),
                        mat_plastic(
                            f"flower{k}",
                            (PAL["roof_coral"], PAL["roof_mustard"], PAL["green_hi"])[k],
                            0.5,
                            sss=0.2,
                        ),
                        segs=12,
                    )
                    parent(fl, root)
    if style == "cottage":
        dr = rbox(
            f"{name}_door", (0.26, 0.06, 0.42), (-w * 0.25 if cols == 2 else 0, fy, 0.21), door, bevel=0.1
        )
        parent(dr, root)
    pool = point_light(f"{name}_pool", (0, fy - 0.6, 0.55), 18.0, PAL["window"], radius=0.25)
    parent(pool, root)
    # the service's port: a short chimney where pipes plug in
    px, py = rnd.uniform(-0.15, 0.15) * w, 0.12 * d
    chim = cyl(f"{name}_port", 0.09, 0.32, (px, py, top + 0.06), mat_plastic("port", PAL["steel"], 0.35))
    parent(chim, root)
    ring = torus(f"{name}_portRing", 0.1, 0.022, (px, py, top + 0.22), win)
    parent(ring, root)
    bmat = None
    if beacon:
        bmat = mat_emit(f"beacon_{name}", PAL["green_hi"], strength=10.0)
        mast = cyl(f"{name}_mast", 0.02, 0.5, (0, 0, top + 0.3), mat_plastic("port", PAL["steel"], 0.35))
        lamp = sphere(f"{name}_beacon", 0.09, (0, 0, top + 0.6), bmat)
        parent(mast, root)
        parent(lamp, root)
    lx, ly, lz = loc
    c, sn = math.cos(rot_z), math.sin(rot_z)
    port = (lx + c * px - sn * py, ly + sn * px + c * py, lz + top + 0.24)
    return Service(name, root, port, win, bmat)


def lab_block(
    name: str,
    loc: Vec3,
    size: Vec3 = (1.4, 1.4, 1.4),
    style: str = "cube",
    seed: int = 0,
    beacon: bool = False,
    rot_z: float = 0.0,
) -> Service:
    """A research-centre module: a soft white block with green glowing panels (one service).

    ``style``: cube (band window), tall (vertical light strips), dome (low block with a glass
    skylight). The green panels share one material per block so a fault can turn just this one red.
    """
    from vt_lib import mat_glass

    root = empty(f"{name}_root", loc)
    root.rotation_euler = (0, 0, rot_z)
    body_m = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35, sss=0.04)
    trim_m = mat_plastic("block_trim", PAL["cream_dark"], 0.45)
    win = mat_emit(f"win_{name}", PAL["window"], strength=1.6, base=PAL["green"])
    metal = mat_plastic("satin", PAL["brass"], 0.3, metallic=0.6)
    w, d, h = size
    body = rbox(f"{name}_body", (w, d, h), (0, 0, h / 2), body_m, bevel=min(w, d) * 0.16, segs=6)
    parent(body, root)
    plinth = rbox(f"{name}_plinth", (w * 1.06, d * 1.06, 0.1), (0, 0, 0.05), trim_m, bevel=0.04)
    parent(plinth, root)
    fy = -d / 2 - 0.004
    fx = w / 2 + 0.004
    if style == "tall":
        n = 3 if w >= 1.2 else 2
        for i in range(n):
            x = (i - (n - 1) / 2) * (w / (n + 0.6))
            st = rbox(f"{name}_strip{i}", (0.12, 0.05, h * 0.66), (x, fy, h * 0.52), win, bevel=0.05)
            parent(st, root)
        for k in range(1, 4):  # floor grooves
            gr = rbox(
                f"{name}_groove{k}", (w * 1.005, d * 1.005, 0.025), (0, 0, h * k / 4), trim_m, bevel=0.01
            )
            parent(gr, root)
        top = h
    else:
        bh = 0.2 if style == "cube" else 0.16
        bz = h * (0.62 if style == "cube" else 0.55)
        band_f = rbox(f"{name}_band", (w * 0.78, 0.05, bh), (0, fy, bz), win, bevel=0.06)
        band_s = rbox(f"{name}_bandS", (0.05, d * 0.6, bh), (fx, 0, bz), win, bevel=0.06)
        for o in (band_f, band_s):
            parent(o, root)
        door = rbox(f"{name}_door", (w * 0.26, 0.05, h * 0.36), (w * 0.22, fy, h * 0.18), trim_m, bevel=0.05)
        parent(door, root)
        top = h
        if style == "dome":
            sky = sphere(
                f"{name}_skylight",
                min(w, d) * 0.34,
                (0, 0, h),
                mat_glass("mint_glass", PAL["green_weak"], 0.08),
                scale=(1, 1, 0.8),
            )
            parent(sky, root)
            glow = sphere(f"{name}_skycore", min(w, d) * 0.12, (0, 0, h + 0.05), win)
            parent(glow, root)
            top = h + min(w, d) * 0.27
    # status LED by the door: the service's own health light
    led = sphere(f"{name}_led", 0.05, (-w * 0.3, fy - 0.02, h * 0.25), win, segs=16)
    parent(led, root)
    # rooftop kit: a vent and the port where pipes plug in
    rnd = random.Random(seed)
    vent = cyl(f"{name}_vent", 0.16, 0.14, (-w * 0.22, d * 0.15, top + 0.07), trim_m, bevel=0.03)
    parent(vent, root)
    px, py = rnd.uniform(0.05, 0.22) * w, 0.12 * d
    chim = cyl(f"{name}_port", 0.085, 0.3, (px, py, top + 0.15), metal)
    parent(chim, root)
    ring = torus(f"{name}_portRing", 0.095, 0.022, (px, py, top + 0.3), win)
    parent(ring, root)
    bmat = None
    if beacon:  # the entry service carries the alert beacon (SLO watch)
        bmat = mat_emit(f"beacon_{name}", PAL["green"], strength=1.6)
        mast = cyl(f"{name}_mast", 0.022, 0.55, (-w * 0.25, -d * 0.2, top + 0.27), metal)
        lamp = sphere(f"{name}_beacon", 0.1, (-w * 0.25, -d * 0.2, top + 0.6), bmat)
        parent(mast, root)
        parent(lamp, root)
    lx, ly, lz = loc
    c, sn = math.cos(rot_z), math.sin(rot_z)
    port = (lx + c * px - sn * py, ly + sn * px + c * py, lz + top + 0.31)
    return Service(name, root, port, win, bmat)


def tree(name: str, loc: Vec3, h: float = 0.9, seed: int = 0) -> bpy.types.Object:
    """Lollipop tree: a soft sphere crown on a short trunk."""
    rnd = random.Random(seed)
    root = empty(f"{name}_root", loc)
    trunk = cyl(
        f"{name}_trunk", 0.05, h * 0.5, (0, 0, h * 0.25), mat_plastic("trunk", PAL["cream_dark"], 0.6)
    )
    crown_col = (PAL["green"], hex_mix(PAL["green"], PAL["green_dark"], 0.5))[rnd.random() < 0.5]
    crown = sphere(
        f"{name}_crown",
        h * 0.32,
        (0, 0, h * 0.68),
        mat_plastic(f"crown{crown_col[1]:.3f}", crown_col, 0.6, sss=0.1),
    )
    crown.scale = (1, 1, 1.12)
    parent(trunk, root)
    parent(crown, root)
    return root


def hex_mix(a: RGBA, b: RGBA, t: float) -> RGBA:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, 1.0)


def lamp_post(name: str, loc: Vec3, h: float = 1.1) -> bpy.types.Object:
    root = empty(f"{name}_root", loc)
    post = cyl(f"{name}_post", 0.03, h, (0, 0, h / 2), mat_plastic("post", PAL["cream_dark"], 0.4))
    head = sphere(f"{name}_lamp", 0.09, (0, 0, h + 0.05), mat_emit("lamp", PAL["lantern"], 2.5))
    parent(post, root)
    parent(head, root)
    return root


def island(name: str = "Island", r: float = 9.0, loc: Vec3 = (0, 0, 0)) -> bpy.types.Object:
    """The city's ground: a soft plateau floating in the night, with a cliff in a darker tone."""
    top = mat_plastic("ground_top", PAL["ground_hi"], 0.85)
    side = mat_plastic("ground_side", PAL["ground"], 0.9)
    plate = cyl(name, r, 0.6, (loc[0], loc[1], loc[2] - 0.3), top, bevel=0.25, segs=96)
    under = cyl(
        f"{name}_under", r * 0.96, 2.2, (loc[0], loc[1], loc[2] - 1.6), side, bevel=0.0, segs=96, r2=r * 0.55
    )
    del under
    return plate


@dataclass
class Link:
    a: str
    b: str
    curve: bpy.types.Object
    mat: bpy.types.Material


def connect(a: Service, b: Service, lift: float = 0.9, name: str | None = None) -> Link:
    """A pipe arching from a's port to b's port; dim-glowing so packets read as light inside it."""
    n = name or f"pipe_{a.name}_{b.name}"
    pm = mat_emit(f"pipe_{n}", PAL["packet"], strength=0.0, base=PAL["cream"])
    p0, p1 = a.port, b.port
    mid = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2, max(p0[2], p1[2]) + lift)
    q0 = (p0[0], p0[1], p0[2] + 0.35)
    q1 = (p1[0], p1[1], p1[2] + 0.35)
    cu = pipe(n, [p0, q0, mid, q1, p1], 0.05, pm)
    return Link(a.name, b.name, cu, pm)


def curve_points(curve: bpy.types.Object, per_seg: int = 32) -> list[tuple[float, float, float]]:
    """World-space polyline of a Bezier curve object, evenly re-sampled by arc length (256 points)."""
    from mathutils import Vector
    from mathutils.geometry import interpolate_bezier

    sp = curve.data.splines[0]
    bp = sp.bezier_points
    pts: list[Vector] = []
    for a, b in pairwise(bp):
        seg = interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, per_seg)
        pts.extend(seg if not pts else seg[1:])
    mw = curve.matrix_world
    pts = [mw @ p for p in pts]
    cum = [0.0]
    for a, b in pairwise(pts):
        cum.append(cum[-1] + (b - a).length)
    total = cum[-1]
    out = []
    j = 0
    for k in range(256):
        t = total * k / 255
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = max(cum[j + 1] - cum[j], 1e-9)
        f = (t - cum[j]) / seg
        q = pts[j].lerp(pts[j + 1], min(max(f, 0.0), 1.0))
        out.append((q.x, q.y, q.z))
    return out


def packets(
    link: bpy.types.Object,
    n: int,
    f0: int,
    f1: int,
    color: RGBA,
    size: float = 0.085,
    name: str = "pk",
    travel: int = 60,
    seed: int = 0,
    step: int = 2,
    mat: bpy.types.Material | None = None,
) -> list[bpy.types.Object]:
    """``n`` glowing orbs flowing along a pipe (one trip = ``travel`` frames) from f0 to f1.

    Positions are baked as keyframes every ``step`` frames, so the result is deterministic and needs
    no constraint tricks; an orb is hidden (scale 0) while it sits inside a port between trips.
    """
    rnd = random.Random(seed)
    m = mat or mat_emit(f"{name}_mat", color, strength=2.2)
    poly = curve_points(link)
    orbs = []
    for i in range(n):
        o = sphere(f"{name}{i}", size, (0, 0, 0), m, segs=16)
        off = i / n + rnd.uniform(-0.03, 0.03)
        for f in range(f0, f1 + 1, step):
            u = ease_trip(((f - f0) / travel + off) % 1.0)
            idx = u * 255
            a = int(idx)
            b = min(a + 1, 255)
            t = idx - a
            pa, pb = poly[a], poly[b]
            o.location = tuple(pa[k] + (pb[k] - pa[k]) * t for k in range(3))
            o.keyframe_insert("location", frame=f)
            s = 1.0 if 0.03 < u < 0.97 else 0.0
            o.scale = (s, s, s)
            o.keyframe_insert("scale", frame=f)
        for fc in _fcurves_of(o):
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR" if fc.data_path == "location" else "CONSTANT"
        orbs.append(o)
    return orbs


def _fcurves_of(o: bpy.types.Object):
    from vt_lib import _fcurves

    return _fcurves(o.animation_data.action)
