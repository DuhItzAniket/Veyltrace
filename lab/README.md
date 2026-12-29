# Veyltrace lab

A fault-injection testbed that fits one 16 GB Windows laptop (Docker Desktop + WSL2), used for the live demo and to collect and build the VeylLab dataset. Collection beyond the demo captures has not been done, and no reported result uses a lab capture.

- Profiles: `ob` (Online Boutique v0.10.7 on kind, Chaos Mesh 2.8.7, OTel Collector contrib v0.164.0; `--live-export` also sends the Collector's OTLP to the gateway's live receiver, live demo only) and `otel` (OpenTelemetry Demo 3.1.0 on Compose). Never both at once.
- Fault catalog F01–F09 and F11–F16 on `ob` (`vlab/faults.py`; 05 §6); F10 and the other `otel` faults are not built yet:
  - CPU, memory and disk;
  - network delay and loss;
  - pod kill, container restart and pod failure;
  - HTTP error injection;
  - config regression (CPU cut or Service port);
  - bad deploy (locally built image variants in `ob/variants/`);
  - dependency slowdown (delay or CPU stress on redis).
- Plan features: no-fault controls, multi-fault cases (`roots`), benign load spikes (`noise`) and decoy changes (`decoy`).
- `otel` profile: `up.py --profile otel` starts the demo's core services from files vendored at tag 3.1.0 (`otel/upstream/`), with the overlay `otel/compose.veyllab.yaml` (images by digest, only the frontend on 127.0.0.1:8080, browser users off) and a Collector layer `otel/collector-extras.yaml` that writes the same spool files as `ob`. Checked live once on 2026-11-29. Its faults are not built yet, so plans accept only `ob`; exceptions via flags (F10) wait for them. `vlab/flags.py` already labels such cases.
- Status: on 2026-11-29 `x02-smoke.yaml` and `v1-live-smoke.yaml` ran live (05 §14.1). F01, F04, F03 (after the redis-cart overlay fix) and the F16 spike ran; F09 cannot inject on Docker Desktop's WSL2 kernel (no legacy ebtables). `plans/v1-catalog.yaml` has not run live yet (ADR 20261129-ak-lab-catalog-completion).
- Campaign setup builds the plan's image variants and measures a reference p95 per load profile.
- Per case: reset (every 10th case recreates the namespace), 3 min warm-up, a ≈ 30 s baseline check against the reference p95, 10 min baseline, 10 min fault, 2 min recovery (≈ 25 min). A case is kept only if enough user requests became slow for their page, or failed (`lab/validate.py`, 05 §8.2).
- Spec and setup (`.wslconfig`, memory budget, capture format, release plan): [docs/05-fault-lab-and-dataset.md](../docs/05-fault-lab-and-dataset.md)

```sh
uv run python lab/up.py --profile ob
uv run python lab/up.py --profile otel          # or --down; never together with ob
uv run python lab/campaign.py --plan lab/plans/<plan>.yaml --dry-run
uv run python lab/make_plan.py --seed <s> --laptop <n> --night <k> [--grid full]
uv run python lab/package.py --dataset veyllab-ob --captures lab/captures/<capture_id>
uv run python lab/release.py --dataset veyllab-ob   # local release draft in lab/captures/release/
```

Captures, answer keys and release builds stay in `lab/captures/` (git-ignored). `lab/release.py` builds the VeylLab layout (Parquet per case, separate answer keys, Croissant, datasheet, NOTICE) and never uploads; below 120 validated cases the build is marked a draft (05 §10, §12).
