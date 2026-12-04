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
| The audit log | `${VEYLTRACE_DATA}/gateway/audit.log` and `audit.1.log` | the record of who paired, who was refused and who started analyses |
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
                                                   |    api.auth_required or a forwarded name  <--+ |    |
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
| Reaches a plain-HTTP listener | Plain HTTP binds loopback only. A non-loopback listener uses `api.tls_cert`/`api.tls_key`, or a generated self-signed certificate (`api.tls_auto: true`); with neither, start-up exits 4. A non-loopback bind needs `--allow-lan` | `listeners.plan_listeners`; `settings.check_bind`; `tls.ensure_certificate` |
| Guesses tokens | Tokens are `secrets.token_urlsafe(32)` (256 bits). Each refused request costs one token of the `auth_failures` bucket (10 at once, 20 per minute per address); an empty bucket answers 429 before the token is checked. Each refusal is audited as `auth_failed` | `devices.DeviceRegistry.add`; `auth.TokenGuard`; `security.rate_limits.auth_failures` |
| Guesses a pairing code | Codes are 10 Crockford base32 characters (50 bits), valid `security.pairing_ttl_s` (300 s), single use. Claims are limited per address (`claim`: 5 at once, 6 per minute). After `security.pairing_max_failures` (20) wrong codes, every pending code is cancelled. Wrong, expired and used codes get the same 401 `pairing_refused` | `pairing.PairingCodes`; `pairing_routes.post_claim` |
| Pairs or revokes devices with a stolen `device` token | Pairing and device routes need `admin`: an admin token, or the loopback listener while it needs no token. Otherwise 403 `admin_required` | `pairing_routes.require_admin`; `guard.Security.is_admin` |
| Floods the machine with runs | The `writes` bucket (20 at once, 60 per minute per address) on every state-changing request; one job worker; run, replay and live diagnose/snapshot requests are audited as `diagnose_requested` | `auth.TokenGuard`; `security.rate_limits.writes`; `jobs.workers: 1` |
| Sends telemetry to the OTLP receiver | The receiver binds loopback only; a non-loopback `live.otlp_host` exits 4, even with `--allow-lan` | `__main__.check_otlp_bind` |

### 4.2 Local users, processes and containers (A2)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the loopback API | **By design, none by default.** The loopback listener serves this machine's user without a token, exactly as in v1.0. Turn the token on with `api.auth_required: true` | `settings.loopback_auth` |
| A container on Docker Desktop reaches loopback | Its requests carry `Host: host.docker.internal`, which the Host allowlist refuses (400 `invalid_host`). This stops casual use only: a client can send an allowed `Host`. With `api.auth_required: true` the API needs a token | `auth.HostAllowlist`; `api.allowed_hosts` |
| Pairs itself through the loopback API | Possible while loopback needs no token, since the local user is `admin` there. It gains nothing it did not already have on loopback. Every code and claim is audited | `pairing_routes.post_pairing`; `audit` |
| Reads the data root | Device and code files and `key.pem` are written owner-only where the OS has mode bits; on Windows the data root is under the user's profile. Tokens and codes are stored only as SHA-256 | `devices._write_private`; `pairing.PairingCodes.create`; `tls._write` |
| Feeds false telemetry | **None.** The OTLP receiver has no authentication; it binds loopback only | §6 |

### 4.3 Other apps on the phone (A3)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the in-app forwarder on `127.0.0.1` to reach the gateway | The forwarder refuses a request without its random 32-byte key, made at each launch and handed to the webview through an initialization script | `apps/veyltrace/src-tauri/src/mobile/` (ADR, "Phone app: pinning forwarder") |
| Reads the token | The token sits in the app's webview storage, which the OS sandbox keeps from other apps. Android backups are off, so it is not copied to a cloud backup | the phone app; §6 for the limit |
| Reads the QR code | The app scans in-app; the code never passes through the camera app or the clipboard. Camera permission is asked only when scanning. Every Android permission the app holds is listed in §4.4.1 | `tauri-plugin-barcode-scanner`, `capabilities/mobile.json` |

