# Phones pair with a one-time code, get their own token, and pin the gateway's self-signed certificate

- **Status:** Accepted (lead decision of 3 Dec 2026 in #685, Phase 2; the design below was delegated)
- **Date:** 2026-12-04
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead
- **Consulted:** Explain (the gateway, console and `config/gateway.yaml` are theirs; a cross-lane change)
- **Issue / CCR:** #685 (v1.1.0, Phase 2). No CCR: no run artifact or contract shape changes. The gateway API gains routes and envelopes (`api_models.py`), so `openapi.json` and `contracts/generated/ts` are regenerated with `scripts/gen_contracts.py`.
- **Supersedes:** the "one token per install" and "self-signed pinning is not supported" rules of [06 §3.6](../06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console) · **Superseded by:** none

## Context

v1.0 has one bearer token per install. `python -m veyltrace_gateway pair` mints it, rotates it on every pairing (so pairing a second phone un-pairs the first), and prints it in a QR code. The phone app cannot scan that code (audit AND-01): the customer copies JSON out of the camera app. Off loopback the gateway speaks plain HTTP unless the operator brings a certificate, and 06 §3.6 says self-signed certificates cannot be pinned because "the webviews give no reliable way to pin them". There is no list of paired devices, no revoke short of rotating everything, no rate limit, no audit trail, and the phone never tells anyone that the alert watcher fired (AND-15). Phase 2 of #685 asks for all of this, with no paid services, and with the benchmark frozen at `results-v1`.

Facts that constrain the design:

- The gateway is a single process per install (06 §2). Runs execute in a worker process, which never sees a request.
- The CLI (`pair`) and a running gateway are different processes and share only the data root.
- Android's network security config can neither scope cleartext by IP range nor trust a certificate learned at run time, and a WebView's `onReceivedSslError` is not a documented hook for `fetch()` sub-resources. iOS has the same problem in WKWebView. So pinning cannot live in the webview.
- The console reads both event streams with `fetch` and a streamed body (06 §3.6), so every gateway request already goes through one function (`console/src/api.ts`).
- `cryptography` is already in `uv.lock` (through `mcp`); the desktop runtime already ships it.

## Decision drivers

- A stolen or lost phone can be cut off without touching any other device.
- No secret ever sits in a QR code for longer than a few minutes, in a URL, in a log or in a run artefact.
- Plain HTTP only on loopback. Off loopback: TLS, without a paid certificate.
- The desktop app's default (mode a) must not get harder to use.
- No engine behaviour changes; determinism gate and `bench tables --check` stay green.

## Considered options

1. **Keep the per-install token, add TLS docs.** Cheapest; fails revoke, pairing and pinning.
2. **Per-device tokens issued by a one-time pairing code, pinning done in Rust inside the phone app.** The webview talks to an in-app loopback forwarder; the forwarder speaks TLS to the gateway and accepts only the certificate whose SHA-256 the QR code carried.
3. **Per-device tokens, pinning in the webview** (`onReceivedSslError` on Android, an auth-challenge delegate on iOS). Fewer moving parts, but undocumented for sub-resources and different on each OS.
4. **Mutual TLS with a client certificate per device.** Strong, but needs a keystore UI on every phone and a CA in the gateway.

## Decision

We choose **option 2**.

### Three setups

| Mode | Who | Listeners | TLS | Token |
|---|---|---|---|---|
| a. Desktop only (default) | the desktop app or a checkout | `127.0.0.1:<port>`, plain HTTP | none | off (on with `api.auth_required`) |
| b. Desktop host, phone monitor | Engine > Listen on the local network, or `--allow-lan --lan-port 8443` | loopback as in (a), plus `0.0.0.0:<lan port>` | self-signed, generated on first use, pinned | required on the LAN listener |
| c. Server (Docker) | `deploy/docker/` | `0.0.0.0:8443` only | self-signed in the data volume, pinned; or a real certificate | required |

Tailscale fits b and c without changes: the phone uses the tailnet address of the LAN listener (the certificate is still pinned), or `tailscale serve` terminates TLS with a ts.net certificate and the gateway stays on loopback (then `fp` is absent and the phone checks the public CA chain).

### Listeners and plain HTTP

- **Plain HTTP binds loopback only.** A non-loopback listener without a certificate is no longer a warning: the gateway generates one (`api.tls_auto: true`, the default) or exits 4 (`tls_auto: false`).
- `--lan-port P` (with `--allow-lan`) adds a second, HTTPS listener on `api.lan_host` (`0.0.0.0`) in the same process, so the desktop's own webview keeps plain `http://127.0.0.1` (no certificate warning) while phones use HTTPS. One app object serves both; a tiny ASGI wrapper tags each request with its listener, and the guards decide per listener.
- `--host 0.0.0.0 --allow-lan` (v1.0 style, used by Docker) makes the main listener the LAN listener: TLS and token required.

### Certificate (`veyltrace_gateway.tls`)

- EC P-256 key and a self-signed X.509 certificate made with `cryptography`, valid 5 years (a priori; pinning ignores expiry), SANs for `localhost`, `127.0.0.1`, the host name and the LAN address. Written to `${VEYLTRACE_DATA}/gateway/tls/{cert.pem,key.pem}`, key owner-only, never in the repo or `runs/`.
- The **fingerprint** is the SHA-256 of the certificate's DER bytes, 64 lower-case hex digits in the QR code, shown to people as 16 groups of 4.
- Replacing the files changes the fingerprint; every device must pair again. That is the rotation procedure.
- A certificate set with `api.tls_cert` on a LAN listener is pinned the same way, so renewing it (for example every 90 days) means pairing again. For a publicly trusted certificate that renews, keep the gateway on loopback behind `tailscale serve` or a proxy and set `api.public_url`: then there is no LAN listener, no `fp`, and the phone checks the CA chain.
- `api.public_url` with a LAN listener must reach *that* listener (a Docker port mapping, a NAT rule), because the QR code pins the LAN listener's certificate.
- **`api.public_url` turns the token on for loopback when there is no LAN listener.** When `api.public_url` names a host that is not loopback and there is no LAN listener (no `api.lan_port`, a loopback `api.host`), the loopback listener needs the token too, as it does for a forwarded name in `api.allowed_hosts` (`settings.loopback_auth`). The gateway advertises that URL to other machines, so a proxy in front of loopback may carry their requests; nginx's default `proxy_pass http://127.0.0.1:<port>` even sends `Host: 127.0.0.1`, which passes the Host allowlist. Without this rule every client of such a proxy would be the local admin (#685 review, 4 Dec 2026). With a LAN listener, `public_url` names that listener (a tailnet address, a NAT rule), which always needs the token, so the loopback listener stays the desktop window, open and admin, as in setup b.

### Devices and tokens (`veyltrace_gateway.devices`)

- One file per device, `${VEYLTRACE_DATA}/gateway/devices/<device_id>.json`: `{device_id (16 hex), name, scope (device | admin), token_sha256, created_at}`. Token: `secrets.token_urlsafe(32)`; only its SHA-256 is stored. Revoking deletes the file. One file per device means the CLI and the gateway never rewrite each other's data.
- The gateway keeps the registry in memory and reloads it when the directory's mtime changes, checked on every authenticated request (one `stat`). Revoking through the API deletes the file first and only then drops the entry from memory; a file that cannot be deleted fails the revoke (500) and keeps the device. So a revoke takes effect on the next request, from either the console or the CLI, and open event streams of the revoked device end.
- **Rename** (#685 Phase 3, ADR 20261205-ak-first-run-help-import-updates decision 8): an admin renames a device through `POST /api/v1/devices/{device_id}/rename` or `devices rename`; the file is rewritten atomically under `gateway/devices.lock` (which revoke also takes), and the change is audited as `device_renamed` with the old and new names.
- `last_seen_at` is in memory and flushed to `gateway/last_seen.json` (gateway-owned) when the device pairs, then at most every `security.last_seen_flush_s`, and at shutdown.
- **Migration.** A v1.0 `gateway/token.sha256` keeps working: it is loaded as a device (not admin: v1.0 QR codes carried the token itself, so photos of it may exist) named "Token paired before v1.1", listed in Devices and revocable (revoking deletes `token.sha256`). `create_app(token_sha256=...)` keeps its meaning for callers and tests.
- **Scopes.** `device` tokens may use every API route except device management and pairing. `admin` is a token paired with `pair --admin`, and any request on a loopback listener while auth is off there (the local user, as in v1.0, behind the Host allowlist and Origin guard).
- A gateway that needs auth may now start with no device: everything except `/health` and the claim route is refused until something pairs. v1.0 exited 4 there; now `pair` works against a running gateway.

### Pairing (`veyltrace_gateway.pairing`)

1. An admin asks for a code: `POST /api/v1/pairing` (console Devices view or the desktop app's pairing window), or `python -m veyltrace_gateway pair` (CLI; Docker: `docker exec`). Code: 10 Crockford base32 characters (50 bits), shown as `XXXXX-XXXXX`, valid `security.pairing_ttl_s` (300 s, a priori: time to pick up a phone), single use. Stored as one file per code, `gateway/pairing/<sha256>.json` with its expiry and scope; the claim deletes the file, so exactly one claimant can win.
2. The QR code holds `{"code","fp","url","veyltrace_pair":2}` (compact JSON, sorted keys; `fp` absent when the URL is plain loopback HTTP or uses a public CA). Never the token.
3. The phone claims: `POST /api/v1/pairing/claim {code, name}` (no token needed, rate limited) answers `{token, device}` with `Cache-Control: no-store`. A wrong, expired or reused code is 401 `pairing_refused`, the same answer for all three. After `security.pairing_max_failures` (20) wrong codes within one code lifetime all pending codes are cancelled (older failures stop counting).
4. **Manual fallback:** type the URL and the code. The phone then fetches the certificate itself and shows its fingerprint in groups for the person to compare with the one on the computer, and pins it only after they confirm.
5. v1 payloads (`{"token","url","veyltrace_pair":1}`) are still accepted by the console for gateways that have not been upgraded.

### Phone app: pinning forwarder (`apps/veyltrace/src-tauri/src/link/`)

- On Android and iOS the shell starts a forwarder on `127.0.0.1:<random port>` with a random 32-byte key, and passes `{port, key}` to the console through an initialization script (no IPC command). The console sends every gateway request there, with headers naming the target origin, the pinned fingerprint and the key.
- The forwarder refuses a request without the key, refuses plain `http://` to anything but loopback (adb reverse), and on `https://` uses rustls with a verifier that accepts exactly the pinned SHA-256 (the handshake signature is still checked), or the Mozilla CA roots when no pin is given. Responses stream, so the event streams work.
- Android: cleartext is allowed only to `127.0.0.1` and `localhost` (the forwarder); the base config forbids it. The webview never speaks TLS to the gateway.
- QR scanning is in-app, and the camera permission is asked only when scanning. On **Android** the scanner is the app's own small plugin, `veyltrace-scanner` (`gen/android/.../ScannerPlugin.kt`): CameraX shows the preview behind the transparent webview and hands frames to **zxing-cpp**, which decodes them on the phone. The APK has no Google Play services, ML Kit or Firebase code; it does have Google-maintained open-source libraries (AndroidX, CameraX, Material Components, Apache-2.0). Each scan takes a token (`ScanGate.kt`), so a scan cancelled or replaced before CameraX is ready never binds the camera (#685 review of db7b1d6c). On **iOS** it is `tauri-plugin-barcode-scanner` (Apple's AVFoundation). These are the first IPC permissions the app grants, one capabilities file per phone platform: `capabilities/android.json` (the app's scanner: `scan`, `cancel`, `check/request permissions`) and `capabilities/ios.json` (the same four of the barcode plugin). The desktop app still grants none.
- **Lead decision (4 Dec 2026): no Google Play services, ML Kit or Firebase code on Android.** Google ML Kit, which the barcode plugin uses on Android, reported usage telemetry through Google Play services even with its bundled model and its log uploader removed (manager review of c9dc12ce), which breaks docs/01 NFR-6 (no telemetry by default). Options were a bundled ML Kit with the uploader removed (tried in c9dc12ce, not enough), a ZXing decoder, or manual code entry only. Chosen: zxing-cpp on CameraX. Why: it is Apache-2.0 and open source, decodes on the phone with no network code, keeps the camera flow and the console's overlay (Cancel, Back) unchanged, and was done within the 2 h time-box. Java ZXing (`com.google.zxing:core`) was not chosen for the app because it is in maintenance mode, while zxing-cpp is active and ships an Android wrapper with a CameraX `ImageProxy` reader; Java ZXing is used only in a test, to draw the QR code that the decoder test reads.
- **Android permissions.** The APK now holds eight: `INTERNET`, the two foreground-service permissions and `CAMERA` from the app's own manifest, `RECEIVE_BOOT_COMPLETED`, `WAKE_LOCK` and `POST_NOTIFICATIONS` from the notification plugin, and AndroidX's signature-only `DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`. `VIBRATE` and `ACCESS_NETWORK_STATE` left with the barcode plugin and ML Kit. Only `CAMERA` and `POST_NOTIFICATIONS` prompt, each when the feature is first used; two are declared by the notification plugin but unused by the app. Who declares each, when it is granted and why: [threat model §4.4.1](../security/threat-model.md#441-what-the-phone-app-may-do-on-android-a3-a4).
- **Android privacy entries (#685 review of db7b1d6c).** The console runs in Android System WebView, which is part of the phone. The app's manifest sets `android.webkit.WebView.MetricsOptOut` to `true` (no WebView usage or crash metrics for this app, even when the phone's usage-and-diagnostics setting is on) and `android.webkit.WebView.EnableSafeBrowsing` to `false`: the webview loads only the app's own files and the paired gateway through the forwarder, so Safe Browsing protects nothing and would send URL hashes to Google. It also removes AndroidX's `EmojiCompatInitializer` (`tools:node="remove"` in the `androidx.startup.InitializationProvider` entry; `xmlns:tools` is back on `<manifest>`), which on Android 7 to 10 asked the Google Play services font provider for an emoji font at every launch; the emoji2 classes stay in the dex through appcompat. `aapt2` shows all three in the debug and release APKs (5 Dec 2026). System components (WebView updates, Play services, Android itself) follow the phone's own settings, which the app does not control ([threat model §6](../security/threat-model.md#6-remaining-risks), item 20).

### Rate limits and CSRF (`veyltrace_gateway.guard`)

- Token buckets per client IP, in memory: pairing claims, failed authentications and state-changing requests, each with a config key under `security.rate_limits`. A tripped bucket answers 429 `rate_limited` with `Retry-After`. The claim route needs no token, so its bucket is taken before the body is read, and a body over `security.claim_body_max_bytes` (4096 bytes, a priori: a claim is two short strings) gets 413 `payload_too_large`. Both happen in ASGI middleware before routing (`auth.ClaimLimit`), so FastAPI never parses a bigger body. Behind `tailscale serve` or a proxy every client is 127.0.0.1 and shares a bucket; we do not trust `X-Forwarded-For`.
- CSRF: the v1.0 Origin guard stays, and a state-changing request must also be non-simple (it carries `Authorization`, a JSON `Content-Type`, or `X-Veyltrace-Client`). A cross-site form or no-cors `fetch` can produce none of these without a CORS preflight, which the gateway does not grant to other sites. Tokens live in headers, never cookies, so an authenticated request cannot be forged cross-site anyway.

### Audit log (`veyltrace_gateway.audit`)

`${VEYLTRACE_DATA}/gateway/audit.log`: JSON lines, opened for append only, rotated at `security.audit_max_mb` to `audit.1.log`, the older files shifting up to `audit.5.log`: `security.audit_keep_files` (5) rotated files plus `audit.log` are kept, the oldest is deleted. Events: `pairing_code_created`, `pairing_claimed`, `pairing_refused`, `pairing_cancelled`, `device_revoked`, `auth_failed`, `rate_limited` (once per lockout), `cross_site_refused`, `diagnose_requested` (POST runs, live diagnose, live snapshot, replay), `tls_certificate_created`. Fields: time (UTC), event, client address, listener, device id and name, route, outcome. Never a token, code, fingerprint-less secret or request body. Each line carries `prev`, the SHA-256 of the previous line, so an edited line, or one removed between two kept lines, shows (`python -m veyltrace_gateway audit verify`). `verify` chains every file present, oldest first: a deleted middle rotated file breaks the chain, and deleting every rotated file shows because the first line of `audit.log` then lacks the genesis `prev`. The oldest rotated files deleted (a run from the highest number down), lines cut from the end of `audit.log` and a deleted current `audit.log` do not show: nothing outside the files records the chain's length ([threat model §6](../security/threat-model.md#6-remaining-risks), item 6). Refusal lines anyone can provoke (including their `rate_limited` lines) go through a per-address budget, `security.rate_limits.audit_refusals`. It lives under `gateway/`, never under `runs/`, so no receipt or replay reads it.

### Phone alerts (`apps/veyltrace/src-tauri/src/link/watch.rs`)

- No push service. The app itself holds `GET /api/v1/live/events` through the forwarder and posts a local notification for `alert_fired`, and another when a live run is done (verdict word and leading service). On Android the app's own plugin posts them (`WatchPlugin.kt`, `notify`, called from `mobile.rs` `AppNotifier`): channel `veyltrace-alerts`, `VISIBILITY_PRIVATE`, with a lock-screen public version titled only "Veyltrace alert", because `tauri-plugin-notification` 2.8.1 cannot set one. If that call fails, the app falls back to the plugin's `builder().show()`, which has no public version. `tauri-plugin-notification` still asks for the notification permission (Android 13+, when alerts are turned on) and shows the notifications on iOS.
- **While the app is open or recently used**, the watcher runs in the app's process. Android freezes cached apps within minutes, so for alerts with the screen off the person turns on **Keep watching with the screen off**: an Android foreground service (type `specialUse`) with a permanent, silent notification keeps the process, and so the stream, alive. iOS has no equivalent without a push service: alerts arrive only while the app is open.
- Battery: one idle HTTPS connection; the gateway sends a comment line every `live.events_keepalive_s` (25 s, a priori: under common NAT idle timeouts) so dead connections are noticed. On a Moto g35 the app used about 0.16 mAh in 8 minutes of screen-off watching with two alerts (*estimate*, Android `batterystats`, 4 Dec 2026). Vendor battery savers can still close the app (Motorola did after about 90 s) unless it is set to Battery: Unrestricted; the guide says so.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| 1. Keep one token | no new code | no revoke, no pinning, scan still copy-paste | fails Phase 2 outright |
| 3. Pin in the webview | no forwarder | undocumented for `fetch` sub-resources on Android; a different mechanism on iOS; cannot be unit tested | the forwarder is testable with `cargo test` and identical on both phones |
| 4. Client certificates (mTLS) | no bearer secret on the wire | per-device key import UI, a CA to run, browsers prompt | too heavy for one person's devices |
| Push via FCM, ntfy or UnifiedPush | alerts with the app killed | FCM needs a Google project and keys in the build; ntfy/UnifiedPush need another server or app | "no paid push service", and one more thing for the customer to run |
| Pairing state in one JSON file | simpler reads | the CLI and the gateway would rewrite each other's file | one file per code and per device needs no lock |

## Consequences

- **Positive:** each device has its own revocable token; nothing secret is long-lived in a QR code; off-loopback traffic is always TLS and pinned; brute force and cross-site requests are bounded; security events leave a tamper-evident trail; phones are told when an alert fires.
- **Negative / costs:**
  - v1.0 setups that ran `--allow-lan` over plain HTTP now get HTTPS with a generated certificate: the phone must pair again (the old token keeps working, the URL changes to `https://`).
  - The phone app gains a notification plugin, its own scanner plugin on Android (the barcode plugin on iOS), a forwarder (hyper, rustls) and one capabilities file per phone platform; the APK grows (*estimate* a few MB, mostly zxing-cpp's native library and CameraX). Every new dependency is listed under [Dependencies](#dependencies).
  - The Android scanner is now code we maintain (`ScannerPlugin.kt` and `ScanGate.kt`) in the generated Android project, with the manifest's privacy entries, so regenerating that project needs the hand edits listed in the app README. Checked: a dex class listing of the APK has no `com.google.android.gms`, `com.google.mlkit`, `com.google.android.datatransport` or `com.google.firebase` class and `aapt` shows no Play services metadata; an instrumented test decodes a real `veyltrace_pair:2` QR code through zxing-cpp on the phone, and another (`ScanGateTest`, 6 of 6) checks that a cancelled scan never binds the camera ([threat model §4.4.1](../security/threat-model.md#441-what-the-phone-app-may-do-on-android-a3-a4)).
  - The APK ships third-party libraries (zxing-cpp, CameraX with libyuv, AndroidX, Material Components, Kotlin) without their licence texts yet ([NOTICE](../../NOTICE) §4).
  - Rate-limit buckets are per process and lost on restart.
  - A browser on another machine (mode c) shows a certificate warning; the person compares the fingerprint the browser shows with the one `pair` prints.
- **Follow-ups:** keep the device token in the Android Keystore instead of webview storage (audit AND-16, Phase 3; done in Phase 3 for the console's token on Android, ADR 20261205-ak-first-run-help-import-updates, decision 2; iOS and the watcher's `watch.json` remain); ship the Android libraries' and the Rust crates' licence texts in the APK (for example `assets/THIRD_PARTY_NOTICES.txt`); iOS background alerts would need APNs (out of scope); per-device rate limits if multi-user ever happens (02 §11 still excludes it).

## Dependencies

Every dependency this change adds, checked on 4 Dec 2026. `tokio`, `hyper`, `hyper-util`, `http-body-util` and `bytes` were already locked through `tauri`: they are new as direct dependencies only. Versions are the locked ones (`uv.lock`, `apps/veyltrace/src-tauri/Cargo.lock`, `console/pnpm-lock.yaml`, and for Android the app's `gen/android/app/build.gradle.kts`). Licences come from the package metadata: `cargo metadata --format-version 1`, the wheel's `METADATA` in the uv cache, `npm view`, and the Maven POMs in the Gradle cache. Latest release and maintainer come from the crates.io API, `npm view <pkg> time`, the PyPI JSON API and Google's Maven repository. Scope: *phone* = only the Android and iOS builds; *all targets* = compiled into every build of the app (so `cargo test` checks it on a desktop), but started only on phones; *dev* = tests only.

| Name | Version | Scope | Licence | Maintainer | Latest release | Why |
|---|---|---|---|---|---|---|
| **Python** | | | | | | |
| `cryptography` | 50.0.2 (`>=44`) | gateway, all setups | Apache-2.0 OR BSD-3-Clause | Python Cryptographic Authority (pyca) | 51.0.1, 2026-12-04 (50.0.2: 2026-09-30) | the self-signed certificate and its fingerprint (`tls.py`). Now a direct dependency of `veyltrace-gateway`; it was already locked through `mcp`, so no new package |
| **Rust** (`apps/veyltrace/src-tauri`) | | | | | | |
| `tokio` | 1.54.1 | all targets | MIT | tokio-rs | 1.54.1, 2026-10-21 | the forwarder's runtime and sockets |
| `hyper` | 1.13.0 | all targets | MIT | hyperium | 1.13.0, 2026-11-23 | the forwarder's HTTP/1 server (webview side) and client (gateway side) |
| `hyper-util` | 0.1.21 | all targets | MIT | hyperium | 0.1.21, 2026-09-24 | tokio I/O adapters for hyper |
| `http-body-util` | 0.1.5 | all targets | MIT | hyperium | 0.1.5, 2026-08-12 | streamed bodies, so the event streams pass through |
| `bytes` | 1.12.2 | all targets | MIT | tokio-rs | 1.12.2, 2026-11-17 | body buffers |
| `rustls` (`ring` provider, `tls12`) | 0.23.48 | all targets | Apache-2.0 OR ISC OR MIT | rustls project | 0.23.48, 2026-12-03 | TLS to the gateway with the pinning verifier |
| `tokio-rustls` | 0.26.6 | all targets | MIT OR Apache-2.0 | rustls project | 0.26.6, 2026-09-28 | rustls on tokio sockets |
| `webpki-roots` | 1.0.12 | all targets | CDLA-Permissive-2.0 (a data licence: the crate is Mozilla's CA list) | rustls project | 1.0.12, 2026-11-10 | the CA roots used when the QR code carries no `fp` |
| `ring` | 0.17.14 | all targets | Apache-2.0 AND ISC | Brian Smith; the rustls team has commit access | 0.17.14, 2025-03-11. Commits continue (latest 2026-11-07); the RustSec "unmaintained" advisory RUSTSEC-2025-0007 was withdrawn on 2025-02-22 | TLS crypto, SHA-256 and the random forwarder key, with no aws-lc build tools for Android |
| `rcgen` (`ring`, `pem`) | 0.14.10 | dev | MIT OR Apache-2.0 | rustls project | 0.14.10, 2026-08-28 | throw-away certificates in the forwarder tests |
| `tauri-plugin-barcode-scanner` | 2.5.3 (pinned `=`) | iOS only (`cfg(target_os = "ios")`) | Apache-2.0 OR MIT | Tauri (`tauri-apps/plugins-workspace`) | 2.5.3, 2026-10-14 | in-app QR scanning on iOS (AVFoundation). Not in the Android build, whose decoder was ML Kit |
| `tauri-plugin-notification` | 2.8.1 (pinned `=`) | phone | Apache-2.0 OR MIT | Tauri (`tauri-apps/plugins-workspace`) | 2.8.1, 2026-11-10 | local alert notifications |
| **npm** (`console/`) | | | | | | |
| `@tauri-apps/plugin-barcode-scanner` | 2.5.3 | console (the scan path runs only in the iOS app) | MIT OR Apache-2.0 | Tauri | 2.5.3, 2026-10-14 | the JavaScript side of the iOS scanner (`console/src/scanner.ts`) |
| `@tauri-apps/api` | 2.13.0 (pinned, direct) | console | Apache-2.0 OR MIT | Tauri | 2.13.0, 2026-11-28 | `invoke` and `requestPermissions` from `@tauri-apps/api/core` for the Android scanner plugin (it was already locked through the barcode plugin). One minor ahead of the Rust `tauri` 2.12.7 |
| **Android** (Gradle, the app's `build.gradle.kts`) | | | | | | |
| `io.github.zxing-cpp:android` | 3.0.2 | phone (Android) | Apache-2.0 | zxing-cpp project (GitHub `zxing-cpp/zxing-cpp`; active, regular releases) | 3.2.1, 2026-12-03 (3.0.2: 2026-02-17) | decodes the QR code on the phone (native `libzxingcpp_android.so` plus a small Kotlin reader for CameraX frames). 3.0.2 is a patch release of 3.0.0 with the same needs (`kotlin-stdlib` 2.2.21, `camera-core` 1.5.2). 3.1.x needs `kotlin-stdlib` 2.3.20 (the app's Kotlin is 2.2); 3.2.x also needs CameraX 1.6.2 |
| CameraX (`androidx.camera` core, camera2, lifecycle, view) | 1.5.2 | phone (Android) | Apache-2.0 (`camera-core` also lists a BSD licence for libyuv) | Google (AndroidX), open source | 1.7.0 (Google Maven file date 2026-11-18) | camera preview and frames for the scanner. 1.5.2 is the version zxing-cpp 3.0.2 asks for |
| `com.google.zxing:core` | 3.5.4 | Android instrumented test only (`androidTestImplementation`), never in the APK | Apache-2.0 | ZXing project (maintenance mode) | 3.5.4 | draws the QR code that `ScannerDecodeTest` decodes with zxing-cpp |

Notes:

- New transitive Rust crates compiled on every target: `rustls-webpki` 0.103.17 (ISC) and `rustls-pki-types` 1.16.0 (MIT OR Apache-2.0) for certificate parsing and chain checks; `untrusted` 0.9.0 (ISC), `subtle` 2.6.1 (BSD-3-Clause) and `zeroize` 1.9.2 (Apache-2.0 OR MIT) through `ring` and `rustls`; `getrandom` 0.2.17 (MIT OR Apache-2.0) through `ring`; `httpdate` 1.0.3 (MIT OR Apache-2.0) through `hyper`; and `tokio-macros` 2.7.2 (MIT, a proc-macro run at build time) through `tokio`. Phone-only crates come in through `tauri-plugin-notification`, among them `rand` 0.10.4 and `chacha20` 0.10.2 (both MIT OR Apache-2.0). `rcgen` (dev only) brings its own, among them `pem`, `yasna`, `x509-parser`, `der-parser`, `asn1-rs` and `nom`. Versions are the `Cargo.lock` ones and licences come from `cargo metadata --format-version 1 --locked`, checked on 4 Dec 2026. The full list is `git diff 2de0151e -- apps/veyltrace/src-tauri/Cargo.lock`. On Android zxing-cpp brings only `kotlin-stdlib` (2.2.21, already in the app) and `camera-core`.
- The Android libraries' versions are set by the app. zxing-cpp moved from 3.0.0 to 3.0.2 on 5 Dec 2026 (the #685 review found the drop-in patch; there is no 3.0.1 on Maven Central). Why not newer: 3.1.0 and 3.1.1 still need only CameraX 1.5.2 but `kotlin-stdlib` 2.3.20, so the app's Kotlin (Gradle plugin 2.2.10) would move to 2.3; 3.2.0 and 3.2.1 need `kotlin-stdlib` 2.4.20 and CameraX 1.6.2 (3.2.1's AAR also says `minCompileSdk` 37, which the app already meets). These needs come from each version's `.module` file on Maven Central. CameraX stays at 1.5.2, the version zxing-cpp 3.0.2 asks for; whether CameraX 1.6 or 1.7 alone would need a newer Kotlin is *not checked*. Moving to zxing-cpp 3.1 is a follow-up with the next Kotlin update, 3.2 with the CameraX update. With 3.0.2 the debug and release APKs build, the APK's `libzxingcpp_android.so` is byte-identical to the one in the 3.0.2 AAR, and `ScannerDecodeTest` passes 2 of 2 on the moto g35.
- Google Maven gives no release date; the dates above are the `Last-Modified` header of each POM on `dl.google.com` (*estimate* of the release date). The zxing-cpp dates are the same header on Maven Central (*estimate*).
- Licence compatibility: the Python, Rust and npm packages are under permissive OSI licences (MIT, Apache-2.0, ISC, BSD-3-Clause) or, for `webpki-roots`, the permissive CDLA-Permissive-2.0 data licence, whose text should travel with the phone app. All 92 entries of the release APK's Android dependency list (`app/build/outputs/sdk-dependencies/arm64Release/sdkDependencies.txt`, 5 Dec 2026) name Apache-2.0 in their POMs; `camera-core` also lists a BSD licence for libyuv, whose notice must travel with the binary. The APK carries none of these licence texts yet, nor the Rust crates' notices: follow-up ([NOTICE](../../NOTICE) §4). No Google terms of service apply to the APK any more, since ML Kit and Play services are gone.

## Confirmation

- Gateway tests: a revoked token is refused on its next request (API and CLI revoke); an expired, reused or wrong pairing code is refused; the claim and auth-failure buckets trip; a cross-site or simple-form POST is refused; plain HTTP on a non-loopback bind cannot start; the audit log holds no token or code and its chain verifies.
- Rust tests: the forwarder refuses a certificate whose fingerprint differs, accepts the pinned one, refuses a request without its key, and refuses plain HTTP to a non-loopback target.
- The determinism gate and `veyltrace bench tables --check` stay green.
- Real checks: mode b with the phone on the LAN, mode c with Docker, recorded in the PR.

## Evidence

- Phase 1 audits of 3–4 Dec 2026 (AND-01, AND-15, AND-16, W-07, W-17): kept outside the repository with the #685 reports.
- [06 §3.6](../06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console) (v1.0 rules this replaces), [SECURITY.md](../../SECURITY.md), [docs/security/threat-model.md](../security/threat-model.md).
- Android network security config: domain-scoped cleartext and static trust anchors only (Android developer documentation, "Network security configuration").
