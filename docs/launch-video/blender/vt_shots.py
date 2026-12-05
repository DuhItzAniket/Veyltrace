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
from vt_lib import PAL, RGBA, Vec3, camera, empty, key, reset_scene, setup_compositor, setup_render


def work_dir(var: str, sub: str) -> str:
    """A folder of the film's work tree, outside the repo: ``$<var>``, else ``$VT_WORK/<sub>``."""
    root = os.environ.get("VT_WORK")
    path = os.environ.get(var) or (os.path.join(root, sub) if root else "")
    if not path:
        raise SystemExit(f"set {var}, or VT_WORK to the film's work folder (STORYBOARD.md, Rebuild)")
    return path


# The one line under the wordmark. From README.md ("an engine whose answers you can check").
# U+2011 (non-breaking hyphen): Inter's plain hyphen rendered with odd spacing in Blender's text.
LINE = "Root" + chr(0x2011) + "cause analysis you can check."

# Trial results per candidate, T1..T10 (P pass, F fail, U untestable, - not applicable); T1-T4 are
# mandatory. They are the console's synth-ai-record fixture (console/src/fixtures/synth-ai-record/
# verdict.json, CONFIRMED on checkout, AI on): a trial that does not apply is omitted, so its arch
# stays dark (docs/engines/09-causentra.md section 3.4). make_textures.py uses the same strings.
TRIALS = {
    "checkout": "PPPPPF-PP-",
    "frontend": "FPPPFF-UP-",
    "recommend": "FUPPFF-FP-",
    "payment": "FUPPFF-FF-",
    "cart": "FUPPFFFFF-",
}

# 4:5 (LinkedIn) framing per shot: share of the master's width kept, and horizontal shift.
# render.py fits the camera on width with this share; on the white page the extra height is free.
# The journey shots (4a-8) share one framing, so the guide's match cuts land on the same spot in
# the 4:5 cut too; their plaques are built bigger there (vt_stations.PLAQUE_BOOST).
JOURNEY_45 = (0.8, 0.0)
FRAME_45 = {
    "sh03": (1.0, 0.0),
    **{s: JOURNEY_45 for s in ("sh04a", "sh04b", "sh04c", "sh04d", "sh04e", "sh05", "sh07", "sh08")},
    "sh06": (1.0, 0.0),  # the whole table must fit; _STATE["mark_k"] keeps the mark matched
    "sh09": (0.82, 0.0),
    "sh10": (1.0, 0.0),
}
FRAME_45_DEFAULT = (0.74, 0.0)
PLAQUE_BOOST_45 = 1.45
# shots whose plaque is already sized for both formats (a boosted one would leave the 4:5 frame)
PLAQUE_BOOST_45_SHOT = {"sh06": 1.15}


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


# Match cuts (manager review, 5 Dec, note 5): from the Observe beats to Causivra, the guide sits on
# the same spot of the frame, at the same size, on both sides of every cut, so the stations read
# as one journey rather than a slideshow. In between it drifts, reacts and performs freely.
ASPECT = 16 / 9
MARK = (-0.42, 0.12)  # normalised frame position (x right, y up; +-1 is the frame edge)
MARK_H = 0.16  # the guide's height as a share of the frame height (it is 0.62 m tall at scale 1)
# A 4:5 render of a journey shot framed wider than JOURNEY_45 scales the mark (position and size)
# by ``mark_k``, so the guide still lands on the same spot of the 4:5 frame. build() sets it.
_STATE = {"mark_k": 1.0}


def _on_mark(cam: bpy.types.Object, scale: float, frame: int, dx: float = 0.0, dy: float = 0.0) -> Vec3:
    """World point that puts a guide of ``scale`` on the mark (plus an offset) in ``cam`` at ``frame``."""
    bpy.context.scene.frame_set(frame)
    m = cam.matrix_world
    lens = cam.data.lens
    depth = 0.62 * scale * lens / (36.0 / ASPECT * MARK_H * _STATE["mark_k"])
    fwd = -m.col[2].xyz.normalized()
    right = m.col[0].xyz.normalized()
    up = m.col[1].xyz.normalized()
    hw = depth * 18.0 / lens
    k = _STATE["mark_k"]
    sx, sy = (MARK[0] + dx) * k, (MARK[1] + dy) * k
    q = m.translation + fwd * depth + right * (sx * hw) + up * (sy * hw / ASPECT)
    return (q.x, q.y, q.z)


def _ride_mark(
    bot: LanternBot,
    cam: bpy.types.Object,
    scale: float,
    f0: int,
    f1: int,
    lead: tuple[float, float] = (0.1, 0.03),
    step: int = 4,
) -> None:
    """The guide travels with the camera: on the mark at f0 and f1, leaning ``lead`` toward the
    action in between (a sine bump, so both cut frames match exactly)."""
    frames = [*range(f0, f1, step), f1]
    for f in frames:
        t = (f - f0) / max(f1 - f0, 1)
        k = math.sin(math.pi * t)
        bot.at(f, _on_mark(cam, scale, f, lead[0] * k, lead[1] * k))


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
    vt_city.fault(city, "checkout", ["checkout", "frontend"], frame=8, ripple_frames=24)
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
    bot.hop(50, height=0.32, dur=12)  # startled: a quick, high jump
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

