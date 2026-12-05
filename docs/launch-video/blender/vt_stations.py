"""Stations of the ten engines, the laptop and the logo, all procedural.

Only things Veyltrace really does are shown: the verifier runs the same fixed trials on every
candidate (so a proposal cannot argue for a favourite), the verdict is one of the four real labels,
the receipt is hashed and a replay must reproduce the same hash.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import bpy
from vt_lib import (
    PAL,
    RGBA,
    Vec3,
    cyl,
    empty,
    mat_emit,
    mat_metal,
    mat_plastic,
    parent,
    rbox,
    sphere,
    text,
    torus,
)

# ------------------------------------------------------------------------------ candidates (pawns)


@dataclass
class Pawn:
    """A candidate root cause: a tiny copy of its building, so the audience knows which service."""

    name: str
    root: bpy.types.Object
    tag: bpy.types.Object | None = None


def pawn(name: str, loc: Vec3, style: str = "cube", scale: float = 0.32) -> Pawn:
    """A candidate: a miniature of its service's lab block on a dark base."""
    from vt_assets import lab_block

    s = lab_block(f"pawn_{name}", (0, 0, 0), (1.3, 1.3, 1.2), style, seed=7)
    root = empty(f"pawnroot_{name}", loc)
    s.root.parent = root
    root.scale = (scale, scale, scale)
    base = cyl(
        f"pawnbase_{name}", 0.95, 0.12, (0, 0, -0.06), mat_plastic("pawn_base", PAL["ink"], 0.35, coat=0.6)
    )
    parent(base, root)
    return Pawn(name, root)


def ai_tag(p: Pawn, h: float = 2.6) -> bpy.types.Object:
    """Relentra's proposal marker: a dashed neutral ring hovering over a candidate.

    Dashed and grey like the console's AI badge: a proposal is not evidence. Only the verifier's
    trials turn anything green.
    """
    m = mat_plastic("ai_dash", PAL["ai"], 0.4)
    root = empty(f"aitag_{p.name}", (0, 0, h))
    n = 10
    for k in range(n):
        seg = torus(
            f"aitag_{p.name}_{k}",
            0.55,
            0.05,
            (0, 0, 0),
            m,
            rot=(0, 0, 2 * math.pi * k / n),
            arc=2 * math.pi / n * 0.6,
            major_segs=8,
            minor_segs=10,
        )
        parent(seg, root)
    root.parent = p.root
    p.tag = root
    return root


# ---------------------------------------------------------------------------- Causentra (verifier)


@dataclass
class Gate:
    root: bpy.types.Object
    arches: list[tuple[bpy.types.Object, bpy.types.Material]] = field(default_factory=list)
    door_l: bpy.types.Object | None = None
    door_r: bpy.types.Object | None = None
    seal_mat: bpy.types.Material | None = None
    verdict: bpy.types.Object | None = None
    verdict_mat: bpy.types.Material | None = None


def trial_arch(
    name: str, loc: Vec3, w: float = 1.7, h: float = 0.9, mandatory: bool = False
) -> tuple[bpy.types.Object, bpy.types.Material]:
    """One trial: an arch whose lamp shows pass (green), fail (red) or untestable (grey).

    Mandatory trials (T1-T4 in Causentra) get green caps, so the audience can see why a candidate
    that fails one is turned away.
    """
    root = empty(f"{name}_root", loc)
    stone = mat_plastic("arch_stone", PAL["cream"], 0.55, sss=0.05)
    brass = (
        mat_plastic("arch_cap_mand", PAL["green_dark"], 0.4)
        if mandatory
        else mat_metal("brass", PAL["brass"], 0.3)
    )
    for sx in (-1, 1):
        col = rbox(f"{name}_col{sx}", (0.18, 0.18, h), (sx * w / 2, 0, h / 2), stone, bevel=0.05)
        parent(col, root)
        capb = rbox(f"{name}_cap{sx}", (0.26, 0.26, 0.07), (sx * w / 2, 0, h + 0.02), brass, bevel=0.03)
        parent(capb, root)
    arc = torus(
        f"{name}_arc",
        w / 2,
        0.08,
        (0, 0, h),
        stone,
        rot=(math.radians(90), 0, 0),
        minor_segs=12,
        arc=math.pi,
        major_segs=32,
    )
    parent(arc, root)
    lamp = mat_emit(f"{name}_lamp", PAL["cream_dark"], 0.0)
    bulb = sphere(f"{name}_bulb", 0.13, (0, 0, h + w / 2 + 0.05), lamp)
    parent(bulb, root)
    return root, lamp


