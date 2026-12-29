"""VeylLab release build (05 §10 "Release build", §12; X-14): a local staging folder, never an upload.

For each validated case the packaged capture (05 §9) is converted to canonical
``telemetry.{spans,metrics,logs,events}`` Parquet with Infralume's converter library
``veyltrace_infralume.otlp`` (the lab does not parse OTLP semantics itself) and written through core
io, so the files are the contract bytes Infralume would write. Answer keys and lab metadata go into
their own folders, never under ``cases/``. Croissant JSON-LD, a datasheet, a NOTICE and the licence
notes are written next to them, and ``MANIFEST.json`` lists every file with its SHA-256.

Publishing (Zenodo, Hugging Face) is a human step after review; nothing here talks to a network.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from veyltrace_core import io
from veyltrace_core.errors import CaseRejected, ContractValidationError
from veyltrace_infralume import otlp
from vlab import CAPTURES_DIR, LAB_DIR
from vlab.answer_key import ANSWER_KEYS, COLUMNS, canonical_json
from vlab.package import DENY, iter_requests

REPO_DIR = LAB_DIR.parent
#: Default staging folder (05 §10): git-ignored with the rest of lab/captures/.
RELEASE_DIR = CAPTURES_DIR / "release"
#: v1.0 dataset target (05 §12; 02 §12 default; FR-33); below it the build is a draft only.
TARGET_VALIDATED = 120
DATA_LICENCE = "https://creativecommons.org/licenses/by/4.0/"  # 05 §12: data CC BY 4.0
CODE_LICENCE = "https://www.apache.org/licenses/LICENSE-2.0"  # 05 §12: code Apache-2.0 (repo licence)
CROISSANT = "http://mlcommons.org/croissant/1.0"
CROISSANT_RAI = "http://mlcommons.org/croissant/RAI/1.0"
PARQUET_MIME = "application/x-parquet"
#: Packaged signal file → (converter, contract, release file stem).
SIGNALS: dict[str, tuple[Callable[..., tuple[pa.Table, Mapping[str, int]]], str, str]] = {
    "traces": (otlp.spans, "telemetry.spans", "spans"),
    "metrics": (otlp.metrics, "telemetry.metrics", "metrics"),
    "logs": (otlp.logs, "telemetry.logs", "logs"),
}
EVENTS = "telemetry.events"
ANSWER_KEY = "answer_key"
#: Lab code and profile files shipped under code/ (05 §12 content: injector scripts, plan files,
#: kind/Helm/Compose files, image digests). Paths relative to lab/.
CODE_GLOBS = ("README.md", "*.py", "vlab/*.py", "ob/**/*", "otel/**/*", "plans/*.yaml")
#: Columns of metadata/lab_metadata.parquet (05 §10: host spec, versions, skew). A release file,
#: not a 03 contract: engines never read it. Clock samples are reduced to the skew, because the raw
#: host and node readings are taken at injection.
METADATA_SCHEMA = pa.schema(
    [
        pa.field("case_id", pa.string(), nullable=False),
        pa.field("system", pa.string(), nullable=False),
        pa.field("profile", pa.string()),
        pa.field("users", pa.int64()),
        pa.field("clock_skew_ns", pa.int64()),
        pa.field("durations_json", pa.string()),
        pa.field("host_json", pa.string()),
        pa.field("versions_json", pa.string()),
        pa.field("baseline_check_json", pa.string()),
    ]
)


@dataclass(frozen=True)
class ThirdParty:
    name: str
    version: str
    licence: str
    source: str
    role: str
    check: str
    system: str | None = None  # named in NOTICE only if the release holds cases of this profile


#: Third-party licences (05 §12). Each was read from the project's LICENSE file at the pinned tag
#: through the GitHub licence API on 2026-11-29; Locust's at its default branch (see `check`).
THIRD_PARTY = (
    ThirdParty(
        "Online Boutique",
        "v0.10.7",
        "Apache-2.0",
        "https://github.com/GoogleCloudPlatform/microservices-demo/blob/v0.10.7/LICENSE",
        "system under test (`ob`); release manifest vendored unchanged in code/lab/ob/upstream/",
        "LICENSE at tag v0.10.7",
    ),
    ThirdParty(
        "OpenTelemetry Demo",
        "3.1.0",
        "Apache-2.0",
        "https://github.com/open-telemetry/opentelemetry-demo/blob/3.1.0/LICENSE",
        "system under test of the `otel` profile; recorded only if the release holds otel cases",
        "LICENSE at tag 3.1.0",
        "otel",
    ),
    ThirdParty(
        "Chaos Mesh",
        "2.8.7",
        "Apache-2.0",
        "https://github.com/chaos-mesh/chaos-mesh/blob/v2.8.7/LICENSE",
        "fault injector; not redistributed (Helm values only)",
        "LICENSE at tag v2.8.7",
    ),
    ThirdParty(
        "OpenTelemetry Collector contrib",
        "0.164.0",
        "Apache-2.0",
        "https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.164.0/LICENSE",
        "telemetry recorder of the `ob` profile; image not redistributed (config only)",
        "LICENSE at tag v0.164.0 (and opentelemetry-collector-releases v0.164.0)",
    ),
    ThirdParty(  # the demo's own pin (lab/otel/compose.veyllab.yaml, 05 §4)
        "OpenTelemetry Collector contrib",
        "0.159.0",
        "Apache-2.0",
        "https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/LICENSE",
        "telemetry recorder of the `otel` profile; recorded only if the release holds otel cases",
        "LICENSE at tag v0.159.0 (and opentelemetry-collector-releases v0.159.0)",
        "otel",
    ),
    ThirdParty(
        "Locust",
        "bundled in the Online Boutique loadgenerator image",
        "MIT",
        "https://github.com/locustio/locust/blob/master/LICENSE",
        "load generator inside Online Boutique's image; not redistributed",
        "LICENSE at the default branch; the bundled version was not checked",
    ),
)


@dataclass
class Case:
    capture_id: str
    case_id: str
    system: str
    key: dict[str, Any]
    packaged: Path
    orchestrator: dict[str, Any]


@dataclass
class Report:
    out: Path
    cases: list[str] = field(default_factory=list[str])
    rejected: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    blockers: list[str] = field(default_factory=list[str])
    files: int = 0
    bytes: int = 0


def select_cases(
    captures_dir: Path, data_root: Path, dataset: str, ids: Sequence[str] = ()
) -> tuple[list[Case], list[str]]:
    """Validated cases of ``dataset`` (answer key ``validated`` is true), in case_id order, plus the
    problems that stop a build (a validated case without its packaged capture or orchestrator.json).
    ``ids`` narrows the selection to these capture or case ids."""
    cases: list[Case] = []
    problems: list[str] = []
    wanted = set(ids)
    for path in sorted((captures_dir / ANSWER_KEYS).glob("*.json")):
        key = json.loads(path.read_text(encoding="utf-8"))
        capture_id = path.stem
        if key.get("dataset") != dataset or key.get("validated") is not True:
            continue
        if wanted and not wanted & {capture_id, key["case_id"]}:
            continue
        packaged = data_root / "veyllab" / dataset / capture_id
        orch_path = captures_dir / capture_id / "orchestrator.json"
        if not (packaged / "capture.json").is_file():
            problems.append(f"{capture_id}: not packaged under {packaged} (run lab/package.py first)")
            continue
        if not orch_path.is_file():
            problems.append(f"{capture_id}: no {orch_path}")
            continue
        system = str(json.loads((packaged / "capture.json").read_text(encoding="utf-8"))["system"])
        orch = json.loads(orch_path.read_text(encoding="utf-8"))
        cases.append(Case(capture_id, str(key["case_id"]), system, key, packaged, orch))
    cases.sort(key=lambda c: c.case_id)
    return cases, problems


def _distinct(name: str, table: pa.Table) -> pa.Table:
    """Exact repeats dropped for unique-key contracts: a point the Collector sent in two requests is
    one row (as the gateway's snapshot does, 06 §3.3)."""
    if not io.contract_info(name).unique or not table.num_rows:
        return table
    schema = io.arrow_schema(name)
    return table.group_by(schema.names, use_threads=False).aggregate([]).select(schema.names).cast(schema)


def convert_case(packaged: Path, settings: Mapping[str, Any]) -> dict[str, bytes]:
    """Packaged capture → contract Parquet bytes per release file stem (spans, metrics, logs, events).
    Raises CaseRejected or ContractValidationError when the capture does not convert."""
    out: dict[str, bytes] = {}
    for signal, (convert, name, stem) in SIGNALS.items():
        path = packaged / "otlp" / f"{signal}.jsonl"
        tables = [convert(req, settings)[0] for req in iter_requests([path] if path.is_file() else [])]
        tables = [t for t in tables if t.num_rows]
        table = _distinct(name, pa.concat_tables(tables)) if tables else io.empty_table(name)
        out[stem] = io.encode(name, table)
    events = packaged / "events.jsonl"
    rows = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines() if line.strip()]
    out["events"] = io.encode(EVENTS, rows) if rows else io.encode(EVENTS, io.empty_table(EVENTS))
    return out


