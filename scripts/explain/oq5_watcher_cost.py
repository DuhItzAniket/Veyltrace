"""06 OQ-5: what one alert-watcher check costs on a full live buffer (dev-laptop measurement).

Usage: `uv run python scripts/explain/oq5_watcher_cost.py [--minutes 30] [--rates 1 5 20] [--reps 5]`

Why: the watcher (`veyltrace_gateway.watcher`) calls Anomara's `detect_alert` on the whole buffer
every `watcher.interval_s`; this times that call, as `live_status.watcher.last_check_ms` does, on
synthetic two-service span streams (a frontend server span calling cart, 20-29 ms, no breach) of
`--minutes` minutes at each rate in traces per second. It prints one line per rate with the span
count and the minimum and maximum wall time of `--reps` calls. The numbers depend on the machine:
they are a dev-laptop measurement, not a paper result, and the lab's real stream is not measured.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from typing import Any

import pyarrow as pa

from veyltrace_anomara.alert import detect_alert
from veyltrace_core.config import load_config
from veyltrace_core.io import TELEMETRY, TelemetryTables, arrow_schema
from veyltrace_core.testing import repo_root
from veyltrace_gateway.settings import load_settings
from veyltrace_gateway.watcher import provisional_manifest

S = 1_000_000_000
T0 = 1_700_000_000 * S  # a fixed, bucket-aligned data time: the clock never enters the data
MS = 1_000_000


def spans(minutes: int, rate: int) -> pa.Table:
    """`rate` traces per second for `minutes` minutes, two spans per trace."""
    rows: list[dict[str, Any]] = []
    step = S // rate
    for n in range(minutes * 60 * rate):
        t = T0 + n * step
        common = {"trace_id": f"{n:032x}", "kind": "server", "status": "unset", "status_code": None,
                  "attrs_json": None}  # fmt: skip
        rows.append({**common, "span_id": f"{2 * n:016x}", "parent_span_id": None, "service": "frontend",
                     "component": "frontend", "operation": "GET /", "start_ns": t,
                     "end_ns": t + (20 + n % 10) * MS})  # fmt: skip
        rows.append({**common, "span_id": f"{2 * n + 1:016x}", "parent_span_id": f"{2 * n:016x}",
                     "service": "cart", "component": "cart", "operation": "Get", "start_ns": t + MS,
                     "end_ns": t + 6 * MS})  # fmt: skip
    return pa.Table.from_pylist(rows, schema=arrow_schema(TELEMETRY["spans"]))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--minutes", type=int, default=30, help="buffer length (live.buffer_minutes)")
    ap.add_argument("--rates", type=int, nargs="+", default=[1, 5, 20], help="traces per second")
    ap.add_argument("--reps", type=int, default=5, help="calls per rate")
    args = ap.parse_args(argv)
    config = repo_root() / "config"
    system = load_settings(config).live.system
    anomara = load_config("anomara", config_dir=config, dataset="live")
    for rate in args.rates:
        table = spans(args.minutes, rate)
        tables = {s: arrow_schema(TELEMETRY[s]).empty_table() for s in TELEMETRY} | {"spans": table}
        end = T0 + args.minutes * 60 * S
        manifest = provisional_manifest(tables, system, T0, end)
        costs: list[float] = []
        for _ in range(args.reps):
            began = time.perf_counter()
            detect_alert(TelemetryTables(**tables), manifest, anomara)
            costs.append((time.perf_counter() - began) * 1000.0)
        print(f"{args.minutes} min at {rate} traces/s ({table.num_rows} spans): "
              f"{min(costs):.0f}-{max(costs):.0f} ms per call over {args.reps} calls")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