### 4.4 A thief with the phone (A4)

| Threat | Mitigation | Where |
|---|---|---|
| Uses the stolen token | Revoke the phone: the console's Devices page (`POST /api/v1/devices/{device_id}/revoke`), or `python -m veyltrace_gateway devices revoke <device_id>` on the gateway machine. The revoke works on the token's very next request, from either path, even in a running gateway: the registry re-reads `devices/` when its modification time changes | `devices.DeviceRegistry.revoke`; `pair._devices` |
| Uses it before the person notices | **Limited.** "Last seen" in Devices and `auth_failed`/`diagnose_requested` lines in the audit log show use. Nothing expires a token by itself | §6 |
| Pairs more devices | A `device` token cannot pair or revoke (403 `admin_required`) | `pairing_routes.require_admin` |

#### 4.4.1 What the phone app may do on Android (A3, A4)

A permission bounds what the app, or anyone who takes it over, can do on the phone. The list is the merged manifest of the APK, not only the app's own file: `aapt dump permissions` on the arm64 debug APK built from this branch on 4 Dec 2026, traced to its source with the manifest merger report (`gen/android/app/build/outputs/logs/manifest-merger-arm64-debug-report.txt`). "Install time" means a normal or signature permission that Android grants without asking; "runtime" means Android shows a prompt. Paths are under `apps/veyltrace/src-tauri/` unless shown otherwise.

| Permission | Declared by | Granted | Why | Used by the app |
|---|---|---|---|---|
| `INTERNET` | the app's `AndroidManifest.xml` | install time | the pinning forwarder's HTTPS to the paired gateway; the webview reaches only the forwarder on `127.0.0.1` | yes. The v1.0.1 APK (release asset) declared `INTERNET`, `ACCESS_NETWORK_STATE` and the AndroidX receiver permission below |
| `FOREGROUND_SERVICE` | the app's manifest | install time | `WatchService`, which keeps the alert stream open with the screen off | only after the person turns on "Keep watching with the screen off" |
| `FOREGROUND_SERVICE_SPECIAL_USE` | the app's manifest | install time (Android 14+ needs a type permission per foreground service; the subtype text is in the `<service>` element) | `WatchService` has type `specialUse`: no other type fits a connection to the person's own server | as above |
| `CAMERA` | `tauri-plugin-barcode-scanner` 2.5.3 (`android/src/main/AndroidManifest.xml`) | runtime: asked by the Connection view (`scanner.requestPermissions()`) when the person taps Scan, never at start | the in-app QR scanner. Refusing leaves typing the URL and code. The plugin declares `uses-feature camera.any` as required; the app's manifest overrides it with `tools:replace="android:required"` to `required="false"`, and also declares `android.hardware.camera` optional (the `CAMERA` permission would otherwise imply it as required), so phones without a camera can install (check the merged manifest of a build; the override needs `tools:replace`, a plain re-declaration loses to the plugin's) | yes, while scanning |
| `VIBRATE` | `tauri-plugin-barcode-scanner` 2.5.3 | install time | the plugin's `vibrate` command | **no**: `capabilities/mobile.json` does not grant `allow-vibrate`, so the console cannot call it |
| `RECEIVE_BOOT_COMPLETED` | `tauri-plugin-notification` 2.8.1 (`android/src/main/AndroidManifest.xml`) | install time | the plugin's `LocalNotificationRestoreReceiver` re-arms scheduled notifications after a reboot | **no**: the app only shows notifications at once (`mobile.rs`, `builder().show()`), and the watcher does not start at boot |
| `WAKE_LOCK` | `tauri-plugin-notification` 2.8.1 | install time | declared by the plugin for its timed notifications | **no**: the app schedules none |
| `POST_NOTIFICATIONS` | `tauri-plugin-notification` 2.8.1 | runtime on Android 13+ (the permission does not exist below 13, where notifications are allowed by default): asked by `mobile.rs` (`permission(ask = true)`) when the person turns alerts on | the `alert_fired` and run-done notifications, and the silent "watching" notification of the foreground service | yes, once alerts are on |
| `dev.veyltrace.console.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` | `androidx.core:core` 1.13.1 (merged); the app both defines it (`protectionLevel="signature"`) and uses it | install time, and only to apps signed with the app's own key | lets `ContextCompat.registerReceiver(..., RECEIVER_NOT_EXPORTED)` keep receivers registered at run time private on Android below 13 | by AndroidX internals; no user-facing effect |
| `ACCESS_NETWORK_STATE` | Google's `com.google.android.datatransport` (`transport-backend-cct` 2.3.3, `transport-runtime` 2.2.6), pulled in by ML Kit (`play-services-mlkit-barcode-scanning` 18.1.0) through the scanner plugin | install time | lets ML Kit's log uploader wait for a network | **not by Veyltrace code**. Still in the APK: the 4 Dec `aapt` dump lists it after the nine above |

