# The `otel` lab profile runs the demo's core Compose file with a VeylLab overlay and Collector layer

- **Status:** Proposed
- **Date:** 2026-11-29
- **Author:** Aniket Kumar (ak)
- **Deciders:** the lead
- **Consulted:** none (the Explain lane owner is unavailable; cross-lane edits are approved for #679)
- **Issue / CCR:** #679 (no contract change)
- **Supersedes:** none · **Superseded by:** none

## Context

[05 §4](../05-fault-lab-and-dataset.md#4-profile-otel-opentelemetry-demo-310-on-compose) described an `otel` profile (OpenTelemetry Demo 3.1.0 on Docker Compose), but 07 §1.1 cut item 5 cut it for v1.0, and `lab/up.py --profile otel` exited 2. The cut is reversed for the v1.0.0 code. That leaves three open points from 05: the Compose project name, the way extra Collector config gets in, and `make start-minimal`. Facts found at tag 3.1.0 (commit `dedc0178…`):

- **Compose files:** the core services are in `compose.yaml`. Kafka, accounting and fraud detection are in `compose.full.yaml`; Jaeger, Prometheus, OpenSearch and Grafana are in `compose.observability.yaml`. `make start-minimal` loads core + observability + `compose.extras.yaml`. `make` is not installed on the lab laptop.
- **Collector:** it runs `--config=otelcol-config.yml --config=otelcol-config-extras.yml`, and the second file is the documented seam for forks. The Collector merges maps but replaces lists.
- **Images:** they are `ghcr.io/open-telemetry/demo:${DEMO_VERSION}-<svc>` with `DEMO_VERSION=latest` and `IMAGE_VERSION=3.0.0` in the tag's `.env`. `3.1.0-*` tags exist.
- **Ports:** upstream publishes every service port on all interfaces, plus 8080 and 10000 on fixed host ports.
- **Flag file:** flagd and flagd-ui mount `src/flagd/` read-write, and the UI writes flag changes into `demo.flagd.json`.
- **Project name:** none is set in the files, so it would come from the folder name.

## Decision drivers

- A capture has the same files and layout as on `ob` (05 §9), so the packager and the release build need no profile branch.
- Everything is pinned: the tag by commit, the files by SHA-256 and the images by digest.
- Nothing leaves the laptop, and nothing in git changes while the lab runs.
- Memory on one 16 GB laptop (05 §5).

## Decision

1. **Vendor only the 7 run-time files.** These are `compose.yaml`, `.env`, `otel-config.yml`, the flag file, the base Collector config, the postgres init script and `LICENSE`. They go in `lab/otel/upstream/` with `SHA256SUMS`. `--vendor --profile otel` takes them from the tag archive and refuses an archive whose git-archive comment is not the pinned commit. `.env` is saved as `demo.env`, because AGENTS.md §4.6 keeps every `.env` out of git and `.gitignore` drops it. Images are pulled, never built (`--no-build`).
2. **Core only, without the observability stack.** Captures use the file exporter (05 §3.3), so Jaeger, Prometheus, OpenSearch and Grafana add nothing and cost 2,664 MB of limits. `lab/up.py` runs `docker compose` itself, the equivalent of `make start-minimal-no-o11y` with the overlay in place of `compose.extras.yaml`.
3. **The project is named explicitly.** Every call passes `--project-name opentelemetry-demo`, the project directory, both env files and both `-f` files.
4. **Overlay `lab/otel/compose.veyllab.yaml`:**
   - every image is pinned `tag@sha256`, and `veyllab.env` sets `DEMO_VERSION`/`IMAGE_VERSION` to 3.1.0;
   - all ports are reset except `frontend-proxy` on `127.0.0.1:8080`;
   - browser users are off and there are 10 Locust users (a priori, `ob`'s default);
   - flagd and flagd-ui mount a copy of the flag file under `lab/captures/otel/flagd/`, made fresh at every `up`;
   - the spool `lab/captures/otel/spool/` is mounted at `/veyllab/spool`.
5. **Collector layer `lab/otel/collector-extras.yaml`,** loaded through the extras seam:
   - It repeats the upstream processors in each pipeline, then adds `filter/scrub` and `transform/scrub`.
   - It uses `ob`'s three file exporters unchanged and drops `debug`.
   - It removes `host_metrics`: the series name no service, and `system.paging.faults` hits the deny-list.
   - It names `docker_stats` resources after their container.
   - It keeps the demo's Collector image, contrib 0.159.0, which the demo's config is written for. It does not use `ob`'s 0.164.0.
6. **Capture boundaries** are Collector stop and start: `docker stop otel-collector` flushes the exporters, and the host spool is emptied or copied. This is the same rule as `ob`'s scale to zero.
7. **Mutual exclusion without kind.** `otel` refuses while the kind node container exists (`docker ps --all`). `ob` keeps refusing while `docker compose ls` lists the project. `--live-export` stays `ob` only.
8. **Scrub rules from the first live capture.** The first capture showed leaks the earlier 05 §11 rules missed:
   - OFREP client spans whose URL names the flag;
   - `feature_flag_key` log attributes;
   - the demo's `demo.feature_flag.*` span attribute;
   - OpenFeature metrics and log events;
   - the Collector's self-logs quoting its config.

   The layer now drops the telemetry of flagd, flagd-ui and the Collector itself, every span or data point that calls flagd, and every `*feature_flag*` event or metric. It also deletes every attribute key containing `feature_flag`.
9. **The faults are not part of this decision.** Flag flips, netns `netem`, `docker update`, kill and pause, F10 and the orchestrator's change records are still open, and plan files accept only `ob`.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| `make start-minimal` as 05 said | upstream's own entry point | needs `make`; starts the observability stack (2,664 MB of limits) | the core file plus the overlay does the same without either |
| Vendor the whole repository tree | every file at hand | about 3 MB of sources the lab never builds | 7 files are all Compose reads with prebuilt images |
| Spool in a named volume, copied with `docker cp` (as on `ob`) | no host folder | emptying it needs a helper container while the Collector is stopped | a bind-mounted host folder is emptied and copied directly |
| `ob`'s Collector 0.164.0 in the demo | one Collector version | the demo's config is written for 0.159.0; renames are not checked | the demo's own pinned image |
| Keep the debug exporter | upstream default | stdout copy of every batch | captures need only the spool |

## Consequences

- **Positive:**
  - `lab/up.py --profile otel` starts and stops the demo with pinned files and images.
  - A capture converts with Infralume like an `ob` capture.
  - A live check on 2026-11-29 found the leaks the old rules missed, and the final capture had no deny-list hit and none of the 18 flag keys.
- **Negative / costs:**
  - The scrub drops the client spans to flagd, so traces lose their flag-evaluation calls.
  - Host-level metrics are not captured.
  - The profile collects no cases until its faults exist.
- **Follow-ups:**
  - the `otel` fault catalog and change records (05 §4, §7);
  - the full 3.1.0 flag list in the packager's deny-list;
  - a `plan.py` profile `otel`;
  - a first campaign case on this profile.

## Confirmation

- `lab/tests/test_otel_profile.py` covers vendoring, overlay, Collector layer, `up`/`down`, the mutual exclusion and capture, without Docker.
- The live check is recorded in 05 §4.

## Evidence

- The tag archive of `open-telemetry/opentelemetry-demo` 3.1.0: `Makefile` targets, `compose*.yaml`, `.env`, `src/otel-collector/otelcol-config*.yml`, `src/flagd-ui/lib/flagd_ui/scheduler.ex`.
- The live check on 2026-11-29 (05 §4).