def leak_scan(payloads: Mapping[str, bytes]) -> list[str]:
    """Deny-listed tokens (05 §11) in any string of the converted tables, as ``file:row: token``."""
    hits: list[str] = []
    for stem, payload in sorted(payloads.items()):
        table = pq.read_table(pa.BufferReader(payload))
        for n, row in enumerate(table.to_pylist()):
            text = json.dumps(row, ensure_ascii=False, default=str)
            hits += [f"{stem}.parquet:{n}: {t}" for t in sorted({m.group(0) for m in DENY.finditer(text)})]
    return hits


def _metadata_row(case: Case) -> dict[str, Any]:
    orch = case.orchestrator

    def dumped(name: str) -> str | None:
        return None if orch.get(name) is None else canonical_json(orch[name])

    skew = (orch.get("clock") or {}).get("skew_ns")
    return {
        "case_id": case.case_id,
        "system": case.system,
        "profile": orch.get("profile"),
        "users": orch.get("users"),
        "clock_skew_ns": None if skew is None else int(skew),
        "durations_json": dumped("durations_s"),
        "host_json": dumped("host"),
        "versions_json": dumped("versions"),
        "baseline_check_json": dumped("baseline_check"),
    }


def _parquet(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, **io.PARQUET_OPTIONS)
    return sink.getvalue().to_pybytes()


