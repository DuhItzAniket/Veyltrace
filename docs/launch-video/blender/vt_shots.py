"""Shot builders. Each ``shot_xx`` builds its set, the guide's performance and the camera move.

Frame numbers are local to the shot (each shot starts at frame 1); the edit assembles them.
"""

from __future__ import annotations

import math
import os

import bpy
import vt_campus
import vt_city
import vt_lib
import vt_stations
from vt_assets import lantern_bot
from vt_lib import (
    PAL,
    area_light,
    camera,
    empty,
    key,
    reset_scene,
    setup_compositor,
    setup_render,
)


def _base(res: tuple[int, int], samples: int, pct: int, frames: int) -> bpy.types.Scene:
    scene = reset_scene()
    setup_render(scene, res=res, samples=samples, pct=pct)
    vt_lib.world_white(scene, light=0.32)
    vt_lib.shadow_floor()
    setup_compositor(scene)
    scene.frame_start, scene.frame_end = 1, frames
    return scene


def shot_s01(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S1 (0:00-0:05, 120 f). The city at night, calm; the guide dozes on a lamp post."""
    scene = _base(res, samples, pct, 120)
    vt_city.build_city(1, 140)
    vt_city.night_lights()
    bot = lantern_bot("Bot", (-1.7, -3.2, 1.115), scale=1.0)
    bot.root.rotation_euler = (0, 0, math.radians(-20))
    bot.eyes(1, 0.12, (0.0, -0.6))
    bot.body.rotation_euler = (math.radians(10), math.radians(-6), 0)
    key(bot.body, "rotation_euler", 1)
    focus = empty("focus", (-1.7, -3.2, 1.45))
    # crane down from the whole campus to the dozing guide
    tgt = empty("aim", (0.0, 1.0, 0.8))
    cam = camera("Cam", (1.5, -17.0, 7.5), (0.0, 1.0, 0.8), lens=35, fstop=4.0, focus=focus)
    con = cam.constraints.new("TRACK_TO")
    con.target = tgt
    con.track_axis = "TRACK_NEGATIVE_Z"
    con.up_axis = "UP_Y"
    key(cam, "location", 1)
    key(tgt, "location", 1)
    key(cam.data, "lens", 1)
    cam.location = (-2.9, -6.2, 1.75)
    tgt.location = (-1.45, -3.0, 1.38)
    cam.data.lens = 45
    key(cam, "location", 110)
    key(tgt, "location", 110)
    key(cam.data, "lens", 110)
    cam.data.dof.aperture_fstop = 2.2
    return scene


TEX = os.environ.get("VT_TEX", "C:/Users/Luikz/veyltrace-logs/video/textures")


def shot_s02(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S2 (0:05-0:09, 96 f). The fault: the root's windows flicker coral, the ripple reaches the entry."""
    scene = _base(res, samples, pct, 96)
    city = vt_city.build_city(1, 120)
    vt_city.night_lights()
    vt_city.fault(city, "payment", ["payment", "checkout", "frontend"], frame=12, ripple_frames=14)
    bot = lantern_bot("Bot", (-1.7, -3.2, 1.115))
    bot.root.rotation_euler = (0, 0, math.radians(-30))
    bot.eyes(1, 0.12)
    bot.eyes(52, 0.12)
    bot.eyes(56, 1.25, (0.4, 0.5))  # eyes snap open, a little too wide: surprise
    bot.eyes(62, 1.0, (0.4, 0.5))
    focus = empty("focus", (2.0, 3.5, 1.5))
    cam = camera("Cam", (6.5, -6.0, 4.6), (1.2, 2.8, 1.6), lens=30, fstop=5.6, focus=focus)
    key(cam, "location", 1)
    cam.location = (6.0, -5.4, 4.3)
    key(cam, "location", 96)
    return scene


def _station_lights() -> None:
    area_light("key", (-7, -9, 9), (0, -4, 1), 1100, (1.0, 0.86, 0.7, 1), size=7)
    area_light("rim", (6, 6, 7), (0, -4, 1), 900, (0.65, 0.6, 1.0, 1), size=6)
    area_light("fill", (8, -10, 2), (0, -4, 1), 250, (0.6, 0.75, 1.0, 1), size=10)


def shot_s08(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S8 (0:34-0:41, 168 f). Causentra: every candidate walks the same ten trials; one passes all."""
    scene = _base(res, samples, pct, 168)
    _station_lights()
    g = vt_stations.courthouse_gate((0, 0, 0))
    sp = 1.5
    vt_stations.plaque("Causentra", "Reason", (3.4, -4.8, 0), yaw=math.radians(-35), scale=1.4)
    pay = vt_stations.pawn("payment", (0, -1.6, 0.06), "dome", scale=0.55)
    chk = vt_stations.pawn("checkout", (0, -2.5 - 6 * sp - 0.75, 0.06), "cube", scale=0.55)
    fe = vt_stations.pawn("frontend", (0, -2.5 - 1 * sp - 0.75, 0.06), "cube", scale=0.55)
    del fe
    vt_stations.ai_tag(pay)
    vt_stations.ai_tag(chk)
    states = {i: "pass" for i in range(10)}
    states[7] = "untestable"
    for i, st in states.items():
        vt_stations.set_trial(g, i, st, 1)
    vt_stations.set_trial(g, 6, "fail", 1)  # where checkout stopped
    vt_stations.set_trial(g, 1, "fail", 1)  # where frontend stopped
    g.door_l.rotation_euler = (0, 0, math.radians(70))  # doors swing inward, away from the camera
    g.door_r.rotation_euler = (0, 0, math.radians(-70))
    vt_lib.set_emission(g.verdict_mat, 0.6, 1)
    vt_lib.set_emission(g.seal_mat, 1.2, 1)
    bot = lantern_bot("Bot", (2.4, -5.6, 1.1), scale=1.3)
    bot.root.rotation_euler = (0, 0, math.radians(150))
    bot.eyes(1, 1.0, (-0.4, 0.4))
    focus = empty("focus", (0, -4.0, 0.8))
    cam = camera("Cam", (8.5, -15.0, 4.6), (-0.3, -4.6, 1.3), lens=34, fstop=5.0, focus=focus)
    key(cam, "location", 1)
    cam.location = (7.8, -13.8, 4.2)
    key(cam, "location", 168)
    return scene


def shot_s09(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S9 (0:41-0:46, 120 f). Causivra: card printed, receipt sealed, the replay lands on the seal."""
    scene = _base(res, samples, pct, 120)
    _station_lights()
    v = vt_stations.receipt_vault((0, 0, 0))
    vt_stations.plaque("Causivra", "Explain", (-0.25, -1.45, 1.07), yaw=math.radians(-20), scale=0.42)
    v.press.location.z = -0.7  # pressed down (relative to its parent offset)
    v.seal.scale = (1, 1, 1)
    vt_lib.set_emission(v.seal_mat, 0.6, 1)
    v.ghost.location.z = 1.32
    vt_lib.set_emission(v.ghost_mat, 0.8, 1)
    bot = lantern_bot("Bot", (-1.35, -1.25, 1.1), scale=1.0)
    bot.root.rotation_euler = (0, 0, math.radians(-60))
    bot.body.rotation_euler = (math.radians(14), 0, 0)
    bot.eyes(1, 1.0, (0.5, -0.4))
    focus = empty("focus", (0.25, -0.75, 1.15))
    camera("Cam", (-1.6, -4.4, 2.3), (0.05, -0.6, 1.35), lens=42, fstop=2.8, focus=focus)
    return scene


def shot_s10(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S10 (0:46-0:51, 120 f). Pull back: the investigation ran here, on a laptop, in the desktop app."""
    scene = _base(res, samples, pct, 120)
    _station_lights()
    lp = vt_stations.laptop(os.path.join(TEX, "laptop_console.png"), (0, 0, 0))
    del lp
    bot = lantern_bot("Bot", (1.85, -0.55, 0.12), scale=0.9)
    bot.root.rotation_euler = (0, 0, math.radians(150))
    bot.body.rotation_euler = (math.radians(-8), 0, 0)
    bot.eyes(1, 0.9, (-0.2, 0.7))
    focus = empty("focus", (0.4, 0.9, 1.0))
    cam = camera("Cam", (2.6, -5.2, 2.0), (0.1, 0.6, 1.0), lens=40, fstop=4.0, focus=focus)
    key(cam, "location", 1)
    cam.location = (3.0, -6.4, 2.3)
    key(cam, "location", 120)
    return scene


def shot_s11(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S11 (0:51-0:56, 120 f). Only the mark: the logo, the wordmark and one short line."""
    scene = reset_scene()
    setup_render(scene, res=res, samples=samples, pct=pct, motion_blur=False)
    vt_lib.world_white(scene, light=0.6)
    setup_compositor(scene)
    scene.frame_start, scene.frame_end = 1, 120
    vt_stations.logo((-2.15, 0, 0.35), size=0.85)
    word = vt_lib.text(
        "wordmark",
        "Veyltrace",
        1.35,
        (-1.05, 0, 0.32),
        mat=vt_lib.mat_plastic("word", PAL["ink"], 0.35, coat=0.4),
        extrude=0.06,
        bevel=0.01,
        align="LEFT",
        font_file="Inter.woff2",
    )
    del word
    vt_lib.text(
        "tagline",
        LINE,
        0.36,
        (0.0, 0, -1.35),
        mat=vt_lib.mat_plastic("tagline_mat", PAL["green_dark"], 0.5),
        extrude=0.0,
        bevel=0.0,
    )
    area_light("key", (-4, -6, 5), (0, 0, 0), 500, (1.0, 0.98, 0.95, 1), size=6)
    area_light("rim", (4, 4, 3), (0, 0, 0), 300, (0.95, 1.0, 0.97, 1), size=5)
    camera("Cam", (0, -11, 0.0), (0, 0, -0.1), lens=50, fstop=0)
    return scene


def shot_s04(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S4 (0:12-0:20, montage beat). Observe: signal towers light up, the radar pings the broken signal."""
    scene = _base(res, samples, pct, 48)
    _station_lights()
    vt_stations.radar_dish((0.6, -3.0, 0), yaw=math.radians(-20))
    for i, (x, y, lit) in enumerate([(-3.2, -2.0, 6), (-2.2, 0.2, 4), (2.9, -0.4, 5), (3.8, -3.6, 6)]):
        vt_stations.signal_tower(f"tower{i}", (x, y, 0), h=2.2 + 0.4 * (i % 2), lit=lit)
    vt_stations.plaque("Anomara", "Observe", (2.4, -4.6, 0), yaw=math.radians(-15))
    vt_stations.plaque("Signalyth", "Observe", (-3.0, -3.6, 0), yaw=math.radians(10), scale=0.8)
    bot = lantern_bot("Bot", (-2.0, -6.0, 1.1), scale=1.2)
    bot.root.rotation_euler = (0, 0, math.radians(30))
    bot.eyes(1, 1.0, (0.3, 0.5))
    focus = empty("focus", (0.4, -3.0, 1.6))
    camera("Cam", (-3.8, -10.5, 2.3), (0.3, -2.4, 1.6), lens=32, fstop=4.0, focus=focus)
    return scene


def shot_s07(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S7 (0:29-0:34, 120 f). Relentra: the AI investigator studies the slate and proposes (violet)."""
    scene = _base(res, samples, pct, 120)
    _station_lights()
    lab = vt_stations.detective_lab((0, 0, 0))
    del lab
    pawns = [
        vt_stations.pawn(n, (x, -0.2, 1.12), st, scale=0.24)
        for n, x, st in (("payment", -0.75, "dome"), ("checkout", 0.0, "cube"), ("frontend", 0.75, "cube"))
    ]
    vt_stations.plaque("Relentra", "Explain", (1.25, -0.75, 1.06), yaw=math.radians(-10), scale=0.5)
    vt_stations.ai_tag(pawns[0], h=2.3)
    vt_stations.ai_tag(pawns[1], h=2.3)
    bot = lantern_bot("Bot", (-2.3, -0.9, 1.25), scale=1.0)
    bot.root.rotation_euler = (0, 0, math.radians(-55))
    bot.body.rotation_euler = (0, math.radians(-12), 0)  # head tilt: curious
    bot.eyes(1, 1.0, (0.6, -0.2))
    focus = empty("focus", (0.0, -0.2, 1.35))
    camera("Cam", (-0.9, -4.6, 2.3), (0.1, -0.1, 1.45), lens=40, fstop=2.8, focus=focus)
    return scene


def shot_s03(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S3 (0:09-0:13, 96 f). The guide rises: the whole Veyltrace campus, three districts, ten stations."""
    scene = _base(res, samples, pct, 96)
    _station_lights()
    vt_campus.build_campus(1, 120)
    bot = lantern_bot("Bot", (-19.0, -4.0, 2.2), scale=1.6)
    bot.root.rotation_euler = (0, 0, math.radians(-150))
    bot.eyes(1, 1.0, (0.3, 0.3))
    cam = camera("Cam", (-0.5, -31.0, 17.5), (-0.5, 0.0, 0.0), lens=27, fstop=0)
    key(cam, "location", 1)
    cam.location = (0.0, -28.0, 15.5)
    key(cam, "location", 96)
    return scene


def shot_s05(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S5 montage beat: Infralume's dock takes in the telemetry crates (one of five Observe beats)."""
    scene = _base(res, samples, pct, 48)
    _station_lights()
    vt_campus.build_campus(1, 60)
    x, y = vt_campus.station_pos("Infralume")
    focus = empty("focus", (x, y - 3.8, 0.6))
    camera("Cam", (x + 2.2, y - 8.6, 2.6), (x - 0.4, y - 1.6, 0.8), lens=32, fstop=4.0, focus=focus)
    return scene


def shot_s06(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """S6 (0:20-0:29). Reason: FaultLoom weaves the evidence; Causatrix ranks the candidates."""
    scene = _base(res, samples, pct, 120)
    _station_lights()
    stn = vt_campus.build_campus(1, 140)
    x, y = vt_campus.station_pos("Causatrix")
    steps = stn["Causatrix"]["steps"]
    for rank, (name, style) in {
        1: ("payment", "dome"),
        2: ("checkout", "cube"),
        3: ("frontend", "cube"),
    }.items():
        sx, h = steps[rank]
        vt_stations.pawn(name, (x + sx, y, h + 0.06), style, scale=0.32)
    bot = lantern_bot("Bot", (x - 2.4, y - 2.4, 1.6), scale=1.2)
    bot.root.rotation_euler = (0, 0, math.radians(-120))
    bot.eyes(1, 1.0, (0.4, 0.4))
    fx, fy = vt_campus.station_pos("FaultLoom")
    focus = empty("focus", ((fx + x) / 2, (fy + y) / 2 - 1.0, 1.0))
    camera(
        "Cam",
        (fx - 3.0, fy - 9.0, 4.6),
        ((fx + x) / 2 + 0.3, (fy + y) / 2, 1.0),
        lens=30,
        fstop=6.0,
        focus=focus,
    )
    return scene


# The one line under the wordmark. From README.md ("an engine whose answers you can check").
# U+2011 (non-breaking hyphen): Inter's plain hyphen rendered with odd spacing in Blender's text.
LINE = "Root" + chr(0x2011) + "cause analysis you can check."


SHOTS = {
    "s01": shot_s01,
    "s02": shot_s02,
    "s03": shot_s03,
    "s04": shot_s04,
    "s05": shot_s05,
    "s06": shot_s06,
    "s07": shot_s07,
    "s08": shot_s08,
    "s09": shot_s09,
    "s10": shot_s10,
    "s11": shot_s11,
}


def build(
    name: str, res: tuple[int, int] = (1920, 1080), samples: int = 128, pct: int = 100
) -> bpy.types.Scene:
    return SHOTS[name](res, samples, pct)