BOT_TRAVEL = 1.2  # the guide's scale while it travels the campus (shots 4-5, 7)


def _key_mat(m: bpy.types.Material, frame: int, base: RGBA | None = None, emit: float | None = None) -> None:
    b = m.node_tree.nodes["Principled BSDF"]
    if base is not None:
        b.inputs["Base Color"].default_value = base
        b.inputs["Base Color"].keyframe_insert("default_value", frame=frame)
    if emit is not None:
        b.inputs["Emission Strength"].default_value = emit
        b.inputs["Emission Strength"].keyframe_insert("default_value", frame=frame)


def _pop(obj: bpy.types.Object, f: int, s1: float = 1.0, over: float = 1.18, dur: int = 6) -> None:
    """Scale in from nothing with an overshoot (a cartoon pop)."""
    obj.scale = (0.0, 0.0, 0.0)
    key(obj, "scale", f)
    obj.scale = (s1 * over,) * 3
    key(obj, "scale", f + dur)
    obj.scale = (s1,) * 3
    key(obj, "scale", f + dur + 4)


def _act_infralume(stn: dict, bot: LanternBot, n: int) -> None:
    """Crates of telemetry ride the belt into the dock; each one that goes in clunks."""
    for c in stn["Infralume"]["crates"]:
        y0 = c.location.y
        entered = False
        for f in range(1, n + 1, 2):
            y = y0 + 1.6 * (f - 1) / (n - 1)
            inside = y > -0.3
            if inside and not entered:
                cue(f, "land")
                entered = True
            c.location.y = y
            c.scale = (0.0,) * 3 if inside else (1.0,) * 3
            key(c, "location", f)
            key(c, "scale", f)
        vt_lib.linear_all(c)
    bot.emote(1, "curious", look=(0.6, -0.1))
    bot.blink(20)
    bot.emote(30, "focus", look=(0.7, -0.2))


def _act_signalyth(stn: dict, bot: LanternBot, n: int) -> None:
    """The towers' rings light from the bottom up, one level per chime, as the signals arrive."""
    for k in range(6):
        m = bpy.data.materials.get(f"tower_on{k}")
        if m is None:
            continue
        _key_mat(m, 1, PAL["cream_dark"], 0.0)
        f = 3 + 5 * k
        _key_mat(m, f, PAL["cream_dark"], 0.0)
        _key_mat(m, f + 2, PAL["packet"], 2.6)
        _key_mat(m, f + 8, PAL["packet"], 1.6)
        cue(f + 2, f"chime{k}")
    bot.emote(1, "curious", look=(0.5, 0.2))
    bot.emote(14, "curious", look=(0.5, 0.6))  # its eyes follow the rings up
    bot.emote(30, "happy")


def _act_anomara(stn: dict, bot: LanternBot, n: int) -> None:
    """The dish sweeps, finds the broken signal and pings red; the guide jumps."""
    r = stn["Anomara"]
    tur, ping = r["turret"], r["ping"]
    base = tur.rotation_euler.z
    tur.rotation_euler.z = base - math.radians(45)
    key(tur, "rotation_euler", 1)
    tur.rotation_euler.z = base + math.radians(8)
    key(tur, "rotation_euler", 17)
    tur.rotation_euler.z = base
    key(tur, "rotation_euler", 22)
    pm = bpy.data.materials["radar_ping_mat"]
    ping.scale = (0.2,) * 3
    key(ping, "scale", 1)
    key(ping, "scale", 19)
    _key_mat(pm, 1, emit=0.0)
    _key_mat(pm, 19, emit=0.0)
    _key_mat(pm, 20, emit=3.5)
    ping.scale = (1.7,) * 3
    key(ping, "scale", 36)
    _key_mat(pm, 36, emit=0.0)
    cue(20, "alert_ping")
    bot.emote(1, "focus", look=(0.5, 0.0))
    bot.hop(19, height=0.14, dur=10)
    bot.emote(22, "surprise", look=(0.6, 0.3))


def _act_causync(stn: dict, bot: LanternBot, n: int) -> None:
    """The clock's hands spin into line, ticking; then the change flag pops up."""
    c = stn["Causync"]
    for piv, a0, a1 in ((c["minute"], 0.0, 2 * math.pi), (c["hour"], 0.6, 0.6 + math.pi / 6)):
        piv.rotation_euler = (0, a0, 0)
        key(piv, "rotation_euler", 1)
        piv.rotation_euler = (0, a1, 0)
        key(piv, "rotation_euler", 22)
    for f in range(2, 23, 3):
        cue(f, "trial_untestable")
    flag = c["flag"]
    z1 = flag.location.z
    flag.location.z = z1 - 0.45
    flag.scale = (1.0, 1.0, 0.0)
    key(flag, "location", 1)
    key(flag, "scale", 1)
    key(flag, "location", 24)
    key(flag, "scale", 24)
    flag.location.z = z1 + 0.06
    flag.scale = (1.0, 1.0, 1.2)
    key(flag, "location", 29)
    key(flag, "scale", 29)
    flag.location.z = z1
    flag.scale = (1.0, 1.0, 1.0)
    key(flag, "location", 33)
    key(flag, "scale", 33)
    cue(25, "hop")
    bot.emote(1, "curious", look=(0.5, 0.4))
    bot.blink(12)
    bot.emote(26, "surprise", look=(0.7, 0.0))


