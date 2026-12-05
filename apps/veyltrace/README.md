# Veyltrace app (Tauri 2)

The desktop and phone apps for Veyltrace (#679). One Tauri 2 project, written in Rust, with two
shapes:

- **Desktop** (Windows, macOS, Linux) runs the engine on the computer. The app starts the bundled
  CPython 3.12 as `python -I -m veyltrace_gateway --port <free>`, waits for `/api/v1/health`, then
  shows the console that the gateway serves on that same origin (`http://127.0.0.1:<port>/`).
  Web, desktop and LAN all run the same code path. The app registers no commands and grants
  no IPC permissions (no capabilities file applies to the desktop), so pages cannot call into
  Rust; the console learns a few facts about the shell and asks it for a few actions without IPC
  (see [Console bridge](#console-bridge)).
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
| Windows | Single instance (a second launch focuses the first). The main window's size and position are remembered; it is at least 720 x 480 (audit W-08). Links to other sites open in the system browser. A finished download (a run's card, a report) is shown in the file manager, since the console itself gives no sign of it (audit W-12). |
| Menu | File: Import telemetry… (the console's `/import`), Open data folder, Open runs folder, Open config folder, Open logs folder, Settings… (`Ctrl+,`; the console's `/settings`), Quit. Engine: Pair a phone…, Listen on the local network, Restart engine. View: Reload. Help: Veyltrace Help (`/help`), Keyboard shortcuts (`/help/shortcuts`), Check for updates… (the [Updates](#updates) window), About (version and engine build). On macOS, Settings… (`Cmd+,`) and About are in the Veyltrace menu. The console pages open in the main window; the console keeps its own route memory, so after an engine restart it reopens the page it was on. |

`<app data>` is `%LOCALAPPDATA%\dev.veyltrace.console` on Windows,
`~/Library/Application Support/dev.veyltrace.console` on macOS, and
`~/.local/share/dev.veyltrace.console` on Linux. It also holds `shell.json` (port, network
setting, `auto_check` for updates) and `logs/` (`engine.log`, `engine.1.log`, `shell.log`).

### Console bridge

The console in the main window knows it runs in the desktop app, and asks the shell for things,
without any IPC permission (`console/src/shell.ts`, #685):

- **Facts.** An initialization script of the main window sets `window.__VEYLTRACE_SHELL__` before
  the console's scripts run: `{version, updates: "on"|"off", autoCheck, dataDir, configDir,
  logsDir, lan}`, a frozen object built with serde_json, which the console renders as text. An
  initialization script is fixed when its window is built, so when these facts change at an engine
  restart (the network listener on or off) the shell builds the hidden main window again before it
  shows it; a change while the page is open (the check-at-start switch) is sent to the page with
  `eval`, followed by a `veyltrace-shell` event on `window`, and again when each page finishes
  loading.
- **Actions.** The console navigates to `http://shell-action.invalid/<name>`; the main window's
  navigation handler runs the action and cancels the navigation (`.invalid` never resolves). Only
  six names exist: `updates` (open the Updates window; `?theme=light|dark` makes it match the
  console's theme), `lan-on-pair` (as Engine > Pair a phone…), `open-data`, `open-config`,
  `open-logs` (open the folder) and `restart-engine`. Anything else on that host, or any other
  form (another scheme, a port, a user, a fragment, another query), is cancelled and ignored, never
  handed to the system browser (`pages::main_navigation`, with unit tests). Everything else keeps
  the old policy: the engine's own pages load, other links open in the system browser.

### Splash, error and pairing windows

The pages in `shell/` use the console's design system (docs/06 §5.4): the same tokens with the
same values in light and dark (`shell/shell.css`; `scripts/shell_fonts.test.mjs` compares them with
`console/src/styles.css`), the console's buttons, focus ring and notices, and a shape next to every
status word, so status is never colour alone. Inter is the console's own npm copy
(`@fontsource-variable/inter`): `scripts/shell_fonts.mjs` puts the latin face and its SIL OFL
licence into `shell/fonts/` (gitignored) during `pnpm run console`, which every bundle runs first.
Without it the pages fall back to system-ui. These pages live on the app's own origin, not the
gateway's, so they cannot read the theme saved in the console: they follow the system theme, which
is also the console's default. The one exception is the Updates window opened from the console
with `?theme=light|dark`: the shell sets that window's theme (and a matching background, so it
does not flash white) to the console's.

### Phone pairing

Engine > Listen on the local network starts a second listener for phones (#685): HTTPS on
`0.0.0.0:<LAN port>`, beside the plain-HTTP loopback listener this window keeps using. The engine
runs `--allow-lan --lan-port <LAN port>`; the gateway generates a self-signed certificate once
(under the data root, `gateway/tls/`), and every request on that listener needs a paired device's
token. No token is minted to start it, and nothing about this window changes. The LAN port is
chosen once and kept in `shell.json`, because paired phones saved it; if another program holds it,
the error window says so.

Engine > Pair a phone… opens the console's Devices page with a fresh one-time pairing code and its
QR code (`/devices?pair=1`). The code is valid for 5 minutes and works once; the QR code carries
the address, the code and the certificate's SHA-256 fingerprint, never a token. The phone app
scans it in the app, claims the code and gets its own token. With the network listener off, the
menu item first asks (a shell page, `shell/pair.html`), because turning it on restarts the engine.
The Devices page (and Settings > Devices) lists every paired device with its last-seen time;
Rename changes its name and Revoke cuts one off at its next request. No token or code ever passes through the shell.

On Windows, the first network bind makes Windows Firewall ask whether `python.exe` (in the
install's `py\python\` folder) may accept connections. Allow it on private networks. If the
prompt is dismissed or denied, the engine still starts but no phone gets an answer: allow
`python.exe` under Windows Security > Firewall & network protection > Allow an app through
firewall. The pairing page says the same. The app never changes firewall rules itself.

Setups, Tailscale and the Docker server are in [docs/guide/connect-devices.md](../../docs/guide/connect-devices.md).

### Updates

The desktop app can update itself with `tauri-plugin-updater` (#685; ADR
20261205-ak-first-run-help-import-updates, decision 1), driven from Rust with no IPC permission.

- **Only a signed build updates.** `pnpm bundle` sets the switch `VEYLTRACE_UPDATER=1` only when
  `TAURI_SIGNING_PRIVATE_KEY` is in its environment, which is how a release is built (see
  [Update signing and publishing](#update-signing-and-publishing)), and `src-tauri/build.rs` turns
  updates on (`cfg(veyltrace_updates)`) from that switch. Never leave `VEYLTRACE_UPDATER=1`
  exported in a shell: a build made outside `pnpm bundle` (`cargo build`, `tauri build`) would then
  turn the updater on without signed update artifacts. In any other build (development, CI without the secret, a
  self-built copy) the plugin is not registered, Help > Check for updates… says "Updates are off in
  this build", and `window.__VEYLTRACE_SHELL__.updates` is `"off"`. build.rs never names the key:
  Cargo keeps the value of every variable a build script watches (`rerun-if-env-changed`) in plain
  text under `target/`, so it watches only the switch (#685 review).
- **Platforms.** Auto-update covers **Windows and Linux** for now. The macOS app is built by the
  `apps` workflow, which signs nothing ([Building in CI](#building-in-ci)), so it has updates off
  and `latest.json` carries no macOS entry. A macOS entry needs the macOS bundle made with the
  updater key, which means giving that workflow job the two `TAURI_SIGNING_*` secrets (a later
  change by the lead).
- **Where.** The Updates window opens from Help > Check for updates… and from the console's
  Settings > Updates ("Check for updates…", the `updates` bridge action).
- **No network call without consent (NFR-6).** This is the one network call the shell makes that
  is not to its own engine. Check now is always a click. "Check for updates when Veyltrace starts"
  (the Updates window; `auto_check` in `shell.json`) is off by default; when on, the app asks for
  the latest version once per start, and opens the Updates window only if there is one.
- **What it asks.** `GET https://github.com/DuhItzAniket/Veyltrace/releases/latest/download/latest.json`
  (compiled in from `src-tauri/tauri.updater.conf.json`), which GitHub redirects to the asset of
  the release marked Latest. The request carries the plugin's user agent and nothing about the
  person or their data.
- **Install.** The window shows the new version, its date and its release notes (as text).
  Install and restart asks first, on the page; then the app downloads the installer with a
  progress bar, the plugin checks its minisign signature against the public key compiled into
  the app (`tauri.updater.conf.json`) and that the signature names the version `latest.json`
  announces (`requireSignedVersion`: the Tauri CLI 2.12 bundler writes `version:` into the
  signature's trusted comment, checked on a test bundle on 5 Dec 2026), the shell stops the engine, the plugin installs the update
  and the app restarts. On Windows the NSIS installer runs in passive mode (a progress window) and
  starts the app again; on Linux a .deb update asks for the password through `pkexec`; the
  AppImage is replaced in place. A failed check or install says why in plain words (offline,
  GitHub unreachable or answering with an error, no update for this computer, a bad signature, a
  cancelled password prompt) and leaves the installed version and its engine running.
- **The window** is `shell/updates.html`, a shell page like the others: data in `window.__VT__`,
  buttons as `http://shell-action.invalid/<name>` (`check`, `install`, `auto-check-on`,
  `auto-check-off`, `close`), and every state change pushed by the shell with `eval` of
  `window.__VT_UPDATE__(<json>)`, rendered with textContent. Download progress repaints once per
  percent.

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
  ships no licence file. It is installed as `py/THIRD_PARTY_NOTICES.txt`. The Rust crates
  compiled into the shell executable have their own file, `THIRD_PARTY_RUST.txt` (see
  [Rust crate notices](#rust-crate-notices)), which the bundle installs next to the app.
- Smoke-tests the result: imports, 10 engine entry points, no bench package.

It also writes `src-tauri/tauri.bundle.json`, the `--config` overlay that maps the runtime to `py/`,
the console build to `console/` and `THIRD_PARTY_RUST.txt` into the bundle. A plain `cargo build`
or `cargo clippy` needs none of it: the desktop `frontendDist` is `shell/`, and only the overlay
adds the large resources. `pnpm bundle` is `scripts/bundle.mjs`: `tauri build --config
src-tauri/tauri.bundle.json`, plus `--config src-tauri/tauri.updater.conf.json` when
`TAURI_SIGNING_PRIVATE_KEY` is set ([Update signing and publishing](#update-signing-and-publishing)); extra options (`--target`, `--bundles`)
are passed on.

### Rust crate notices

`THIRD_PARTY_RUST.txt` (committed, generated) lists every Rust crate compiled into the app for the
five shipped targets (Windows x64, Linux x64, macOS arm64, Android arm64, iOS arm64) with its
version, declared licence (SPDX), repository and targets, and carries each crate's licence files
(`LICENSE*`, `COPYING*`, `NOTICE*` and the `license-file` it names), identical texts once. Dev-
and build-dependencies are left out; procedural macros, which run in the compiler, are listed by
name and licence only. Crates that ship no licence file are listed with their expression, and no
text is invented for them. The desktop bundle installs it next to the app; the phone apps carry it
in their web content (`scripts/mobile_web.mjs`).

```sh
uv run --no-project python apps/veyltrace/scripts/rust_notices.py            # after any Cargo.lock change
uv run --no-project python apps/veyltrace/scripts/rust_notices.py --check    # was it regenerated?
```

The generator (`scripts/rust_notices.py`, standard library only) reads `cargo metadata --locked
--filter-platform <triple>` and the crates' sources in the cargo registry. The file records the
SHA-256 of `Cargo.lock` with the app's own version left out (so a release's version bump keeps it valid): `--check` (also run by CI's `docs` job), and `pnpm test` (`scripts/rust_notices.test.mjs`), fail when the
lock changed without a regeneration, with no cargo needed; `--check --full` regenerates in memory
and compares the bytes. Its tests: `uv run pytest apps/veyltrace/scripts/test_rust_notices.py`.

### Update signing and publishing

Two kinds of signing, independent of each other:

**Update signing (minisign, in place).** Signed update artifacts are what the updater installs.
A release build that should be able to update itself is made with the updater key in the
environment:

```sh
export TAURI_SIGNING_PRIVATE_KEY="$(cat /path/outside/the/repo/veyltrace-updater.key)"  # or the key file's path
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD=...                                           # the key's password
pnpm build-runtime && pnpm bundle
```

With the key set, `pnpm bundle` merges `src-tauri/tauri.updater.conf.json` (the public key, the
endpoint, `bundle.createUpdaterArtifacts: true`), so the Tauri CLI writes a `.sig` next to each
update artifact: the NSIS `-setup.exe` on Windows, the `.AppImage` (and `.deb`) on Linux, and
`Veyltrace.app.tar.gz` on macOS. With the key set it also passes `VEYLTRACE_UPDATER=1` to the
build, which turns updates on in the app (build.rs), so a build is either signed and updatable, or
neither. Without the key, `pnpm bundle` builds exactly as
before. The private key and its password stay outside the repository (AGENTS Never 6); losing the
key means no installed copy can be updated again, so keep a backup. The public key is in
`tauri.updater.conf.json` (key id `623BBE2AC6326A4D`).

To publish an update:

1. Build and sign on Windows and Linux as above, with `version` in `package.json` raised. Signing is
   a manual release step: no workflow uses the `TAURI_SIGNING_*` secrets yet, so the macOS build from
   the `apps` workflow is unsigned for updates and gets no entry (see **Platforms** under
   [Updates](#updates)).
2. Write the manifest from the artifacts and their `.sig` files:

   ```sh
   pnpm latest-json --version 1.1.0 --notes-file notes.md --out latest.json \
     --asset windows-x86_64-nsis=Veyltrace_1.1.0_x64-setup.exe \
     --asset linux-x86_64-appimage=Veyltrace_1.1.0_amd64.AppImage \
     --asset linux-x86_64-deb=Veyltrace_1.1.0_amd64.deb
   ```

   `scripts/latest_json.mjs` puts each `.sig` text and the release download URL
   (`releases/download/v<version>/<file>`) under the updater's `{os}-{arch}-{bundle}` key and the
   `{os}-{arch}` fallback, and refuses a `.sig` whose signed version is not `--version`. Once macOS
   builds are signed for updates, add `--asset darwin-aarch64-app=…` and `darwin-x86_64-app=…`; the
   two macOS archives have the same file name, so rename one before the upload.
3. Create the GitHub Release `v<version>` with the installers, the update artifacts, their `.sig`
   files and `latest.json`, and mark it Latest. Installed apps find it through
   `releases/latest/download/latest.json`; a pre-release or draft is never offered.

**Code signing (out of scope for now).** The installers are not code-signed, so Windows
SmartScreen warns on first run and macOS Gatekeeper blocks an unsigned, un-notarized app until it
is opened with right-click > Open. The updater's signature is checked by the app itself and does
not replace them. When certificates exist, they plug into the bundle config: on Windows
`bundle.windows.certificateThumbprint` (with `digestAlgorithm` and `timestampUrl`) or
`bundle.windows.signCommand` for a cloud or hardware key; on macOS `bundle.macOS.signingIdentity`
plus notarization credentials (`APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`, or an App Store
Connect API key) in the environment. Put them in an overlay like `tauri.updater.conf.json`, not in
`tauri.conf.json`, so a plain build keeps working without them.

Build each platform's runtime and installer on that platform: wheels and the smoke test need the
target's own interpreter.

| Platform | Where | Output | Status |
|---|---|---|---|
| Windows x64 | Windows 10/11 with VS Build Tools and WebView2 | `src-tauri/target/release/bundle/nsis/Veyltrace_<version>_x64-setup.exe`, per-user NSIS installer (no admin, no UAC). It downloads the WebView2 bootstrapper only if WebView2 is missing. An update first removes the old `py/` and `console/` (`src-tauri/windows/installer-hooks.nsh`), so no file of the previous runtime, such as an old wheel's dist-info, survives next to the new one. It does so only when `py/BUILD.json` shows the folder holds an earlier Veyltrace install, so a fresh install into a folder that already has its own `py` or `console` folder leaves them alone. Tested: a reinstall of the same version, and the hook on its own against a Veyltrace folder and a foreign one; an update between two different versions is not tested yet. | built and tested at the release commit caf0727d: silent per-user install, splash, console, a synth run with AI off to a verdict, Engine > Pair a phone…, and `smoke_bundle.py` (see [Sizes](#sizes)). With the Linux engine-lifetime fix (#685), a debug build passed `smoke_app.py` as of 67bb5e94 (2026-12-04; not rerun on Windows since) |
| Linux x64 | Ubuntu 22.04+ (WSL2 works) with `libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev build-essential file patchelf`; build from a clone in the Linux filesystem, not `/mnt/c` | `src-tauri/target/release/bundle/deb/Veyltrace_<version>_amd64.deb` (depends on `libwebkit2gtk-4.1-0`, `libgtk-3-0`) and `bundle/appimage/Veyltrace_<version>_amd64.AppImage`, where `<version>` is the app's version, such as `1.0.1`: `pnpm bundle --bundles deb,appimage`, with `APPIMAGE_EXTRACT_AND_RUN=1` where there is no FUSE (WSL) | built at the release commit caf0727d in WSL2 Ubuntu 24.04 and `smoke_bundle.py` passes (see [Sizes](#sizes)), but the 1.0.0 .deb and AppImage lose their engine about 1 s after it is ready (#685). The fix, built in WSL2 Ubuntu 24.04 from a clean clone at fb0ebab3 (2026-12-04): `smoke_app.py` passes for the .deb's payload, the AppImage and the release binary under Xvfb, each with a synth case run to a verdict (engine ready in 1.8 to 3.3 s, 30 of 30 health checks in 15 s, the engine gone 0.2 s after the app was killed), and the app kept its engine through Restart engine and Try again. An earlier build of the same Rust code (8c6b5668), installed as a .deb, also kept it through the network toggle on and off and a new pairing, and ran two synth cases from the console. The 1.0.0 .deb and AppImage fail the same check within about a second of `engine ready` |
| macOS arm64 / x64 | a Mac with Xcode, one build per architecture (pyarrow has no universal2 wheel; macOS 12+) | `.app` and `.dmg` | not built here (no Mac); the `apps` workflow builds both on GitHub macOS runners, see [Building in CI](#building-in-ci); not yet run or tested |
| Android | Windows, Linux or macOS with the Android SDK, NDK 28.2.13676358 and JDK 17 or 21 | debug APK (installable) and release APK, signed with the upload key when one is set ([Release signing](#release-signing)), else unsigned | debug APK built at the release commit caf0727d, installed and tested on a phone (Android 15) against a loopback gateway with the token required, over `adb reverse` (see [Phone app](#phone-app), [Sizes](#sizes)); no release APK at caf0727d. A signed release APK was built and verified with `apksigner` on 2026-12-05 (#685 Phase 3), and the release APK built from the merge of #693 (f1f7bc9d, upload-key certificate `94:C7:…:DD:5C`, not debuggable) was installed on a Moto g35 (Android 15): paired with a one-time code over `adb reverse` against a loopback gateway with the token required, it loaded cases and runs, kept its pairing through a force-stop and relaunch (the token came back from the Keystore vault), and its private storage cannot be read with `run-as` |
| iOS | a Mac with Xcode | simulator `.app`, unsigned `.xcarchive` and `.ipa` | not built here (no Mac); the `apps` workflow builds all three (first green run 47174037119, 2026-12-03); not installed or tested on a simulator or device |

The installers are not code-signed. Windows SmartScreen warns on first run, and macOS Gatekeeper
blocks an unsigned, un-notarized app until it is opened with right-click > Open (see
[Apple and Windows](#apple-and-windows-not-set-up)).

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
and replays the run through the API (exit code 0 expected). It then makes a one-time pairing code
for an HTTPS port P with `pair --json --lan-port P`, the CLI form of the code the Devices page
shows once the app serves phones (and what the server setup runs as `docker exec … pair`), and
checks the line as the console's `parsePairing` reads its QR text: a `code`, the `url` on
`https://…:P`, a `fingerprint` equal to the SHA-256 of the certificate it wrote, and `pair`, the
`{code, fp, url, veyltrace_pair: 2}` payload of that code, url and pin. It never prints the code.
`tests/test_smoke_bundle_pairing.py` runs the same check against the checkout's `pair` in CI, so a
change to the pairing line fails there first. It then runs the same case from the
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

The Android and iOS apps have no engine. They show the bundled console, which reaches a gateway on
a computer or a server through the app's own pinning forwarder (#685):

- **Forwarder** (`src-tauri/src/link/`). On start the shell opens `127.0.0.1:<random port>` with a
  random 32-byte key and tells the console both through an initialization script
  (`window.__VEYLTRACE_LINK__`; no IPC command). The console sends every gateway request there,
  naming the gateway and the pinned fingerprint in headers; the forwarder opens the TLS connection
  and accepts only the certificate whose SHA-256 the pairing QR code carried (without a pin, a
  publicly trusted certificate). The webview never speaks TLS to the gateway, which is why a
  self-signed certificate can be pinned at all. Requests without the key are refused, plain
  `http://` goes only to the phone's own loopback, and responses stream (the event streams work).
- **QR scanning.** The camera permission is asked only when the person taps Scan QR code. On
  Android the scanner is the app's own plugin, `veyltrace-scanner` (`ScannerPlugin.kt`): CameraX
  frames decoded on the phone by zxing-cpp (Apache-2.0). The APK has no Google Play services, ML
  Kit or Firebase code (lead decision, #685); it does have Google-maintained open-source
  libraries (AndroidX, CameraX, Material Components). A scan that is cancelled before the camera
  is ready never opens the camera (`ScanGate.kt`). On iOS it is
  `tauri-plugin-barcode-scanner` (Apple's AVFoundation).
- **Token vault (Android).** The device token is kept by the app's own plugin, `veyltrace-vault`
  (`VaultPlugin.kt`, `TokenVault.kt`; #685 Phase 3), never in the webview's storage: see
  [Where the token is kept](#where-the-token-is-kept).
- The scanner and the vault are the app's only IPC permissions, one capabilities file per phone
  platform (`src-tauri/capabilities/android.json`: the scanner's four commands and the vault's
  `load`, `save`, `clear`; `ios.json`: the barcode plugin's four); the desktop app grants none.
- **Alerts** (`src-tauri/src/link/watch.rs`, `src-tauri/src/mobile.rs`). With Phone alerts on
  (the card of that name in Settings, also on the Connection screen), the app holds `GET /api/v1/live/events` open and posts a local notification
  (`tauri-plugin-notification`) when the alert watcher fires and when a live diagnosis ends. No
  push service. Android freezes apps that are off screen, so "Keep watching with the screen off"
  starts a foreground service (`WatchService.kt`, type `specialUse`) with a permanent silent
  notification; iOS has none, so alerts arrive only while the app is open. A revoked phone stops
  watching and says so once; the shell then also stops the foreground service and saves the
  setting as off without its token, so the next launch does not try again. On Android the alert
  and verdict notifications are posted by `WatchPlugin.kt` on their own channel ("Alerts and
  diagnoses") marked private, with a lock-screen public version that reads only "Veyltrace
  alert": the full text names services and root causes. A phone whose lock screen is set to hide
  sensitive content shows only that title; a phone set to show all notification content still
  shows the full text on the lock screen. Each notification's id comes from its alert or run, so a
  new alert never replaces an older unread one. The notification permission
  is still asked through `tauri-plugin-notification`; iOS posts through that plugin.

### Connecting

1. On the computer: Engine > Pair a phone… (desktop app), or start a checkout's gateway with
   `--allow-lan --lan-port 8443` and run `uv run python -m veyltrace_gateway pair`.
2. On the phone: open Veyltrace. On the first start the setup guide's "Pair this phone" step has
   "Scan or type a pairing code", which opens the Connection screen; later it is Settings >
   Connection. Tap Scan QR code and point the camera at the code. The app claims the code, saves
   the address, the pin and its own token, and opens the cases.
3. Without a camera: type the address and the code; the app shows the certificate's fingerprint in
   groups of four for you to compare with the computer's before it pairs.

**Device name.** A phone pairs under its model name by default, never the name the person gave
the phone in Settings, which often holds their own name (lead decision, #685):

- Android: `Build.MANUFACTURER` and `Build.MODEL` (read by the shell from the
  `ro.product.manufacturer` and `ro.product.model` properties, `src/mobile.rs`) made readable, with
  the maker dropped when the model already names it: "motorola" and "moto g35 5G" give "Moto g35
  5G", "samsung" and "SM-S911B" give "Samsung SM-S911B" (`link::device_model_name`). The shell
  passes it to the console in `window.__VEYLTRACE_LINK__` (`device`).
- iOS: "iPhone" or "iPad".
- "Android phone" or "iPhone" only when the model is empty.

The Connection screen shows the name in an editable field ("This device's name") before you scan
or type the code, and the certificate step of the typed path shows it again. The computer's
Devices list adds the first characters of the device id when two devices share a name ("Moto g35
5G · b7e4"), so Revoke is never pressed on the wrong one. Rename on the computer's Devices page
(or in Settings) changes the name later; the device stays paired.

To try the app over USB without the network, forward the phone's loopback port to a loopback
gateway with `adb reverse tcp:<port> tcp:<port>` and pair with `http://127.0.0.1:<port>` (the only
plain-HTTP address the app accepts). Remove the forward afterwards with
`adb reverse --remove tcp:<port>`.

The token goes in an `Authorization` header, never in a URL.

### Where the token is kept

The console stores the address and the pin under its connection key (`veyltrace.connection`) in
the webview's storage, on that phone only. The token depends on the platform:

- **Android: the app's vault** (`veyltrace-vault`, #685 Phase 3, audit AND-16). `VaultPlugin.kt`
  generates an AES-256-GCM key inside the Android Keystore under the alias `veyltrace-vault`. The
  key is not exportable: the app can ask the Keystore to encrypt and decrypt with it, but neither
  the app nor anyone else can read the key out, and it is never in a backup or a device-to-device
  transfer. `TokenVault.kt` seals the token with it (a fresh 96-bit IV each time, associated data
  that names the use) and writes only the IV and the ciphertext to the app's private
  SharedPreferences file `veyltrace-vault` (`MODE_PRIVATE`). The console (`console/src/vault.ts`)
  loads the token before its first render, waiting at most 3 s; if the vault fails or does not
  answer, the app starts as not paired. A token that an older version left in the webview's
  storage is moved into the vault once and then removed there. If the Keystore has lost or
  invalidated the key (some phones do this when the lock screen changes), the vault forgets the
  ciphertext and the key and the app asks to pair again.
  - **Trade-off: no user authentication on the key.** The key works without a fingerprint or PIN
    prompt, so the app can open its token at every start without asking, as it did before. The
    price: anyone who can run code as the app on an unlocked phone (a rooted phone, or `adb
    run-as` on a debuggable build) can still have the Keystore decrypt the token. Requiring
    authentication would prompt at every launch, and a key bound to a recent unlock would fail
    after the time limit.
  - **Still outside the vault:** with Phone alerts on, the shell keeps the watch setting with its
    token in the app's private `watch.json`, because the Rust watcher reconnects on its own after
    a restart and with the screen off. App-private, never in a cloud backup (`allowBackup="false"`),
    but not sealed. Follow-up: let the watcher take the token from the vault.
- **iOS: still the webview's storage.** A Keychain plugin needs Swift code in a plugin crate of its
  own (`gen/apple` is generated in CI and not committed), which cannot be built or tested here.
  Follow-up ([threat model §6](../../docs/security/threat-model.md#6-remaining-risks), item 1).
- **Browser and desktop app:** the browser's or webview's `localStorage`, as before.

On every platform the Connection screen shows a saved token as "Token saved · Replace", never in
a field, so the token is not in the page or its accessibility tree once saved (audit AND-16).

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

The webview talks only to the app's own forwarder, so Android's network security config
(`res/xml/network_security_config.xml`) allows cleartext to `127.0.0.1` and `localhost` only and
forbids it everywhere else. The forwarder is Rust and does not use the Android trust store: a
user-installed CA (an MDM, a corporate proxy, malware) cannot intercept a pinned connection.
Backups are off (`allowBackup="false"`), so the token is not copied into a cloud backup.

The UI runs in Android System WebView, which is part of the phone, not the APK. The manifest opts
the app out of WebView usage and crash metrics (`android.webkit.WebView.MetricsOptOut`) and turns
WebView Safe Browsing off (`android.webkit.WebView.EnableSafeBrowsing` false): the webview loads
only the app's own files and the paired gateway through the forwarder, so Safe Browsing would
protect nothing and would send URL hashes to Google. Both entries are in the built APKs (`aapt2`,
5 Dec 2026); that WebView then sends nothing is *not verified* on the network. System components
(WebView updates, Google Play services, Android itself) follow the phone's own settings, which
the app does not control.

Permissions of the APK. The app's own manifest declares the first four; the notification plugin and
AndroidX add the rest when Gradle merges the manifests, so check the built APK
(`aapt dump permissions`), not `AndroidManifest.xml`. The full table, with versions and how each
was traced, is in [docs/security/threat-model.md §4.4.1](../../docs/security/threat-model.md).

| Permission | Declared by | Granted | Why |
|---|---|---|---|
| `INTERNET` | the app's manifest | install time | the forwarder's HTTPS to the paired gateway; the webview reaches only the forwarder on `127.0.0.1` |
| `FOREGROUND_SERVICE` | the app's manifest | install time | `WatchService`, only while "Keep watching with the screen off" is on |
| `FOREGROUND_SERVICE_SPECIAL_USE` | the app's manifest | install time | Android 14+ needs a type permission per foreground service; `WatchService` is `specialUse` |
| `CAMERA` | the app's manifest (its scanner plugin) | runtime, asked when the person taps Scan QR code | the in-app QR scanner; refusing leaves typing the URL and code. The camera is declared optional, so phones without one can install |
| `RECEIVE_BOOT_COMPLETED` | `tauri-plugin-notification` | install time | the plugin re-arms scheduled notifications after a reboot; **unused**: the app schedules none and does not start at boot |
| `WAKE_LOCK` | `tauri-plugin-notification` | install time | the plugin's timed notifications; **unused** |
| `POST_NOTIFICATIONS` | `tauri-plugin-notification` | runtime on Android 13+, asked when the person turns alerts on | the alert and verdict notifications and the foreground service's silent notification |
| `dev.veyltrace.console.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` | `androidx.core` (the app defines it, `protectionLevel="signature"`) | install time, only to apps signed with the app's key | keeps receivers registered at run time private below Android 13; AndroidX internals |

There is no storage, location, contacts, network-state or phone-state permission. The two unused ones could be
removed with `tools:node="remove"`; that is left for a later change with a check that the plugins
still work without them.

On iOS, `src-tauri/Info.ios.plist` (merged into the generated Info.plist) sets
`NSLocalNetworkUsageDescription` (iOS 14+ asks before the first LAN request),
`NSAllowsLocalNetworking` (the webview's plain HTTP to the forwarder) and
`NSCameraUsageDescription` (the scanner). The forwarder's own TLS is outside App Transport
Security.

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
pnpm android --release              # release APK, arm64: signed with the upload key if one is set (see Signing), else unsigned
pnpm android --target aarch64,x86_64
adb install -r src-tauri/gen/android/app/build/outputs/apk/arm64/debug/app-arm64-debug.apk
```

`pnpm android` (`scripts/android_build.mjs`) is `tauri android build --apk` plus a fix for
Windows. The Tauri CLI symlinks the Rust library into `jniLibs/`, and Windows allows symlinks only
in Developer Mode. Without it, the script copies the library and runs the same Gradle task.

The Android project is committed (`src-tauri/gen/android/`, generated by `tauri android init`
with Tauri CLI 2.12.6 and then edited). Regenerating it overwrites these hand edits, so compare
with git afterwards and redo any that were lost:

- `app/src/main/AndroidManifest.xml`: `INTERNET`, the foreground-service pair and `CAMERA`; the
  camera features declared optional; `allowBackup="false"`; the network security config; the
  `WatchService` declaration; `xmlns:tools` on `<manifest>`; inside `<application>` the WebView
  meta-data `android.webkit.WebView.MetricsOptOut` = `true` and
  `android.webkit.WebView.EnableSafeBrowsing` = `false`; and an `androidx.startup`
  `InitializationProvider` entry (`tools:node="merge"`) whose
  `androidx.emoji2.text.EmojiCompatInitializer` meta-data has `tools:node="remove"`, so AndroidX's
  emoji font loader never starts (on Android 7 to 10 it asked Google Play services for a font at
  every launch). Check with `aapt2 dump xmltree --file AndroidManifest.xml <apk>`: both WebView
  entries present, no `emoji` line.
- `app/src/main/res/xml/network_security_config.xml`: cleartext only to `127.0.0.1` and
  `localhost`.
- `app/src/main/res/values*/` (palette colours and theme) and `MainActivity.kt` (insets).
- `app/src/main/java/dev/veyltrace/console/`: `WatchPlugin.kt` and `WatchService.kt` (alerts),
  `ScannerPlugin.kt` (the QR scanner) and `ScanGate.kt` (which scan is current: a scan cancelled
  or replaced before CameraX is ready never binds the camera, and its late frame never answers a
  newer scan), all #685; `VaultPlugin.kt` (the token vault's `load`, `save`, `clear`, its
  Keystore key and its SharedPreferences file) and `TokenVault.kt` (the sealing, free of Android
  types so a JVM test drives it), #685 Phase 3.
- `app/src/androidTest/java/dev/veyltrace/console/`: `ScannerDecodeTest.kt` (the decoder),
  `ScanGateTest.kt` (the scanner's races, through `ScanGate`) and `TokenVaultKeystoreTest.kt` (the
  vault against the real Keystore, under its own alias and file), run with
  `./gradlew connectedArm64DebugAndroidTest` from `gen/android`, with a phone on adb. This
  installs the debug app over the one on the phone; to keep a phone's install, run them on an
  emulator instead (`assembleX86_64DebugAndroidTest`, then `adb -s <emulator> install` both APKs
  and `am instrument -w dev.veyltrace.console.test/androidx.test.runner.AndroidJUnitRunner`).
  `TokenVaultKeystoreTest` passed 4 of 4 that way on an API 36.1 emulator (5 Dec 2026).
- `app/src/test/java/dev/veyltrace/console/TokenVaultTest.kt`: the vault's sealing and failure
  paths on the JVM (`./gradlew testArm64DebugUnitTest` from `gen/android`, no phone needed).
- `app/build.gradle.kts`: Java 17, release signing from the environment or
  `keystore.properties` ([Release signing](#release-signing)), the scanner's dependencies (zxing-cpp 3.0.2,
  CameraX 1.5.2), the test runner and the test-only Java ZXing.
- `keystore.properties.example` (placeholders only) and the `.gitignore` entries for
  `keystore.properties`, `*.jks` and `*.keystore`.

`src-tauri/build.rs` gives the scanner plugin's four commands and the vault plugin's three their
permissions, and `src/mobile.rs` registers both; those live outside `gen/` and survive a
regeneration.

zxing-cpp is pinned at 3.0.2 (17 Feb 2026), a patch release of 3.0.0 with the same needs:
`kotlin-stdlib` 2.2.21 and `camera-core` 1.5.2, which match the app's Kotlin Gradle plugin 2.2.10
and CameraX 1.5.2. 3.1.0 and 3.1.1 need `kotlin-stdlib` 2.3.20, so the app's Kotlin would move to
2.3. 3.2.0 and 3.2.1 (the newest, 3 Dec 2026) also need CameraX 1.6.2 (and `kotlin-stdlib`
2.4.20). The ADR's dependency table has the details.

#### Licences in the APK

The release APK's libraries, from `app/build/outputs/sdk-dependencies/arm64Release/sdkDependencies.txt`
and each library's Maven POM (checked 5 Dec 2026). [NOTICE](../../NOTICE) §4 has the full list.

| Library | Version | Licence |
|---|---|---|
| zxing-cpp Android wrapper (`io.github.zxing-cpp:android`, native `libzxingcpp_android.so`) | 3.0.2 | Apache-2.0 |
| CameraX (`androidx.camera`: core, camera2, lifecycle, view, video, featurecombinationquery) | 1.5.2 | Apache-2.0; `camera-core` also lists a BSD licence for libyuv |
| AndroidX (appcompat, core, activity, lifecycle, webkit, emoji2, startup and others) | appcompat 1.7.1, webkit 1.14.0, emoji2 1.3.0 | Apache-2.0 |
| Material Components (`com.google.android.material:material`) | 1.12.0 | Apache-2.0 |
| Kotlin standard library, kotlinx.coroutines, kotlinx.serialization | 2.2.21, 1.9.0, 1.7.3 | Apache-2.0 |
| Jackson (core, annotations, databind, datatype-json-org) | 2.15.3 | Apache-2.0 |
| Guava listenablefuture, Error Prone, AutoValue, JetBrains and JSpecify annotations | 1.0, 2.15.0, 1.6.3, 23.0.0, 1.0.0 | Apache-2.0 |
| Android code of Tauri, `tauri-plugin-notification`, `tauri-plugin-opener` | 2.12.7, 2.8.1, 2.7.3 | Apache-2.0 OR MIT |
| Rust crates in `libveyltrace_app_lib.so` | `src-tauri/Cargo.lock` | listed with their texts in `THIRD_PARTY_RUST.txt` ([Rust crate notices](#rust-crate-notices)) |

The APK carries the Rust crates' notices (`THIRD_PARTY_RUST.txt` in its web content, from
`scripts/mobile_web.mjs`), but not yet the licence texts of the Java, Kotlin and native libraries
above: a known follow-up (ADR, Dependencies).

#### Signing the Android release

See [Release signing](#release-signing): the release APK is signed with the upload key when one is set, and
unsigned (it does not install) otherwise.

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

## Release signing

### Android release APK (upload key)

`src-tauri/gen/android/app/build.gradle.kts` signs the release build with an upload keystore
(#685 Phase 3). It takes each setting from the environment first, then from
`src-tauri/gen/android/keystore.properties`:

| Environment variable | `keystore.properties` | What |
|---|---|---|
| `VEYLTRACE_ANDROID_KEYSTORE` | `storeFile` | path of the keystore (`.jks` or PKCS12); relative paths are relative to `gen/android` |
| `VEYLTRACE_ANDROID_KEYSTORE_PASSWORD` | `storePassword` | the store password |
| `VEYLTRACE_ANDROID_KEY_ALIAS` | `keyAlias` | the key's alias |
| `VEYLTRACE_ANDROID_KEY_PASSWORD` (optional) | `keyPassword` (optional) | the key's password; the store password when unset |

With none of the first three set, the release APK is built unsigned, as before, and does not
install. With only some of them, a release build stops and names the missing ones (never their values); a debug build or an IDE sync goes on. A
trailing newline, as in a password file, is dropped. `keystore.properties.example` shows the file's
shape with placeholders. `keystore.properties`, `*.jks` and `*.keystore` are git-ignored
(`gen/android/.gitignore`, AGENTS Never 6); keep the keystore and its password outside the
repository. On Windows, with the password in a file, set the variables in the same PowerShell
session as the build, so the password never appears on screen or in the shell history:

```powershell
$env:VEYLTRACE_ANDROID_KEYSTORE = "C:\path\to\veyltrace-upload.jks"
$env:VEYLTRACE_ANDROID_KEYSTORE_PASSWORD = Get-Content -Raw C:\path\to\veyltrace-upload.password
$env:VEYLTRACE_ANDROID_KEY_ALIAS = "veyltrace-upload"
pnpm -C apps/veyltrace android --release
```

`pnpm android` says before the build where the signing comes from (the environment,
`keystore.properties`, or none) and after it whether each APK is signed, without printing a path,
alias or password. Gradle's configuration cache (`gen/android/.gradle/`, git-ignored) stores the
values it read, encrypted. Check a signed APK and compare its certificate with the project's:

```sh
apksigner verify --print-certs src-tauri/gen/android/app/build/outputs/apk/arm64/release/app-arm64-release.apk
```

The project's upload certificate (public, safe to publish, so anyone can check an APK):
`SHA-256 94:C7:3E:5C:9F:E8:D6:59:66:9F:1E:EC:5E:C9:07:13:D6:AD:50:FE:B8:33:0B:3B:BB:83:B9:78:70:A2:DD:5C`.

> **Back up the upload keystore and its password now, in two places you control** (for example an
> encrypted USB stick and a password manager's file vault). Android installs an update only if it is
> signed with the same key as the installed app. If the key is lost, every sideloaded user must
> uninstall the app (losing its data, including the pairing) and install the new build. On Google
> Play, Play App Signing keeps the app's own signing key, and an upload key can be reset through
> Play support (it takes days); outside Play there is no such reset. A leaked key lets someone else
> publish an "update" that phones accept: rotate it (APK Signature Scheme v3 key rotation, or a
> Play upload-key reset) and tell users.

The debug APK is signed with the Android SDK's debug key (`~/.android/debug.keystore`) as before;
it is not the upload key, and a debug build cannot update a release install or the other way round.

### Apple and Windows (not set up)

Code-signing certificates for macOS, iOS and Windows are paid and are not part of this project yet;
the installers and the iOS archive are unsigned (see [Building](#building) and
[Building in CI](#building-in-ci)). Where they plug in, when the lead adds them:

- **macOS** (Developer ID Application certificate, then notarization): Tauri's
  `bundle.macOS.signingIdentity` in `src-tauri/tauri.macos.conf.json`, or `APPLE_SIGNING_IDENTITY`;
  in CI the certificate comes in as `APPLE_CERTIFICATE` (base64 `.p12`) and
  `APPLE_CERTIFICATE_PASSWORD`, and notarization takes `APPLE_ID`, `APPLE_PASSWORD` (an app-specific
  password) and `APPLE_TEAM_ID`, or an App Store Connect API key. `.github/workflows/apps.yml` would
  read them as secrets.
- **iOS**: an Apple development team (`bundle.iOS.developmentTeam` or `APPLE_DEVELOPMENT_TEAM`);
  CI then drops `--no-sign` from `tauri ios build`.
- **Windows** (Authenticode): `bundle.windows.certificateThumbprint`, `digestAlgorithm` and
  `timestampUrl` in `src-tauri/tauri.windows.conf.json` for a certificate in the Windows store, or
  `bundle.windows.signCommand` for a cloud signing service.

The desktop app's update signing key (Tauri updater, ADR 20261205-ak-first-run-help-import-updates,
decision 1) is a separate key and is not a code-signing certificate.

## Building in CI

`.github/workflows/apps.yml` builds the Mac and iOS apps on GitHub's free macOS runners, as the
user decided: Actions is used for builds only, and only for the apps that need a Mac. Windows,
Linux and Android are built by hand on their own platform with the commands above. The workflow
runs on manual dispatch (Actions > apps > Run workflow) and on a pushed `v*` tag, never on a pull
request or a branch push. It uploads the builds as workflow artifacts (kept 30 days). It never
creates or publishes a release, signs nothing and needs no secrets, so its Mac builds have
updates off ([Updates](#updates)). A signed release build is made by hand with the key
([Update signing and publishing](#update-signing-and-publishing)); if CI ever signs, the key goes in as a repository secret mapped to
`TAURI_SIGNING_PRIVATE_KEY` only in the job that bundles, and the job must still run without it.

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

Android arm64, version 1.0.1 plus #685 Phases 2 and 3 (scanner, alerts, token vault), measured
2026-12-05 on Windows from branch `reason/685-phase3-d2-android`:

| Item | Size |
|---|---|
| Release APK, signed with the upload key (APK Signature Scheme v2; certificate SHA-256 `94:C7:…:DD:5C`, see [Release signing](#release-signing)) | 9.4 MiB (9,828,444 bytes) |
| Debug APK | 162.9 MiB (170,829,675 bytes) |
| Permissions (`aapt2 dump permissions`, both APKs) | the eight in [Network policy](#network-policy), none added by the vault |

macOS and iOS sizes are not measured yet.
