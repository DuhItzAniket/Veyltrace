"""Write the build stamp a bundled install reports as its code commit (core `pipeline.build_stamp`).

Usage: `uv run python scripts/stamp_build_commit.py [--out PATH] [--require-clean]`

Run it in the checkout the bundle is built from, before building the core wheel. It writes the
value `code_commit()` gives for this tree: the HEAD sha when the tree is clean, else
`<sha>+dirty.<hex>`, so a bundle reports clean only when it was built from a clean tree. The default
target `packages/core/src/veyltrace_core/_build_commit` is git-ignored (it must not dirty the tree)
and shipped in the wheel through hatch `artifacts`.

Exit codes: 0 written; 1 not a git checkout, or `--require-clean` and the tree is dirty.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "packages" / "core" / "src" / "veyltrace_core" / "_build_commit"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="stamp file to write")
    ap.add_argument("--require-clean", action="store_true", help="fail instead of stamping a dirty tree")
    args = ap.parse_args(argv)
    from veyltrace_core.pipeline import code_commit

    commit, dirty = code_commit(ROOT, stamp=False)
    if commit.startswith("unknown"):
        print("error: not a git checkout (or git is missing); nothing to stamp", file=sys.stderr)
        return 1
    if dirty and args.require_clean:
        print(f"error: the tree is dirty ({commit}); commit first or drop --require-clean", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((commit + "\n").encode("ascii"))
    print(f"{out}: {commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
