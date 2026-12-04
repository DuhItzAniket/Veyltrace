"""Shot builders, numbered as in STORYBOARD.md (sh01 ... sh10; sh04a-e are the five Observe beats).

Each builder makes its set, the guide's performance and the camera move. Frame numbers are local to
the shot (every shot starts at frame 1); the edit assembles them. Camera and character keys use
Blender's default Bezier interpolation, so every move eases in and out.
"""

from __future__ import annotations

import math
import os

import bpy
import vt_campus
import vt_city
import vt_lib
import vt_stations
from vt_assets import LanternBot, lantern_bot
from vt_lib import PAL, camera, empty, key, reset_scene, setup_compositor, setup_render

TEX = os.environ.get("VT_TEX", "C:/Users/Luikz/veyltrace-logs/video/textures")
FRAMES_DIR = os.environ.get("VT_FRAMES", "C:/Users/Luikz/veyltrace-logs/video/style-frames")

# The one line under the wordmark. From README.md ("an engine whose answers you can check").
# U+2011 (non-breaking hyphen): Inter's plain hyphen rendered with odd spacing in Blender's text.
LINE = "Root" + chr(0x2011) + "cause analysis you can check."

# Trial results per candidate, T1..T10 (P pass, F fail, U untestable); T1-T4 are mandatory.
# The same strings drive the laptop's placeholder screen (make_textures.py).
TRIALS = {"frontend": "FPPPUFPUPP", "checkout": "FPPPUFPPPP", "payment": "PPPPUFPPPP"}

# 4:5 (LinkedIn) framing per shot: share of the master's width kept, and horizontal shift.
# render.py fits the camera on width with this share; on the white page the extra height is free.
FRAME_45 = {
    "sh03": (1.0, 0.0),
    "sh05": (0.82, 0.0),
    "sh06": (0.92, 0.04),
    "sh07": (0.68, 0.08),
    "sh09": (0.82, 0.0),
    "sh10": (1.0, 0.0),
}
FRAME_45_DEFAULT = (0.74, 0.0)


# Sound cues (frame, name of a make_sfx.py cue), collected while a shot is built; render.py --cues
# writes them out so the mix lands every sound on its frame.
CUES: list[tuple[int, str]] = []


def cue(frame: int, name: str) -> None:
    CUES.append((frame, name))


def _vertical(res: tuple[int, int]) -> bool:
    return res[1] > res[0]


def _base(res: tuple[int, int], samples: int, pct: int, frames: int, mblur: bool = False) -> bpy.types.Scene:
    scene = reset_scene()
    setup_render(scene, res=res, samples=samples, pct=pct, motion_blur=mblur)
    vt_lib.world_white(scene)
    vt_lib.shadow_floor()
    setup_compositor(scene)
    scene.frame_start, scene.frame_end = 1, frames
    return scene


