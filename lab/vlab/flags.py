"""F10, exception via feature flag, for the `otel` profile (05 §4, §6, §7).

The `otel` profile runs (05 §4) but its faults are not built: plan files accept only `ob`, so
nothing here runs yet. What is fixed now is how an F10 case is labelled once it can run. 05 §6
leaves the mapping from flag to exception open ("per-flag mapping at X-06"), so no flag is
assumed to throw. Each F10 case is labelled from its own telemetry instead: `exception` if the
target service recorded an exception, else `error` (05 §6 F10 "To verify"). This module also
hashes flag keys for change records (05 §7).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from vlab.faults import Fault

#: Flags 05 §6 names for F09/F10 on the OpenTelemetry Demo; which of them throw is measured per case.
CANDIDATE_FLAGS = ("adFailure", "cartFailure", "paymentFailure", "productCatalogFailure")
#: OTel semantic conventions: an exception is a span event named "exception", or a log record with
#: an `exception.type` or `exception.message` attribute.
EXCEPTION_EVENT = "exception"
EXCEPTION_ATTRS = frozenset({"exception.type", "exception.message"})

#: The `otel` catalog entry. Its target is the plan entry's service, and the flag is a parameter.
#: `fault_class` here is the label when an exception record appears; see `fault_class`.
F10 = Fault("F10", "exception", "error", "code", "flagd/flag",
            {"L1": {"flag": None, "variant": "on"}}, targets=())  # fmt: skip


def hashed_flag(flag_key: str) -> str:
    """``sha256(flag_key)[:8]``: change records keep a usable key without naming the flag (05 §7)."""
    return hashlib.sha256(flag_key.encode()).hexdigest()[:8]


def _attr_keys(attrs: Any) -> set[str]:
    return {str(a.get("key")) for a in attrs or [] if isinstance(a, Mapping)}


def _service(resource: Mapping[str, Any]) -> str | None:
    for attr in resource.get("resource", {}).get("attributes", []) or []:
        if attr.get("key") == "service.name":
            return next(iter(attr.get("value", {}).values()), None)
    return None


def exception_records(otlp_dir: Path, service: str) -> int:
    """Exception span events and exception log records of ``service`` in a raw capture's OTLP JSON."""
    count = 0
    for path in sorted(otlp_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                req = json.loads(line)
                for rs in req.get("resourceSpans", []):
                    if _service(rs) == service:
                        for ss in rs.get("scopeSpans", []):
                            for span in ss.get("spans", []):
                                count += sum(e.get("name") == EXCEPTION_EVENT for e in span.get("events", []))
                for rl in req.get("resourceLogs", []):
                    if _service(rl) == service:
                        for sl in rl.get("scopeLogs", []):
                            for rec in sl.get("logRecords", []):
                                count += bool(_attr_keys(rec.get("attributes")) & EXCEPTION_ATTRS)
    return count


def fault_class(otlp_dir: Path, service: str) -> str:
    """The F10 case's `fault_class`: `exception` if ``service`` recorded one, else `error`."""
    return F10.fault_class if exception_records(otlp_dir, service) else "error"