def courthouse_gate(loc: Vec3 = (0, 0, 0), n_trials: int = 10, spacing: float = 1.5) -> Gate:
    """Causentra: a corridor of ten trial arches leading to a courthouse gate with the verdict seal."""
    root = empty("gate_root", loc)
    g = Gate(root)
    for i in range(n_trials):
        # arch i sits i steps from the gate; a candidate meets T1 first, so T_k is arch n-k
        a, m = trial_arch(f"trial{i}", (0, -i * spacing - 2.5, 0), mandatory=i >= n_trials - 4)
        a.parent = root
        g.arches.append((a, m))
    stone = mat_plastic("gate_stone", PAL["cream"], 0.5, sss=0.05)
    trim = mat_plastic("gate_trim", PAL["roof_teal"], 0.35, coat=0.4)
    brass = mat_metal("brass", PAL["brass"], 0.3)
    for sx in (-1, 1):
        pil = rbox(f"gate_pillar{sx}", (0.9, 0.9, 4.2), (sx * 2.2, 0, 2.1), stone, bevel=0.15)
        parent(pil, root)
        for k in range(3):
            band = rbox(f"gate_band{sx}{k}", (1.0, 1.0, 0.12), (sx * 2.2, 0, 0.6 + 1.4 * k), trim, bevel=0.04)
            parent(band, root)
        top = sphere(f"gate_finial{sx}", 0.32, (sx * 2.2, 0, 4.55), brass)
        parent(top, root)
    lintel = rbox("gate_lintel", (5.6, 1.0, 0.9), (0, 0, 4.4), stone, bevel=0.2)
    parent(lintel, root)
    roof = rbox("gate_roof", (6.0, 1.3, 0.25), (0, 0, 4.95), trim, bevel=0.1)
    parent(roof, root)
    # verdict seal: a big round medallion above the doors
    g.seal_mat = mat_emit("seal_glow", PAL["green"], 0.0, base=PAL["cream_dark"])
    seal = cyl("gate_seal", 0.62, 0.16, (0, -0.5, 4.4), g.seal_mat, rot=(math.radians(90), 0, 0))
    parent(seal, root)
    ring = torus("gate_seal_ring", 0.66, 0.06, (0, -0.58, 4.4), brass, rot=(math.radians(90), 0, 0))
    parent(ring, root)
    v = text("gate_V", "V", 0.8, (0, -0.6, 4.36), mat=mat_plastic("seal_V", PAL["white"], 0.3), extrude=0.04)
    parent(v, root)
    # doors (hinged at the pillars)
    door = mat_plastic("gate_door", PAL["roof_teal"], 0.35, coat=0.5)
    for sx in (-1, 1):
        hinge = empty(f"gate_hinge{sx}", (sx * 1.75, 0, 0))
        hinge.parent = root
        d = rbox(f"gate_door{sx}", (1.75, 0.2, 3.9), (-sx * 0.875, 0, 1.95), door, bevel=0.08)
        parent(d, hinge)
        for k in range(4):
            stud = sphere(f"gate_stud{sx}{k}", 0.07, (-sx * 0.875, -0.12, 0.8 + 0.8 * k), brass, segs=12)
            parent(stud, hinge)
        if sx < 0:
            g.door_l = hinge
        else:
            g.door_r = hinge
    # the verdict label: one of the four real labels; appears when the gate decides. It is the key
    # word of the film, so the plate spans the pillars' fronts and the letters glow (slight bloom).
    g.verdict_mat = mat_emit("verdict_glow", PAL["green"], 0.0, base=PAL["green"])
    plate = rbox(
        "gate_verdict_plate",
        (4.7, 0.1, 0.95),
        (0, -0.6, 3.22),
        mat_plastic("plate", PAL["white"], 0.4),
        bevel=0.1,
    )
    parent(plate, root)
    g.verdict = text(
        "gate_verdict", "CONFIRMED", 0.66, (0, -0.68, 3.22), mat=g.verdict_mat, extrude=0.03, bevel=0.0
    )
    parent(g.verdict, root)
    floor = rbox(
        "gate_floor",
        (4.0, n_trials * spacing + 5, 0.1),
        (0, -(n_trials * spacing) / 2 - 1.5, -0.05),
        mat_plastic("gate_floor", PAL["cream"], 0.5),
        bevel=0.04,
    )
    parent(floor, root)
    for i in range(n_trials + 2):
        for sx in (-1, 1):
            st = rbox(
                f"gate_edge{i}{sx}",
                (0.18, 1.0, 0.06),
                (sx * 2.0, -i * spacing - 1.6, 0.03),
                mat_plastic("edge", PAL["green_weak"], 0.5),
                bevel=0.02,
            )
            parent(st, root)
    return g


def set_trial(g: Gate, i: int, state: str, frame: int) -> None:
    """Keyframe trial lamp ``i`` to pass / fail / untestable / idle at ``frame``."""
    m = g.arches[i][1]
    b = m.node_tree.nodes["Principled BSDF"]
    col, st = {
        "pass": (PAL["green"], 2.0),
        "fail": (PAL["fault"], 2.0),
        "untestable": (PAL["steel"], 0.0),
        "idle": (PAL["cream_dark"], 0.0),
    }[state]
    b.inputs["Base Color"].default_value = col
    b.inputs["Base Color"].keyframe_insert("default_value", frame=frame)
    b.inputs["Emission Color"].default_value = col
    b.inputs["Emission Strength"].default_value = st
    b.inputs["Emission Color"].keyframe_insert("default_value", frame=frame)
    b.inputs["Emission Strength"].keyframe_insert("default_value", frame=frame)


# --------------------------------------------------------------------------- Causivra (vault, receipt)


