"""Tests of rust_notices.py (#685): which crates count as shipped, and what the file says.

  uv run pytest apps/veyltrace/scripts/test_rust_notices.py

No cargo and no registry: the cargo metadata and the licence files are made up here.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("rust_notices", HERE / "rust_notices.py")
assert _spec is not None and _spec.loader is not None
rn = importlib.util.module_from_spec(_spec)
sys.modules["rust_notices"] = rn
_spec.loader.exec_module(rn)


def pkg(name: str, *, licence: str = "MIT", proc_macro: bool = False, local: bool = False) -> dict[str, Any]:
    return {
        "id": f"{name}@1.0.0",
        "name": name,
        "version": "1.0.0",
        "license": licence,
        "license_file": None,
        "repository": f"https://example.org/{name}",
        "manifest_path": f"/registry/{name}-1.0.0/Cargo.toml",
        "source": None if local else "registry+https://github.com/rust-lang/crates.io-index",
        "targets": [{"kind": ["proc-macro" if proc_macro else "lib"]}],
    }


def edge(to: str, kind: str | None = None) -> dict[str, Any]:
    return {"pkg": f"{to}@1.0.0", "dep_kinds": [{"kind": kind, "target": None}]}


def metadata() -> dict[str, Any]:
    packages = [
        pkg("veyltrace-app", local=True),
        pkg("serde"),
        pkg("serde_derive", proc_macro=True),
        pkg("syn"),  # only under the proc macro
        pkg("itoa"),  # under the proc macro and under serde: shipped
        pkg("cc"),  # build-dependency
        pkg("rcgen"),  # dev-dependency
        pkg("unicode", licence="(MIT OR Apache-2.0) AND Unicode-3.0"),
    ]
    deps = {
        "veyltrace-app": [edge("serde"), edge("cc", "build"), edge("rcgen", "dev")],
        "serde": [edge("serde_derive"), edge("itoa"), edge("unicode")],
        "serde_derive": [edge("syn"), edge("itoa")],
        "syn": [],
        "itoa": [],
        "cc": [],
        "rcgen": [],
        "unicode": [],
    }
    return {
        "packages": packages,
        "resolve": {"nodes": [{"id": f"{n}@1.0.0", "deps": d} for n, d in deps.items()]},
    }


def test_normal_dependencies_only_and_proc_macros_apart() -> None:
    reached = rn.shipped(metadata())
    names = {k.split("@")[0]: v for k, v in reached.items()}
    assert names == {"serde": False, "serde_derive": True, "syn": True, "itoa": False, "unicode": False}


def test_targets_are_merged_and_the_file_is_sorted_and_dated_by_the_lock_only() -> None:
    windows, linux = metadata(), metadata()
    linux["resolve"]["nodes"][1]["deps"] = [edge("serde_derive"), edge("itoa")]  # no `unicode` on Linux
    crates = rn.collect({"x86_64-pc-windows-msvc": windows, "x86_64-unknown-linux-gnu": linux})
    assert [c.name for c in crates] == ["itoa", "serde", "serde_derive", "syn", "unicode"]
    unicode = next(c for c in crates if c.name == "unicode")
    assert unicode.targets == {"x86_64-pc-windows-msvc"}

    texts = {
        "serde": [("LICENSE-MIT", "MIT text\nCopyright serde\n")],
        "itoa": [("LICENSE-MIT", "MIT   text\n\nCopyright serde\n"), ("LICENSE-APACHE", "Apache text\n")],
        "unicode": [],
    }
    out = rn.render(crates, "ab" * 32, lambda c: texts.get(c.name, []))
    assert rn.recorded_digest(out) == "ab" * 32
    assert "Crates in the app: 3; licence texts: 2 distinct;" in out
    both = "x86_64-pc-windows-msvc, x86_64-unknown-linux-gnu"
    assert f"serde 1.0.0 | MIT | https://example.org/serde | {both}" in out
    unicode_row = "unicode 1.0.0 | (MIT OR Apache-2.0) AND Unicode-3.0 | https://example.org/unicode"
    assert f"{unicode_row} | x86_64-pc-windows-msvc\n" in out
    # No licence file: listed with its expression, nothing invented.
    without = out.split("2. Crates without")[1].split("3. Compile-time only")[0]
    assert "unicode 1.0.0 | (MIT OR Apache-2.0) AND Unicode-3.0" in without
    # Proc macros: by name and licence, no text.
    compile_only = out.split("3. Compile-time only")[1].split("4. Licence texts")[0]
    assert "serde_derive 1.0.0" in compile_only and "syn 1.0.0" in compile_only
    # Texts that differ only in spacing are printed once, with every crate that ships them.
    assert out.count("MIT text") + out.count("MIT   text") == 1
    assert "Shipped by: itoa 1.0.0 (LICENSE-MIT); serde 1.0.0 (LICENSE-MIT)" in out
    assert out == rn.render(list(reversed(crates)), "ab" * 32, lambda c: texts.get(c.name, []))


def test_licence_files_are_found_case_insensitively_and_normalised(tmp_path: Path) -> None:
    src = tmp_path / "windows-sys-0.61.0"
    src.mkdir()
    (src / "license-apache-2.0").write_bytes(b"Apache\r\nLicense  \r\n\r\n")
    (src / "COPYING").write_text("GPL? no: a copying note\n")
    (src / "README.md").write_text("not a licence")
    (src / "docs").mkdir()
    (src / "docs" / "LICENSE.txt").write_text("named by license-file")
    crate = rn.Crate("windows-sys", "0.61.0", "MIT OR Apache-2.0", "", src, "docs/LICENSE.txt")
    files = rn.licence_files(crate)
    assert [name for name, _ in files] == ["COPYING", "docs/LICENSE.txt", "license-apache-2.0"]
    assert dict(files)["license-apache-2.0"] == "Apache\nLicense\n"
    # A license-file outside the crate's folder is ignored.
    outside = rn.Crate("x", "1", "MIT", "", src, "../../etc/passwd")
    assert [name for name, _ in rn.licence_files(outside)] == ["COPYING", "license-apache-2.0"]


def test_the_committed_file_matches_the_committed_lock() -> None:
    text = rn.OUT.read_text(encoding="utf-8")
    assert rn.recorded_digest(text) == rn.lock_digest(), "run apps/veyltrace/scripts/rust_notices.py"


def test_the_apps_own_version_bump_keeps_the_digest(tmp_path: Path) -> None:
    # A release raises veyltrace-app's version in Cargo.lock; the crates' notices do not change, so
    # `--check` must still pass (#685 review). Any other change to the lock changes the digest.
    lock = rn.LOCK.read_bytes()
    marker = b'name = "veyltrace-app"\nversion = "'
    assert lock.replace(b"\r\n", b"\n").count(marker) == 1
    bumped = tmp_path / "bumped.lock"
    text = lock.replace(b"\r\n", b"\n")
    start = text.index(marker) + len(marker)
    end = text.index(b'"', start)
    bumped.write_bytes(text[:start] + b"9.9.9" + text[end:])
    assert rn.lock_digest(bumped) == rn.lock_digest()
    other = tmp_path / "other.lock"
    other.write_bytes(text.replace(b'name = "tokio"\nversion = "', b'name = "tokio"\nversion = "0', 1))
    assert rn.lock_digest(other) != rn.lock_digest()
