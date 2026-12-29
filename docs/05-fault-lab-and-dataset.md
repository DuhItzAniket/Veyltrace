# 05 · Fault lab and the VeylLab dataset

> Status: built for v1.0.0 (#679) except where a section says not built · Lane: Explain · Master: [02 §8](02-architecture.md#8-technology-stack-pinned-at-m0-recorded-in-adrs) (Lab row), [§10](02-architecture.md#10-deployment-shapes), [§6.1](02-architecture.md#61-infralume--ingest), [P7](02-architecture.md#2-design-principles-binding) · Contracts: [03 §2](03-contracts.md#2-infralume-outputs), [§13.1](03-contracts.md#131-answer_key--key-case_id) · Roadmap: X-02, X-06, X-11, X-14 · Last updated: 2026-11-29

---

## 1. Purpose and scope

The lab (`lab/`) is a fault-injection testbed that runs on one 16 GB Windows laptop. It has two jobs:

1. **Live demo**: a real system with real faults, feeding the gateway's live mode ([06](06-gateway-and-console.md)).
2. **VeylLab dataset**: labelled incident captures with published injection parameters, validated user impact, no-fault controls and decoy changes, fixing the flaws reviewers now cite in RCAEval-style data: unpublished `tc`/`stress-ng` parameters, non-independent repetitions, missing telemetry and answers encoded in folder names ([benchmarks_and_testbed §Q5][bt-q5]).

| System | Profile | Status | Why |
|---|---|---|---|
| Online Boutique v0.10.7 on kind + Chaos Mesh 2.8.7 | `ob` | primary; the live demo on it is never cut ([07 §1.1](07-roadmap.md#11-cut-list-if-a-milestone-slips-by--1-day)) | same system as RCAEval-OB and Nezha-OB (transfer experiments); requests only 1.57 CPU / 1,368 MiB |
| OpenTelemetry Demo 3.1.0 on Docker Compose | `otel` | alternate; built for v1.0.0: `lab/up.py --profile otel` starts and stops it, and its Collector writes the same capture files (§4), checked live once on 2026-11-29. Its fault catalog is not built, so plan files accept only `ob` | built-in flag faults; polyglot; Kafka (not in the core run) |

The two profiles are **never run at the same time** ([02 §10](02-architecture.md#10-deployment-shapes)). Train Ticket does not fit: its guide asks for at least 24 GB of memory ([benchmarks_and_testbed §Q3][bt-q3]).

**v1.0 scope.** Lab collection (X-11) covers only the captures the live demo (X-10) needs; the ≥ 120 target is not reached, so the dataset release X-14 stays unpublished: `lab/release.py` (§10) builds the release layout locally and marks it a draft until the target is met ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md), [ADR 20261121-ak-r16-cut-list](adr/20261121-ak-r16-cut-list.md) and its 22 Nov addendum). The experiments `veyllab-oracle-rq1-v1` and `veyllab-oracle-rq2-v1` are "not run". Sections on cut work keep the design and say so.

Out of scope here: the OTLP → canonical converter (Infralume, Observe lane, task O-07: `veyltrace_infralume.otlp` and the `veyllab` adapter are built (#679); the lab's release build would call the converter), scoring (bench, Reason lane).

## 2. Laptop setup

### 2.1 Assumptions

16 GB RAM, Windows 11, Docker Desktop with the WSL2 backend, no GPU assumed, no cloud. Lab code is Python 3.12 scripts in `lab/` that drive `kind`, `kubectl`, `helm` and `docker` as subprocesses (no Kubernetes client library). `lab/` is not a uv workspace member ([08 §3.1](08-collaboration-and-git.md#31-hot-spots-removed-by-design)); scripts that need workspace packages (the packager) run from the repo root with `uv run python lab/<script>.py` after `uv sync --all-packages`.

### 2.2 WSL2 (`%UserProfile%\.wslconfig`)

WSL2 defaults to 50% of Windows RAM (8 GB here), swap 25% of RAM and all logical CPUs ([benchmarks_and_testbed §Q3][bt-q3]). The default is too tight once telemetry is on.

```ini
[wsl2]
memory=12GB                 # 11–12 GB (estimate from the notes); 11GB on laptops that also run Ollama on Windows
swap=4GB
processors=<logical CPUs minus 2>   # a priori: keep 2 for Windows
# load sch_netem at boot: key name and section per MS Learn wsl-config (notes: loadKernelModules); verify at L-01

[experimental]
autoMemoryReclaim=gradual
```

Apply with `wsl --shutdown`, then restart Docker Desktop. **Netem check (L-01, required before any network fault):** current WSL kernels build `CONFIG_NET_SCH_NETEM=m` ([benchmarks_and_testbed §Q3][bt-q3]), but loading it under Docker Desktop is unverified on these laptops. Inside the kind node: `docker exec veyllab-control-plane sh -c "modprobe sch_netem; tc qdisc add dev lo root netem delay 1ms && tc qdisc del dev lo root"`. Record the result in `docs/team/<initials>.md`. If it fails, network faults (F04, F05, F13-delay) are disabled on that laptop.

### 2.3 Pinned versions (recorded in an ADR at X-02)

Recorded in [ADR 20261109-cl-lab-ob-profile](adr/20261109-cl-lab-ob-profile.md); the values live in `lab/ob/pins.yaml`.


| Component | Version | Source / note |
|---|---|---|
| Online Boutique | v0.10.7 (2026-09-18), Apache-2.0 | [bt §Q3][bt-q3] |
| OpenTelemetry Demo | 3.1.0 (2026-09-18), Apache-2.0; tag commit `dedc0178…`, 7 files vendored in `lab/otel/upstream/` with `SHA256SUMS`; 20 images pinned by digest in `lab/otel/compose.veyllab.yaml` | [bt §Q3][bt-q3]; pulled 2026-11-29 ([ADR 20261129-ak-lab-otel-profile](adr/20261129-ak-lab-otel-profile.md)) |
| Chaos Mesh | 2.8.7 (2026-10-28), Apache-2.0, Helm install | [bt §Q3][bt-q3] |
| OTel Collector | `ob`: contrib v0.164.0 (2026-10-26); `otel`: the demo's own contrib 0.159.0 (its `.env`), pinned by digest | [stack_and_market §A1][sm-a1]; `otel`: demo 3.1.0 |
| Locust | as bundled by each demo (Locust 2.47.0 is current, MIT) | [bt §Q4][bt-q4] |
| kind, `kindest/node` | kind v0.33.0; `kindest/node:v1.37.0` pinned by digest in `pins.yaml` and `kind.yaml` | first live run, 2026-11-09 |
| Images | Collector and all 12 OB images pinned by digest (`pins.yaml`, overlay `images:`) | first live run, 2026-11-09 |
| Helm | v3.22.1 (2026-10-15), `helm-v3.22.1-windows-amd64.zip` from get.helm.sh, checked against its published `.sha256sum` | live check, 2026-11-29 (§14.1) |
| kubectl, Docker | not pinned; versions recorded in every capture's `orchestrator.json` | not covered by the notes |

## 3. Profile `ob`: Online Boutique on kind

### 3.1 Cluster

```yaml
# lab/ob/kind.yaml
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
name: veyllab
nodes:
  - role: control-plane
    image: kindest/node:v1.37.0@sha256:a1ed56cf…      # kind v0.33.0's default; full digest in the file
    extraPortMappings:
      - containerPort: 30080          # frontend NodePort
        hostPort: 8080
        listenAddress: "127.0.0.1"    # local only
```

One node keeps memory down; k3d is an equivalent fallback if kind misbehaves ([bt §Q3][bt-q3]). The Collector spool (`/veyllab/spool`) stays inside the node container and is copied out with `docker cp` at export, so no `extraMounts` host path is needed; image digests are recorded in every capture's `orchestrator.json`; those of the first live run (2026-11-09) are pinned in `lab/ob/pins.yaml`, `kind.yaml` and the overlay ([ADR 20261109-cl-lab-ob-profile](adr/20261109-cl-lab-ob-profile.md)).

### 3.2 Application

- The v0.10.7 release manifest is vendored in `lab/ob/upstream/kubernetes-manifests.yaml` (`uv run python lab/up.py --vendor`) with its SHA-256 in `SHA256SUMS` and its Apache-2.0 notice; `lab/up.py --profile ob` refuses to start on a hash mismatch. A kustomize overlay `lab/ob/overlay/` changes only: namespace `veyllab-app`, `frontend-external` → NodePort 30080, load-generator settings, tracing settings, image digests, and `readOnlyRootFilesystem: false` on redis-cart's container. F03's IOChaos cannot inject into a read-only root (§14.1); the overlay sets it in every case so that the pod spec never hints at the fault (§11).
- Resources from the manifest: 12 Deployments (10 services, `loadgenerator`, `redis-cart`); requests 1.57 CPU / 1,368 MiB; limits 2.7 CPU / 2,286 MiB ([bt §Q3][bt-q3]).
- **Load generator**: the bundled Locust `loadgenerator`, defaults `USERS=10`, `RATE=1` ([bt §Q4][bt-q4]); lab profiles use 10 (default) and 30 users (plan entry `users`; reset sets `USERS` on the Deployment). Keep ≥ 20% host CPU idle, because a saturated load generator inflates response times ([bt §Q4][bt-q4]).
- **Tracing**: the overlay sets `ENABLE_TRACING=1`, `COLLECTOR_SERVICE_ADDR` (the lab Collector, port 4317) and `OTEL_SERVICE_NAME` on the `server` container of the 10 services (OB's tracing component). On the first live run spans arrived from frontend, checkoutservice, currencyservice, emailservice, productcatalogservice and paymentservice. Services that do not emit spans still produce container metrics and logs.

### 3.3 Telemetry pipeline

One `otelcol-contrib` v0.164.0 Deployment `veyllab-collector` in namespace `veyllab-obs` with a single replica (the `k8s_objects` receiver must run once to avoid duplicates, [stack_and_market §A4][sm-a4]). 0.164.0 renames the components, and the lab uses the new names ([ADR 20261109-cl-lab-ob-profile](adr/20261109-cl-lab-ob-profile.md)):

```yaml
# lab/ob/collector.yaml, ConfigMap config.yaml (abridged)
receivers:
  otlp: {protocols: {grpc: {endpoint: "0.0.0.0:4317"}, http: {endpoint: "0.0.0.0:4318"}}}
  kubelet_stats: {collection_interval: 15s, auth_type: serviceAccount, metric_groups: [container, pod, node]}   # RBAC on nodes/stats
  file_log: {include: [/var/log/pods/*/*/*.log], exclude: [veyllab-obs and chaos-mesh pod logs], start_at: end}
  k8s_objects:
    objects:
      - {name: events, mode: watch}
      - {name: deployments, group: apps, mode: watch}
processors:
  memory_limiter: {check_interval: 1s, limit_mib: 448, spike_limit_mib: 96}   # a priori, under a 512Mi limit
  k8s_attributes: {pod_association: [k8s.pod.uid, connection]}   # runs first, so OTLP data carries its namespace for the scrub; kubelet_stats and file_log resources are matched by uid
  transform/service_name: {}   # metrics and logs only: an app pod without service.name gets k8s.deployment.name (#43)
  filter/scrub: {}        # drop chaos-mesh namespace and flagd telemetry, chaos k8s events (§11)
  transform/scrub: {}     # delete feature_flag.* and chaos-mesh.org/* attributes (§11)
  batch: {}
exporters:
  file/traces:  {path: /veyllab/spool/traces.jsonl,  format: json, rotation: {max_megabytes: 100, max_backups: 100}}
  file/metrics: {path: /veyllab/spool/metrics.jsonl, format: json, rotation: {max_megabytes: 100, max_backups: 100}}
  file/logs:    {path: /veyllab/spool/logs.jsonl,    format: json, rotation: {max_megabytes: 100, max_backups: 100}}
service:
  pipelines:   # processors in every pipeline: [memory_limiter, k8s_attributes, filter/scrub, transform/scrub, batch]; metrics and logs add transform/service_name after k8s_attributes
    traces:  {receivers: [otlp], exporters: [file/traces]}
    metrics: {receivers: [otlp, kubelet_stats], exporters: [file/metrics]}
    logs:    {receivers: [otlp, file_log, k8s_objects], exporters: [file/logs]}
```

Container limit 512 MiB, `GOMEMLIMIT=400MiB` (75–80% of the limit; `memory_limiter` refuses data above its threshold) ([stack_and_market §A1][sm-a1]). The capture path deliberately uses the file exporter instead of Prometheus, Jaeger or Loki: no extra databases, and every capture is a set of hashable files ([bt §Q4][bt-q4]).

**Live mode** (the demo only, [06 §3.3](06-gateway-and-console.md#33-live-otlphttp-receiver)): `uv run python lab/up.py --profile ob --live-export [URL]` applies the same manifest with one more exporter, `otlp_http/gateway` (`encoding: json`, `compression: gzip`), added to all three pipelines next to the file exporters. The default URL is `gateway_otlp_endpoint` in `pins.yaml` (`http://host.docker.internal:4319`); the URL must be `http(s)://host:port` with no path. A pod-template annotation carries the endpoint, so switching restarts the Collector. Without the flag the committed `collector.yaml` is applied unchanged, as every capture campaign needs, and running `up` again without it switches export off.

**Service names.** Infralume drops a resource without `service.name` ([01 §3.9](engines/01-infralume.md#39-otlp--canonical-converter-o-07)), and `kubelet_stats` and `file_log` set none. So in the metrics and logs pipelines `transform/service_name`, after `k8s_attributes`, names an app pod's resources after its deployment, as OB's own `OTEL_SERVICE_NAME` names its spans. Pods outside `veyllab-app` stay unnamed and are dropped (#43).

### 3.4 Chaos Mesh 2.8.7

```sh
# as run by lab/up.py (every helm and kubectl call names the context kind-veyllab)
helm repo add chaos-mesh https://charts.chaos-mesh.org --force-update
helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh --namespace chaos-mesh --create-namespace \
  --version 2.8.7 --values lab/ob/chaos-mesh-values.yaml --wait --timeout 900s
```

Helm is the recommended install (the `install.sh` script is deprecated); the chart defaults to the Docker runtime, so `chaos-mesh-values.yaml` sets `chaosDaemon.runtime=containerd` and `socketPath=/run/containerd/containerd.sock` for kind; the chart sets no resource requests, so its footprint is unmeasured ([bt §Q3][bt-q3]). The values file also turns the dashboard off and runs one controller instead of three, to save memory. StressChaos and NetworkChaos work inside kind on Docker Desktop for Windows: X-02 captured F01 and F04 on 2026-11-09 ([ADR 20261109-cl-lab-ob-profile](adr/20261109-cl-lab-ob-profile.md)). The Helm wait is 15 min because the first image pull took more than 5.

## 4. Profile `otel`: OpenTelemetry Demo 3.1.0 on Compose

**Built for v1.0.0, without faults** ([ADR 20261129-ak-lab-otel-profile](adr/20261129-ak-lab-otel-profile.md)). The pieces are start and stop, the Collector capture and the mutual exclusion. They were checked live once (see "Live check" below). 07 §1.1 cut item 5 cut this profile for v1.0, and the lead reversed the cut for the v1.0.0 code (#679). Its faults are not built: flag flips, `netem` through a helper container, `docker update`, kill and pause, F10, and the orchestrator's change records (§7). So plan files still accept only `profile: ob`, and `lab/campaign.py` runs only on `ob`.

```sh
uv run python lab/up.py --profile otel [--dry-run]     # start (only docker is needed)
uv run python lab/up.py --profile otel --down          # stop; removes containers, network, volumes
uv run python lab/up.py --vendor --profile otel        # re-vendor the pinned files (committed already)
```

- **Vendored files.** `lab/otel/pins.yaml` pins tag 3.1.0 to commit `dedc0178918e260823323b8d95005a8cb924b007` (GitHub refs API, 2026-11-29).
  - `--vendor --profile otel` downloads the tag archive and refuses it unless its git-archive comment names that commit.
  - It writes only the 7 files Compose reads at run time into `lab/otel/upstream/`, with `SHA256SUMS`: `LICENSE`, `compose.yaml`, `otel-config.yml`, `src/flagd/demo.flagd.json`, `src/otel-collector/otelcol-config.yml`, `src/postgresql/init.sql`, and `.env` saved as `demo.env`, because AGENTS.md §4.6 keeps every `.env` out of git.
  - `up` refuses on a hash mismatch. Nothing is built from source (`--no-build`): every image is pulled.
- **What runs.** Only the demo's core file `compose.yaml`: 20 containers, which are the app services, the Locust load generator, flagd and its UI, valkey, postgres, the telemetry docs and the Collector.
  - In 3.1.0, Kafka, accounting and fraud detection live in `compose.full.yaml`. Jaeger, Prometheus, OpenSearch and Grafana moved to `compose.observability.yaml`, which 3.1.0's `make start-minimal` also loads.
  - The lab loads neither. Captures use the file exporter (§3.3), which saves the stack's 2,664 MB of limits (§5).
  - `make` is not needed (it is not installed on the lab laptop). `lab/up.py` runs the `docker compose` command itself, the equivalent of the Makefile's `start-minimal-no-o11y` with the overlay in place of `compose.extras.yaml`.
- **Project.** The Compose project name is confirmed as `opentelemetry-demo`: `docker compose ls` lists it under that name. Every call passes `--project-name opentelemetry-demo`, `--project-directory lab/otel/upstream`, `--env-file upstream/demo.env --env-file lab/otel/veyllab.env` and both `-f` files, so the lab never acts on another project.
- **Overlay** (`lab/otel/compose.veyllab.yaml`, plus `veyllab.env`):
  - **Images:** every image is pinned by digest. `DEMO_VERSION` and `IMAGE_VERSION` are set to `3.1.0`, because upstream 3.1.0 still says `latest` and `3.0.0`.
  - **Ports:** only `frontend-proxy` is published, at `127.0.0.1:8080`, as `ob`'s frontend is. Upstream publishes every service port on all interfaces; the overlay resets them with `!reset`.
  - **Load:** browser users are off (`LOCUST_BROWSER_TRAFFIC_ENABLED=false`; they are why the load generator has a 1.5 GB limit, [bt §Q4][bt-q4]). `LOCUST_USERS=10`, `ob`'s default load (§3.2), is chosen a priori.
  - **Flags:** flagd and flagd-ui mount a copy of the flag file under `lab/captures/otel/flagd/`. Every `up` copies it fresh, so all flags start at their defaults and the vendored file never changes. flagd-ui 3.1.0 has a scheduler that flips random flags. It runs only when started from the UI, and the lab never starts it.
  - **Spool:** the Collector mounts `lab/captures/otel/spool/` (git-ignored) at `/veyllab/spool`.
- **Collector.** The profile runs the demo's own contrib 0.159.0, with its 400 MB limit and `GOMEMLIMIT=160MiB`. `lab/otel/collector-extras.yaml` is loaded through the demo's extras seam (the second `--config`). The Collector merges maps but replaces lists, so each pipeline repeats the upstream processors before the lab's own. The layer:
  - adds `ob`'s three file exporters (same paths, format and rotation), so a capture is `otlp/{traces,metrics,logs}.jsonl`, the §9 layout;
  - drops the `debug` exporter;
  - drops the `host_metrics` receiver: its series name no service, and its `system.paging.faults` hits the deny-list;
  - names a `docker_stats` resource after its container (`transform/service_name`, as `ob` does #43);
  - adds `filter/scrub` and `transform/scrub` (§11).
- **Capture boundaries** (`vlab.compose.start_capture` and `stop_and_collect`). `docker stop otel-collector` flushes the file exporters. Then the host spool is emptied, or copied to `<capture>/otlp/`, and `docker start otel-collector` restarts the Collector. `vlab.compose.versions` records Docker, Compose and every project image with its repo digest, for `orchestrator.json`.
- **Mutual exclusion.**
  - `--profile otel` refuses while the kind node container `veyllab-control-plane` exists. It checks with `docker ps --all`, so kind need not be installed.
  - `--profile ob` refuses while `docker compose ls` lists `opentelemetry-demo`.
  - `--live-export` is `ob` only.
- **Faults (design, not built):**
  - flagd flags (UI at `http://127.0.0.1:8080/feature`) for application faults; 3.1.0 has 18 flag keys;
  - network faults through a helper container that joins the target's network namespace and runs `tc netem` (the Pumba `--tc-image` pattern; Pumba itself states it does not support Windows, [bt §Q3][bt-q3]);
  - config regressions through `docker update` of CPU or memory limits.

  CPU hogs are not offered on this profile in v0.1. 3.1.0's load generator is Locust, as its image and `LOCUST_*` settings show, although the live flag docs mention k6 ([bt §Q3][bt-q3]).

**Live check, 2026-11-29.** One Windows 11 laptop, Docker Desktop 29.8.2 (VM memory 7.6 GiB), Compose 5.6.0, no kind cluster:

- **Pull and start:** `docker compose pull` of the 20 images took 3 min 48 s (first pull). With the images present, `lab/up.py --profile otel` had all 20 containers up in 37 s: 17 healthy and 3 running with no health status (cart, flagd, otel-collector). The frontend answered HTTP 200 at `http://127.0.0.1:8080/`, and no other port was published.
- **Capture:** a 90 s capture through `start_capture` and `stop_and_collect` gave `traces.jsonl`, `metrics.jsonl` and `logs.jsonl` of 2.6, 2.1 and 1.4 MB. `veyltrace_infralume.otlp` converted them to 2,606 span rows from 15 services, 3,057 metric rows from 17 and 1,163 log rows from 13, with no rows or attributes dropped.
- **Leakage:** the first capture showed flag keys and tells that the earlier §11 rules missed. Examples:
  - OFREP client spans from the load generator whose `http.url` names the flag;
  - log records with `feature_flag_key`;
  - the demo's span attribute `demo.feature_flag.recommendation_cache`;
  - OpenFeature `feature_flag.evaluation_*` metrics and `*.feature_flag.evaluated` log events;
  - the Collector's self-logs quoting its scrub statements;
  - `system.paging.faults`.

  The §11 rules now cover them all. The final capture had no deny-list hit and none of the 18 flag keys.
- **Memory:** one `docker stats` sample about 5 min after start showed 1,163 MiB for the 20 containers. The largest were ad (276 MiB), flagd-ui (177 MiB) and frontend (133 MiB); the load generator used 84 MiB.
- **Mutual exclusion:** `--profile otel` refused while a stand-in container named `veyllab-control-plane` existed. While the demo ran, `ob`'s check saw the project.
- **Down:** `--down` removed every container and the network in 16 s.
- **Not checked:** any fault, a campaign case, and packaging a capture with `lab/package.py`, which needs a campaign's `orchestrator.json`.

## 5. Memory budget

Values are sourced where a source is given; everything else is an *estimate* to be replaced by `docker stats` and `kubectl top` measurements at X-02.

| Component | `ob` profile | `otel` profile | Source |
|---|---|---|---|
| Windows + Docker Desktop VM overhead | 4–6 GB | 4–6 GB | *estimate* (unsourced in the notes) |
| kind node (control plane) | 1–2 GB | — | *estimate*, inferred from the K3s 2 GB server minimum |
| Application | 1,368 MiB requests / 2,286 MiB limits | ≈ 3 GB minimal mode; core limits 4,155 MB; measured: 1,163 MiB for all 20 core containers, Collector and load generator included (one `docker stats` sample, 2026-11-29, §4) | [bt §Q3][bt-q3]; §4 |
| Load generator | inside the OB figures | 1,500 MB limit with browser traffic; 84 MiB measured without it (10 users, one sample) | [bt §Q4][bt-q4]; §4 |
| Collector | 512 MiB limit | 400 MB demo limit | [sm §A1][sm-a1], [bt §Q4][bt-q4] |
| Demo observability (Jaeger 1.2 GB, OpenSearch 1 GB, Prometheus 200 MB, Grafana 175 MB) | not run | not run (2,664 MB limits saved; captures use the file exporter, §4) | [bt §Q3][bt-q3] |
| Chaos Mesh | unmeasured; *estimate* 0.3–0.6 GB | — | chart sets no resources |
| Gateway + DuckDB | 2–3 GB | 2–3 GB | *estimate* ([sm §A2][sm-a2]) |
| Qwen3.5-9B Q4 + KV cache | 6–7 GB | 6–7 GB | *estimate* ([report][rep-16gb]) |

Inside WSL2, the `ob` lab plus the gateway comes to roughly 5–8.5 GB (*estimate*), which fits a 12 GB VM. Adding the 9B model on the same laptop likely exceeds 16 GB, so the single-laptop demo runs with `--ai off` or the 4B model; an AI-on demo with the 9B model uses the split demo (model on a second laptop) or the cassette demo ([02 §10](02-architecture.md#10-deployment-shapes)). Collection campaigns run without any LLM.

## 6. Fault catalog

Parameters are a priori defaults with two severity levels; every value used is written into `injection_json` and published (the gap RCAEval left open, [bt §Q3][bt-q3]). Duration is the 10-minute fault window unless stated. `fault_class` uses 03's closed vocabulary; `indicator` uses 03's `family` vocabulary.

| ID | Fault | `fault_class` / `indicator` | Tool (`ob` / `otel`) | Parameters (L1 / L2) | Expected signals | To verify |
|---|---|---|---|---|---|---|
| F01 | CPU hog | `cpu` / `cpu` | StressChaos cpu / — | 2 workers at 80% / 100% load | target CPU and self-time up; caller latency up | — |
| F02 | Memory pressure / leak | `mem` / `mem` | StressChaos memory / flags `emailMemoryLeak`, `recommendationCacheFailure` | 256 MB / 512 MB (may hit the limit and OOM-kill) | memory up; restarts; latency up | — |
| F03 | Disk I/O latency | `disk` / `disk` | IOChaos latency on `redis-cart`'s `/data` volume (the only OB volume) / — | 100 ms / 500 ms, all operations | I/O latency on `redis-cart`; cart latency up | verified live 2026-11-29 once the overlay made redis-cart's root writable (§3.2, §14.1); redis writes `/data` only when it snapshots, so the SLI may not move (no impact at L2 in §14.1) |
| F04 | Network delay | `delay` / `latency` | NetworkChaos delay / netns `tc netem delay` | 200 ms / 1,000 ms, jitter 10% | edge latency into the target; caller latency; edge gap | netem on WSL2 (§2.2) |
| F05 | Packet loss | `loss` / `net` | NetworkChaos loss / netem loss | 10% / 50% (AIOpsLab used 99%) | retries, errors, latency tails | netem |
| F06 | Pod kill | `availability` / `errors` | PodChaos pod-kill / `docker kill` with restart policy | one kill / kill every 120 s | brief silence, restart events, caller errors | — |
| F07 | Container restart | `availability` / `errors` | PodChaos container-kill / `docker restart` | one / every 120 s | restart events, brief silence | — |
| F08 | Pod failure | `availability` / `errors` | PodChaos pod-failure / `docker pause` | 200 s (AIOpsLab default) / 600 s | target silent; caller errors | — |
| F09 | HTTP / gRPC error injection | `error` / `errors` | HTTPChaos abort on the frontend HTTP server (port 8080) / flags `paymentFailure`, `cartFailure`, `adFailure`, `productCatalogFailure` | abort on the cart routes `/cart*` / on every route (HTTPChaos has no request percentage, so the 10% / 50% levels became route coverage); flag variants | fewer frontend server spans (an aborted request never reaches the app); errors at the client | does not inject on Docker Desktop's WSL2 kernel 6.18.58.1, which lacks legacy ebtables (§14.1); HTTPChaos on OB's gRPC services is not expected to work, so they are not targets |
| F10 | Exception via feature flag | `exception` / `errors` | — / flags whose effect is a thrown exception | flag on | exception records in logs or span events | per-flag mapping at X-06 (`error` if no exception record appears) |
| F11 | Config change regression | `config` / `cpu` or `errors` | `kubectl set resources` (CPU limit cut, default) or `kubectl patch service` `targetPort` (`variant: target-port`, AIOpsLab) / `docker update` limits | limit ÷ 4 / ÷ 10; targetPort + 1 (one level) | rollout event, then throttling and latency, or connection errors | the Service patch makes no change record (`k8s_objects` watches Deployments and Events only) |
| F12 | Bad deploy (image change) | `error` or `delay` (by patch) / `errors` or `latency` | `kubectl set image` to a locally built one-line variant of the vendored `productcatalogservice` image (`lab/ob/variants/`, `kind load docker-image`) / Compose image swap | `latency`: `EXTRA_LATENCY` 200 ms / 1 s; `empty-catalog`: an empty product catalog (one level) | deploy event, onset after rollout | that the image honours `EXTRA_LATENCY` and reads its catalog from its working directory; a start-up log line naming the latency would be a tell to drop at packaging |
| F13 | Dependency (DB/cache) slowdown | `dependency` / `latency` | NetworkChaos delay (default) or StressChaos cpu (`variant: stress`) on `redis-cart` / flags `productCatalogLockContention`, `kafkaQueueProblems` | as F04 / F01 | callers of the datastore slow; datastore signals | — |
| F14 | No fault | — (`is_no_fault = true`) | none | — | none (control) | implemented (X-11): no target, same phases; key with null times and `injection_json` (03 §13.1, as synth-05), reference time in `orchestrator.json` |
| F15 | Multi-fault | per root | plan entry with two `roots`: two of F01, F04, F05 on two different services, the second `offset_s` after the first (60 s in the full grid), both until the window ends | L1 each | both patterns | — |
| F16 | Benign noise | — (added to another case) | `noise: true` on a 10-user entry: the load generator scaled from 1 to 3 replicas (30 users) for 2 min inside the baseline, ending ≥ 60 s before `t_inject` | — | transient traffic change, two `scale` records on `loadgenerator` (03 §1 `event_kind`), no SLI breach expected | — |

**Implemented** (`lab/vlab/faults.py`, `plan.py`, `variants.py`, `flags.py`; X-06 [ADR 20261109-cl-lab-catalog-packager](adr/20261109-cl-lab-catalog-packager.md), completed for v1.0 in [ADR 20261129-ak-lab-catalog-completion](adr/20261129-ak-lab-catalog-completion.md)):

- **Built faults.** F01–F09, F11–F13 as catalog entries; F14, F15 and F16 as plan features. The v1.0 additions (F03, F09, F11 `target-port`, F12, F13 `stress`, the F15/F16/decoy plan features and the namespace recreate) are checked by unit tests and dry runs. Of these, F03 and the F16 spike ran live once (§14.1). F09 cannot inject on the lead's laptop. The others have not run on a cluster yet.
- **Indicator column.** The column above uses `family` names; answer keys use the 03 §1 `indicator` vocabulary: `errors` → `error`; F05's `net` → `latency` (the pre-registered mapping of 04 §7); F03's `disk` → `diskio`.
- **Mode.** Keys carry `mode` by mechanism:
  - `resource`: F01–F03;
  - `network`: F04, F05, F09;
  - `change`: F11, F12;
  - `dependency`: F13;
  - null: F06–F08.
- **Variants.** Plan key `variant`; the first one listed is the default:
  - F11: `cpu-limit` or `target-port`;
  - F12: `latency` or `empty-catalog`;
  - F13: `delay` or `stress`.
- **As built:**
  - F02 uses 1 worker.
  - L2 kills (F06, F07) apply one PodChaos at `t_inject` and repeat it through a Chaos Mesh `Schedule` (`@every 120s`).
  - F08's duration is capped by the fault window.
  - F11's CPU cut also cuts the request when needed; both are restored from the vendored manifest, as is the `target-port` value.
  - F12 images are built once per campaign at setup, tagged `veyllab/productcatalogservice:r-<hash8>` (a hash of the build context and arguments), and reverted to the vendored name@digest.
  - F14 is a plan entry with no target or severity.
- **Unverified.** Nothing added for v1.0 has run on a live cluster yet. The "To verify" column lists what the first run of `lab/plans/v1-catalog.yaml` must check.
- **F10** needs the `otel` profile's faults, which are not built (§4). `vlab.flags` fixes how its cases will be labelled: `exception` if the target recorded an exception span event or log record, else `error`. It also hashes flag keys for change records (§7). No flag is assumed to throw.

**Live demo fault.** `lab/demo/f04-currencyservice-l1.yaml` is the NetworkChaos `vl-demo-f04`: F04 L1 (200 ms, 20 ms jitter) on `currencyservice` for 600 s, exactly what `injection()` builds for that entry; `lab/tests/test_demo_manifest.py` keeps the two equal ([06-live-demo](06-live-demo.md)).

**Targets.** OB targets:

- the 10 application services, for every fault except F03, F09, F12 and F13;
- `redis-cart`, for F03 and F13;
- only `frontend` for F09, and only `productcatalogservice` for F12;
- never `loadgenerator`.

Grids (`lab/vlab/plan_gen.py`, `lab/make_plan.py --grid`, a priori; [ADR 20261110-cl-lab-validation](adr/20261110-cl-lab-validation.md)):

- **`x11`** (default) is the grid the X-11 nights were dealt from, frozen by a hash test so that nights still to be dealt from an existing seed stay disjoint. It has:
  - 5 target services (`cartservice`, `checkoutservice`, `currencyservice`, `frontend`, `productcatalogservice`);
  - 8 fault types (F01, F02, F04–F08, F11), plus F13 on `redis-cart`;
  - 3 repetitions at L1, L2, L1: F02 and F07 always at L2, the third repetition at 30 users;
  - ⌈10%⌉ F14 controls.

  That makes 136 cases.
- **`full`** (for a later collection) adds, from the notes ([bt §Q5][bt-q5]):
  - every later fault and variant (a single-level variant repeats at L1);
  - 20 F15 cases (two of F01, F04, F05 on two grid services);
  - F16 noise on ≈ 10% of the 10-user cases;
  - a decoy with p_decoy = 0.5 per case (§7).

  With seed 1 that is 191 cases.

The seed shuffles the grid once; `lab/make_plan.py` deals it round-robin to laptops and cuts it into nights of 24. Collection beyond the demo captures was cut on 23 Nov ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md)) and was not done for v1.0.0; the grids and `lab/make_plan.py` are built.

## 7. Change events

**Real changes.** Every lab change is made through the platform so it shows up the way it would in production: `kubectl set image`, `set env`, `set resources`, `rollout restart`, `patch` (OB) and Compose image or limit updates (OTel). On `ob`, the Collector's `k8s_objects` receiver turns Deployment updates and Kubernetes events into log records ([stack_and_market §A4][sm-a4]). The packager (§10) moves these records out of the logs and into the capture's `events.jsonl` in `telemetry.events` shape ([03 §2.5](03-contracts.md#25-telemetryevents--key-t_ns-entity-kind)): `kind` ∈ `deploy | config | scale | restart | k8s_event`, `source_system = k8s`. Only the app namespace counts. A Deployment record is a change when `generation > observedGeneration`, the first per (deployment, generation); its kind comes from the latest `managedFields` update (`f:image` → `deploy`, `restartedAt` → `restart`, a change of `replicas` alone → `scale`, else `config`). Events from the capture window become `k8s_event`, or `restart` for reasons `Killing`, `BackOff`, `OOMKilling` ([ADR 20261109-cl-lab-catalog-packager](adr/20261109-cl-lab-catalog-packager.md)).

**Flag flips and Compose changes** (`otel` profile only; not built, §4) have no Kubernetes object. The orchestrator emits one OTLP log record per change to the Collector, with resource attribute `service.name = veyllab-orchestrator` and attributes `veyllab.change.kind`, `veyllab.change.entity`, `veyllab.change.detail` (canonical JSON). Flag keys are replaced by `sha256(flag_key)[:8]` so the change channel works but the name does not reveal the fault (`paymentFailure` would). The packager writes them to `events.jsonl` as `kind = flag | config | deploy`, `source_system = manual` (OQ-3).

**Decoy changes** (plan key `decoy`; the `full` grid sets it with probability `p_decoy` = 0.5, a priori). The orchestrator makes one benign change on a non-root service: `kubectl set env deploy/<svc> APP_REVISION=<n>`, a real rolling restart, recorded as `config`.

- **When.** At `t_inject` + `offset_s`, drawn uniformly in [−10 min, +2 min] and clipped to the plan's baseline and fault phases.
- **What is drawn.** `decoy: true` draws the service, the offset and `<n>` in `vlab.plan` from the plan seed and the entry index, so a plan file fully determines its changes. `decoy: {target, offset_s}` fixes them.
- **Undo.** The variable is removed after export.
- **Not built.** The image re-tag alternative: it needs a second image per service and adds nothing over a rolling restart.
- **Names** are neutral on purpose (no "decoy" token).
- **Answer key.** When a case has any planted change (a decoy, the F16 spike, or a root that is itself a change), `answer_key.decoy_changes_json` lists them all as `[{t_ns, entity, kind, is_true}]`, with the kinds the packager gives the same changes in `events.jsonl`: a decoy as `config`, each F16 scale step as `scale`. The root's own change is always included with `is_true = true`, with or without decoys: F11's CPU cut as `config`, F12's image as `deploy`. An F11 or F12 case without decoys therefore has a one-row list (bench scores it `decoy_present = false`). Otherwise the column stays null.

Real lab decoys complement bench's synthetic RCAEval-C decoys ([02 §6.4](02-architecture.md#64-causync--time-and-change)).

**Never a change event:** Chaos Mesh CRDs, chaos-daemon actions and their Kubernetes events. They are filtered in the Collector and again at packaging (§11).

## 8. Per-case protocol

### 8.1 Phases

The orchestrator `lab/campaign.py` executes a plan file `lab/plans/<plan>.yaml` (`profile`, `dataset`, `seed`, optional `durations_s` overrides, ordered `entries` of `fault`, `target`, `severity` (default L1), `variant`, `users` (10 or 30), `roots` (F15 only), `decoy` and `noise`). At setup it builds and loads the F12 images the plan uses and measures the reference p95 at each load profile of the plan (reset, warm-up, then the probes below). Then it runs these phases for each entry; `--dry-run` prints every command without touching a cluster, and `--cleanup` only removes leftover faults and re-applies the overlay. Committed plans: `x02-smoke.yaml`, `x06-catalog.yaml`, `v1-catalog.yaml` (each fault, variant and plan feature added for v1.0, once); `v1-live-smoke.yaml` (F03, F09 and one F16 spike, the short live check of §14.1); `lab/make_plan.py` writes night plans to `lab/captures/`. Each attempt ends `captured`, `reset_failed`, `baseline_unrecovered`, `inject_failed`, `host_suspended` (the host slept mid-phase; no key) or `case_failed`.

| Phase | Duration | Action |
|---|---|---|
| Reset | ≤ 5 min | delete leftover chaos CRDs; restore config, flags and images (re-apply the overlay; set the entry's `USERS`); `kubectl rollout restart` every app Deployment (every 10th case of a campaign instead deletes the namespace and re-applies the overlay); wait for every rollout (300 s each), else mark `reset_failed` and skip |
| Warm-up | 3 min | traffic on; not part of the capture's baseline |
| Baseline check | ≈ 0.5 min | 30 HTTP probes of a product page 1 s apart (steady, unlike the home page: §8.2): p95 latency ≤ 1.5 × the reference p95 of the same load profile measured at setup, or ≤ 10 ms above it if that is more, and ≤ 1% failed (a priori); client-side probes, because the spool belongs to the capture; results go into the attempt log and `orchestrator.json`. On failure wait 2 min and retry once, else `baseline_unrecovered` |
| Baseline | 10 min | capture on (Collector scaled to 0, spool emptied, scaled to 1); the decoy change and the F16 spike at their offsets |
| Fault | 10 min | record host clock ns and kind node clock ns (`docker exec veyllab-control-plane date +%s%N`) for skew; inject at `t_inject`; F15's second root and a late decoy at their offsets |
| Recovery | 2 min | remove every root; keep capturing |
| Export | ≈ 1 min | scale the Collector to 0 (flushes the spool) and `docker cp` it out; write `orchestrator.json` (with the timeline of timed steps) and the answer key; run validation (F15 from its first root's `t_inject`); undo the decoy |

Total ≈ 25–30 min per case, matching the ≈ 25 min the notes assume ([bt §Q5][bt-q5]). The capture holds 10 minutes before the fault, while [02 §5.1](02-architecture.md#51-alert-time-and-windows) defines an 18-minute baseline window; core's alert step clamps the window to the available data and records `clamped = true` in `alert.json`, as it does for RCAEval cases with ~10–12 min before injection (OQ-4).

### 8.2 Validation rule

Keep a fault case only if user-facing impact is measurable, as the FSE'26 benchmark did (1,430 of 9,152 injections kept) ([bt §Q5][bt-q5]):

1. SLI series: the share of slow requests and the error rate of the entry service (`frontend`) in 30 s buckets, computed by lab code from the server spans of the capture, without Kubernetes' health probes. A request is **slow** when it takes longer than its own page's limit: `max(1.5 × p95, p95 + 10 ms)` of that page (method and path, all product pages as one) in the baseline. A page with fewer than 20 baseline requests has no limit and counts for errors only. Until 29 Dec 2026 the SLI was the p95 of all pages together, which breached on healthy traffic (#704, [ADR 20261229-ak-lab-page-slo](adr/20261229-ak-lab-page-slo.md)).
2. Baseline: median and MAD of each SLI over the baseline buckets, MAD floored at 1% of the median and at an absolute 1 percentage point (slow share) or 0.5 percentage points (error rate), because a clean baseline has median and MAD 0 (with k = 5: 5% of requests slow, or 2.5% failed); at least 6 baseline buckets (3 min), else the case is not validated (`insufficient_baseline`) (all a priori; [ADR 20261110-cl-lab-validation](adr/20261110-cl-lab-validation.md)).
3. Buckets are aligned to `t_inject` (for an F14 control: the reference time where a fault would start, recorded in the capture's `orchestrator.json`). Every bucket of the window is kept (silent baseline buckets do not count toward the baseline); a bucket after `t_inject` with no entry-service span is an outage and breaches both SLIs, and a run needs adjacent buckets. Keep if, within 5 minutes after `t_inject`, at least 2 consecutive buckets exceed `median + 5 × MAD` for either SLI (k = 5, N = 5 min: a priori).
4. No-fault cases are kept only if **no** such breach occurs (a clean control).
5. Every attempt, kept or not, is logged with its reason; acceptance rate is reported per fault type and system.

The campaign runs the rule at export and writes `validated` and `sli_impact_json` into the key and the attempt into `lab/captures/attempts.jsonl`; `uv run python lab/validate.py [--captures DIR] [ID …]` re-validates older captures.

### 8.3 Throughput

At ≈ 25 min per case, one laptop makes ≈ 57 attempts per 24 h, or ≈ 24 per 10-hour night; three laptops for six nights give ≈ 430 attempts (computed in [bt §Q5][bt-q5]). Bench runs compete for the same machines, so collection may get only alternate nights (≈ 215 attempts). The acceptance rate on laptops is unknown (FSE'26's 15.6% came from a harder cluster setup and may not transfer). Reaching 120 validated cases needs ≈ 28% acceptance with six full nights, or ≈ 56% with alternate nights (*estimates*). That target moves to v1.1 ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md)); on 22 Nov 8 captures were kept. Daily counts go into the standup (X-11): `uv run python lab/report.py` (today), `--date YYYY-MM-DD` or `--all`.

## 9. Capture format

Rule: **no engine reads anything under `lab/`** ([02 §9](02-architecture.md#9-cross-cutting-rules), rule 3). Raw captures and answer keys therefore live under `lab/captures/` (git-ignored); only the packaged capture, which carries no answer, goes where Infralume can read it.

```
lab/captures/<capture_id>/                           raw capture (lab code only)
  otlp/{traces,metrics,logs}.jsonl  otlp/<signal>-<timestamp>.jsonl   Collector file exporters (active + rotated), OTLP JSON
  orchestrator.json                                  versions, digests, host spec, clock skew, file hashes
lab/captures/answer_keys/<capture_id>.json           answer key (lab and bench only)
lab/captures/attempts.jsonl                          every attempt with its validation result

${VEYLTRACE_DATA}/veyllab/<dataset>/<capture_id>/    packaged capture, read by Infralume's `veyllab` adapter
  otlp/traces.jsonl  otlp/metrics.jsonl  otlp/logs.jsonl          scrubbed, protobuf-JSON mapping
  events.jsonl                                       change records in telemetry.events shape
  oracle_alert.json                                  {"t_alert_ns": <published injection time>}
  capture.json                                       {"capture_id", "system"}
```

This is the layout the `veyllab` adapter reads ([engines/01 §3.3](engines/01-infralume.md), built for v1.0.0, #679): `uv run veyltrace diagnose --dataset veyllab-ob --case <case_id>` diagnoses a packaged capture. The adapter needs no index file, because the folder names are the opaque capture ids, and it opens only the four packaged names above. `capture_id` = 32 random hex chars (lab is not analysis code; randomness is fine) and carries no meaning; Infralume derives `case_id` = first 12 hex of SHA-256(`capture_id`) ([03 §1](03-contracts.md#1-how-contracts-work)). `oracle_alert.json` is the oracle-protocol hint ([02 §5.1](02-architecture.md#51-alert-time-and-windows)): Infralume passes it to core as `case_manifest.t_alert_hint_ns` with `hint_source = oracle`, exactly as RCAEval publishes its injection times; under the detected protocol Infralume leaves `t_alert_hint_ns` null with `hint_source = none` ([03 §2.1](03-contracts.md#21-case_manifestjson)), so the injection time never reaches engines. No other packaged file mentions a fault, target, flag or injection.

## 10. Packaging

`uv run python lab/package.py --dataset veyllab-ob --captures lab/captures/<id>…`:

1. Read the raw capture; drop records matched by the scrub rules (§11).
2. Move `k8s_objects` records from the logs into `events.jsonl` (§7). Orchestrator change records belong to the `otel` profile (not built, §4); their flag-key hash is `vlab.flags.hashed_flag`.
3. Write the scrubbed OTLP files, `oracle_alert.json` (the key's `t_inject_ns`; for F14 the reference time in `orchestrator.json`) and `capture.json`; host identity is replaced (§11).
4. Post-scan every packaged file and path for deny-listed tokens; a hit removes that capture's package, withholds its key and makes the run exit 1.
5. Merge the answer key into `${VEYLTRACE_DATA}/answer_keys/<dataset>.parquet`, the registry path of [03 §13.1](03-contracts.md#131-answer_key--key-case_id), keyed by `case_id`, through bench's `write_answer_keys` (core io: schema, unique `case_id`, refuses a git work tree; `--data-root` overrides `$VEYLTRACE_DATA`); bench loads it from there. Every key carries all 03 §13.1 columns, null where unknown.

**Release build** (X-14): `uv run python lab/release.py --dataset veyllab-ob [--version 1.0.0] [--date YYYY-MM-DD] [--url <record>] [ID …]` (code in `lab/vlab/release.py`). It builds a local staging folder, `lab/captures/release/<dataset>-<version>/` by default (git-ignored; an `--out` inside the work tree but outside `lab/captures/` is refused), and never uploads anything.

1. **Select.** Every answer key in `lab/captures/answer_keys/` of the dataset with `validated = true` (or the given capture or case ids). Each needs its packaged capture under `${VEYLTRACE_DATA}/veyllab/<dataset>/` (run `lab/package.py` first) and its `orchestrator.json`, else the run exits 2.
2. **Convert.** Each packaged OTLP file goes request by request through Infralume's converter library `veyltrace_infralume.otlp` (O-07; the lab does not parse OTLP itself) with the `infralume` section of `config/`; exact repeat rows across requests are dropped for unique-key tables (as the gateway's snapshot does). `events.jsonl` becomes `telemetry.events`. Every table is written through core io, so the files are the contract bytes of 03 §2.2–2.5 (zstd Parquet, canonical order).
3. **Leak scan.** Every string of the converted tables is matched against the §11 deny-list. A case that hits, or that does not convert, is left out with its answer key and reported, and the run exits 1.
4. **Assemble:**

```
<dataset>-<version>/
  cases/<case_id>/telemetry/{spans,metrics,logs,events}.parquet   canonical telemetry, no answer
  cases/<case_id>/case.json                                         {case_id, dataset, system}
  answer_keys/answer_key.parquet     03 §13.1 rows of the released cases (incl. validated, sli_impact_json)
  metadata/lab_metadata.parquet      per case: system, profile, users, clock_skew_ns, durations_json,
                                     host_json, versions_json, baseline_check_json
  code/lab/…                         lab scripts, vlab/, ob/ (pins, kind, Helm values, Collector, overlay,
                                     vendored OB manifest, variants), plans/ (Apache-2.0)
  croissant.json  DATASHEET.md  NOTICE  LICENSE  LICENSE-DATA.md  THIRD_PARTY_LICENSES.md
  MANIFEST.json                      every other file with SHA-256 and size, status, blockers, provenance
```

`lab_metadata.parquet` is a release file, not a 03 contract; engines never read it. Its clock column is the skew only, because the raw host and node clock readings are taken at injection. `MANIFEST.json` records the Infralume version, the SHA-256 of its config section and the code commit, so the same inputs rebuild the same bytes (tested). Its `status` is `draft` and `publishable` false while any blocker holds: fewer than 120 released cases (FR-33), no hosting `--url`, or a case left out.

## 11. Answer keys and leakage

**Answer keys** follow [03 §13.1](03-contracts.md#131-answer_key--key-case_id): `case_id`, `dataset`, `system` (`ob`), `is_no_fault`, `root_service`, `root_component` (container), `fault_class`, `fault_label` (the F-id), `indicator`, `mode`, `t_inject_ns`, `t_end_ns`, `injection_json` (`{fault_id, tool, tool_version, params, severity, seed}`; `params` also holds the applied Chaos Mesh specs or kubectl arguments), `extra_roots_json` (F15: the second root as `[{root_service, root_component, fault_class, fault_label, indicator, mode, t_inject_ns, t_end_ns}]`; the key's own root columns are the first root, with `fault_label = F15`), `decoy_changes_json`, `validated` (the §8.2 rule passed) and `sli_impact_json` (measured entry-service SLI change). An F14 key has null root columns, times and `injection_json`. Keys are written by the orchestrator under `lab/captures/answer_keys/`, never into a capture folder, and read only by lab and bench code ([AGENTS.md §4.5](../AGENTS.md)).

**Leakage scrubbing (P7)**, applied in the Collector (`filter/scrub`, `transform/scrub`), again at packaging, and a third time by Infralume at ingest:

| Source of leakage | Rule |
|---|---|
| OpenFeature evaluation attributes | drop `feature_flag.*` ([bt §Q3][bt-q3]; inference to verify on real telemetry) |
| flagd | drop all telemetry with `service.name` = flagd; on `otel` also flagd-ui, the Collector's own telemetry, every span or data point that calls flagd (`rpc.service flagd.*`, peer `flagd`, a URL to `//flagd`: OFREP URLs name the flag), `*feature_flag*` log events and metrics, and every attribute key containing `feature_flag` (`lab/otel/collector-extras.yaml`, found on the first live capture, §4) |
| Chaos Mesh | drop telemetry from the `chaos-mesh` namespace, events whose source is a chaos controller, labels and annotations `chaos-mesh.org/*`; at packaging also every log record whose body hits the deny-list (kube-apiserver naming a chaos CRD) and the pod-failure placeholder image `google-containers/pause` |
| Change records | flag keys hashed; neutral image tags (`veyllab/<svc>:r-<hash8>`) and env names |
| Tokens | deny-list post-scan (`lab/vlab/package.py`): `chaos` and `feature_flag` anywhere (so every `*Chaos` CRD kind), `google-containers/pause`, and at word starts `stress-ng`, `netem`, `inject`, `fault`, `decoy` and the 8 flag keys named in §6; the full OTel Demo flag list (18 keys in 3.1.0's `demo.flagd.json`) comes with the `otel` fault catalog |
| Host identity | replace the Windows user name, host name and LAN IPs with `veyllab-user`, `veyllab-host`, `192.0.2.1` |
| Folder names | opaque `capture_id`; `case_id` derived from it |

## 12. Dataset release plan

**Built for v1.0.0, not published.** `lab/release.py` (§10) writes every file below. The dataset itself is not released: the validated-case target is not met (8 kept on 22 Nov), so every build is a draft, and publishing (Zenodo, Hugging Face mirror) stays a manual lead step. VeylLab results cannot enter the paper either way, because the numbers are frozen at `results-v1`.

| Item | Plan |
|---|---|
| Name and ids | VeylLab; datasets `veyllab-ob`, `veyllab-otel` (no `otel` captures yet: its faults are not built, §4) ([03 §2.1](03-contracts.md#21-case_manifestjson)) |
| Content | canonical Parquet (zstd) per case; answer keys and lab metadata in separate files; injector scripts, plan files, kind/Helm/Compose files and image digests; per-case outputs of every baseline (none of 23 audited RCA papers released per-case outputs, [bt §Q2][bt-q2]; not in the build: no bench run on VeylLab exists) |
| Licence | data CC BY 4.0; code Apache-2.0 (the repo licence) |
| Metadata | `croissant.json`: Croissant 1.0 JSON-LD (`conformsTo` Croissant 1.0 and RAI 1.0) with the required dataset properties, one `cr:FileSet` per telemetry table, `cr:FileObject`s with SHA-256 for the answer key and lab metadata, a `cr:RecordSet` per table built from the contract schemas and the metadata schema, and all 20 properties of the RAI 1.0 table filled from the protocol and the build's counts; `url` and `contentUrl` stay empty or relative until the hosting record exists. Run the venue's Croissant checker before a submission (NeurIPS 2026 E&D flags submissions without the RAI fields). `DATASHEET.md` follows the question groups of Datasheets for Datasets and states the laptop threats (host contention, Docker Desktop VM, single-node kind, clock skew, with the measured skew) ([bt §Q2][bt-q2]) |
| Hosting | Zenodo DOI (artifact) plus a Hugging Face mirror |
| Size | ≈ 10–20 MB per case, so ≈ 1.2–2.4 GB for 120 cases (*estimate* from RCAEval RE2 per-case sizes, [bt §Q5][bt-q5]) |
| Targets | ≥ 120 validated cases (02 §12 default), mainly `ob`; not reached (8 kept on 22 Nov), so the build stays a draft (X-14, [07 §1.1](07-roadmap.md#11-cut-list-if-a-milestone-slips-by--1-day)). Later: ≈ 300 cases, the threshold for a separate dataset submission ([07 §8](07-roadmap.md#8-after-the-month)) |
| Statistics note | with ≈ 30% discordant pairs, ≈ 90 cases detect ≈ 14-point differences and ≈ 270 detect ≈ 7 points ([bt §Q5][bt-q5]) |

**Licences of third-party software.** Each was read from the project's LICENSE file at the pinned tag through the GitHub licence API on 2026-11-29; the table is `vlab.release.THIRD_PARTY`, which writes `THIRD_PARTY_LICENSES.md` and `NOTICE`:

| Software | Licence | Checked | In the release |
|---|---|---|---|
| Online Boutique v0.10.7 | Apache-2.0 | LICENSE at tag v0.10.7 | recordings; vendored manifest in `code/` |
| OpenTelemetry Demo 3.1.0 | Apache-2.0 | LICENSE at tag 3.1.0 | named in NOTICE; recordings only if otel cases exist |
| Chaos Mesh 2.8.7 | Apache-2.0 | LICENSE at tag v2.8.7 | Helm values only |
| OTel Collector contrib 0.164.0 (`ob`) | Apache-2.0 | LICENSE at tag v0.164.0 (and collector-releases v0.164.0) | Collector config only |
| OTel Collector contrib 0.159.0 (`otel`, the demo's pin) | Apache-2.0 | LICENSE at tag v0.159.0 (and collector-releases v0.159.0) | named in NOTICE only if otel cases exist |
| Locust (inside OB's loadgenerator image) | MIT | LICENSE at the default branch; bundled version not checked | not redistributed |
| k6 | AGPL-3.0 | — | not used by the lab |

**Ethics.** Traffic is synthetic; no real users are involved. Telemetry contains demo product names and generated orders only. The release redistributes recordings and our own scripts; vendored manifests keep their licence headers and a NOTICE names Online Boutique and the OpenTelemetry Demo as the systems under test.

## 13. Lab tests

- Plan generator: same seed → identical plan; grid balance per (service, fault); disjoint laptop shares; every night is a valid plan.
- `lab/campaign.py --dry-run` and `lab/up.py --dry-run`: print every command, touch no cluster; `--live-export` adds only the exporter.
- Packager on a tiny synthetic OTLP capture that `lab/tests/test_package.py` writes to a temporary folder (no committed fixtures).
- Leak scan: `feature_flag.*` attributes and a kube-apiserver line naming a chaos CRD are scrubbed; planted tokens that survive scrubbing (a flag name, `stress-ng`, the pause image) must fail packaging.
- Answer keys: test that no answer-key file is ever written under a capture or case folder.
- Validation rule: unit tests with synthetic SLI series (breach, no breach, no-fault control).
- Catalog completion (`test_catalog_completion.py`): the manifest or kubectl arguments of F03, F09, F11 `target-port`, F12 and F13 `stress`; neutral F12 tags against the deny-list; F15, F16 and decoy plans; the frozen `x11` grid hash and the `full` grid's shares.
- Protocol (`test_campaign_protocol.py`): the SLI baseline check and its retry, the 10th-case namespace recreate, and an F15 + decoy + noise case end to end on a fake cluster (command order, `extra_roots_json`, `decoy_changes_json`); `v1-catalog.yaml` and `v1-live-smoke.yaml` dry-run.
- F10 labelling and the timed probe (`test_flags_and_probe.py`).
- Live-check fixes (`test_live_check_fixes.py`): the campaign waits for `AllInjected` on every chaos object except a Schedule, and a fault that never injects ends `inject_failed` with no key; every chaos revert has a delete timeout; an object Chaos Mesh cannot recover has its finalizers removed, so the case ends `case_failed` instead of hanging; redis-cart's root is writable in the overlay.
- `otel` profile (`test_otel_profile.py`): the committed files match `SHA256SUMS` and no `.env` is committed; vendoring from a synthetic tag archive (listed files only, rename, refused for another commit or a path outside it); every upstream service pinned by digest at the tag; only the frontend published, on loopback; the spool and flag-file mounts; the Collector layer keeps upstream processors and uses `ob`'s file exporters; the scrub rules; `up`/`down` dry runs; refusal while the kind node exists, when files are unvendored and with `--live-export`; `ob` refusing while the project runs; capture start/collect on a fake runner; recorded versions.
- Release build (`test_release.py`), on synthetic captures packaged by the real packager in a temporary folder: the layout with answer keys only under `answer_keys/`; telemetry files read back as their contracts, with a span sent twice kept once; `MANIFEST.json` hashes every file; Croissant core and RAI fields, FileObject hashes and RecordSet columns; datasheet threats and counts, NOTICE and licences; two builds give the same manifest; a planted flag name leaves its case out (exit 1); an output inside the work tree, a foreign folder, no selected case and an unpackaged case are refused.

## 14. Tasks and milestones

| ID | Scope | Milestone |
|---|---|---|
| L-01 | `.wslconfig`, netem check, `docs/team/<initials>.md` | M0, 3 Nov |
| X-02 | `ob` profile: kind, OB, Collector, Chaos Mesh; one CPU (F01) and one delay (F04) fault captured with answer keys | M1, 8 Nov |
| X-06 | catalog automation (≥ 8 fault types), load profiles, packager, answer keys; `otel` profile cut (07 §1.1 item 5); its up/down and capture are built for v1.0.0 (§4), its faults are open | M2, 15 Nov; `otel` v1.0.0 |
| X-11 | overnight collection on all laptops, validation rule, daily counts; only the live-demo captures exist, no result uses them, and the ≥ 120 target is open ([ADR 20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md), [ADR 20261129-ak-v1-complete-scope](adr/20261129-ak-v1-complete-scope.md)) | M3–M4 |
| X-14 | packaging, Croissant draft, release files: `lab/release.py` built for v1.0.0; publication waits for ≥ 120 validated cases | v1.0.0 (build); publication open |

### 14.1 Live validation note, 2026-11-29 (`ob`, catalog completion)

Goal: bring the `ob` profile up on the lead's laptop, run `x02-smoke.yaml` and `v1-live-smoke.yaml` (F03, F09 and an F16 spike, once each) with validation, then tear down. This is a lab check only; no number here feeds the paper.

F03 runs at L2 (500 ms) in the smoke plan, and it may still fail validation (§8.2): redis writes `/data` only when it snapshots, so the cart SLI may not move (§6). For F03 the smoke check passes when the IOChaos applies on the `emptyDir`, its delete succeeds and the capture is packaged; a `validated = false` key for F03 is an expected outcome there, not a pipeline failure. F09 and the F16 spike are the checks of the SLI path.

**Setup.** Docker Desktop 29.8.2 had 24 CPUs and 7.6 GiB for its VM (WSL kernel 6.18.58.1, no `.wslconfig`). That was enough for the default settings: the kind node used 2.3 GiB after `up`, so no lighter setting was needed. Two tools were installed to `C:\Users\Luikz\veyltrace-logs\tools\bin`, and that folder was put on `PATH` only for the lab commands:

- kind v0.33.0 (`kind-windows-amd64`, 10,844,160 bytes);
- Helm v3.22.1 (`helm-v3.22.1-windows-amd64.zip`, 19,122,096 bytes; now pinned in §2.3).

Both matched the `.sha256sum` files their projects publish. kubectl was Docker Desktop's client v1.36.1. The netem check of §2.2 passed in the kind node.

| Step | Result | Duration |
|---|---|---|
| `lab/up.py --profile ob` | exit 0; first start, every image pulled | 6 min 17 s |
| `x02-smoke.yaml` | exit 0; F01 and F04 captured and validated (`impact`) | 56 min 39 s |
| `v1-live-smoke.yaml` | exit 0, but F03 and F09 never injected (below), and F03's revert hung until it was cleared by hand | 2 h 4 min 42 s |
| F03 re-run with the fixes (a one-entry copy of the smoke plan's F03 entry) | exit 0; injected, removed, captured, `validated = false` (`no_impact`) | 30 min 31 s |
| `lab/package.py` on the four injected captures | exit 0 | 20 s + 26 s |
| `lab/validate.py` | exit 0 | 3 s |
| `lab/up.py --profile ob --down` | exit 0; no kind cluster or context left (cached images stay in Docker) | 6 s |

| Case | Plan | Outcome | Case time | Smoke check |
|---|---|---|---|---|
| F01 L1 `productcatalogservice` | x02 | captured, validated | 26.2 min | pass |
| F04 L1 `currencyservice` | x02 | captured, validated | 26.2 min | pass |
| F03 L2 `redis-cart` | v1 | logged `captured` with a key, but the IOChaos never injected | 63.3 min (36 min of it the hung revert) | fail: lab bugs 1–3 below |
| F09 L1 `frontend` | v1 | logged `captured` and validated, but the HTTPChaos never injected | 28.3 min | blocked by the kernel (below) |
| F01 L1 + F16 spike | v1 | captured, validated; two `scale` records in `decoy_changes_json` | 28.9 min | pass |
| F03 L2 `redis-cart`, re-run | one-entry plan | `AllInjected` true, delete succeeded, captured and packaged, `validated = false` | 26.4 min (30.5 min with setup) | pass |

The setup reference p95 was 831 ms for the x02 run, which started right after the first `up`. The later setups gave 66 ms and 83 ms, and every baseline check measured 58–113 ms. A cold first reference therefore makes the baseline check lax for that campaign. This is not changed here; when it matters, measure the reference after one warm-up case.

**Lab bugs fixed (each with a test in `test_live_check_fixes.py`):**

1. **F03 could not inject.** redis-cart runs with upstream's `readOnlyRootFilesystem: true`, and Chaos Mesh's toda failed with "Read-only file system (os error 30)". The overlay now makes that one container's root writable (§3.2), and the re-run injected.
2. **The campaign keyed faults that never ran.** `kubectl apply` succeeds even when the daemon cannot inject. Worse, the failed HTTPChaos applies disturbed the frontend enough to pass §8.2 (`impact`) with no fault in place. The campaign now waits up to 60 s for `AllInjected` on each chaos object (not on a Schedule). A fault that never injects ends `inject_failed`, and no key is written.
3. **A stuck chaos object hung the campaign.** Chaos Mesh retries a failed apply forever and keeps its `chaos-mesh/records` finalizer, so the revert's `kubectl delete` waited 36 min. It was cleared by hand with a merge patch of `metadata.finalizers`. Chaos deletes now time out after 120 s. The campaign then removes the finalizers of what is left and ends the case `case_failed` with no key; the next reset restarts every pod.

**Blocked: F09 on this laptop.** HTTPChaos runs `ebtables-legacy -t broute` in the pod's network namespace. Docker Desktop's WSL2 kernel 6.18.58.1 has `CONFIG_BRIDGE_NF_EBTABLES=m` but not `CONFIG_BRIDGE_NF_EBTABLES_LEGACY`, so the broute table does not exist. Lab code cannot fix this. F09 needs a kernel with legacy ebtables (a custom WSL kernel or a Linux host); until then, leave F09 out of plans run on Docker Desktop.

The two captures that never injected (the first F03 and the F09) and their keys were moved out of `lab/captures/` into the log folder, so no release build can pick them up. Their attempt lines stay in `attempts.jsonl`. Still open: `v1-catalog.yaml` (F11 `target-port`, F12, F13 `stress`, F15 and the decoys) has not run live.

## 15. Open questions

| # | Question | Default |
|---|---|---|
| OQ-1 | CCR: `fault_class` has no class for crashes or unavailability (F06–F08) | *Resolved in 03 (2026-10-30):* `availability` added; F06–F08 use it |
| OQ-2 | CCR: `answer_key` has no fields for validation result or SLI impact | *Resolved in 03 (2026-10-30):* optional `validated` and `sli_impact_json` added ([03 §13.1](03-contracts.md#131-answer_key--key-case_id)) |
| OQ-3 | Packaged-capture layout and the `events.jsonl` mapping are agreed between two lanes but are not a 03 contract | Resolved for v1.0.0 (#679): the `veyllab` adapter reads the §9 layout unchanged, and its handmade fixture and tests (`packages/infralume/fixtures/handmade/veyllab/`) pin it, so no `veyllab_capture` contract is proposed; propose one only if the layout changes |
| OQ-4 | Lab baseline (10 min) is shorter than the 02 §5.1 baseline window (18 min) | keep 10 min (comparable to RCAEval's ~10–12 min); `alert.json` records `clamped = true`; move to 20 min if Anomara's onset error on lab cases is worse than on RE2 (costs ≈ 10 min per case) |
| OQ-5 | Does the demo laptop fit the lab, the gateway and the 9B model? | *Resolved in 02 §10 (2026-10-30):* lab + gateway ≈ 5–8.5 GB in WSL2 (*estimate*); the single-laptop demo runs with `--ai off` or the 4B model; the 9B model only on the split or cassette demo. Still measure at X-02 |
| OQ-6 | OB tracing variables, `k8sobjects` on kind, `kubeletstats` RBAC, HTTPChaos on gRPC, IOChaos targets, `extraMounts` path form on Docker Desktop | *Partly resolved at X-02* ([ADR 20261109-cl-lab-ob-profile](adr/20261109-cl-lab-ob-profile.md)): no `extraMounts` (spool copied with `docker cp`); spans from 6 OB services; `k8s_objects` change records work on kind. F09 uses HTTPChaos on the frontend only and F03 IOChaos on `redis-cart`'s `/data` ([ADR 20261129-ak-lab-catalog-completion](adr/20261129-ak-lab-catalog-completion.md)). On 2026-11-29 F03 injected once redis-cart's root was writable; F09 needs legacy ebtables, which the WSL2 kernel lacks (§14.1) |
| OQ-7 | Does `scripts/check.py --package lab` support a non-workspace folder? | *Resolved in 08 §3 (2026-10-30):* yes, it lints and tests `lab/` by path |
| OQ-8 | OTel Demo and Collector licences | *Resolved 2026-11-29:* both Apache-2.0 at the pinned tags (§12 table) |

[bt-q2]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/benchmarks_and_testbed.md#q2-evaluation-methodology-best-practice-metrics-statistics-cross-system-generalization-ablations-costlatency-llm-pitfalls-and-what-reviewers-expect
[bt-q3]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/benchmarks_and_testbed.md#q3-live-testbed-on-a-16-gb-windows-laptop-which-demo-systems-fit-which-fault-injection-tools-work-locally-and-how-do-rcaevalaiopslab-style-faults-reproduce
[bt-q4]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/benchmarks_and_testbed.md#q4-load-generation-and-telemetry-pipeline-on-a-laptop-locust-k6-otel-collector-prometheus-jaegertempo-loki-with-memory-footprints
[bt-q5]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/benchmarks_and_testbed.md#q5-how-can-a-3-person-team-produce-a-new-credible-labelled-dataset-as-a-paper-contribution-fault-catalog-case-count-ground-truth-release-format
[sm-a1]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a1-opentelemetry-in-2026-collector-distributions-otlp-ingestion-in-python-semantic-convention-stability-profiles-ebpf-obibeyla-minimal-footprint
[sm-a2]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a2-storage-and-query-for-a-single-node-analytical-rca-engine-16-gb-laptop
[sm-a4]: ../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/stack_and_market.md#a4-capturing-change-events-kubernetes-events-deployments-config-and-feature-flag-changes-git-commits
[rep-16gb]: ../reports/Veyltrace%20v2%20SOTA%20root%20cause%20analysis.md#online-boutique-and-the-opentelemetry-demo-fit-train-ticket-does-not
