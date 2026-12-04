"""Exposure check for frames rendered with VT_BGKEY=1 (the page painted magenta).

    python exposure_check.py <frame.png> [...]

Reports, for the objects only (magenta page and its shadows excluded): the share of clipped
pixels (any channel >= 250), the luma percentiles, and a coarse waveform-style histogram. Rule of
thumb used for the film: white clip < 0.5%, p99 luma <= 245 (emissive greens may clip a channel).
"""

import sys

from PIL import Image


def check(path: str) -> None:
    im = Image.open(path).convert("RGB")
    px = list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())
    lum, clipped, white, n = [], 0, 0, 0
    for r, g, b in px:
        if r > 2 * g + 20 and b > 2 * g + 20:  # page (magenta) or its shadow
            continue
        n += 1
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        lum.append(y)
        if max(r, g, b) >= 250:
            clipped += 1  # includes saturated emissive greens (lit panels), which are highlights
        if min(r, g, b) >= 248:
            white += 1  # blown-out white: detail lost
    if not n:
        print(path, "no object pixels")
        return
    lum.sort()

    def pct(q: float) -> float:
        return lum[min(int(q * n), n - 1)]

    hist = [0] * 8
    for y in lum:
        hist[min(int(y // 32), 7)] += 1
    bars = " ".join(f"{h * 100 / n:4.1f}" for h in hist)
    print(
        f"{path}: objects {n * 100 / len(px):.1f}% of frame, any-channel clip {clipped * 100 / n:.2f}%, "
        f"white clip {white * 100 / n:.2f}%, "
        f"luma p5 {pct(0.05):.0f} p50 {pct(0.5):.0f} p95 {pct(0.95):.0f} p99 {pct(0.99):.0f}"
    )
    print(f"   luma histogram (0-255 in 8 bins, %): {bars}")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        check(a)
