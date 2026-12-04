"""Launch the built desktop app and check that it keeps the engine it starts (#685).

  uv run python apps/veyltrace/scripts/smoke_app.py [--app PATH] [--hold 15] [--screenshots DIR]

smoke_bundle.py runs the bundled Python itself, so it cannot see what the Rust shell does to the
engine. This script launches the built app and talks over HTTP to the engine the app started:

  1. launch  this checkout's src-tauri/target/release build, or --app (an installed
             /usr/bin/veyltrace-app, an AppImage), with a fresh data root and none of the caller's
             VEYLTRACE_* variables; on Linux under xvfb-run, with a D-Bus session and XDG folders
             of its own, so it neither finds nor touches a running Veyltrace
  2. ready   `engine ready on 127.0.0.1:<port>` in the app's logs/shell.log, and (Linux) that
             engine still runs as a child of the app
  3. hold    GET /api/v1/health every 0.5 s for --hold seconds: every answer good and no engine exit
             logged. The v1.0.0 Linux app lost its engine within about a second of `engine ready`
  4. run     a synth case with AI off (POST /api/v1/runs) to a verdict, then /health again
  5. crash   kill the app (SIGKILL; TerminateProcess on Windows): the engine must stop within
             --exit-timeout seconds (the parent-death signal on Linux, the job object on Windows)

--screenshots DIR (Linux under Xvfb, ImageMagick `import`) saves the screen after step 3, or after a
failed step once the shell has shown its error window. On Windows the app writes to
%LOCALAPPDATA%\\<identifier>, which no variable moves: build with another identifier
(TAURI_CONFIG={"identifier":"dev.veyltrace.smoke"}) and pass --identifier dev.veyltrace.smoke.
macOS is not supported: a killed app leaves its engine running there (no parent-death signal).
Exit 0 when every step passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

APP = Path(__file__).resolve().parent.parent
READY = re.compile(r"engine ready on 127\.0\.0\.1:(\d+)")
EXITED = "engine exited unexpectedly"
# Titles the shell logs when it shows its error window (mod.rs `Failure::title`).
FAILURES = ("The engine ", "The paired port ", "Veyltrace could not ")
# The shell's own limit for a start (mod.rs STARTUP_TIMEOUT): a cold first launch imports pyarrow,
# duckdb and numpy.
READY_TIMEOUT_S = 180
POLL_S = 0.5
# A loopback /health answers in milliseconds; a slower answer during the hold is a failure (a priori).
HEALTH_TIMEOUT_S = 5
# One synth run takes a few seconds; API calls during it may wait for the run (a priori).
RUN_TIMEOUT_S = 600
API_TIMEOUT_S = 30
SCREEN = "1440x900x24"
# The shell notices an engine exit within a second (mod.rs WATCH_EVERY), then opens its error
# window; wait this long before the screenshot of a failure (a priori).
ERROR_WINDOW_S = 3

Shoot = Callable[[str], None]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--app", type=Path, help="app binary or AppImage (default: this checkout's release build)"
    )
    ap.add_argument("--identifier", help="the app identifier (default: tauri.conf.json's)")
    ap.add_argument("--hold", type=float, default=15.0, help="seconds /health must keep answering (15)")
    ap.add_argument(
        "--display",
        choices=("xvfb", "current"),
        default="xvfb",
        help="Linux: a virtual display (default) or the current one, for example WSLg",
    )
    ap.add_argument("--case", help="synth case id to run (default: the first)")
    ap.add_argument("--no-run", action="store_true", help="skip step 4")
    ap.add_argument("--exit-timeout", type=float, default=10.0, help="seconds for the engine to stop (10)")
    ap.add_argument("--screenshots", type=Path, help="Linux with --display xvfb: save screenshots here")
    args = ap.parse_args(argv)
    if sys.platform not in ("linux", "win32"):
        print(f"error: {sys.platform} is not supported (see the docstring)", file=sys.stderr)
        return 1
    app = Path(os.path.abspath(args.app or default_app()))
    if not app.is_file():
        print(f"error: no app at {app} (build it with `pnpm bundle`, or give --app)", file=sys.stderr)
        return 1
    identifier = (
        args.identifier or json.loads((APP / "src-tauri" / "tauri.conf.json").read_bytes())["identifier"]
    )
    print(f"app {app} ({identifier})")
    with tempfile.TemporaryDirectory(prefix="vt-smoke-app-") as tmp:
        work = Path(tmp)
        env = app_env(work, app, args.display)
        shell_log = ShellLog(app_home(env, identifier) / "logs" / "shell.log")
        command = launch_command(app, args.display, work)
        print("  $ " + " ".join(command))
        with (work / "app-output.log").open("wb") as sink:
            launcher = launch(command, env, sink)
            found = Found()
            try:
                ok = check(launcher, shell_log, args, app, found)
            except (OSError, ValueError, KeyError) as err:  # an API call failed or answered garbage
                print(f"  FAIL: {type(err).__name__}: {err}")
                ok = False
            finally:
                stop(launcher, found.engine)
        if not ok:
            print_tail("shell.log", shell_log.path)
            print_tail("app output", work / "app-output.log")
    print(("OK" if ok else "FAIL") + f" smoke_app {app.name}")
    return 0 if ok else 1


def default_app() -> Path:
    name = "veyltrace-app.exe" if sys.platform == "win32" else "veyltrace-app"
    return APP / "src-tauri" / "target" / "release" / name


def app_env(work: Path, app: Path, display: str) -> dict[str, str]:
    """The environment of the launched app: none of the caller's VEYLTRACE_* variables, a fresh data
    root and, on Linux, fresh XDG folders."""
    # VEYLTRACE_APP_RUNTIME would swap the bundled runtime for another (layout.rs RUNTIME_ENV) and
    # VEYLTRACE_CODE_COMMIT would stamp an unstamped bundle (engine.rs), so the check would not test
    # the app under --app; the engine reads other VEYLTRACE_* settings too.
    env = {name: value for name, value in os.environ.items() if not name.startswith("VEYLTRACE_")}
    env["VEYLTRACE_DATA"] = str(work / "data")
    if sys.platform == "linux":
        for name, sub in (
            ("XDG_DATA_HOME", "data"),
            ("XDG_CONFIG_HOME", "config"),
            ("XDG_CACHE_HOME", "cache"),
            ("XDG_STATE_HOME", "state"),
        ):
            env[name] = str(work / "xdg" / sub)
        if display == "xvfb":
            # GTK prefers Wayland when WAYLAND_DISPLAY is set (WSLg, a desktop session), which would
            # put the windows on the real screen instead of the virtual one.
            env.pop("WAYLAND_DISPLAY", None)
            env["GDK_BACKEND"] = "x11"
        if app.name.endswith(".AppImage"):
            env.setdefault("APPIMAGE_EXTRACT_AND_RUN", "1")  # works with or without FUSE
    return env


def app_home(env: dict[str, str], identifier: str) -> Path:
    """Tauri's app_local_data_dir: where the shell keeps logs/, config/ and runs/."""
    if sys.platform == "win32":
        return Path(env["LOCALAPPDATA"]) / identifier
    return Path(env["XDG_DATA_HOME"]) / identifier


