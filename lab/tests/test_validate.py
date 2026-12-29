"""05 §13: the validation rule on synthetic SLI series (breach, no breach, no-fault control)."""

import json
from pathlib import Path

import pytest
from vlab.validate import (
    ABS_FLOOR,
    BUCKET_S,
    MIN_PAGE_REQUESTS,
    RULE,
    WINDOW_S,
    Bucket,
    Request,
    buckets,
    evaluate,
    p95,
    page_limits,
    page_of,
    validate_capture,
)

S = 1_000_000_000
T = 1_800_000_000 * S  # t_inject
AFTER = WINDOW_S // BUCKET_S  # 10 buckets in the rule window


def _series(
    after_slow: list[float | None],
    base_slow: float = 0.0,
    base_err: float = 0.0,
    after_err: float | None = None,
) -> list[Bucket]:
    """20 baseline buckets (10 min) with a little noise in the slow share, then the post-injection
    buckets, padded with the baseline level to the full window. ``None`` is a silent (empty) bucket."""
    base = [Bucket(i, 100, 70.0, base_err, base_slow + (i % 3) / 200) for i in range(-20, 0)]
    err = base_err if after_err is None else after_err
    padded = after_slow + [base_slow] * (AFTER - len(after_slow))
    return base + [
        Bucket(i, 0, None, None, None) if v is None else Bucket(i, 100, 70.0, err, v)
        for i, v in enumerate(padded)
    ]


def test_two_consecutive_buckets_over_threshold_validate_a_fault() -> None:
    v = evaluate(_series([0.0, 0.3, 0.4, 0.0]), is_no_fault=False)
    assert (v.validated, v.reason) == (True, "impact")
    assert v.impact["slow_share"]["first_breach_s"] == BUCKET_S
    assert json.loads(v.sli_impact_json)["reason"] == "impact"


def test_a_single_spike_is_not_enough() -> None:
    v = evaluate(_series([0.3, 0.0, 0.3, 0.0]), is_no_fault=False)
    assert (v.validated, v.reason) == (False, "no_impact")


def test_breaches_with_a_normal_bucket_between_are_not_consecutive() -> None:
    # Regression (#222 review): breaches at buckets 0 and 9 used to count as a run.
    v = evaluate(_series([0.3, *[0.0] * 8, 0.3]), is_no_fault=False)
    assert (v.validated, v.impact["slow_share"]["first_breach_s"]) == (False, None)


def test_first_breach_comes_from_the_bucket_index() -> None:
    v = evaluate(_series([0.0, 0.0, 0.0, 0.5, 0.5]), is_no_fault=False)
    assert v.impact["slow_share"]["first_breach_s"] == 3 * BUCKET_S


def test_a_fully_silent_window_is_an_outage() -> None:
    # Regression (#222 review): F08 on frontend leaves no server spans; that is impact, not "no_impact".
    v = evaluate(_series([None] * AFTER), is_no_fault=False)
    assert (v.validated, v.reason) == (True, "impact")
    assert v.impact["silent_after_buckets"] == AFTER
    assert v.impact["slow_share"]["first_breach_s"] == 0


def test_two_silent_buckets_breach_and_a_missing_bucket_counts_as_silent() -> None:
    assert evaluate(_series([0.0, None, None]), is_no_fault=False).validated
    series = [b for b in _series([]) if b.index not in (4, 5)]  # dropped from the series entirely
    v = evaluate(series, is_no_fault=False)
    assert v.validated and v.impact["silent_after_buckets"] == 2


def test_a_breach_after_the_five_minute_window_does_not_count() -> None:
    v = evaluate(_series([0.0] * AFTER + [0.5, 0.5]), is_no_fault=False)
    assert not v.validated


def test_error_rate_alone_can_validate() -> None:
    v = evaluate(_series([0.0, 0.0, 0.0], base_err=0.0, after_err=0.2), is_no_fault=False)
    assert v.validated and v.impact["error_rate"]["first_breach_s"] == 0
    assert v.impact["slow_share"]["first_breach_s"] is None


