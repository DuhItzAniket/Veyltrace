"""The 05 §8.2 validation rule: keep a case only if user-facing impact is measurable.

SLIs are the share of slow requests and the error rate of the entry service's server spans in 30 s
buckets, aligned to the injection time. A request is slow when it takes clearly longer than its own
page did in the baseline (`page_limits`), so a page that is slow by nature does not count
(ADR 20261229-ak-lab-page-slo). The baseline gives each SLI a median and a MAD; a fault case is
validated when, within 5 minutes after ``t_inject``, at least 2 consecutive buckets exceed
``median + k × MAD`` for either SLI. A no-fault control is validated only when no such breach occurs.
"""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vlab.answer_key import canonical_json

ENTRY_SERVICE = "frontend"  # OB's entry service (05 §8.2 rule 1)
SPAN_KIND_SERVER = 2  # OTLP SpanKind
STATUS_ERROR = 2  # OTLP StatusCode
BUCKET_S = 30  # 05 §8.2 rule 1
K = 5  # 05 §8.2 rule 3 (a priori)
WINDOW_S = 300  # 05 §8.2 rule 3: N = 5 min after t_inject
CONSECUTIVE = 2  # 05 §8.2 rule 3
MAD_FLOOR_FRAC = 0.01  # 05 §8.2 rule 2: MAD floored at 1% of the median (a priori)
#: Absolute MAD floors (a priori, ADR 20261110-cl-lab-validation): with an error-free baseline the
#: median and MAD are 0, and "1% of the median" would make one failed request a breach. With K = 5
#: they mean: 5% of requests slow, or 2.5% failed (slow_share: ADR 20261229-ak-lab-page-slo).
ABS_FLOOR = {"slow_share": 0.01, "error_rate": 0.005}
SLIS = ("slow_share", "error_rate")
#: A page's slow limit: max(SLOW_RATIO × its baseline p95, that p95 + SLOW_MARGIN_MS), the ratio of the
#: 05 §8.1 baseline check and a margin a user could notice at all (a priori; ADR 20261229-ak-lab-page-slo).
SLOW_RATIO = 1.5
SLOW_MARGIN_MS = 10.0
#: Fewer baseline requests than this give a page no p95 of its own; its requests count for errors only.
MIN_PAGE_REQUESTS = 20
#: Kubernetes probes are not users.
HEALTH_PAGES = frozenset({"/_healthz"})
#: The rule's name in ``sli_impact_json``; "05-8.2" is the pooled-p95 rule used up to 29 Dec 2026.
RULE = "05-8.2/page-slo"
#: Fewer baseline buckets than this (3 min) cannot give a stable median and MAD (a priori).
MIN_BASELINE_BUCKETS = 6


@dataclass(frozen=True)
class Request:
    """One server span of the entry service."""

    start_ns: int
    duration_ms: float
    error: bool
    page: str = ""


@dataclass(frozen=True)
class Bucket:
    index: int  # bucket number relative to t_inject (0 = the first bucket after injection)
    n: int
    p95_ms: float | None  # None when the bucket has no server span (the entry service was silent)
    error_rate: float | None
    slow_share: float | None  # requests slower than their page's limit, of those with a limit


def _resource_service(rs: Mapping[str, Any]) -> str | None:
    for attr in rs.get("resource", {}).get("attributes", []):
        if attr.get("key") == "service.name":
            return next(iter(attr.get("value", {}).values()), None)
    return None


def _attr(span: Mapping[str, Any], *names: str) -> str:
    got = {a.get("key"): next(iter(a.get("value", {}).values()), None) for a in span.get("attributes", [])}
    return next((str(got[n]) for n in names if got.get(n) is not None), "")


def page_of(span: Mapping[str, Any]) -> str:
    """The page a request asked for: method and path, without the query and with one name for every
    product page (they do the same work)."""
    path = _attr(span, "http.route", "http.target", "url.path").split("?")[0] or str(span.get("name", ""))
    if path.startswith("/product/"):
        path = "/product/{id}"
    return f"{_attr(span, 'http.method', 'http.request.method')} {path}".strip()