def launch_command(app: Path, display: str, work: Path) -> list[str]:
    command = [str(app)]
    if sys.platform != "linux" or display == "current":
        return command
    if shutil.which("xvfb-run") is None:
        raise SystemExit("error: xvfb-run is missing (sudo apt install xvfb), or pass --display current")
    command = ["xvfb-run", "-a", "-f", str(work / "Xauthority"), "-s", f"-screen 0 {SCREEN}", *command]
    if shutil.which("dbus-run-session") is not None:
        command = ["dbus-run-session", "--", *command]
    return command


def launch(command: list[str], env: dict[str, str], sink: BinaryIO) -> subprocess.Popen[bytes]:
    """Start the launcher in a process group of its own, so `stop` reaches its helpers too."""
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        return subprocess.Popen(command, env=env, stdout=sink, stderr=subprocess.STDOUT, creationflags=flags)
    return subprocess.Popen(command, env=env, stdout=sink, stderr=subprocess.STDOUT, start_new_session=True)


class ShellLog:
    """The lines the shell appends to logs/shell.log after the launch."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = path.stat().st_size if path.is_file() else 0

    def new_lines(self) -> list[str]:
        """Complete lines since the last call, without the shell's leading timestamp."""
        if not self.path.is_file():
            return []
        with self.path.open("rb") as log:
            log.seek(self.offset)
            data = log.read()
        complete = data.rfind(b"\n") + 1
        self.offset += complete
        return [line.split(" ", 1)[-1] for line in data[:complete].decode("utf-8", "replace").splitlines()]


class Found:
    """What the check found out, for the clean-up: the engine's pid (Linux)."""

    engine: int | None = None