def test_the_floors_are_pinned() -> None:
    assert ABS_FLOOR == {"slow_share": 0.01, "error_rate": 0.005}
    # Flat baseline: the absolute floors set the thresholds exactly (median + 5 × floor).
    v = evaluate([Bucket(i, 100, 70.0, 0.0, 0.0) for i in range(-20, AFTER)], is_no_fault=False)
    assert v.impact["slow_share"]["threshold"] == pytest.approx(0.05)
    assert v.impact["error_rate"]["threshold"] == pytest.approx(0.025)


def test_zero_error_baseline_needs_more_than_one_failed_request() -> None:
    # 1 failure in 300 requests is 0.33%: below the 0.5-point floor, so no breach.
    v = evaluate(_series([0.0, 0.0], base_err=0.0, after_err=1 / 300), is_no_fault=False)
    assert not v.validated


def test_no_fault_control_is_kept_only_without_breach() -> None:
    clean = evaluate(_series([0.01, 0.02, 0.0]), is_no_fault=True)
    assert (clean.validated, clean.reason) == (True, "clean_control")
    noisy = evaluate(_series([0.3, 0.3]), is_no_fault=True)
    assert (noisy.validated, noisy.reason) == (False, "control_breached")
    spread = evaluate(_series([0.0, 0.3, 0.0, 0.0, 0.0, 0.3]), is_no_fault=True)
    assert spread.validated  # breaches at buckets 1 and 5 are not a run


def _traffic(first: int, last: int, home_ms: float | None = None) -> list[Request]:
    """Buckets ``first`` … ``last - 1`` of the lab's real mix (#704): 10 home pages in 90 requests. The
    home page takes 100 ms in 4 or 6 of the 10, so 4.4% or 6.7% of all requests are slow."""
    out = []
    for i in range(first, last):
        slow_homes = 4 if (i // 2) % 2 else 6  # the pooled p95 is 12 ms, then 100 ms, two buckets at a time
        for j in range(90):
            home = j < 10
            ms = (home_ms or (100.0 if j < slow_homes else 12.0)) if home else 8.0
            start = T + (i * 90 + j) * BUCKET_S * S // 90
            out.append(Request(start, ms, False, "GET /" if home else "GET /cart"))
    return out


def test_a_page_that_is_slow_by_nature_does_not_breach() -> None:
    # Regression (#704): the pooled p95 of this healthy traffic flips between 8 and 100 ms, and the rule
    # called two flips in a row an impact.
    series = buckets(_traffic(-20, AFTER), T, first_index=-20)
    assert {b.p95_ms for b in series} == {12.0, 100.0}
    v = evaluate(series, is_no_fault=True)
    assert (v.validated, v.reason) == (True, "clean_control")
    assert v.impact["slow_share"]["max_after"] == 0.0


def test_the_same_page_breaches_when_it_gets_slower_than_its_own_normal() -> None:
    v = evaluate(buckets(_traffic(-20, 0) + _traffic(0, AFTER, home_ms=400.0), T), is_no_fault=False)
    assert v.validated and v.impact["slow_share"]["max_after"] == pytest.approx(10 / 90, abs=1e-4)


def test_page_limits_use_the_ratio_or_the_margin_and_skip_rare_pages() -> None:
    n = MIN_PAGE_REQUESTS
    fast, slow = [Request(0, 1.0, False, "a")] * n, [Request(0, 100.0, False, "b")] * n
    assert page_limits([*fast, *slow, *[Request(0, 5.0, False, "rare")] * (n - 1)]) == {"a": 11.0, "b": 150.0}


def test_requests_to_a_page_without_a_limit_count_for_errors_only() -> None:
    rare = [Request(T + j * S, 9000.0, j % 2 == 0, "GET /rare") for j in range(10)]
    b = buckets(_traffic(-20, 1) + rare, T)[20]
    assert (b.n, b.slow_share, b.error_rate) == (100, 0.0, 0.05)


@pytest.mark.parametrize(
    ("attrs", "page"),
    [
        ({"http.method": "GET", "http.target": "/product/OLJCESPC7Z?x=1"}, "GET /product/{id}"),
        ({"http.request.method": "POST", "url.path": "/cart"}, "POST /cart"),
        ({"http.method": "GET", "http.route": "/", "http.target": "/?a"}, "GET /"),
        ({}, "server"),
    ],
)
def test_page_names(attrs: dict[str, str], page: str) -> None:
    attributes = [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]
    assert page_of({"name": "server", "attributes": attributes}) == page


def test_short_baseline_is_not_validated() -> None:
    series = [Bucket(i, 100, 70, 0, 0) for i in range(-3, 0)] + [Bucket(i, 100, 900, 0, 1) for i in (0, 1)]
    assert evaluate(series, is_no_fault=False).reason == "insufficient_baseline"


def test_p95_is_nearest_rank() -> None:
    assert p95(list(range(1, 101))) == 95
    assert p95([5.0]) == 5.0


def test_buckets_align_to_injection_and_keep_empty_ones() -> None:
    spans = [
        Request(T - 1, 10.0, False),
        Request(T, 20.0, True),
        Request(T + BUCKET_S * S - 1, 30.0, False),
        Request(T + 3 * BUCKET_S * S, 40.0, False),
    ]
    got = buckets(spans, T, first_index=-2)
    assert [(b.index, b.n, b.error_rate) for b in got][:5] == [
        (-2, 0, None), (-1, 1, 0.0), (0, 2, 0.5), (1, 0, None), (2, 0, None),
    ]  # fmt: skip
    assert got[-1].index == AFTER - 1  # always reaches the end of the rule window


def _span(t: int, ms: int, kind: int = 2, err: bool = False, path: str = "/cart") -> dict[str, object]:
    return {
        "kind": kind,
        "startTimeUnixNano": str(t),
        "endTimeUnixNano": str(t + ms * 1_000_000),
        "status": {"code": 2} if err else {},
        "attributes": [{"key": "http.target", "value": {"stringValue": path}}],
    }


def _req(service: str, spans: list[dict[str, object]]) -> str:
    res = {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]}
    return json.dumps({"resourceSpans": [{"resource": res, "scopeSpans": [{"spans": spans}]}]}) + "\n"


