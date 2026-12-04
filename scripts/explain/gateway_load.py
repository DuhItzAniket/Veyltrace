"""06 §8: how responsive a live gateway stays while it analyses (dev-laptop measurement, #685).

Usage: `uv run python scripts/explain/gateway_load.py --label after [--repo DIR] [--spans 20]`

Why: until #685 every run executed inside the gateway process and held the GIL against the OTLP
receiver, the alert watcher and the API (customer trial: watcher checks from 16 ms to 13 s,
Collector exports timing out). This starts `python -m veyltrace_gateway` from `--repo`'s `.venv`
(so a v1.0.0 checkout measures "before" and this one "after"), with a copy of that checkout's
config/ (live on, AI off, watcher every 2 s, no console, no health probe) and a fresh data root and
runs root under `--out`. Then:

- a sender posts OTLP/JSON trace batches every 0.1 s (two services, `--spans` server spans each)
  and times every request;
- a poller reads `/api/v1/live/status` every 0.25 s and records each new watcher check's
  `last_check_ms` and its own request time;
- after `--warm-s` it measures an idle phase of `--idle-s` with no analysis, then a busy phase:
  `POST /runs` for synth-01 to synth-05 (AI off) and `--replay-rounds` replays of each, one after
  another, each waited for.

It prints p50, p95 and max per phase as JSON and writes them to `<out>/<label>.json`, next to the
work folder `<out>/<label>/` (config copy, data root, runs, gateway.log). Without `--out` both go
to a new temp directory, which is deleted at the end; after a failure it is kept for its
gateway.log, and its path is printed on stderr. Ports default to 18781 (API) and 18782 (OTLP). The
numbers depend on the machine and its load: a dev-laptop measurement, not a paper result.
`last_check_ms` comes from the monotonic clock, whose step on Windows is about 16 ms.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from veyltrace_core.ids import case_id
from veyltrace_core.testing import repo_root

CASES = ("synth-01", "synth-02", "synth-03", "synth-04", "synth-05")
SEND_EVERY_S = 0.1
POLL_EVERY_S = 0.25
START_TIMEOUT_S = 120
REQUEST_TIMEOUT_S = 120
#: config/gateway.yaml edits: (section, key) -> YAML value.
GATEWAY_EDITS = {
    ("api", "console_dist"): "null",
    ("api", "health_probe"): "false",
    ("live", "enabled"): "true",
    ("live", "ai_modes"): '["off"]',
    ("live", "system"): '"other"',
    ("watcher", "interval_s"): "2",
}


def edit_yaml(text: str, edits: dict[tuple[str, str], str]) -> str:
    """Replace `  key: value` lines under top-level sections (config/*.yaml are two levels deep)."""
    out: list[str] = []
    section: str | None = None
    for line in text.splitlines():
        if line and not line.startswith((" ", "#")) and line.rstrip().endswith(":"):
            section = line.rstrip()[:-1]
        key = line.strip().split(":", 1)[0]
        nested = line.startswith("  ") and not line.startswith("   ")
        hit = section is not None and nested and (section, key) in edits
        out.append(f"  {key}: {edits[(section, key)]}" if hit and section is not None else line)
    return "\n".join(out) + "\n"


def prepare(repo: Path, base: Path, api: int, otlp: int) -> tuple[Path, Path]:
    """A config copy for the measurement and an empty data root, under `base`."""
    config = base / "config"
    shutil.copytree(repo / "config", config)
    edits = {**GATEWAY_EDITS, ("api", "port"): str(api), ("live", "otlp_port"): str(otlp)}
    gateway = edit_yaml((config / "gateway.yaml").read_text(encoding="utf-8"), edits)
    (config / "gateway.yaml").write_bytes(gateway.encode("utf-8"))
    core = edit_yaml(
        (config / "core.yaml").read_text(encoding="utf-8"), {("paths", "runs"): (base / "runs").as_posix()}
    )
    (config / "core.yaml").write_bytes(core.encode("utf-8"))
    data = base / "data"
    data.mkdir()
    return config, data


def request(method: str, url: str, body: bytes | None = None) -> tuple[int, Any, float]:
    """(status, parsed JSON body, seconds)."""
    headers = {"content-type": "application/json"} if body is not None else {}
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, data=body, method=method, headers=headers), timeout=REQUEST_TIMEOUT_S
        ) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    took = time.perf_counter() - started
    return status, json.loads(raw) if raw else None, took


def traces(service: str, count: int, seq: int) -> dict[str, Any]:
    """One resourceSpans entry: `count` server spans of `service` ending now, 3-4 ms each."""
    now = time.time_ns()
    spans = [
        {
            "traceId": f"{seq:016x}{i:016x}", "spanId": f"{seq % 2**40:010x}{i:06x}", "parentSpanId": "",
            "name": "GET /", "kind": 2, "startTimeUnixNano": str(now - (count - i) * 5_000_000),
            "endTimeUnixNano": str(now - (count - i) * 5_000_000 + 3_000_000 + (i % 7) * 100_000),
            "status": {"code": 0},
        }
        for i in range(count)
    ]  # fmt: skip
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]}
    return {"resource": resource, "scopeSpans": [{"spans": spans}]}


class Recorder:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.otlp: list[tuple[float, float, int]] = []  # (monotonic, seconds, status)
        self.checks: list[tuple[float, float]] = []  # (monotonic, last_check_ms)
        self.status: list[tuple[float, float]] = []  # (monotonic, seconds)

    def send(self, otlp: int, spans: int) -> None:
        seq = 0
        while not self.stop.is_set():
            seq += 1
            body = {"resourceSpans": [traces("frontend", spans, 2 * seq), traces("cart", spans, 2 * seq + 1)]}
            started = time.perf_counter()
            try:
                status, _, took = request(
                    "POST", f"http://127.0.0.1:{otlp}/v1/traces", json.dumps(body).encode()
                )
            except OSError:  # a timeout is a data point too
                status, took = 0, time.perf_counter() - started
            with self.lock:
                self.otlp.append((time.monotonic(), took, status))
            time.sleep(max(0.0, SEND_EVERY_S - (time.perf_counter() - started)))

    def poll(self, api: int) -> None:
        last = -1
        while not self.stop.is_set():
            try:
                status, body, took = request("GET", f"http://127.0.0.1:{api}/api/v1/live/status")
            except OSError:
                time.sleep(POLL_EVERY_S)
                continue
            now = time.monotonic()
            with self.lock:
                self.status.append((now, took))
                watcher = body["watcher"] if status == 200 else None
                if watcher is not None and watcher["checks"] != last and watcher["last_check_ms"] is not None:
                    if last >= 0:
                        self.checks.append((now, float(watcher["last_check_ms"])))
                    last = watcher["checks"]
            time.sleep(POLL_EVERY_S)


def summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {
        "n": len(ordered),
        "p50": round(statistics.median(ordered), 4),
        "p95": round(p95, 4),
        "max": round(ordered[-1], 4),
    }


def wait_done(api: str, path: str) -> dict[str, Any]:
    while True:
        _, body, _ = request("GET", f"{api}{path}")
        if body["state"] in ("done", "failed"):
            return body
        time.sleep(0.2)


def analyse(api: str, rounds: int) -> list[float]:
    """The busy phase: five synth runs, then `rounds` replays of each; the POST times."""
    posts: list[float] = []
    run_ids: list[str] = []
    for name in CASES:
        body = json.dumps({"dataset": "synth", "case_id": case_id(name), "ai_mode": "off"}).encode()
        status, got, took = request("POST", f"{api}/runs", body)
        posts.append(took)
        if status not in (200, 202):
            raise SystemExit(f"POST /runs {name}: {status} {got}")
        done = wait_done(api, f"/runs/{got['run_id']}")
        if done["state"] != "done":
            raise SystemExit(f"run {got['run_id']} failed: {done['error']}")
        run_ids.append(got["run_id"])
    for rid in [r for _ in range(rounds) for r in run_ids]:
        status, got, took = request("POST", f"{api}/runs/{rid}/replay")
        posts.append(took)
        report = wait_done(api, f"/runs/{rid}/replay")
        if report["exit_code"] != 0:
            raise SystemExit(f"replay of {rid}: {report}")
    return posts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--repo", type=Path, default=repo_root(), help="checkout whose .venv runs the gateway")
    ap.add_argument(
        "--out",
        type=Path,
        help="work and result directory (default: a temp directory, deleted after a measurement)",
    )
    ap.add_argument("--api-port", type=int, default=18781)
    ap.add_argument("--otlp-port", type=int, default=18782)
    ap.add_argument("--spans", type=int, default=20, help="server spans per service per OTLP request")
    ap.add_argument("--warm-s", type=float, default=45)
    ap.add_argument("--idle-s", type=float, default=30)
    ap.add_argument("--replay-rounds", type=int, default=2)
    args = ap.parse_args(argv)
    if args.out is not None:
        return measure(args, args.out.resolve())
    out = Path(tempfile.mkdtemp(prefix="veyltrace-load-")).resolve()
    try:
        code = measure(args, out)
    except BaseException:  # SystemExit included: keep the gateway log of a failed measurement
        print(f"gateway_load: kept {out} (see {args.label}/gateway.log there)", file=sys.stderr)
        raise
    shutil.rmtree(out, ignore_errors=True)
    if out.exists():
        print(f"gateway_load: could not delete all of {out}", file=sys.stderr)
    return code


def measure(args: argparse.Namespace, out: Path) -> int:
    """One measurement into `out` (module docstring); prints the result and writes `<label>.json`."""
    repo = args.repo.resolve()
    base = out / args.label
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    config, data = prepare(repo, base, args.api_port, args.otlp_port)
    venv = repo / ".venv"
    python = venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"
    env = {**os.environ, "VEYLTRACE_CONFIG_DIR": str(config), "VEYLTRACE_DATA": str(data), "PYTHONUTF8": "1"}
    api = f"http://127.0.0.1:{args.api_port}/api/v1"
    rec, phases = Recorder(), {}
    with (base / "gateway.log").open("wb") as log:
        gateway = subprocess.Popen(
            [str(python), "-m", "veyltrace_gateway", "--port", str(args.api_port)],
            cwd=base, env=env, stdout=log, stderr=subprocess.STDOUT,
        )  # fmt: skip
        try:
            deadline = time.monotonic() + START_TIMEOUT_S
            while True:
                try:
                    if request("GET", f"{api}/health")[0] == 200:
                        break
                except OSError:
                    pass
                if gateway.poll() is not None or time.monotonic() > deadline:
                    raise SystemExit(f"the gateway did not start; see {base / 'gateway.log'}")
                time.sleep(0.5)
            threads = [
                threading.Thread(target=rec.send, args=(args.otlp_port, args.spans), daemon=True),
                threading.Thread(target=rec.poll, args=(args.api_port,), daemon=True),
            ]
            for thread in threads:
                thread.start()
            time.sleep(args.warm_s)
            started = time.monotonic()
            time.sleep(args.idle_s)
            phases["idle"] = (started, time.monotonic())
            started = time.monotonic()
            posts = analyse(api, args.replay_rounds)
            phases["busy"] = (started, time.monotonic())
            rec.stop.set()
            for thread in threads:
                thread.join(REQUEST_TIMEOUT_S)
        finally:
            rec.stop.set()
            gateway.terminate()
            try:
                gateway.wait(30)
            except subprocess.TimeoutExpired:
                gateway.kill()

    def within(rows: list[tuple[float, float]], phase: str) -> list[float]:
        start, end = phases[phase]
        return [value for t, value in rows if start <= t <= end]

    result: dict[str, Any] = {
        "label": args.label, "repo": str(repo), "spans_per_service_per_request": args.spans,
        "phases_s": {k: round(b - a, 1) for k, (a, b) in phases.items()},
    }  # fmt: skip
    for phase in ("idle", "busy"):
        start, end = phases[phase]
        otlp = [(t, took, status) for t, took, status in rec.otlp if start <= t <= end]
        result[phase] = {
            "otlp_request_s": summary([took for _, took, _ in otlp]),
            "otlp_not_200": sum(1 for _, _, status in otlp if status != 200),
            "watcher_check_ms": summary(within(rec.checks, phase)),
            "live_status_request_s": summary(within(rec.status, phase)),
        }
    result["busy"]["post_s"] = summary(posts)
    text = json.dumps(result, indent=2, sort_keys=True)
    (out / f"{args.label}.json").write_bytes((text + "\n").encode("utf-8"))
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
