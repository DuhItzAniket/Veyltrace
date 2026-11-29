"""The `veyllab` adapter on a handmade packaged capture (01 §3.3, 05 §9).

The capture under `fixtures/handmade/veyllab/veyllab-ob/<capture_id>/` has the layout
`lab/package.py` writes: the handmade OTLP requests of `fixtures/handmade/otlp/` plus a re-sent
request per signal, an `ob` alias (`frontendservice`), the capture id in a log body, a chaos
event and the oracle hint. `expected.json` holds the reviewed canonical rows and manifest facts.
No captured data.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from veyltrace_contracts import models
from veyltrace_core import io, textio
from veyltrace_core.adapters import TELEMETRY_CONTRACTS, adapter_for
from veyltrace_core.canonical import canonical_json
from veyltrace_core.config import EngineConfig, data_root
from veyltrace_core.errors import CaseRejected, UsageError
from veyltrace_core.hashing import sha256_file
from veyltrace_core.ids import case_id
from veyltrace_core.testing import make_context
from veyltrace_infralume.adapters import veyllab
from veyltrace_infralume.adapters.veyllab import VeyllabAdapter
from veyltrace_infralume.api import run

FIXTURES = Path(__file__).parents[1] / "fixtures" / "handmade" / "veyllab"
EXPECTED = FIXTURES / "expected.json"
DATASET = "veyllab-ob"
CID = "3f6c2a9e1b7d4058a6e2c9f1d0b8a7e4"
ADAPTER = VeyllabAdapter()
ALLOWED = {"capture.json", "oracle_alert.json", "events.jsonl", "traces.jsonl", "metrics.jsonl", "logs.jsonl"}


def _capture() -> Path:
    """Copy the handmade capture to where `lab/package.py` would put it; returns its folder."""
    target = data_root() / veyllab.ROOT_DIR
    shutil.copytree(FIXTURES / DATASET, target / DATASET)
    return veyllab.capture_dir(data_root(), DATASET, CID)


def _rows(contract: str, table: pa.Table) -> list[dict[str, Any]]:
    """The rows in the order and types the contract writer gives them (03 §1)."""
    written = pq.read_table(pa.BufferReader(io.encode(contract, table)))
    return [dict(sorted(row.items())) for row in written.to_pylist()]


def _facts(infralume_cfg: EngineConfig) -> dict[str, Any]:
    case = ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    tables = {source: _rows(TELEMETRY_CONTRACTS[source], table) for source, table in case.tables.items()}
    return {
        "system": case.system, "sources": dict(sorted(case.sources_present.items())),
        "inputs": [[name, size] for name, _, size in case.inputs], "scrub": list(case.scrub),
        "hint": [case.t_alert_hint_ns, case.hint_source],
        "adapter": [case.adapter_name, case.adapter_version], "tables": tables,
    }  # fmt: skip


def test_capture_converts_to_the_reviewed_rows(infralume_cfg: EngineConfig) -> None:
    _capture()
    actual = _facts(infralume_cfg)
    if not EXPECTED.is_file():  # first run after a reviewed fixture change: write, then review
        assert not os.environ.get("CI"), "hand-made goldens are refreshed locally and reviewed"
        textio.write_bytes(EXPECTED, json.dumps(actual, indent=1, sort_keys=True).encode() + b"\n")
    assert json.loads(EXPECTED.read_text(encoding="utf-8")) == json.loads(json.dumps(actual))


def test_case_ids_and_entry_point(infralume_cfg: EngineConfig) -> None:
    folder = _capture()
    assert isinstance(adapter_for("veyllab-ob"), VeyllabAdapter)
    assert isinstance(adapter_for("veyllab-otel"), VeyllabAdapter)
    ref = ADAPTER.resolve(DATASET, case_id(CID), data_root())
    assert ref == ADAPTER.resolve(DATASET, CID, data_root())  # the capture id is the canonical key
    assert (ref.case_id, ref.canonical_key, ref.location) == (case_id(CID), CID, folder)
    assert ADAPTER.list_cases(DATASET, data_root()) == [case_id(CID)]
    assert ADAPTER.list_cases("veyllab-otel", data_root()) == []
    assert ADAPTER.alert_hint(ref) == (1_764_000_000_003_000_000, "oracle")
    case = ADAPTER.convert(ref, infralume_cfg)
    for name, digest, size in case.inputs:
        path = (
            folder
            / ("otlp" if name.split("/")[0] in {"metrics", "logs", "traces"} else "")
            / name.split("/")[1]
        )
        assert (digest, size) == (sha256_file(path), path.stat().st_size)


def test_only_allow_listed_files_are_opened(
    infralume_cfg: EngineConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _capture()
    (folder / "answer.json").write_bytes(b'{"root_service": "cartservice"}')  # never opened
    (folder / "orchestrator.json").write_bytes(b"not json")
    opened: list[str] = []
    real = textio.read_text

    def spy(path: Path, *args: Any, **kwargs: Any) -> str:
        opened.append(Path(path).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(textio, "read_text", spy)  # the adapter reads through textio
    ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    assert opened and set(opened) <= ALLOWED


def test_request_order_does_not_matter(infralume_cfg: EngineConfig) -> None:
    folder = _capture()
    first = ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    for rel in ("otlp/traces.jsonl", "otlp/metrics.jsonl", "otlp/logs.jsonl", "events.jsonl"):
        lines = (folder / rel).read_text(encoding="utf-8").splitlines()
        textio.write_bytes(folder / rel, "".join(f"{line}\n" for line in reversed(lines)).encode())
    again = ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    for (source, a), (_, b) in zip(first.tables.items(), again.tables.items(), strict=True):
        contract = TELEMETRY_CONTRACTS[source]
        assert io.encode(contract, a) == io.encode(contract, b), source
    assert first.scrub == again.scrub


def test_engine_run_writes_the_manifest(tmp_path: Path) -> None:
    _capture()
    for protocol, hint in (("oracle", (1_764_000_000_003_000_000, "oracle")), ("detected", (None, "none"))):
        run_dir = tmp_path / protocol
        ctx = make_context(
            "infralume", run_dir, case_id=case_id(CID), dataset=DATASET,
            overrides={"core.alert.protocol": protocol},
        )  # fmt: skip
        assert run(ctx).status == "ok"
        manifest = io.read_unredacted("case_manifest", run_dir)
        assert isinstance(manifest, models.CaseManifest)
        assert (manifest.t_alert_hint_ns, manifest.hint_source) == hint  # 01 §3.7
        assert (manifest.dataset, manifest.system, manifest.case_id) == (DATASET, "ob", case_id(CID))
        assert manifest.services == ["cartservice", "frontend"]
        text = b"".join(p.read_bytes() for p in sorted(run_dir.rglob("*")) if p.is_file())
        assert CID.encode() not in text  # the capture id never reaches a run directory


@pytest.mark.parametrize(
    ("meta", "reason"),
    [
        ({"capture_id": "0" * 32, "system": "ob"}, "invalid_capture"),  # another capture's file
        ({"capture_id": CID, "system": "k8s"}, "invalid_capture"),  # not a 03 §2.1 system
    ],
)
def test_bad_capture_file_is_rejected(infralume_cfg: EngineConfig, meta: dict[str, Any], reason: str) -> None:
    folder = _capture()
    textio.write_bytes(folder / "capture.json", canonical_json(meta) + b"\n")
    with pytest.raises(CaseRejected) as caught:
        ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    assert caught.value.reason == reason


def test_hint_file(infralume_cfg: EngineConfig) -> None:
    folder = _capture()
    ref = ADAPTER.resolve(DATASET, CID, data_root())
    textio.write_bytes(folder / "oracle_alert.json", canonical_json({"t_alert_ns": "soon"}) + b"\n")
    with pytest.raises(CaseRejected) as caught:
        ADAPTER.convert(ref, infralume_cfg)
    assert caught.value.reason == "no_hint"
    (folder / "oracle_alert.json").unlink()  # no published time: only the detected protocol can run
    case = ADAPTER.convert(ref, infralume_cfg)
    assert (case.t_alert_hint_ns, case.hint_source) == (None, "none") == ADAPTER.alert_hint(ref)


@pytest.mark.parametrize(
    ("rel", "line", "where"),
    [
        ("otlp/logs.jsonl", "{not json", "logs.jsonl:4"),
        ("otlp/traces.jsonl", '{"resourceLogs": []}', "otlp/traces.jsonl:4"),  # not a trace request
        ("events.jsonl", '{"t_ns": 1}', "events.jsonl:3"),  # not a telemetry.events row
    ],
)
def test_malformed_lines_are_rejected_by_name(
    infralume_cfg: EngineConfig, rel: str, line: str, where: str
) -> None:
    folder = _capture()
    with (folder / rel).open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")
    with pytest.raises(CaseRejected) as caught:
        ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    assert caught.value.reason == "invalid_capture" and where in caught.value.detail


def test_empty_capture_has_no_telemetry(infralume_cfg: EngineConfig) -> None:
    folder = _capture()
    shutil.rmtree(folder / "otlp")
    (folder / "events.jsonl").write_bytes(b"")
    with pytest.raises(CaseRejected) as caught:
        ADAPTER.convert(ADAPTER.resolve(DATASET, CID, data_root()), infralume_cfg)
    assert caught.value.reason == "no_telemetry"


def test_unknown_cases_are_usage_errors() -> None:
    _capture()
    for dataset, case in (
        (DATASET, "0" * 12), (DATASET, "not-an-id"), (DATASET, "0" * 32), ("veyllab-otel", CID),
        ("re2-ob", CID),
    ):  # fmt: skip
        with pytest.raises(UsageError):
            ADAPTER.resolve(dataset, case, data_root())
    with pytest.raises(UsageError):
        ADAPTER.list_cases("live", data_root())


@pytest.mark.parametrize(
    "dataset", ["veyllab-x/../../y", "veyllab-../x", "veyllab-", "veyllab", "veyllab-OB", "veyllab-a\b"]
)
def test_a_dataset_that_is_not_a_slug_never_becomes_a_path(dataset: str) -> None:
    """fnmatch's `*` also matches `/` and `..`; the adapter checks the slug itself (not only core)."""
    with pytest.raises(UsageError):
        ADAPTER.list_cases(dataset, data_root())
    with pytest.raises(UsageError):
        ADAPTER.resolve(dataset, CID, data_root())
    with pytest.raises(UsageError):
        veyllab.capture_dir(data_root(), dataset, CID)


def test_capture_dir_rejects_a_capture_id_that_is_not_32_hex() -> None:
    for capture_id in ("../" + CID, CID[:31], CID + "/x"):
        with pytest.raises(UsageError):
            veyllab.capture_dir(data_root(), DATASET, capture_id)
