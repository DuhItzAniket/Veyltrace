"""F10 labelling from telemetry (05 §6), flag-key hashing (05 §7), the timed probe of the SLI
baseline check (05 §8.1) and `make_plan --grid`."""

import hashlib
import json
import urllib.request
from pathlib import Path
from typing import Any

import make_plan
import pytest
from vlab import flags
from vlab.package import DENY
from vlab.shell import Runner


def _svc(name: str) -> dict[str, Any]:
    return {"attributes": [{"key": "service.name", "value": {"stringValue": name}}]}


def _write(otlp: Path, *requests: dict[str, Any]) -> Path:
    otlp.mkdir()
    (otlp / "traces.jsonl").write_text("\n".join(json.dumps(r) for r in requests) + "\n", encoding="utf-8")
    return otlp


def test_f10_is_exception_only_when_the_target_recorded_one(tmp_path: Path) -> None:
    span = {"name": "charge", "events": [{"name": "exception"}, {"name": "retry"}]}
    log = {"attributes": [{"key": "exception.type", "value": {"stringValue": "Error"}}]}
    otlp = _write(
        tmp_path / "otlp",
        {"resourceSpans": [{"resource": _svc("payment"), "scopeSpans": [{"spans": [span]}]}]},
        {"resourceLogs": [{"resource": _svc("payment"), "scopeLogs": [{"logRecords": [log, {"body": {}}]}]}]},
        {"resourceSpans": [{"resource": _svc("cart"), "scopeSpans": [{"spans": [{"name": "x"}]}]}]},
    )  # fmt: skip
    assert flags.exception_records(otlp, "payment") == 2
    assert flags.fault_class(otlp, "payment") == "exception"
    assert flags.fault_class(otlp, "cart") == "error"  # 05 §6: error if no exception record appears
    assert flags.F10.fault_class == "exception" and flags.F10.indicator == "error"


def test_flag_keys_are_hashed_and_the_hash_passes_the_deny_list() -> None:
    for key in flags.CANDIDATE_FLAGS:
        assert flags.hashed_flag(key) == hashlib.sha256(key.encode()).hexdigest()[:8]
        assert DENY.search(key) is not None and DENY.search(flags.hashed_flag(key)) is None


def test_probe_times_each_request_and_marks_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([200, 500, None])

    class Resp:
        def __init__(self, status: int) -> None:
            self.status = status

        def __enter__(self) -> "Resp":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def fake_urlopen(url: str, timeout: float) -> Resp:
        status = next(answers)
        if status is None:
            raise ConnectionResetError("reset")
        return Resp(status)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    pauses: list[float] = []
    samples = Runner(dry_run=False, pause=pauses.append).probe("http://127.0.0.1:8080/", 3, 1.0)
    assert len(samples) == 3 and samples[0] is not None and samples[0] >= 0
    assert samples[1:] == [None, None]
    assert pauses == [1.0, 1.0]  # no pause after the last probe


def test_dry_run_probe_prints_one_line_and_returns_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    runner = Runner(dry_run=True)
    assert runner.probe("http://127.0.0.1:8080/", 30, 1.0) == []
    assert capsys.readouterr().out == "+ probe GET http://127.0.0.1:8080/ x30 every 1 s\n"


def test_make_plan_full_grid(tmp_path: Path) -> None:
    out = tmp_path / "n1.yaml"
    assert (
        make_plan.main(["--seed", "9", "--laptop", "1", "--night", "1", "--grid", "full", "--out", str(out)])
        == 0
    )
    text = out.read_text(encoding="utf-8")
    assert text.startswith("profile: ob")
    with pytest.raises(SystemExit):
        make_plan.main(["--seed", "9", "--laptop", "1", "--night", "1", "--grid", "nope"])
