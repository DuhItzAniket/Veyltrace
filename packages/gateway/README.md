# veyltrace-gateway

`veyltrace_gateway`: the local HTTP API, live OTLP receiver and MCP server of Veyltrace.

- HTTP API (`/api/v1`): cases, runs (async diagnose + status + SSE), verdict, card, receipt, evidence, graph, series, replay; health; search; telemetry import (`/imports`: OTLP/JSON files exported by a Collector become a case, 06 §3.7).
- Live mode: OTLP/HTTP receiver (`/v1/traces`, `/v1/metrics`, `/v1/logs`), 30-minute buffer, alert watcher on the entry service, "Diagnose now". Each live diagnosis is a snapshot on disk, so it replays like an offline case.
- MCP server (`python -m veyltrace_gateway.mcp`, stdio or loopback streamable HTTP): `diagnose`, `verify_hypothesis`, `get_receipt`, so other agents can check their hypotheses against code-run evidence. A hypothesis runs in a derived run directory next to its source run (06 §4).
- Binds to `127.0.0.1`. Other devices use a second, HTTPS-only listener (`--allow-lan --lan-port`, a self-signed certificate pinned through the QR code, or `api.tls_cert`/`api.tls_key`); a forwarded name in `api.allowed_hosts` (`tailscale serve`, a reverse proxy) turns the token on for the loopback listener too. Each device gets its own token by claiming a one-time pairing code (`python -m veyltrace_gateway pair` or `POST /api/v1/pairing`, then `POST /api/v1/pairing/claim`); `devices list|revoke|rename` and the Devices routes manage them. Scopes: `device` uses every route except pairing and device management; `admin` (`pair --admin`, or the loopback listener without a token) may also pair and revoke. Rate limits per client address, a cross-site guard and a hash-chained audit log (`python -m veyltrace_gateway audit verify`) protect pairing and the API (06 §3.6). See [SECURITY.md](../../SECURITY.md) and the [threat model](../../docs/security/threat-model.md).
- Serves the built console (`console/dist`) on the same origin, with an SPA fallback (06 §3.6).
- `openapi.json` is exported by `python -m veyltrace_gateway.export_openapi` and checked in CI; the console's TypeScript types are generated from it.
- Spec: [docs/06-gateway-and-console.md](../../docs/06-gateway-and-console.md); settings in `config/gateway.yaml`.

```sh
uv run python -m veyltrace_gateway              # API on http://127.0.0.1:8000
uv run python -m veyltrace_gateway.mcp          # MCP over stdio
uv run python -m veyltrace_gateway.mcp --transport streamable-http   # http://127.0.0.1:8001/mcp
uv run python scripts/check.py --package gateway
```

**Status (v1.1.0, #685).** Built in v1.1.0: per-device tokens from one-time pairing codes, device list, revoke and rename, admin and device scopes, the HTTPS LAN listener with a pinned certificate, rate limits, the cross-site guard, the audit log with `audit verify`, search, and telemetry import. Built in v1.0.0 and v1.0.1: case, run and artifact routes, the job runner (every run and replay in its own worker process, `python -I -m veyltrace_gateway.worker`, killed at shutdown) and the run event stream; replay with Causivra's report (checks, environment drift, first divergent artifact, card-field diff); `/health` with a background LLM reachability probe (`degraded` only when the configured defaults need the model, with a plain `reason`); the live OTLP receiver (JSON and protobuf bodies), buffer, snapshot, alert watcher, `/live/series` and `/live/events`; the served console; `pair` with a QR code, the loopback Host allowlist and optional TLS; `--fixtures` mode; and the MCP server. `openapi.json` is re-exported with every API change and feeds the generated TypeScript types in `contracts/generated/ts/api`. The MCP server's streamable HTTP transport has no token, so it accepts only loopback host names (06 §4). Not built: replay of a derived `verify_hypothesis` run (06 OQ-9).
