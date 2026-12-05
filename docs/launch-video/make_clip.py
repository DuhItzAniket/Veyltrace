"""Assemble a clip from rendered frames, the music and the sound cues (system Python + numpy, ffmpeg).

    VT_WORK=<work folder> python make_clip.py <spec.json>

spec = {
  "out": ".../clip.mp4", "fps": 24,
  "segments": [{"dir": ".../renders/test/sh02", "shot": "sh02", "first": 1, "last": 96,
                "cues": ".../audio/cues/sh02.json"}, ...],
  "music": ".../at_home_orchestral.wav", "music_start": 21.0, "music_gain_db": -6,
  "sfx_dir": ".../audio/sfx/synth", "sfx_gain_db": -4, "lufs": -14,
  "music_edit": {"tempo": 0.99, "cuts": [[0, 16.1], [46.2, 201.3]], "xfade": 0.8, "loop": false},
  "preview": {"height": 720, "kbps": 1100, "akbps": 160}
}

``music_edit`` (optional) edits the music to the cut instead of one slice from ``music_start``: the
track is time-stretched by ``tempo`` (ffmpeg atempo, pitch kept), and each cut ``[film_s, source_s]``
plays the track from ``source_s`` (seconds of the original track) at ``film_s``, joined to the previous
cut by an equal-power crossfade of ``xfade`` seconds centred on ``film_s``. ``loop`` plays a loopable
track twice in a row, so a cut may land past its end. ``preview`` (optional) encodes a small file for
review instead of the master: scaled to ``height``, H.264 at ``kbps``, AAC at ``akbps`` (default 160).

Paths in the spec may use environment variables (``$VT_WORK/renders/...``): the frames, music and
cues live in the film's work folder, outside the repo. The specs of the released cut are in ``cuts/``.

Cues are placed at their frame inside each segment. The mix is loudness-normalised with ffmpeg's
two-pass loudnorm (target integrated LUFS, true peak ``tp``, default -1.5 dBTP: AAC adds about
0.3 dB of overshoot, which pushed -1 dBTP mixes to -0.7), then muxed with the frames as
H.264 (yuv420p, CRF 14) + AAC 320k. The encoded audio is measured: a true peak over ``tp`` lowers
the limiter, and an integrated loudness more than 0.2 LU under the target (the limiter's gain
reduction) raises the gain into it, until both hold.
"""

import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 48000


def wp(p: str) -> Path:
    """A spec path with its environment variables expanded; an unset one is an error, not a literal."""
    out = os.path.expandvars(p)
    if "$" in out:
        sys.exit(f"unset variable in {p} (set VT_WORK to the film's work folder)")
    return Path(out)


def read_wav(path: Path, tempo: float = 1.0) -> np.ndarray:
    """Any audio file -> mono float array at SR (decoded by ffmpeg), optionally time-stretched."""
    af = ["-af", f"atempo={tempo}"] if tempo != 1.0 else []
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), *af, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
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


def loudness(path: Path) -> tuple[float, float]:
    """Integrated loudness (LUFS) and true peak (dBTP) of a file's audio, as ffmpeg's ebur128 reads them."""
    e = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    ).stderr
    i = float(e[e.rindex("Integrated loudness:") :].split("I:")[1].split()[0])
    tail = e[e.rindex("True peak:") :]
    return i, float(tail.split("Peak:")[1].split()[0])


def edit_music(m: np.ndarray, ed: dict, tempo: float, n: int) -> np.ndarray:
    """Lay the cuts of ``ed`` end to end on the film's timeline with equal-power crossfades."""
    if ed.get("loop"):
        m = np.concatenate([m, m])
    cuts = ed["cuts"]
    half = int(ed.get("xfade", 0.8) * SR / 2)
    out = np.zeros(n)
    for k, (film_s, src_s) in enumerate(cuts):
        a = int(film_s * SR) - (half if k else 0)
        b = n if k + 1 == len(cuts) else int(cuts[k + 1][0] * SR) + half
        s = int(src_s / tempo * SR) + a - int(film_s * SR)  # the source sample under film sample a
        seg = m[max(s, 0) : s + (b - a)]
        g = np.ones(len(seg))
        if k:
            g[: 2 * half] = np.sin(np.linspace(0, np.pi / 2, 2 * half))[: len(g)]
        if k + 1 < len(cuts):
            g[-2 * half :] *= np.cos(np.linspace(0, np.pi / 2, 2 * half))[-len(g[-2 * half :]) :]
        out[a : a + len(seg)] += seg * g
    return out


