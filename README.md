# Veyltrace

**Verifiable, change-aware root-cause analysis for microservice outages.**
Statistical rankers and a local LLM investigator *propose* hypotheses; a deterministic verifier *decides*; every verdict comes with a receipt that replays to the same hash.

> **Status: v1.0.0.** Results are frozen at tag `results-v1` (`3ed9d7cd`), and every reported number is in [`bench/results/`](bench/results/). [REPRODUCE.md](REPRODUCE.md) says how to check them. The paper source is in [`paper/`](paper/), and [paper/README.md](paper/README.md#build) says how to build it. The Zenodo DOI will follow the release.
>
> v1.0.0 also ships the product built after the engine freeze ([ADR](docs/adr/20261129-ak-v1-complete-scope.md)): desktop and phone apps, a redesigned console served by the gateway, the MCP server, the live alert watcher, Relentra's `investigate` mode, `replay --full`, receipt signing, the `veyllab` adapter and the lab's release tooling. New engine code paths are off by default, and no reported number uses any of them.

## Why

Automated RCA is now sold by every major cloud and observability vendor, but nobody can audit those answers: published accuracy claims come without a method, and stricter public benchmarks put full, grounded diagnosis near 20% ([research report](reports/Veyltrace%20v2%20SOTA%20root%20cause%20analysis.md)). Veyltrace aims to be the open, laptop-runnable engine whose answers you can check:

- **Propose → verify.** AI (rankers, a local LLM) may suggest candidates and request checks. Only code-evaluated evidence moves the verdict, and every check the AI asks for is run on every candidate, so the AI cannot argue for a favourite.
- **Honest output.** A conformal candidate set with a coverage target, plus `CONFIRMED`, `LIKELY`, `INCONCLUSIVE` or `NO_FAULT`. When evidence is missing, it says what telemetry would settle it.
- **Change-aware.** Deploys, config and feature-flag changes are evidence, tested against planted decoy changes.
- **Replayable.** Hashes of inputs, config, code, model file and recorded LLM outputs go into an in-toto receipt; `veyltrace replay` re-runs the verdict and checks the hash.
- **Local.** Runs on a 16 GB laptop with CPU-only open-weight models; no telemetry leaves the machine by default.

## How it works

```mermaid
flowchart LR
  A[Infralume<br/>ingest] --> B[Signalyth<br/>signals] --> C[Anomara<br/>anomalies, onsets]
  A --> D[Causync<br/>time, changes]
  C --> D
  B --> E[Causalith<br/>dependency graph]
  B & C & D & E --> F[FaultLoom<br/>evidence atoms]
  F --> G[Causatrix<br/>rankers, slate]
  G --> H[Relentra<br/>LLM proposes]
  H --> I[Causentra<br/>verifier decides]
  F --> I
  I --> J[Causivra<br/>card, receipt, replay]
```

| Lane | Engines | Owner |
|---|---|---|
| Observe | Infralume, Signalyth, Anomara, Causync, Causalith | Annapurna S |
| Reason | FaultLoom, Causatrix, Causentra (+ contracts, core, bench) | Aniket Kumar (lead) |
| Explain | Relentra, Causivra (+ LLM adapter, API, console, fault lab) | C Lakshanaa |

The desktop and phone apps (`apps/`) are in the Reason lane.

Full design: [docs/02-architecture.md](docs/02-architecture.md). Contracts between engines: [docs/03-contracts.md](docs/03-contracts.md).

## Reproduce

Install with [`uv`](https://docs.astral.sh/uv/), then regenerate every table and figure from the committed results:

```bash
uv sync --all-packages
uv run veyltrace bench tables --check
```

It reads only `bench/`: the experiment YAMLs, the case lists they name (`bench/dev_cases.yaml`, `bench/re2_investigate_cases.yaml`) and `bench/results/`. It writes nothing, and exits 0 when every file under `bench/results/tables/` and `bench/results/figures/` regenerates byte-identically. [REPRODUCE.md](REPRODUCE.md) covers rerunning the experiments and replaying the AI arms.

Diagnose one synthetic case and replay its verdict:

```bash
uv run veyltrace diagnose --dataset synth --case synth-01 --ai off
```

```bash
uv run veyltrace replay runs/synth/<case_id>/<run_id>/receipt.json
```

## Use it

**Desktop app** (Windows and Linux built and tested, with a console older than the release's; macOS not built yet): the installer bundles the engine, so it needs no Python or uv. It starts the gateway on loopback and shows the console. How it works and how to build it: [apps/veyltrace/README.md](apps/veyltrace/README.md). The installers are unsigned, so Windows SmartScreen and macOS Gatekeeper warn on first start.

**From a checkout:** build the console once, then start the gateway, which serves the API and the console on one origin:

```bash
pnpm -C console install --frozen-lockfile && pnpm -C console build
uv run python -m veyltrace_gateway          # http://127.0.0.1:8000/
```

**Phone** (Android; iOS not built yet): the phone app is a client and runs no engine. Pair it with a gateway on your computer: in the desktop app, Engine > Listen on the local network; from a checkout, `uv run python -m veyltrace_gateway pair --host 0.0.0.0`, then start the gateway with `--host 0.0.0.0 --allow-lan`. Enter the address and token on the phone's Connection screen. A gateway reachable from another machine always requires the token; read [SECURITY.md](SECURITY.md) before you expose one beyond a trusted network.

**MCP:** `uv run python -m veyltrace_gateway.mcp` serves `diagnose`, `verify_hypothesis` and `get_receipt` over stdio to other agents ([docs/06 §4](docs/06-gateway-and-console.md#4-mcp-server)).

**Live:** with `live.enabled: true` in `config/gateway.yaml`, the gateway receives OTLP on `127.0.0.1:4319`, watches the entry service's SLOs and diagnoses a snapshot of the buffer; `lab/up.py --profile ob --live-export` points the lab's Collector at it ([docs/06-live-demo.md](docs/06-live-demo.md)).

## Repository map

| Path | What |
|---|---|
| `docs/` | specs, plans, process, ADRs ([index](docs/README.md)) |
| `contracts/` | JSON Schemas and generated Python/TS models |
| `packages/` | the ten engines + `core`, `llm`, `gateway` |
| `config/` | one YAML per engine, plus `core`, `llm` and `gateway` |
| `bench/` | baselines, metrics, statistics, experiments and the committed results |
| `paper/` | LaTeX source of the paper ([build](paper/README.md#build)) |
| `scripts/` | checks, contract generation, paper inputs, derived results (RQ3 intervals, RQ5 AI cost), RCAEval setup |
| `tests/` | repo-wide tests (contracts, isolation, scripts) and integration tests |
| `lab/` | laptop fault-injection testbed and the VeylLab release build |
| `console/` | web UI, served by the gateway and shown by the apps |
| `apps/` | desktop and phone apps (Tauri 2, Rust) |
| `reports/`, `research_notes/` | research with sources |

## Contributing

1. Read [AGENTS.md](AGENTS.md); your AI coding agent reads it too.
2. Follow the reading order in [docs/README.md](docs/README.md).
3. Set up your laptop and agent with [docs/09-ai-agent-playbook.md](docs/09-ai-agent-playbook.md).
4. Pick your issue from the project board; work in your lane only ([docs/08-collaboration-and-git.md](docs/08-collaboration-and-git.md)).

## Licence and citation

Code: [Apache-2.0](LICENSE); third-party material is listed in [NOTICE](NOTICE). The VeylLab dataset is not published yet: `lab/release.py` builds it, and it will be released under CC BY 4.0 once it has at least 120 validated cases. Security reports: [SECURITY.md](SECURITY.md). If you use Veyltrace, cite it via [CITATION.cff](CITATION.cff).