def test_validate_capture_reads_the_users_requests_to_the_frontend(tmp_path: Path) -> None:
    otlp = tmp_path / "otlp"
    otlp.mkdir()
    before = [_span(T - j * 5 * S, 20) for j in range(1, 121)]  # 10 min of fast requests
    slow = [_span(T + j * 5 * S, 900) for j in range(0, 24)]  # 2 min of slow ones
    rest = [_span(T + 120 * S + j * 5 * S, 20) for j in range(0, 36)]  # then healthy again
    other = [_span(T + j * S, 5000) for j in range(10)]  # a slow backend must not count
    client = [_span(T + j * S, 5000, kind=3) for j in range(10)]  # nor client spans
    client += [_span(T + j * S, 5000, path="/_healthz") for j in range(10)]  # nor Kubernetes' probes
    (otlp / "traces.jsonl").write_text(
        _req("frontend", before + slow + rest + client) + _req("cartservice", other), encoding="utf-8"
    )
    v = validate_capture(tmp_path, {"t_inject_ns": T, "is_no_fault": False})
    assert v.validated and v.impact["p95_ms"]["max_after"] == 900.0
    assert json.loads(v.sli_impact_json)["rule"] == RULE


def test_no_fault_capture_uses_the_orchestrator_reference_time(tmp_path: Path) -> None:
    # F14 keys have null t_inject_ns (03 §13.1); the reference time comes from orchestrator.json.
    otlp = tmp_path / "otlp"
    otlp.mkdir()
    steady = [_span(T + j * 5 * S, 20) for j in range(-120, 60)]
    (otlp / "traces.jsonl").write_text(_req("frontend", steady), encoding="utf-8")
    (tmp_path / "orchestrator.json").write_text(
        json.dumps({"t_inject_ns": T, "t_capture_start_ns": T - 600 * S}), encoding="utf-8"
    )
    v = validate_capture(tmp_path, {"t_inject_ns": None, "is_no_fault": True})
    assert (v.validated, v.reason) == (True, "clean_control")
    assert validate_capture(tmp_path / "missing", {"t_inject_ns": None, "is_no_fault": True}).reason == (
        "no_reference_time"
    )
