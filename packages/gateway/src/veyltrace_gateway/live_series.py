"""`GET /live/series` (06 §3.4): recent RED series of the live buffer, for display only.

Why Anomara's SLI builders: the console's entry-service charts then show the very series the
alert watcher's `detect_alert` judges (03-anomara §3.8 step 2), and the gateway writes no
aggregation of its own (package rule 1). `latency` and `errors` are Anomara's latency and error
SLIs per `slo.bucket_s` bucket: the entry spans' `latency_p99` (ms) and `error_rate` (ratio),
buckets with fewer than `slo.min_spans` entry spans skipped (Anomara's rule), or, when the buffer
holds no spans, the entry services' metric SLIs; `sli` names which one.
`span_rate` (1/s) is a plain count of the service's spans per bucket divided by the bucket length:
throughput for the chart, which no detector reads. Entry services come from Causalith's shared
rule on the buffer's call pairs, with `live.system`'s hints. Nothing here reaches a run.

A service the buffer does not hold gives no series (200 with an empty list), so a console polling
before data arrives needs no special case. At most `api.series_max_points` points per series,
every n-th point as on the run series route.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final, Literal, cast, get_args

import numpy as np
import pyarrow as pa

from veyltrace_anomara.settings import anomara_config
from veyltrace_anomara.slis import (
    LATENCY,
    Sli,
    client_like,
    metric_slis,
    span_call_pairs,
    span_parents,
    trace_slis,
)
from veyltrace_causalith.entry import entry_config, entry_services
from veyltrace_core.io import TELEMETRY
from veyltrace_gateway.api_models import LiveSeries, LiveSeriesLine
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.snapshot import window

__all__ = ["SIGNALS", "Signal", "live_series"]

Signal = Literal["latency", "errors", "span_rate"]
SIGNALS: Final[tuple[str, ...]] = get_args(Signal)
_NS_PER_S: Final = 1_000_000_000
_SPAN_RATE: Final = "span_rate"


def _thin(t: Sequence[int], x: Sequence[float], max_points: int) -> tuple[list[int], list[float]]:
    step = -(-len(t) // max_points) if t else 1
    return [int(v) for v in t[::step]], [float(v) for v in x[::step]]


def _span_rate(spans: pa.Table, service: str, bucket_ns: int) -> tuple[list[int], list[float]]:
    starts = np.asarray(spans.column("start_ns").to_numpy(), dtype=np.int64)
    mine = np.asarray([s == service for s in spans.column("service").to_pylist()], dtype=np.bool_)
    buckets, counts = np.unique(np.floor_divide(starts[mine], bucket_ns), return_counts=True)
    per_s = bucket_ns / _NS_PER_S
    return [int(b) * bucket_ns for b in buckets], [float(c) / per_s for c in counts]


def live_series(
    buffer: LiveBuffer,
    anomara: Any,
    system: str,
    service: str | None,
    signal: Signal | None,
    max_points: int,
) -> LiveSeries:
    """The display series of `service` (default: every entry service) and `signal` (default: all
    three). `anomara` is the Anomara EngineConfig, as the watcher gets it."""
    slo = anomara_config(anomara).slo
    stats = buffer.stats()
    empty = LiveSeries(bucket_s=slo.bucket_ns // _NS_PER_S, entry_services=[], series=[])
    if stats.newest_ns is None or stats.oldest_ns is None:
        return empty
    tables = {s: window(buffer, s, stats.oldest_ns, stats.newest_ns) for s in TELEMETRY}
    spans, metrics = tables["spans"], tables["metrics"]
    services = sorted(
        {
            cast(str, s)
            for name in ("spans", "metrics")
            for s in tables[name].column("service").to_pylist()
            if s
        }
    )
    pairs = span_call_pairs(spans) if spans.num_rows else []
    entries = entry_services(pairs, services, system, entry_config(anomara.section("causalith")))
    wanted = [service] if service is not None else entries
    lines: list[LiveSeriesLine] = []
    parents = span_parents(spans) if spans.num_rows else []
    client = client_like(spans, slo) if spans.num_rows else []
    for name in wanted:
        if name not in services:
            continue
        slis: list[Sli] = (
            trace_slis(spans, parents, client, name, slo)
            if spans.num_rows
            else metric_slis(metrics, name, slo)
        )
        for sli in slis:
            kind: Signal = "latency" if sli.kind == LATENCY else "errors"
            if signal in (None, kind) and sli.t.size:
                t, x = _thin(sli.t.tolist(), sli.x.tolist(), max_points)
                lines.append(
                    LiveSeriesLine(service=name, signal=kind, sli=sli.signal, unit=sli.unit, t_ns=t, value=x)
                )
        if spans.num_rows and signal in (None, _SPAN_RATE):
            t, x = _thin(*_span_rate(spans, name, slo.bucket_ns), max_points)
            if t:
                lines.append(
                    LiveSeriesLine(
                        service=name, signal=_SPAN_RATE, sli=_SPAN_RATE, unit="1/s", t_ns=t, value=x
                    )
                )
    return LiveSeries(bucket_s=slo.bucket_ns // _NS_PER_S, entry_services=entries, series=lines)