def _rig_camera(
    keys: list[tuple[int, tuple[float, float, float], tuple[float, float, float], float]],
    fstop: float = 4.0,
    focus: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Camera aimed at a moving target; ``keys`` = (frame, position, aim, lens). Bezier = eased."""
    f0, p0, a0, l0 = keys[0]
    aim = empty("aim", a0)
    cam = camera("Cam", p0, a0, lens=l0, fstop=fstop, focus=focus or aim)
    con = cam.constraints.new("TRACK_TO")
    con.target = aim
    con.track_axis = "TRACK_NEGATIVE_Z"
    con.up_axis = "UP_Y"
    for f, p, a, lens in keys:
        cam.location = p
        aim.location = a
        cam.data.lens = lens
        key(cam, "location", f)
        key(aim, "location", f)
        key(cam.data, "lens", f)
    del f0
    return cam


def _hard_cut(obj: bpy.types.Object, frame: int) -> None:
    """Make the keys at ``frame`` hold (constant) so the next key is a clean cut, not a move."""
    for o in (obj, *[c.target for c in getattr(obj, "constraints", []) if getattr(c, "target", None)]):
        for data in (o, getattr(o, "data", None)):
            ad = getattr(data, "animation_data", None)
            if ad is None or ad.action is None:
                continue
            for fc in vt_lib._fcurves(ad.action):
                for kp in fc.keyframe_points:
                    if round(kp.co.x) == frame:
                        kp.interpolation = "CONSTANT"


def _finish(bot: LanternBot, f0: int, f1: int) -> None:
    bot.antenna_follow(f0, f1)


# ------------------------------------------------------------------------------- 1-3: the campus


def sh01(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """1 (0:00-0:05, 120 f). The campus at rest; crane down to the guide dozing on its perch."""
    scene = _base(res, samples, pct, 120)
    vt_city.build_city(1, 130)
    vt_lib.studio_lights((0, 1.0, 0.5), r=13)
    bot = lantern_bot("Bot", (-1.7, -3.2, 1.115))
    bot.at(1, yaw=-20)
    bot.emote(1, "sleep")
    bot.breathe(1, 130, period=56)
    for f in range(1, 130, 56):  # the lantern glows softly with each breath
        bot.lantern_glow(f, PAL["lantern"], 1.4)
        bot.lantern_glow(f + 28, PAL["lantern"], 2.6)
    focus = empty("focus", (-1.7, -3.2, 1.45))
    _rig_camera(
        [
            (1, (1.5, -17.0, 7.5), (0.0, 1.0, 0.8), 35),
            (110, (-2.9, -6.2, 1.75), (-1.45, -3.0, 1.38), 45),
        ],
        fstop=2.8,
        focus=focus,
    )
    _finish(bot, 1, 120)
    return scene


def sh02(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """2 (0:05-0:09, 96 f). The fault rides the pipes to the entry; the beacon fires; the guide wakes."""
    scene = _base(res, samples, pct, 96)
    city = vt_city.build_city(1, 110)
    vt_lib.studio_lights((0, 1.0, 0.5), r=13)
    vt_city.fault(city, "payment", ["payment", "checkout", "frontend"], frame=8, ripple_frames=12)
    cue(8, "sputter")
    for f in (44, 56, 68, 80):  # the beacon's blinks (vt_city.fault: entry pulses every 12 frames)
        cue(f, "alert_ping")
    cue(53, "hop")
    cue(72, "catch")
    bot = lantern_bot("Bot", (-1.7, -3.2, 1.115))
    bot.at(1, yaw=-20)
    bot.emote(1, "sleep")
    bot.breathe(1, 44, period=56)
    bot.lantern_glow(1, PAL["lantern"], 1.8)
    # the beacon starts blinking at about f44; the guide stirs, then snaps awake
    bot.emote(46, "sleep")
    bot.emote(49, "sleep", look=(0.2, -0.3))
    bot.hop(50, height=0.22, dur=14)
    bot.emote(53, "surprise", look=(0.6, 0.5))
    bot.at(50, yaw=-20)
    bot.at(60, yaw=10)  # turns toward the beacon
    bot.emote(64, "surprise", look=(0.5, 0.4))
    bot.blink(70)
    bot.emote(78, "focus", look=(0.5, 0.4))
    bot.lantern_glow(66, PAL["lantern"], 1.8)
    bot.lantern_glow(72, PAL["fault"], 3.0)  # it catches the signal: the lantern carries the fault
    # 2a wide on the fault (f1-47), then a cut to 2b: close on the guide waking (f48-96)
    focus = empty("focus", (0.4, 0.8, 1.0))
    key(focus, "location", 47)
    focus.location = (-1.7, -3.2, 1.45)
    key(focus, "location", 48)
    cam = _rig_camera(
        [
            (1, (-6.2, -8.8, 3.0), (0.9, 1.6, 1.0), 28),
            (47, (-5.9, -8.4, 2.9), (0.8, 1.4, 1.0), 28.5),
            (48, (-2.55, -5.6, 1.55), (-1.2, -2.6, 1.5), 40),
            (96, (-2.4, -5.3, 1.55), (-1.15, -2.5, 1.5), 42),
        ],
        fstop=2.8,
        focus=focus,
    )
    _hard_cut(cam, 47)
    _hard_cut(focus, 47)
    _finish(bot, 1, 96)
    return scene


def sh03(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """3 (0:09-0:13, 96 f). The guide shoots up; the camera rises to reveal Observe, Reason, Explain."""
    scene = _base(res, samples, pct, 96, mblur=True)  # fast move: motion blur on
    vt_lib.studio_lights((0, 0, 0), r=24)
    vt_campus.build_campus(1, 110, letter_size=3.2 if _vertical(res) else 2.3)
    bot = lantern_bot("Bot", (-2.6, -12.5, 0.6), scale=1.6)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    cue(1, "whoosh_up")
    bot.emote(1, "focus", look=(0.0, 0.8))
    bot.squash(1, 0.8)
    for f, loc, s, yaw in (
        (1, (-2.6, -12.5, 0.6), 0.8, -150),
        (8, (-2.7, -12.0, 4.6), 1.3, -150),
        (20, (-4.6, -9.0, 6.6), 1.05, -120),
        (52, (-11.0, -5.0, 5.0), 1.0, -95),
        (96, (-17.0, -3.4, 2.8), 1.0, -90),
    ):
        bot.at(f, loc, yaw)
        bot.squash(f, s)
    bot.emote(40, "curious", look=(-0.4, -0.5))
    _rig_camera(
        [
            (1, (-3.6, -16.0, 1.3), (-2.6, -11.5, 3.4), 24),
            (40, (-2.6, -23.0, 7.5), (-4.0, -6.0, 2.8), 26),
            (96, vt_campus.OVERVIEW_CAM, (-0.5, 0.0, 0.0), 27),
        ],
        fstop=0,
    )
    _finish(bot, 1, 96)
    return scene


# -------------------------------------------------------------------- 4-6: Observe, Reason, Relentra


def _campus_beat(
    res: tuple[int, int],
    samples: int,
    pct: int,
    cam: tuple[float, float, float],
    aim: tuple[float, float, float],
    lens: float = 32,
    frames: int = 40,
) -> bpy.types.Scene:
    scene = _base(res, samples, pct, frames)
    vt_lib.studio_lights(aim, r=9)
    vt_campus.build_campus(1, frames + 20, face=cam, letters=False)
    _rig_camera([(1, cam, aim, lens)], fstop=4.0)
    return scene


def sh04a(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4a. Infralume takes the telemetry crates in."""
    x, y = vt_campus.station_pos("Infralume")
    return _campus_beat(res, samples, pct, (x + 1.6, y - 8.4, 2.4), (x - 0.2, y - 2.2, 0.7))


def sh04c(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4b-c. Signalyth's rings light; Anomara's dish pings the broken signal."""
    xs, ys = vt_campus.station_pos("Signalyth")
    xa, ya = vt_campus.station_pos("Anomara")
    cx, cy = (xs + xa) / 2, (ys + ya) / 2
    return _campus_beat(res, samples, pct, (cx - 0.5, cy - 10.5, 3.0), (cx, cy - 1.0, 1.1), lens=30)


def sh05(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """5 (0:21-0:28). Reason: FaultLoom weaves the evidence; Causatrix ranks the candidates."""
    fx, fy = vt_campus.station_pos("FaultLoom")
    x, y = vt_campus.station_pos("Causatrix")
    cam = (fx - 2.0, fy - 9.5, 4.2)
    aim = ((fx + x) / 2 + 0.3, (fy + y) / 2 - 0.5, 1.0)
    scene = _base(res, samples, pct, 120)
    vt_lib.studio_lights(aim, r=10)
    stn = vt_campus.build_campus(1, 140, face=cam, letters=False)
    steps = stn["Causatrix"]["steps"]
    for rank, (name, style) in {
        1: ("payment", "dome"),
        2: ("checkout", "cube"),
        3: ("frontend", "cube"),
    }.items():
        sx, h = steps[rank]
        vt_stations.pawn(name, (x + sx, y, h + 0.06), style, scale=0.32)
    bot = lantern_bot("Bot", (x - 2.4, y - 2.4, 1.6), scale=1.2)
    bot.at(1, yaw=-120)
    bot.emote(1, "curious")
    _rig_camera([(1, cam, aim, 30)], fstop=6.0)
    return scene


def sh06(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """6 (0:28-0:33). Explain: Relentra's lens studies the slate; dashed rings mark its proposals."""
    scene = _base(res, samples, pct, 120)
    cam = (-0.9, -4.6, 2.3)
    vt_lib.studio_lights((0, 0, 1.2), r=6)
    vt_stations.detective_lab((0, 0, 0))
    pawns = [
        vt_stations.pawn(n, (x, -0.2, 1.12), st, scale=0.24)
        for n, x, st in (("payment", -0.75, "dome"), ("checkout", 0.0, "cube"), ("frontend", 0.75, "cube"))
    ]
    vt_stations.plaque("Relentra", "Explain", (1.25, -0.75, 1.06), scale=0.5, face=cam)
    vt_stations.ai_tag(pawns[0], h=2.3)
    vt_stations.ai_tag(pawns[1], h=2.3)
    bot = lantern_bot("Bot", (-1.9, -1.1, 1.25), scale=1.0)
    bot.at(1, yaw=-55)
    bot.emote(1, "doubt")
    focus = empty("focus", (0.0, -0.2, 1.35))
    _rig_camera([(1, cam, (0.1, -0.1, 1.45), 40)], fstop=2.8, focus=focus)
    return scene


# ------------------------------------------------------------------------------- 7: Causentra


def sh07(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """7 (0:33-0:41, 192 f). Every candidate walks the same ten trial arches; the gate decides.

    Proposed or not, each candidate meets T1 first. An arch's lamp flashes the result as a candidate
    passes under it. Candidates that failed a mandatory trial (T1-T4, green caps) are turned aside;
    payment passed all four, the gate opens and CONFIRMED lights up.
    """
    n_f = 192
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights((0, -8, 1), r=12)
    g = vt_stations.courthouse_gate((0, 0, 0))
    sp = 1.5
    arch_y = [-2.5 - i * sp for i in range(10)]
    for i in range(10):
        vt_stations.set_trial(g, i, "idle", 1)
    cam_end = (7.6, -10.0, 3.4)
    vt_stations.plaque("Causentra", "Reason", (3.3, -3.9, 0), scale=1.3, face=cam_end)
    # the verdict appears only when the gate decides
    g.verdict.scale = (0, 0, 0)
    key(g.verdict, "scale", 1)
    vt_lib.set_emission(g.verdict_mat, 0.0, 1)
    vt_lib.set_emission(g.seal_mat, 0.0, 1)
    for d in (g.door_l, g.door_r):
        key(d, "rotation_euler", 1)

    styles = {"frontend": "cube", "checkout": "cube", "payment": "dome"}
    start = {"frontend": 1, "checkout": 25, "payment": 49}
    queue = {"frontend": -18.4, "checkout": -19.7, "payment": -21.0}
    y_stop, walk = -1.35, 76
    pawns = {}
    for n in TRIALS:
        p = vt_stations.pawn(n, (0, queue[n], 0.06), styles[n], scale=0.5)
        pawns[n] = p
        if n in ("payment", "checkout"):
            vt_stations.ai_tag(p, h=2.4)
        f0 = start[n]
        ya = queue[n]
        key(p.root, "location", 1)
        last_y = ya
        for f in range(f0, f0 + walk + 1, 2):
            t = (f - f0) / walk
            y = ya + (y_stop - ya) * vt_lib.ease_io(t)
            hopz = 0.06 + 0.12 * abs(math.sin(math.pi * (y - ya) / 0.75))  # little hops, ~2 per arch
            p.root.location = (0.0, y, hopz)
            key(p.root, "location", f)
            # lamp flashes when this candidate passes under an arch (T_k is arch index 10 - k)
            for i, ay in enumerate(arch_y):
                if last_y < ay <= y:
                    k = 10 - i
                    st = {"P": "pass", "F": "fail", "U": "untestable"}[TRIALS[n][k - 1]]
                    vt_stations.set_trial(g, i, "idle", max(f - 2, 1))
                    vt_stations.set_trial(g, i, st, f)
                    cue(f, f"trial_{st}")
                    vt_stations.set_trial(g, i, st, f + 8)
                    vt_stations.set_trial(g, i, "idle", f + 14)
            last_y = y
    # the decision: candidates that failed a mandatory trial step aside and dim
    dec = start["payment"] + walk + 6  # 131
    for n, side in (("frontend", -1), ("checkout", 1)):
        p = pawns[n]
        p.root.location = (0.0, y_stop, 0.06)
        key(p.root, "location", dec - 2)
        p.root.location = (side * 1.45, y_stop - 0.4, 0.06)
        key(p.root, "location", dec + 12)
        p.root.rotation_euler = (0, 0, 0)
        key(p.root, "rotation_euler", dec)
        p.root.rotation_euler = (0, side * math.radians(6), side * math.radians(-20))
        key(p.root, "rotation_euler", dec + 12)
        win = bpy.data.materials[f"win_pawn_{n}"]
        b = win.node_tree.nodes["Principled BSDF"]
        for f, col, stv in ((dec, PAL["window"], 1.6), (dec + 10, PAL["cream_dark"], 0.0)):
            b.inputs["Base Color"].default_value = col
            b.inputs["Emission Strength"].default_value = stv
            b.inputs["Base Color"].keyframe_insert("default_value", frame=f)
            b.inputs["Emission Strength"].keyframe_insert("default_value", frame=f)
    # the gate opens (with overshoot), the seal and CONFIRMED light green, payment goes through
    for d, sgn in ((g.door_l, 1), (g.door_r, -1)):
        key(d, "rotation_euler", dec + 4)
        d.rotation_euler = (0, 0, sgn * math.radians(78))
        key(d, "rotation_euler", dec + 22)
        d.rotation_euler = (0, 0, sgn * math.radians(70))
        key(d, "rotation_euler", dec + 30)
    cue(dec + 4, "gate_open")
    cue(dec + 14, "confirm_chord")
    cue(dec + 17, "hop")
    vt_lib.set_emission(g.seal_mat, 0.0, dec + 8)
    vt_lib.set_emission(g.seal_mat, 1.4, dec + 16)
    key(g.verdict, "scale", dec + 10)
    g.verdict.scale = (1.12, 1.12, 1.12)
    key(g.verdict, "scale", dec + 18)
    g.verdict.scale = (1.0, 1.0, 1.0)
    key(g.verdict, "scale", dec + 24)
    vt_lib.set_emission(g.verdict_mat, 0.0, dec + 10)
    vt_lib.set_emission(g.verdict_mat, 1.0, dec + 18)
    pay = pawns["payment"].root
    pay.location = (0.0, y_stop, 0.06)
    key(pay, "location", dec + 20)
    pay.location = (0.0, 1.6, 0.06)
    key(pay, "location", dec + 48)
    # the guide follows the last candidate, then celebrates the verdict
    bot = lantern_bot("Bot", (-2.2, -16.5, 1.3), scale=1.2)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    bot.at(1, (-2.2, -16.5, 1.3), yaw=60)
    bot.emote(1, "focus", look=(0.6, -0.4))
    bot.at(start["payment"], (-2.2, -16.0, 1.3), yaw=60)
    bot.at(start["payment"] + walk, (-2.3, -3.2, 1.4), yaw=40)
    bot.emote(dec - 6, "focus", look=(0.4, 0.2))
    bot.hop(dec + 14, height=0.35, dur=16)
    bot.emote(dec + 16, "happy")
    bot.lantern_glow(dec + 12, PAL["fault"], 3.0)
    bot.lantern_glow(dec + 20, PAL["green"], 3.0)  # verified: the lantern turns brand green
    bot.at(n_f, (-2.2, -3.0, 1.5), yaw=20)
    bot.blink(dec + 44)
    _rig_camera(
        [
            (1, (3.4, -21.5, 1.4), (0.0, -17.0, 0.6), 30),
            (110, (4.6, -10.5, 2.2), (0.0, -5.0, 1.0), 32),
            (n_f, cam_end, (0.6, -1.6, 1.9), 30),
        ],
        fstop=5.6,
    )
    _finish(bot, 1, n_f)
    return scene


# ------------------------------------------------------------------------------- 8: Causivra


def sh08(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """8 (0:41-0:46, 120 f). The card prints, the receipt is sealed; the replay lands on the same seal."""
    scene = _base(res, samples, pct, 120)
    cam = (-1.6, -4.4, 2.3)
    vt_lib.studio_lights((0, -0.6, 1.2), r=6)
    v = vt_stations.receipt_vault((0, 0, 0))
    vt_stations.plaque("Causivra", "Explain", (-0.25, -1.45, 1.07), scale=0.42, face=cam)
    v.press.location.z = -0.7
    v.seal.scale = (1, 1, 1)
    vt_lib.set_emission(v.seal_mat, 0.6, 1)
    v.ghost.location.z = 1.32
    vt_lib.set_emission(v.ghost_mat, 0.8, 1)
    bot = lantern_bot("Bot", (-1.35, -1.25, 1.1), scale=1.0)
    bot.at(1, yaw=-60)
    bot.emote(1, "happy")
    focus = empty("focus", (0.25, -0.75, 1.15))
    _rig_camera([(1, cam, (0.05, -0.6, 1.35), 42)], fstop=2.8, focus=focus)
    return scene


# ------------------------------------------------------------------------------- 9-10: the end


def sh09(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """9 (0:46-0:51, 120 f). The campus becomes the laptop's screen: it all ran here, in the desktop app."""
    n_f = 120
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights((0, 0.6, 0.9), r=6)
    lp = vt_stations.laptop(None, (0, 0, 0))
    campus_img = os.path.join(FRAMES_DIR, "sh03_f0096.png")
    if not os.path.exists(campus_img):
        campus_img = os.path.join(FRAMES_DIR, "s03_f0001.png")
    mat, fac = vt_stations.screen_dissolve(
        "screen_dissolve", campus_img, os.path.join(TEX, "console_placeholder.png"), 0.72
    )
    scr = bpy.data.objects["laptop_scr"]
    scr.data.materials[0] = mat
    fac.default_value = 0.0
    fac.keyframe_insert("default_value", frame=6)
    fac.default_value = 1.0
    fac.keyframe_insert("default_value", frame=28)
    del lp
    # the guide flies in and lands on the laptop's edge: anticipation, landing squash, settle
    bot = lantern_bot("Bot", (5.0, -1.6, 2.2), scale=0.9)
    bot.lantern_glow(1, PAL["green"], 3.0)
    bot.at(1, (5.0, -1.6, 2.2), yaw=120)
    bot.at(40, (5.0, -1.6, 2.2), yaw=120)
    bot.at(58, (2.6, -0.9, 0.9), yaw=140)
    cue(42, "whoosh_soft")
    cue(68, "land")
    bot.at(68, (1.85, -0.55, 0.12), yaw=150)
    bot.squash(40, 1.0)
    bot.squash(50, 1.15)
    bot.squash(66, 1.05)
    bot.squash(68, 0.8)
    bot.squash(72, 1.06)
    bot.squash(77, 1.0)
    bot.emote(40, "focus")
    bot.emote(74, "curious", look=(-0.5, 0.6))
    bot.emote(94, "happy")
    bot.blink(108)
    bot.breathe(80, 130, period=40, amp=0.02)
    _rig_camera(
        [
            (1, (0.0, -0.75, 1.45), (0.0, 1.28, 1.15), 34),
            (22, (0.0, -0.8, 1.45), (0.0, 1.28, 1.15), 34),
            (100, (2.9, -6.4, 2.4), (0.35, 0.55, 0.85), 38),
        ],
        fstop=4.0,
    )
    _finish(bot, 1, n_f)
    return scene


def _fade(mat: bpy.types.Material, f0: int, f1: int) -> None:
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Alpha"].default_value = 0.0
    b.inputs["Alpha"].keyframe_insert("default_value", frame=f0)
    b.inputs["Alpha"].default_value = 1.0
    b.inputs["Alpha"].keyframe_insert("default_value", frame=f1)


def sh10(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """10 (0:51-0:56, 120 f). The lantern's light becomes the V's node; the logo, wordmark and line."""
    scene = reset_scene()
    setup_render(scene, res=res, samples=samples, pct=pct, motion_blur=False)
    vt_lib.world_white(scene, light=0.3)
    setup_compositor(scene)
    scene.frame_start, scene.frame_end = 1, 120
    vert = _vertical(res)
    size = 0.85
    lx, lz = (0.0, 1.5) if vert else (-2.15, 0.35)  # portrait: logo above the wordmark
    lg = vt_stations.logo((lx, 0, lz), size=size)
    node = (lx, -0.17 * size, lz - (22.5 - 16) / 16 * size)
    orb = vt_lib.sphere("orb", 3.4 / 16, (2.6, -1.6, -1.4), vt_lib.mat_emit("orb", PAL["green"], 2.5))
    for f, loc, s in ((1, (2.6, -1.6, -1.4), 0.6), (12, (0.4, -1.0, 0.2), 0.9), (26, node, 1.0)):
        orb.location = loc
        orb.scale = (s * size, s * size, s * size)
        key(orb, "location", f)
        key(orb, "scale", f)
    cue(26, "logo_pop")
    cue(54, "shimmer")
    orb.hide_render = False
    orb.keyframe_insert("hide_render", frame=30)
    orb.hide_render = True
    orb.keyframe_insert("hide_render", frame=31)
    root = lg["root"]
    for f, s, ry in ((1, 0.0, -30), (22, 0.0, -30), (32, 1.08, 4), (38, 1.0, 0)):
        root.scale = (s * size, s * size, s * size)
        root.rotation_euler = (0, math.radians(ry), 0)
        key(root, "scale", f)
        key(root, "rotation_euler", f)
    wm = vt_lib.mat_plastic("word", PAL["ink"], 0.35, coat=0.4)
    if vert:
        word = vt_lib.text("wordmark", "Veyltrace", 1.35, (0.0, 0, -0.55), mat=wm, extrude=0.06, bevel=0.01)
        key(word, "location", 34)
        word.location.z = -0.35
        key(word, "location", 50)
    else:
        word = vt_lib.text(
            "wordmark", "Veyltrace", 1.35, (-0.75, 0, 0.32), mat=wm, extrude=0.06, bevel=0.01, align="LEFT"
        )
        key(word, "location", 34)
        word.location.x = -1.05
        key(word, "location", 50)
    _fade(wm, 34, 48)
    tm = vt_lib.mat_plastic("tagline_mat", PAL["green_dark"], 0.5)
    vt_lib.text("tagline", LINE, 0.36, (0.0, 0, -1.55 if vert else -1.35), mat=tm, extrude=0.0, bevel=0.0)
    _fade(tm, 54, 68)
    vt_lib.studio_lights((0, 0, 0), r=7)
    camera("Cam", (0, -11, 0.0), (0, 0, 0.0 if vert else -0.1), lens=50, fstop=0)
    return scene


SHOTS = {
    "sh01": sh01,
    "sh02": sh02,
    "sh03": sh03,
    "sh04a": sh04a,
    "sh04c": sh04c,
    "sh05": sh05,
    "sh06": sh06,
    "sh07": sh07,
    "sh08": sh08,
    "sh09": sh09,
    "sh10": sh10,
}


def build(
    name: str, res: tuple[int, int] = (1920, 1080), samples: int = 128, pct: int = 100
) -> bpy.types.Scene:
    return SHOTS[name](res, samples, pct)
