"""Shared helpers for the Veyltrace launch video: scene reset, render setup, materials, primitives.

Everything is built from code so the film is reproducible from this folder alone; no .blend file is
committed. Runs inside Blender 5.3 (``bpy``), not in the uv workspace.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterable, Sequence

import bmesh
import bpy
from mathutils import Vector

Vec3 = tuple[float, float, float]
RGBA = tuple[float, float, float, float]

BLENDER_FONTS = os.path.join(os.path.dirname(bpy.app.binary_path), "5.3", "datafiles", "fonts")


# --------------------------------------------------------------------------------------- colour


def hex_lin(h: str, a: float = 1.0) -> RGBA:
    """sRGB hex to linear RGBA (Blender colour inputs are scene-linear)."""
    h = h.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i : i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (out[0], out[1], out[2], a)


# The film's palette is the console's own light theme (console/src/styles.css): white surfaces, brand
# green #00ae42 / strong #00873a / weak #e5f6eb, neutral #56605c, text #141918, and --bad #c0262d
# for a failure. Keys keep their historic names so every builder reads one table.
PAL = {
    "bg": (1.0, 1.0, 1.0, 1.0),
    "night": hex_lin("#ffffff"),
    "sky_top": hex_lin("#ffffff"),
    "sky_low": hex_lin("#ffffff"),
    "ground": hex_lin("#edf1ef"),  # --surface-2
    "ground_hi": hex_lin("#f6f8f7"),
    "cream": hex_lin("#f0efea"),  # warm block white, under the page's #fff so forms and highlights read
    "cream_dark": hex_lin("#dfe4e1"),  # --border
    "roof_teal": hex_lin("#00873a"),  # --brand-strong
    "roof_coral": hex_lin("#dfe4e1"),
    "roof_mustard": hex_lin("#00ae42"),
    "roof_plum": hex_lin("#56605c"),  # --neutral
    "roof_sky": hex_lin("#e5f6eb"),  # --brand-weak
    "window": hex_lin("#00ae42"),  # lab panels glow brand green (kept below clipping so it stays on-brand)
    "green": hex_lin("#00ae42"),
    "green_dark": hex_lin("#00873a"),
    "green_weak": hex_lin("#e5f6eb"),
    "green_hi": hex_lin("#2cd36b"),
    "fault": hex_lin("#c0262d"),  # --bad
    "amber": hex_lin("#f0a020"),  # the alert (console --warn family, brightened to read as a light)
    "ai": hex_lin("#56605c"),  # proposals are drawn dashed and neutral, like the console's AI badge
    "brass": hex_lin("#cdd5d1"),  # light satin metal instead of brass
    "steel": hex_lin("#8d9792"),
    "ink": hex_lin("#141918"),  # --text
    "white": hex_lin("#ffffff"),
    "packet": hex_lin("#00ae42"),
    "lantern": hex_lin("#00ae42"),
}


# ---------------------------------------------------------------------------------------- scene


def reset_scene() -> bpy.types.Scene:
    """Empty file; every build starts from nothing so runs are repeatable."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def setup_render(
    scene: bpy.types.Scene,
    res: tuple[int, int] = (1920, 1080),
    samples: int = 128,
    pct: int = 100,
    fps: int = 24,
    motion_blur: bool = True,
    engine: str = "CYCLES",
) -> None:
    """Cycles on the RTX GPU with OptiX, AgX tone mapping, denoised, budgeted light paths."""
    r = scene.render
    r.engine = engine
    r.resolution_x, r.resolution_y = res
    r.resolution_percentage = pct
    r.fps = fps
    r.use_motion_blur = motion_blur
    r.motion_blur_shutter = 0.45
    r.film_transparent = False
    if engine == "CYCLES":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "OPTIX"
        prefs.refresh_devices()
        for d in prefs.devices:
            d.use = d.type == "OPTIX"
        c = scene.cycles
        c.device = "GPU"
        c.samples = samples
        c.use_adaptive_sampling = True
        c.adaptive_threshold = 0.02
        c.use_denoising = True
        try:
            c.denoiser = "OPTIX"
        except TypeError:
            c.denoiser = "OPENIMAGEDENOISE"
        c.max_bounces = 8
        c.diffuse_bounces = 3
        c.glossy_bounces = 3
        c.transmission_bounces = 6
        c.transparent_max_bounces = 8
        c.volume_bounces = 0
        c.caustics_reflective = False
        c.caustics_refractive = False
        c.sample_clamp_indirect = 6.0
        c.blur_glossy = 1.0
        c.use_auto_tile = True
        c.tile_size = 1024
    vs = scene.view_settings
    # Standard keeps the page exactly white (AgX would grey it). Exposure sits a little under 0 so
    # white objects keep soft gradation; world_white lifts the page by the same amount, so the page
    # itself still renders #ffffff (manager review, 5 Dec: "soft gradation, not flat white").
    vs.view_transform = "Standard"
    vs.look = "None"
    vs.exposure = float(os.environ.get("VT_EXPOSURE", "-0.25"))
    r.image_settings.file_format = "PNG"
    r.image_settings.color_depth = "8"