@dataclass
class Vault:
    root: bpy.types.Object
    press: bpy.types.Object
    seal: bpy.types.Object
    seal_mat: bpy.types.Material
    ghost: bpy.types.Object
    ghost_mat: bpy.types.Material
    card: bpy.types.Object


def receipt_vault(loc: Vec3 = (0, 0, 0)) -> Vault:
    """Causivra: a round vault door behind a desk where the card is printed and the receipt sealed."""
    root = empty("vault_root", loc)
    brass = mat_metal("brass", PAL["brass"], 0.28)
    steel = mat_metal("vault_steel", PAL["steel"], 0.35)
    wall = rbox(
        "vault_wall", (9, 0.8, 6), (0, 2.2, 3.0), mat_plastic("vault_wall", PAL["cream"], 0.5), bevel=0.2
    )
    parent(wall, root)
    door = cyl(
        "vault_door", 2.2, 0.5, (0, 1.6, 2.7), steel, rot=(math.radians(90), 0, 0), segs=64, bevel=0.08
    )
    parent(door, root)
    for r, w in ((2.25, 0.12), (1.5, 0.07), (0.6, 0.06)):
        t = torus(f"vault_ring{r}", r, w, (0, 1.32, 2.7), brass, rot=(math.radians(90), 0, 0))
        parent(t, root)
    for k in range(6):  # wheel spokes
        a = k * math.pi / 3
        sp = rbox(
            f"vault_spoke{k}",
            (0.1, 0.1, 1.4),
            (math.cos(a) * 0.6, 1.25, 2.7 + math.sin(a) * 0.6),
            brass,
            bevel=0.03,
            rot=(0, -a + math.pi / 2, 0),
        )
        parent(sp, root)
    for k in range(12):  # bolts
        a = k * math.pi / 6
        b = sphere(f"vault_bolt{k}", 0.1, (math.cos(a) * 1.9, 1.32, 2.7 + math.sin(a) * 1.9), brass, segs=12)
        parent(b, root)
    desk = rbox(
        "vault_desk",
        (3.4, 1.6, 1.0),
        (0, -0.6, 0.5),
        mat_plastic("desk", PAL["cream"], 0.4, coat=0.3),
        bevel=0.12,
    )
    parent(desk, root)
    top = rbox(
        "vault_desktop",
        (3.6, 1.8, 0.1),
        (0, -0.6, 1.02),
        mat_plastic("desktop", PAL["green"], 0.4),
        bevel=0.04,
    )
    parent(top, root)
    # the card: a printed sheet with a green verdict band and evidence lines (no readable text)
    card = rbox(
        "card", (1.1, 1.4, 0.02), (0, -0.6, 1.085), mat_plastic("card_paper", PAL["white"], 0.6), bevel=0.01
    )
    parent(card, root)
    band = rbox(
        "card_band",
        (0.95, 0.22, 0.01),
        (0, -0.05, 0.012),
        mat_plastic("card_band", PAL["green"], 0.5),
        bevel=0.004,
    )
    parent(band, card)
    for k in range(5):
        ln = rbox(
            f"card_line{k}",
            (0.8 - 0.12 * (k % 2), 0.045, 0.006),
            (-0.05, -0.3 + 0.12 * k + 0.1, 0.012),
            mat_plastic("ink_line", PAL["ink"], 0.6),
            bevel=0.0,
        )
        parent(ln, card)
    # the press, its seal head, and the replay ghost of the seal
    press = empty("press", (0.25, -0.75, 2.2))
    press.parent = root
    arm = cyl("press_arm", 0.08, 1.4, (0, 0, 0.6), brass)
    parent(arm, press)
    head = cyl("press_head", 0.3, 0.22, (0, 0, -0.1), steel, bevel=0.05)
    parent(head, press)
    seal_mat = mat_emit("seal_green", PAL["green"], 0.0, base=PAL["green"])
    seal = cyl("receipt_seal", 0.24, 0.05, (0.25, -0.75, 1.125), seal_mat, bevel=0.015)
    parent(seal, root)
    seal.scale = (0.0, 0.0, 0.0)
    sv = text(
        "seal_v",
        "V",
        0.26,
        (0, -0.0, 0.03),
        rot=(0, 0, 0),
        mat=mat_plastic("seal_vmark", PAL["white"], 0.4),
        extrude=0.01,
    )
    parent(sv, seal)
    ghost_mat = mat_emit("ghost", PAL["green"], 0.0, base=PAL["green_weak"])
    ghost = torus("replay_ghost", 0.26, 0.025, (0.25, -0.75, 1.6), ghost_mat)
    parent(ghost, root)

    return Vault(root, press, seal, seal_mat, ghost, ghost_mat, card)


# ---------------------------------------------------------------------------- Relentra (the lab)


