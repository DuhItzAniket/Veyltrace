# The apps guide a new customer, import their telemetry, keep the phone token in the Keystore and update only when asked

- **Status:** Accepted (lead decision of 3 Dec 2026 in #685, Phase 3; the design below was delegated)
- **Date:** 2026-12-05
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead
- **Consulted:** Explain (the gateway, console and `config/gateway.yaml` are theirs; a cross-lane change)
- **Issue / CCR:** #685 (v1.1.0, Phase 3). No contract shape changes. The gateway API gains routes and envelopes (`api_models.py`), so `openapi.json` and `contracts/generated/ts` are regenerated with `scripts/gen_contracts.py`.
- **Supersedes:** none · **Superseded by:** none

## Context

The Phase 1 audits (3–4 Dec 2026) found that a paying customer is left alone after installing: the first screen is a table of hashes (W-03), Help holds only About (W-03), there is no way to bring their own telemetry except editing YAML in a folder the app never shows (W-04), there is no settings page, search, report export or update path, and the phone keeps its device token in webview storage (AND-16). Phase 3 of #685 asks for a first-run wizard, offline Help, an import of the customer's own telemetry, search, report export, keyboard shortcuts, a Settings page, desktop auto-update, Android release signing, the Phase 2 follow-ups, and a polish pass, with results frozen at `results-v1` and no paid services.

Constraints that shape the design:

- The desktop app grants web content no IPC (apps/veyltrace AGENTS.md rule 2): the console talks HTTP to the engine as in a browser. The shell's own pages press buttons by navigating to `http://shell-action.invalid/<name>`.
- [01 NFR-6](../01-vision-and-requirements.md): no data leaves the PC by default, no telemetry. An update check is a request to GitHub, so it needs the person's consent.
- No contract may change shape (root AGENTS.md Never 2); the import must reuse the converters and writers that the live receiver uses.
- The phone app's Kotlin plugins are the only native code the console may call (one capabilities file per phone platform).

## Decision drivers

- A first launch ends in a verdict the person understands, in minutes, without reading docs on another site.
- Nothing leaves the machine unless the person asked for it.
- No engine behaviour changes; the determinism gate and `bench tables --check` stay green.
- A stolen phone's storage dump does not hand over the device token without the Keystore.

## Decision

### 1. Desktop shell bridge (no IPC)

The main window gets an initialization script that sets `window.__VEYLTRACE_SHELL__ = {version, updates, autoCheck, dataDir, configDir, logsDir, lan}` (data only, rendered with `textContent`). The console asks the shell for an action by navigating to `http://shell-action.invalid/<name>`, which the main window's navigation handler runs and cancels, as the shell pages already do. Allowed names: `updates`, `lan-on-pair`, `open-data`, `open-config`, `open-logs`, `restart-engine`; anything else is cancelled and ignored. The console reads it through `console/src/shell.ts`; in a browser and the phone apps it is absent.

### 2. Desktop updates: Tauri updater, signed, off by default

- `tauri-plugin-updater` against `https://github.com/DuhItzAniket/Veyltrace/releases/latest/download/latest.json`. Archives are signed with a minisign key whose private half lives outside the repository (a folder of the lead's, e.g. `%USERPROFILE%\veyltrace-keys`, with a README naming each file). Signing is a manual release step (`pnpm bundle` with `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` in the environment) until a workflow is given those two secrets; today none uses them, so macOS builds from CI have updates off. The public key is in `apps/veyltrace/src-tauri/tauri.updater.conf.json`.
- **A build without the key cannot update itself:** `pnpm bundle` sets the non-secret switch `VEYLTRACE_UPDATER=1` only when `TAURI_SIGNING_PRIVATE_KEY` is set, and `build.rs` turns the updater on (`cfg(veyltrace_updates)`) from that switch. `build.rs` never names the key, because Cargo keeps the value of every variable a build script watches in plain text under `target/` (#685 review). Development and unsigned builds say "Updates are off in this build".
- **Consent:** the check at start is off by default. The Updates window (Help > Check for updates…, or Settings > Updates) has "Check now" and a switch "Check for updates when Veyltrace starts", stored in the shell's settings file. Installing asks first, verifies the signature, stops the engine and restarts the app. This is the one network call the shell makes that is not to its own engine, and apps/veyltrace AGENTS.md says so.

### 3. First-run wizard and Settings are console pages

`/welcome` opens once on a first start (`veyltrace.onboarded` in this device's storage; Skip and Finish both set it) and can be reopened from Settings and Help. Desktop and browser: choose a setup (PC only, PC plus phone, server with Docker) → health check (AI is optional and never a failure while it is off) → the setup's step (phone: pairing through the Devices page, which the desktop app opens with the network turned on; Docker: the `deploy/docker` commands and the Connection screen) → run a bundled sample case with AI off. Phone: what the app does → pair → optional alerts. `/settings` holds the theme, alerts, paired devices (rename and revoke), the setup guide, updates, privacy (what this device stores, the data folders) and About.

### 4. Offline Help is bundled TypeScript

Topics are typed data in the console bundle (no fetch, no Markdown parser, no HTML injection), searched in the page, with deep links `/help/<topic>`. Content comes from the repository's docs, written for a customer.

### 5. Import builds an ordinary case through the live seam

`POST /api/v1/imports` takes `{files: [{name, content}], incident_ns?, name?}` as JSON (the gateway has no multipart dependency) holding OTLP/JSON exports: the Collector `file` exporter's one request per line, or one request per file. Each request goes through Infralume's converter, the same seam as the live receiver, and the case is written by the snapshot writer (`write_tables`) as one more snapshot of the **`live` dataset** with the existing trigger kind `manual`, indexed in `index/live.json`. So the unchanged `otlp_live` adapter reads it, and `run_case`, replay and receipts work as for any live case. A dataset of its own (`imported`) was the other option: the dataset name pattern would allow it, but the frozen Infralume adapter would not accept it, so it stays a possible Observe-lane follow-up; no contract change and no CCR were needed.

- Errors name the file, the line and the reason ("line 3 is not JSON", "spans have no service.name"); all problems of all files are collected, and nothing is written while any file has one.
- The incident time follows core's alert rules (inside the data, more than the minimum window of data before it from `core.windows`); less than the full baseline is a warning, not a refusal. The same files give the same case id in any order.
- Limits are config keys (`imports.max_mb`, `imports.max_files`, `imports.max_problems_per_file`, `imports.max_requests`), and one import runs at a time (409 `import_busy`); the body limit applies inside the token guard (`auth.BodyLimit`), so no body is read without a valid token. Imports are audited (`import_requested`). `POST /api/v1/imports/{case_id}/diagnose` queues a run like "Diagnose now". See [06 §3.7](../06-gateway-and-console.md) and the guide [import-telemetry](../guide/import-telemetry.md).
- The conversion runs in the gateway process: a large import holds it for up to about a minute (*estimate* from a 1.6 MB import taking 2.8 s). Moving it to the worker process is a follow-up.

### 6. Search, report export, shortcuts

Search is one read-only route, `GET /api/v1/search?q=&limit=` (every word must match a field of a case or run; fixed order; `api.search_limit`), because doing it in the browser would need every dataset's pages and a verdict request per run. Report export writes the run's `card.md` with a header of artifact values (case, run, verdict, receipt hashes) as Markdown, and PDF through the webview's print dialog on a print-friendly report page; the phone apps share or copy the Markdown. Shortcuts: `?` lists them, `/` searches, `g` then a letter moves between pages; never while typing.

### 7. Device rename

`POST /api/v1/devices/{device_id}/rename {name}` (admin scope) and `python -m veyltrace_gateway devices rename`, rewriting the device's own file atomically, with an audit event `device_renamed`.

### 8. Phone token in the Android Keystore

The app's own Kotlin plugin (`VaultPlugin.kt`, `TokenVault.kt`; commands `load`, `save`, `clear`, and nothing else in `capabilities/android.json`) keeps the token encrypted with an AES-256-GCM key in `AndroidKeyStore`, with only the IV and ciphertext in the app's private preferences.

- The key needs no PIN or fingerprint, so the app opens its token at every start and background alerts keep working. The cost: code running as the app on an unlocked phone can still have the token decrypted (threat model §4.4.1).
- A key that is lost or invalidated (some phones do this when the lock screen changes) makes the vault forget the token and return none, so the app asks to pair again; a failed save never leaves an older token behind.
- The console keeps only the origin and pin in webview storage on Android. `main.tsx` waits for the vault before the first render, at most 3 s (a priori: a Keystore call takes milliseconds; the limit only keeps a broken vault from blocking the start). A token still in webview storage from v1.1 betas or v1.0 wins once, is moved into the vault and removed from webview storage.
- The Connection screen shows a saved token as "Token saved · Replace" instead of an input, so the token is no longer in the accessibility tree (AND-16).
- iOS keeps webview storage for now, and while phone alerts are on, the Rust watcher still keeps its own copy of the token in the app's private `watch.json` (see Consequences).

### 9. Android release signing

Gradle reads the upload keystore from environment variables or a git-ignored `keystore.properties`; without them the release build stays unsigned. Apple and Windows certificates are paid and out of scope; the configs name where they plug in.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Update check through IPC from the console | one UI | needs the desktop app's first IPC permission | keeps the no-IPC rule; the shell window is small |
| Automatic update check on by default | users get fixes sooner | a request to GitHub at every start without consent | NFR-6 |
| Help as Markdown files rendered at run time | easy to edit | a parser dependency or HTML injection | typed data is safe and testable |
| Import by copying files into the data folder | no new route | no validation, no case index, YAML edits | the customer gap W-04 is exactly this |
| Token in EncryptedSharedPreferences (androidx.security) | less code | the library is deprecated | the Keystore API directly is a few lines |

## Consequences

- **Positive:** a new customer is guided to a first verdict; their own telemetry becomes a case without YAML; Help works offline; the phone's token is no longer readable from a webview storage dump; desktop users can update with a verified signature, only when they choose.
- **Negative / costs:** one more plugin (`tauri-plugin-updater`) and one more Kotlin plugin to maintain in the generated Android project; release builds need two secrets; losing the updater key ends auto-updates for installed apps, and losing the upload key forces sideloaded users to reinstall (both keys have a backup warning in their README).
- **Follow-ups:** iOS Keychain storage for the token; the alert watcher's copy of the token in `watch.json` on Android (sealed by the same vault, which needs the Rust watcher to reach the Kotlin plugin); Apple and Windows code signing (lead); the customer-trial product findings (live calibration wording, NO_FAULT on thin data) are engine work for a later version.

## Dependencies

Checked on 5 Dec 2026. No new Python or npm package; the vault is plain Android Keystore and `javax.crypto` code with no new Gradle library.

| Name | Version | Scope | Licence | Maintainer | Latest release | Why |
|---|---|---|---|---|---|---|
| `tauri-plugin-updater` (features `rustls-tls`, `system-proxy`) | 2.14.1 (`~2.14`) | desktop | Apache-2.0 OR MIT | Tauri (`tauri-apps/plugins-workspace`) | 2.14.1, 2026-10-28 (3.0.0 alphas not used) | download, verify and install signed updates. Needs `tauri ^2.12` and Rust 1.90, so `rust-version` moves from 1.85 to 1.90 |
| `minisign-verify` (through the plugin) | 0.3.0 | desktop | MIT | Frank Denis (jedisct1) | 0.3.0, 2026-09-25 | checks the update's minisign signature |

New transitive crates through the plugin (all permissive, texts in `apps/veyltrace/THIRD_PARTY_RUST.txt`): `hyper-rustls`, `rustls-platform-verifier` (and `-android`), `rustls-native-certs`, `webpki-root-certs`, `openssl-probe`, `security-framework` (macOS), `schannel` and `windows-registry` (Windows), `system-configuration` (macOS), `jni`, `tar`, `filetime`, `xattr`, `simdutf8`, `simd_cesu8`, `osakit`, `objc2-osa-kit`, `core-foundation`. The full list is the `Cargo.lock` diff of this change.

## Confirmation

- Console tests for every page (wizard, Help, Settings, import, search, report, shortcuts), gateway tests for the import, search and rename routes, cargo tests for the bridge and updater gating, a Kotlin test of the vault round trip.
- The determinism gate and `veyltrace bench tables --check` stay green.
- Screenshots of every new screen, light and dark, desktop and phone width.

## Evidence

- Phase 1 audits of 3–4 Dec 2026 (W-03, W-04, W-08, W-12, W-13, W-15, W-18, AND-16), kept outside the repository with the #685 reports.
- [ADR connections-and-security](20261204-ak-connections-and-security.md) (follow-ups this closes), [threat model](../security/threat-model.md).
