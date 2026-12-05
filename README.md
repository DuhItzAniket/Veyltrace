# Veyltrace

<p>
  <a href="https://github.com/DuhItzAniket/Veyltrace/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/DuhItzAniket/Veyltrace/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/DuhItzAniket/Veyltrace/releases"><img alt="Release" src="https://img.shields.io/github/v/release/DuhItzAniket/Veyltrace?include_prereleases&color=00873A"></a>
  <a href="LICENSE"><img alt="Licence: Apache-2.0" src="https://img.shields.io/badge/licence-Apache--2.0-00873A"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-00873A">
  <img alt="Platforms" src="https://img.shields.io/badge/apps-Windows%20%7C%20Linux%20%7C%20macOS%20%7C%20Android%20%7C%20iOS-00873A">
  <a href="https://doi.org/10.5281/zenodo.24861925"><img alt="DOI" src="https://zenodo.org/badge/DOI/10.5281/zenodo.24861925.svg"></a>
  <a href="CITATION.cff"><img alt="Cite" src="https://img.shields.io/badge/cite-CITATION.cff-00873A"></a>
</p>

**Verifiable, change-aware root-cause analysis for microservice outages.**
Statistical rankers and a local LLM investigator *propose* hypotheses; a deterministic verifier *decides*; every verdict comes with a receipt that replays to the same hash.