def detective_lab(loc: Vec3 = (0, 0, 0)) -> dict[str, bpy.types.Object]:
    """Relentra: a cosy lab; a brass lens on an arm studies the candidates and casts violet proposals."""
    root = empty("lab_root", loc)
    wood = mat_plastic("lab_wood", PAL["cream"], 0.4, coat=0.3)
    brass = mat_metal("brass", PAL["brass"], 0.28)
    table = rbox("lab_table", (4.0, 2.0, 0.12), (0, 0, 1.0), wood, bevel=0.05)
    parent(table, root)
    for sx in (-1, 1):
        for sy in (-1, 1):
            leg = cyl(f"lab_leg{sx}{sy}", 0.07, 1.0, (sx * 1.8, sy * 0.85, 0.5), wood)
            parent(leg, root)
    # the lens floats over the slate (Relentra studies the candidates; it touches nothing). It is a
    # magnifier tipped toward the viewer: pale, softly lit violet glass with a highlight streak, in
    # a brass rim, short handle. (Refractive glass went dark on the page, and see-through glass
    # picked up the shadow-catcher floor as grey grain, so the glass is drawn, not simulated.)
    lens_root = empty("lens", (-0.75, -0.2, 2.15))
    lens_root.parent = root
    lens_root.rotation_euler = (math.radians(55), 0, 0)
    rim = torus("lens_rim", 0.32, 0.04, (0, 0, 0), brass)
    parent(rim, lens_root)
    lens_mat = mat_emit("lens_glass_toon", (0.9, 0.88, 1.0, 1.0), 0.35, base=(0.88, 0.86, 1.0, 1.0))
    lens_mat.node_tree.nodes["Principled BSDF"].inputs["Coat Weight"].default_value = 1.0
    glass = cyl("lens_glass", 0.3, 0.02, (0, 0, 0), lens_mat)
    parent(glass, lens_root)
    shine = torus(
        "lens_shine",
        0.2,
        0.018,
        (0, 0, 0.02),
        mat_emit("lens_shine", PAL["white"], 1.2),
        arc=math.radians(70),
    )
    shine.rotation_euler = (0, 0, math.radians(100))
    parent(shine, lens_root)
    collar = cyl("lens_collar", 0.05, 0.1, (0.38, 0.0, 0.0), brass, rot=(0, math.radians(90), 0))
    parent(collar, lens_root)
    handle = cyl(
        "lens_handle",
        0.045,
        0.3,
        (0.57, 0.0, 0.0),
        mat_plastic("lens_grip", PAL["green_dark"], 0.4),
        rot=(0, math.radians(90), 0),
    )
    parent(handle, lens_root)
    # no light beam on the white page: the dashed rings carry the proposal
    # books, a lamp, notes: lived-in props
    for k in range(4):
        bk = rbox(
            f"lab_book{k}",
            (0.18, 0.5, 0.6 - 0.05 * k),
            (-1.6 + 0.2 * k, 0.6, 1.36 - 0.025 * k),
            mat_plastic(
                f"book{k}",
                (PAL["roof_coral"], PAL["roof_mustard"], PAL["roof_teal"], PAL["roof_sky"])[k],
                0.5,
            ),
            bevel=0.03,
        )
        parent(bk, root)

    return {"root": root, "lens": lens_root}


# --------------------------------------------------------------------------- the laptop (desktop app)


def laptop(screen_tex: str | None, loc: Vec3 = (0, 0, 0), yaw: float = 0.0) -> dict[str, object]:
    """A white laptop on the white page; its screen shows the desktop app's verdict (it runs locally)."""
    root = empty("laptop", loc)
    root.rotation_euler = (0, 0, yaw)
    shell = mat_plastic("laptop_shell", PAL["cream"], 0.35, coat=0.3, metallic=0.1)
    keys = mat_plastic("laptop_keys", PAL["cream_dark"], 0.5)
    base = rbox("laptop_base", (3.2, 2.2, 0.12), (0, 0, 0.06), shell, bevel=0.05)
    parent(base, root)
    kb = rbox("laptop_kb", (2.7, 1.0, 0.02), (0, 0.35, 0.125), keys, bevel=0.01)
    parent(kb, root)
    pad = rbox("laptop_pad", (1.0, 0.6, 0.02), (0, -0.62, 0.125), keys, bevel=0.01)
    parent(pad, root)
    hinge = empty("laptop_hinge", (0, 1.08, 0.12))
    hinge.parent = root
    hinge.rotation_euler = (math.radians(-14), 0, 0)
    lid = rbox("laptop_lid", (3.2, 0.08, 2.1), (0, 0.0, 1.05), shell, bevel=0.05)
    parent(lid, hinge)
    bez = rbox(
        "laptop_bezel",
        (3.05, 0.02, 1.95),
        (0, -0.045, 1.05),
        mat_plastic("bezel", PAL["ink"], 0.2, coat=0.6),
        bevel=0.03,
    )
    parent(bez, hinge)
    smat = screen_material("laptop_screen", screen_tex, 1.0)
    scr = screen_plane("laptop_scr", 2.88, 1.8, (0, -0.058, 1.05), smat, vertical=True)
    parent(scr, hinge)
    return {"root": root, "lid": hinge, "screen_mat": smat}


def hexwood() -> RGBA:
    return (0.32, 0.17, 0.09, 1.0)


