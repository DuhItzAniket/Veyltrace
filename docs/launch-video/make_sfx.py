"""Synthesised sound cues for the film (self-made, so no licence questions). System Python + numpy.

    python make_sfx.py <out_dir>

Every cue is built from sine partials, filtered noise and envelopes; the tonal ones sit in C major so
they agree with the score. 48 kHz, 24-bit mono WAV.
"""

import sys
import wave
from pathlib import Path

import numpy as np

SR = 48000
RNG = np.random.default_rng(685)  # fixed seed: the same files every run


def env(n: int, a: float, d: float) -> np.ndarray:
    """Attack (s) then exponential decay with time constant d (s)."""
    t = np.arange(n) / SR
    e = np.exp(-np.maximum(t - a, 0) / d)
    att = np.clip(t / max(a, 1e-4), 0, 1)
    return e * att


def bell(
    f0: float, dur: float = 1.2, partials: tuple[float, ...] = (1, 2.0, 3.01, 4.2), decay: float = 0.35
) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    for i, p in enumerate(partials):
        y += np.sin(2 * np.pi * f0 * p * t) * env(n, 0.003, decay / (1 + i * 0.7)) / (1 + i)
    return y


def noise_sweep(dur: float, f_a: float, f_b: float, peak: float = 0.5) -> np.ndarray:
    """A whoosh: noise through a resonant band-pass whose centre glides from f_a to f_b."""
    n = int(dur * SR)
    x = RNG.standard_normal(n)
    fc = np.geomspace(f_a, f_b, n)
    y = np.zeros(n)
    y1 = y2 = 0.0
    q = 2.5
    for i in range(n):  # simple state-variable band-pass
        f = 2 * np.sin(np.pi * fc[i] / SR)
        hp = x[i] - y1 * (1 / q) - y2
        y1 += f * hp
        y2 += f * y1
        y[i] = y1
    shape = np.sin(np.linspace(0, np.pi, n)) ** 1.5
    y *= shape
    return y / (np.abs(y).max() + 1e-9) * peak


def thud(f0: float = 90, dur: float = 0.35) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = f0 * (1 + 1.5 * np.exp(-t / 0.02))
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * env(n, 0.002, 0.08)


def tick(dur: float = 0.06) -> np.ndarray:
    n = int(dur * SR)
    return RNG.standard_normal(n) * env(n, 0.0005, 0.006) * 0.6


def sputter(dur: float = 0.9) -> np.ndarray:
    """An electrical flicker: bursts of buzzing at uneven gaps (the fault)."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    buzz = np.sign(np.sin(2 * np.pi * 120 * t)) * 0.3 + RNG.standard_normal(n) * 0.25
    gate = np.zeros(n)
    for s, length in ((0.0, 0.05), (0.09, 0.03), (0.16, 0.08), (0.3, 0.04), (0.42, 0.12), (0.62, 0.05)):
        a, b = int(s * SR), int((s + length) * SR)
        gate[a:b] = 1.0
    k = np.ones(200) / 200
    return np.convolve(buzz * gate, k, mode="same") * 1.8


def chord(freqs: tuple[float, ...], dur: float = 2.4) -> np.ndarray:
    y = sum(bell(f, dur, decay=0.9) for f in freqs)
    return y / len(freqs) * 1.6


def boing(dur: float = 0.35, f_a: float = 300, f_b: float = 700) -> np.ndarray:
    n = int(dur * SR)
    f = np.geomspace(f_a, f_b, n)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * env(n, 0.005, 0.09) * 0.6


def hm(dur: float = 0.7) -> np.ndarray:
    """A soft, questioning glass tone: a sine that dips a whole tone, with a slow vibrato."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = np.geomspace(A5, G5, n) * (1 + 0.006 * np.sin(2 * np.pi * 5.5 * t))
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = (np.sin(ph) + 0.25 * np.sin(2 * ph)) * env(n, 0.08, 0.25)
    return y * 0.35


def mix(*parts: np.ndarray) -> np.ndarray:
    """Sum cues of different lengths (zero-padded)."""
    n = max(len(p) for p in parts)
    out = np.zeros(n)
    for p in parts:
        out[: len(p)] += p
    return out


C5, D5, E5, G5, A5, C6 = 523.25, 587.33, 659.25, 783.99, 880.0, 1046.5

CUES = {
    "alert_ping": lambda: bell(A5, 0.9, decay=0.25) * 0.7,
    "sputter": sputter,
    "catch": lambda: mix(bell(E5, 1.0, decay=0.3) * 0.5, boing(0.25, 400, 900) * 0.4),
    "whoosh_up": lambda: noise_sweep(1.1, 300, 4000, 0.6),
    "whoosh_soft": lambda: noise_sweep(0.9, 1500, 400, 0.35),
    "hop": lambda: boing(0.3, 280, 620),
    "land": lambda: mix(thud(140, 0.25) * 0.6, tick() * 0.4),
    "trial_pass": lambda: bell(G5, 0.6, decay=0.15) * 0.45,
    "trial_fail": lambda: thud(110, 0.3) * 0.7,
    "trial_untestable": lambda: tick(0.05) * 0.5,
    "gate_open": lambda: mix(thud(60, 1.2) * 0.5, noise_sweep(1.2, 120, 400, 0.15)),
    "confirm_chord": lambda: chord((C5, E5, G5, C6)),
    "logo_pop": lambda: mix(bell(C6, 1.6, decay=0.5) * 0.5, bell(G5, 1.6, decay=0.6) * 0.3),
    "shimmer": lambda: sum(
        bell(f, 1.5, decay=0.4) * (0.25 / (i + 1)) for i, f in enumerate((C6, 1318.5, 1568.0))
    ),
    # Signalyth's rings: one chime per level, rising up the C major scale
    **{
        f"chime{k}": (lambda f=f: bell(f, 0.7, decay=0.18) * 0.4)
        for k, f in enumerate((C5, D5, E5, G5, A5, C6))
    },
    "clack": lambda: mix(tick(0.04) * 0.8, thud(420, 0.08) * 0.35),  # the loom's shuttle
    "hm": hm,  # Relentra's soft, glassy "hm" as it proposes
}


def write(path: Path, y: np.ndarray) -> None:
    y = y / max(np.abs(y).max(), 1e-9) * 0.89  # -1 dBFS peak; the mix sets the levels
    pcm = (y * (2**23 - 1)).astype(np.int32)
    b = bytearray()
    for v in pcm:
        b += int(v).to_bytes(4, "little", signed=True)[:3]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(SR)
        w.writeframes(bytes(b))


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name, fn in CUES.items():
        write(out / f"{name}.wav", fn())
    print("ok", len(CUES), out)
