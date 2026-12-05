"""smoke_bundle.py's pairing step against the real `pair --json` (#685).

The apps workflow runs smoke_bundle.py only on tags and by hand, so its v1.0 pairing check (a
`token` in the line) went stale when #685 Phase 2 changed `pair` to one-time codes, and the v1.1.0
tag's macOS jobs failed on it. These tests run in CI with every PR: the checkout's own `pair --json`
must pass the script's check, and the check must refuse what the console would refuse.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "apps" / "veyltrace" / "scripts" / "smoke_bundle.py"
_spec = importlib.util.spec_from_file_location("smoke_bundle", SCRIPT)
assert _spec is not None and _spec.loader is not None
sb = importlib.util.module_from_spec(_spec)
sys.modules["smoke_bundle"] = sb
_spec.loader.exec_module(sb)

PIN = "ab" * 32
CODE = "ABCDE-FGHJK"
URL = "https://192.168.1.5:8443"


def _qr(**changes: Any) -> str:
    body: dict[str, Any] = {"code": CODE, "fp": PIN, "url": URL, "veyltrace_pair": 2}
    body.update(changes)
    return json.dumps({k: v for k, v in body.items() if v is not None}, sort_keys=True)


def _line(**changes: Any) -> dict[str, Any]:
    line: dict[str, Any] = {
        "code": CODE, "expires_at": 1, "expires_in_s": 300, "fingerprint": PIN, "scope": "device", "url": URL,
        "pair": _qr(),
    }  # fmt: skip
    line.update(changes)
    return line


def test_the_checkouts_pair_line_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    env = sb.app_env(tmp_path / "home", ROOT / "config", None)
    assert sb.pairing(Path(sys.executable), env)
    out = capsys.readouterr().out
    assert "pairing line ok" in out and "certificate pinned" in out


def test_a_good_line_has_no_problems() -> None:
    assert sb.check_pair_line(_line(), 8443, PIN) == []


def test_an_upper_case_pin_in_the_qr_text_is_accepted_as_the_console_does() -> None:
    assert sb.check_pair_line(_line(pair=_qr(fp=PIN.upper())), 8443, PIN) == []


@pytest.mark.parametrize(
    ("changes", "port", "served", "problem"),
    [
        ({"code": ""}, 8443, PIN, "no one-time code"),
        ({"url": "http://192.168.1.5:8443"}, 8443, PIN, "is not https"),
        ({}, 9443, PIN, "is not https on port 9443"),
        ({}, 8443, "cd" * 32, "fingerprint is not the certificate's"),
        ({}, 8443, None, "no certificate in the data root"),
        ({"fingerprint": None}, 8443, PIN, "fingerprint is not 64"),
        ({"scope": "admin"}, 8443, PIN, "scope 'admin'"),
        ({"expires_in_s": 0}, 8443, PIN, "no positive expires_in_s"),
        ({"pair": "not json"}, 8443, PIN, "`pair` is not a JSON object"),
        ({"pair": _qr(veyltrace_pair=1)}, 8443, PIN, "veyltrace_pair 1, not 2"),
        ({"pair": _qr(code="OTHER-CODE1")}, 8443, PIN, "does not carry this line's code"),
        ({"pair": _qr(fp=None)}, 8443, PIN, "does not pin this line's fingerprint"),
    ],
)  # fmt: skip
def test_the_check_refuses(changes: dict[str, Any], port: int, served: str | None, problem: str) -> None:
    problems = sb.check_pair_line(_line(**changes), port, served)
    assert any(problem in p for p in problems), problems
    assert not any(CODE in p for p in problems)


def test_the_v1_token_line_fails() -> None:
    """The v1.0 form the old check wanted: a token and no code."""
    token = "t" * 43
    v1 = {"pair": json.dumps({"token": token, "url": URL, "veyltrace_pair": 1}), "token": token, "url": URL}
    problems = sb.check_pair_line(v1, 8443, PIN)
    assert "no one-time code" in problems
    assert any("token" in p for p in problems)
