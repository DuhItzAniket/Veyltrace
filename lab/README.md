# Veyltrace lab

A fault-injection testbed that fits one 16 GB Windows laptop (Docker Desktop + WSL2), used for the live demo.

- Profile `ob`: Online Boutique v0.10.7 on kind, Chaos Mesh 2.8.7, OTel Collector contrib v0.164.0 (`lab/ob/pins.yaml`). `--live-export` also sends the Collector's OTLP to the gateway's live receiver (live demo only).
- Fault catalog (`lab/vlab/faults.py`): F01, F02, F04–F08, F11 and F13 are implemented (CPU, memory, network delay and loss, pod kill, container restart, pod failure, CPU-limit config regression, dependency slowdown on `redis-cart`), plus F14 no-fault controls as plan entries.
- Per case: reset, 3 min warm-up, 10 min baseline, 10 min fault, 2 min recovery (≈ 25 min); kept only if user-facing latency or errors moved (`lab/validate.py`, 05 §8.2).
- Not in this release: the `otel` profile (OpenTelemetry Demo on Compose; `lab/up.py --profile otel` exits "not implemented yet"), faults F03, F09, F10, F12, F15 and F16, decoy changes in plans, collecting the VeylLab dataset beyond the demo captures, and its release; Infralume's `veyllab` adapter, which would read packaged captures, is not built either ([docs/05 §1, §4, §6, §9](../docs/05-fault-lab-and-dataset.md)).
- Spec and setup (`.wslconfig`, memory budget, capture format, release plan): [docs/05-fault-lab-and-dataset.md](../docs/05-fault-lab-and-dataset.md)

```sh
uv run python lab/up.py --profile ob
uv run python lab/campaign.py --plan lab/plans/<plan>.yaml --dry-run
uv run python lab/package.py --dataset veyllab-ob --captures lab/captures/<capture_id>
```

Captures and answer keys stay in `lab/captures/` (git-ignored).
