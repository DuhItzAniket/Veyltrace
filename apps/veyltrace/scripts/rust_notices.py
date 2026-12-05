"""Collect the licence notices of the Rust crates compiled into the Veyltrace app (#685).

  uv run --no-project python apps/veyltrace/scripts/rust_notices.py            # write the file
  uv run --no-project python apps/veyltrace/scripts/rust_notices.py --check    # Cargo.lock changed?
  uv run --no-project python apps/veyltrace/scripts/rust_notices.py --check --full

Writes `apps/veyltrace/THIRD_PARTY_RUST.txt`, which the desktop bundle installs next to the app
(scripts/build_runtime.py's bundle overlay) and the phone apps carry in their web content
(scripts/mobile_web.mjs). NOTICE §3 and §4 point at it.

What it reads: `cargo metadata --locked --filter-platform <triple>` for every target the app ships
for (`TARGETS`), and each crate's source in the cargo registry. From the app crate it follows
normal dependencies only: dev-dependencies (tests) and build-dependencies (build scripts, run on
the build machine) never reach the executable. Procedural macros run in the compiler, not in the
app; they and what only they use are listed by name and licence in a section of their own, without
their texts. Every other crate is listed with its version, licence expression (SPDX, as the crate
declares it), repository and the targets it is built for, and every licence file in its source
folder (`LICENSE*`, `LICENCE*`, `COPYING*`, `NOTICE*`, `UNLICENSE`, plus the `license-file` the
crate names) is copied in; identical texts are printed once with the crates that ship them. A
crate with no licence file is listed with its expression only: no text is invented.

The file starts with the SHA-256 of `src-tauri/Cargo.lock`. `--check` compares it with the current
lock file and fails when they differ (no cargo needed, so CI can run it); `--check --full` also
regenerates the file in memory and compares it byte for byte. Output is sorted and has no dates,
so the same lock file gives the same bytes.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP = Path(__file__).resolve().parent.parent
TAURI = APP / "src-tauri"
LOCK = TAURI / "Cargo.lock"
OUT = APP / "THIRD_PARTY_RUST.txt"
ROOT_PACKAGE = "veyltrace-app"

# The targets the app ships for (README, "Building"): Windows, Linux and macOS desktops, Android
# and iOS phones. x86_64-apple-darwin builds the same crates as aarch64-apple-darwin.
TARGETS = (
    "x86_64-pc-windows-msvc",
    "x86_64-unknown-linux-gnu",
    "aarch64-apple-darwin",
    "aarch64-linux-android",
    "aarch64-apple-ios",
)
LICENCE_PREFIXES = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "UNLICENSE", "COPYRIGHT")
LOCK_LINE = "Cargo.lock sha256: "


@dataclass
class Crate:
    name: str
    version: str
    licence: str
    repository: str
    source_dir: Path | None
    licence_file: str | None
    targets: set[str] = field(default_factory=set)
    proc_macro_only: bool = True


#: The app's own entry in Cargo.lock: its version changes at every release, not the crates' notices.
OWN_VERSION = re.compile(rb'(\[\[package\]\]\nname = "veyltrace-app"\nversion = )"[^"\n]*"')


def lock_digest(lock: Path = LOCK) -> str:
    # Line endings normalised: a Windows checkout with autocrlf has the same lock as Linux. The
    # app's own version is left out, so a release's version bump does not fail `--check` (#685 review).
    text = lock.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(OWN_VERSION.sub(rb'\1"*"', text)).hexdigest()


def cargo_metadata(target: str) -> dict[str, Any]:
    out = subprocess.run(
        [
            "cargo",
            "metadata",
            "--format-version",
            "1",
            "--locked",
            "--filter-platform",
            target,
            "--manifest-path",
            str(TAURI / "Cargo.toml"),
        ],
        check=True,
        capture_output=True,
    )
    return json.loads(out.stdout.decode("utf-8"))


def is_proc_macro(package: dict[str, Any]) -> bool:
    return any("proc-macro" in t.get("kind", []) for t in package.get("targets", []))


def shipped(metadata: dict[str, Any]) -> dict[str, bool]:
    """Package ids reachable from the app over normal dependencies, mapped to True when they are
    reached only through a procedural macro (compile time), False when they reach the binary."""
    packages = {p["id"]: p for p in metadata["packages"]}
    nodes = {n["id"]: n for n in metadata["resolve"]["nodes"]}
    root = next(p["id"] for p in metadata["packages"] if p["name"] == ROOT_PACKAGE and p["source"] is None)
    reached: dict[str, bool] = {}
    # (id, compile_time): compile_time once the path went through a proc macro.
    stack: list[tuple[str, bool]] = [(root, False)]
    while stack:
        pkg_id, through_macro = stack.pop()
        compile_time = through_macro or (pkg_id != root and is_proc_macro(packages[pkg_id]))
        if pkg_id in reached and (reached[pkg_id] is False or compile_time):
            continue  # already seen as shipped, or this path is no better
        reached[pkg_id] = compile_time
        for dep in nodes[pkg_id]["deps"]:
            kinds = {k.get("kind") for k in dep.get("dep_kinds", [])}
            if None in kinds:  # a normal dependency (not dev, not build) on this target
                stack.append((dep["pkg"], compile_time))
    reached.pop(root)
    return reached


def collect(metadatas: dict[str, dict[str, Any]]) -> list[Crate]:
    crates: dict[tuple[str, str], Crate] = {}
    for target, metadata in metadatas.items():
        packages = {p["id"]: p for p in metadata["packages"]}
        for pkg_id, compile_time in shipped(metadata).items():
            p = packages[pkg_id]
            key = (p["name"], p["version"])
            crate = crates.get(key)
            if crate is None:
                crate = Crate(
                    name=p["name"],
                    version=p["version"],
                    licence=p.get("license") or "",
                    repository=p.get("repository") or "",
                    source_dir=Path(p["manifest_path"]).parent if p.get("manifest_path") else None,
                    licence_file=p.get("license_file"),
                )
                crates[key] = crate
            crate.targets.add(target)
            crate.proc_macro_only = crate.proc_macro_only and compile_time
    return sorted(crates.values(), key=crate_order)


def crate_order(crate: Crate) -> tuple[Any, ...]:
    return (crate.name.lower(), crate.name, version_key(crate.version))


def version_key(version: str) -> tuple[Any, ...]:
    core = version.split("+", maxsplit=1)[0].split("-", maxsplit=1)[0]
    return (*(int(x) if x.isdigit() else x for x in core.split(".")), version)


def licence_files(crate: Crate) -> list[tuple[str, str]]:
    """(file name, text) of every licence file in the crate's source folder."""
    if crate.source_dir is None or not crate.source_dir.is_dir():
        return []
    paths: dict[str, Path] = {}
    for path in crate.source_dir.iterdir():
        if path.is_file() and path.name.upper().startswith(LICENCE_PREFIXES):
            paths[path.name] = path
    if crate.licence_file:
        named = (crate.source_dir / crate.licence_file).resolve()
        if named.is_file() and named.is_relative_to(crate.source_dir.resolve()):
            paths[named.relative_to(crate.source_dir.resolve()).as_posix()] = named
    return [(name, normalise(paths[name].read_bytes())) for name in sorted(paths, key=str.lower)]


