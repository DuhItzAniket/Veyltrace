# veyltrace-gateway

`veyltrace_gateway`: the local HTTP API of Veyltrace, with the live OTLP receiver for the demo.

- HTTP API under `/api/v1` (`app.py`, `cases.py`, `runs.py`, `submit.py`, `live.py`):
  - `GET /health`;
  - cases: `GET /datasets`, `GET /cases`, `GET /cases/{dataset}/{case_id}`;
  - runs: `POST /runs` (queues a diagnosis in the job runner), `GET /runs`, `GET /runs/{run_id}`, `GET /runs/{run_id}/events` (server-sent step events);
  - run artifacts: `GET /runs/{run_id}/{alert,slate,proposals,verdict,card,receipt,run-manifest,onsets}`, `card.md`, `changes`, `evidence` (paged, filtered), `evidence/{atom_id}`, `agent-trace` (chain checked server-side), `graph`, `series`;
  - replay: `POST /runs/{run_id}/replay` and `GET /runs/{run_id}/replay`, which run Causivra's `veyltrace replay` on the run's receipt;
  - live: `GET /live/status`, `POST /live/snapshot`, `POST /live/diagnose` ("Diagnose now").
- Live mode (`live.enabled` in `config/gateway.yaml`, off by default): an OTLP/HTTP JSON receiver (`POST /v1/traces`, `/v1/metrics`, `/v1/logs`) on its own loopback port, a 30-minute buffer, and "Diagnose now", which writes the buffer's window to disk as a content-addressed snapshot and queues runs on it, so a live case replays like an offline one. A person triggers every live diagnosis.
- Binds to `127.0.0.1`; no authentication. A non-loopback host needs `--allow-lan`.
- `openapi.json` is exported by `python -m veyltrace_gateway.export_openapi` and checked in CI; the console's TypeScript types are generated from it.
- Not in this release: the MCP server and its tools (`diagnose`, `verify_hypothesis`, `get_receipt`; [ADR 20261123-cl-explain-scope-cuts](../../docs/adr/20261123-cl-explain-scope-cuts.md)), the alert watcher that would start live diagnoses by itself (#227), and the provider probe behind `ai.reachable` in `/health`, which stays `null`.
- Spec: [docs/06-gateway-and-console.md](../../docs/06-gateway-and-console.md); settings in `config/gateway.yaml`.

```sh
uv run python -m veyltrace_gateway              # API on http://127.0.0.1:8000
uv run python scripts/check.py --package gateway
```