def setup_compositor(
    scene: bpy.types.Scene,
    bloom: float = 0.25,
    threshold: float = 1.3,
    fog: RGBA | None = None,
    fog_start: float = 8.0,
    fog_depth: float = 40.0,
    fog_amount: float = 0.45,
) -> None:
    """Soft bloom on bright emitters (windows, packets, the verdict glow) and a gentle vignette."""
    g = bpy.data.node_groups.new("VT_Comp", "CompositorNodeTree")
    scene.compositing_node_group = g
    g.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = g.nodes.new("CompositorNodeRLayers")
    glare = g.nodes.new("CompositorNodeGlare")
    glare.inputs["Type"].default_value = "Bloom"
    glare.inputs["Threshold"].default_value = threshold
    glare.inputs["Strength"].default_value = bloom
    glare.inputs["Size"].default_value = 0.6
    glare.inputs["Quality"].default_value = "High"
    # Vignette: an ellipse mask, blurred, multiplied in at low strength.
    mask = g.nodes.new("CompositorNodeEllipseMask")
    mask.inputs["Size"].default_value = (0.92, 0.78)
    blur = g.nodes.new("CompositorNodeBlur")
    blur.inputs["Size"].default_value = (220, 220)
    mix = g.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 0.0  # no vignette on the white page
    out = g.nodes.new("NodeGroupOutput")
    src = rl.outputs["Image"]
    if fog is not None:
        # depth haze from the mist pass: far things fade toward the sky colour (cheap atmosphere)
        scene.view_layers[0].use_pass_mist = True
        if scene.world is not None:
            scene.world.mist_settings.start = fog_start
            scene.world.mist_settings.depth = fog_depth
            scene.world.mist_settings.falloff = "QUADRATIC"
        lk = g.links.new
        fmix = g.nodes.new("ShaderNodeMix")
        fmix.data_type = "RGBA"
        fmul = g.nodes.new("ShaderNodeMath")
        fmul.operation = "MULTIPLY"
        fmul.inputs[1].default_value = fog_amount
        lk(rl.outputs["Mist"], fmul.inputs[0])
        lk(fmul.outputs["Value"], fmix.inputs["Factor"])
        lk(rl.outputs["Image"], fmix.inputs["A"])
        fmix.inputs["B"].default_value = fog
        src = fmix.outputs["Result"]
    lk = g.links.new
    lk(src, glare.inputs["Image"])
    lk(mask.outputs["Mask"], blur.inputs["Image"])
    lk(glare.outputs["Image"], mix.inputs["A"])
    lk(blur.outputs["Image"], mix.inputs["B"])
    lk(mix.outputs["Result"], out.inputs["Image"])


def world_white(scene: bpy.types.Scene, light: float = 0.12, tint: RGBA = (0.9, 0.95, 1.0, 1.0)) -> None:
    """Pure white page for the camera (exactly #ffffff with the Standard view), dimmer for lighting
    so white objects keep their form; contact shadows come from a shadow-catcher floor."""
    w = bpy.data.worlds.new("VT_World")
    scene.world = w
    nt = w.node_tree
    nt.nodes.clear()
    lp = nt.nodes.new("ShaderNodeLightPath")
    cam_bg = nt.nodes.new("ShaderNodeBackground")
    # VT_BGKEY=1 paints the page magenta so exposure_check.py can measure the objects alone.
    cam_bg.inputs["Color"].default_value = (1, 0, 1, 1) if os.environ.get("VT_BGKEY") else (1, 1, 1, 1)
    # compensate the view exposure so the page lands on exactly 1.0 (#ffffff)
    cam_bg.inputs["Strength"].default_value = 2.0 ** (-scene.view_settings.exposure)
    lit_bg = nt.nodes.new("ShaderNodeBackground")
    lit_bg.inputs["Color"].default_value = tint
    lit_bg.inputs["Strength"].default_value = light
    mix = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    nt.links.new(lit_bg.outputs["Background"], mix.inputs[1])
    nt.links.new(cam_bg.outputs["Background"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])


