"""Build the engine runtime the desktop app bundles (apps/veyltrace/README.md, #679).

  uv run python apps/veyltrace/scripts/build_runtime.py [--target <rust triple>]

Writes `apps/veyltrace/src-tauri/resources/runtime-<triple>/` (gitignored):

  python/      python-build-standalone CPython 3.12.13 (pinned release, sha256-verified), with the
               locked third-party wheels (`uv export --frozen --no-dev`) and the workspace packages
               (`uv build`) installed into its own site-packages. veyltrace-bench stays out: bench
               code and answer keys never enter the engine runtime (AGENTS Never 5).
  config/      the checkout's config/, byte for byte, so config hashes match a checkout's.
  BUILD.json   what was built: the code commit as core's `code_commit()` reports it (a bare sha
               only for a clean tree), the CPython archive and its sha256, every installed version.
  THIRD_PARTY_NOTICES.txt
               the licence texts the runtime redistributes: CPython's LICENSE.txt (with the
               notices of the libraries CPython links) and, for every installed third-party
               distribution, its name, version, declared licence and every licence file in its
               dist-info. The build fails if a third-party distribution ships no licence text.

and `apps/veyltrace/src-tauri/tauri.bundle.json`, the `tauri build --config` overlay that maps the
runtime to `py/`, the console build to `console/` and the Rust crates' notices
(`THIRD_PARTY_RUST.txt`, scripts/rust_notices.py) into the bundle.

Why not PyInstaller: the pipeline finds engines, rankers, trials and predicates through dist-info
entry points, env_info reads dist versions and the contracts package ships its schemas as data
files. A plain interpreter with real installs keeps all of that working with no hooks.

The runtime is built for the machine it runs on (wheels and a smoke test need the target's own
interpreter): Windows here, Linux in WSL, macOS on a Mac.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

APP = Path(__file__).resolve().parent.parent
ROOT = APP.parent.parent
TAURI = APP / "src-tauri"
CACHE = APP / ".cache"

# python-build-standalone release and CPython version (the one `uv python install 3.12.13` uses).
PBS_RELEASE = "20260807"
PYTHON_VERSION = "3.12.13"
PBS_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{name}"
# sha256 of each install_only_stripped archive, copied from the release's SHA256SUMS file.
PBS_SHA256 = {
    "x86_64-pc-windows-msvc": "18bcc65b17921806b72cdc88bcf000bf67a2c99a8fc381fe1629f2b9ba56858d",
    "aarch64-pc-windows-msvc": "07bd1b23b9193e778a7ddb031f5dc3b12a73d47990064126d97b46fc4f64c40f",
    "x86_64-unknown-linux-gnu": "506191be3ee7bd190a8834dcdc1b3bc70aab50608deccc711935aa007239cabd",
    "aarch64-unknown-linux-gnu": "11e713ae1f969385907a76533cc554f6b2e3f1a84896009f91c3fc871034a170",
    "x86_64-apple-darwin": "127053f1736f721e391ddb46f07585d05756e15bb8d757d3bbc0519738998ba1",
    "aarch64-apple-darwin": "25baa97c65b3f0aa90e21131b4f9e80aef8899e8144006db8a9d2c1ab9e807e3",
}
# Workspace members that never ship in the app.
EXCLUDED_PACKAGES = ("veyltrace-bench",)
# The engine entry points the smoke test must find (02 §3: ten engines).
ENGINE_GROUP = "veyltrace.engines"
ENGINE_COUNT = 10

# Stdlib parts nothing in the engine imports: tests, IDLE, Tk and pip's bootstrap.
STDLIB_PRUNE = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "turtle.py")
# Inside site-packages: package test suites, C/C++ headers and link-time-only files.
SITE_PRUNE_DIRS = ("tests", "include")
SITE_PRUNE_SUFFIXES = (".pxd", ".pyx", ".pyi", ".h", ".hpp", ".lib", ".pdb", ".a")

SMOKE = f"""
import importlib, importlib.metadata as md, json, sys
for name in ("veyltrace_gateway", "veyltrace_core.cli", "pyarrow", "duckdb", "numpy"):
    importlib.import_module(name)
