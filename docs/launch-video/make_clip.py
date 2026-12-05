"""Assemble a clip from rendered frames, the music and the sound cues (system Python + numpy, ffmpeg).

    python make_clip.py <spec.json>

spec = {
  "out": ".../clip.mp4", "fps": 24,
  "segments": [{"dir": ".../renders/test/sh02", "shot": "sh02", "first": 1, "last": 96,
                "cues": ".../audio/cues/sh02.json"}, ...],
  "music": ".../at_home_orchestral.wav", "music_start": 21.0, "music_gain_db": -6,
  "sfx_dir": ".../audio/sfx/synth", "sfx_gain_db": -4, "lufs": -14
}

Cues are placed at their frame inside each segment. The mix is loudness-normalised with ffmpeg's
two-pass loudnorm (target integrated LUFS, true peak ``tp``, default -1.5 dBTP: AAC adds about
0.3 dB of overshoot, which pushed -1 dBTP mixes to -0.7), then muxed with the frames as
H.264 (yuv420p, CRF 14) + AAC 320k.
"""

import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 48000


def read_wav(path: Path) -> np.ndarray:
    """Any audio file -> mono float array at SR (decoded by ffmpeg)."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def write_wav(path: Path, y: np.ndarray) -> None:
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2")
    stereo = np.repeat(pcm[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())


def db(g: float) -> float:
    return 10 ** (g / 20)


def main(spec_path: str) -> None:
    sp = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    fps = sp.get("fps", 24)
    segs = sp["segments"]
    n_frames = sum(s["last"] - s["first"] + 1 for s in segs)
    dur = n_frames / fps
    n = int(dur * SR) + SR
    sfx = np.zeros(n)
    sdir = Path(sp["sfx_dir"])
    cache: dict[str, np.ndarray] = {}
    t0 = 0
    for s in segs:
        if s.get("cues"):
            for f, name in json.loads(Path(s["cues"]).read_text(encoding="utf-8"))["cues"]:
                if not s["first"] <= f <= s["last"]:
                    continue
                y = cache.setdefault(name, read_wav(sdir / f"{name}.wav"))
                i = int((t0 + (f - s["first"])) / fps * SR)
                sfx[i : i + len(y)] += y[: max(0, n - i)]
        t0 += s["last"] - s["first"] + 1
    music = np.zeros(n)
    if sp.get("music"):
        m = read_wav(Path(sp["music"]))
        a = int(sp.get("music_start", 0) * SR)
        seg = m[a : a + n]
        music[: len(seg)] = seg
        fade = int(0.4 * SR)
        music[:fade] *= np.linspace(0, 1, fade)
        end = int(dur * SR)
        music[end - int(0.8 * SR) : end] *= np.linspace(1, 0, int(0.8 * SR))
        music[end:] = 0
    mixv = music * db(sp.get("music_gain_db", -6)) + sfx * db(sp.get("sfx_gain_db", -4))
    mixv = mixv[: int(dur * SR)]
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "mix.wav"
        write_wav(raw, mixv / max(np.abs(mixv).max(), 1e-9) * 0.7)
        lufs = sp.get("lufs", -14)
        tp = sp.get("tp", -1.5)
        meas = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-i",
                str(raw),
                "-af",
                f"loudnorm=I={lufs}:TP={tp}:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stderr
        js = json.loads(meas[meas.rindex("{") : meas.rindex("}") + 1])
        norm = Path(td) / "norm.wav"
        af = (
            f"loudnorm=I={lufs}:TP={tp}:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
            f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:offset={js['target_offset']}:"
            "linear=true,"
            # a brick-wall limiter 0.5 dB under the target keeps the AAC encode's overshoot under it
            f"alimiter=limit={10 ** ((tp - 0.5) / 20):.4f}:attack=1:release=50:level=disabled"
        )
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", af, "-ar", str(SR), str(norm)], check=True
        )
        lst = Path(td) / "frames.txt"
        lines = []
        for s in segs:
            for f in range(s["first"], s["last"] + 1):
                p = Path(s["dir"]) / f"{s['shot']}_{f:04d}.png"
                lines.append(f"file '{p.as_posix()}'\nduration {1 / fps:.6f}")
        lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = Path(sp["out"])
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(lst),
                "-i",
                str(norm),
                "-r",
                str(fps),
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "320k",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out),
            ],
            check=True,
        )
        chk = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(out), "-af", "ebur128=peak=true", "-f", "null", "-"],
            check=False,
            capture_output=True,
            text=True,
        ).stderr
        summ = [ln.strip() for ln in chk.splitlines() if ln.strip().startswith(("I:", "Peak:", "LRA:"))]
        print("ok", out, f"{dur:.2f}s", " ".join(summ[-3:]), "(Peak = true peak of the encoded file)")


if __name__ == "__main__":
    main(sys.argv[1])
