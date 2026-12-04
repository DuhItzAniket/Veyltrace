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
- [01 NFR-6](../01-vision-and-requirements.md): no data leaves the laptop by default, no telemetry. An update check is a request to GitHub, so it needs the person's consent.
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

- `tauri-plugin-updater` against `https://github.com/DuhItzAniket/Veyltrace/releases/latest/download/latest.json`. Archives are signed with a minisign key whose private half lives outside the repository (`C:/Users/Luikz/veyltrace-keys/`, README there; in CI, the secrets `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`). The public key is in `apps/veyltrace/src-tauri/tauri.updater.conf.json`.
- **A build without the key cannot update itself:** `build.rs` turns the updater on (`cfg(veyltrace_updates)`) only when `TAURI_SIGNING_PRIVATE_KEY` is set at build time. Development and unsigned builds say "Updates are off in this build".
- **Consent:** the check at start is off by default. The Updates window (Help > Check for updates…, or Settings > Updates) has "Check now" and a switch "Check for updates when Veyltrace starts", stored in the shell's settings file. Installing asks first, verifies the signature, stops the engine and restarts the app. This is the one network call the shell makes that is not to its own engine, and apps/veyltrace AGENTS.md says so.

### 3. First-run wizard and Settings are console pages

`/welcome` opens once on a first start (`veyltrace.onboarded` in this device's storage; Skip and Finish both set it) and can be reopened from Settings and Help. Desktop and browser: choose a setup (laptop only, laptop plus phone, server with Docker) → health check (AI is optional and never a failure while it is off) → the setup's step (phone: pairing through the Devices page, which the desktop app opens with the network turned on; Docker: the `deploy/docker` commands and the Connection screen) → run a bundled sample case with AI off. Phone: what the app does → pair → optional alerts. `/settings` holds the theme, alerts, paired devices (rename and revoke), the setup guide, updates, privacy (what this device stores, the data folders) and About.

### 4. Offline Help is bundled TypeScript

Topics are typed data in the console bundle (no fetch, no Markdown parser, no HTML injection), searched in the page, with deep links `/help/<topic>`. Content comes from the repository's docs, written for a customer.

### 5. Import builds an ordinary case through the live seam

The import route reads OTLP/JSON exports (the Collector `file` exporter's one request per line, or one request per file), passes each request to Infralume's converter, the same seam as the live receiver, and writes the case with the contract writers in the layout and index the live snapshots use, so `run_case`, replay and receipts work unchanged. Errors name the file, the line and the reason. The size limit is a config key. Details, and why no contract change is needed, are in the stream notes and [06 §3](../06-gateway-and-console.md).

### 6. Search, report export, shortcuts

Search covers cases and runs. Report export writes the run's `card.md` with a header of artifact values (case, run, verdict, receipt hashes) as Markdown, and PDF through the webview's print dialog on a print-friendly report page; the phone apps share or copy the Markdown. Shortcuts: `?` lists them, `/` searches, `g` then a letter moves between pages; never while typing.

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

## Confirmation

- Console tests for every page (wizard, Help, Settings, import, search, report, shortcuts), gateway tests for the import, search and rename routes, cargo tests for the bridge and updater gating, a Kotlin test of the vault round trip.
- The determinism gate and `veyltrace bench tables --check` stay green.
- Screenshots of every new screen, light and dark, desktop and phone width.

## Evidence

- Phase 1 audits of 3–4 Dec 2026 (W-03, W-04, W-08, W-12, W-13, W-15, W-18, AND-16), kept outside the repository with the #685 reports.
- [ADR connections-and-security](20261204-ak-connections-and-security.md) (follow-ups this closes), [threat model](../security/threat-model.md).
