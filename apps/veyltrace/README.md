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
  paired gateway through its Connection screen (see [Phone app](#phone-app)).

The UI is the console (`console/`), so this folder holds only the shell. The Rust code is in
`src-tauri/src/`, the splash, error and pairing pages are in `shell/`, and the Android project is
in `src-tauri/gen/android/`.

## How the desktop app runs the engine

| Step | What happens |
|---|---|
| Config | On first launch, and after an update, the bundled `config/` is copied byte for byte to `<app data>/config`. The old copy, with any edits, is moved to `config.previous-<old version>-<old commit>`, and no later update overwrites it. Core writes runs next to the config directory, so runs go to `<app data>/runs`, never into the install folder. Config hashes stay identical to a checkout's. |
| Data root | `$VEYLTRACE_DATA` if you set it. Otherwise an existing `~/veyltrace-data`, shared with a checkout's CLI. Otherwise `<app data>/veyltrace-data`. |
| Process | `python -I -X utf8 -B -m veyltrace_gateway --port P --console-dist <bundle>/console`, with `VEYLTRACE_CONFIG_DIR`, `VEYLTRACE_DATA`, `VEYLTRACE_CODE_COMMIT` (the build stamp) and `OMP/OPENBLAS/MKL/VECLIB_*_THREADS=1`, the same pins as the CLI. `-I` keeps a user's `PYTHONPATH` and site-packages out. |
| Port | Free loopback port. The last one is reused when it is still free, so the console keeps its origin, and with it its saved theme and connection, from one launch to the next. With Listen on the local network on, the port is fixed: paired phones saved it, so if another program holds it the error window says so instead of moving to a new port. The port is tested on the address the engine binds (`0.0.0.0` on the network). |
| Start | A splash window shows progress while the shell polls `/api/v1/health` (timeout 180 s). If the engine exits or never answers, an error window shows the reason, the last 120 lines of `logs/engine.log`, and buttons to try again, open the logs or quit. |
| Lifetime | The engine runs in a Windows job object, or a Unix process group with a parent-death signal on Linux, so it dies with the app even if the app crashes. macOS has no parent-death signal: there a normal quit stops the engine, but a crashed app leaves it running. Linux sends the signal when the *thread* that started the child exits, not the app, so the app starts every child process on one thread that lives as long as the app (`spawner` in `engine.rs`), whichever thread asks: boot, Try again, the network toggle or a new pairing. Version 1.0.0 started the engine on a short-lived thread, so on Linux the engine was stopped about 1 s after it was ready (#685). If the engine exits while the app is open, the error window says so. |
| Windows | Single instance (a second launch focuses the first). The main window's size and position are remembered. Links to other sites open in the system browser. |
| Menu | File: Open data folder, Open runs folder, Open logs folder, Quit. Engine: Pair a phone…, Listen on the local network, Restart engine. View: Reload. Help: About (version and engine build). |

`<app data>` is `%LOCALAPPDATA%\dev.veyltrace.console` on Windows,
`~/Library/Application Support/dev.veyltrace.console` on macOS, and
`~/.local/share/dev.veyltrace.console` on Linux. It also holds `shell.json` (port, network
setting) and `logs/` (`engine.log`, `engine.1.log`, `shell.log`).

### Splash, error and pairing windows

The pages in `shell/` use the console's design system (docs/06 §5.4): the same tokens with the
same values in light and dark (`shell/shell.css`; `scripts/shell_fonts.test.mjs` compares them with
`console/src/styles.css`), the console's buttons, focus ring and notices, and a shape next to every
status word, so status is never colour alone. Inter is the console's own npm copy
(`@fontsource-variable/inter`): `scripts/shell_fonts.mjs` puts the latin face and its SIL OFL
licence into `shell/fonts/` (gitignored) during `pnpm run console`, which every bundle runs first.
Without it the pages fall back to system-ui. These pages live on the app's own origin, not the
gateway's, so they cannot read the theme saved in the console: they follow the system theme, which
is also the console's default.

### Phone pairing

Engine > Pair a phone… shows this session's pairing again when there is one; it mints nothing
and restarts nothing. Without one, or after New token…, it first opens a confirm page: a new
token un-pairs every phone paired before and, while the engine listens on the network, restarts
the engine, which stops a run in progress. Only Create token on that page runs
`python -m veyltrace_gateway pair --json --host 0.0.0.0 --port P`. The gateway mints a new
per-install token (it stores only the token's SHA-256), and the app draws the QR code from the
command's payload: `{"token","url","veyltrace_pair"}`, never a URL with the token in its query.
The engine reads its token when it starts, so a new token restarts an engine that is already
listening on the network.

Engine > Listen on the local network needs a token, because a LAN bind without one refuses to
start (exit 4). It reuses this session's pairing, or opens the same confirm page (Create token
and listen on the network), and then restarts the engine with `--host 0.0.0.0 --allow-lan`. From then on,
every API request needs the token. The app gives the token to its own console through the
console's connection key in localStorage. The token stays in memory and is never logged. Plain
HTTP on a LAN can be sniffed: off a trusted network, use `tailscale serve` or a reverse proxy
with TLS (docs/06 §3.6).

On Windows, the first network bind makes Windows Firewall ask whether `python.exe` (in the
install's `py\python\` folder) may accept connections. Allow it on private networks. If the
prompt is dismissed or denied, the engine still starts but no phone gets an answer: allow
`python.exe` under Windows Security > Firewall & network protection > Allow an app through
firewall. The pairing window says the same.

The phone app cannot scan the QR code itself yet (no camera permission, no barcode-scanner
plugin; APP-06 phone scanning is not built). Scan it with the phone's camera app, copy the text,
and paste it into the pairing field of the app's Connection screen, or type the address and
token.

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
pnpm build-runtime  # scripts/build_runtime.py: CPython + engine wheels -> src-tauri/resources/runtime-<triple>/
pnpm bundle         # builds the console (pnpm -C ../../console build), copies Inter for shell/, then the installer
```

The script is `build-runtime`, not `runtime`: pnpm 12 has a built-in `pnpm runtime` command that
shadows a script of that name. `pnpm build-runtime` runs `uv run python apps/veyltrace/scripts/build_runtime.py`. The script does the
following:

- Downloads the pinned python-build-standalone CPython 3.12.13 (release 20260807,
  `install_only_stripped`) and checks it against the sha256 from that release's `SHA256SUMS`.
- Installs the hash-locked wheels from `uv export --frozen --no-dev` for every workspace member
  except veyltrace-bench, then the members themselves (`uv build`).
- Removes tests, Tk, headers and import libraries, then precompiles everything with
  `unchecked-hash` pycs, so the app can run with `-B` and never writes into its install folder.
- Copies `config/` and writes `BUILD.json` (commit, CPython archive and sha256, every installed
  version) and core's `_build_commit` stamp.
- Writes `THIRD_PARTY_NOTICES.txt`: the repository LICENSE, CPython's `LICENSE.txt` (which
  carries the notices of the libraries CPython links), and for every third-party wheel its name,
  version, declared licence and each licence file in its dist-info. The build fails if a wheel
  ships no licence file. It is installed as `py/THIRD_PARTY_NOTICES.txt`. Notices for the Rust
  crates compiled into the shell executable are not collected yet.
- Smoke-tests the result: imports, 10 engine entry points, no bench package.

It also writes `src-tauri/tauri.bundle.json`, the `--config` overlay that maps the runtime to `py/`
and the console build to `console/` inside the bundle. A plain `cargo build` or `cargo clippy` needs
neither: the desktop `frontendDist` is `shell/`, and only the overlay adds the large resources.

Build each platform's runtime and installer on that platform: wheels and the smoke test need the
target's own interpreter.

| Platform | Where | Output | Status |
|---|---|---|---|
| Windows x64 | Windows 10/11 with VS Build Tools and WebView2 | `src-tauri/target/release/bundle/nsis/Veyltrace_<version>_x64-setup.exe`, per-user NSIS installer (no admin, no UAC). It downloads the WebView2 bootstrapper only if WebView2 is missing. An update first removes the old `py/` and `console/` (`src-tauri/windows/installer-hooks.nsh`), so no file of the previous runtime, such as an old wheel's dist-info, survives next to the new one. It does so only when `py/BUILD.json` shows the folder holds an earlier Veyltrace install, so a fresh install into a folder that already has its own `py` or `console` folder leaves them alone. Tested: a reinstall of the same version, and the hook on its own against a Veyltrace folder and a foreign one; an update between two different versions is not tested yet. | built and tested at the release commit caf0727d: silent per-user install, splash, console, a synth run with AI off to a verdict, Engine > Pair a phone…, and `smoke_bundle.py` (see [Sizes](#sizes)). With the Linux engine-lifetime fix (#685), a debug build passed `smoke_app.py` as of 67bb5e94 (2026-12-04; not rerun on Windows since) |
| Linux x64 | Ubuntu 22.04+ (WSL2 works) with `libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev build-essential file patchelf`; build from a clone in the Linux filesystem, not `/mnt/c` | `src-tauri/target/release/bundle/deb/Veyltrace_<version>_amd64.deb` (depends on `libwebkit2gtk-4.1-0`, `libgtk-3-0`) and `bundle/appimage/Veyltrace_<version>_amd64.AppImage`, where `<version>` is the app's version, such as `1.0.1`: `pnpm bundle --bundles deb,appimage`, with `APPIMAGE_EXTRACT_AND_RUN=1` where there is no FUSE (WSL) | built at the release commit caf0727d in WSL2 Ubuntu 24.04 and `smoke_bundle.py` passes (see [Sizes](#sizes)), but the 1.0.0 .deb and AppImage lose their engine about 1 s after it is ready (#685). The fix, built in WSL2 Ubuntu 24.04 from a clean clone at fb0ebab3 (2026-12-04): `smoke_app.py` passes for the .deb's payload, the AppImage and the release binary under Xvfb, each with a synth case run to a verdict (engine ready in 1.8 to 3.3 s, 30 of 30 health checks in 15 s, the engine gone 0.2 s after the app was killed), and the app kept its engine through Restart engine and Try again. An earlier build of the same Rust code (8c6b5668), installed as a .deb, also kept it through the network toggle on and off and a new pairing, and ran two synth cases from the console. The 1.0.0 .deb and AppImage fail the same check within about a second of `engine ready` |
| macOS arm64 / x64 | a Mac with Xcode, one build per architecture (pyarrow has no universal2 wheel; macOS 12+) | `.app` and `.dmg` | not built here (no Mac); the `apps` workflow builds both on GitHub macOS runners, see [Building in CI](#building-in-ci); not yet run or tested |
| Android | Windows, Linux or macOS with the Android SDK, NDK 28.2.13676358 and JDK 17 or 21 | debug APK (installable) and unsigned release APK | debug APK built at the release commit caf0727d, installed and tested on a phone (Android 15) against a loopback gateway with the token required, over `adb reverse` (see [Phone app](#phone-app), [Sizes](#sizes)); no release APK at caf0727d, because no release keystore exists here |
| iOS | a Mac with Xcode | simulator `.app`, unsigned `.xcarchive` and `.ipa` | not built here (no Mac); the `apps` workflow builds all three (first green run 47174037119, 2026-12-03); not installed or tested on a simulator or device |

The installers are unsigned. Windows SmartScreen warns on first run, and macOS Gatekeeper blocks
an unsigned, un-notarized app until it is opened with right-click > Open.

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

The script runs synth-01 with AI off through the bundled CLI, starts the bundled gateway with
`--console-dist`, as the app does, checks that it serves the console at `/` and at a deep link,
and replays the run through the API (exit code 0 expected). It runs `pair --json --host 0.0.0.0
--port P`, as Engine > Pair a phone does, and checks the `url`, `token` and `pair` keys the app
reads. These are the two gateway interfaces the Rust shell depends on, so a change to either
fails here. It then runs the same case from the
checkout and compares run ids and every output's sha256. The run ids, and `verdict.json`, which
carries the run id, match only when the runtime reports the checkout's commit. Inside the
checkout, git gives it that commit. An installed copy needs core to read the build stamp
(`VEYLTRACE_CODE_COMMIT` or `_build_commit`).

`smoke_bundle.py` runs the bundled Python itself, so it cannot see what the Rust shell does to
the engine. `smoke_app.py` launches the built app and checks the engine the app started:

```sh
uv run python apps/veyltrace/scripts/smoke_app.py [--app <binary or AppImage>] [--screenshots <dir>]
```

It waits for `engine ready` in the app's `shell.log` and, on Linux, checks that this engine is a
child of the app. Then it requires `/api/v1/health` to answer every 0.5 s for 15 s (`--hold`),
runs a synth case with AI off through `POST /api/v1/runs`, and finally kills the app and requires
the engine to stop within 10 s. After a failed step it waits 3 s for the shell to notice and prints
what the shell logged. The default `--app` is `src-tauri/target/release/veyltrace-app`; pass
`/usr/bin/veyltrace-app` for an installed .deb, or an AppImage. The app gets none of your
`VEYLTRACE_*` variables: `VEYLTRACE_APP_RUNTIME`, for one, would swap the bundled runtime for
another. On Linux it runs the app under `xvfb-run` (`sudo apt install xvfb`) with the X11 backend,
a D-Bus session of its own and temporary XDG folders, so it never touches your own Veyltrace or its
data; `--screenshots` (ImageMagick) saves the screen after the hold, or after a failed step once
the error window shows. The data root is a temporary folder everywhere, but
on Windows the app keeps its config, runs and logs in its real folder
(`%LOCALAPPDATA%\<identifier>`), so test a build with another identifier: build with
`TAURI_CONFIG={"identifier":"dev.veyltrace.smoke"}` and pass `--identifier dev.veyltrace.smoke`.
macOS is not supported (no parent-death signal, see Lifetime above).

No CI job runs the Windows or Linux shell, so before a release tag run the cargo checks
([Developing](#developing)) on Linux and Windows, and `smoke_app.py` against the .deb and the
AppImage built from the release commit ([docs/10 §8](../../docs/10-sdlc-and-quality.md#8-release-process)).

## Phone app

The Android and iOS apps have no engine. They show the console, which talks to a gateway on a
computer over HTTP(S), exactly as it does in a browser. The webview's origin is
`http://tauri.localhost` on Android and `tauri://localhost` on iOS, and both are in the gateway's
`api.cors_origins` (`config/gateway.yaml`), so the console's requests, bearer token included, pass
CORS.

### Connecting

1. On the computer: the desktop app's Engine > Listen on the local network (it pairs first), or
   `uv run python -m veyltrace_gateway pair` and then
   `uv run python -m veyltrace_gateway --host 0.0.0.0 --allow-lan`.
2. On the phone: open Veyltrace. With no saved connection, the console's API calls reach only
   the app's own origin, which answers with the bundled `index.html`, so the console opens its
   Connection screen with a "no gateway answers here yet" notice. Enter the engine address
   (`http://<computer's LAN IP>:<port>`) and the token, or scan the pairing QR code with the
   phone's camera app and paste its text into the pairing field, which fills in both. The app
   has no scanner of its own.

To try the app over USB without a LAN bind, forward the phone's loopback port to a loopback
gateway with `adb reverse tcp:<port> tcp:<port>` and connect to `http://127.0.0.1:<port>`. With
`api.auth_required: true` the loopback gateway still requires the token from `pair`. Remove the
forward afterwards with `adb reverse --remove tcp:<port>`.

The console stores the address and token under its connection key (`veyltrace.connection`) in the
webview's localStorage, on that phone only. The token goes in an `Authorization` header, never in
a URL.

### Which web content is bundled

`scripts/mobile_web.mjs` (run by `beforeBuildCommand` in `tauri.android.conf.json` and
`tauri.ios.conf.json`) assembles `.mobile-web/`, the phone app's `frontendDist`:

- If the console build has its own Connection screen (its scripts contain the connection key), the
  console build is used as is. This is the normal case once the console's Connection screen is
  merged.
- Otherwise the script stops with exit code 1, because such a phone app cannot show runs.
- Only with `--allow-fallback` (or `VEYLTRACE_MOBILE_ALLOW_FALLBACK=1`) does it bundle the
  stand-in Connection screen in `shell/mobile/`, and it prints a warning. It is for test builds.
  That page checks `/api/v1/health`, then checks the token against `/api/v1/runs`, and saves the
  connection under the same key. It explains each failure in plain words (no answer, wrong token,
  not a Veyltrace engine). It does not open the console the gateway serves, because that console
  runs on the gateway's own origin, never sees the token saved in the app, and would answer
  every request with 401. It says so and asks for an app built with the Connection screen. That
  app runs on the same app origin, so it picks up the saved connection.

`VEYLTRACE_MOBILE_CONSOLE=<dist>` (or `node scripts/mobile_web.mjs --console <dist>`) bundles
another console build, for example one from a branch. `.mobile-web/MOBILE_WEB.json` records which
source was used and every file.

### Network policy

Android's network security config can scope cleartext only by domain name, not by IP range, so
"cleartext only for 10/8, 172.16/12, 192.168/16 and 100.64/10" cannot be written there, and the
paired address is known only at run time. The app therefore allows cleartext to any host
(`res/xml/network_security_config.xml`, which records the rationale):

- the app contacts only the host the person typed or scanned;
- a LAN bind requires the per-install bearer token (the gateway exits 4 without one), and every
  API request carries it;
- plain `http://` still sends the token unencrypted, and the console's Connection screen does not
  warn about it (only the stand-in page of `--allow-fallback` test builds does), so use it only on
  a network you trust.

`https://` works for any gateway with a publicly trusted certificate (`tailscale serve`, a reverse
proxy). Release builds trust only the system CAs, because a user-installed CA (an MDM, a corporate
proxy, malware) could otherwise intercept an https connection and read the token; a self-signed
`api.tls_cert` therefore works only in debug builds (`debug-overrides` trusts user CAs). The only
permission is `INTERNET`. Backups are off
(`allowBackup="false"`), so the token is not copied into a cloud backup.

On iOS, `src-tauri/Info.ios.plist` (merged into the generated Info.plist) sets
`NSLocalNetworkUsageDescription` (iOS 14+ asks before the first LAN request),
`NSAllowsLocalNetworking`, and `NSAllowsArbitraryLoadsInWebContent` for an `http://` Tailscale
address, which App Transport Security does not count as local. The rationale is the same as on Android.

### Layout

Android 15 and later draw every app edge to edge, and an app that targets SDK 35+ cannot opt out.
`MainActivity.kt` pads the content view by the status bar, navigation bar, display cutout and
keyboard insets, so the console is never drawn under the clock or behind the keyboard. The window
background, which shows behind the bars, follows the palette in light and dark (`res/values*/colors.xml`).

### Android

Needs the Android SDK (platform 37), NDK 28.2.13676358, a JDK 17 or 21 (Gradle 9.6 and AGP 9.3
run on either), and the Rust targets `aarch64-linux-android` (phones) and `x86_64-linux-android`
(emulator).

```sh
cd apps/veyltrace
export ANDROID_HOME=~/Android/Sdk NDK_HOME=$ANDROID_HOME/ndk/28.2.13676358 JAVA_HOME=<jdk 21>
pnpm android                        # debug APK, arm64
pnpm android --release              # unsigned release APK, arm64
pnpm android --target aarch64,x86_64
adb install -r src-tauri/gen/android/app/build/outputs/apk/arm64/debug/app-arm64-debug.apk
```

`pnpm android` (`scripts/android_build.mjs`) is `tauri android build --apk` plus a fix for
Windows. The Tauri CLI symlinks the Rust library into `jniLibs/`, and Windows allows symlinks only
in Developer Mode. Without it, the script copies the library and runs the same Gradle task.

The Android project is committed (`src-tauri/gen/android/`, generated by `tauri android init`
with Tauri CLI 2.12.6 and then edited). The edits are the manifest (INTERNET only, no backup,
network security config), the network security config, the palette colours and theme,
`MainActivity.kt` (insets), Java 17 and optional release signing in `app/build.gradle.kts`.
Regenerating the project overwrites these edits, so compare with git afterwards.

#### Signing the Android release

The release APK is unsigned and does not install. To sign it, create an upload keystore outside the
repository and describe it in `src-tauri/gen/android/keystore.properties`:

```properties
storeFile=/absolute/path/to/veyltrace-upload.jks
storePassword=...
keyAlias=upload
keyPassword=...
```

`app/build.gradle.kts` signs the release build when that file exists. The file and any `*.jks` or
`*.keystore` are gitignored (AGENTS Never 6). Keep the keystore safe: an update must be signed
with the same key.

### iOS

`src-tauri/gen/apple/` is not committed, because it can only be generated on a Mac:

```sh
cd apps/veyltrace
pnpm tauri ios init
pnpm tauri ios dev          # simulator
pnpm tauri ios build        # device; needs an Apple development team for signing
pnpm tauri ios build --no-sign --target aarch64-sim   # unsigned simulator .app, as CI does
```

Installing on a device needs an Apple team. TestFlight and the App Store need the paid Apple
Developer Program and App Review. The iOS project has not been built yet. To install a build,
sign it in Xcode (Organizer).

## Building in CI

`.github/workflows/apps.yml` builds the Mac and iOS apps on GitHub's free macOS runners, as the
user decided: Actions is used for builds only, and only for the apps that need a Mac. Windows,
Linux and Android are built by hand on their own platform with the commands above. The workflow
runs on manual dispatch (Actions > apps > Run workflow) and on a pushed `v*` tag, never on a pull
request or a branch push. It uploads the builds as workflow artifacts (kept 30 days). It never
creates or publishes a release, signs nothing and needs no secrets.

| Job | Runner | Artifacts |
|---|---|---|
| macos (macos-arm64) | macos-15 | `.dmg` (unsigned), `BUILD.json` |
| macos (macos-x64) | macos-15-intel | `.dmg` (unsigned), `BUILD.json` |
| ios | macos-15 | simulator `.app` and unsigned `.xcarchive`, zipped, and the unsigned `.ipa` |

Each macos job builds the embedded engine on its runner, bundles it and runs `smoke_bundle.py`
before it uploads. The ios job runs `tauri ios build --no-sign`, once for `aarch64-sim` and once
for `aarch64`, not xcodebuild: the Xcode project's Rust build phase needs the Tauri CLI to be
running. A manual run can build the ios job alone (Run workflow > "Build only the iOS job").
Attaching any build to a release is a separate, manual step.

## Sizes

The Windows installer, the Linux .deb and AppImage, and the Android debug APK were built and
tested at the release commit caf0727d on 2026-11-29, from a clean checkout of that commit (Linux:
a fresh clone in WSL2 Ubuntu 24.04). Each runtime's `BUILD.json` records that commit. The
installers are unsigned, and there is no release APK, because no Android release keystore exists
here. The release APK figure below is from the earlier build at 7bfb7d4c.

Windows x64, version 1.0.0 (measured 2026-11-29, commit caf0727d):

| Item | Size |
|---|---|
| Runtime folder (`runtime-x86_64-pc-windows-msvc`) | 288.7 MB, 7,756 files; longest relative path 131 characters |
| NSIS installer (`Veyltrace_1.0.0_x64-setup.exe`) | 67.22 MiB (70,480,653 bytes) |
| Installed (per-user, silent install in 33 s) | 293.9 MB, 7,773 files |
| Shell executable | 3.4 MB |
| Console build (with the Inter faces) | 1.61 MB |
| `build_runtime.py` (CPython archive cached, uv cache warm) | 35 s |
| `pnpm bundle` (cold Rust target directory) | 2 min 55 s for the Rust release build, then NSIS |
| Launch to engine ready (installed; first launch after install / warm) | 7 s (while a Linux build ran in WSL) / 2.3 to 4.5 s |

Linux x64, version 1.0.0 (measured 2026-11-29 in WSL2 Ubuntu 24.04, commit caf0727d):

| Item | Size |
|---|---|
| Runtime folder (`runtime-x86_64-unknown-linux-gnu`) | 458.8 MB, 8,691 files and 1,048 symlinks (the Linux numpy, scipy and pyarrow wheels bundle their own BLAS and Arrow libraries); `build_runtime.py` 9 s with the uv cache warm |
| `.deb` (`Veyltrace_1.0.0_amd64.deb`) | 183.9 MiB (192,825,932 bytes); installed size 551,271 KiB |
| `.AppImage` (`Veyltrace_1.0.0_amd64.AppImage`) | 207.4 MiB (217,487,864 bytes) |
| `pnpm bundle --bundles deb,appimage` (cold) | 6 min 18 s |
| Shell executable | 4.8 MB; needs glibc 2.39, the glibc of the build host. Build release artifacts on Ubuntu 22.04 (glibc 2.35) so that they run on older systems. |

Android arm64, version 1.0.0 (measured 2026-11-29 on Windows, Tauri CLI 2.12.6, commit caf0727d unless noted):

| Item | Size |
|---|---|
| Release APK (unsigned; LTO, `opt-level = "s"`, stripped) | 6.1 MiB, Rust library 4.7 MB (commit 7bfb7d4c; not rebuilt at caf0727d) |
| Debug APK | 128.9 MiB (135,130,301 bytes; unstripped Rust library with debug info, 127.9 MB) |
| Cold start to the first screen (Moto G35, Android 15, debug APK) | 0.9 s (`am start -W`); earlier build: 0.6 to 0.9 s over three starts |

macOS and iOS sizes are not measured yet.