def studio_lights(center: Vec3 = (0, 0, 0), r: float = 10.0, key_e: float = 1.0) -> None:
    """Warm key, cool fill, bright rim: the white world stays warm and every form reads.

    Energies scale with r^2 so the same look holds for a desk-sized set and the whole campus.
    """
    cx, cy, cz = center
    k = (r / 10.0) ** 2 * key_e * float(os.environ.get("VT_LIGHT", "0.62"))
    area_light(
        "key",
        (cx - 0.75 * r, cy - 0.95 * r, cz + 1.05 * r),
        center,
        2400 * k,
        (1.0, 0.88, 0.74, 1),
        size=0.7 * r,
    )
    area_light(
        "fill", (cx + 1.0 * r, cy - 0.7 * r, cz + 0.35 * r), center, 520 * k, (0.74, 0.84, 1.0, 1), size=r
    )
    area_light(
        "rim",
        (cx + 0.35 * r, cy + 1.05 * r, cz + 0.8 * r),
        center,
        1900 * k,
        (1.0, 0.96, 0.9, 1),
        size=0.5 * r,
    )


def shadow_floor(size: float = 200.0, z: float = 0.0) -> bpy.types.Object:
    """Infinite white floor: a shadow catcher, so the page stays pure white except soft shadows."""
    me = bpy.data.meshes.new("floor")
    h = size / 2
    me.from_pydata([(-h, -h, z), (h, -h, z), (h, h, z), (-h, h, z)], [], [(0, 1, 2, 3)])
    o = bpy.data.objects.new("floor", me)
    o.is_shadow_catcher = True
    return _link(o)


def world_night(
    scene: bpy.types.Scene, top: RGBA | None = None, low: RGBA | None = None, strength: float = 1.0
) -> None:
    """A vertical gradient sky with sparse stars; dim, so practical lights carry the image."""
    w = bpy.data.worlds.new("VT_World")
    scene.world = w
    nt = w.node_tree
    nt.nodes.clear()
    tex = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = low or PAL["sky_low"]
    ramp.color_ramp.elements[1].position = 0.55
    ramp.color_ramp.elements[1].color = top or PAL["sky_top"]
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "F1"
    vor.inputs["Scale"].default_value = 260.0
    star_ramp = nt.nodes.new("ShaderNodeValToRGB")
    star_ramp.color_ramp.elements[0].position = 0.0
    star_ramp.color_ramp.elements[0].color = (1, 1, 1, 1)
    star_ramp.color_ramp.elements[1].position = 0.035
    star_ramp.color_ramp.elements[1].color = (0, 0, 0, 1)
    add = nt.nodes.new("ShaderNodeMix")
    add.data_type = "RGBA"
    add.blend_type = "ADD"
    add.inputs["Factor"].default_value = 1.6
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = strength
    lp = nt.nodes.new("ShaderNodeLightPath")
    mixs = nt.nodes.new("ShaderNodeMixShader")
    bg_dim = nt.nodes.new("ShaderNodeBackground")
    bg_dim.inputs["Color"].default_value = top or PAL["sky_top"]
    bg_dim.inputs["Strength"].default_value = strength * 0.6
    out = nt.nodes.new("ShaderNodeOutputWorld")
    lk = nt.links.new
    lk(tex.outputs["Generated"], sep.inputs["Vector"])
    lk(sep.outputs["Z"], ramp.inputs["Fac"])
    lk(tex.outputs["Generated"], vor.inputs["Vector"])
    lk(vor.outputs["Distance"], star_ramp.inputs["Fac"])
    lk(ramp.outputs["Color"], add.inputs["A"])
    lk(star_ramp.outputs["Color"], add.inputs["B"])
    lk(add.outputs["Result"], bg.inputs["Color"])
    # Camera rays see the stars; lighting rays see a flat dim colour (no star noise in shading).
    lk(lp.outputs["Is Camera Ray"], mixs.inputs["Fac"])
    lk(bg_dim.outputs["Background"], mixs.inputs[1])
    lk(bg.outputs["Background"], mixs.inputs[2])
    lk(mixs.outputs["Shader"], out.inputs["Surface"])


