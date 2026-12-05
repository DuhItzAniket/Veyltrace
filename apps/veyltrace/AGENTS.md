# AGENTS.md — apps/veyltrace

Adds to the root [AGENTS.md](../../AGENTS.md) and never overrides it.

- **Lane:** Reason (lead). `apps/**` falls under the Reason lane in `.github/lanes.yml`.
- **Purpose:** the Tauri 2 (Rust) shell of the desktop apps (Windows, macOS, Linux), which run the bundled engine and gateway, and of the phone apps (Android, iOS), which are clients of a paired gateway.
- **Spec:** [README.md](README.md) · gateway rules [docs/06 §3.6](../../docs/06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console) · master [02 §8, §10](../../docs/02-architecture.md).
- **Inputs:** the built console (`console/dist`), the runtime that `scripts/build_runtime.py` builds, `config/`. **Outputs:** installers and APKs (git-ignored), never committed.

## Package rules

1. The shell holds no analysis and no UI of its own beyond the splash, error, pairing and updates pages in `shell/`. The UI is the console, and every verdict comes from the bundled gateway's `run_case`.
2. Register no Tauri commands in Rust (the Android scanner's and token vault's commands are their Kotlin plugins'). The desktop app grants no IPC permission, so its pages cannot call into Rust. The console in the main window gets `window.__VEYLTRACE_SHELL__` from an initialization script (data only, serde_json) and asks for an action by navigating to `http://shell-action.invalid/<name>`; the main window's navigation handler accepts exactly `updates`, `lan-on-pair`, `open-data`, `open-config`, `open-logs` and `restart-engine` (`pages::console_request_of`, with tests) and cancels everything else on that host. Add a name only together with `ShellAction` in `console/src/shell.ts` and a test, and never one that passes a token, a code, a path or a URL from the page. The phone app grants exactly one capability per phone platform, and only plugin commands (`src-tauri/capabilities/android.json` for the app's own zxing-cpp scanner plugin and its token vault plugin, `ios.json` for the barcode plugin); everything else the phone shell does (the pinning forwarder, alerts) is reached over HTTP on 127.0.0.1 with a per-launch key, never through IPC.
3. Desktop updates (`tauri-plugin-updater`, `src/desktop/updates.rs`) are on only in a build made with `TAURI_SIGNING_PRIVATE_KEY` set: `pnpm bundle` then sets the non-secret switch `VEYLTRACE_UPDATER=1`, from which build.rs sets `cfg(veyltrace_updates)`. Never leave `VEYLTRACE_UPDATER=1` exported in a shell: a build made outside `pnpm bundle` would then turn the updater on without signed update artifacts. build.rs must never name the key: Cargo stores the value of every `rerun-if-env-changed` variable in plain text under `target/`. The public key and endpoint come only from `src-tauri/tauri.updater.conf.json`; never add a second endpoint, a `dangerous*` option, or a way to install an unsigned or unverified file. The check at start stays off by default.
4. Start the engine only as `python -I -X utf8 -B -m veyltrace_gateway` on a free loopback port, with `VEYLTRACE_CONFIG_DIR`, `VEYLTRACE_DATA`, `VEYLTRACE_CODE_COMMIT` and the BLAS thread pins set to 1. Copy `config/` byte for byte, so config hashes match a checkout's.
5. Bind beyond loopback only through the gateway's HTTPS LAN listener (`--allow-lan --lan-port`); the loopback listener stays plain HTTP for the desktop's own window. Never log a token or a pairing code, never put either in a URL, and never pass either through the shell: pairing happens in the console's Devices page.
6. Never bundle model weights, Ollama, `veyltrace-bench`, data or `runs/` output (root AGENTS Never 6). Keystores and signing keys stay outside the repository.
7. A phone app never runs the engine. It ships the console build that has the Connection screen; the stand-in page in `shell/mobile/` is for test builds only (`--allow-fallback`).
8. `src-tauri/gen/android/` is generated and then edited. Regenerating it overwrites those edits, so compare with git afterwards.

## Commands

| Task | Command |
|---|---|
| Lint and test the shell | `cd apps/veyltrace/src-tauri && cargo clippy --all-targets -- -D warnings && cargo test`, then again with `VEYLTRACE_UPDATER=1` for the updates code |
| Test the build helpers | `pnpm -C apps/veyltrace test` · `uv run pytest apps/veyltrace/scripts/test_rust_notices.py` |
| Regenerate the Rust crate notices (after any Cargo.lock change) | `uv run --no-project python apps/veyltrace/scripts/rust_notices.py` (`--check` to verify) |
| Build the runtime | `pnpm -C apps/veyltrace build-runtime` |
| Build the installer | `pnpm -C apps/veyltrace bundle` (signed for updates when `TAURI_SIGNING_PRIVATE_KEY` is set; README "Signing") |
| Write an update manifest | `pnpm -C apps/veyltrace latest-json --version <v> --asset <platform>=<file> …` |
| Check a bundle against the checkout | `uv run python apps/veyltrace/scripts/smoke_bundle.py [--runtime <dir>]` |
| Check the built app keeps its engine (Linux: under Xvfb) | `uv run python apps/veyltrace/scripts/smoke_app.py [--app <binary>]` |
| Android APK | `pnpm -C apps/veyltrace android` |

## Never

- Never weaken the gateway's binding, TLS or token rules from the shell, and never make the phone forwarder accept a certificate other than the pinned one (or, without a pin, a CA-trusted one).
- Never add a network call from the shell other than to the engine it started (desktop) or the gateway the user paired (phone). The one deliberate exception is the desktop update check (#685; ADR 20261205-ak-first-run-help-import-updates): `GET` of `latest.json` from the project's GitHub releases, and the download of the update it names, only after a click on Check now or Install, or at start when the person turned that on (off by default, NFR-6), and only in a build that can update itself (rule 3).
- Never read, print, log or commit the updater's private key or its password, and never add the release secrets to GitHub from an agent session.
- Never commit installers, APKs, runtimes or `src-tauri/target/`.
