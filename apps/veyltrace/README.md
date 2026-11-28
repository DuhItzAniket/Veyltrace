# Veyltrace app (Tauri 2)

The desktop and phone apps for Veyltrace (#679). One Tauri 2 project, written in Rust, with two
shapes:

- **Desktop** (Windows, macOS, Linux) runs the engine on the computer. The app starts the bundled
  CPython 3.12 as `python -I -m veyltrace_gateway --port <free>`, waits for `/api/v1/health`, then
  shows the console that the gateway serves on that same origin (`http://127.0.0.1:<port>/`).
  Web, desktop and LAN all run the same code path. The app registers no commands and grants
  no IPC permissions (there is no capabilities file), so pages cannot call into Rust.
- **Mobile** (Android, iOS) is a client only. pyarrow and duckdb publish no phone wheels, so the
  engine cannot run on a phone. The app loads the bundled console build, which connects to a
  paired gateway through its Connect screen.

The UI is the console (`console/`), so this folder holds only the shell. The Rust code is in
`src-tauri/src/`, and the splash, error and pairing pages are in `shell/`.

## How the desktop app runs the engine

| Step | What happens |
|---|---|
| Config | On first launch, and after an update, the bundled `config/` is copied byte for byte to `<app data>/config` (the old one is kept as `config.previous`). Core writes runs next to the config directory, so runs go to `<app data>/runs`, never into the install folder. Config hashes stay identical to a checkout's. |
| Data root | `$VEYLTRACE_DATA` if you set it. Otherwise an existing `~/veyltrace-data`, shared with a checkout's CLI. Otherwise `<app data>/veyltrace-data`. |
| Process | `python -I -X utf8 -B -m veyltrace_gateway --port P --console-dist <bundle>/console`, with `VEYLTRACE_CONFIG_DIR`, `VEYLTRACE_DATA`, `VEYLTRACE_CODE_COMMIT` (the build stamp) and `OMP/OPENBLAS/MKL/VECLIB_*_THREADS=1`, the same pins as the CLI. `-I` keeps a user's `PYTHONPATH` and site-packages out. |
| Port | Free loopback port. The last one is reused when it is still free, so the console keeps its origin, and with it its saved theme and connection, from one launch to the next. |
| Start | A splash window shows progress while the shell polls `/api/v1/health` (timeout 180 s). If the engine exits or never answers, an error window shows the reason, the last 120 lines of `logs/engine.log`, and buttons to try again, open the logs or quit. |
| Lifetime | The engine runs in a Windows job object, or a Unix process group with a parent-death signal on Linux, so it dies with the app even if the app crashes. If it exits while the app is open, the error window says so. |
| Windows | Single instance (a second launch focuses the first). The main window's size and position are remembered. Links to other sites open in the system browser. |
| Menu | File: Open data folder, Open runs folder, Open logs folder, Quit. Engine: Pair a phone…, Listen on the local network, Restart engine. View: Reload. Help: About (version and engine build). |

`<app data>` is `%LOCALAPPDATA%\dev.veyltrace.console` on Windows,
`~/Library/Application Support/dev.veyltrace.console` on macOS, and
`~/.local/share/dev.veyltrace.console` on Linux. It also holds `shell.json` (port, network
setting) and `logs/` (`engine.log`, `engine.1.log`, `shell.log`).

### Phone pairing

Engine > Pair a phone… runs `python -m veyltrace_gateway pair --json --host 0.0.0.0 --port P`.
The gateway mints a new per-install token (it stores only the token's SHA-256), and the app draws
the QR code from the command's payload: `{"token","url","veyltrace_pair"}`, never a URL with the
token in its query. The engine reads its token when it starts, so pairing restarts an engine
that is already listening on the network.

Engine > Listen on the local network pairs first, because a LAN bind without a token refuses to
start (exit 4), and then restarts the engine with `--host 0.0.0.0 --allow-lan`. From then on,
every API request needs the token. The app gives the token to its own console through the
console's connection key in localStorage. The token stays in memory and is never logged. Plain
HTTP on a LAN can be sniffed: off a trusted network, use `tailscale serve` or a reverse proxy
with TLS (docs/06 §3.6).

### AI

AI is off by default, as in `config/gateway.yaml`. The app bundles no Ollama and no model
weights (AGENTS Never 6). If a local Ollama runs, AI modes work exactly as they do from a
checkout. Replay mode with cassettes needs no model.

## Building

Prerequisites on every platform: Rust (stable, MSVC on Windows), Node 24+, pnpm 12, uv, and the
[Tauri 2 system dependencies](https://v2.tauri.app/start/prerequisites/). The Tauri CLI is pinned
as a dev dependency (`@tauri-apps/cli` 2.12.6), so `pnpm install` here is enough.

```sh
cd apps/veyltrace
pnpm install --frozen-lockfile
pnpm runtime        # scripts/build_runtime.py: CPython + engine wheels -> src-tauri/resources/runtime-<triple>/
pnpm bundle         # builds the console (pnpm -C ../../console build), then the installer
```

`pnpm runtime` runs `uv run python apps/veyltrace/scripts/build_runtime.py`. The script does the
following:

- Downloads the pinned python-build-standalone CPython 3.12.13 (release 20260807,
  `install_only_stripped`) and checks it against the sha256 from that release's `SHA256SUMS`.
- Installs the hash-locked wheels from `uv export --frozen --no-dev` for every workspace member
  except veyltrace-bench, then the members themselves (`uv build`).
- Removes tests, Tk, headers and import libraries, then precompiles everything with
  `unchecked-hash` pycs, so the app can run with `-B` and never writes into its install folder.
- Copies `config/` and writes `BUILD.json` (commit, CPython archive and sha256, every installed
  version) and core's `_build_commit` stamp.
- Smoke-tests the result: imports, 10 engine entry points, no bench package.

It also writes `src-tauri/tauri.bundle.json`, the `--config` overlay that maps the runtime to `py/`
and the console build to `console/` inside the bundle. A plain `cargo build` or `cargo clippy` needs
neither: the desktop `frontendDist` is `shell/`, and only the overlay adds the large resources.

Build each platform's runtime and installer on that platform: wheels and the smoke test need the
target's own interpreter.

| Platform | Where | Output | Status |
|---|---|---|---|
| Windows x64 | Windows 10/11 with VS Build Tools and WebView2 | `src-tauri/target/release/bundle/nsis/Veyltrace_1.0.0_x64-setup.exe`, per-user NSIS installer (no admin, no UAC). It downloads the WebView2 bootstrapper only if WebView2 is missing. | built and tested here |
| Linux x64 | WSL2 Ubuntu 22.04+ or any glibc 2.28+ host, with `libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev build-essential file patchelf` | `.deb` and `.AppImage` | not built yet |
| macOS arm64 / x64 | a Mac with Xcode, one build per architecture (pyarrow has no universal2 wheel; macOS 12+) | `.app` and `.dmg` | not built yet (needs a Mac) |
| Android, iOS | `pnpm tauri android init` / `ios init` (NDK, JDK 17 for Android; Xcode for iOS) | client app, no engine | `cargo clippy --target aarch64-linux-android` passes. Projects are not generated yet. |

The installers are unsigned. Windows SmartScreen warns on first run, and macOS Gatekeeper blocks
an unsigned, un-notarized app.

### Developing

`cargo run` (debug) finds the runtime at `src-tauri/resources/runtime-<triple>/` and the console
at `console/dist`. With `VEYLTRACE_APP_RUNTIME=<folder>`, the app uses another runtime folder,
for example an installed app's `py/`.

```sh
cd apps/veyltrace/src-tauri
cargo clippy --all-targets -- -D warnings
cargo test
```

### Checking a bundle

```sh
uv run python apps/veyltrace/scripts/smoke_bundle.py [--runtime <runtime folder or installed py/>]
```

The script runs synth-01 with AI off through the bundled CLI, starts the bundled gateway and
replays the run through the API (exit code 0 expected). It then runs the same case from the
checkout and compares run ids and every output's sha256. The run ids, and `verdict.json`, which
carries the run id, match only when the runtime reports the checkout's commit. Inside the
checkout, git gives it that commit. An installed copy needs core to read the build stamp
(`VEYLTRACE_CODE_COMMIT` or `_build_commit`).

## Sizes (measured 2026-11-29, Windows x64, commit b3a36855)

| Item | Size |
|---|---|
| Runtime folder (`runtime-x86_64-pc-windows-msvc`) | 246.5 MB, 5,682 files; longest relative path 105 characters |
| NSIS installer | 55.65 MiB |
| Installed (per-user, silent install in 17 s) | 238.8 MB, 5,687 files |
| Shell executable | 3.4 MB |
| Console build | 309 KB |
| `build_runtime.py` (CPython archive cached, uv cache warm) | 37 s |
| Launch to engine ready (installed, warm) | 2.6 s |

Linux and macOS sizes are not measured yet.
