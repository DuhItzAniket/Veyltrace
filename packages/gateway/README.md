# veyltrace-gateway

`veyltrace_gateway`: the local HTTP API, live OTLP receiver and MCP server of Veyltrace.

- HTTP API (`/api/v1`): cases, runs (async diagnose + status + SSE), verdict, card, receipt, evidence, graph, series, replay; health.
- Live mode: OTLP/HTTP receiver (`/v1/traces`, `/v1/metrics`, `/v1/logs`), 30-minute buffer, alert watcher on the entry service, "Diagnose now". Each live diagnosis is a snapshot on disk, so it replays like an offline case.
- MCP server (`python -m veyltrace_gateway.mcp`, stdio or loopback streamable HTTP): `diagnose`, `verify_hypothesis`, `get_receipt`, so other agents can check their hypotheses against code-run evidence. A hypothesis runs in a derived run directory next to its source run (06 §4).
- Binds to `127.0.0.1`; a LAN bind (`--allow-lan`), or a forwarded name in `api.allowed_hosts` (`tailscale serve`, a reverse proxy), needs the per-install bearer token from `python -m veyltrace_gateway pair` (06 §3.6). Optional TLS with `api.tls_cert` and `api.tls_key`. See [SECURITY.md](../../SECURITY.md).
- Serves the built console (`console/dist`) on the same origin, with an SPA fallback (06 §3.6).
- `openapi.json` is exported by `python -m veyltrace_gateway.export_openapi` and checked in CI; the console's TypeScript types are generated from it.
- Spec: [docs/06-gateway-and-console.md](../../docs/06-gateway-and-console.md); settings in `config/gateway.yaml`.

```sh
uv run python -m veyltrace_gateway              # API on http://127.0.0.1:8000
uv run python -m veyltrace_gateway.mcp          # MCP over stdio
uv run python -m veyltrace_gateway.mcp --transport streamable-http   # http://127.0.0.1:8001/mcp
uv run python scripts/check.py --package gateway
```

**Status (v1.0.0, and #685 for v1.0.1).** Built: case, run and artifact routes, the job runner (every run and replay in its own worker process, `python -I -m veyltrace_gateway.worker`, killed at shutdown) and the run event stream; replay with Causivra's report (checks, environment drift, first divergent artifact, card-field diff); `/health` with a background LLM reachability probe (`degraded` only when the configured defaults need the model, with a plain `reason`); the live OTLP receiver (JSON and protobuf bodies), buffer, snapshot, alert watcher, `/live/series` and `/live/events`; the served console; the bearer token, `pair` with a QR code, the loopback Host allowlist and optional TLS; `--fixtures` mode; and the MCP server. `openapi.json` is re-exported with every API change and feeds the generated TypeScript types in `contracts/generated/ts/api`. The MCP server's streamable HTTP transport has no token, so it accepts only loopback host names (06 §4). Not built: replay of a derived `verify_hypothesis` run (06 OQ-9).