def _write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def _code_files() -> list[Path]:
    files = {p for g in CODE_GLOBS for p in LAB_DIR.glob(g) if p.is_file() and "__pycache__" not in p.parts}
    return sorted(files)


def _arrow_type(t: pa.DataType) -> str:
    if pa.types.is_boolean(t):
        return "sc:Boolean"
    if pa.types.is_integer(t):
        return "sc:Integer"
    if pa.types.is_floating(t):
        return "sc:Float"
    return "sc:Text"


def _record_set(rs_id: str, schema: pa.Schema, source: dict[str, Any], key: Sequence[str]) -> dict[str, Any]:
    fields = [
        {
            "@type": "cr:Field",
            "@id": f"{rs_id}/{f.name}",
            "name": f.name,
            "dataType": _arrow_type(f.type),
            "source": {**source, "extract": {"column": f.name}},
        }
        for f in schema
    ]
    out: dict[str, Any] = {"@type": "cr:RecordSet", "@id": rs_id, "name": rs_id, "field": fields}
    if key:
        out["key"] = [{"@id": f"{rs_id}/{k}"} for k in key]
    return out


def _creators() -> list[dict[str, Any]]:
    cff = yaml.safe_load((REPO_DIR / "CITATION.cff").read_text(encoding="utf-8"))
    return [
        {
            "@type": "sc:Person",
            "name": f"{a['given-names']} {a['family-names']}",
            "affiliation": a.get("affiliation"),
        }
        for a in cff.get("authors", [])
    ]


@dataclass(frozen=True)
class Stats:
    """Counts for the datasheet and Croissant RAI fields, all computed from the selected cases."""

    by_label: Counter[str]
    by_system: Counter[str]
    no_fault: int
    skews_ms: list[float]
    hosts: list[str]
    attempts: Counter[str]
    attempts_kept: Counter[str]
    first_day: str | None
    last_day: str | None


