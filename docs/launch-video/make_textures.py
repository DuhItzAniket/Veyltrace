"""Screen textures for the film (system Python with Pillow; not part of the uv workspace).

    python make_textures.py <console_screenshot.png> <out_dir>

* ``laptop_console.png`` crops a console screenshot (the repo's docs/images/console-run.png now, the
  polished Phase 3 shot for the final render) to the laptop's 16:10 screen.
"""

import sys
from pathlib import Path

from PIL import Image


def laptop(src: Path, out: Path, aspect: float = 16 / 10) -> None:
    im = Image.open(src).convert("RGB")
    w, _ = im.size
    im.crop((0, 0, w, round(w / aspect))).save(out)


if __name__ == "__main__":
    c, d = (Path(a) for a in sys.argv[1:3])
    d.mkdir(parents=True, exist_ok=True)
    laptop(c, d / "laptop_console.png")
    print("ok", d)
