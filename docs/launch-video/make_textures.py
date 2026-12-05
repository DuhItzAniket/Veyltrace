"""Screen textures for the film (system Python with Pillow; not part of the uv workspace).

    VT_FONT=<path to Inter> python make_textures.py <out_dir>

``VT_FONT`` is the Inter typeface, e.g. Blender's copy: ``<Blender>/<version>/datafiles/fonts/Inter.woff2``.

* ``console_placeholder.png``: a clean stand-in for the desktop app's verdict view, drawn here in
  the console's light theme. It holds no run ids, hashes, tokens, emails or personal data, and no
  scores or other numbers: only labels the console really uses and the trial results the film shows
  (Causentra's arches in shot 7). The final render replaces it with the polished Phase 3 screenshot.
"""

import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BG = (246, 248, 247)
SURFACE = (255, 255, 255)
BORDER = (223, 228, 225)
TEXT = (20, 25, 24)
MUTED = (86, 96, 92)
GREEN = (0, 174, 66)
GREEN_STRONG = (0, 135, 58)
GREEN_WEAK = (229, 246, 235)
BAD = (192, 38, 45)
BAD_WEAK = (253, 236, 236)

# Trial results per candidate, as the arches show them in shot 7 (T1-T4 are mandatory; "-" = not
# applicable, omitted as the console omits it). From the console's synth-ai-record fixture, the
# case the film follows; the final render shows that fixture's real verdict view instead.
TRIALS = {
    "checkout": "PPPPPF-PP-",
    "frontend": "FPPPFF-UP-",
    "recommend": "FUPPFF-FP-",
}


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.environ["VT_FONT"], size)


def logo(d: ImageDraw.ImageDraw, x: float, y: float, s: float) -> None:
    """console/public/favicon.svg at size s."""
    k = s / 32
    d.rounded_rectangle((x, y, x + s, y + s), radius=8 * k, fill=GREEN)
    pts = [(x + 8.5 * k, y + 9.5 * k), (x + 16 * k, y + 22.5 * k), (x + 23.5 * k, y + 9.5 * k)]
    d.line(pts, fill="white", width=max(2, round(2.6 * k)), joint="curve")
    for (cx, cy), r in zip(pts, (2.3, 3.4, 2.3), strict=True):
        d.ellipse((cx - r * k, cy - r * k, cx + r * k, cy + r * k), fill="white")


def dashed_box(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], col: tuple[int, int, int]) -> None:
    """The console's untestable badge has a dashed border (styles.css ``.badge.untestable``)."""
    x0, y0, x1, y1 = box
    for a in range(x0 + 6, x1 - 6, 10):
        d.line((a, y0, min(a + 5, x1 - 6), y0), fill=col, width=2)
        d.line((a, y1, min(a + 5, x1 - 6), y1), fill=col, width=2)
    for b in range(y0 + 6, y1 - 6, 10):
        d.line((x0, b, x0, min(b + 5, y1 - 6)), fill=col, width=2)
        d.line((x1, b, x1, min(b + 5, y1 - 6)), fill=col, width=2)


def chip(d: ImageDraw.ImageDraw, x: int, y: int, label: str, state: str) -> int:
    """One trial badge as Verdict.tsx draws it: a shape (filled dot, cross, hollow dot) then the label."""
    f = font(24)
    w = int(d.textlength(label, font=f)) + 50
    fill, out, shape, col = {
        "P": (SURFACE, BORDER, GREEN_STRONG, TEXT),
        "F": (BAD_WEAK, BAD, BAD, BAD),
        "U": (SURFACE, MUTED, MUTED, MUTED),
    }[state]
    if state == "U":
        d.rounded_rectangle((x, y, x + w, y + 40), radius=8, fill=fill)
        dashed_box(d, (x, y, x + w, y + 40), out)
        # Inter has no white-circle glyph: draw the hollow dot, small and clear of the label
        d.ellipse((x + 13, y + 15, x + 23, y + 25), outline=shape, width=2)
    else:
        d.rounded_rectangle((x, y, x + w, y + 40), radius=8, fill=fill, outline=out, width=2)
        d.text((x + 12, y + 20), {"P": "\u2022", "F": "\u00d7"}[state], font=f, fill=shape, anchor="lm")
    d.text((x + 36, y + 20), label, font=f, fill=col, anchor="lm")
    return w + 10