def _act_causalith(stn: dict, bot: LanternBot, n: int) -> None:
    """The dependency graph: the path from the fault lights up across the bridges."""
    # the neighbours (Causync's tower and flag, the loom) sit just outside this frame and showed as
    # slivers and shadows at its edges: they are left out of this one beat
    for o in bpy.data.objects:
        if o.name.startswith(
            ("clock_", "change_", "loom_", "warp", "weft", "shuttle", "arena_ring", "podium", "radar_")
        ) or o.name.startswith(("plaque_Causync", "plaque_FaultLoom", "plaque_Anomara", "plaque_Causatrix")):
            o.hide_render = True
    m = bpy.data.materials["bridge_on"]
    _key_mat(m, 1, PAL["cream_dark"], 0.0)
    _key_mat(m, 9, PAL["cream_dark"], 0.0)
    _key_mat(m, 12, PAL["green"], 2.4)
    _key_mat(m, 20, PAL["green"], 1.0)
    cue(12, "trial_pass")
    bot.emote(1, "focus", look=(0.5, -0.2))
    bot.emote(14, "happy")
    bot.blink(28)


# station, frames, camera offset, aim offset (both from the station), lens, action
OBSERVE = {
    "sh04a": ("Infralume", 40, (0.6, -8.4, 2.4), (-1.0, -2.2, 0.9), 32, _act_infralume),
    "sh04b": ("Signalyth", 38, (0.4, -9.0, 2.6), (-1.0, -1.6, 1.2), 32, _act_signalyth),
    "sh04c": ("Anomara", 38, (0.4, -8.6, 2.8), (-1.0, -1.2, 1.2), 32, _act_anomara),
    # 4d looks from Causync's left, so Anomara's dish stays clear of the guide's mark
    "sh04d": ("Causync", 38, (-2.5, -8.0, 2.9), (0.2, -1.2, 1.6), 30, _act_causync),
    # 4e is longer-lensed, so the loom post and the Causync flag stay out of the frame edges
    "sh04e": ("Causalith", 38, (0.2, -8.6, 6.6), (-0.5, -0.4, 0.3), 42, _act_causalith),
}
# per-beat truck distance and guide lead, where the defaults (1.0 m, (0.08, 0.02)) crowd the frame
OBSERVE_MOVE = {"sh04d": (1.0, (0.0, 0.05)), "sh04e": (0.2, (0.06, 0.0))}


