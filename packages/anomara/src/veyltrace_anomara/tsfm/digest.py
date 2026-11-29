"""Print `tsfm.weights_sha256` of a local weights file or folder (03-anomara §3.9).

Usage: `uv run python -m veyltrace_anomara.tsfm.digest <weights path>`. A helper for setting up the
config, not part of a run.
"""

from __future__ import annotations

import sys
from pathlib import Path

from veyltrace_anomara.tsfm.plugin import weights_digest
from veyltrace_core.errors import ConfigError

__all__ = ["main"]


def main(argv: list[str]) -> int:
    """Exit 0 and print the digest; 2 on a usage error, 4 when the path is not a file or folder."""
    if len(argv) != 1:
        sys.stderr.write("usage: python -m veyltrace_anomara.tsfm.digest <weights path>\n")
        return 2
    try:
        sys.stdout.write(weights_digest(Path(argv[0])) + "\n")
    except ConfigError as exc:
        sys.stderr.write(f"{exc}\n")
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
