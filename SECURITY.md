# Security

Veyltrace is a local, single-user tool. The engine, the gateway and the console run on your own computer, and by default nothing listens beyond loopback (on Docker Desktop, containers on the same machine count as loopback: see [Loopback by default](#loopback-by-default)). This page says what protects the gateway when you open it to other devices, and how to report a vulnerability. The full rules are in [docs/06 §3.6](docs/06-gateway-and-console.md#36-binding-auth-cors-and-the-served-console).

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x (the latest release) | yes |
| anything older | no |

Fixes go into the next release. There are no backports.

## The token model

- **One token per install, for one user.** `python -m veyltrace_gateway pair` mints a random token (`secrets.token_urlsafe(32)`) and prints it once, as text and as a QR code. The desktop app's Engine > Pair a phone… does the same.
- **Only a hash is stored.** The gateway keeps the token's SHA-256 in `${VEYLTRACE_DATA}/gateway/token.sha256`, never in the repository or `runs/`, and compares hashes with `hmac.compare_digest`.
- **Pairing rotates.** Each `pair` replaces the token, and every device paired before must pair again. To revoke all devices, pair once more and do not share the new token.
- **Where the token goes.** Clients send it only in the `Authorization: Bearer` header. It never goes in a URL, and the gateway never logs it. The console keeps it in that device's browser or webview storage (localStorage).
- **What it is not.** There are no accounts, roles or tenants. Anyone who holds the token has full access to the API: they can read every run and start runs and replays.
- **Exempt routes.** `GET /api/v1/health` and the console's static files need no token, so a client can check a gateway before pairing. They hold no run data. Everything else, `/openapi.json` included, needs the token while auth is on.

## When the token is required

| Setup | Token |
|---|---|
| Loopback bind (`127.0.0.1`, the default), no forwarded names | optional; turn it on with `api.auth_required: true` |
| Loopback bind with a non-loopback name in `api.allowed_hosts` (`tailscale serve`, a reverse proxy on the same machine) | required |
| Non-loopback bind (`--host 0.0.0.0 --allow-lan`) | required |

When the token is required and no token is paired, the gateway refuses to start (exit 4). A non-loopback bind without `--allow-lan` is refused before any socket opens.

## Loopback by default

- Both listeners, the API and the OTLP receiver, bind `127.0.0.1` by default. The desktop app binds the same way unless you turn on Engine > Listen on the local network.
- On loopback, a request whose `Host` header is not in `api.allowed_hosts` gets 400. This blocks DNS-rebinding attacks from web pages.
- CORS allows only the origins in `api.cors_origins` (the Vite dev server) and, while the token is on, the phone app's webview origins in `api.app_origins`. Every Tauri 2 app shares those origins, so a gateway without a token does not trust them.
- A POST (or any request other than GET, HEAD and OPTIONS) that a browser sends from another site gets 403. CORS alone would only hide the answer, so without this check any web page could start runs or replays on a loopback gateway that has no token.
- **The OTLP receiver has no authentication.** It binds loopback only: a non-loopback `live.otlp_host` is refused (exit 4), even with `--allow-lan`. Forward remote telemetry through an OpenTelemetry Collector on the same machine.
- **Loopback is not private to you on Docker Desktop.** Docker Desktop forwards `host.docker.internal` to the host's loopback, so every container on the machine can reach both listeners, and a client can send any allowed `Host` header. Set `api.auth_required: true` if containers you don't fully trust run there; the API then needs the token. The OTLP receiver cannot be protected that way.
- **The MCP server's streamable HTTP transport has no authentication.** It accepts only loopback host names; its default transport is stdio.

## Using the gateway from another device

Over plain HTTP, anyone on the same network can read the token and the data. Choose one of these, best first:

1. **Tailscale.** Keep the gateway on loopback, run `tailscale serve` to give it HTTPS on your MagicDNS name, and add that name to `api.allowed_hosts`. This turns the token on. Pair with `--url https://<name>.ts.net`.
2. **A reverse proxy with a real certificate** (for example Caddy) on the same machine. Keep the gateway on loopback and add the proxy's name to `api.allowed_hosts`.
3. **The gateway's own TLS.** Set `api.tls_cert` and `api.tls_key` (PEM files; relative paths are under `${VEYLTRACE_DATA}`, so keys never sit in the repository). A phone must trust the certificate's CA. Fingerprint pinning of self-signed certificates is not supported.
4. **Plain HTTP with `--allow-lan`**, on a network you trust only, such as your home LAN. The gateway prints a warning at start-up. The app's Connection screen does not warn about `http://`, so the choice of network is yours.

Never forward the gateway's port to the internet. It is built for one person's own devices, not as a public service.

## Other protections

- **No cluster writes.** The gateway and the engines have no Kubernetes or Docker client and expose no remediation actions.
- **No data leaves the machine by default.** The LLM client talks only to `localhost` unless `VEYLTRACE_ALLOW_REMOTE_LLM=1` is set. Engines 1–7 and 9 import no network or LLM code, and a CI test checks this.
- **Untrusted input.** Path parameters are validated before they touch the filesystem. MCP inputs are checked against closed enums and are never put into SQL, paths or shell commands. Relentra's `investigate` SQL tool runs one `SELECT` over the run's own views, with a table allow-list and a function deny-list.
- **Receipts.** Receipts can optionally be signed in the minisign format (off by default). The secret key is read from the file that `VEYLTRACE_MINISIGN_SECRET_KEY` names and is never stored in the repository.
- **App builds.** The installers are not code-signed. Install only builds you made yourself or downloaded from this repository's releases. The Android app asks only for the `INTERNET` permission and has backups off, so the token is not copied to a cloud backup.

## Reporting a vulnerability

Please do not open a public issue with the details.

- Use GitHub's private vulnerability reporting for this repository (the **Security** tab, then **Report a vulnerability**).
- If that is not available, open an issue that says only that you have a security report and asks for a private channel. Do not include the details.

Include the version or commit, your setup (desktop app or checkout, and the bind and TLS settings), the steps to reproduce, and the impact. We will confirm receipt and keep you updated until a fix is released. This is a student research project with no bug bounty, so please allow a few weeks for a fix.