> **Status: v1.1.0.** Results are frozen at tag `results-v1` (`3ed9d7cd`), and every reported number is in [`bench/results/`](bench/results/). [REPRODUCE.md](REPRODUCE.md) says how to check them. v1.1.0 adds phone pairing by QR code with a revocable token per device and pinned HTTPS, a setup guide, offline Help, telemetry import and desktop updates, and changes no result ([CHANGELOG.md](CHANGELOG.md)). The paper source is in [`paper/`](paper/), and [paper/README.md](paper/README.md#build) says how to build it. The v1.1.0 release is archived on Zenodo: [doi:10.5281/zenodo.24861925](https://doi.org/10.5281/zenodo.24861925) (v1.0.1: [doi:10.5281/zenodo.24838810](https://doi.org/10.5281/zenodo.24838810); v1.0.0, the paper's artifact: [doi:10.5281/zenodo.24648869](https://doi.org/10.5281/zenodo.24648869)); the concept DOI [doi:10.5281/zenodo.24648868](https://doi.org/10.5281/zenodo.24648868) always resolves to the latest archived version.
>
> v1.0.0 also ships the product built after the engine freeze ([ADR](docs/adr/20261129-ak-v1-complete-scope.md)): desktop and phone apps, a redesigned console served by the gateway, the MCP server, the live alert watcher, Relentra's `investigate` mode, `replay --full`, receipt signing, the `veyllab` adapter and the lab's release tooling. New engine code paths are off by default, and no reported number uses any of them.

<p align="center"><img src="docs/images/console-run.png" alt="Veyltrace console: a CONFIRMED verdict with the candidate set, ranked candidates and their trial results, the propagation graph and the timeline" width="900"></p>

## Why

Automated RCA is now sold by every major cloud and observability vendor, but nobody can audit those answers: published accuracy claims come without a method, and stricter public benchmarks put full, grounded diagnosis near 20% ([research report](reports/Veyltrace%20v2%20SOTA%20root%20cause%20analysis.md)). Veyltrace aims to be the open engine, running on your own PC, whose answers you can check:

- **Propose → verify.** AI (rankers, a local LLM) may suggest candidates and request checks. Only code-evaluated evidence moves the verdict, and every check the AI asks for is run on every candidate, so the AI cannot argue for a favourite.
- **Honest output.** A conformal candidate set with a coverage target, plus `CONFIRMED`, `LIKELY`, `INCONCLUSIVE` or `NO_FAULT`. When evidence is missing, it says what telemetry would settle it.
- **Change-aware.** Deploys, config and feature-flag changes are evidence, tested against planted decoy changes.
- **Replayable.** Hashes of inputs, config, code, model file and recorded LLM outputs go into an in-toto receipt; `veyltrace replay` re-runs the verdict and checks the hash.
- **Local.** Runs on a 16 GB PC with CPU-only open-weight models; no telemetry leaves the machine by default. The phone app sends none of its own; system components such as Android System WebView and Play services follow the phone's own settings.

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

**Desktop app** (Windows and Linux built and tested at the release commit; macOS builds in CI, untested): download the installer from [Releases](https://github.com/DuhItzAniket/Veyltrace/releases). It bundles the engine, so it needs no Python or uv. It starts the gateway on loopback and shows the console. How it works and how to build it: [apps/veyltrace/README.md](apps/veyltrace/README.md). The installers are unsigned, so Windows SmartScreen and macOS Gatekeeper warn on first start.

On the first start a setup guide asks how you use Veyltrace (PC only, PC plus phone, or Server with Docker), checks the engine and runs a sample case. The console has offline Help, search, Settings (theme, devices, updates, privacy) and keyboard shortcuts (`?` lists them). The menus add File > Import telemetry…, the data, config and logs folders, and Help > Check for updates…: a release build checks for updates only when you ask, or at each start if you turn that on (off by default), and installs only a signed update you confirm.

**From a checkout:** build the console once, then start the gateway, which serves the API and the console on one origin:

```bash
pnpm -C console install --frozen-lockfile && pnpm -C console build
uv run python -m veyltrace_gateway          # http://127.0.0.1:8000/
```

**Phone** (Android; iOS not built yet): the phone app is a client and runs no engine. Pair it with a gateway on your computer: in the desktop app, Engine > Pair a phone… (it offers to turn on Engine > Listen on the local network first); from a checkout, start the gateway with `--allow-lan --lan-port 8443` and run `uv run python -m veyltrace_gateway pair --lan-port 8443`. On the phone, scan the QR code on the Connection page (Settings > Connection), or type the address and the one-time code. Each device gets its own token, which the Android app keeps encrypted with a key in the Android Keystore. Step by step: [connect phones and other devices](docs/guide/connect-devices.md). A gateway reachable from another machine always requires a token; read [SECURITY.md](SECURITY.md) before you expose one beyond a trusted network.

**MCP:** `uv run python -m veyltrace_gateway.mcp` serves `diagnose`, `verify_hypothesis` and `get_receipt` over stdio to other agents ([docs/06 §4](docs/06-gateway-and-console.md#4-mcp-server)).

**Your own system (live):** Veyltrace can also watch a running system that sends OpenTelemetry. The [live setup guide](docs/guide/live-setup.md) has every step, a Collector config to paste, troubleshooting and the limits.
1. **Turn the receiver on.** In `config/gateway.yaml`, set `live.enabled: true` and `live.system: other`, and `live.ai_modes: ["off"]` unless a local model runtime runs. In the desktop app, the file is `<app data>/config/gateway.yaml`; then use Engine > Restart engine.
2. **Add an OTLP/HTTP exporter to your OpenTelemetry Collector,** in every traces, metrics and logs pipeline. Its type is `otlp_http` (`otlphttp` in older Collectors).
   - The gateway's receiver listens on `127.0.0.1:4319` (`live.otlp_port`) and accepts loopback connections only.
   - `live.otlp_host` must stay a loopback address, even with `--allow-lan`, because the receiver has no authentication.

   So the exporter's endpoint depends on where the Collector runs:
   - **On this machine, as a program:** `http://127.0.0.1:4319`.
   - **In a container or a kind cluster on Docker Desktop:** `http://host.docker.internal:4319`. Docker Desktop forwards that name to the host's loopback, so the default settings work, with no `--allow-lan` and no token (tested on Windows). Every other container on the machine can reach the gateway the same way: set `api.auth_required: true` if containers you don't fully trust run there (the OTLP receiver cannot be protected that way).
   - **In a container on Linux with Docker Engine:** neither address works. Inside a container, `127.0.0.1` is the container itself. `host.docker.internal`, added with `--add-host=host.docker.internal:host-gateway`, points at the Docker bridge, where the receiver does not listen. Run the Collector with host networking (`network_mode: host`) and `http://127.0.0.1:4319`, or run it on the host (not tested).
3. **Wait until the gateway holds 20 minutes of data.** Its alert watcher then diagnoses a snapshot when an entry service breaks its latency or error SLO. You can also click **Diagnose now** in the Live view, about 90 to 120 s after a problem starts.

**Your own system (files):** telemetry you already exported with the Collector's `file` exporter can be imported instead: Cases > **Import telemetry** in the console (desktop app: File > Import telemetry…) checks the files, makes a case and runs it with **Run diagnosis**, with no configuration to edit ([import guide](docs/guide/import-telemetry.md)).

Every live verdict is saved as a snapshot and replays like an offline case. Live verdicts are uncalibrated. Live mode has no change feed yet, so deploys and flag flips are not evidence there. In a one-PC trial of v1.0.0 on the OpenTelemetry Demo, Veyltrace named the right service for one severe outage, but for none of 7 injected faults; a re-test of v1.0.1 on 3 of those faults gave the same result, 0 of 3 ([limits](docs/guide/live-setup.md#8-limits-read-them-before-you-trust-a-live-verdict)). The lab's own demo is wired up by `lab/up.py --profile ob --live-export` ([docs/06-live-demo.md](docs/06-live-demo.md)).

### Remote access and shared use

All clients of one gateway see the same cases and runs, because the runs live on that gateway.
- **Away from home, no server:** install [Tailscale](https://tailscale.com/) on the computer that runs Veyltrace and on your phone. Start the gateway with `--host 0.0.0.0 --allow-lan`, or keep it on loopback behind `tailscale serve` (HTTPS) with the `.ts.net` name added to `api.allowed_hosts`. Pair the phone with the `https://<machine>.ts.net` address.
- **Always online:** run the gateway on a Linux server, `uv run python -m veyltrace_gateway --host 0.0.0.0 --allow-lan`, behind HTTPS: set `api.tls_cert` and `api.tls_key`, or put a reverse proxy in front. Pair each phone, browser or desktop client with `python -m veyltrace_gateway pair --url https://<your-host>`.

A gateway reachable from another machine always requires a token. Each device pairs and gets its own token, which you can revoke on its own; there are no user accounts, and every token can read every run, so pair only devices you trust. Read [SECURITY.md](SECURITY.md) first.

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
| `lab/` | single-PC fault-injection testbed and the VeylLab release build |
| `console/` | web UI, served by the gateway and shown by the apps |
| `apps/` | desktop and phone apps (Tauri 2, Rust) |
| `reports/`, `research_notes/` | research with sources |

## Contributing

1. Read [AGENTS.md](AGENTS.md); your AI coding agent reads it too.
2. Follow the reading order in [docs/README.md](docs/README.md).
3. Set up your PC and agent with [docs/09-ai-agent-playbook.md](docs/09-ai-agent-playbook.md).
4. Pick your issue from the project board; work in your lane only ([docs/08-collaboration-and-git.md](docs/08-collaboration-and-git.md)).

## Licence and citation

Code: [Apache-2.0](LICENSE); third-party material is listed in [NOTICE](NOTICE). The VeylLab dataset is not published yet: `lab/release.py` builds it, and it will be released under CC BY 4.0 once it has at least 120 validated cases. Security reports: [SECURITY.md](SECURITY.md). If you use Veyltrace, cite the archived release, [doi:10.5281/zenodo.24861925](https://doi.org/10.5281/zenodo.24861925) (all versions: [doi:10.5281/zenodo.24648868](https://doi.org/10.5281/zenodo.24648868)), or use [CITATION.cff](CITATION.cff).