def screen_material(name: str, image_path: str | None, strength: float) -> bpy.types.Material:
    """Emissive screen from an image (the real app screen); animate ``Emission Strength`` to light it."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.005, 0.005, 0.008, 1)
    # matte, like an anti-glare panel: a glossy coat mirrored the studio key across the verdict
    b.inputs["Roughness"].default_value = 0.45
    b.inputs["Specular IOR Level"].default_value = 0.1
    b.inputs["Emission Strength"].default_value = strength
    if image_path:
        img = bpy.data.images.load(image_path, check_existing=True)
        tx = nt.nodes.new("ShaderNodeTexImage")
        tx.image = img
        tx.interpolation = "Cubic"
        nt.links.new(tx.outputs["Color"], b.inputs["Emission Color"])
    return m


def screen_plane(
    name: str, w: float, h: float, loc: Vec3, mat: bpy.types.Material, vertical: bool = False
) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    if vertical:  # in XZ, facing -Y
        v = [(-w / 2, 0, -h / 2), (w / 2, 0, -h / 2), (w / 2, 0, h / 2), (-w / 2, 0, h / 2)]
    else:  # in XY, facing +Z; image top toward +Y
        v = [(-w / 2, -h / 2, 0), (w / 2, -h / 2, 0), (w / 2, h / 2, 0), (-w / 2, h / 2, 0)]
    me.from_pydata(v, [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new()
    for i, c in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
        uv.data[i].uv = c
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.location = loc
    bpy.context.scene.collection.objects.link(o)
    return o


# ------------------------------------------------------------------------------------- the logo


def logo(loc: Vec3 = (0, 0, 0), size: float = 1.0) -> dict[str, bpy.types.Object]:
    """The app icon in 3D (console/public/favicon.svg: green rounded square, white V of three nodes)."""
    root = empty("logo_root", loc)
    root.scale = (size, size, size)
    s = 1.0 / 16.0  # svg units (32) -> 2 m tile
    tile = rbox(
        "logo_tile",
        (2.0, 2.0, 0.3),
        (0, 0, 0),
        mat_plastic("logo_green", PAL["green"], 0.3, coat=0.8),
        bevel=0.5,
        segs=8,
        rot=(math.radians(90), 0, 0),
    )
    parent(tile, root)
    white = mat_plastic("logo_white", PAL["white"], 0.25, coat=0.5)

    def p(x: float, y: float) -> tuple[float, float, float]:
        return ((x - 16) * s, -0.17, (16 - y) * s)

    from vt_lib import pipe as tube

    v = tube("logo_V", [p(8.5, 9.5), p(16, 22.5), p(23.5, 9.5)], 1.3 * s, white, smooth_handles=False)
    v.parent = root
    bar = tube(
        "logo_bar", [p(12.2, 16), p(19.8, 16)], 0.8 * s, mat_plastic("logo_bar", (0.75, 0.93, 0.8, 1), 0.3)
    )
    bar.parent = root
    nodes = {}
    for nm, (x, y, r) in {"l": (8.5, 9.5, 2.3), "r": (23.5, 9.5, 2.3), "b": (16, 22.5, 3.4)}.items():
        n = sphere(f"logo_node_{nm}", r * s, p(x, y), white)
        parent(n, root)
        nodes[nm] = n
    dot = sphere(
        "logo_node_core",
        1.4 * s,
        (p(16, 22.5)[0], -0.3, p(16, 22.5)[2]),
        mat_plastic("logo_green", PAL["green"]),
    )
    parent(dot, root)
    return {"root": root, "tile": tile, "V": v, "bar": bar, **nodes}


# ------------------------------------------------------------------ Observe lane (montage stations)


def radar_dish(loc: Vec3 = (0, 0, 0), yaw: float = 0.0) -> dict[str, bpy.types.Object]:
    """Anomara: a radar dish that sweeps the city's signals and pings when one breaks its baseline."""
    root = empty("radar_root", loc)
    stone = mat_plastic("radar_base", PAL["cream"], 0.5)
    trim = mat_plastic("radar_trim", PAL["green"], 0.4, coat=0.3)
    base = cyl("radar_base", 0.9, 0.9, (0, 0, 0.45), stone, bevel=0.1)
    parent(base, root)
    band = torus("radar_band", 0.92, 0.06, (0, 0, 0.8), trim)
    parent(band, root)
    turret = empty("radar_turret", (0, 0, 1.0))
    turret.parent = root
    turret.rotation_euler = (0, 0, yaw)
    neck = cyl("radar_neck", 0.18, 0.6, (0, 0, 0.3), mat_metal("brass", PAL["brass"]))
    parent(neck, turret)
    tilt = empty("radar_tilt", (0, 0, 0.7))
    tilt.parent = turret
    tilt.rotation_euler = (math.radians(40), 0, 0)
    from vt_lib import bowl

    dish = bowl(
        "radar_dish",
        1.1,
        0.42,
        (0, 0, 0),
        mat_plastic("radar_dish", PAL["cream"], 0.35, coat=0.5),
        thickness=0.07,
    )
    parent(dish, tilt)
    rim = torus("radar_rim", 1.1, 0.05, (0, 0, 0.42), trim)
    parent(rim, tilt)
    feed = cyl("radar_feed", 0.03, 0.9, (0, 0, 0.45), mat_metal("brass", PAL["brass"]))
    parent(feed, tilt)
    tip = sphere("radar_tip", 0.1, (0, 0, 0.92), mat_emit("radar_tip", PAL["fault"], 1.5))
    parent(tip, tilt)
    ping = torus("radar_ping", 1.3, 0.03, (0, 0, 1.2), mat_emit("radar_ping_mat", PAL["fault"], 1.5))
    parent(ping, tilt)
    return {"root": root, "turret": turret, "tilt": tilt, "ping": ping}


