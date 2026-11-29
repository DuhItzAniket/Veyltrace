"""05 §13: the release build (lab/release.py, X-14) on a small synthetic capture written to tmp_path.

The captures go through the real packager first (lab/package.py), so the release reads exactly what
packaging writes. No committed fixtures.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import package as package_cli
import pyarrow.parquet as pq
import pytest
import release as release_cli
from test_package import _deployment, _k8s_record
from vlab import answer_key
from vlab import release as rel

from veyltrace_core import io

DATASET = "veyllab-ob"
T0 = 1_800_000_000_000_000_000
T_INJECT = T0 + 600_000_000_000
TRACE = "5b8efff798038103d269b633813fc60c"
IDS = {"fault": "a" * 32, "unvalidated": "b" * 32, "control": "d" * 32}


def _kv(**attrs: Any) -> list[dict[str, Any]]:
    out = []
    for k, v in attrs.items():
        value = {"intValue": str(v)} if isinstance(v, int) else {"stringValue": v}
        out.append({"key": k.replace("__", "."), "value": value})
    return out


def _resource(service: str, pod: str) -> dict[str, Any]:
    return {"attributes": _kv(service__name=service, k8s__pod__name=pod, k8s__namespace__name="veyllab-app")}


def _span(span_id: str, start: int, code: int = 200) -> dict[str, Any]:
    return {
        "traceId": TRACE,
        "spanId": span_id.rjust(16, "0"),
        "name": "GET /cart",
        "kind": 2,
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(start + 5_000_000),
        "attributes": _kv(http__route="/cart", http__response__status_code=code),
    }


def _traces(*spans: dict[str, Any]) -> dict[str, Any]:
    res = _resource("frontend", "frontend-7d9c8b6f5-x2k4p")
    return {"resourceSpans": [{"resource": res, "scopeSpans": [{"spans": list(spans)}]}]}


def _metrics(t_ns: int, value: float) -> dict[str, Any]:
    gauge = {
        "name": "container.cpu.usage",
        "unit": "1",
        "gauge": {"dataPoints": [{"timeUnixNano": str(t_ns), "asDouble": value}]},
    }
    res = _resource("cartservice", "cartservice-579b9bff58-t2dbm")
    return {"resourceMetrics": [{"resource": res, "scopeMetrics": [{"metrics": [gauge]}]}]}


def _logs(records: list[dict[str, Any]]) -> dict[str, Any]:
    res = _resource("cartservice", "cartservice-579b9bff58-t2dbm")
    return {"resourceLogs": [{"resource": res, "scopeLogs": [{"logRecords": records}]}]}


def _write_capture(
    captures: Path, capture_id: str, *, validated: bool, no_fault: bool = False, leak: str | None = None
) -> None:
    cap = captures / capture_id
    (cap / "otlp").mkdir(parents=True)
    dup = _span("01", T0 + 1_000)  # the Collector sent this span in two requests
    traces = [_traces(dup, _span("02", T0 + 2_000)), _traces(dup, _span("03", T_INJECT + 1, 500))]
    logs = [
        _logs(
            [{"timeUnixNano": str(T0 + 5), "severityNumber": 9, "body": {"stringValue": leak or "cart ok"}}]
        ),
        _logs(
            [
                _k8s_record(
                    _deployment("cartservice", "veyllab-app", 3, 2, {"f:spec": {"f:replicas": {}}}), T0 + 10
                )
            ]
        ),
    ]
    files = {"traces": traces, "metrics": [_metrics(T0 + 30, 0.25), _metrics(T0 + 60, 0.5)], "logs": logs}
    for name, reqs in files.items():
        (cap / "otlp" / f"{name}.jsonl").write_bytes("".join(json.dumps(r) + "\n" for r in reqs).encode())
    orch = {
        "capture_id": capture_id,
        "profile": "ob",
        "users": 10,
        "t_capture_start_ns": T0,
        "durations_s": {"baseline": 600, "fault": 600},
        "t_inject_ns": T_INJECT,
        "clock": {"host_ns": T_INJECT, "node_ns": T_INJECT + 1_500_000, "skew_ns": 1_500_000},
        "versions": {"online_boutique": "v0.10.7"},
        "host": {"os": "Windows", "cpus": 24},
        "baseline_check": {"ok": True},
    }
    (cap / "orchestrator.json").write_bytes(json.dumps(orch).encode())
    if no_fault:
        key = answer_key.build_no_fault(capture_id=capture_id, dataset=DATASET)
    else:
        key = answer_key.build(
            capture_id=capture_id,
            dataset=DATASET,
            root_service="cartservice",
            root_component="server",
            fault_id="F01",
            fault_class="cpu",
            indicator="cpu",
            mode=None,
            t_inject_ns=T_INJECT,
            t_end_ns=T_INJECT + 600,
            injection={"fault_id": "F01"},
        )
    key["validated"], key["sli_impact_json"] = validated, answer_key.canonical_json({"p95_ms": 1.0})
    answer_key.write(key, capture_id=capture_id, captures_dir=captures)


@pytest.fixture
def lab(tmp_path: Path) -> tuple[Path, Path]:
    captures, data = tmp_path / "captures", tmp_path / "data"
    _write_capture(captures, IDS["fault"], validated=True)
    _write_capture(captures, IDS["unvalidated"], validated=False)
    _write_capture(captures, IDS["control"], validated=True, no_fault=True)
    (captures / "attempts.jsonl").write_bytes(
        b"".join(
            json.dumps({"capture_id": c, "fault": f, "validated": v}).encode() + b"\n"
            for c, f, v in (
                (IDS["fault"], "F01", True),
                (IDS["unvalidated"], "F01", False),
                (IDS["control"], "F14", True),
                ("e" * 32, "F04", None),
            )
        )
    )
    paths = [str(captures / i) for i in sorted(IDS.values())]
    assert package_cli.main(["--dataset", DATASET, "--data-root", str(data), "--captures", *paths]) == 0
    return captures, data


def _release(lab: tuple[Path, Path], out: Path, *extra: str) -> int:
    captures, data = lab
    return release_cli.main(
        [
            "--dataset",
            DATASET,
            "--captures",
            str(captures),
            "--data-root",
            str(data),
            "--out",
            str(out),
            "--date",
            "2026-12-01",
            *extra,
        ]
    )


def _files(out: Path) -> list[str]:
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def test_release_layout_keeps_answer_keys_apart(lab: tuple[Path, Path], tmp_path: Path) -> None:
    out = tmp_path / "release"
    assert _release(lab, out) == 0
    case_ids = sorted(answer_key.case_id(IDS[k]) for k in ("fault", "control"))  # validated only
    files = _files(out)
    assert sorted({f.split("/")[1] for f in files if f.startswith("cases/")}) == case_ids
    for cid in case_ids:
        assert [f for f in files if f.startswith(f"cases/{cid}/")] == [
            f"cases/{cid}/case.json",
            *(f"cases/{cid}/telemetry/{s}.parquet" for s in ("events", "logs", "metrics", "spans")),
        ]
    assert {
        "answer_keys/answer_key.parquet",
        "metadata/lab_metadata.parquet",
        "croissant.json",
        "DATASHEET.md",
        "NOTICE",
        "LICENSE",
        "LICENSE-DATA.md",
        "THIRD_PARTY_LICENSES.md",
        "MANIFEST.json",
        "code/lab/release.py",
        "code/lab/ob/pins.yaml",
    } <= set(files)
    assert not any("answer" in f for f in files if f.startswith("cases/"))

    keys = pq.read_table(out / "answer_keys" / "answer_key.parquet").to_pylist()
    assert [k["case_id"] for k in keys] == case_ids
    assert all(k["validated"] is True and k["sli_impact_json"] for k in keys)
    case = out / "cases" / answer_key.case_id(IDS["fault"]) / "telemetry"
    for stem, name in (
        ("spans", "telemetry.spans"),
        ("metrics", "telemetry.metrics"),
        ("logs", "telemetry.logs"),
        ("events", "telemetry.events"),
    ):
        table = io.read_path(name, case / f"{stem}.parquet", validate=True)  # contract bytes
        assert set(table.column_names) == set(io.arrow_schema(name).names)
    spans = pq.read_table(case / "spans.parquet")
    assert spans.num_rows == 3  # the repeated span is one row
    assert pq.read_table(case / "events.parquet").column("entity").to_pylist() == ["cartservice"]

    meta = pq.read_table(out / "metadata" / "lab_metadata.parquet").to_pylist()
    assert [m["case_id"] for m in meta] == case_ids
    assert {m["clock_skew_ns"] for m in meta} == {1_500_000}
    assert all("host_ns" not in json.dumps(m) for m in meta)  # raw clock samples sit at t_inject


def test_manifest_hashes_every_file_and_the_draft_is_not_publishable(
    lab: tuple[Path, Path], tmp_path: Path
) -> None:
    out = tmp_path / "release"
    assert _release(lab, out) == 0
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert sorted(manifest["files"]) == [f for f in _files(out) if f != "MANIFEST.json"]
    for rel_path, entry in manifest["files"].items():
        assert hashlib.sha256((out / rel_path).read_bytes()).hexdigest() == entry["sha256"]
    assert manifest["cases"] == 2 and manifest["publishable"] is False and manifest["status"] == "draft"
    assert any("below the target of 120" in b for b in manifest["blockers"])
    assert any("hosting URL" in b for b in manifest["blockers"])
    assert manifest["provenance"]["infralume_config_sha256"]


def test_croissant_has_core_and_rai_fields(lab: tuple[Path, Path], tmp_path: Path) -> None:
    out = tmp_path / "release"
    assert _release(lab, out, "--url", "https://example.org/record") == 0
    doc = json.loads((out / "croissant.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))["files"]
    assert doc["@type"] == "sc:Dataset"
    assert doc["conformsTo"] == [rel.CROISSANT, rel.CROISSANT_RAI]
    for prop in ("name", "description", "license", "url", "creator", "datePublished", "distribution"):
        assert doc[prop], prop
    assert doc["license"] == rel.DATA_LICENCE and doc["datePublished"] == "2026-12-01"
    rai = [k for k in doc if k.startswith("rai:")]
    assert len(rai) == 20 and all(isinstance(doc[k], str) and doc[k] for k in rai)
    for word in ("Host contention", "Docker Desktop VM", "Single-node kind", "Clock skew"):
        assert word in doc["rai:dataLimitations"]
    objects = {d["@id"]: d for d in doc["distribution"] if d["@type"] == "cr:FileObject"}
    assert {k: v["sha256"] for k, v in objects.items()} == {k: manifest[k]["sha256"] for k in objects}
    record_sets = {r["@id"]: r for r in doc["recordSet"]}
    assert set(record_sets) == {"spans", "metrics", "logs", "events", "answer_key", "lab_metadata"}
    assert [f["name"] for f in record_sets["answer_key"]["field"]] == io.arrow_schema("answer_key").names


def test_datasheet_notice_and_licences(lab: tuple[Path, Path], tmp_path: Path) -> None:
    out = tmp_path / "release"
    assert _release(lab, out) == 0
    sheet = (out / "DATASHEET.md").read_text(encoding="utf-8")
    for text in (
        "Host contention",
        "Docker Desktop VM",
        "Single-node kind",
        "Clock skew",
        "median 1.500 ms",
        "| F01 | 2 | 1 |",
        "| F14 | 1 | 1 |",
        "Status: Draft",
    ):
        assert text in sheet, text
    notice = (out / "NOTICE").read_text(encoding="utf-8")
    assert "Online Boutique" in notice and "OpenTelemetry Demo" in notice and "CC BY 4.0" in notice
    assert "Systems recorded in this release: ob." in notice
    third = (out / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "unverified" not in third.lower() and third.count("Apache-2.0") == 5
    assert "| 0.164.0 |" in third and "| 0.159.0 |" in third  # ob and otel Collector pins (05 §4)
    assert "0.159.0" not in notice  # the otel rows are named only when otel cases are recorded
    assert "0.159.0" in rel.notice("v1", ["ob", "otel"])
    assert (out / "LICENSE").read_bytes() == (rel.REPO_DIR / "LICENSE").read_bytes()


def test_same_inputs_give_the_same_release(lab: tuple[Path, Path], tmp_path: Path) -> None:
    first, second = tmp_path / "r1", tmp_path / "r2"
    assert _release(lab, first) == 0 and _release(lab, second) == 0
    a = json.loads((first / "MANIFEST.json").read_text(encoding="utf-8"))
    b = json.loads((second / "MANIFEST.json").read_text(encoding="utf-8"))
    assert a == b
    assert _release(lab, first) == 0  # rebuilding over an earlier build replaces it
    assert json.loads((first / "MANIFEST.json").read_text(encoding="utf-8")) == a


def test_a_failed_build_keeps_the_earlier_one(
    lab: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "release"
    assert _release(lab, out) == 0
    before = (out / "MANIFEST.json").read_bytes()

    def broken(*_: object) -> str:
        raise RuntimeError("datasheet failed")

    monkeypatch.setattr(rel, "datasheet", broken)
    with pytest.raises(RuntimeError):
        _release(lab, out)
    assert (out / "MANIFEST.json").read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".")) == []


def test_an_unsafe_case_id_is_left_out(lab: tuple[Path, Path], tmp_path: Path) -> None:
    captures, _ = lab
    path = captures / "answer_keys" / f"{IDS['fault']}.json"
    key = json.loads(path.read_text(encoding="utf-8"))
    key["case_id"] = "../escape"
    path.write_bytes(json.dumps(key).encode())
    out = tmp_path / "release"
    assert _release(lab, out) == 1
    assert not (tmp_path / "escape").exists()
    assert [p.name for p in (out / "cases").iterdir()] == [answer_key.case_id(IDS["control"])]


def test_a_leaking_case_is_left_out(lab: tuple[Path, Path], tmp_path: Path) -> None:
    """A token that reached a packaged file anyway (here written past the packager) never reaches
    cases/: the case is left out and the build exits 1."""
    _, data = lab
    logs = data / "veyllab" / DATASET / IDS["fault"] / "otlp" / "logs.jsonl"
    req = _logs([{"timeUnixNano": str(T0 + 7), "body": {"stringValue": "paymentFailure flag on"}}])
    logs.write_bytes(logs.read_bytes() + json.dumps(req).encode() + b"\n")
    out = tmp_path / "release"
    assert _release(lab, out) == 1
    assert not (out / "cases" / answer_key.case_id(IDS["fault"])).exists()
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["rejected"] == 1 and manifest["cases"] == 1
    keys = pq.read_table(out / "answer_keys" / "answer_key.parquet").column("case_id").to_pylist()
    assert keys == [answer_key.case_id(IDS["control"])]


def test_usage_errors(lab: tuple[Path, Path], tmp_path: Path) -> None:
    _, data = lab
    assert _release(lab, rel.REPO_DIR / "lab" / "release-out") == 2  # inside the work tree
    assert not (rel.REPO_DIR / "lab" / "release-out").exists()
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "keep.txt").write_bytes(b"x")
    with pytest.raises(FileExistsError):
        _release(lab, foreign)
    assert (foreign / "keep.txt").is_file()
    assert _release(lab, tmp_path / "r", "nonexistent") == 2  # no validated case selected
    pkg = data / "veyllab" / DATASET / IDS["control"]
    (pkg / "capture.json").unlink()
    assert _release(lab, tmp_path / "r") == 2  # validated but not packaged