# ------------------------------------------------------------------------------------ materials

_MATS: dict[str, bpy.types.Material] = {}


def _bsdf(m: bpy.types.Material) -> bpy.types.ShaderNode:
    return m.node_tree.nodes["Principled BSDF"]


def mat_plastic(
    name: str,
    color: RGBA,
    rough: float = 0.42,
    sss: float = 0.0,
    coat: float = 0.0,
    sheen: float = 0.0,
    metallic: float = 0.0,
) -> bpy.types.Material:
    """Soft toy plastic / painted clay: the main surface of the film."""
    if name in _MATS:
        return _MATS[name]
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = color
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    b.inputs["Subsurface Weight"].default_value = sss
    b.inputs["Subsurface Radius"].default_value = (0.25, 0.12, 0.08)
    b.inputs["Subsurface Scale"].default_value = 0.05
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Coat Roughness"].default_value = 0.08
    b.inputs["Sheen Weight"].default_value = sheen
    m.diffuse_color = color
    _MATS[name] = m
    return m


def mat_emit(name: str, color: RGBA, strength: float = 6.0, base: RGBA | None = None) -> bpy.types.Material:
    """Glowing surface; animate ``Emission Strength`` on the returned material to pulse it."""
    if name in _MATS:
        return _MATS[name]
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = base or color
    b.inputs["Emission Color"].default_value = color
    b.inputs["Emission Strength"].default_value = strength
    b.inputs["Roughness"].default_value = 0.3
    m.diffuse_color = color
    _MATS[name] = m
    return m