def _stats(cases: Sequence[Case], attempts: Iterable[Mapping[str, Any]]) -> Stats:
    tried, kept = Counter[str](), Counter[str]()
    for a in attempts:
        tried[str(a.get("fault"))] += 1
        kept[str(a.get("fault"))] += a.get("validated") is True
    days = sorted(
        datetime.fromtimestamp(int(c.orchestrator["t_capture_start_ns"]) / 1e9, UTC).date().isoformat()
        for c in cases
        if c.orchestrator.get("t_capture_start_ns")
    )
    skews = [
        int(c.orchestrator["clock"]["skew_ns"]) / 1e6
        for c in cases
        if (c.orchestrator.get("clock") or {}).get("skew_ns") is not None
    ]
    hosts = sorted({canonical_json(c.orchestrator["host"]) for c in cases if c.orchestrator.get("host")})
    return Stats(
        Counter(str(c.key.get("fault_label")) for c in cases),
        Counter(c.system for c in cases),
        sum(bool(c.key.get("is_no_fault")) for c in cases),
        skews,
        hosts,
        tried,
        kept,
        days[0] if days else None,
        days[-1] if days else None,
    )


def _skew_text(s: Stats) -> str:
    if not s.skews_ms:
        return "No clock-skew sample was recorded."
    return (
        f"Measured host-to-node clock skew over {len(s.skews_ms)} cases: median "
        f"{statistics.median(s.skews_ms):.3f} ms, range {min(s.skews_ms):.3f} to {max(s.skews_ms):.3f} ms "
        "(`metadata/lab_metadata.parquet`, `clock_skew_ns`)."
    )


LAPTOP_THREATS = (
    "Host contention: the cluster shares one laptop with the Docker Desktop VM, the Collector and the "
    "load generator, so latency can include noise from other processes and from thermal throttling.",
    "Docker Desktop VM: every service runs inside one WSL2 virtual machine; disk and network faults act "
    "on its virtual devices, not on physical hardware.",
    "Single-node kind: all pods share one node, so there is no cross-node network and no node failure.",
    "Clock skew: span times come from the kind node and orchestration times from the Windows host.",
)


def rai_fields(s: Stats, n_cases: int) -> dict[str, str]:
    """Croissant Responsible-AI fields (RAI vocabulary 1.0), written from the lab protocol (05 §8,
    §11) and the counts of this build."""
    kept = sum(s.attempts_kept.values())
    tried = sum(s.attempts.values())
    window = f"{s.first_day} to {s.last_day}" if s.first_day else "no capture dates recorded"
    return {
        "rai:dataCollection": (
            "Fault-injection campaigns on a laptop lab (docs/05): a plan file drives reset, 3 min warm-up, "
            "a baseline check, 10 min baseline, 10 min fault and 2 min recovery per case while an "
            "OpenTelemetry Collector records traces, metrics and logs of the system under test."
        ),
        "rai:dataCollectionType": "Experiments (controlled fault injection on a benchmark application).",
        "rai:dataCollectionRawData": (
            "Raw Collector spools (OTLP JSON) are kept by the lab and not released; the release holds "
            "the scrubbed, converted Parquet tables."
        ),
        "rai:dataCollectionMissingData": (
            f"Only cases that pass the docs/05 §8.2 validation rule are released ({n_cases} cases). "
            f"The attempt log of this build lists {tried} attempts, {kept} validated; the rest were "
            "dropped with a logged reason. OTLP delta sums, exponential histograms and summaries are "
            "skipped by the converter."
        ),
        "rai:dataCollectionTimeframe": window,
        "rai:dataPreprocessingProtocol": (
            "Leakage scrubbing in the Collector, again at packaging and by Infralume's converter "
            "(feature-flag attributes, flagd and fault-tool telemetry, deny-listed tokens); conversion "
            "of OTLP to the canonical telemetry contracts with veyltrace_infralume.otlp; exact repeat "
            "rows across Collector requests dropped for unique-key tables."
        ),
        "rai:dataManipulationProtocol": (
            "Host identity replaced (user name, host name, LAN IPs → fixed placeholders); flag keys "
            "hashed; injected images carry neutral tags. No values are imputed or resampled."
        ),
        "rai:dataImputationProtocol": "None.",
        "rai:dataAnnotationProtocol": (
            "Each answer key is written by the orchestrator from what it injected (service, container, "
            "fault class, times, parameters) and the validation result; there is no manual labelling."
        ),
        "rai:dataAnnotationPlatform": "lab/campaign.py (code/lab/campaign.py).",
        "rai:dataAnnotationAnalysis": (
            "Validation rule of docs/05 §8.2 (share of requests slow for their page, and error rate)."
        ),
        "rai:annotationsPerItem": "One machine-generated answer key per case.",
        "rai:annotatorDemographics": "Not applicable: no human annotators.",
        "rai:machineAnnotationTools": "lab/campaign.py and lab/vlab/validate.py (in code/).",
        "rai:personalSensitiveInformation": (
            "None. Traffic is synthetic (load generator); records contain demo product names and "
            "generated orders only; host identity is replaced."
        ),
        "rai:dataBiases": (
            "Fault types, targets and severities follow the lab's own catalog and plan grid; one "
            "benchmark application per profile; synthetic load at 10 or 30 users; only faults with "
            "user-visible impact are kept, so silent faults are under-represented."
        ),
        "rai:dataLimitations": " ".join(LAPTOP_THREATS),
        "rai:dataUseCases": (
            "Evaluating root-cause analysis methods for microservice incidents. Not a measure of "
            "production traffic or of any vendor's system."
        ),
        "rai:dataSocialImpact": (
            "Low: no people are represented. Over-trusting results from one laptop testbed is the main "
            "risk, which the datasheet's threats section addresses."
        ),
        "rai:dataReleaseMaintenancePlan": (
            "Versioned releases with a DOI; corrections ship as a new version with a changelog; the "
            "MANIFEST.json hashes identify each file."
        ),
    }