def main(spec_path: str) -> None:
    sp = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    fps = sp.get("fps", 24)
    segs = sp["segments"]
    n_frames = sum(s["last"] - s["first"] + 1 for s in segs)
    dur = n_frames / fps
    n = int(dur * SR) + SR
    sfx = np.zeros(n)
    sdir = wp(sp["sfx_dir"])
    cache: dict[str, np.ndarray] = {}
    t0 = 0
    for s in segs:
        if s.get("cues"):
            for f, name in json.loads(wp(s["cues"]).read_text(encoding="utf-8"))["cues"]:
                if not s["first"] <= f <= s["last"]:
                    continue
                y = cache.setdefault(name, read_wav(sdir / f"{name}.wav"))
                i = int((t0 + (f - s["first"])) / fps * SR)
                sfx[i : i + len(y)] += y[: max(0, n - i)]
        t0 += s["last"] - s["first"] + 1
    music = np.zeros(n)
    if sp.get("music"):
        ed = sp.get("music_edit")
        tempo = ed.get("tempo", 1.0) if ed else 1.0
        m = read_wav(wp(sp["music"]), tempo)
        if ed:
            music = edit_music(m, ed, tempo, n)
        else:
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
        pv = sp.get("preview")
        audio = ["-c:a", "aac", "-b:a", f"{pv.get('akbps', 160)}k" if pv else "320k"]
        # a brick-wall limiter under the target keeps the AAC encode's overshoot under it; the encoded
        # audio is measured, and the limiter lowered by any excess (orchestral transients at 160k
        # overshot a 0.5 dB margin by 1.4 dB); the limiting costs loudness, which a gain before it
        # gives back (the cinematic mix came out at -14.4 LUFS without it)
        margin, gain = 0.5, 0.0
        aac = Path(td) / "mix.m4a"
        for _ in range(6):
            norm = Path(td) / "norm.wav"
            af = (
                f"loudnorm=I={lufs}:TP={tp}:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
                f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:"
                f"offset={js['target_offset']}:linear=true,volume={gain:.2f}dB,"
                f"alimiter=limit={10 ** ((tp - margin) / 20):.4f}:attack=1:release=50:level=disabled"
            )
            cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", af, "-ar", str(SR), str(norm)]
            subprocess.run(cmd, check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(norm), *audio, str(aac)], check=True)
            got, peak = loudness(aac)
            if peak > tp:
                margin += peak - tp + 0.1
            elif got < lufs - 0.2:
                gain += lufs - got
            else:
                break
        lst = Path(td) / "frames.txt"
        lines = []
        for s in segs:
            for f in range(s["first"], s["last"] + 1):
                p = wp(s["dir"]) / f"{s['shot']}_{f:04d}.png"
                lines.append(f"file '{p.as_posix()}'\nduration {1 / fps:.6f}")
        lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = wp(sp["out"])
        out.parent.mkdir(parents=True, exist_ok=True)
        video = ["-c:v", "libx264", "-preset", "slow", "-crf", "14"]
        if pv:
            k = pv.get("kbps", 1100)
            scale = f"scale=-2:{pv.get('height', 720)}:flags=lanczos"
            video = ["-vf", scale, "-c:v", "libx264", "-preset", "slow"]
            video += ["-b:v", f"{k}k", "-maxrate", f"{int(k * 1.3)}k", "-bufsize", f"{2 * k}k"]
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
                str(aac),
                "-r",
                str(fps),
                *video,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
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