def console_placeholder(out: Path, w: int = 2560, h: int = 1600) -> None:
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    # header
    d.rectangle((0, 0, w, 110), fill=SURFACE)
    d.line((0, 110, w, 110), fill=BORDER, width=2)
    logo(d, 60, 30, 52)
    d.text((132, 56), "Veyltrace", font=font(36), fill=TEXT, anchor="lm")
    d.text((312, 58), "console", font=font(28), fill=MUTED, anchor="lm")
    tx = 480
    for i, t in enumerate(("Cases", "Live", "Connection")):
        if i == 0:
            d.rounded_rectangle((tx - 16, 30, tx + 120, 84), radius=10, fill=GREEN_WEAK)
        d.text((tx, 57), t, font=font(30), fill=GREEN_STRONG if i == 0 else MUTED, anchor="lm")
        tx += 190
    # verdict card
    x0, x1 = 110, w - 110
    y = 170
    # the headline is drawn large: the film reads it from a wide shot (shot 9)
    d.rounded_rectangle((x0, y, x1, y + 340), radius=18, fill=SURFACE, outline=BORDER, width=2)
    d.rectangle((x0, y + 8, x0 + 12, y + 332), fill=GREEN)
    d.ellipse((x0 + 60, y + 60, x0 + 180, y + 180), outline=GREEN, width=10)
    d.line([(x0 + 90, y + 122), (x0 + 114, y + 146), (x0 + 152, y + 98)], fill=GREEN, width=12, joint="curve")
    d.text((x0 + 220, y + 100), "CONFIRMED", font=font(104), fill=TEXT, anchor="lm")
    d.text((x0 + 220, y + 200), "Root cause: checkout", font=font(60), fill=TEXT, anchor="lm")
    d.text(
        (x0 + 220, y + 282),
        "All mandatory trials passed for checkout (T1, T2, T3, T4)",
        font=font(32),
        fill=MUTED,
        anchor="lm",
    )
    # candidate set
    y += 380
    d.rounded_rectangle((x0, y, x1, y + 160), radius=18, fill=SURFACE, outline=BORDER, width=2)
    d.text((x0 + 50, y + 50), "Candidate set", font=font(36), fill=TEXT, anchor="lm")
    d.rounded_rectangle(
        (x0 + 50, y + 90, x0 + 250, y + 136), radius=10, fill=GREEN_WEAK, outline=GREEN, width=2
    )
    d.text((x0 + 150, y + 113), "checkout", font=font(28), fill=GREEN_STRONG, anchor="mm")
    # ranked candidates
    y += 200
    d.rounded_rectangle((x0, y, x1, h - 80), radius=18, fill=SURFACE, outline=BORDER, width=2)
    d.text((x0 + 50, y + 50), "Ranked candidates", font=font(36), fill=TEXT, anchor="lm")
    d.text((x0 + 50, y + 110), "CANDIDATE", font=font(24), fill=MUTED, anchor="lm")
    d.text((x0 + 420, y + 110), "TRIALS", font=font(24), fill=MUTED, anchor="lm")
    ry = y + 150
    for i, (name, res) in enumerate(TRIALS.items()):
        if i == 0:
            d.rectangle((x0 + 20, ry - 6, x1 - 20, ry + 90), fill=(240, 249, 243))
        d.text((x0 + 50, ry + 42), name, font=font(34), fill=TEXT, anchor="lm")
        cx = x0 + 420
        for k, st in enumerate(res):
            if st == "-":
                continue
            label = f"T{k + 1} " + {"P": "pass", "F": "fail", "U": "untestable"}[st]
            cx += chip(d, cx, ry + 22, label, st)
        ry += 110
    im.save(out)


if __name__ == "__main__":
    if not os.path.isfile(os.environ.get("VT_FONT", "")):
        sys.exit("set VT_FONT to the Inter typeface (e.g. Blender's datafiles/fonts/Inter.woff2)")
    d = Path(sys.argv[1])
    d.mkdir(parents=True, exist_ok=True)
    console_placeholder(d / "console_placeholder.png")
    print("ok", d)