def normalise(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.strip("\n").split("\n")) + "\n"


def label(crate: Crate) -> str:
    return f"{crate.name} {crate.version}"


def row(crate: Crate) -> str:
    return f"{label(crate)} | {crate.licence or '(none declared)'} | {crate.repository or '-'}"


def render(crates: list[Crate], digest: str, read_files: Any = licence_files) -> str:
    crates = sorted(crates, key=crate_order)
    shipped_crates = [c for c in crates if not c.proc_macro_only]
    compile_only = [c for c in crates if c.proc_macro_only]
    # Texts that differ only in spacing and line breaks (the same Apache-2.0 or MIT text, wrapped
    # differently) are printed once: the first crate's copy, in sorted order.
    texts: dict[str, list[str]] = defaultdict(list)  # text -> ["crate version (file)"]
    first: dict[str, str] = {}  # spacing-free key -> the text printed for it
    without: list[Crate] = []
    for crate in shipped_crates:
        files = read_files(crate)
        if not files:
            without.append(crate)
        for name, text in files:
            shown = first.setdefault(" ".join(text.split()), text)
            texts[shown].append(f"{label(crate)} ({name})")

    lines = [
        "Veyltrace app: licences of the Rust crates compiled into it",
        "=" * 59,
        "",
        "Generated by apps/veyltrace/scripts/rust_notices.py from apps/veyltrace/src-tauri/Cargo.lock;",
        "do not edit by hand. Each crate keeps its own licence. The Veyltrace code itself is under the",
        "Apache License 2.0 (LICENSE, NOTICE).",
        "",
        f"{LOCK_LINE}{digest}",
        f"Targets: {', '.join(TARGETS)}",
        f"Crates in the app: {len(shipped_crates)}; licence texts: {len(texts)} distinct;",
        f"crates without a licence file: {len(without)}; "
        f"compile-time only (procedural macros): {len(compile_only)}.",
        "",
        "",
        "1. Crates",
        "--------",
        "",
        "name version | licence (SPDX, as declared) | repository | targets (all five unless named)",
        "",
    ]
    every = set(TARGETS)
    for crate in shipped_crates:
        where = "" if crate.targets == every else " | " + ", ".join(t for t in TARGETS if t in crate.targets)
        lines.append(row(crate) + where)
    lines += ["", "", "2. Crates without a licence file in their source", "-" * 47, ""]
    if without:
        lines.append("These crates declare a licence but ship no licence file; only the expression is known.")
        lines.append("")
        lines += [row(c) for c in without]
    else:
        lines.append("None.")
    lines += [
        "",
        "",
        "3. Compile-time only",
        "-" * 20,
        "",
        "Procedural macros, and crates only they use, run in the compiler while the app is built;",
        "their code is not in the app. Listed for completeness, without their texts.",
        "",
    ]
    lines += [row(c) for c in compile_only]
    lines += ["", "", "4. Licence texts", "-" * 16, ""]
    for text, owners in sorted(texts.items(), key=lambda kv: (sorted(kv[1])[0].lower(), kv[0])):
        lines.append("=" * 100)
        lines.append("Shipped by: " + "; ".join(sorted(owners, key=str.lower)))
        lines.append("-" * 100)
        lines.append(text.rstrip("\n"))
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def recorded_digest(text: str) -> str | None:
    for line in text.splitlines()[:20]:
        if line.startswith(LOCK_LINE):
            return line[len(LOCK_LINE) :].strip()
    return None


def generate() -> str:
    metadatas = {target: cargo_metadata(target) for target in TARGETS}
    return render(collect(metadatas), lock_digest())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail when Cargo.lock changed since")
    parser.add_argument("--full", action="store_true", help="with --check: regenerate and compare the bytes")
    args = parser.parse_args(argv)
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if recorded_digest(current) != lock_digest():
            print(
                f"{OUT.name} was written for another Cargo.lock. Run: "
                "uv run --no-project python apps/veyltrace/scripts/rust_notices.py",
                file=sys.stderr,
            )
            return 1
        if args.full and generate() != current:
            stale = f"{OUT.name} differs from what Cargo.lock and the registry give; regenerate it."
            print(stale, file=sys.stderr)
            return 1
        print(f"{OUT.name} matches Cargo.lock")
        return 0
    text = generate()
    OUT.write_bytes(text.encode("utf-8"))
    print(f"wrote {OUT.relative_to(APP.parent.parent).as_posix()}: {len(text.encode('utf-8')) / 1e3:.0f} kB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