def croissant(
    dataset: str,
    version: str,
    date: str,
    url: str | None,
    s: Stats,
    n_cases: int,
    manifest: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Croissant 1.0 JSON-LD with the RAI fields: one FileSet per telemetry table (cases/*/telemetry/),
    FileObjects for the answer key and the lab metadata, and a RecordSet per table built from the
    contract schemas. ``contentUrl`` is relative until the hosting record exists."""
    context = {
        "@language": "en",
        "@vocab": "https://schema.org/",
        "sc": "https://schema.org/",
        "cr": "http://mlcommons.org/croissant/",
        "rai": "http://mlcommons.org/croissant/RAI/",
        "dct": "http://purl.org/dc/terms/",
        "citeAs": "cr:citeAs",
        "column": "cr:column",
        "conformsTo": "dct:conformsTo",
        "data": {"@id": "cr:data", "@type": "@json"},
        "dataType": {"@id": "cr:dataType", "@type": "@vocab"},
        "examples": {"@id": "cr:examples", "@type": "@json"},
        "extract": "cr:extract",
        "field": "cr:field",
        "fileProperty": "cr:fileProperty",
        "fileObject": "cr:fileObject",
        "fileSet": "cr:fileSet",
        "format": "cr:format",
        "includes": "cr:includes",
        "isLiveDataset": "cr:isLiveDataset",
        "jsonPath": "cr:jsonPath",
        "key": "cr:key",
        "md5": "cr:md5",
        "parentField": "cr:parentField",
        "path": "cr:path",
        "recordSet": "cr:recordSet",
        "references": "cr:references",
        "regex": "cr:regex",
        "repeated": "cr:repeated",
        "replace": "cr:replace",
        "separator": "cr:separator",
        "source": "cr:source",
        "subField": "cr:subField",
        "transform": "cr:transform",
    }
    distribution: list[dict[str, Any]] = []
    record_sets: list[dict[str, Any]] = []
    for name, stem in [(n, st) for _, n, st in SIGNALS.values()] + [(EVENTS, "events")]:
        set_id = f"{stem}-files"
        distribution.append(
            {
                "@type": "cr:FileSet",
                "@id": set_id,
                "name": set_id,
                "encodingFormat": PARQUET_MIME,
                "includes": f"cases/*/telemetry/{stem}.parquet",
            }
        )
        info = io.contract_info(name)
        record_sets.append(_record_set(stem, io.arrow_schema(name), {"fileSet": {"@id": set_id}}, info.key))
    for rel, rs_id, schema, key in (
        ("answer_keys/answer_key.parquet", "answer_key", io.arrow_schema(ANSWER_KEY), ("case_id",)),
        ("metadata/lab_metadata.parquet", "lab_metadata", METADATA_SCHEMA, ("case_id",)),
    ):
        distribution.append(
            {
                "@type": "cr:FileObject",
                "@id": rel,
                "name": rel,
                "contentUrl": rel,
                "encodingFormat": PARQUET_MIME,
                "sha256": manifest[rel]["sha256"],
            }
        )
        record_sets.append(_record_set(rs_id, schema, {"fileObject": {"@id": rel}}, key))
    return {
        "@context": context,
        "@type": "sc:Dataset",
        "conformsTo": [CROISSANT, CROISSANT_RAI],
        "name": f"VeylLab {dataset}",
        "description": (
            f"VeylLab {dataset}: {n_cases} validated fault-injection cases recorded on a laptop lab, "
            "as canonical telemetry Parquet per case with separate answer keys and lab metadata."
        ),
        "url": url or "",
        "license": DATA_LICENCE,
        "creator": _creators(),
        "datePublished": date,
        "version": version,
        "inLanguage": "en",
        "isLiveDataset": False,
        "keywords": ["root-cause analysis", "microservices", "fault injection", "observability", "AIOps"],
        "distribution": distribution,
        "recordSet": record_sets,
        **rai_fields(s, n_cases),
    }


