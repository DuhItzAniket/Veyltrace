"""Smoke-test a built engine runtime and check it reproduces the checkout (APP-17, #679).

  uv run python apps/veyltrace/scripts/smoke_bundle.py [--runtime DIR] [--case synth-01]

`--runtime` is a folder build_runtime.py wrote (default: this machine's under src-tauri/resources/)
or the `py/` folder of an installed app. Everything runs in a temporary folder with the app's own
environment: a byte-identical copy of the runtime's config/, a fresh data root, the BLAS thread
pins and the runtime's code-commit stamp. Nothing reads bench/ or ground truth (AGENTS Never 5).

  1. bundle    `python -I -m veyltrace_core.cli diagnose --dataset synth --case <case> --ai off`
  2. gateway   the bundled gateway on a free loopback port: /health, the run in GET /runs, then
               POST /runs/<id>/replay must report exit code 0
  3. checkout  `veyltrace diagnose` from this checkout, same case, own config copy and data root
  4. parity    run ids and every output sha256 of the two runs (run_manifest outputs)

The run ids match only when the runtime's stamp equals this checkout's `code_commit()` (build the
runtime from the same clean commit, or both from the same dirty tree). Exit 0 when the replay
passes and every output matches, 1 otherwise; the differences are listed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

APP = Path(__file__).resolve().parent.parent
ROOT = APP.parent.parent
THREAD_PINS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
# How long one synth diagnosis and one replay may take (a priori: a few seconds each here).
RUN_TIMEOUT_S = 600
HEALTH_TIMEOUT_S = 120


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runtime", type=Path, help="runtime folder (default: this machine's build)")
    ap.add_argument("--case", default="synth-01", help="synth case name (default: synth-01)")
    args = ap.parse_args(argv)
    runtime = (args.runtime or default_runtime()).resolve()
    python = runtime / "python" / ("python.exe" if os.name == "nt" else "bin/python3")
    if not python.is_file():
        print(f"error: no runtime at {runtime} (run build_runtime.py first)", file=sys.stderr)
        return 1
    build = json.loads((runtime / "BUILD.json").read_bytes())
    print(f"runtime {runtime} (code {build['code_commit']}, Python {build['python']['version']})")

    with tempfile.TemporaryDirectory(prefix="vt-smoke-") as tmp:
        work = Path(tmp)
        bundle_env = app_env(work / "bundle", runtime / "config", build["code_commit"])
        bundle = diagnose(
            [python, "-I", "-X", "utf8", "-B", "-m", "veyltrace_core.cli"], bundle_env, args.case
        )
        replay_ok = gateway_replay(python, bundle_env, bundle["run_id"])
        checkout_env = app_env(work / "checkout", ROOT / "config", None)
        checkout = diagnose(["uv", "run", "--project", str(ROOT), "veyltrace"], checkout_env, args.case)
    same = compare(bundle, checkout)
    print(("OK" if replay_ok and same else "FAIL") + f" smoke {args.case}")
    return 0 if replay_ok and same else 1


def default_runtime() -> Path:
    host = subprocess.run(["rustc", "-vV"], check=True, capture_output=True, text=True).stdout
    triple = next(line.split(":", 1)[1].strip() for line in host.splitlines() if line.startswith("host:"))
    return APP / "src-tauri" / "resources" / f"runtime-{triple}"


def app_env(home: Path, config: Path, commit: str | None) -> dict[str, str]:
    """The environment the desktop app gives the engine, rooted at `home`."""
    shutil.copytree(config, home / "config")
    (home / "data").mkdir()
    env = dict(os.environ)
    env.update({name: "1" for name in THREAD_PINS})
    env["VEYLTRACE_CONFIG_DIR"] = str(home / "config")
    env["VEYLTRACE_DATA"] = str(home / "data")
    env["PYTHONUTF8"] = "1"
    env.pop("VEYLTRACE_CODE_COMMIT", None)
    if commit:
        env["VEYLTRACE_CODE_COMMIT"] = commit
    return env


def diagnose(command: list[str | Path], env: dict[str, str], case: str) -> dict[str, Any]:
    summary = Path(env["VEYLTRACE_DATA"]).parent / "summary.json"
    cmd = [*map(str, command), "diagnose", "--dataset", "synth", "--case", case, "--ai", "off"]
    cmd += ["--summary-json", str(summary)]
    print("  $ " + " ".join(cmd))
    started = time.monotonic()
    done = subprocess.run(
        cmd, check=False, env=env, cwd=Path(env["VEYLTRACE_DATA"]).parent, timeout=RUN_TIMEOUT_S
    )
    if done.returncode != 0 or not summary.is_file():
        raise SystemExit(f"error: diagnose exited with {done.returncode}")
    result: dict[str, Any] = json.loads(summary.read_bytes())
    print(f"    run {result['run_id']} {result['outcome']} in {time.monotonic() - started:.1f} s")
    return result


def gateway_replay(python: Path, env: dict[str, str], run_id: str) -> bool:
    """Start the bundled gateway, find the run, replay it through the API; True on exit code 0."""
    port = free_port()
    log = Path(env["VEYLTRACE_DATA"]).parent / "gateway.log"
    cmd = [str(python), "-I", "-X", "utf8", "-B", "-m", "veyltrace_gateway", "--port", str(port)]
    print("  $ " + " ".join(cmd))
    with log.open("wb") as sink:
        gateway = subprocess.Popen(cmd, env=env, stdout=sink, stderr=subprocess.STDOUT)
        try:
            wait_health(port, gateway)
            runs = get(port, "/api/v1/runs")
            if not any(r["run_id"] == run_id for r in runs):
                print(f"    the gateway does not list run {run_id}")
                return False
            post(port, f"/api/v1/runs/{run_id}/replay")
            report = poll(port, f"/api/v1/runs/{run_id}/replay")
            print(f"    replay through the gateway: state {report['state']}, exit code {report['exit_code']}")
            return report["exit_code"] == 0
        finally:
            gateway.terminate()
            gateway.wait(timeout=30)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def wait_health(port: int, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + HEALTH_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit(f"error: the gateway exited with {process.returncode}")
        try:
            if get(port, "/api/v1/health")["status"] in ("ok", "degraded"):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(0.25)
    raise SystemExit(f"error: no /health answer within {HEALTH_TIMEOUT_S} s")


def poll(port: int, path: str) -> dict[str, Any]:
    deadline = time.monotonic() + RUN_TIMEOUT_S
    while time.monotonic() < deadline:
        report: dict[str, Any] = get(port, path)
        if report["state"] in ("done", "failed"):
            return report
        time.sleep(0.5)
    raise SystemExit(f"error: {path} did not finish within {RUN_TIMEOUT_S} s")


def get(port: int, path: str) -> Any:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
        return json.loads(response.read())


def post(port: int, path: str) -> Any:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def compare(bundle: dict[str, Any], checkout: dict[str, Any]) -> bool:
    ours = {o["name"]: o["sha256"] for o in bundle["outputs"]}
    theirs = {o["name"]: o["sha256"] for o in checkout["outputs"]}
    differ = sorted(n for n in ours.keys() | theirs.keys() if ours.get(n) != theirs.get(n))
    same_id = bundle["run_id"] == checkout["run_id"]
    verdict = "same" if same_id else "DIFFERENT"
    print(f"  run id   bundle {bundle['run_id']} / checkout {checkout['run_id']}: {verdict}")
    listed = f": {', '.join(differ)}" if differ else ""
    print(f"  outputs  {len(ours)} files, {len(differ)} differ{listed}")
    return same_id and not differ


if __name__ == "__main__":
    raise SystemExit(main())