def mat_glow(name: str, color: RGBA, strength: float = 1.5) -> bpy.types.Material:
    """Additive light: emission over transparency, for beams and holograms (no surface, only glow)."""
    if name in _MATS:
        return _MATS[name]
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    nt.nodes.clear()
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = color
    em.inputs["Strength"].default_value = strength
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    add = nt.nodes.new("ShaderNodeAddShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs["Emission"], add.inputs[0])
    nt.links.new(tr.outputs["BSDF"], add.inputs[1])
    nt.links.new(add.outputs["Shader"], out.inputs["Surface"])
    m.diffuse_color = color
    _MATS[name] = m
    return m


def bowl(
    name: str,
    r: float,
    depth: float,
    loc: Vec3 = (0, 0, 0),
    mat: bpy.types.Material | None = None,
    thickness: float = 0.06,
    coll: bpy.types.Collection | None = None,
    segs: int = 48,
    rings: int = 12,
) -> bpy.types.Object:
    """A paraboloid dish opening toward +Z (radar dishes, the lens cup), with real thickness."""
    me = bpy.data.meshes.new(name)
    verts = [(0.0, 0.0, 0.0)]
    faces = []
    for i in range(1, rings + 1):
        rr = r * i / rings
        z = depth * (rr / r) ** 2
        for j in range(segs):
            a = 2 * math.pi * j / segs
            verts.append((rr * math.cos(a), rr * math.sin(a), z))
    for j in range(segs):
        faces.append((0, 1 + j, 1 + (j + 1) % segs))
    for i in range(rings - 1):
        b0, b1 = 1 + i * segs, 1 + (i + 1) * segs
        for j in range(segs):
            faces.append((b0 + j, b1 + j, b1 + (j + 1) % segs, b0 + (j + 1) % segs))
    me.from_pydata(verts, [], faces)
    for p in me.polygons:
        p.use_smooth = True
    if mat is not None:
        me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.location = loc
    sol = o.modifiers.new("solidify", "SOLIDIFY")
    sol.thickness = thickness
    sub = o.modifiers.new("subsurf", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    return _link(o, coll)


def mat_glass(name: str, tint: RGBA = (0.9, 0.97, 1.0, 1.0), rough: float = 0.02) -> bpy.types.Material:
    if name in _MATS:
        return _MATS[name]
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = tint
    b.inputs["Transmission Weight"].default_value = 1.0
    b.inputs["Roughness"].default_value = rough
    b.inputs["IOR"].default_value = 1.45
    _MATS[name] = m
    return m


def mat_metal(name: str, color: RGBA, rough: float = 0.3) -> bpy.types.Material:
    return mat_plastic(name, color, rough=rough, metallic=1.0)


def set_emission(m: bpy.types.Material, strength: float, frame: int | None = None) -> None:
    """Set (and optionally keyframe) a material's emission strength."""
    inp = _bsdf(m).inputs["Emission Strength"]
    inp.default_value = strength
    if frame is not None:
        inp.keyframe_insert("default_value", frame=frame)


def set_emission_color(m: bpy.types.Material, color: RGBA, frame: int | None = None) -> None:
    inp = _bsdf(m).inputs["Emission Color"]
    inp.default_value = color
    if frame is not None:
        inp.keyframe_insert("default_value", frame=frame)


# ----------------------------------------------------------------------------------- primitives


def _link(obj: bpy.types.Object, coll: bpy.types.Collection | None = None) -> bpy.types.Object:
    (coll or bpy.context.scene.collection).objects.link(obj)
    return obj


def collection(name: str, parent: bpy.types.Collection | None = None) -> bpy.types.Collection:
    c = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(c)
    return c


def _mesh_obj(
    name: str, bm: bmesh.types.BMesh, mat: bpy.types.Material | None, smooth: bool
) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
    if mat is not None:
        me.materials.append(mat)
    return bpy.data.objects.new(name, me)


def empty(name: str, loc: Vec3 = (0, 0, 0), coll: bpy.types.Collection | None = None) -> bpy.types.Object:
    e = bpy.data.objects.new(name, None)
    e.location = loc
    e.empty_display_size = 0.3
    return _link(e, coll)


def rbox(
    name: str,
    size: Vec3,
    loc: Vec3 = (0, 0, 0),
    mat: bpy.types.Material | None = None,
    bevel: float = 0.08,
    segs: int = 4,
    coll: bpy.types.Collection | None = None,
    rot: Vec3 = (0, 0, 0),
) -> bpy.types.Object:
    """Rounded box. ``size`` is full extent; the bevel keeps the toy-like softness everywhere."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
    o = _mesh_obj(name, bm, mat, smooth=True)
    o.location = loc
    o.rotation_euler = rot
    if bevel > 0:
        b = o.modifiers.new("bevel", "BEVEL")
        b.width = min(bevel, min(size) * 0.49)
        b.segments = segs
        b.limit_method = "NONE"
        b.harden_normals = True
    return _link(o, coll)


def sphere(
    name: str,
    r: float,
    loc: Vec3 = (0, 0, 0),
    mat: bpy.types.Material | None = None,
    scale: Vec3 = (1, 1, 1),
    coll: bpy.types.Collection | None = None,
    segs: int = 32,
) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=segs // 2, radius=r)
    o = _mesh_obj(name, bm, mat, smooth=True)
    o.location = loc
    o.scale = scale
    return _link(o, coll)


def cyl(
    name: str,
    r: float,
    h: float,
    loc: Vec3 = (0, 0, 0),
    mat: bpy.types.Material | None = None,
    bevel: float = 0.03,
    segs: int = 40,
    coll: bpy.types.Collection | None = None,
    rot: Vec3 = (0, 0, 0),
    r2: float | None = None,
) -> bpy.types.Object:
    """Cylinder (or cone frustum with ``r2``), base at z=-h/2, bevelled rims."""
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r, radius2=r if r2 is None else r2, depth=h
    )
    o = _mesh_obj(name, bm, mat, smooth=True)
    o.location = loc
    o.rotation_euler = rot
    if bevel > 0:
        b = o.modifiers.new("bevel", "BEVEL")
        b.width = bevel
        b.segments = 3
        b.limit_method = "ANGLE"
        b.angle_limit = math.radians(40)
        b.harden_normals = True
    return _link(o, coll)


def torus(
    name: str,
    R: float,
    r: float,
    loc: Vec3 = (0, 0, 0),
    mat: bpy.types.Material | None = None,
    rot: Vec3 = (0, 0, 0),
    coll: bpy.types.Collection | None = None,
    major_segs: int = 64,
    minor_segs: int = 16,
    arc: float = 2 * math.pi,
) -> bpy.types.Object:
    """Torus in its local XY plane; ``arc`` < 2*pi makes an open arc (from +X counter-clockwise)."""
    me = bpy.data.meshes.new(name)
    verts, faces = [], []
    closed = arc >= 2 * math.pi - 1e-6
    rings = major_segs if closed else major_segs + 1
    for i in range(rings):
        a = arc * i / major_segs
        for j in range(minor_segs):
            b = 2 * math.pi * j / minor_segs
            x = (R + r * math.cos(b)) * math.cos(a)
            y = (R + r * math.cos(b)) * math.sin(a)
            z = r * math.sin(b)
            verts.append((x, y, z))
    for i in range(major_segs):
        for j in range(minor_segs):
            a = i * minor_segs + j
            b = ((i + 1) % rings) * minor_segs + j
            c = ((i + 1) % rings) * minor_segs + (j + 1) % minor_segs
            d = i * minor_segs + (j + 1) % minor_segs
            faces.append((a, b, c, d))
    me.from_pydata(verts, [], faces)
    for p in me.polygons:
        p.use_smooth = True
    if mat is not None:
        me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.location = loc
    o.rotation_euler = rot
    return _link(o, coll)


def pipe(
    name: str,
    pts: Sequence[Vec3],
    radius: float,
    mat: bpy.types.Material | None = None,
    coll: bpy.types.Collection | None = None,
    smooth_handles: bool = True,
    resolution: int = 24,
) -> bpy.types.Object:
    """A tube along a Bezier through ``pts``; its curve is also the path packets follow."""
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.resolution_u = resolution
    cu.bevel_depth = radius
    cu.bevel_resolution = 6
    cu.use_fill_caps = True
    sp = cu.splines.new("BEZIER")
    sp.bezier_points.add(len(pts) - 1)
    for bp, p in zip(sp.bezier_points, pts, strict=True):
        bp.co = p
        t = "AUTO" if smooth_handles else "VECTOR"
        bp.handle_left_type = t
        bp.handle_right_type = t
    if mat is not None:
        cu.materials.append(mat)
    o = bpy.data.objects.new(name, cu)
    return _link(o, coll)


def text(
    name: str,
    body: str,
    size: float = 1.0,
    loc: Vec3 = (0, 0, 0),
    rot: Vec3 = (math.pi / 2, 0, 0),
    mat: bpy.types.Material | None = None,
    extrude: float = 0.02,
    bevel: float = 0.005,
    align: str = "CENTER",
    coll: bpy.types.Collection | None = None,
    font_file: str = "Inter.woff2",
) -> bpy.types.Object:
    """3D text in Inter (OFL-1.1, bundled with Blender; the console's own UI font)."""
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = body
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = bevel
    cu.align_x = align
    cu.align_y = "CENTER"
    fp = os.path.join(BLENDER_FONTS, font_file)
    if os.path.exists(fp):
        cu.font = bpy.data.fonts.load(fp, check_existing=True)
    if mat is not None:
        cu.materials.append(mat)
    o = bpy.data.objects.new(name, cu)
    o.location = loc
    o.rotation_euler = rot
    return _link(o, coll)


def parent(child: bpy.types.Object, par: bpy.types.Object) -> bpy.types.Object:
    """Parent keeping the child's current local transform as an offset from the parent."""
    child.parent = par
    return child


# ------------------------------------------------------------------------------- lights, camera


def area_light(
    name: str,
    loc: Vec3,
    target: Vec3,
    energy: float,
    color: RGBA = (1, 1, 1, 1),
    size: float = 3.0,
    coll: bpy.types.Collection | None = None,
    spread: float = 180.0,
) -> bpy.types.Object:
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = energy
    ld.color = color[:3]
    ld.size = size
    ld.spread = math.radians(spread)
    o = bpy.data.objects.new(name, ld)
    o.location = loc
    look_at(o, target)
    return _link(o, coll)


def point_light(
    name: str,
    loc: Vec3,
    energy: float,
    color: RGBA = (1, 1, 1, 1),
    radius: float = 0.2,
    coll: bpy.types.Collection | None = None,
) -> bpy.types.Object:
    ld = bpy.data.lights.new(name, "POINT")
    ld.energy = energy
    ld.color = color[:3]
    ld.shadow_soft_size = radius
    o = bpy.data.objects.new(name, ld)
    o.location = loc
    return _link(o, coll)


def look_at(obj: bpy.types.Object, target: Vec3 | Vector) -> None:
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def camera(
    name: str,
    loc: Vec3,
    target: Vec3,
    lens: float = 35.0,
    fstop: float = 2.8,
    focus: bpy.types.Object | None = None,
    coll: bpy.types.Collection | None = None,
) -> bpy.types.Object:
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    cd.sensor_width = 36.0
    cd.clip_start = 0.05
    cd.clip_end = 600.0
    cd.dof.use_dof = fstop > 0
    cd.dof.aperture_fstop = max(fstop, 0.1)
    cd.dof.aperture_blades = 7
    o = bpy.data.objects.new(name, cd)
    o.location = loc
    look_at(o, target)
    _link(o, coll)
    if focus is not None:
        cd.dof.focus_object = focus
    else:
        cd.dof.focus_distance = (Vector(target) - Vector(loc)).length
    bpy.context.scene.camera = o
    return o


# ------------------------------------------------------------------------------------ animation


def key(obj: bpy.types.ID, path: str, frame: int, value: object | None = None, index: int = -1) -> None:
    """Set ``obj.path`` (if a value is given) and keyframe it."""
    if value is not None:
        setattr(obj, path, value)
    obj.keyframe_insert(path, frame=frame, index=index)


def ease_all(obj: bpy.types.ID, interp: str = "BEZIER", easing: str = "AUTO") -> None:
    ad = getattr(obj, "animation_data", None)
    if ad is None or ad.action is None:
        return
    for fc in _fcurves(ad.action):
        for kp in fc.keyframe_points:
            kp.interpolation = interp
            kp.easing = easing


def _fcurves(action: bpy.types.Action) -> Iterable[bpy.types.FCurve]:
    """F-curves of an action in both the legacy and the layered (Blender 4.4+) action APIs."""
    if hasattr(action, "fcurves") and len(getattr(action, "fcurves", [])) > 0:
        yield from action.fcurves
        return
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                yield from bag.fcurves


def ease_io(t: float) -> float:
    """Smoothstep-like ease in/out on 0..1 (cubic)."""
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def ease_trip(u: float) -> float:
    """Travel along a pipe with weight: slow out of a port, fast mid-way, slow into the next."""
    return u - math.sin(2 * math.pi * u) / (2 * math.pi)


def linear_all(obj: bpy.types.ID) -> None:
    ease_all(obj, "LINEAR")


def hover(obj: bpy.types.Object, amp: float = 0.05, period: float = 48.0, phase: float = 0.0) -> None:
    """Gentle idle bob on Z via a noise-free sine F-modifier (driver-free, deterministic)."""
    obj.keyframe_insert("location", index=2, frame=1)
    ad = obj.animation_data
    for fc in _fcurves(ad.action):
        if fc.data_path == "location" and fc.array_index == 2:
            mod = fc.modifiers.new("FNGENERATOR")
            mod.function_type = "SIN"
            mod.amplitude = amp
            mod.phase_multiplier = 2 * math.pi / period
            mod.phase_offset = phase
            mod.use_additive = True


def follow_path(
    obj: bpy.types.Object, path: bpy.types.Object, f0: int, f1: int, t0: float = 0.0, t1: float = 1.0
) -> None:
    """Move ``obj`` along ``path`` from fraction t0 at frame f0 to t1 at f1 (linear)."""
    obj.location = (0, 0, 0)
    con = obj.constraints.new("FOLLOW_PATH")
    con.target = path
    con.use_fixed_location = True
    con.use_curve_follow = False
    con.offset_factor = t0
    con.keyframe_insert("offset_factor", frame=f0)
    con.offset_factor = t1
    con.keyframe_insert("offset_factor", frame=f1)
    for fc in _fcurves(obj.animation_data.action):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