def _table(rows: Iterable[tuple[str, ...]], head: tuple[str, ...]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows])


def datasheet(dataset: str, version: str, s: Stats, n_cases: int, size: int, blockers: Sequence[str]) -> str:
    """DATASHEET.md, after the question groups of "Datasheets for Datasets" (Gebru et al.)."""
    labels = _table(((k, str(v)) for k, v in sorted(s.by_label.items())), ("fault_label", "cases"))
    systems = _table(((k, str(v)) for k, v in sorted(s.by_system.items())), ("system", "cases"))
    tried = _table(
        ((k, str(v), str(s.attempts_kept[k])) for k, v in sorted(s.attempts.items())),
        ("fault", "attempts", "validated"),
    )
    hosts = "\n".join(f"- `{h}`" for h in s.hosts) or "- none recorded"
    status = (
        "Draft. Do not publish until these are resolved:\n" + "\n".join(f"- {b}" for b in blockers)
        if blockers
        else "Ready for review; publishing is a manual step."
    )
    threats = "\n".join(f"- {t}" for t in LAPTOP_THREATS)
    return f"""# Datasheet: VeylLab {dataset} {version}

Status: {status}

## Motivation

VeylLab is a fault-injection dataset for evaluating root-cause analysis (RCA) of microservice incidents.
It was recorded with the Veyltrace lab (`code/lab/`, docs/05 of the Veyltrace repository): each case holds
the telemetry of one controlled fault (or none, for a control) together with the Kubernetes change records
of the same window, and a separate answer key for scoring.

## Composition

- {n_cases} cases (no-fault controls: {s.no_fault}); {size} bytes of telemetry, answer keys and metadata.
- One folder per case, `cases/<case_id>/telemetry/{{spans,metrics,logs,events}}.parquet`, in the canonical
  telemetry contracts of Veyltrace (docs/03 §2.2-§2.5). `case_id` is opaque.
- `answer_keys/answer_key.parquet`: one row per case (docs/03 §13.1), including `validated` and
  `sli_impact_json`. It is the ground truth and lives apart from the telemetry on purpose.
- `metadata/lab_metadata.parquet`: host spec, tool and image versions, durations, clock skew and
  baseline check per case. Answer keys and metadata may name tools; `cases/` never does.

{systems}

{labels}

## Collection process

Every case follows the per-case protocol of docs/05 §8.1 and is kept only if the validation rule of
docs/05 §8.2 passes. Attempts in the attempt log used for this build (all attempts in the captures
folder, kept or not):

{tried if s.attempts else "No attempt log was found."}

Capture dates (UTC): {f"{s.first_day} to {s.last_day}" if s.first_day else "not recorded"}.
Hosts (`metadata/lab_metadata.parquet`, `host_json`):

{hosts}

## Threats from the laptop setup

{threats}

{_skew_text(s)}

## Preprocessing

Leakage scrubbing runs in the Collector, at packaging and in Infralume's converter (docs/05 §11):
feature-flag attributes, flagd and fault-tool telemetry are dropped, host identity is replaced, and every
case is scanned for deny-listed tokens before it enters the release. Conversion from OTLP uses
`veyltrace_infralume.otlp` (version in `MANIFEST.json`).

## Uses

Intended: offline evaluation of RCA methods, with the answer keys used only for scoring. Not intended:
claims about production systems, or training a model on the answer keys of the evaluation split.

## Distribution and licence

Data (`cases/`, `answer_keys/`, `metadata/`): CC BY 4.0 ({DATA_LICENCE}). Code (`code/`): Apache-2.0.
Third-party software and its licences: `THIRD_PARTY_LICENSES.md`; attribution: `NOTICE`.

## Maintenance

The Veyltrace authors maintain the dataset. Corrections ship as a new version; `MANIFEST.json`
lists every file with its SHA-256.
"""