Notes:

- The app's own manifest adds only `INTERNET` and the two foreground-service permissions. The plugins and AndroidX add the rest when Gradle merges the manifests. A permission's absence from `gen/android/app/src/main/AndroidManifest.xml` therefore says nothing; check the APK.
- `VIBRATE`, `RECEIVE_BOOT_COMPLETED` and `WAKE_LOCK` are unused and could be removed with `tools:node="remove"` in the app's manifest. Not done in #685: a candidate for Phase 3, with a check that the plugins still work without them.
- The scanner on Android is Google ML Kit's **unbundled** model (`play-services-mlkit-barcode-scanning`, delivered through Google Play services). No `com.google.mlkit.vision.DEPENDENCIES` meta-data is set, so Play services fetches the model the first time the app scans, unless another app already did. A phone without Google Play services, or offline at that moment, cannot scan and must type the code. On iOS the plugin uses Apple's AVFoundation, not ML Kit. See §6, item 14.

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
| Downgrades the Android webview to cleartext | Android's network security config allows cleartext only to `127.0.0.1` (the forwarder); the webview never speaks TLS to the gateway | the phone app |

### 4.8 A compromised gateway host (A8)

| Threat | Mitigation | Where |
|---|---|---|
| Reads everything | **None.** Whoever controls the host has the runs, the telemetry and the TLS key. This is outside what Veyltrace can protect | — |
| Learns device tokens from disk | Only SHA-256 hashes of 256-bit tokens are stored; they cannot be reversed. A token is never logged or printed; the device gets it once, in the claim answer, with `Cache-Control: no-store` | `devices`; `pairing_routes` |
| Hides what happened | The audit log is hash-chained: each line holds `prev`, the SHA-256 of the previous line, and `python -m veyltrace_gateway audit verify` finds an edited or removed line. Someone who rewrites the whole chain is not detected | `audit.AuditLog`, `audit.verify`; §6 |

## 5. What is logged, and what never is

- The audit log records: `pairing_code_created`, `pairing_claimed`, `pairing_refused`, `pairing_cancelled`, `device_revoked`, `auth_failed`, `rate_limited`, `cross_site_refused`, `diagnose_requested` and `tls_certificate_created`.
- Fields: `t` (UTC, seconds), `event`, `client` (peer address, or `cli`), `listener`, `device_id`, `device_name`, `route`, `outcome`, `reason`, `scope`, `count`, and `prev`. `AuditLog.write` refuses any other field.
- Never: a token, a pairing code, a request body or a header value.
- It lives under `gateway/`, never under `runs/`, so no receipt, replay or benchmark reads it.
- A write that fails (disk full) is dropped; the request still proceeds.

## 6. Remaining risks

Stated plainly. Each is accepted for v1.1.0 unless a follow-up is named.