def check(
    launcher: subprocess.Popen[bytes], shell_log: ShellLog, args: argparse.Namespace, app: Path, found: Found
) -> bool:
    """Steps 2 to 5."""
    started = time.monotonic()
    port = wait_ready(launcher, shell_log)
    if port is None:
        return False
    print(f"  ready    engine on 127.0.0.1:{port} after {time.monotonic() - started:.1f} s")
    app_pid = app_process(launcher.pid) if sys.platform == "linux" else None
    shoot = screenshots(args, app, app_pid)
    if sys.platform == "linux":
        found.engine = engine_pid(port)
        parent = parent_pid(found.engine) if found.engine is not None else None
        if app_pid is None or parent != app_pid:
            if app_pid is None:
                why = "the app is gone"
            elif found.engine is None:
                why = f"no engine serves port {port} any more"
            else:
                why = f"the engine on port {port} (pid {found.engine}) is not the app's child"
            print(f"  ready    FAIL right after `engine ready`: {why}")
            return failed(shell_log, shoot)
        print(f"           engine pid {found.engine}, started by app pid {app_pid}")
    if not hold(port, shell_log, args.hold):
        return failed(shell_log, shoot)
    # The only screenshot of a pass: the console's Cases page does not refresh for a run started over
    # the API, so one taken after step 4 is the same picture.
    shoot("hold")
    if not args.no_run and not run_case(port, args.case):
        return False
    return crash(launcher, port, found.engine, app_pid, args.exit_timeout)


def failed(shell_log: ShellLog, shoot: Shoot) -> bool:
    """After a failed step, give the shell time to notice an engine exit (it checks every second) and
    open its error window, then print what it logged and take a screenshot."""
    time.sleep(ERROR_WINDOW_S)
    for line in shell_log.new_lines():
        if EXITED in line or line.startswith(FAILURES):
            print(f"           the shell then logged: {line}")
    shoot("failed")
    return False


def wait_ready(launcher: subprocess.Popen[bytes], shell_log: ShellLog) -> int | None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        for line in shell_log.new_lines():
            if found := READY.search(line):
                return int(found.group(1))
            if EXITED in line or line.startswith(FAILURES):
                print(f"  ready    FAIL: the shell logged: {line}")
                return None
        if launcher.poll() is not None:
            print(f"  ready    FAIL: the app exited with {launcher.returncode} before the engine was ready")
            return None
        time.sleep(0.25)
    print(f"  ready    FAIL: no `engine ready` in {shell_log.path} within {READY_TIMEOUT_S} s")
    return None


def hold(port: int, shell_log: ShellLog, seconds: float) -> bool:
    """Every /health answer for `seconds` must be good, and the shell must report no exit."""
    start = time.monotonic()
    polls = 0
    status = None
    while (elapsed := time.monotonic() - start) < seconds:
        polls += 1
        status = health(port, HEALTH_TIMEOUT_S)
        exits = [line for line in shell_log.new_lines() if EXITED in line or line.startswith(FAILURES)]
        if status is None or exits:
            why = exits[0] if exits else "no /health answer"
            print(f"  hold     FAIL after {elapsed:.1f} s, poll {polls}: {why}")
            return False
        time.sleep(POLL_S)
    print(f"  hold     /health answered {polls} of {polls} polls in {seconds:g} s (status {status})")
    return True


def run_case(port: int, case: str | None) -> bool:
    if case is None:
        items = api(port, "GET", "/api/v1/cases?dataset=synth&limit=1")["items"]
        if not items:
            print("  run      FAIL: the engine lists no synth case")
            return False
        case = str(items[0]["case_id"])
    started = time.monotonic()
    status = api(port, "POST", "/api/v1/runs", {"dataset": "synth", "case_id": case, "ai_mode": "off"})
    run_id = status["run_id"]
    while status["state"] not in ("done", "failed"):
        if time.monotonic() - started > RUN_TIMEOUT_S:
            print(f"  run      FAIL: run {run_id} not done within {RUN_TIMEOUT_S} s")
            return False
        time.sleep(POLL_S)
        status = api(port, "GET", f"/api/v1/runs/{run_id}")
    took = time.monotonic() - started
    if status["state"] != "done":
        print(f"  run      FAIL: run {run_id} {status['state']}: {status.get('error')}")
        return False
    verdict = api(port, "GET", f"/api/v1/runs/{run_id}/verdict")
    print(f"  run      synth {case}, AI off: run {run_id} done in {took:.1f} s, verdict {verdict['status']}")
    if health(port, HEALTH_TIMEOUT_S) is None:
        print("  run      FAIL: no /health answer after the run")
        return False
    return True