def notice(version: str, systems: Iterable[str]) -> str:
    present = set(systems)
    rows = [t for t in THIRD_PARTY if t.system is None or t.system in present]
    lines = "\n".join(f"- {t.name} {t.version} ({t.licence}): {t.role}." for t in rows)
    return f"""VeylLab {version}
Copyright 2026 the Veyltrace authors.

The data in cases/, answer_keys/ and metadata/ is licensed under CC BY 4.0
({DATA_LICENCE}). The code in code/ is licensed under the Apache License 2.0
(LICENSE, {CODE_LICENCE}).

The telemetry was recorded from the systems under test named below. The release
redistributes recordings of their behaviour and the vendored Online Boutique
manifest (Copyright Google LLC, Apache-2.0, unchanged, with its licence header).

{lines}

Systems under test of the VeylLab lab: Online Boutique (GoogleCloudPlatform/microservices-demo,
profile `ob`) and the OpenTelemetry Demo (open-telemetry/opentelemetry-demo, the OpenTelemetry
Authors, profile `otel`). Systems recorded in this release: {", ".join(sorted(present)) or "none"}.
"""


def third_party_md() -> str:
    rows = ((t.name, t.version, t.licence, t.role, f"{t.check}: {t.source}") for t in THIRD_PARTY)
    return (
        "# Third-party software\n\nEach licence was read from the project's LICENSE file "
        "(GitHub licence API, 2026-11-29).\n\n"
        + _table(rows, ("Software", "Version", "Licence", "Role", "Checked"))
        + "\n"
    )


def licence_data_md() -> str:
    return (
        "# Data licence\n\nThe files in `cases/`, `answer_keys/` and `metadata/` are licensed under the "
        f"Creative Commons Attribution 4.0 International licence (CC BY 4.0): {DATA_LICENCE}legalcode\n\n"
        'Attribution: "VeylLab, the Veyltrace authors", with the dataset DOI once it is minted.\n'
    )


#: The Infralume case id rule (05 §9): 12 lowercase hex, so it is always one safe path segment.
CASE_ID = re.compile(r"[0-9a-f]{12}")


def _staging(out: Path) -> Path:
    """A fresh sibling folder to build into. ``out`` must be absent, empty or an earlier build;
    a folder that is none of these is refused and left alone."""
    if out.exists() and any(out.iterdir()) and not (out / "MANIFEST.json").is_file():
        raise FileExistsError(f"{out} exists and is not a release build (no MANIFEST.json)")
    work = out.with_name(f".{out.name}.building")
    if work.exists():  # left over from a build that was killed
        shutil.rmtree(work)
    work.mkdir(parents=True)
    return work


def _swap_in(work: Path, out: Path) -> None:
    """Replace ``out`` with the finished build; the earlier build goes only once the new one is
    complete, so a failed run keeps it."""
    old = out.with_name(f".{out.name}.old")
    if old.exists():
        shutil.rmtree(old)
    if out.exists():
        out.rename(old)
    work.rename(out)
    if old.exists():
        shutil.rmtree(old)


def build(
    cases: Sequence[Case],
    out: Path,
    *,
    dataset: str,
    version: str,
    date: str,
    settings: Mapping[str, Any],
    provenance: Mapping[str, Any],
    attempts: Sequence[Mapping[str, Any]] = (),
    url: str | None = None,
) -> Report:
    """Write the release layout into ``out``. A case that fails conversion or the leak scan is left
    out and reported; the build goes on with the rest. The build is written next to ``out`` and
    moved into place at the end, so a run that fails keeps an earlier build. Nothing is uploaded."""
    work = _staging(out)
    try:
        report = _build_into(
            cases, work, dataset=dataset, version=version, date=date, settings=settings,
            provenance=provenance, attempts=attempts, url=url,
        )  # fmt: skip
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    _swap_in(work, out)
    report.out = out
    return report


