# Threat model: the gateway, its devices and its connections

> Status: v1.1.0 design, checked against the gateway code of #685 Phase 2 on 2026-12-04 · Decision: [ADR 20261204-ak-connections-and-security](../adr/20261204-ak-connections-and-security.md) · Rules: [06 §3.6](../06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console) · Policy and reporting: [SECURITY.md](../../SECURITY.md) · Customer guide: [Connect phones and other devices](../guide/connect-devices.md)

This page lists what the gateway protects, from whom, and how. It names the code or config key that implements each mitigation. Where something is not protected, §6 says so.

Scope: the gateway (`packages/gateway`), the console it serves, the desktop app's engine, the phone app's connection to the gateway, and the Docker server setup. Out of scope: the engines' analysis (they import no network code), the lab, and the benchmark.

Veyltrace serves **one person on several devices**. Every paired device can read every run. There are no accounts, roles or tenants ([02 §11](../02-architecture.md#11-out-of-scope-for-v10-do-not-build)). Only two scopes exist: `device` and `admin` (may pair and revoke).

## 1. Assets

| Asset | Where it lives | Why it matters |
|---|---|---|
| Run data: verdicts, cards, evidence, receipts | `runs/` under the runs root | holds service names, error messages and telemetry of the person's systems |
| Live telemetry | the in-memory buffer (30 min) and `${VEYLTRACE_DATA}/live/<snapshot_id>/` | raw spans, metrics and logs; may hold internal URLs and identifiers |
| The right to start work | `POST /runs`, `/runs/{id}/replay`, `/live/diagnose`, `/live/snapshot` | runs cost CPU, memory and LLM time; a flood can make the machine unusable |
| Device tokens | on each device; the gateway keeps only `token_sha256` in `${VEYLTRACE_DATA}/gateway/devices/<device_id>.json` | a token is full read access plus the right to start work |
| Pairing codes | shown on a screen or in a QR code; stored as the SHA-256 of the code in `gateway/pairing/<sha256>.json` | a code buys one device token while it is valid |
| The TLS private key | `${VEYLTRACE_DATA}/gateway/tls/key.pem` (owner-only where the OS has mode bits) | with it, anyone can impersonate the gateway to pinned phones |
| The audit log | `${VEYLTRACE_DATA}/gateway/audit.log` and up to `security.audit_keep_files` (5) rotated files, `audit.1.log` … `audit.5.log`: at most 6 × `security.audit_max_mb` (60 MiB at the defaults) | the record of who paired, who was refused and who started analyses; it holds client addresses and device names |
| The device list | `gateway/devices/`, `gateway/last_seen.json` | which devices may connect |

## 2. Attackers

| # | Attacker | Can | Cannot (assumed) |
|---|---|---|---|
| A1 | Another device on the LAN or tailnet | reach any port the gateway opens on a non-loopback address; send any request | reach loopback-only listeners |
| A2 | Another local user, process or container on the gateway machine, including containers on Docker Desktop (which forwards `host.docker.internal` to the host's loopback) | connect to `127.0.0.1` ports; send any `Host` header | read files of the person's own account (another OS user); a process of the same OS user can |
| A3 | Another app on the phone | connect to `127.0.0.1` ports on the phone | read the Veyltrace app's private storage (no root) |
| A4 | A thief with the phone | use the unlocked app; with root or a debugger, read its storage | — |
| A5 | A malicious web page in a browser on any of the person's machines | make the browser send requests, including no-cors POSTs; DNS rebinding | read cross-origin answers without CORS; add custom headers without a preflight |
| A6 | Someone who photographs or sees the QR code or the typed code | read the code, URL and fingerprint; try to claim the code first | — |
| A7 | A network man in the middle (rogue Wi-Fi, ARP spoofing, a hostile router) | read and change unencrypted traffic; present any certificate | produce a certificate with the pinned SHA-256 |
| A8 | Someone who controls the gateway host (root or the gateway's OS user) | everything on that host | — |

## 3. Trust boundaries

```text
 Phone (Android / iOS)                             Gateway machine (desktop host, or Docker server)
 +------------------------------------+            +----------------------------------------------------+
 | Webview: the bundled console       |            |  python -m veyltrace_gateway (one process)         |
 |   token in localStorage            |            |                                                    |
 |        | http + per-launch key     |            |  LAN listener  0.0.0.0:<lan port>   HTTPS only     |
 |        v  (B1)                     |   (B2)     |    token always required  <-------------------+    |
 | Rust forwarder 127.0.0.1:<random>  |== TLS ====>|                                               |    |
 |   accepts only the pinned SHA-256  |  pinned    |  loopback listener 127.0.0.1:<port>  plain HTTP |    |
 +------------------------------------+            |    Host allowlist; token only with             |    |
                                                   |    auth_required, forwarded name, public_url<+ |    |
 Other LAN / tailnet device (A1, A7) ---- (B2) --->|                                             | |    |
                                                   |  Desktop app window (same machine) ---(B3)--+ |    |
 Browser with a hostile page (A5) ------ (B4) ---->|  Local users, processes, containers (A2) -(B3)-+    |
                                                   |                                                    |
                                                   |  OTLP receiver 127.0.0.1:4319, no auth (B3 only)   |
                                                   |  ${VEYLTRACE_DATA}/gateway/: devices/, pairing/,   |
                                                   |    tls/key.pem, audit.log        (B5: file system) |
                                                   +----------------------------------------------------+
```

- **B1, inside the phone.** Webview to forwarder. Other apps on the phone (A3) can reach the forwarder's port.
- **B2, the network.** Everything off the gateway machine. Always TLS. Pinned for the phone app.
- **B3, loopback.** This machine only. Plain HTTP. Open by default to every local process (A2).
- **B4, the browser.** A page from any site can make the browser talk to B2 or B3.
- **B5, the file system.** The data root. The CLI (`pair`, `devices`, `audit`) and the gateway share it, and nothing else.

## 4. Threats and mitigations

Each row names the code or config that implements the mitigation. Paths are under `packages/gateway/src/veyltrace_gateway/` unless shown otherwise.

### 4.1 Another device on the LAN or tailnet (A1)

| Threat | Mitigation | Where |
|---|---|---|
| Reads runs or starts work without pairing | Every `/api` request on the LAN listener needs a device token, always. A gateway that needs a token starts even with no device, and then refuses everything except `GET /api/v1/health` and `POST /api/v1/pairing/claim`. `/openapi.json` is guarded too | `auth.TokenGuard`; `guard.Security.token_required`; `app.add_guards` |
| Exhausts memory through the claim route, which needs no token | The claim bucket (`claim`, below) is taken before the body is read, and a body over `security.claim_body_max_bytes` (4096 bytes, a priori: a claim is two short strings) is refused with 413 (`payload_too_large`). Both run in ASGI middleware before routing, so FastAPI never reads or parses a bigger body | `auth.ClaimLimit` (added in `app.add_guards`); `security.claim_body_max_bytes` |
| Reaches a plain-HTTP listener | Plain HTTP binds loopback only. A non-loopback listener uses `api.tls_cert`/`api.tls_key`, or a generated self-signed certificate (`api.tls_auto: true`); with neither, start-up exits 4. A non-loopback bind needs `--allow-lan` | `listeners.plan_listeners`; `settings.check_bind`; `tls.ensure_certificate` |
| Guesses tokens | Tokens are `secrets.token_urlsafe(32)` (256 bits). The token is checked first: a valid token always passes, even while its address is locked out. Each request refused for its token costs one token of the `auth_failures` bucket (10 at once, 20 per minute per address); once that bucket is empty, a request without a valid token gets 429 instead of 401. Each refusal is audited as `auth_failed`, within the per-address audit budget (§6) | `devices.DeviceRegistry.add`; `auth.TokenGuard`; `security.rate_limits.auth_failures` |
| Guesses a pairing code | Codes are 10 Crockford base32 characters (50 bits), valid `security.pairing_ttl_s` (300 s), single use. Claims are limited per address (`claim`: 5 at once, 6 per minute). After `security.pairing_max_failures` (20) wrong codes, every pending code is cancelled. Wrong, expired and used codes get the same 401 `pairing_refused` | `pairing.PairingCodes`; `auth.ClaimLimit` (the per-address bucket); `pairing_routes.post_claim` (the code check) |
| Pairs or revokes devices with a stolen `device` token | Pairing and device routes need `admin`: an admin token, or the loopback listener while it needs no token. Otherwise 403 `admin_required` | `pairing_routes.require_admin`; `guard.Security.is_admin` |
| Floods the machine with runs | The `writes` bucket (20 at once, 60 per minute per address) on every state-changing request; one job worker; run, replay and live diagnose/snapshot requests are audited as `diagnose_requested` | `auth.TokenGuard`; `security.rate_limits.writes`; `jobs.workers: 1` |
| Sends telemetry to the OTLP receiver | The receiver binds loopback only; a non-loopback `live.otlp_host` exits 4, even with `--allow-lan` | `__main__.check_otlp_bind` |

### 4.2 Local users, processes and containers (A2)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the loopback API | **By design, none by default.** The loopback listener serves this machine's user without a token, exactly as in v1.0. Turn the token on with `api.auth_required: true`. It is on by itself when `api.allowed_hosts` holds a forwarded (non-loopback) name, or when `api.public_url` names a host that is not loopback **and there is no LAN listener** (no `api.lan_port`, a loopback `api.host`): a proxy in front of loopback (`tailscale serve`, nginx's default `proxy_pass`, which sends `Host: 127.0.0.1`) would otherwise pass every remote client as the local admin. With a LAN listener, `public_url` names that listener (a tailnet address, a NAT rule), which always needs the token, and the loopback listener stays the desktop window, open and admin, as in setup b | `settings.loopback_auth` |
| A container on Docker Desktop reaches loopback | Its requests carry `Host: host.docker.internal`, which the Host allowlist refuses (400 `invalid_host`). This stops casual use only: a client can send an allowed `Host`. With `api.auth_required: true` the API needs a token | `auth.HostAllowlist`; `api.allowed_hosts` |
| Pairs itself through the loopback API | Possible while loopback needs no token, since the local user is `admin` there. It gains nothing it did not already have on loopback. Every code and claim is audited | `pairing_routes.post_pairing`; `audit` |
| Reads the data root | Device and code files and `key.pem` are written owner-only where the OS has mode bits; on Windows the default data root is under the user's profile (a `VEYLTRACE_DATA` outside the profile gets that folder's permissions, which may let other users read `key.pem`). Tokens and codes are stored only as SHA-256 | `devices._write_private`; `pairing.PairingCodes.create`; `tls._write` |
| Feeds false telemetry | **None.** The OTLP receiver has no authentication; it binds loopback only | §6 |

### 4.3 Other apps on the phone (A3)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the in-app forwarder on `127.0.0.1` to reach the gateway | The forwarder refuses a request without its random 32-byte key, made at each launch and handed to the webview through an initialization script | `apps/veyltrace/src-tauri/src/link/mod.rs` (the key is made and checked there); `src/mobile.rs` injects the initialization script (ADR, "Phone app: pinning forwarder") |
| Reads the token | The token sits in the app's webview storage (and, while alerts are on, in the app's `watch.json`), which the OS sandbox keeps from other apps. Android cloud backups are off (`allowBackup="false"`), so it is not copied to a cloud backup | the phone app; §6 for the limits, item 15 |
| Reads the QR code | The app scans in-app; the code never passes through the camera app or the clipboard. Camera permission is asked only when scanning. On Android the frames are decoded on the phone by zxing-cpp (open source, no network code); no Google library sees them. Every Android permission the app holds is listed in §4.4.1 | Android: `gen/android/.../ScannerPlugin.kt`, `capabilities/android.json`; iOS: `tauri-plugin-barcode-scanner`, `capabilities/ios.json` |

### 4.4 A thief with the phone (A4)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the stolen token | Revoke the phone: the console's Devices page (`POST /api/v1/devices/{device_id}/revoke`), or `python -m veyltrace_gateway devices revoke <device_id>` on the gateway machine. The revoke works on the token's very next request, from either path, even in a running gateway: the registry re-reads `devices/` when its modification time changes. A revoked device's open event streams (`/live/events` and `/runs/{run_id}/events`) end too. On the phone, the 401 that follows stops the watcher: its alerts stop, the foreground service and its "Watching" notification go away, and `watch.json` is saved as off without its token; the phone must pair again. A revoke whose file cannot be deleted (for example a Windows sharing violation) fails with 500 and keeps the device, so the person sees it and retries; it never looks revoked while its file remains | `devices.DeviceRegistry.revoke`; `pair._devices`; the phone: `apps/veyltrace/src-tauri/src/link/watch.rs` (401), `src/mobile.rs` (`MobileControl::refused`) |
| Reads alerts on the locked phone | Android alert and verdict notifications are posted by the app's own plugin on channel `veyltrace-alerts`, marked private, with a public version titled only "Veyltrace alert", with no body: no service names, no verdict. Android shows the public version on a secure lock screen set to hide sensitive content; a phone set to show all notification content still shows the full text (*not verified* on a phone). If that plugin call fails, the app falls back to `tauri-plugin-notification`'s `builder().show()`, which sets no public version, so the "Veyltrace alert" lock-screen text does not apply to that notification. iOS uses `tauri-plugin-notification` | `apps/veyltrace/src-tauri/gen/android/app/src/main/java/dev/veyltrace/console/WatchPlugin.kt` (`notify`: channel `veyltrace-alerts`, `VISIBILITY_PRIVATE`), called from `src/mobile.rs` (`AppNotifier`) |
| Uses it before the person notices | **Limited.** "Last seen" in Devices and `auth_failed`/`diagnose_requested` lines in the audit log show use. Nothing expires a token by itself | §6 |
| Pairs more devices | A `device` token cannot pair or revoke (403 `admin_required`) | `pairing_routes.require_admin` |

#### 4.4.1 What the phone app may do on Android (A3, A4)

A permission bounds what the app, or anyone who takes it over, can do on the phone. The list is the merged manifest of the APK, not only the app's own file: `aapt dump permissions` on the arm64 debug APK built from this branch on 4 Dec 2026, traced to its source with the manifest merger report (`gen/android/app/build/outputs/logs/manifest-merger-arm64-debug-report.txt`). "Install time" means a normal or signature permission that Android grants without asking; "runtime" means Android shows a prompt. Paths are under `apps/veyltrace/src-tauri/` unless shown otherwise.

| Permission | Declared by | Granted | Why | Used by the app |
|---|---|---|---|---|
| `INTERNET` | the app's `AndroidManifest.xml` | install time | the pinning forwarder's HTTPS to the paired gateway; the webview reaches only the forwarder on `127.0.0.1` | yes. The v1.0.1 APK (release asset) declared `INTERNET`, `ACCESS_NETWORK_STATE` and the AndroidX receiver permission below |
| `FOREGROUND_SERVICE` | the app's manifest | install time | `WatchService`, which keeps the alert stream open with the screen off | only after the person turns on "Keep watching with the screen off" |
| `FOREGROUND_SERVICE_SPECIAL_USE` | the app's manifest | install time (Android 14+ needs a type permission per foreground service; the subtype text is in the `<service>` element) | `WatchService` has type `specialUse`: no other type fits a connection to the person's own server | as above |
| `CAMERA` | the app's manifest, for its own scanner plugin (`ScannerPlugin.kt`) | runtime: asked by the Connection view (`requestPermissions("veyltrace-scanner")`, `console/src/scanner.ts`) when the person taps Scan, never at start; `scan` refuses without it | the in-app QR scanner. Refusing leaves typing the URL and code. The manifest declares `android.hardware.camera.any` and `android.hardware.camera` with `required="false"` (the `CAMERA` permission would otherwise imply the camera as required), so phones without a camera can install | yes, while scanning |
| `RECEIVE_BOOT_COMPLETED` | `tauri-plugin-notification` 2.8.1 (`android/src/main/AndroidManifest.xml`) | install time | the plugin's `LocalNotificationRestoreReceiver` re-arms scheduled notifications after a reboot | **no**: the app only shows notifications at once, and the watcher does not start at boot. On Android they are posted by `WatchPlugin.kt` (`notify`); the plugin's `builder().show()` is only the fallback when that call fails (`mobile.rs`, `AppNotifier`). The plugin is still used to ask `POST_NOTIFICATIONS`, and on iOS |
| `WAKE_LOCK` | `tauri-plugin-notification` 2.8.1 | install time | declared by the plugin for its timed notifications | **no**: the app schedules none |
| `POST_NOTIFICATIONS` | `tauri-plugin-notification` 2.8.1 | runtime on Android 13+ (the permission does not exist below 13, where notifications are allowed by default): asked by `mobile.rs` (`permission(ask = true)`) when the person turns alerts on | the `alert_fired` and run-done notifications, and the silent "watching" notification of the foreground service | yes, once alerts are on |
| `dev.veyltrace.console.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` | `androidx.core:core` 1.13.1 (merged); the app both defines it (`protectionLevel="signature"`) and uses it | install time, and only to apps signed with the app's own key | lets `ContextCompat.registerReceiver(..., RECEIVER_NOT_EXPORTED)` keep receivers registered at run time private on Android below 13 | by AndroidX internals; no user-facing effect |
| ~~`VIBRATE`~~, ~~`ACCESS_NETWORK_STATE`~~ | were `tauri-plugin-barcode-scanner` and Google's `com.google.android.datatransport` (through ML Kit) | — | the plugin's unused `vibrate` command; ML Kit's log uploader | **gone**: neither library is in the Android build any more (see the note on the scanner below) |

Notes:

- The app's own manifest adds `INTERNET`, the two foreground-service permissions and `CAMERA`. The notification plugin and AndroidX add the rest when Gradle merges the manifests. A permission's absence from `gen/android/app/src/main/AndroidManifest.xml` therefore says nothing; check the APK.
- `RECEIVE_BOOT_COMPLETED` and `WAKE_LOCK` are unused and could be removed with `tools:node="remove"` in the app's manifest. Not done in #685: a candidate for Phase 3, with a check that the plugins still work without them.
- **No Google code in the APK (lead decision, #685).** docs/01 NFR-6 and the README promise no telemetry by default, so the APK must send nothing to Google at launch, while idle or during a scan. A first fix (ML Kit's bundled model, its log uploader removed from the manifest) was not enough: ML Kit still reported through Google Play services during scans (manager review of c9dc12ce). So the Android scanner no longer uses ML Kit or the barcode plugin at all. It is the app's own plugin, `veyltrace-scanner` (`gen/android/app/src/main/java/dev/veyltrace/console/ScannerPlugin.kt`): CameraX (Apache-2.0) shows the preview behind the transparent webview and passes frames to zxing-cpp (Apache-2.0, `io.github.zxing-cpp:android` 3.0.0), which decodes them in the app's own process with no network code; the console draws the viewfinder, Cancel and Back on top. `tauri-plugin-barcode-scanner` is built only for iOS (`Cargo.toml`), where it uses Apple's AVFoundation. Checked on 4 Dec 2026 on the release APK built from this branch: `dexdump` over every `classes*.dex` lists no class under `com.google.android.gms`, `com.google.mlkit`, `com.google.android.datatransport` or `com.google.firebase`; `aapt dump xmltree` of the manifest has no `com.google.android.gms` metadata and no Play services or Firebase component; the native libraries are zxing-cpp's and CameraX's. An instrumented test (`gen/android/app/src/androidTest/.../ScannerDecodeTest.kt`) draws a real `veyltrace_pair:2` payload as a QR code and decodes it with zxing-cpp on the phone, upright and rotated (2 of 2 passed on the moto g35); the console's scan flow is tested with the plugin mocked (`console/src/scanner.test.ts`, `views/Pairing.test.tsx`). See §6, item 14.

### 4.5 A malicious web page (A5)

| Threat | Mitigation | Where |
|---|---|---|
| A cross-site POST starts runs on the open loopback gateway | The cross-site guard refuses (403 `cross_origin`) a state-changing request whose `Origin` is neither this origin nor an allowed CORS origin, or that has `Sec-Fetch-Site: cross-site` without an allowed `Origin`. A browser request must also be non-simple: carry `Authorization`, a JSON `Content-Type` or `X-Veyltrace-Client`. A form or a no-cors `fetch` can send none of these without a CORS preflight, which the gateway grants to no other site. Refusals are audited as `cross_site_refused` | `auth.OriginGuard`; `app._ListenerOrigins` |
| DNS rebinding against loopback | The Host-header allowlist on the loopback listener (default `127.0.0.1`, `localhost`, `[::1]`) | `auth.HostAllowlist` |
| DNS rebinding against the LAN listener | It speaks HTTPS with a certificate for this machine's names and addresses, so a browser refuses the rebound name's certificate. Every API route needs a token, which the page does not have | `tls`; `auth.TokenGuard` |
| Reads answers cross-origin | CORS allows only `api.cors_origins`, and the phone app's origins (`api.app_origins`) only on a listener that requires the token, since every Tauri 2 app shares them | `app._ListenerCors`; `app.cors_allowed` |
| Rides a session | Tokens live in the `Authorization` header, never in cookies, so the browser never adds one by itself. Tokens never go in a URL | `auth.TokenGuard._presented` |

### 4.6 Someone who photographs the QR code (A6)

| Threat | Mitigation | Where |
|---|---|---|
| Learns a long-lived secret | The QR code holds `{code, fp, url, veyltrace_pair: 2}`, never a token. The fingerprint and URL are not secret | `pairing_routes.pair_payload` |
| Claims the code before the person does | The code works once and for 300 s. If someone else wins, the person's own claim fails with 401 `pairing_refused`, the stranger appears in Devices, and `pairing_claimed` is in the audit log with its address. Revoke it and pair again. The claimant also needs network reach to the gateway | `pairing.PairingCodes.claim`; `audit` |
| Replays a used or old code | Claiming deletes the code's file; when two claims race, exactly one `unlink` succeeds. Expired codes are swept | `pairing.PairingCodes._take`, `_sweep` |

### 4.7 A network man in the middle (A7)

| Threat | Mitigation | Where |
|---|---|---|
| Reads tokens or data | No plain HTTP off loopback: the gateway never binds it; `pair` refuses an `http://` URL that is not loopback; the phone's forwarder refuses plain `http://` to anything but loopback | `listeners`; `pair._pair`; the forwarder |
| Impersonates the gateway to the phone | The phone pins the SHA-256 of the certificate's DER bytes, which the QR code carried from the screen (out of band). The forwarder accepts exactly that certificate and still checks the handshake signature | `tls.fingerprint_of`; the forwarder |
| Impersonates the gateway during manual pairing | The phone fetches the certificate itself, shows its fingerprint in 16 groups of 4, and pins it only after the person confirms it matches the one on the computer (`pair` output, the desktop pairing window, the gateway's start-up line, or the Devices page) | `tls.format_fingerprint`; the phone app |
| Impersonates the gateway to a browser on another computer (setup c) | The browser shows a certificate warning. The person compares the fingerprint the browser shows with the one `pair` prints | §6 |
| Downgrades the Android webview to cleartext | Android's network security config allows cleartext only to `127.0.0.1` and `localhost` (the forwarder; both name this phone); the base config forbids it. The webview never speaks TLS to the gateway | `gen/android/app/src/main/res/xml/network_security_config.xml` |

### 4.8 A compromised gateway host (A8)

| Threat | Mitigation | Where |
|---|---|---|
| Reads everything | **None.** Whoever controls the host has the runs, the telemetry and the TLS key. This is outside what Veyltrace can protect | — |
| Learns device tokens from disk | Only SHA-256 hashes of 256-bit tokens are stored; they cannot be reversed. A token is never logged or printed; the device gets it once, in the claim answer, with `Cache-Control: no-store` | `devices`; `pairing_routes` |
| Hides what happened | The audit log is hash-chained: each line holds `prev`, the SHA-256 of the previous line, and `python -m veyltrace_gateway audit verify` finds a line that was edited, or removed between two kept lines. It chains every file present, oldest first: a deleted middle rotated file breaks the chain, and deleting every rotated file is caught because the first line of `audit.log` then does not hold the genesis `prev`. It cannot show the oldest rotated files deleted (a run from the highest number down), lines cut from the end of `audit.log`, or a deleted current `audit.log`; someone who rewrites the chain from the edit onward is not detected either | `audit.AuditLog`, `audit.verify`; §6, item 6 |

## 5. What is logged, and what never is

- The audit log records: `pairing_code_created`, `pairing_claimed`, `pairing_refused`, `pairing_cancelled`, `device_revoked`, `auth_failed`, `rate_limited`, `cross_site_refused`, `diagnose_requested` and `tls_certificate_created`.
- Fields: `t` (UTC, seconds), `event`, `client` (peer address, or `cli`), `listener`, `device_id`, `device_name`, `route`, `outcome`, `reason`, `scope`, `count`, and `prev`. `AuditLog.write` refuses any other field.
- Never: a token, a pairing code, a request body or a header value.
- It lives under `gateway/`, never under `runs/`, so no receipt, replay or benchmark reads it.
- Refusals anyone can provoke without a token (`auth_failed`, `pairing_refused`, `cross_site_refused`, and the `rate_limited` lines that follow them) go through a per-address budget, `security.rate_limits.audit_refusals` (30 lines per minute per address). Text values are cut to 200 characters.
- Files: `audit.log`, rotated at `security.audit_max_mb` (10 MiB), plus up to `security.audit_keep_files` (5) older files, `audit.1.log` … `audit.5.log`; the oldest is deleted at the next rotation.
- A write that fails (disk full, or a lock not granted in time, §6 item 16) is dropped without a log line; the request still proceeds.

## 6. Remaining risks

Stated plainly. Each is accepted for v1.1.0 unless a follow-up is named.

1. **The phone keeps its token in webview `localStorage`.** A thief with a rooted or debuggable phone can read it. Mitigation today: revoke the phone. Follow-up: Android Keystore storage (audit AND-16, Phase 3).
2. **Rate-limit buckets are per peer address.** Behind `tailscale serve`, a reverse proxy, or a port mapping that rewrites the source (possible with Docker Desktop), every client has the same address and shares one bucket. One noisy client can then make the others wait for pairing, but not for requests with a valid token, which always pass. `X-Forwarded-For` is not trusted (uvicorn runs with `proxy_headers=False`), because any client can send it.
3. **Buckets live in memory.** A restart empties them, and the pairing failure counter (wrong codes within one code lifetime, 5 minutes) is per process too.
4. **Pairing can be disrupted.** Someone on the network who sends 20 wrong codes within 5 minutes cancels every pending code. One address is enough: its claim bucket allows 5 at once and then 6 a minute, so 5 at once and 15 more take about 2.5 minutes, well inside the code's 5-minute lifetime (*estimate*, computed from `config/gateway.yaml`: `security.rate_limits.claim`, `pairing_max_failures` and `pairing_ttl_s`; not measured). Four addresses can do it at once. That costs a new code, not a compromise; the person sees `pairing_cancelled` in the audit log.
5. **The v1.0 token keeps working.** A `gateway/token.sha256` from v1.0 is listed as a device (device scope: it cannot pair or revoke) named "Token paired before v1.1" until someone revokes it. It is a single token shared by every device paired under v1.0. Revoke it once every device has paired again.
6. **The audit chain is tamper-evident, not tamper-proof.** It is not signed, and nothing outside the files records how long the chain is. `audit verify` chains every file present, oldest first, and shows an edited line or a line removed between two kept lines. A deleted middle rotated file (say `audit.2.log` with `.1` and `.3` kept) breaks the chain. Deleting every rotated file is caught too: the first line of `audit.log` then does not hold the genesis `prev` (64 zeros). It cannot show the oldest rotated files deleted (a run from the highest number down, say `audit.5.log` and `audit.4.log`), lines cut from the end of `audit.log` (an attacker's own `pairing_claimed`, say), or a deleted current `audit.log` (the next line chains onto `audit.1.log`, or starts a new chain when there is none). Someone who can write the files can also rewrite the chain from the edit onward. Rotation keeps `audit.log` plus `security.audit_keep_files` (5) older files; lines older than that are gone by design.
7. **Rotating the self-signed certificate means pairing again.** Deleting `gateway/tls/cert.pem` and `key.pem` makes a new pair at the next start, with a new fingerprint. Every phone then refuses the gateway until it pairs again. That is the rotation procedure. There is no revocation of a leaked key other than this.
8. **A configured certificate is pinned too.** With `api.tls_cert`/`api.tls_key` on the LAN listener, the QR code carries that certificate's fingerprint. Renewing it (for example every 90 days with a public CA) changes the fingerprint, and phones must pair again.
9. **Loopback is open to local processes by design.** Every process and user on the gateway machine, and every container on Docker Desktop, can use the loopback API without a token unless `api.auth_required: true`. A container can send an allowed `Host` header.
10. **iOS gets no background alerts.** Without a push service, the iOS app gets alerts only while it is open. Android needs the opt-in "Keep watching with the screen off" foreground service, and some vendors' battery savers still close the app unless it is set to "Battery: Unrestricted" (seen on a Moto g35 on 4 Dec 2026: closed about 90 s after the screen went off). A missed alert is an availability risk, not a confidentiality one: the gateway's own alert watcher and verdicts do not depend on the phone.
11. **The OTLP receiver has no authentication.** It binds loopback only, so any local process or Docker Desktop container can send it telemetry, fill the buffer and fire the alert watcher. Forward remote telemetry through a Collector on this machine.
12. **No token expires by itself.** A device stays paired until it is revoked.
13. **Every token reads everything.** There is no per-device data scope. This follows from one person, several devices ([02 §11](../02-architecture.md#11-out-of-scope-for-v10-do-not-build)).
14. **The Android QR scanner is code this project maintains.** zxing-cpp and CameraX are open source (Apache-2.0) and send nothing, but the scanner plugin (`ScannerPlugin.kt`) lives in the generated Android project, so regenerating that project drops it unless the hand edits in the app README are redone, and a dependency update could bring Google code back in. Check the APK on every Android dependency update: `dexdump` for `com.google.android.gms`, `com.google.mlkit`, `com.google.android.datatransport` and `com.google.firebase` classes, and `aapt` for Play services metadata (§4.4.1). The camera frames, which show the pairing code, are decoded only in the app's own process. The decoder is checked on a generated image; a scan of a code on a screen is checked at the #685 camera step (*not verified* until then).
15. **A phone move can copy the token.** `allowBackup="false"` stops Android's cloud backup, but for an app targeting Android 12 or later it does not stop a device-to-device transfer (the migration cable or wizard); that needs `dataExtractionRules`, which the app does not set yet. A token copied that way works on the new phone as the old device (*not verified* on a real transfer). Mitigation today: revoke the old phone and pair the new one. Follow-up: exclude every domain from device transfer.
16. **On Windows an audit line can be lost under lock contention.** Every append takes a file lock shared with the CLI. On Windows the lock gives up after about 10 s (`msvcrt.locking` tries 10 times, once a second), and the line is dropped without any log. The #685 review's stress test (6 processes × 300 writes on Windows 11) lost 4 to 6 lines with the chain intact; that is the review's figure, not our own measurement. While it waits, the write blocks the gateway's event loop, so other requests stall too. On Linux and macOS the lock waits without a limit.
17. **The audit budget is per address.** `security.rate_limits.audit_refusals` limits each address to 30 refusal lines a minute, but every new address gets its own budget. An attacker with many addresses can still write thousands of lines a minute and rotate the `pairing_claimed` and `device_revoked` lines out of the kept files. At the defaults that takes about 40 minutes (*estimate*, computed, not measured): `audit.log` plus 5 rotated files of 10 MiB hold 60 MiB, and about 250 addresses (a /24 LAN) × 30 lines a minute ≈ 7,500 lines a minute × about 200 bytes a line ≈ 1.5 MB a minute. The address count and line size are the #685 review's figures. Export the audit log after a pairing or revoke you want to keep. Follow-up: a global refusal budget, or security events in a file that refusals do not rotate.
18. **A proxy pointed at the loopback port while the HTTPS LAN listener is on makes every client of the proxy the local admin.** With `api.lan_port` set, `api.public_url` is taken to name the LAN listener, so it does not turn the token on for the loopback listener, which stays the open admin desktop window (`settings.loopback_auth`). A reverse proxy or forwarder aimed at the loopback port instead (nginx's default `proxy_pass http://127.0.0.1:<port>` sends `Host: 127.0.0.1`, which passes the Host allowlist) gives everyone who reaches it admin with no token: they can pair an admin device and keep its token. The gateway cannot see where a proxy points, and it gives no warning. The setup even looks half-working: in a browser through the proxy the console's pages and reads load, while its changes are refused as cross-origin (the browser's `Origin` is the proxy's name, the `Host` is loopback) and pairing a phone through it fails (fingerprint mismatch). Clients that send no `Origin`, such as `curl` or a script, get full admin. Mitigation today: never point a proxy or forwarder at the loopback port while the LAN listener is on; point it at the HTTPS port, or add the proxy's name to `api.allowed_hosts`, which turns the token on for the loopback listener ([06 §3.6](../06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console), [connect devices §5.1](../guide/connect-devices.md#51-way-1-the-https-port-on-the-tailscale-address-works-with-the-desktop-app)). Follow-up: a start-up warning when `public_url` names a host that is not loopback on a port other than `api.lan_port` and `api.allowed_hosts` holds no forwarded name.
19. **One address's refusal lines share one audit budget.** `security.rate_limits.audit_refusals` (30 at once, 30 a minute) covers every refusal line an address can cause without a token: `cross_site_refused`, `auth_failed`, `pairing_refused` and the `rate_limited` lockout lines. Cross-site refusals cost the sender nothing and have no rate limit of their own, so one address can send 30 of them each minute and use up its budget; its wrong pairing codes and lockouts that follow are then refused as usual but not written, and nothing in the log says lines were dropped. The log shows only cross-site refusals from that address, not that it was guessing codes. `pairing_cancelled` (after `security.pairing_max_failures` wrong codes) is written outside the budget, so a guessing run long enough to cancel the codes still shows. Follow-up: a "lines suppressed" summary line when a budget empties, or a separate budget for lockout lines.

## 7. How this is checked

- Gateway tests (`packages/gateway/tests/test_devices_pairing.py`, `test_security.py`): a revoked token is refused on its next request (API and CLI revoke); an expired, reused or wrong code is refused; the claim and auth-failure buckets trip; a cross-site or simple-form POST is refused; plain HTTP on a non-loopback bind cannot start; the audit log holds no token or code and its chain verifies.
- Rust tests (`apps/veyltrace/src-tauri`, built with the phone app): the forwarder refuses a certificate with another fingerprint, accepts the pinned one, refuses a request without its key, and refuses plain HTTP to a non-loopback target.
- Real checks, to be recorded in the #685 PR: setup b with a phone on the LAN, setup c with Docker.