def crash(
    launcher: subprocess.Popen[bytes], port: int, engine: int | None, app_pid: int | None, timeout: float
) -> bool:
    """Kill the app as a crash would, and check that the engine goes with it."""
    if sys.platform == "win32":
        launcher.kill()  # TerminateProcess: the shell's job handle closes with it
    elif app_pid is not None:
        os.kill(app_pid, signal.SIGKILL)
    killed = time.monotonic()
    while (elapsed := time.monotonic() - killed) < timeout:
        if (engine is None or not alive(engine)) and health(port, 1) is None:
            print(f"  crash    app killed; the engine stopped {elapsed:.1f} s later")
            return True
        time.sleep(0.1)
    print(f"  crash    FAIL: the engine still runs {timeout:g} s after the app was killed")
    return False


def stop(launcher: subprocess.Popen[bytes], engine: int | None) -> None:
    """Stop the launcher and its helpers (xvfb-run, Xvfb, dbus-daemon); never leave an engine."""
    if sys.platform == "win32":
        launcher.kill()  # the app itself; its job object takes the engine along
        launcher.wait(timeout=30)
        return
    if launcher.poll() is None:
        os.killpg(launcher.pid, signal.SIGTERM)
        try:
            launcher.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(launcher.pid, signal.SIGKILL)
            launcher.wait(timeout=30)
    if engine is not None and alive(engine):
        os.killpg(engine, signal.SIGKILL)  # the engine leads its own process group


def health(port: int, timeout: float) -> str | None:
    """The health status ("ok" or "degraded"), or None when the engine does not answer."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=timeout) as response:
            body = json.loads(response.read())
    except (OSError, ValueError):  # refused, reset, timed out, an HTTP error status, not JSON
        return None
    status = body.get("status") if isinstance(body, dict) else None
    return status if isinstance(status, str) else None


def api(port: int, method: str, path: str, body: dict[str, str] | None = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=API_TIMEOUT_S) as response:
        return json.loads(response.read())


def engine_pid(port: int) -> int | None:
    """The engine serving `port` (Linux): `python ... -m veyltrace_gateway --port <port> ...`."""
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"veyltrace_gateway" in argv and b"pair" not in argv and b"--port" in argv:
            at = argv.index(b"--port") + 1
            if at < len(argv) and argv[at] == str(port).encode():
                return int(entry.name)
    return None


def app_process(launcher: int) -> int | None:
    """The app's pid (Linux): the `veyltrace-app` process below the launcher (xvfb-run and
    dbus-run-session start it; an AppImage runs it from its extracted copy)."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and (parent := parent_pid(int(entry.name))) is not None:
            children.setdefault(parent, []).append(int(entry.name))
    todo, seen = [launcher], {launcher}
    while todo:
        pid = todo.pop()
        try:
            if Path(os.readlink(f"/proc/{pid}/exe")).name == "veyltrace-app":
                return pid
        except OSError:  # exited meanwhile
            pass
        todo.extend(child for child in children.get(pid, []) if child not in seen)
        seen.update(children.get(pid, []))
    return None


def parent_pid(pid: int) -> int | None:
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return None
    return next((int(line.split()[1]) for line in status.splitlines() if line.startswith("PPid:")), None)


def alive(pid: int) -> bool:
    """True while the process exists and is not a zombie (Linux)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[0] != "Z"


def screenshots(args: argparse.Namespace, app: Path, app_pid: int | None) -> Shoot:
    """Save the virtual display as `<dir>/<app name>-<step>.png`, or do nothing."""
    out: Path | None = args.screenshots
    if out is None or sys.platform != "linux" or args.display != "xvfb" or app_pid is None:
        return lambda step: None
    if shutil.which("import") is None:
        print("           no screenshots: ImageMagick's `import` is missing")
        return lambda step: None
    # The display and X authority that xvfb-run gave the app.
    raw = Path(f"/proc/{app_pid}/environ").read_bytes().split(b"\0")
    pairs = dict(item.decode("utf-8", "replace").split("=", 1) for item in raw if b"=" in item)
    env = dict(os.environ, **{k: pairs[k] for k in ("DISPLAY", "XAUTHORITY") if k in pairs})
    out.mkdir(parents=True, exist_ok=True)

    def shoot(step: str) -> None:
        path = out / f"{app.name}-{step}.png"
        done = subprocess.run(["import", "-window", "root", str(path)], env=env, check=False, timeout=60)
        print(
            f"           screenshot {path}" if done.returncode == 0 else f"           no screenshot ({step})"
        )

    return shoot


def print_tail(title: str, path: Path, lines: int = 30) -> None:
    if path.is_file():
        tail = path.read_bytes().decode("utf-8", "replace").splitlines()[-lines:]
        print(f"--- last lines of {title} ({path})")
        print("\n".join(tail))


if __name__ == "__main__":
    raise SystemExit(main())