engines = sorted(ep.name for ep in md.entry_points(group={ENGINE_GROUP!r}))
bench = [d.metadata["Name"] for d in md.distributions() if d.metadata["Name"] in {list(EXCLUDED_PACKAGES)!r}]
versions = {{d.metadata["Name"]: d.version for d in md.distributions()}}
json.dump({{"engines": engines, "excluded_present": bench, "versions": versions,
           "python": sys.version.split()[0]}}, sys.stdout)
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", help="Rust target triple (default: this machine's)")
    args = ap.parse_args(argv)
    host = host_triple()
    target = args.target or host
    if target not in PBS_SHA256:
        return fail(f"no pinned CPython archive for {target}; known: {', '.join(sorted(PBS_SHA256))}")
    if target != host:
        return fail(f"build the {target} runtime on a {target} machine (this one is {host})")

    started = time.monotonic()
    out = TAURI / "resources" / f"runtime-{target}"
    commit, dirty = code_commit()
    print(f"runtime-{target}: code {commit}{' (dirty tree)' if dirty else ''}")

    archive = fetch_python(target)
    remove(out)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="vt-runtime-") as tmp:
        work = Path(tmp)
        unpack(archive, work / "unpacked")
        shutil.move(str(work / "unpacked" / "python"), out / "python")
        python = interpreter(out / "python")
        shims_before = script_shims(out / "python")
        shipped = install_wheels(python, work)
        remove_new_shims(out / "python", shims_before)
    stamp_core(python, commit)
    prune(out / "python")
    compile_bytecode(python)
    smoke = run_smoke(python)
    copy_config(out / "config")
    write_notices(out)
    write_build_json(out, target, commit, dirty, archive, smoke, shipped)
    write_bundle_config(target)
    summarize(out, started)
    return 0


def fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def run(cmd: list[str | Path], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a tool and stop the build on failure, showing its output."""
    shown = ["<script>" if i and str(cmd[i - 1]) == "-c" else str(c) for i, c in enumerate(cmd)]
    printable = " ".join(shown)
    print(f"  $ {printable}")
    done = subprocess.run(
        [str(c) for c in cmd], check=False, text=True, encoding="utf-8", capture_output=True, **kwargs
    )
    if done.returncode != 0:
        sys.stderr.write(done.stdout + done.stderr)
        raise SystemExit(f"error: {printable} exited with {done.returncode}")
    return done


def host_triple() -> str:
    for line in run(["rustc", "-vV"]).stdout.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("error: rustc -vV printed no host triple")


def code_commit() -> tuple[str, bool]:
    """The stamp the app passes to the engine: exactly what core reports for this checkout."""
    from veyltrace_core.pipeline import code_commit as core_code_commit

    return core_code_commit(ROOT)


def fetch_python(target: str) -> Path:
    """The pinned CPython archive, downloaded once into .cache/ and checked against its sha256."""
    name = f"cpython-{PYTHON_VERSION}+{PBS_RELEASE}-{target}-install_only_stripped.tar.gz"
    archive = CACHE / name
    expected = PBS_SHA256[target]
    if not archive.is_file() or sha256(archive) != expected:
        CACHE.mkdir(parents=True, exist_ok=True)
        url = PBS_URL.format(release=PBS_RELEASE, name=name.replace("+", "%2B"))
        print(f"  downloading {url}")
        partial = archive.with_suffix(".partial")
        with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as sink:
            shutil.copyfileobj(response, sink)
        got = sha256(partial)
        if got != expected:
            partial.unlink()
            raise SystemExit(f"error: {name} has sha256 {got}, expected {expected}")
        partial.replace(archive)
    return archive


def unpack(archive: Path, dest: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest, filter="data")


def interpreter(prefix: Path) -> Path:
    return prefix / "python.exe" if os.name == "nt" else prefix / "bin" / "python3"


def script_shims(prefix: Path) -> set[str]:
    folder = prefix / ("Scripts" if os.name == "nt" else "bin")
    return {p.name for p in folder.iterdir()} if folder.is_dir() else set()


def remove_new_shims(prefix: Path, before: set[str]) -> None:
    """Console-script launchers pip writes carry this machine's absolute interpreter path, so they
    would break once installed elsewhere. The app runs `python -I -m ...` and needs none."""
    folder = prefix / ("Scripts" if os.name == "nt" else "bin")
    for name in sorted(script_shims(prefix) - before):
        remove(folder / name)


def shipped_packages() -> list[str]:
    """Workspace members the app ships: every member of the root pyproject but the excluded ones."""
    root = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names: list[str] = []
    for member in root["tool"]["uv"]["workspace"]["members"]:
        project = tomllib.loads((ROOT / member / "pyproject.toml").read_text(encoding="utf-8"))
        names.append(project["project"]["name"])
    return sorted(n for n in names if n not in EXCLUDED_PACKAGES)


def install_wheels(python: Path, work: Path) -> list[str]:
    """Install the locked third-party wheels, then the workspace packages; return the shipped names."""
    shipped = shipped_packages()
    requirements = work / "requirements.txt"
    export = ["uv", "export", "--frozen", "--no-dev", "--no-emit-workspace", "--format", "requirements-txt"]
    for package in shipped:
        export += ["--package", package]
    run([*export, "--output-file", requirements], cwd=ROOT)
    install = ["uv", "pip", "install", "--python", python, "--no-deps", "--link-mode", "copy"]
    # Hash-checked; drain3 publishes only an sdist (pure Python), so builds stay allowed.
    run([*install, "--require-hashes", "-r", requirements], cwd=ROOT)

    # `uv build` takes one --package; building them all once is faster than fifteen calls.
    wheels = work / "wheels"
    run(["uv", "build", "--all-packages", "--wheel", "--out-dir", wheels], cwd=ROOT)
    prefixes = tuple(name.replace("-", "_") + "-" for name in shipped)
    ours = sorted(w for w in wheels.glob("*.whl") if w.name.startswith(prefixes))
    if len(ours) != len(shipped):
        raise SystemExit(f"error: built {[w.name for w in ours]}, expected one wheel each of {shipped}")
    run([*install, "--no-index", *ours], cwd=ROOT)
    return shipped


def stamp_core(python: Path, commit: str) -> None:
    """Write core's `_build_commit` file (core pipeline `BUILD_COMMIT_FILE`) into the installed
    package, so a bundled `python -m veyltrace_core.cli` reports the build's commit even without
    the VEYLTRACE_CODE_COMMIT the app sets for the gateway."""
    where = "import pathlib, veyltrace_core; print(pathlib.Path(veyltrace_core.__file__).parent)"
    package = Path(run([python, "-I", "-c", where]).stdout.strip())
    (package / "_build_commit").write_bytes(f"{commit}\n".encode("ascii"))


def prune(prefix: Path) -> None:
    """Drop what the engine never loads: stdlib tests and Tk, package test suites, headers, link
    libraries and stale bytecode. compile_bytecode() then writes fresh bytecode."""
    stdlib = prefix / "Lib" if os.name == "nt" else next((prefix / "lib").glob("python3.*"))
    for name in STDLIB_PRUNE:
        remove(stdlib / name)
    for tk in (*prefix.glob("tcl"), *prefix.glob("lib/tcl8*"), *prefix.glob("lib/tk8*")):
        remove(tk)
    for tk in (*prefix.glob("DLLs/_tkinter*"), *prefix.glob("DLLs/tcl*"), *prefix.glob("DLLs/tk*")):
        remove(tk)
    for tk in stdlib.glob("lib-dynload/_tkinter*"):
        remove(tk)
    # CPython's own C headers and import libraries: only for compiling extensions.
    for build_only in (prefix / "include", prefix / "libs"):
        remove(build_only)
    site = stdlib / "site-packages"
    for path in sorted(prefix.rglob("__pycache__"), reverse=True):
        remove(path)
    for path in sorted(site.rglob("*"), reverse=True):
        if path.is_dir() and path.name in SITE_PRUNE_DIRS and path.parent != site:
            remove(path)
        elif path.is_file() and path.suffix in SITE_PRUNE_SUFFIXES:
            path.unlink()


def compile_bytecode(python: Path) -> None:
    """Precompile everything once, with hash-based pycs that stay valid whatever mtimes the installer
    sets, so the app can run with `-B` and never write into its install folder."""
    prefix = python.parent if os.name == "nt" else python.parent.parent
    run([python, "-I", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", prefix])


def run_smoke(python: Path) -> dict[str, Any]:
    done = run([python, "-I", "-X", "utf8", "-B", "-c", SMOKE], env=pinned_env())
    smoke: dict[str, Any] = json.loads(done.stdout)
    if smoke["python"] != PYTHON_VERSION:
        raise SystemExit(f"error: runtime is Python {smoke['python']}, expected {PYTHON_VERSION}")
    if len(smoke["engines"]) != ENGINE_COUNT:
        found = smoke["engines"]
        raise SystemExit(f"error: expected {ENGINE_COUNT} {ENGINE_GROUP} entry points, found {found}")
    if smoke["excluded_present"]:
        raise SystemExit(f"error: excluded packages were installed: {smoke['excluded_present']}")
    print(f"  smoke: {len(smoke['versions'])} distributions, engines {', '.join(smoke['engines'])}")
    return smoke


def pinned_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        env[name] = "1"
    return env


def copy_config(dest: Path) -> None:
    """The files core's dirty check sees (tracked plus untracked, not ignored), byte for byte."""
    listed = run(["git", "ls-files", "-z", "-co", "--exclude-standard", "--", "config"], cwd=ROOT)
    names = sorted(n for n in listed.stdout.split("\0") if n)
    if "config/core.yaml" not in names:
        raise SystemExit("error: config/core.yaml is not in the checkout")
    for name in names:
        source = ROOT / name
        if not source.is_file():  # deleted in the work tree
            continue
        target = dest / Path(name).relative_to("config")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if sha256(target) != sha256(source):
            raise SystemExit(f"error: {name} did not copy byte for byte")


NOTICES = "THIRD_PARTY_NOTICES.txt"
# Licence files a dist-info may carry besides those its License-File metadata names.
LICENSE_PREFIXES = ("LICEN", "COPYING", "NOTICE", "AUTHORS")


def write_notices(out: Path) -> None:
    """Collect the licence texts the bundle redistributes into `<out>/THIRD_PARTY_NOTICES.txt`
    (APP-18). Workspace packages are Veyltrace's own (the repository LICENSE, also included)."""
    prefix = out / "python"
    stdlib = prefix / "Lib" if os.name == "nt" else next((prefix / "lib").glob("python3.*"))
    cpython = next((p for p in (prefix / "LICENSE.txt", stdlib / "LICENSE.txt") if p.is_file()), None)
    if cpython is None:
        raise SystemExit("error: the CPython archive has no LICENSE.txt")
    rule = "=" * 78
    parts = [
        "Third-party notices for the Veyltrace engine runtime",
        "",
        "Veyltrace itself is licensed under the Apache License 2.0 (the LICENSE section below).",
        "The runtime redistributes CPython and the Python distributions listed after it, each",
        "under its own licence, reproduced here as shipped in its package metadata.",
        "",
        rule,
        "Veyltrace (LICENSE)",
        rule,
        (ROOT / "LICENSE").read_text(encoding="utf-8"),
        rule,
        f"CPython {PYTHON_VERSION} (python-build-standalone {PBS_RELEASE}), LICENSE.txt",
        rule,
        cpython.read_text(encoding="utf-8", errors="replace"),
    ]
    missing: list[str] = []
    included = 0
    dists = md.distributions(path=[str(stdlib / "site-packages")])
    for dist in sorted(dists, key=lambda d: d.metadata["Name"].lower()):
        name, version = dist.metadata["Name"], dist.version
        if name.lower().startswith("veyltrace"):
            continue
        texts = license_texts(dist)
        if not texts:
            missing.append(f"{name} {version}")
            continue
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        declared = declared.strip().splitlines()[0] if declared.strip() else "see the text below"
        parts += [rule, f"{name} {version} (licence: {declared})", rule]
        included += 1
        for rel, text in texts:
            parts += [f"--- {rel}", text]
    if missing:
        raise SystemExit(f"error: no licence file in the metadata of {', '.join(missing)}")
    body = "\n".join(p.rstrip("\n") for p in parts) + "\n"
    (out / NOTICES).write_bytes(body.replace("\r\n", "\n").encode("utf-8"))
    print(f"  {NOTICES}: Veyltrace, CPython and {included} third-party distributions")


def license_texts(dist: md.Distribution) -> list[tuple[str, str]]:
    """Every licence file in a distribution's dist-info, as (path inside dist-info, text)."""
    files = dist.files or []
    found: list[tuple[str, str]] = []
    for entry in sorted(files, key=str):
        parts = Path(str(entry)).parts
        if not parts or not parts[0].endswith(".dist-info"):
            continue
        inner = Path(*parts[1:]) if len(parts) > 1 else Path()
        top = inner.parts[0] if inner.parts else ""
        if top != "licenses" and not top.upper().startswith(LICENSE_PREFIXES):
            continue
        path = Path(str(entry.locate()))
        if path.is_file():
            found.append((inner.as_posix(), path.read_text(encoding="utf-8", errors="replace")))
    return found


def write_build_json(
    out: Path, target: str, commit: str, dirty: bool, archive: Path, smoke: dict[str, Any], shipped: list[str]
) -> None:
    package = json.loads((APP / "package.json").read_bytes())
    uv_version = run(["uv", "--version"]).stdout.split()[1]
    build = {
        "schema": 1,
        "app_version": package["version"],
        "target": target,
        "code_commit": commit,
        "clean": not dirty,
        "python": {
            "version": PYTHON_VERSION,
            "release": PBS_RELEASE,
            "archive": archive.name,
            "url": PBS_URL.format(release=PBS_RELEASE, name=archive.name.replace("+", "%2B")),
            "sha256": PBS_SHA256[target],
        },
        "uv": uv_version,
        "workspace_packages": shipped,
        "excluded": list(EXCLUDED_PACKAGES),
        "engines": smoke["engines"],
        "packages": dict(sorted(smoke["versions"].items(), key=lambda kv: kv[0].lower())),
    }
    (out / "BUILD.json").write_bytes((json.dumps(build, indent=2) + "\n").encode())


def write_bundle_config(target: str) -> None:
    overlay = {
        "bundle": {
            "resources": {
                f"resources/runtime-{target}/": "py/",
                "../../../console/dist/": "console/",
                # The Rust crates' licence texts (scripts/rust_notices.py, committed; #685).
                "../THIRD_PARTY_RUST.txt": "THIRD_PARTY_RUST.txt",
            }
        }
    }
    (TAURI / "tauri.bundle.json").write_bytes((json.dumps(overlay, indent=2) + "\n").encode())


def summarize(out: Path, started: float) -> None:
    files = [p for p in out.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    longest = max((len(p.relative_to(out).as_posix()) for p in files), default=0)
    print(f"  {out.relative_to(ROOT).as_posix()}: {len(files)} files, {total / 1e6:.1f} MB")
    print(f"  longest relative path: {longest} characters (installed under <app>/py/)")
    print(f"  done in {time.monotonic() - started:.0f} s")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def remove(path: Path) -> None:
    """Delete a file or tree, clearing read-only bits Windows may have set."""

    def unlock(func: Any, target: str, _exc: BaseException) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onexc=unlock)
    elif path.exists() or path.is_symlink():
        path.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