def signal_tower(name: str, loc: Vec3, h: float = 2.4, bars: int = 6, lit: int = 6) -> bpy.types.Object:
    """Signalyth: a slim tower whose stacked rings light up as metrics, logs and traces arrive."""
    root = empty(f"{name}_root", loc)
    mast = cyl(f"{name}_mast", 0.08, h, (0, 0, h / 2), mat_plastic("tower_mast", PAL["cream"], 0.45))
    parent(mast, root)
    off = mat_plastic("tower_off", PAL["cream_dark"], 0.4)
    for k in range(bars):
        r = 0.36 - 0.035 * k
        # one material per ring level (shared by the towers), so a shot can light them bottom-up
        on = mat_emit(f"tower_on{k}", PAL["packet"], 1.6)
        ring = torus(f"{name}_ring{k}", r, 0.035, (0, 0, 0.5 + k * (h - 0.6) / bars), on if k < lit else off)
        parent(ring, root)
    top = sphere(f"{name}_top", 0.12, (0, 0, h + 0.1), mat_emit("tower_top", PAL["green"], 1.6))
    parent(top, root)
    return root


# ---------------------------------------------------------------------------------- labels


LANES = {"Observe": "Observe", "Reason": "Reason", "Explain": "Explain"}

# The 4:5 cut shows a narrower slice of each frame, so its plaques are built bigger to keep the
# legibility rule (cap height >= 3% of frame height). vt_shots.build sets it per render.
PLAQUE_BOOST = 1.0


def face_yaw(loc: Vec3, toward: Vec3) -> float:
    """Yaw (radians) that turns a sign whose front is -Y at ``loc`` to face the point ``toward``."""
    return math.atan2(toward[0] - loc[0], -(toward[1] - loc[1]))


def plaque(
    engine: str, lane: str, loc: Vec3, yaw: float = 0.0, scale: float = 1.0, face: Vec3 | None = None
) -> bpy.types.Object:
    """A station sign: the engine's name, and under it its lane, on a small white board.

    Pass ``face`` (usually the camera's position at the moment the sign must be read) to turn the
    sign square to the lens; legibility rule: within 25 degrees, cap height >= 3% of frame height.
    """
    root = empty(f"plaque_{engine}", loc)
    root.rotation_euler = (0, 0, face_yaw(loc, face) if face is not None else yaw)
    scale *= PLAQUE_BOOST
    root.scale = (scale, scale, scale)
    w = 0.16 * len(engine) + 0.5
    board = rbox(
        f"plaque_{engine}_board",
        (w, 0.12, 0.62),
        (0, 0, 0.55),
        mat_plastic("plaque", PAL["white"], 0.4, coat=0.3),
        bevel=0.06,
    )
    parent(board, root)
    for sx in (-1, 1):
        leg = cyl(
            f"plaque_{engine}_leg{sx}",
            0.03,
            0.3,
            (sx * (w / 2 - 0.15), 0, 0.12),
            mat_plastic("plaque_leg", PAL["cream_dark"], 0.4),
        )
        parent(leg, root)
    bar = rbox(
        f"plaque_{engine}_bar",
        (0.08, 0.02, 0.4),
        (-w / 2 + 0.16, -0.065, 0.55),
        mat_plastic("plaque_bar", PAL["green"], 0.4),
        bevel=0.01,
    )
    parent(bar, root)
    t = text(
        f"plaque_{engine}_name",
        engine,
        0.27,
        (-w / 2 + 0.3, -0.07, 0.62),
        mat=mat_plastic("plaque_ink", PAL["ink"], 0.5),
        extrude=0.008,
        bevel=0.0,
        align="LEFT",
    )
    parent(t, root)
    ln = text(
        f"plaque_{engine}_lane",
        lane,
        0.15,
        (-w / 2 + 0.3, -0.07, 0.4),
        mat=mat_plastic("plaque_lane", PAL["green_dark"], 0.5),
        extrude=0.006,
        bevel=0.0,
        align="LEFT",
    )
    parent(ln, root)
    return root


def lane_letters(
    lane: str, loc: Vec3, yaw: float = 0.0, size: float = 1.6, face: Vec3 | None = None, lean: float = 0.0
) -> bpy.types.Object:
    """Big standing letters naming a district (Observe, Reason, Explain): flat, matte and crisp.

    Thin extrusion and no bevel, so the letter faces stay clean at a distance; ``lean`` tips them
    back toward a high camera so they read square-on.
    """
    y = face_yaw(loc, face) if face is not None else yaw
    t = text(
        f"lane_{lane}",
        lane,
        size,
        loc,
        rot=(math.radians(90) - lean, 0, y),
        mat=mat_plastic("lane_letters", PAL["green"], 0.6),
        extrude=0.04,
        bevel=0.0,
    )
    t.location.z = loc[2] + size * 0.36
    return t


