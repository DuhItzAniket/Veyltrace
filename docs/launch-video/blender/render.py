"""Entry point: build one shot and render a still or a frame range.

blender -b --factory-startup -P render.py -- --shot s01 --still 40 --out <dir> [--pct 50] [--samples 64]
blender -b --factory-startup -P render.py -- --shot s01 --frames 1-240 --out <dir>
blender -b --factory-startup -P render.py -- --shot s01 --save <file.blend>   (inspect in the UI)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bpy
import vt_shots


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", required=True)
    ap.add_argument("--still", type=int)
    ap.add_argument("--frames")
    ap.add_argument("--out", default=".")
    ap.add_argument("--pct", type=int, default=100)
    ap.add_argument("--samples", type=int, default=128)
    ap.add_argument("--res", default="1920x1080")
    ap.add_argument("--save")
    ap.add_argument("--cues", help="write the shot's sound cues (JSON) and exit without rendering")

    a = ap.parse_args(argv)
    w, h = (int(v) for v in a.res.split("x"))
    scene = vt_shots.build(a.shot, res=(w, h), samples=a.samples, pct=a.pct)
    if h > w:  # the 4:5 LinkedIn cut: same cameras, fitted on a share of the master's width
        share, shift = vt_shots.FRAME_45.get(a.shot, vt_shots.FRAME_45_DEFAULT)
        for cam in [o for o in scene.objects if o.type == "CAMERA"]:
            cam.data.sensor_fit = "HORIZONTAL"
            cam.data.sensor_width = 36.0 * share
            cam.data.shift_x = shift
    if a.cues:
        import json

        with open(a.cues, "w", encoding="utf-8") as fh:
            json.dump({"shot": a.shot, "fps": scene.render.fps, "cues": sorted(vt_shots.CUES)}, fh)
        print(f"VT_CUES {a.shot} {len(vt_shots.CUES)} -> {a.cues}")
        return
    if a.save:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(a.save))
    os.makedirs(a.out, exist_ok=True)
    if a.still is not None:
        scene.frame_set(a.still)
        scene.render.filepath = os.path.join(os.path.abspath(a.out), f"{a.shot}_f{a.still:04d}.png")
        t = time.time()
        bpy.ops.render.render(write_still=True)
        print(f"VT_RENDER still {a.shot} f{a.still} {time.time() - t:.1f}s -> {scene.render.filepath}")
    elif a.frames:
        f0, f1 = (int(v) for v in a.frames.split("-"))
        scene.frame_start, scene.frame_end = f0, f1
        scene.render.filepath = os.path.join(os.path.abspath(a.out), f"{a.shot}_")
        scene.render.use_overwrite = False  # resume-friendly: frames already on disk are skipped
        scene.render.use_placeholder = True
        t = time.time()
        bpy.ops.render.render(animation=True)
        print(f"VT_RENDER anim {a.shot} {f0}-{f1} {time.time() - t:.1f}s")


main()
