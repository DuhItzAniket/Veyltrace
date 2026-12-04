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

### Devices and tokens (`veyltrace_gateway.devices`)

- One file per device, `${VEYLTRACE_DATA}/gateway/devices/<device_id>.json`: `{device_id (16 hex), name, scope (device | admin), token_sha256, created_at}`. Token: `secrets.token_urlsafe(32)`; only its SHA-256 is stored. Revoking deletes the file. One file per device means the CLI and the gateway never rewrite each other's data.
- The gateway keeps the registry in memory and reloads it when the directory's mtime changes, checked on every authenticated request (one `stat`). Revoking through the API also drops the entry from memory first. So a revoke takes effect on the next request, from either the console or the CLI.
- `last_seen_at` is in memory and flushed to `gateway/last_seen.json` (gateway-owned) at most every `security.last_seen_flush_s`.
- **Migration.** A v1.0 `gateway/token.sha256` keeps working: it is loaded as a device (not admin: v1.0 QR codes carried the token itself, so photos of it may exist) named "Token paired before v1.1", listed in Devices and revocable (revoking deletes `token.sha256`). `create_app(token_sha256=...)` keeps its meaning for callers and tests.
- **Scopes.** `device` tokens may use every API route except device management and pairing. `admin` is a token paired with `pair --admin`, and any request on a loopback listener while auth is off there (the local user, as in v1.0, behind the Host allowlist and Origin guard).
- A gateway that needs auth may now start with no device: everything except `/health` and the claim route is refused until something pairs. v1.0 exited 4 there; now `pair` works against a running gateway.

### Pairing (`veyltrace_gateway.pairing`)

1. An admin asks for a code: `POST /api/v1/pairing` (console Devices view or the desktop app's pairing window), or `python -m veyltrace_gateway pair` (CLI; Docker: `docker exec`). Code: 10 Crockford base32 characters (50 bits), shown as `XXXXX-XXXXX`, valid `security.pairing_ttl_s` (300 s, a priori: time to pick up a phone), single use. Stored as one file per code, `gateway/pairing/<sha256>.json` with its expiry and scope; the claim deletes the file, so exactly one claimant can win.
2. The QR code holds `{"code","fp","url","veyltrace_pair":2}` (compact JSON, sorted keys; `fp` absent when the URL is plain loopback HTTP or uses a public CA). Never the token.
3. The phone claims: `POST /api/v1/pairing/claim {code, name}` (no token needed, rate limited) answers `{token, device}` with `Cache-Control: no-store`. A wrong, expired or reused code is 401 `pairing_refused`, the same answer for all three. After `security.pairing_max_failures` (20) wrong codes within one code lifetime all pending codes are cancelled (older failures stop counting).
4. **Manual fallback:** type the URL and the code. The phone then fetches the certificate itself and shows its fingerprint in groups for the person to compare with the one on the computer, and pins it only after they confirm.
5. v1 payloads (`{"token","url","veyltrace_pair":1}`) are still accepted by the console for gateways that have not been upgraded.

### Phone app: pinning forwarder (`apps/veyltrace/src-tauri/src/mobile/`)

- On Android and iOS the shell starts a forwarder on `127.0.0.1:<random port>` with a random 32-byte key, and passes `{port, key}` to the console through an initialization script (no IPC command). The console sends every gateway request there, with headers naming the target origin, the pinned fingerprint and the key.
- The forwarder refuses a request without the key, refuses plain `http://` to anything but loopback (adb reverse), and on `https://` uses rustls with a verifier that accepts exactly the pinned SHA-256 (the handshake signature is still checked), or the Mozilla CA roots when no pin is given. Responses stream, so the event streams work.
- Android: cleartext is allowed only to `127.0.0.1` (the forwarder); the base config forbids it. The webview never speaks TLS to the gateway.
- QR scanning uses `tauri-plugin-barcode-scanner` (camera permission asked only when scanning). This is the first IPC permission the app grants: a capabilities file for **mobile only** (`capabilities/mobile.json`, `scan`, `cancel`, `check/request permissions`). The desktop app still grants none.

### Rate limits and CSRF (`veyltrace_gateway.guard`)

- Token buckets per client IP, in memory: pairing claims, failed authentications and state-changing requests, each with a config key under `security.rate_limits`. A tripped bucket answers 429 `rate_limited` with `Retry-After`. Behind `tailscale serve` or a proxy every client is 127.0.0.1 and shares a bucket; we do not trust `X-Forwarded-For`.
- CSRF: the v1.0 Origin guard stays, and a state-changing request must also be non-simple (it carries `Authorization`, a JSON `Content-Type`, or `X-Veyltrace-Client`). A cross-site form or no-cors `fetch` can produce none of these without a CORS preflight, which the gateway does not grant to other sites. Tokens live in headers, never cookies, so an authenticated request cannot be forged cross-site anyway.

### Audit log (`veyltrace_gateway.audit`)

`${VEYLTRACE_DATA}/gateway/audit.log`: JSON lines, opened for append only, rotated to `audit.1.log` at `security.audit_max_mb`. Events: `pairing_code_created`, `pairing_claimed`, `pairing_refused`, `pairing_cancelled`, `device_revoked`, `auth_failed`, `rate_limited` (once per lockout), `cross_site_refused`, `diagnose_requested` (POST runs, live diagnose, live snapshot, replay), `tls_certificate_created`. Fields: time (UTC), event, client address, listener, device id and name, route, outcome. Never a token, code, fingerprint-less secret or request body. Each line carries `prev`, the SHA-256 of the previous line, so a removed or edited line shows (`python -m veyltrace_gateway audit verify`). It lives under `gateway/`, never under `runs/`, so no receipt or replay reads it.

### Phone alerts (`apps/veyltrace/src-tauri/src/mobile/watch.rs`)

- No push service. The app itself holds `GET /api/v1/live/events` through the forwarder and posts a local notification for `alert_fired`, and another when a live run is done (verdict word and leading service). `tauri-plugin-notification` shows them; Android 13+ asks for the notification permission when alerts are turned on.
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
  - The phone app gains two plugins, a forwarder (hyper, rustls) and a mobile capabilities file; the APK grows (*estimate* a few MB).
  - Rate-limit buckets are per process and lost on restart.
  - A browser on another machine (mode c) shows a certificate warning; the person compares the fingerprint the browser shows with the one `pair` prints.
- **Follow-ups:** keep the device token in the Android Keystore instead of webview storage (audit AND-16, Phase 3); iOS background alerts would need APNs (out of scope); per-device rate limits if multi-user ever happens (02 §11 still excludes it).

## Confirmation

- Gateway tests: a revoked token is refused on its next request (API and CLI revoke); an expired, reused or wrong pairing code is refused; the claim and auth-failure buckets trip; a cross-site or simple-form POST is refused; plain HTTP on a non-loopback bind cannot start; the audit log holds no token or code and its chain verifies.
- Rust tests: the forwarder refuses a certificate whose fingerprint differs, accepts the pinned one, refuses a request without its key, and refuses plain HTTP to a non-loopback target.
- The determinism gate and `veyltrace bench tables --check` stay green.
- Real checks: mode b with the phone on the LAN, mode c with Docker, recorded in the PR.

## Evidence

- Phase 1 audits of 3–4 Dec 2026 (AND-01, AND-15, AND-16, W-07, W-17): kept outside the repository with the #685 reports.
- [06 §3.6](../06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console) (v1.0 rules this replaces), [SECURITY.md](../../SECURITY.md), [docs/security/threat-model.md](../security/threat-model.md).
- Android network security config: domain-scoped cleartext and static trust anchors only (Android developer documentation, "Network security configuration").