def _build_into(
    cases: Sequence[Case],
    out: Path,
    *,
    dataset: str,
    version: str,
    date: str,
    settings: Mapping[str, Any],
    provenance: Mapping[str, Any],
    attempts: Sequence[Mapping[str, Any]],
    url: str | None,
) -> Report:
    report = Report(out)
    kept: list[Case] = []
    for case in cases:
        if not CASE_ID.fullmatch(case.case_id):  # used as a path component below
            report.rejected[case.capture_id] = [f"case_id {case.case_id!r} is not 12 lowercase hex (05 §9)"]
            continue
        try:
            payloads = convert_case(case.packaged, settings)
        except (CaseRejected, ContractValidationError, ValueError, OSError) as exc:
            report.rejected[case.capture_id] = [f"conversion: {type(exc).__name__}: {exc}"]
            continue
        if hits := leak_scan(payloads):
            report.rejected[case.capture_id] = hits
            continue
        folder = out / "cases" / case.case_id
        for stem, payload in payloads.items():
            _write(folder / "telemetry" / f"{stem}.parquet", payload)
        _write(
            folder / "case.json",
            canonical_json({"case_id": case.case_id, "dataset": dataset, "system": case.system}) + "\n",
        )
        kept.append(case)
        report.cases.append(case.case_id)
    keys = [{c: case.key.get(c) for c in sorted(COLUMNS)} for case in kept]
    if keys:
        io.write_path(ANSWER_KEY, keys, out / "answer_keys" / "answer_key.parquet")
    else:
        io.write_path(ANSWER_KEY, io.empty_table(ANSWER_KEY), out / "answer_keys" / "answer_key.parquet")
    meta = pa.Table.from_pylist([_metadata_row(c) for c in kept], schema=METADATA_SCHEMA)
    _write(out / "metadata" / "lab_metadata.parquet", _parquet(meta))
    for src in _code_files():
        _write(out / "code" / "lab" / src.relative_to(LAB_DIR), src.read_bytes())
    _write(out / "LICENSE", (REPO_DIR / "LICENSE").read_bytes())
    _write(out / "LICENSE-DATA.md", licence_data_md())
    _write(out / "NOTICE", notice(version, (c.system for c in kept)))
    _write(out / "THIRD_PARTY_LICENSES.md", third_party_md())

    if len(kept) < TARGET_VALIDATED:
        report.blockers.append(
            f"{len(kept)} validated cases, below the target of {TARGET_VALIDATED} (05 §12, FR-33)"
        )
    if not url:
        report.blockers.append("no hosting URL: Croissant `url` is empty until the Zenodo record exists")
    if report.rejected:
        report.blockers.append(f"{len(report.rejected)} case(s) left out by conversion or the leak scan")
    stats = _stats(kept, attempts)
    size = sum(
        p.stat().st_size
        for d in ("cases", "answer_keys", "metadata")
        for p in (out / d).rglob("*")
        if p.is_file()
    )
    _write(out / "DATASHEET.md", datasheet(dataset, version, stats, len(kept), size, report.blockers))
    manifest = _manifest(out)
    doc = croissant(dataset, version, date, url, stats, len(kept), manifest)
    _write(out / "croissant.json", json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    manifest = _manifest(out)
    record = {
        "dataset": dataset,
        "version": version,
        "date": date,
        "status": "draft" if report.blockers else "review",
        "publishable": not report.blockers,
        "blockers": report.blockers,
        "cases": len(kept),
        "rejected": len(report.rejected),
        "provenance": dict(provenance),
        "files": manifest,
    }
    _write(out / "MANIFEST.json", json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    report.files = len(manifest) + 1
    report.bytes = sum(int(f["bytes"]) for f in manifest.values())
    return report


def _manifest(out: Path) -> dict[str, dict[str, Any]]:
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "MANIFEST.json")
    return {
        p.relative_to(out).as_posix(): {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "bytes": p.stat().st_size,
        }
        for p in files
    }


def provenance(resolved_infralume_sha: str, code_commit: str | None) -> dict[str, Any]:
    """Versions that make the conversion reproducible."""
    try:
        infralume = importlib_metadata.version("veyltrace-infralume")
    except importlib_metadata.PackageNotFoundError:
        infralume = None
    return {
        "infralume_version": infralume,
        "infralume_config_sha256": resolved_infralume_sha,
        "code_commit": code_commit,
    }