1. **The phone keeps its token in webview `localStorage`.** A thief with a rooted or debuggable phone can read it. Mitigation today: revoke the phone. Follow-up: Android Keystore storage (audit AND-16, Phase 3).
2. **Rate-limit buckets are per peer address.** Behind `tailscale serve`, a reverse proxy, or a port mapping that rewrites the source (possible with Docker Desktop), every client has the same address and shares one bucket. One noisy client can then make the others wait for pairing, but not for requests with a valid token, which always pass. `X-Forwarded-For` is not trusted (uvicorn runs with `proxy_headers=False`), because any client can send it.
3. **Buckets live in memory.** A restart empties them, and the pairing failure counter (wrong codes within one code lifetime, 5 minutes) is per process too.
4. **Pairing can be disrupted.** Someone on the network who sends 20 wrong codes within 5 minutes (from at least four addresses, given the claim rate limit) cancels every pending code. That costs a new code, not a compromise; the person sees `pairing_cancelled` in the audit log.
5. **The v1.0 token keeps working.** A `gateway/token.sha256` from v1.0 is listed as a device (device scope: it cannot pair or revoke) named "Token paired before v1.1" until someone revokes it. It is a single token shared by every device paired under v1.0. Revoke it once every device has paired again.
6. **The audit chain is tamper-evident, not tamper-proof.** It is not signed. Someone who can write the file can rewrite the whole chain from the edit onward, or delete both files. Rotation keeps two files; older lines are gone by design.
7. **Rotating the self-signed certificate means pairing again.** Deleting `gateway/tls/cert.pem` and `key.pem` makes a new pair at the next start, with a new fingerprint. Every phone then refuses the gateway until it pairs again. That is the rotation procedure. There is no revocation of a leaked key other than this.
8. **A configured certificate is pinned too.** With `api.tls_cert`/`api.tls_key` on the LAN listener, the QR code carries that certificate's fingerprint. Renewing it (for example every 90 days with a public CA) changes the fingerprint, and phones must pair again.
9. **Loopback is open to local processes by design.** Every process and user on the gateway machine, and every container on Docker Desktop, can use the loopback API without a token unless `api.auth_required: true`. A container can send an allowed `Host` header.
10. **iOS gets no background alerts.** Without a push service, the iOS app gets alerts only while it is open. Android needs the opt-in "Keep watching with the screen off" foreground service, and some vendors' battery savers still close the app unless it is set to "Battery: Unrestricted" (seen on a Moto g35 on 4 Dec 2026: closed about 90 s after the screen went off). A missed alert is an availability risk, not a confidentiality one: the gateway's own alert watcher and verdicts do not depend on the phone.
11. **The OTLP receiver has no authentication.** It binds loopback only, so any local process or Docker Desktop container can send it telemetry, fill the buffer and fire the alert watcher. Forward remote telemetry through a Collector on this machine.
12. **No token expires by itself.** A device stays paired until it is revoked.
13. **Every token reads everything.** There is no per-device data scope. This follows from one person, several devices ([02 §11](../02-architecture.md#11-out-of-scope-for-v10-do-not-build)).
14. **The Android QR scanner talks to Google.** ML Kit is under Google's ML Kit Terms of Service, not an open-source licence. Google's ML Kit documentation says its APIs download models and send usage metrics to Google; that is why `ACCESS_NETWORK_STATE` and Google's `datatransport` uploader are in the APK (§4.4.1). ML Kit decodes the camera frames on the phone, and those frames show the QR code, so the pairing code passes through Google's library; the same documentation says images and results stay on the device. No token or run data ever reaches the scanner. Neither claim about Google's traffic was measured on the wire for #685 (*not verified*). Typing the URL and code avoids the scanner entirely.

## 7. How this is checked

- Gateway tests (`packages/gateway/tests/test_devices_pairing.py`, `test_security.py`): a revoked token is refused on its next request (API and CLI revoke); an expired, reused or wrong code is refused; the claim and auth-failure buckets trip; a cross-site or simple-form POST is refused; plain HTTP on a non-loopback bind cannot start; the audit log holds no token or code and its chain verifies.
- Rust tests (`apps/veyltrace/src-tauri`, built with the phone app): the forwarder refuses a certificate with another fingerprint, accepts the pinned one, refuses a request without its key, and refuses plain HTTP to a non-loopback target.
- Real checks, to be recorded in the #685 PR: setup b with a phone on the LAN, setup c with Docker.