def _observe_beat(name: str, res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4a-e (0:13-0:21, 192 f): one Observe station per beat, its plaque held well over a second;
    the camera trucks right along the route and the guide rides the mark across every cut."""
    station, n_f, co, ao, lens, act = OBSERVE[name]
    x, y = vt_campus.station_pos(station)
    truck, lead = OBSERVE_MOVE.get(name, (1.0, (0.08, 0.02)))
    cam0 = (x + co[0], y + co[1], co[2])
    cam1 = (cam0[0] + truck, cam0[1], cam0[2])
    aim0 = (x + ao[0], y + ao[1], ao[2])
    aim1 = (aim0[0] + truck, aim0[1], aim0[2])
    mid = (cam0[0] + truck / 2, cam0[1], cam0[2])
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights((x, y, 1.0), r=9)
    stn = vt_campus.build_campus(1, n_f + 20, face=mid, letters=False)
    cam = _rig_camera([(1, cam0, aim0, lens), (n_f, cam1, aim1, lens)], fstop=5.6)
    bot = lantern_bot("Bot", (0, 0, 0), scale=BOT_TRAVEL)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    bot.at(1, yaw=40)
    _ride_mark(bot, cam, BOT_TRAVEL, 1, n_f, lead=lead)
    bot.breathe(1, n_f + 10, period=26, amp=0.03)
    act(stn, bot, n_f)
    _finish(bot, 1, n_f)
    return scene


def sh04a(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4a. Infralume takes the telemetry crates in."""
    return _observe_beat("sh04a", res, samples, pct)


def sh04b(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4b. Signalyth's rings light as the signals arrive."""
    return _observe_beat("sh04b", res, samples, pct)


def sh04c(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4c. Anomara's dish pings the broken signal."""
    return _observe_beat("sh04c", res, samples, pct)


def sh04d(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4d. Causync's hands align; a change flag pops up."""
    return _observe_beat("sh04d", res, samples, pct)


def sh04e(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """4e. Causalith's bridges light the path."""
    return _observe_beat("sh04e", res, samples, pct)


def sh05(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """5 (0:21-0:28, 168 f). Reason: FaultLoom weaves the evidence; Causatrix ranks the candidates."""
    n_f = 168
    fx, fy = vt_campus.station_pos("FaultLoom")
    x, y = vt_campus.station_pos("Causatrix")
    cam_a, aim_a = (fx + 0.0, fy - 8.0, 2.6), (fx - 1.2, fy - 0.6, 1.4)
    cam_b, aim_b = (fx + 1.0, fy - 7.8, 2.6), (fx - 0.2, fy - 0.6, 1.4)  # dolly along the loom
    cam_c, aim_c = (x + 0.9, y - 9.4, 3.4), (x - 0.5, y - 1.0, 0.9)  # then up to the podium
    cam_d, aim_d = (x + 1.3, y - 9.1, 3.3), (x - 0.1, y - 1.0, 0.9)
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights(((fx + x) / 2, (fy + y) / 2, 1.0), r=11)
    stn = vt_campus.build_campus(1, n_f + 20, face=cam_b, letters=False, faces={"Causatrix": cam_d})
    cam = _rig_camera(
        [(1, cam_a, aim_a, 32), (64, cam_b, aim_b, 32), (104, cam_c, aim_c, 32), (n_f, cam_d, aim_d, 32)],
        fstop=5.6,
    )
    # the loom: the shuttle flies, and each pass weaves one more green thread into the cloth
    lm = stn["FaultLoom"]
    sh = lm["shuttle"]
    for j, wf in enumerate(lm["cloth"]):
        f = 6 + 8 * j
        wf.scale = (0.0, 1.0, 1.0)
        key(wf, "scale", 1)
        key(wf, "scale", f)
        wf.scale = (1.0, 1.0, 1.0)
        key(wf, "scale", f + 6)
        sh.location.x = 1.25 * (1 if j % 2 else -1)
        sh.location.z = wf.location.z + 0.1
        key(sh, "location", f + 6)
        cue(f + 6, "clack")
    # the podium: the three candidates hop up to their ranks, one thunk each
    steps = stn["Causatrix"]["steps"]
    for i, (rank, name, style) in enumerate(
        ((1, "checkout", "cube"), (2, "frontend", "cube"), (3, "recommend", "tall"))
    ):
        sx, h = steps[rank]
        p = vt_stations.pawn(name, (x + sx, y - 1.5, 0.06), style, scale=0.32)
        f = 112 + 12 * i
        key(p.root, "location", 1)
        key(p.root, "location", f)
        p.root.location = (x + sx, y - 0.75, h + 0.7)
        key(p.root, "location", f + 5)
        p.root.location = (x + sx, y, h + 0.06)
        key(p.root, "location", f + 10)
        key(p.root, "scale", f + 9)
        p.root.scale = (0.37, 0.37, 0.26)
        key(p.root, "scale", f + 10)
        p.root.scale = (0.32, 0.32, 0.32)
        key(p.root, "scale", f + 15)
        cue(f + 10, "land")
    bot = lantern_bot("Bot", (0, 0, 0), scale=BOT_TRAVEL)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    bot.at(1, yaw=40)
    _ride_mark(bot, cam, BOT_TRAVEL, 1, n_f, lead=(0.1, 0.0))
    bot.breathe(1, n_f + 10, period=30, amp=0.03)
    bot.emote(1, "curious", look=(0.6, 0.0))
    bot.blink(40)
    bot.emote(70, "neutral", look=(0.6, 0.1))
    bot.emote(108, "focus", look=(0.6, -0.2))
    for i in range(3):
        bot.squash(122 + 12 * i, 1.0)
        bot.squash(124 + 12 * i, 0.92)  # a little nod with each thunk
        bot.squash(128 + 12 * i, 1.0)
    bot.emote(150, "happy")
    _finish(bot, 1, n_f)
    return scene


def sh06(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """6 (0:28-0:33, 120 f). Explain: Relentra's lens studies the slate; dashed rings mark its proposals.

    The lens passes over all three candidates and proposes two (the dashed, grey AI rings); the
    guide tilts its head, curious, then doubtful: a proposal is not evidence.
    """
    n_f = 120
    scene = _base(res, samples, pct, n_f)
    cam0, cam1 = (-0.8, -5.0, 2.35), (-0.65, -4.3, 2.25)
    aim = (-0.15, -0.1, 1.55)
    vt_lib.studio_lights((0, 0, 1.2), r=6)
    lab = vt_stations.detective_lab((0, 0, 0))
    xs = {"checkout": -0.3, "frontend": 0.45, "recommend": 1.2}
    pawns = [
        vt_stations.pawn(n, (x, -0.2, 1.12), st, scale=0.24)
        for n, x, st in (
            ("checkout", xs["checkout"], "cube"),
            ("frontend", xs["frontend"], "cube"),
            ("recommend", xs["recommend"], "tall"),
        )
    ]
    vt_stations.plaque("Relentra", "Explain", (-1.2, -0.85, 1.06), scale=0.7, face=cam1)
    tags = [vt_stations.ai_tag(pawns[0], h=2.3), vt_stations.ai_tag(pawns[2], h=2.3)]
    for t in tags:
        t.scale = (0.0, 0.0, 0.0)
        key(t, "scale", 1)
    # the lens drifts over each candidate: it proposes checkout, passes frontend, proposes recommend
    # (synth-ai-record's two proposals; Causentra later admits the first and rejects the second)
    lens = lab["lens"]
    for f, lx, lz in (
        (1, 0.5, 2.4),
        (22, xs["checkout"], 1.9),
        (40, xs["checkout"] + 0.04, 1.94),
        (58, xs["frontend"], 1.92),
        (70, xs["frontend"] + 0.04, 1.96),
        (88, xs["recommend"], 1.9),
        (104, xs["recommend"] + 0.04, 1.94),
        (n_f, xs["recommend"] + 0.2, 2.2),
    ):
        lens.location = (lx, 0.25, lz)  # just behind the candidates, so their rings read in front
        key(lens, "location", f)
    cue(4, "whoosh_soft")
    for t, f in zip(tags, (32, 96), strict=True):
        _pop(t, f, 1.0)
        cue(f, "hm")
        cue(f + 4, "trial_untestable")
    bot = lantern_bot("Bot", (0, 0, 0), scale=0.5)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    bot.at(1, yaw=45)
    cam = _rig_camera(
        [(1, cam0, aim, 38), (n_f, cam1, aim, 40)], fstop=2.8, focus=empty("focus", (0, -0.2, 1.5))
    )
    _ride_mark(bot, cam, 0.5, 1, n_f, lead=(0.04, -0.03))
    bot.breathe(1, n_f + 10, period=30, amp=0.012)
    bot.emote(1, "focus", look=(0.6, -0.1))
    bot.emote(30, "focus", look=(0.5, -0.1))
    bot.emote(38, "curious", look=(0.5, 0.2))  # first ring: head tilts one way
    bot.blink(56)
    bot.emote(90, "curious", look=(0.7, 0.2))
    bot.emote(100, "doubt", look=(0.7, 0.1))  # second ring: tilts the other way, one eye narrowed
    bot.blink(100)
    _finish(bot, 1, n_f)
    return scene


# ------------------------------------------------------------------------------- 7: Causentra


def sh07(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """7 (0:33-0:41, 192 f). Every candidate walks the same ten trial arches; the gate decides.

    Proposed or not, each candidate meets T1 first. An arch's lamp flashes the result as a candidate
    passes under it. Candidates that failed a mandatory trial (T1-T4, green caps) are turned aside;
    checkout passed all four, the gate opens and CONFIRMED lights up. Results, proposals and the
    verdict are the console's synth-ai-record fixture (the case the laptop shows in shot 9).
    """
    n_f = 192
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights((0, -8, 1), r=12)
    g = vt_stations.courthouse_gate((0, 0, 0))
    sp = 1.5
    arch_y = [-2.5 - i * sp for i in range(10)]
    for i in range(10):
        vt_stations.set_trial(g, i, "idle", 1)
    # the camera settles on the verdict plate by the decision and holds there to the cut (over 2 s)
    cam_end, aim_end = (3.4, -10.6, 2.4), (-0.2, -1.2, 2.2)
    cam_push = (3.15, -10.0, 2.4)
    vt_stations.plaque("Causentra", "Reason", (2.9, -3.4, 0), scale=1.2, face=cam_end)
    # the verdict appears only when the gate decides
    g.verdict.scale = (0, 0, 0)
    key(g.verdict, "scale", 1)
    vt_lib.set_emission(g.verdict_mat, 0.0, 1)
    vt_lib.set_emission(g.seal_mat, 0.0, 1)
    for d in (g.door_l, g.door_r):
        key(d, "rotation_euler", 1)

    # every candidate in the decision pool walks the arches, root last; each then waits on its own
    # spot before the gate (the five slate candidates of the synth-ai-record fixture)
    order = [
        "recommend",
        "cart",
        "payment",
        "frontend",
        "checkout",
    ]  # recommend first: its proposal is rejected at the entrance
    styles = {"frontend": "cube", "checkout": "cube", "payment": "dome", "recommend": "tall", "cart": "tall"}
    slot = {"cart": -1.4, "payment": -0.7, "recommend": 0.7, "frontend": 1.4, "checkout": 0.0}
    start = {n: 1 + 14 * i for i, n in enumerate(order)}
    queue = {n: -18.4 - 1.3 * i for i, n in enumerate(order)}
    y_stop, walk = -1.2, 70
    pawns = {}
    for n in order:
        p = vt_stations.pawn(n, (0, queue[n], 0.06), styles[n], scale=0.45)
        pawns[n] = p
        f0 = start[n]
        ya = queue[n]
        key(p.root, "location", 1)
        last_y = ya
        for f in range(f0, f0 + walk + 1, 2):
            t = (f - f0) / walk
            y = ya + (y_stop - ya) * vt_lib.ease_io(t)
            hopz = 0.06 + 0.12 * abs(math.sin(math.pi * (y - ya) / 0.75))  # little hops, ~2 per arch
            side = slot[n] * vt_lib.ease_io(min(max((y + 2.4) / 1.2, 0.0), 1.0))  # past the last arch
            p.root.location = (side, y, hopz)
            key(p.root, "location", f)
            # lamp flashes when this candidate passes under an arch (T_k is arch index 10 - k)
            for i, ay in enumerate(arch_y):
                if last_y < ay <= y:
                    k = 10 - i
                    if TRIALS[n][k - 1] == "-":
                        continue  # not applicable: no result, the lamp stays dark
                    st = {"P": "pass", "F": "fail", "U": "untestable"}[TRIALS[n][k - 1]]
                    vt_stations.set_trial(g, i, "idle", max(f - 2, 1))
                    vt_stations.set_trial(g, i, st, f)
                    cue(f, f"trial_{st}")
                    vt_stations.set_trial(g, i, st, f + 8)
                    vt_stations.set_trial(g, i, "idle", f + 14)
            last_y = y
    # Relentra's two proposals arrive with their candidates. checkout's was admitted (its ring stays;
    # checkout is a slate candidate, so it keeps origin = slate and has no T10). recommend's was
    # rejected at admission (claim_false: no supporting claim holds): its ring flashes red and breaks.
    vt_stations.ai_tag(pawns["checkout"], h=2.4)
    rej = vt_stations.ai_tag(pawns["recommend"], h=2.4)
    f_rej = 20
    key(rej, "scale", f_rej)
    rej.scale = (1.2, 1.2, 1.2)
    key(rej, "scale", f_rej + 4)
    rej.scale = (0.0, 0.0, 0.0)
    key(rej, "scale", f_rej + 12)
    flash = vt_lib.torus("reject_flash", 0.8, 0.09, (0, 0, 2.4), vt_lib.mat_emit("reject", PAL["fault"], 0.0))
    flash.parent = pawns["recommend"].root
    rm = bpy.data.materials["reject"]
    for f, e in ((1, 0.0), (f_rej, 0.0), (f_rej + 2, 3.0), (f_rej + 14, 0.0)):
        vt_lib.set_emission(rm, e, f)
    for f, sc in ((1, 0.0), (f_rej - 1, 0.0), (f_rej, 1.0), (f_rej + 14, 1.9), (f_rej + 15, 0.0)):
        flash.scale = (sc, sc, sc)
        key(flash, "scale", f)
    cue(f_rej + 2, "trial_fail")
    # the decision: candidates that failed a mandatory trial (all but checkout) turn aside and dim
    dec = start["checkout"] + walk + 6  # 133
    for n in order[:-1]:
        p = pawns[n]
        sx = slot[n]
        sgn = 1 if sx > 0 else -1
        p.root.location = (sx, y_stop, 0.06)
        key(p.root, "location", dec - 2)
        p.root.location = (sx + sgn * 0.35, y_stop - 0.45, 0.06)
        key(p.root, "location", dec + 12)
        p.root.rotation_euler = (0, 0, 0)
        key(p.root, "rotation_euler", dec)
        p.root.rotation_euler = (0, sgn * math.radians(6), sgn * math.radians(-20))
        key(p.root, "rotation_euler", dec + 12)
        win = bpy.data.materials[f"win_pawn_{n}"]
        b = win.node_tree.nodes["Principled BSDF"]
        for f, col, stv in ((dec, PAL["window"], 1.6), (dec + 10, PAL["cream_dark"], 0.0)):
            b.inputs["Base Color"].default_value = col
            b.inputs["Emission Strength"].default_value = stv
            b.inputs["Base Color"].keyframe_insert("default_value", frame=f)
            b.inputs["Emission Strength"].keyframe_insert("default_value", frame=f)
    # the gate opens (with overshoot), the seal and CONFIRMED light green, checkout goes through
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
    vt_lib.set_emission(g.verdict_mat, 3.2, dec + 18)  # a bright flash with bloom ...
    vt_lib.set_emission(g.verdict_mat, 2.4, dec + 30)  # ... settling to a steady glow
    pay = pawns["checkout"].root
    pay.location = (0.0, y_stop, 0.06)
    key(pay, "location", dec + 20)
    pay.location = (0.0, 1.6, 0.06)
    key(pay, "location", dec + 48)
    # camera: tracks the corridor, then settles on the gate by the decision and holds on CONFIRMED
    cam = _rig_camera(
        [
            (1, (3.8, -26.5, 1.6), (0.0, -20.0, 0.6), 30),
            (110, (4.6, -10.5, 2.2), (0.0, -5.0, 1.0), 32),
            (dec + 6, cam_end, aim_end, 28),
            (n_f, cam_push, aim_end, 29),
        ],
        fstop=5.6,
    )
    # the guide flies alongside the candidates, then celebrates the verdict with two happy bounces
    bot = lantern_bot("Bot", (0, 0, 0), scale=BOT_TRAVEL)
    bot.lantern_glow(1, PAL["fault"], 3.0)
    bot.at(1, yaw=50)
    _ride_mark(bot, cam, BOT_TRAVEL, 1, n_f, lead=(0.1, -0.02))
    bot.at(dec, yaw=35)
    bot.at(n_f, yaw=30)
    bot.emote(1, "focus", look=(0.6, -0.4))
    bot.emote(22, "doubt", look=(0.6, -0.3))  # a proposal is not evidence: the ring breaks
    bot.emote(36, "focus", look=(0.6, -0.4))
    bot.blink(60)
    bot.emote(dec - 6, "focus", look=(0.5, 0.3))
    bot.hop(dec + 12, height=0.4, dur=16)
    bot.emote(dec + 16, "happy")
    bot.hop(dec + 34, height=0.24, dur=12)
    bot.lantern_glow(dec + 12, PAL["fault"], 3.0)
    bot.lantern_glow(dec + 20, PAL["green"], 3.0)  # verified: the lantern turns brand green
    bot.blink(n_f - 10)
    _finish(bot, 1, n_f)
    return scene


# ------------------------------------------------------------------------------- 8: Causivra


def sh08(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """8 (0:41-0:46, 120 f). The card prints, the press stamps the seal; the replay lands on the same seal.

    The replay is a ghost seal that descends and lands exactly on the first one (same place, same
    sound): re-running the case reproduces the receipt.
    """
    n_f = 120
    scene = _base(res, samples, pct, n_f)
    # the plaque and the stamp/seal are the subject; the vault is only the backdrop
    cam0, cam1 = (-0.4, -4.9, 2.05), (-0.25, -4.4, 1.95)
    aim = (0.35, -1.0, 1.35)
    vt_lib.studio_lights((0, -0.6, 1.2), r=6)
    v = vt_stations.receipt_vault((0, 0, 0))
    vt_stations.plaque("Causivra", "Explain", (1.05, -1.45, 1.07), scale=0.7, face=cam1)
    # the card prints (slides out with a pop)
    card = v.card
    cy = card.location.y
    card.location.y = cy + 0.6
    card.scale = (1.0, 0.0, 1.0)
    key(card, "location", 1)
    key(card, "scale", 1)
    key(card, "location", 6)
    key(card, "scale", 6)
    card.location.y = cy
    card.scale = (1.0, 1.0, 1.0)
    key(card, "location", 20)
    key(card, "scale", 20)
    cue(6, "whoosh_soft")
    # the press comes down: anticipation up, slam, hold, lift; the seal appears on contact
    pz = v.press.location.z
    down = pz - 0.84
    for f, z in ((1, pz + 0.2), (22, pz + 0.2), (28, pz + 0.32), (34, down), (42, down), (56, pz + 0.2)):
        v.press.location.z = z
        key(v.press, "location", f)
    cue(34, "land")
    v.seal.scale = (0.0, 0.0, 0.0)
    key(v.seal, "scale", 1)
    key(v.seal, "scale", 33)
    v.seal.scale = (1.2, 1.2, 0.7)
    key(v.seal, "scale", 34)
    v.seal.scale = (1.0, 1.0, 1.0)
    key(v.seal, "scale", 44)
    vt_lib.set_emission(v.seal_mat, 0.0, 33)
    vt_lib.set_emission(v.seal_mat, 1.2, 36)
    vt_lib.set_emission(v.seal_mat, 0.6, 50)
    # the replay: a ghost seal descends and lands on the very same mark, with the same thunk
    gz = v.ghost.location.z
    v.ghost.scale = (0.0, 0.0, 0.0)
    key(v.ghost, "scale", 1)
    key(v.ghost, "scale", 62)
    v.ghost.location.z = gz + 0.9
    key(v.ghost, "location", 62)
    v.ghost.scale = (1.0, 1.0, 1.0)
    key(v.ghost, "scale", 68)
    vt_lib.set_emission(v.ghost_mat, 0.0, 62)
    vt_lib.set_emission(v.ghost_mat, 1.4, 68)
    cue(62, "whoosh_soft")
    v.ghost.location.z = v.seal.location.z + 0.03
    key(v.ghost, "location", 86)
    cue(86, "land")
    cue(88, "shimmer")
    vt_lib.set_emission(v.ghost_mat, 3.0, 88)
    vt_lib.set_emission(v.seal_mat, 0.6, 85)
    vt_lib.set_emission(v.seal_mat, 2.4, 88)  # match: the seal flashes as the replay lands on it
    vt_lib.set_emission(v.seal_mat, 0.8, 104)
    v.ghost.scale = (1.0, 1.0, 1.0)
    key(v.ghost, "scale", 90)
    v.ghost.scale = (1.5, 1.5, 1.5)
    key(v.ghost, "scale", 102)
    vt_lib.set_emission(v.ghost_mat, 0.0, 102)
    focus = empty("focus", (0.5, -0.95, 1.2))
    cam = _rig_camera([(1, cam0, aim, 35), (n_f, cam1, aim, 36)], fstop=4.0, focus=focus)
    bot = lantern_bot("Bot", (0, 0, 0), scale=0.5)
    bot.lantern_glow(1, PAL["green"], 3.0)
    bot.at(1, yaw=40)
    _ride_mark(bot, cam, 0.5, 1, n_f, lead=(0.06, -0.04))
    bot.breathe(1, n_f + 10, period=32, amp=0.015)
    bot.emote(1, "happy")
    bot.emote(20, "focus", look=(0.6, -0.4))
    bot.squash(33, 1.0)
    bot.squash(35, 0.88)  # flinches at the stamp
    bot.squash(40, 1.0)
    bot.emote(36, "surprise", look=(0.6, -0.4))
    bot.emote(64, "curious", look=(0.6, 0.2))
    bot.hop(86, height=0.12, dur=12)
    bot.emote(90, "happy")
    bot.blink(108)
    _finish(bot, 1, n_f)
    return scene


# ------------------------------------------------------------------------------- 9-10: the end


def sh09(res: tuple[int, int], samples: int, pct: int) -> bpy.types.Scene:
    """9 (0:46-0:51, 120 f). The campus becomes the laptop's screen: it all ran here, in the desktop app.

    The pull-back ends close enough for the verdict card to read (screen about 45% of the frame).
    """
    n_f = 120
    scene = _base(res, samples, pct, n_f)
    vt_lib.studio_lights((0, 0.6, 0.9), r=6)
    lp = vt_stations.laptop(None, (0, 0, 0))
    frames_dir = work_dir("VT_FRAMES", "style-frames")
    campus_img = os.path.join(frames_dir, "sh03_f0096.png")
    if not os.path.exists(campus_img):
        campus_img = os.path.join(frames_dir, "s03_f0001.png")
    # the real verdict view of the case the film follows (captured from the console build with
    # capture_verdict.mjs, ids cropped off); the drawn placeholder only until that capture exists
    tex = work_dir("VT_TEX", "textures")
    screen = os.path.join(tex, "console_verdict.png")
    if not os.path.exists(screen):
        screen = os.path.join(tex, "console_placeholder.png")
    mat, fac = vt_stations.screen_dissolve("screen_dissolve", campus_img, screen, 0.8)
    scr = bpy.data.objects["laptop_scr"]
    scr.data.materials[0] = mat
    fac.default_value = 0.0
    fac.keyframe_insert("default_value", frame=6)
    fac.default_value = 1.0
    fac.keyframe_insert("default_value", frame=28)
    del lp
    # the guide flies in and lands on the laptop's edge: anticipation, landing squash, settle, blink
    bot = lantern_bot("Bot", (4.0, -1.6, 2.2), scale=0.9)
    bot.lantern_glow(1, PAL["green"], 3.0)
    bot.at(1, (4.0, -1.6, 2.2), yaw=120)
    bot.at(40, (4.0, -1.6, 2.2), yaw=120)
    bot.at(58, (2.3, -0.9, 0.9), yaw=140)
    cue(42, "whoosh_soft")
    cue(68, "land")
    bot.at(68, (1.25, -0.75, 0.12), yaw=150)
    bot.at(84, yaw=160)
    bot.squash(40, 1.0)
    bot.squash(50, 1.15)
    bot.squash(66, 1.05)
    bot.squash(68, 0.78)
    bot.squash(72, 1.08)
    bot.squash(77, 0.97)
    bot.squash(82, 1.0)
    bot.emote(40, "focus")
    bot.emote(74, "curious", look=(-0.5, 0.6))
    bot.emote(92, "happy")
    bot.emote(104, "neutral", look=(-0.3, 0.3))
    bot.blink(110)
    bot.breathe(84, 130, period=40, amp=0.015)
    _rig_camera(
        [
            (1, (0.0, -0.75, 1.45), (0.0, 1.28, 1.15), 34),
            (22, (0.0, -0.8, 1.45), (0.0, 1.28, 1.15), 34),
            (92, (2.25, -4.9, 2.15), (0.5, 0.6, 0.72), 37),
            (n_f, (2.1, -4.55, 2.1), (0.5, 0.6, 0.72), 37),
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
    "sh04b": sh04b,
    "sh04c": sh04c,
    "sh04d": sh04d,
    "sh04e": sh04e,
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
    vert = _vertical(res)
    vt_stations.PLAQUE_BOOST = PLAQUE_BOOST_45_SHOT.get(name, PLAQUE_BOOST_45) if vert else 1.0
    _STATE["mark_k"] = FRAME_45.get(name, FRAME_45_DEFAULT)[0] / JOURNEY_45[0] if vert else 1.0
    return SHOTS[name](res, samples, pct)