# ------------------------------------------------------------------------ remaining stations


def intake_dock(loc: Vec3 = (0, 0, 0)) -> dict[str, object]:
    """Infralume: an intake dock; a conveyor carries crates of telemetry in through a wide bay."""
    root = empty("dock_root", loc)
    white = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35)
    trim = mat_plastic("block_trim", PAL["cream_dark"], 0.45)
    hall = rbox("dock_hall", (3.0, 2.0, 1.6), (0, 0.8, 0.8), white, bevel=0.25)
    parent(hall, root)
    bay = rbox(
        "dock_bay", (1.4, 0.2, 0.9), (0, -0.22, 0.55), mat_plastic("dock_bay", PAL["ink"], 0.6), bevel=0.12
    )
    parent(bay, root)
    belt = rbox(
        "dock_belt", (0.9, 3.2, 0.12), (0, -1.6, 0.35), mat_plastic("belt", PAL["roof_plum"], 0.5), bevel=0.05
    )
    parent(belt, root)
    for sx in (-1, 1):
        rail = rbox(f"dock_rail{sx}", (0.08, 3.2, 0.3), (sx * 0.5, -1.6, 0.2), trim, bevel=0.03)
        parent(rail, root)
    crates = []
    for k in range(4):
        c = rbox(f"crate{k}", (0.42, 0.42, 0.36), (0, -2.9 + 0.8 * k, 0.6), white, bevel=0.06)
        st = rbox(
            f"crate{k}_stripe",
            (0.44, 0.44, 0.07),
            (0, 0, 0.0),
            mat_plastic("crate_stripe", PAL["green"], 0.4),
            bevel=0.02,
        )
        parent(st, c)
        c.parent = root
        crates.append(c)
    sign = mat_emit("dock_sign", PAL["green"], 1.4)
    arrow = rbox("dock_light", (1.2, 0.06, 0.1), (0, -0.25, 1.15), sign, bevel=0.04)
    parent(arrow, root)
    return {"root": root, "crates": crates}


def clock_tower(loc: Vec3 = (0, 0, 0)) -> dict[str, object]:
    """Causync: a clock tower that aligns every signal on one timeline and flags each change."""
    root = empty("clock_root", loc)
    white = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35)
    tower = rbox("clock_tower", (1.2, 1.2, 3.6), (0, 0, 1.8), white, bevel=0.2)
    parent(tower, root)
    cap = rbox(
        "clock_cap", (1.4, 1.4, 0.2), (0, 0, 3.7), mat_plastic("clock_cap", PAL["green"], 0.4), bevel=0.08
    )
    parent(cap, root)
    face = cyl(
        "clock_face",
        0.48,
        0.06,
        (0, -0.62, 2.8),
        mat_plastic("clock_face", PAL["white"], 0.3),
        rot=(math.radians(90), 0, 0),
    )
    parent(face, root)
    rim = torus(
        "clock_rim",
        0.5,
        0.04,
        (0, -0.64, 2.8),
        mat_plastic("clock_rim", PAL["green_dark"], 0.4),
        rot=(math.radians(90), 0, 0),
    )
    parent(rim, root)
    ink = mat_plastic("clock_ink", PAL["ink"], 0.4)
    for k in range(12):
        a = k * math.pi / 6
        tk = rbox(
            f"clock_tick{k}",
            (0.03, 0.02, 0.08 if k % 3 else 0.13),
            (math.sin(a) * 0.38, -0.66, 2.8 + math.cos(a) * 0.38),
            ink,
            bevel=0.0,
            rot=(0, a, 0),
        )
        parent(tk, root)
    hands = []
    for nm, ln, wd in (("hour", 0.22, 0.05), ("minute", 0.34, 0.035)):
        piv = empty(f"clock_{nm}", (0, -0.68, 2.8))
        piv.parent = root
        hd = rbox(
            f"clock_{nm}_hand",
            (wd, 0.02, ln),
            (0, 0, ln / 2),
            mat_plastic("clock_hand", PAL["green"], 0.4),
            bevel=0.01,
        )
        parent(hd, piv)
        hands.append(piv)
    # the change flag: a deploy marker raised on the timeline
    pole = cyl("change_pole", 0.025, 1.2, (0.9, -0.4, 0.6), mat_plastic("pole", PAL["cream_dark"], 0.4))
    parent(pole, root)
    flag = rbox(
        "change_flag",
        (0.5, 0.03, 0.32),
        (1.15, -0.4, 1.02),
        mat_plastic("flag", PAL["amber"], 0.5),
        bevel=0.02,
    )
    parent(flag, root)
    return {"root": root, "hour": hands[0], "minute": hands[1], "flag": flag}