def entry_spans(otlp_dir: Path, service: str = ENTRY_SERVICE) -> Iterable[Request]:
    """Every user request to ``service`` in a raw capture (its server spans, without health probes)."""
    for path in sorted(otlp_dir.glob("traces*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                for rs in json.loads(line).get("resourceSpans", []):
                    if _resource_service(rs) != service:
                        continue
                    for ss in rs.get("scopeSpans", []):
                        for sp in ss.get("spans", []):
                            if sp.get("kind") != SPAN_KIND_SERVER:
                                continue
                            page = page_of(sp)
                            if page.split(" ")[-1] in HEALTH_PAGES:
                                continue
                            start = int(sp["startTimeUnixNano"])
                            duration_ms = (int(sp["endTimeUnixNano"]) - start) / 1e6
                            error = sp.get("status", {}).get("code") == STATUS_ERROR
                            yield Request(start, duration_ms, error, page)


def p95(values: Sequence[float]) -> float:
    """Nearest-rank 95th percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def page_limits(baseline: Iterable[Request]) -> dict[str, float]:
    """The duration (ms) above which a request to each page is slow, from the page's own baseline."""
    pages: dict[str, list[float]] = {}
    for r in baseline:
        pages.setdefault(r.page, []).append(r.duration_ms)
    typical = {page: p95(ms) for page, ms in pages.items() if len(ms) >= MIN_PAGE_REQUESTS}
    return {page: max(SLOW_RATIO * ms, ms + SLOW_MARGIN_MS) for page, ms in typical.items()}


def _bucket(index: int, group: Sequence[Request], limits: Mapping[str, float]) -> Bucket:
    if not group:
        return Bucket(index, 0, None, None, None)
    judged = [r.duration_ms > limits[r.page] for r in group if r.page in limits]
    return Bucket(
        index,
        len(group),
        p95([r.duration_ms for r in group]),
        sum(r.error for r in group) / len(group),
        sum(judged) / len(judged) if judged else 0.0,
    )


def buckets(
    spans: Iterable[Request],
    t_inject_ns: int,
    *,
    first_index: int | None = None,
    bucket_s: int = BUCKET_S,
) -> list[Bucket]:
    """Every bucket from ``first_index`` (default: the earliest span's) through the rule window,
    aligned to ``t_inject_ns``. A bucket without spans is kept with ``n = 0``: a silent entry
    service is an outage, not a missing data point (05 §8.2). The page limits come from the buckets
    before ``t_inject_ns``."""
    width = bucket_s * 1_000_000_000
    groups: dict[int, list[Request]] = {}
    for r in spans:
        groups.setdefault((r.start_ns - t_inject_ns) // width, []).append(r)
    lo = first_index if first_index is not None else min(groups, default=0)
    hi = max(WINDOW_S // bucket_s, max(groups, default=-1) + 1)
    limits = page_limits(r for i in range(lo, 0) for r in groups.get(i, []))
    return [_bucket(i, groups.get(i, []), limits) for i in range(lo, hi)]


def _sli(name: str, baseline: Sequence[float], after: Sequence[Bucket], k: float) -> dict[str, Any]:
    """Threshold and first breach of one SLI. ``after`` holds every bucket of the window in index
    order, so a run is adjacent by construction; a silent bucket breaches."""
    median = statistics.median(baseline)
    mad = statistics.median(abs(v - median) for v in baseline)
    floored = max(mad, MAD_FLOOR_FRAC * median, ABS_FLOOR[name])
    threshold = median + k * floored
    run, first = 0, None
    for b in after:
        value = getattr(b, name)
        run = run + 1 if value is None or value > threshold else 0
        if run >= CONSECUTIVE and first is None:
            first = (b.index - CONSECUTIVE + 1) * BUCKET_S
    seen = [getattr(b, name) for b in after if getattr(b, name) is not None]
    return {
        "median": round(median, 4),
        "mad": round(mad, 4),
        "threshold": round(threshold, 4),
        "max_after": round(max(seen, default=0.0), 4),
        "first_breach_s": first,
    }


@dataclass(frozen=True)
class Validation:
    validated: bool
    breach: bool
    reason: str
    impact: dict[str, Any]

    @property
    def sli_impact_json(self) -> str:
        return canonical_json(self.impact)


def _done(validated: bool, breach: bool, reason: str, impact: dict[str, Any]) -> Validation:
    return Validation(validated, breach, reason, {**impact, "reason": reason})


def evaluate(series: Sequence[Bucket], *, is_no_fault: bool, k: float = K) -> Validation:
    """Apply rules 2-4 to buckets from :func:`buckets`; a window bucket missing from ``series``
    counts as silent."""
    by_index = {b.index: b for b in series}
    after = [by_index.get(i, Bucket(i, 0, None, None, None)) for i in range(WINDOW_S // BUCKET_S)]
    base = [b for b in series if b.index < 0 and b.n > 0]  # silent baseline buckets carry no SLI
    impact: dict[str, Any] = {
        "rule": RULE,
        "entry_service": ENTRY_SERVICE,
        "bucket_s": BUCKET_S,
        "k": k,
        "window_s": WINDOW_S,
        "baseline_buckets": len(base),
        "silent_after_buckets": sum(b.n == 0 for b in after),
    }
    if len(base) < MIN_BASELINE_BUCKETS:
        return _done(False, False, "insufficient_baseline", impact)
    for name in SLIS:
        impact[name] = _sli(name, [getattr(b, name) for b in base], after, k)
    breach = any(impact[n]["first_breach_s"] is not None for n in SLIS)
    # Context for a reader, not part of the rule: the pooled p95 jitters in a healthy lab.
    impact["p95_ms"] = {
        "median_before": round(statistics.median(b.p95_ms for b in base if b.p95_ms is not None), 4),
        "max_after": round(max((b.p95_ms for b in after if b.p95_ms is not None), default=0.0), 4),
    }
    if is_no_fault:
        return _done(not breach, breach, "control_breached" if breach else "clean_control", impact)
    return _done(breach, breach, "impact" if breach else "no_impact", impact)


def reference_time_ns(capture_dir: Path, key: Mapping[str, Any]) -> int | None:
    """``t_inject_ns`` of a fault key; for a no-fault control (null in the key, 03 §13.1) the
    reference time the campaign recorded in orchestrator.json."""
    if key.get("t_inject_ns") is not None:
        return int(key["t_inject_ns"])
    orch = capture_dir / "orchestrator.json"
    if orch.is_file():
        t = json.loads(orch.read_text(encoding="utf-8")).get("t_inject_ns")
        return None if t is None else int(t)
    return None


def validate_capture(capture_dir: Path, key: Mapping[str, Any]) -> Validation:
    """The rule over one raw capture and its answer key."""
    t_ref = reference_time_ns(capture_dir, key)
    if t_ref is None:
        return _done(False, False, "no_reference_time", {"rule": RULE})
    first_index = None
    orch = capture_dir / "orchestrator.json"
    if orch.is_file():
        t_start = json.loads(orch.read_text(encoding="utf-8")).get("t_capture_start_ns")
        if t_start is not None:
            first_index = (int(t_start) - t_ref) // (BUCKET_S * 1_000_000_000)
    spans = entry_spans(capture_dir / "otlp")
    return evaluate(buckets(spans, t_ref, first_index=first_index), is_no_fault=bool(key["is_no_fault"]))
