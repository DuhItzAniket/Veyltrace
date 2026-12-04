# Security

Veyltrace is a local, single-user tool. The engine, the gateway and the console run on your own computer, and by default nothing listens beyond loopback (on Docker Desktop, containers on the same machine count as loopback: see [Loopback by default](#loopback-by-default)). This page says what protects the gateway when you open it to other devices, and how to report a vulnerability. The full rules are in [docs/06 §3.6](docs/06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console).

## Supported versions

| Version | Supported |
|---|---|
| 1.1.x (the latest release) | yes |
| 1.0.x | until 1.1.0 is released |
| anything older | no |

Fixes go into the next release. There are no backports.

## Devices and tokens

- **One token per device, for one user.** Each phone, browser or computer that connects from another device gets its own random token (`secrets.token_urlsafe(32)`) when it pairs. Revoking one device leaves every other device paired.
- **Pairing uses a one-time code, never the token.** `python -m veyltrace_gateway pair`, the desktop app's Engine > Pair a phone… or the console's Devices page shows a code such as `ABCDE-FGHJK` and a QR code. The code works once and for 5 minutes (`security.pairing_ttl_s`). The device sends it to `POST /api/v1/pairing/claim` and receives its token in the answer, once. The token is never shown on a screen, printed or put in a QR code.
- **What the QR code holds.** `{"code", "fp", "url", "veyltrace_pair": 2}`: the code, the SHA-256 fingerprint of the gateway's certificate, and the URL. Nothing in it stays useful after the code is used or expires.
- **Only hashes are stored.** The gateway keeps each token's SHA-256 in `${VEYLTRACE_DATA}/gateway/devices/<device_id>.json` and each pending code's SHA-256 in `gateway/pairing/`. Never in the repository or `runs/`.
- **Revoking and renaming.** The console's Devices page (and Settings > Devices) lists each device with its name and when it was last seen, with Rename and Revoke buttons. On the gateway machine, `python -m veyltrace_gateway devices` lists them, `devices revoke <device_id>` revokes one and `devices rename <device_id> <name>` renames one (a rename changes only the name and is audited as `device_renamed`). The token stops working on its next request, also in a gateway that is running.
- **Scopes.** A `device` token may use every API route except pairing and device management. An `admin` token (`pair --admin`) may also pair, rename and revoke. The local user on an open loopback listener is admin, as in v1.0.
- **Where the token goes.** Clients send it only in the `Authorization: Bearer` header. It never goes in a URL or a cookie, and the gateway never logs it. The Android app keeps it sealed with a key held by the Android Keystore, in the app's private storage, never in the webview's storage. The console in a browser, the desktop app and the iOS app keep it in that device's browser or webview storage (localStorage); an iOS Keychain store is a follow-up ([threat model §6](docs/security/threat-model.md#6-remaining-risks), item 1). While phone alerts are on, the phone app's alert watcher also keeps a copy of the token in the app's private `watch.json`, which is not sealed by the Keystore (a follow-up). The console shows a saved token only as "Token saved · Replace", never in a field.
- **What it is not.** There are no accounts, roles or tenants. Every token can read every run and start runs and replays.
- **Exempt routes.** `GET /api/v1/health`, `POST /api/v1/pairing/claim` (the code is the credential there) and the console's static files need no token. Everything else, `/openapi.json` included, needs the token while auth is on.
- **Tokens from v1.0.** A token paired with v1.0 keeps working. It is listed in Devices as "Token paired before v1.1", with device scope (it can no longer pair or revoke devices, because v1.0 QR codes carried it in plain sight). Revoke it once every device has paired again.

## When the token is required

| Listener | Token |
|---|---|
| Loopback (`127.0.0.1`, plain HTTP; the default, and the desktop app's own window) | optional; turn it on with `api.auth_required: true` |
| Loopback with a non-loopback name in `api.allowed_hosts` (`tailscale serve`, a reverse proxy on the same machine) | required |
| Loopback with an `api.public_url` whose host is not loopback and no LAN listener (the gateway tells other devices to use that URL, so a proxy or forwarder may carry their requests to loopback) | required |
| Loopback with an `api.public_url` that names the LAN listener (a tailnet address, a NAT rule) | optional, as in the first row: the desktop window stays open |
| The LAN listener (`--allow-lan --lan-port 8443`, or Engine > Listen on the local network) | always required |
| A non-loopback main listener (`--host 0.0.0.0 --allow-lan`, the Docker server) | always required |

A gateway that needs a token now starts even when no device is paired. Until one pairs, it refuses everything except `/api/v1/health` and the pairing claim. A non-loopback listener without `--allow-lan` is refused before any socket opens (exit 4).

## Loopback by default

- Both listeners, the API and the OTLP receiver, bind `127.0.0.1` by default. The desktop app binds the same way unless you turn on Engine > Listen on the local network.
- On loopback, a request whose `Host` header is not in `api.allowed_hosts` gets 400. This blocks DNS-rebinding attacks from web pages.
- CORS allows only the origins in `api.cors_origins` (the Vite dev server) and, while the token is on, the phone app's webview origins in `api.app_origins`. Every Tauri 2 app shares those origins, so a gateway without a token does not trust them.
- A POST (or any request other than GET, HEAD and OPTIONS) that a browser sends from another site gets 403. CORS alone would only hide the answer, so without this check any web page could start runs or replays on a loopback gateway that has no token.
- **The OTLP receiver has no authentication.** It binds loopback only: a non-loopback `live.otlp_host` is refused (exit 4), even with `--allow-lan`. Forward remote telemetry through an OpenTelemetry Collector on the same machine.
- **Loopback is not private to you on Docker Desktop.** Docker Desktop forwards `host.docker.internal` to the host's loopback, so every container on the machine can reach both listeners, and a client can send any allowed `Host` header. Set `api.auth_required: true` if containers you don't fully trust run there; the API then needs the token. The OTLP receiver cannot be protected that way.
- **The MCP server's streamable HTTP transport has no authentication.** It accepts only loopback host names; its default transport is stdio.

## Using the gateway from another device

Plain HTTP binds loopback only. Every listener that other devices can reach speaks HTTPS.

- **The gateway's own certificate (the default).** Without `api.tls_cert`, the gateway makes a self-signed certificate on first use (`api.tls_auto: true`) and keeps it in `${VEYLTRACE_DATA}/gateway/tls/`. The pairing QR code carries its SHA-256 fingerprint, and the phone app accepts exactly that certificate (pinning). With `api.tls_auto: false` and no certificate, a non-loopback listener exits 4.
- **Pinning happens in the phone app, not in the webview.** A small forwarder inside the app, on the phone's own `127.0.0.1` with a key made at each launch, speaks TLS to the gateway and checks the fingerprint. The webview never speaks TLS to the gateway.
- **Typing instead of scanning.** The phone shows the certificate's fingerprint in groups of 4. Compare it with the one on the computer before you confirm. If they differ, do not connect.
- **A new certificate means pairing again.** Deleting the files in `gateway/tls/` makes a new certificate at the next start, and every device must pair again. That is how you rotate it.
- **Tailscale.** Use the LAN listener on the computer's tailnet address (pinned as above), or keep the gateway on loopback behind `tailscale serve`, add that name to `api.allowed_hosts`, and set `api.public_url` to `https://<name>.ts.net`. Then Tailscale's public certificate is checked instead of a pin.
- **A browser on another computer** shows a certificate warning for the self-signed certificate. Compare the fingerprint the browser shows with the one `pair` prints.
- **Rate limits.** Pairing claims, failed token checks and state-changing requests are limited per client address (`security.rate_limits`). Over the limit the answer is 429 with `Retry-After`. A valid token always passes. Behind a proxy or `tailscale serve`, all clients share the proxy's address. A pairing claim body over `security.claim_body_max_bytes` (4096 bytes) gets 413.
- **Audit log.** Pairings, refusals, revokes, rate limits, cross-site refusals and analysis requests are written to `${VEYLTRACE_DATA}/gateway/audit.log`, hash-chained, with up to `security.audit_keep_files` (5) rotated files beside it. `python -m veyltrace_gateway audit verify` checks every file present, oldest first, and shows a line that was edited or removed between two kept lines, a deleted middle rotated file, or every rotated file deleted. It cannot show the oldest rotated files deleted (from the highest number down), lines cut from the end of `audit.log`, or a deleted current `audit.log` (threat model §6). It never holds a token or a code.

Never forward the gateway's port to the internet. It is built for one person's own devices, not as a public service.

Step-by-step setups are in [Connect phones and other devices](docs/guide/connect-devices.md). What each protection is for, and what is still not protected, is in the [threat model](docs/security/threat-model.md).

## Other protections

- **No cluster writes.** The gateway and the engines have no Kubernetes or Docker client and expose no remediation actions.
- **No data leaves the machine by default.** The LLM client talks only to `localhost` unless `VEYLTRACE_ALLOW_REMOTE_LLM=1` is set. Engines 1–7 and 9 import no network or LLM code, and a CI test checks this.
- **Untrusted input.** Path parameters are validated before they touch the filesystem. MCP inputs are checked against closed enums and are never put into SQL, paths or shell commands. Relentra's `investigate` SQL tool runs one `SELECT` over the run's own views, with a table allow-list and a function deny-list.
- **Receipts.** Receipts can optionally be signed in the minisign format (off by default). The secret key is read from the file that `VEYLTRACE_MINISIGN_SECRET_KEY` names and is never stored in the repository.
- **Update check.** The desktop app asks GitHub for the latest release (`latest.json` from this repository's releases) only when you press Check now in its Updates window (Help > Check for updates…, or Settings > Updates), or at each start if you turned on "Check for updates when Veyltrace starts", which is off by default. The request carries nothing about you or your data. An update installs only after you confirm, and only if its minisign signature matches the public key built into the app. A build made without the update signing key never checks.
- **App builds.** The installers are not code-signed. Install only builds you made yourself or downloaded from this repository's releases. The Android app's permissions, and which of them prompt, are listed in the [threat model §4.4.1](docs/security/threat-model.md#441-what-the-phone-app-may-do-on-android-a3-a4). Its cloud backups are off, so the token is not copied to a cloud backup; moving to a new phone with Android's transfer tool may still copy it (threat model §6), so revoke the old phone after a move. The Android app contains no Google Play services, ML Kit or Firebase code: its QR scanner decodes camera frames on the phone with zxing-cpp (Apache-2.0), and the app's own code connects only to the gateway you paired. It does contain Google-maintained open-source libraries (AndroidX, CameraX and Material Components, Apache-2.0). Its UI runs in Android System WebView, which is part of the phone, not the app: the app opts out of WebView usage and crash metrics (`android.webkit.WebView.MetricsOptOut`) and turns WebView Safe Browsing off (`android.webkit.WebView.EnableSafeBrowsing` false), since the webview loads only the app's own files and the paired gateway through the app's forwarder. The app also removes AndroidX's emoji font loader, which on Android 7 to 10 asked Google Play services for a font at every launch. System components (WebView updates, Google Play services, Android itself) follow the phone's own settings, which the app does not control. Alert notifications on Android are marked private, with a public version titled only "Veyltrace alert" for a locked screen that hides sensitive content; a phone set to show all notification content still shows the full text. If the app's own notification call fails, it falls back to `tauri-plugin-notification`, which sets no public version (threat model §4.4).

## Reporting a vulnerability

Please do not open a public issue with the details.

- Use GitHub's private vulnerability reporting for this repository (the **Security** tab, then **Report a vulnerability**).
- If that is not available, open an issue that says only that you have a security report and asks for a private channel. Do not include the details.

Include the version or commit, your setup (desktop app or checkout, and the bind and TLS settings), the steps to reproduce, and the impact. We will confirm receipt and keep you updated until a fix is released. This is a student research project with no bug bounty, so please allow a few weeks for a fix.