def bridge_graph(loc: Vec3 = (0, 0, 0)) -> dict[str, object]:
    """Causalith: islands of services joined by bridges (the dependency graph); one path lights green."""
    from vt_lib import pipe as tube

    root = empty("graph_root", loc)
    white = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35)
    nodes = {
        "a": (0, -1.6),
        "b": (-1.6, 0.0),
        "c": (0, 0.2),
        "d": (1.6, 0.0),
        "e": (-0.9, 1.8),
        "f": (1.0, 1.9),
    }
    for k, (x, y) in nodes.items():
        n = cyl(f"graph_node{k}", 0.42, 0.5, (x, y, 0.25), white, bevel=0.08)
        parent(n, root)
    on = mat_emit("bridge_on", PAL["green"], 0.0, base=PAL["green"])
    off = mat_plastic("bridge_off", PAL["cream_dark"], 0.45)
    edges = [
        ("a", "b", False),
        ("a", "c", True),
        ("a", "d", False),
        ("c", "e", False),
        ("c", "f", True),
        ("d", "c", False),
    ]
    for a, b, lit in edges:
        (x0, y0), (x1, y1) = nodes[a], nodes[b]
        br = tube(
            f"bridge_{a}{b}",
            [(x0, y0, 0.5), ((x0 + x1) / 2, (y0 + y1) / 2, 0.95), (x1, y1, 0.5)],
            0.06,
            on if lit else off,
        )
        br.parent = root
    return {"root": root}


def loom(loc: Vec3 = (0, 0, 0)) -> dict[str, object]:
    """FaultLoom: a loom weaving the threads of evidence into cloth, one atom per crossing."""
    root = empty("loom_root", loc)
    white = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35)
    for sx in (-1, 1):
        post = rbox(f"loom_post{sx}", (0.3, 0.5, 2.6), (sx * 1.6, 0, 1.3), white, bevel=0.1)
        parent(post, root)
    for z in (0.5, 2.5):
        beam = rbox(f"loom_beam{z}", (3.5, 0.32, 0.26), (0, 0, z), white, bevel=0.1)
        parent(beam, root)
    warp = mat_plastic("warp", PAL["cream_dark"], 0.5)
    for k in range(17):
        th = cyl(f"warp{k}", 0.014, 1.9, (-1.36 + k * 0.17, 0, 1.5), warp, bevel=0.0, segs=8)
        parent(th, root)
    weft_on = mat_plastic("weft", PAL["green"], 0.45, sheen=0.4)
    cloth = []
    for j in range(7):
        wf = rbox(f"weft{j}", (2.9, 0.05, 0.09), (0, -0.02 * (j % 2), 0.75 + j * 0.13), weft_on, bevel=0.02)
        parent(wf, root)
        cloth.append(wf)
    shuttle = rbox(
        "shuttle",
        (0.5, 0.18, 0.14),
        (0.6, -0.1, 1.68),
        mat_plastic("shuttle", PAL["green_dark"], 0.35),
        bevel=0.06,
    )
    parent(shuttle, root)
    return {"root": root, "cloth": cloth, "shuttle": shuttle}


def ranking_podium(loc: Vec3 = (0, 0, 0)) -> dict[str, object]:
    """Causatrix: the rankers' podium; candidates line up by fused score into the slate."""
    root = empty("podium_root", loc)
    white = mat_plastic("block_white", PAL["cream"], 0.38, coat=0.35)
    steps = {}
    for rank, (x, h) in {1: (0, 0.9), 2: (-1.1, 0.6), 3: (1.1, 0.4)}.items():
        st = rbox(f"podium{rank}", (1.0, 1.0, h), (x, 0, h / 2), white, bevel=0.1)
        parent(st, root)
        band = rbox(
            f"podium{rank}_band",
            (1.02, 1.02, 0.08),
            (x, 0, h - 0.12),
            mat_plastic("podium_band", PAL["green"], 0.4),
            bevel=0.02,
        )
        parent(band, root)
        steps[rank] = (x, h)
    ring = torus("arena_ring", 2.6, 0.12, (0, 0.3, 0.12), mat_plastic("block_trim", PAL["cream_dark"], 0.45))
    parent(ring, root)
    return {"root": root, "steps": steps}


def screen_dissolve(
    name: str, img_a: str, img_b: str, strength: float = 1.0
) -> tuple[bpy.types.Material, object]:
    """Emissive screen that dissolves from image A to image B; key the returned socket 0 -> 1."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.005, 0.005, 0.008, 1)
    # matte, like an anti-glare panel: a glossy coat mirrored the studio key across the verdict
    b.inputs["Roughness"].default_value = 0.45
    b.inputs["Specular IOR Level"].default_value = 0.1
    b.inputs["Emission Strength"].default_value = strength
    ta = nt.nodes.new("ShaderNodeTexImage")
    ta.image = bpy.data.images.load(img_a, check_existing=True)
    tb = nt.nodes.new("ShaderNodeTexImage")
    tb.image = bpy.data.images.load(img_b, check_existing=True)
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    nt.links.new(ta.outputs["Color"], mix.inputs["A"])
    nt.links.new(tb.outputs["Color"], mix.inputs["B"])
    nt.links.new(mix.outputs["Result"], b.inputs["Emission Color"])
    return m, mix.inputs["Factor"]
