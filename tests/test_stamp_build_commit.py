"""`scripts/stamp_build_commit.py` (APP-04): the stamp is git's own answer for this checkout."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

from veyltrace_core.pipeline import BUILD_COMMIT_ENV, build_stamp, code_commit

ROOT = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "stamp_build_commit", ROOT / "scripts" / "stamp_build_commit.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(
    shutil.which("git") is None or not (ROOT / ".git").exists(), reason="needs a git checkout"
)
def test_stamp_matches_git_and_reads_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BUILD_COMMIT_ENV, "f" * 40)  # an older stamp in the environment never leaks in
    out = tmp_path / "_build_commit"
    assert _load().main(["--out", str(out)]) == 0
    commit, dirty = code_commit(ROOT, stamp=False)
    assert out.read_bytes() == f"{commit}\n".encode()
    monkeypatch.delenv(BUILD_COMMIT_ENV)
    assert build_stamp(out) == (commit, dirty)
    assert _load().main(["--out", str(tmp_path / "strict"), "--require-clean"]) == (1 if dirty else 0)


def test_default_target_is_git_ignored_and_shipped() -> None:
    assert "packages/core/src/veyltrace_core/_build_commit" in (ROOT / ".gitignore").read_text(
        encoding="utf-8"
    )
    pyproject = (ROOT / "packages" / "core" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'artifacts = ["src/veyltrace_core/_build_commit"]' in pyproject
    assert _load().DEFAULT_OUT == ROOT / "packages" / "core" / "src" / "veyltrace_core" / "_build_commit"
