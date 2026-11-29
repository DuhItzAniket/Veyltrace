"""Build the VeylLab release layout in a local staging folder (05 §10 release build, §12; X-14).

    uv run python lab/release.py --dataset veyllab-ob [--version 1.0.0] [--date YYYY-MM-DD] [ID ...]

Reads the validated answer keys under ``lab/captures/answer_keys/``, the packaged captures under
``${VEYLTRACE_DATA}/veyllab/<dataset>/`` (run ``lab/package.py`` first) and each capture's
orchestrator.json, and writes ``lab/captures/release/<dataset>-<version>/``. Nothing is uploaded:
publishing to Zenodo or Hugging Face is a manual step after review.

Exit codes: 0 built; 1 built, but a case was left out by conversion or the leak scan; 2 usage error
(no validated case, a case not packaged, or an output folder inside the git work tree outside
lab/captures/).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import date as Date
from pathlib import Path

from vlab import CAPTURES_DIR
from vlab import release as rel

from veyltrace_core.config import data_root, resolve_config, section_sha256


def _code_commit() -> str | None:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, cwd=rel.REPO_DIR
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, check=True, cwd=rel.REPO_DIR
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return f"{head}{'+dirty' if dirty else ''}"


def _out_allowed(out: Path) -> bool:
    """Release bundles are never committed (lab/AGENTS.md): inside a git work tree they may only go
    under the git-ignored lab/captures/."""
    if out.is_relative_to(CAPTURES_DIR.resolve()):
        return True
    return not any((p / ".git").exists() for p in (out, *out.parents))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lab/release.py", description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--date", default=None, help="datePublished (default: today)")
    ap.add_argument("--url", default=None, help="hosting record URL (Zenodo); empty in a draft")
    ap.add_argument(
        "--captures", type=Path, default=CAPTURES_DIR, help="folder with answer_keys/ and captures"
    )
    ap.add_argument("--data-root", type=Path, default=None, help="default: $VEYLTRACE_DATA")
    ap.add_argument(
        "--config-dir", type=Path, default=rel.REPO_DIR / "config", help="for Infralume's converter"
    )
    ap.add_argument(
        "--out", type=Path, default=None, help="default: lab/captures/release/<dataset>-<version>"
    )
    ap.add_argument("ids", nargs="*", help="capture or case ids (default: every validated case)")
    args = ap.parse_args(argv)

    out = (args.out or rel.RELEASE_DIR / f"{args.dataset}-{args.version}").resolve()
    if not _out_allowed(out):
        print(
            f"release: {out} is inside a git work tree; use lab/captures/ or a folder outside it",
            file=sys.stderr,
        )
        return 2
    root = args.data_root.resolve() if args.data_root else data_root()
    captures = args.captures.resolve()
    cases, problems = rel.select_cases(captures, root, args.dataset, args.ids)
    for problem in problems:
        print(f"release: {problem}", file=sys.stderr)
    if problems:
        return 2
    if not cases:
        print(f"release: no validated {args.dataset} case under {captures}", file=sys.stderr)
        return 2
    resolved = resolve_config({}, config_dir=args.config_dir.resolve(), ai_mode="off")
    attempts_path = captures / "attempts.jsonl"
    attempts = (
        [json.loads(x) for x in attempts_path.read_text(encoding="utf-8").splitlines() if x.strip()]
        if attempts_path.is_file()
        else []
    )
    report = rel.build(
        cases,
        out,
        dataset=args.dataset,
        version=args.version,
        date=args.date or Date.today().isoformat(),
        settings=resolved.engine("infralume"),
        attempts=attempts,
        url=args.url,
        provenance=rel.provenance(section_sha256(resolved, "infralume"), _code_commit()),
    )
    for capture_id, reasons in sorted(report.rejected.items()):
        print(f"release: {capture_id} left out:", file=sys.stderr)
        for reason in reasons[:20]:
            print(f"  {reason}", file=sys.stderr)
    print(f"release: {len(report.cases)} cases, {report.files} files, {report.bytes} bytes -> {out}")
    for blocker in report.blockers:
        print(f"release: draft, not publishable: {blocker}")
    return 1 if report.rejected else 0


if __name__ == "__main__":
    sys.exit(main())
