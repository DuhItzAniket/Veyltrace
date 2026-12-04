# Live mode: diagnose your own system

> For anyone who wants Veyltrace to watch a running system. Applies to v1.0.1, from a checkout or the desktop app. Checked against the code on 4 Dec 2026 (#685). The lab's demo script and rehearsal runbook is a different page, [06-live-demo](../06-live-demo.md).

In live mode, your OpenTelemetry Collector sends traces, metrics and logs to the gateway's OTLP receiver, and the gateway keeps the last 30 minutes in memory. A diagnosis starts in one of two ways: the alert watcher sees an entry service break its latency or error SLO, or you click **Diagnose now**. The gateway then writes a snapshot of the buffer to disk, and the same pipeline that runs the benchmark cases diagnoses it. So every live verdict replays like an offline case.

```mermaid
flowchart LR
  S[Your services<br/>OpenTelemetry SDKs] --> C[OpenTelemetry Collector]
  C -- OTLP/HTTP --> R[Veyltrace OTLP receiver<br/>127.0.0.1:4319]
  R --> B[Buffer: last 30 min]
  B --> W[Alert watcher]
  B --> D[Diagnose now]
  W --> N[Snapshot on disk]
  D --> N
  N --> V[Run: verdict, card, receipt]
```

Read [§8 Limits](#8-limits-read-them-before-you-trust-a-live-verdict) before you act on a live verdict.

No live connection, or the problem already happened? Export the telemetry to files with the Collector's `file` exporter and [import it](import-telemetry.md) instead.

## 1. What you need

- **Veyltrace 1.0.1:** the desktop app, or a checkout with `uv sync --all-packages` and a built console (README, "From a checkout").
- **Traces from your services**, from OpenTelemetry SDKs or agents:
  - The alert watcher judges the entry services' spans.
  - Each service's latency and error signals also come from its spans.
  - Metrics (CPU, memory, runtime) and logs add evidence.
  - Every service needs a `service.name` ([§4](#4-service-names)).
- **Enough traffic on the entry services:** at least 5 requests in every 10 s, that is 0.5 requests per second. The watcher skips any 10 s bucket with fewer entry spans. Any service, entry or not, needs the same 5 spans per bucket for a latency point.
- **An OpenTelemetry Collector of the contrib distribution** (`otelcol-contrib`), because the config in [§3.2](#32-a-collector-config-to-paste) uses its transform and filter processors.
- **A data folder outside every git work tree:** `$VEYLTRACE_DATA`, by default `~/veyltrace-data`. Snapshots go to `<data folder>/live/<snapshot_id>/`. The gateway refuses a data folder inside a git work tree.
- **Room on the machine:**
  - The buffer is capped at 512 MiB of Arrow data (`live.buffer_max_mb`).
  - Measured in one trial (OpenTelemetry Demo 3.1.0, 10 simulated users, one Windows PC, Veyltrace 1.0.0):
    - the gateway's peak memory was 787 MiB over 3 hours;
    - it used about 0.36 of a CPU core on average (*estimate* from process CPU time);
    - a snapshot took about 2 MiB on disk and a run folder 2 to 2.5 MiB, and the data folder's cache grew by about 1.6 MiB per snapshot.
  - Measured in one re-test of Veyltrace 1.0.1 (same demo, load and PC, about 1.7 hours):
    - the gateway's peak memory was 653 MiB;
    - each diagnosis runs in its own analysis process, which used up to 230 MiB with the live profile ([§6](#6-livesystem-entry-services-and-the-live-profile)). Without the profile, one run grew to 2.7 GiB before it was stopped.

## 2. Turn live mode on

Edit the gateway's settings, then restart it.

| Where Veyltrace runs | File | Restart |
|---|---|---|
| A checkout | `config/gateway.yaml`, or `gateway.yaml` in a copy of `config/` that `VEYLTRACE_CONFIG_DIR` names | stop and start `uv run python -m veyltrace_gateway` |
| The desktop app | `<app data>/config/gateway.yaml`. `<app data>` is `%LOCALAPPDATA%\dev.veyltrace.console` on Windows, `~/Library/Application Support/dev.veyltrace.console` on macOS and `~/.local/share/dev.veyltrace.console` on Linux. **File > Open config folder** opens it | Engine > Restart engine |

When the desktop app updates, it replaces its config folder and keeps your edited copy as `config.previous-<version>-<commit>`. Set these keys again after an update.

Change these keys in the `live:` block. Leave the others as they are:

```yaml
live:
  enabled: true        # start the OTLP receiver and the alert watcher
  system: "other"      # your own system; the named demo systems are in section 6
  ai_modes: ["off"]    # [off, record] only if a local model runtime (Ollama) answers
```

- **`ai_modes`.** With `record`, every snapshot also queues an AI run. If no model answers, `GET /api/v1/health` reports `"status": "degraded"` with a `reason` that says why, and the header's health chip and its panel show that the AI model is offline. With `["off"]` the model is not needed, and an absent one leaves the status `ok`.
- **`otlp_host` and `otlp_port`.** The receiver listens on `live.otlp_host:live.otlp_port`, by default `127.0.0.1:4319`.
  - Keep `otlp_host` on loopback: the receiver has no authentication, so any other address stops start-up (exit 4), even with `--allow-lan`.
  - Change `otlp_port` only if the port is taken, and change the Collector's endpoint with it.

After the restart, check three things:
- `GET /api/v1/health` shows `"live": {"enabled": true, "receiving": false}` until data arrives.
- The console's Live page shows four tiles: Telemetry, Buffer, Alert watcher and Receiver.
- The header chip says "Gateway ok" ("Connected" in a narrow window), or "AI model offline (optional)" when no model runtime answers, which `ai_modes: ["off"]` does not need.

Other live keys, for reference (`config/gateway.yaml` documents each one):

| Key | Default | What it does |
|---|---|---|
| `live.buffer_minutes` | 30 | data time the buffer keeps |
| `live.snapshot_before_min` | 20 | minutes before the trigger that a snapshot holds |
| `live.settle_s` | 120 | data seconds after an alert that the watcher's snapshot holds |
| `live.max_body_mb` | 16 | largest OTLP request, before and after gzip (larger: 413) |
| `live.otlp_keep_alive_s` | 120 | how long the receiver keeps an idle connection open; keep it above your Collector's idle-connection timeout (90 s by default) |
| `live.future_tolerance_s` | 300 | a batch further ahead of this machine's clock is refused |
| `watcher.interval_s` / `watcher.cooldown_s` | 10 / 900 | how often the watcher checks, and the least time between two alerts |

## 3. Point the Collector at Veyltrace

### 3.1 The endpoint

The receiver accepts only loopback connections, so the Collector must reach this machine's `127.0.0.1`. The endpoint depends on where the Collector runs:

| Where the Collector runs | Exporter endpoint | Gateway settings | Tested |
|---|---|---|---|
| On this machine, as a program, not in a container | `http://127.0.0.1:4319` | defaults | no Collector run recorded; it is the receiver's own address |
| In a container, or in a kind cluster, on **Docker Desktop** | `http://host.docker.internal:4319` | defaults: Docker Desktop forwards that name to the host's loopback, so no `--allow-lan` and no token | yes, with Docker Desktop 29.8.2 on Windows 11 (WSL 2): a kind cluster (24 Nov 2026), Docker Compose (3 Dec 2026) and `docker run` (4 Dec 2026). Docker Desktop on macOS and Linux provides the same name; not tested |
| In a container on **Linux with Docker Engine** (no Docker Desktop) | run the Collector with host networking (`network_mode: host`, or `docker run --network host`) and use `http://127.0.0.1:4319`, or run the Collector on the host | defaults | no |
| On another machine | that Collector sends to a Collector on this machine, which sends to `http://127.0.0.1:4319` | defaults | no |

- **On Docker Desktop, every container can reach the gateway's loopback ports,** through the same forwarding, not only your Collector. Set `api.auth_required: true` in `config/gateway.yaml` if containers you don't fully trust run there, such as third-party images; the API then asks for the token ([SECURITY.md](../../SECURITY.md#loopback-by-default)). The OTLP receiver cannot be protected that way: any of those containers can send it telemetry.
- **Inside a container, `127.0.0.1` is the container itself.** The Collector then logs `Exporting failed. Will retry the request after interval.` (at info level), and the Live page says "not receiving".
  - The same line now and then, with `Post "http://…/v1/…": EOF`, while the Live page says receiving and `requests.accepted` keeps growing, is a retried request, not a broken setup: the Collector sends it again a few seconds later. A re-test before the fix logged it 3 times in about 2.6 hours. v1.0.1 keeps idle connections open longer (`live.otlp_keep_alive_s`), which should make it rare; that has not been re-tested live yet. If your config folder is a copy made before v1.0.1, add that key (start-up names it when it is missing).
- **On Linux with Docker Engine, `--add-host=host.docker.internal:host-gateway` does not help.** The name then resolves to the Docker bridge's address (often `172.17.0.1`), and the receiver does not listen there. This follows from the loopback-only bind; it was not tested.
- **For remote systems,** the Collector on this machine listens on the network for the remote ones. Protect its own OTLP receiver as the Collector's documentation describes. Veyltrace's receiver never accepts connections from other machines ([SECURITY.md](../../SECURITY.md#loopback-by-default)); on Docker Desktop, containers on this machine do reach it (above).
- **The endpoint is a base URL, with no `/v1/traces`.** The exporter adds `/v1/traces`, `/v1/metrics` and `/v1/logs` itself.

### 3.2 A Collector config to paste

This is a complete config for a Collector that receives OTLP from your services. The parts marked "Veyltrace" are the ones to copy into a config you already have ([§3.3](#33-you-already-run-a-collector)).
- It passes `otelcol-contrib validate` with Collector 0.159.0.
- It ran end to end on 4 Dec 2026, in a 0.159.0 container on Docker Desktop, against the v1.0.1 gateway:
  - traces, metrics and logs arrived, as JSON and as protobuf;
  - the transform named container and pod telemetry;
  - the filter removed `otel.sdk.*`.

```yaml
# veyltrace-collector.yaml: an OpenTelemetry Collector (contrib) config that sends traces,
# metrics and logs to the Veyltrace gateway. Copy the parts marked "Veyltrace" into a config
# you already have.
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317   # in a container; on a host, 127.0.0.1 keeps it off the network
      http:
        endpoint: 0.0.0.0:4318

processors:
  memory_limiter:
    check_interval: 1s
    limit_percentage: 80
    spike_limit_percentage: 25
  # Veyltrace: name pod and container telemetry that has no service.name (section 4).
  transform/veyltrace_service_name:
    error_mode: ignore
    metric_statements:
      - context: resource
        statements:
          - set(resource.attributes["service.name"], resource.attributes["k8s.deployment.name"]) where resource.attributes["service.name"] == nil and resource.attributes["k8s.deployment.name"] != nil
          - set(resource.attributes["service.name"], resource.attributes["container.name"]) where resource.attributes["service.name"] == nil and resource.attributes["container.name"] != nil
    log_statements:
      - context: resource
        statements:
          - set(resource.attributes["service.name"], resource.attributes["k8s.deployment.name"]) where resource.attributes["service.name"] == nil and resource.attributes["k8s.deployment.name"] != nil
          - set(resource.attributes["service.name"], resource.attributes["container.name"]) where resource.attributes["service.name"] == nil and resource.attributes["container.name"] != nil
  # Veyltrace: drop the SDKs' own exporter metrics (otel.sdk.*); they describe the SDK, not your service.
  filter/veyltrace_drop_sdk_metrics:
    error_mode: ignore
    metrics:
      metric:
        - 'IsMatch(name, "^otel[.]sdk[.]")'
  batch: {}

exporters:
  # Veyltrace: the gateway's OTLP receiver; section 3.1 gives the endpoint.
  otlp_http/veyltrace:
    endpoint: http://host.docker.internal:4319
    encoding: json        # or proto, the default; the gateway reads both
    compression: gzip     # gzip, the default, or none; the gateway refuses any other
    timeout: 30s

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [otlp_http/veyltrace]
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, transform/veyltrace_service_name, filter/veyltrace_drop_sdk_metrics, batch]
      exporters: [otlp_http/veyltrace]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, transform/veyltrace_service_name, batch]
      exporters: [otlp_http/veyltrace]
```

Run it on Docker Desktop, for example:

```sh
docker run -d --name veyltrace-collector -p 127.0.0.1:4317:4317 -p 127.0.0.1:4318:4318 \
  -v "$PWD/veyltrace-collector.yaml:/etc/veyltrace-collector.yaml:ro" \
  otel/opentelemetry-collector-contrib:<version> --config=/etc/veyltrace-collector.yaml
```

- **`<version>`.** This config was checked with 0.159.0; the lab runs 0.164.0.
- **Ports.** Publishing them on `127.0.0.1` keeps the Collector's own receiver off the network. Services on this machine then send to `http://127.0.0.1:4318` (OTLP/HTTP) or `127.0.0.1:4317` (gRPC).

What the Veyltrace parts do:

- **`otlp_http`** is the OTLP/HTTP exporter's type name.
  - Collector 0.159.0 accepts it and the older name `otlphttp`.
  - The lab's Collector 0.164.0 uses `otlp_http`.
  - An older Collector may know only `otlphttp`. `validate` lists the type names your Collector knows.
- **`encoding`** is `json` or `proto` (OTLP's protobuf, the default). The gateway reads both.
- **`compression`** is `gzip` (the default) or `none`.
  - The gateway answers any other compression with 415.
  - The Collector does not retry a 415, so those batches are lost.
- **`timeout: 30s`.** In the v1.0.0 trial, the 5 s default timed out while a diagnosis ran inside the gateway. Since v1.0.1, diagnoses run in a separate process, so this is only a margin.
- **The transform** sets `service.name` only where nothing set it ([§4](#4-service-names)).
- **The filter** drops the OpenTelemetry SDKs' self-metrics (`otel.sdk.*`).
  - Since v1.0.1, the live profile ([§6](#6-livesystem-entry-services-and-the-live-profile)) keeps such metrics from stalling a diagnosis.
  - They still fill the buffer with rows about the SDK, not about your service.

**Docker container metrics (optional).** Add the `docker_stats` receiver to see each container's CPU and memory. This matters most for services whose SDKs send no CPU metric that Veyltrace recognises ([§8](#8-limits-read-them-before-you-trust-a-live-verdict)).
- The Collector must be able to read the Docker socket. The OpenTelemetry Demo mounts `/var/run/docker.sock` read-only and runs its Collector as `user: 0:0`.
- **That socket is full control of Docker, even mounted `:ro`.** A read-only mount stops writes to the socket file, not API calls through it, so the Collector could start, stop or create any container; on Docker Engine that is root on the host. Put a filtering Docker socket proxy in between that allows only `GET` of containers and their stats, and point `endpoint` at it, or leave `docker_stats` off.
- The transform then names each container's metrics after `container.name`.

```yaml
# docker-stats.yaml: container CPU and memory from the Docker socket. Give it as a second --config
# after veyltrace-collector.yaml, or merge it in by hand.
receivers:
  docker_stats:
    endpoint: unix:///var/run/docker.sock
service:
  pipelines:
    metrics:
      receivers: [otlp, docker_stats]
```

### 3.3 You already run a Collector

1. Add the `otlp_http/veyltrace` exporter, and the two processors if you want them.
2. Add the exporter to the `exporters` list of every traces, metrics and logs pipeline.
   - Do not add it to a profiles pipeline: the gateway receives only `/v1/traces`, `/v1/metrics` and `/v1/logs`.
3. Place the transform after any processor that adds `k8s.deployment.name` (k8s_attributes), and before `batch`.
4. If your config comes in several files (`--config` given twice), remember that the Collector merges mappings but replaces lists. A pipeline's `exporters` or `processors` list in the later file replaces the earlier list, so repeat its entries.
5. Check the result with `otelcol-contrib validate --config=<file>` (more than one `--config` for a layered config).

### 3.4 The OpenTelemetry Demo

To try live mode on the [OpenTelemetry Demo](https://opentelemetry.io/docs/demo/) 3.1.0 with Docker Compose on Docker Desktop (for Linux Docker Engine, see [§3.1](#31-the-endpoint)):
1. Put this file in the demo's own customisation file, `src/otel-collector/otelcol-config-extras.yml`.
2. Recreate the Collector: `docker compose up -d --force-recreate otel-collector`, with the same `-f` files you started the demo with.
3. Set `live.system: otel` ([§6](#6-livesystem-entry-services-and-the-live-profile)).

The layer repeats the demo's own exporters and metrics processors, because lists replace. It passes `validate` with the demo's Collector, 0.159.0, layered over the demo's `otelcol-config.yml`.

**This file is for the demo's minimal setup:** `compose.yaml` alone, whose Collector loads `otelcol-config.yml` and then this file. The demo's default setup also layers `compose.full.yaml` and `compose.observability.yaml`, and its Collector loads two more files before this one:
- `otelcol-config-full.yml` adds metrics receivers only, which this file leaves alone;
- `otelcol-config-observability.yml` sends traces to Jaeger, metrics to Prometheus and logs to OpenSearch. This file still comes last, so its `exporters` lists win, and the demo's own backends would stop getting data.

With the observability layer, use these three `exporters` lists in the file below instead. The names are those of the demo's 3.1.0 `otelcol-config-observability.yml`; this variant was not run through `validate`.

```yaml
    traces:
      exporters: [debug, otlp_grpc/jaeger, span_metrics, otlp_http/veyltrace]
    metrics:
      exporters: [debug, otlp_http/prometheus, otlp_http/veyltrace]
    logs:
      exporters: [debug, opensearch, otlp_http/veyltrace]
```

```yaml
# otelcol-config-extras.yml for OpenTelemetry Demo 3.1.0 (minimal setup): send everything to Veyltrace too.
exporters:
  otlp_http/veyltrace:
    endpoint: http://host.docker.internal:4319
    encoding: json
    compression: gzip
    timeout: 30s
processors:
  transform/veyltrace_service_name:
    error_mode: ignore
    metric_statements:
      - context: resource
        statements:
          - set(resource.attributes["service.name"], resource.attributes["container.name"]) where resource.attributes["service.name"] == nil and resource.attributes["container.name"] != nil
  filter/veyltrace_drop_sdk_metrics:
    error_mode: ignore
    metrics:
      metric:
        - 'IsMatch(name, "^otel[.]sdk[.]")'
service:
  pipelines:
    traces:
      exporters: [debug, span_metrics, otlp_http/veyltrace]
    metrics:
      processors: [resource_detection, memory_limiter, transform/veyltrace_service_name, filter/veyltrace_drop_sdk_metrics]
      exporters: [debug, otlp_http/veyltrace]
    logs:
      exporters: [debug, otlp_http/veyltrace]
```

What to expect from the demo:
- Its `flagd` and `flagd-ui` telemetry is dropped on purpose and counted in `scrub.dropped_rows` ([§4](#4-service-names)).
- Its `load-generator` is a traffic source, not an entry service. It can still appear among the candidates, and so can the Collector itself (`otel-collector`, `otelcol-contrib`), because the Collector sends its own telemetry ([§8](#8-limits-read-them-before-you-trust-a-live-verdict)).
- Upstream 3.1.0 gives `product-catalog` a 20 MiB memory limit. In the trial it sat at 18 of 20 MiB and then stopped answering. Raise the limit if you want planned faults on a healthy system.

## 4. Service names

The gateway's converter decides, per resource, whether its telemetry is kept. All four rules apply before the buffer:

| Resource | What happens | Where you see it |
|---|---|---|
| No `service.name` | dropped | not in `/live/status`. The gateway log has `infralume.rows_dropped records=<n> source="resourceMetrics"` (or `resourceSpans`, `resourceLogs`) |
| A `service.name` that is not a valid name after normalisation | dropped, as above | as above |
| A fault-injection tool or a sidecar: services `flagd`, `flagd-ui`, `chaos-controller-manager`, `chaos-daemon`, `chaos-dashboard`, `chaos-dns-server`; containers `istio-proxy`, `istio-init`, `POD` | dropped on purpose | `scrub.dropped_rows` in `/live/status` |
| Any other | kept; attribute keys `feature_flag.*`, and keys with a dot-separated part starting with `chaos`, `fault` or `inject`, are removed | `scrub.dropped_attributes` |

- **Valid names.** Normalisation lower-cases a name and turns `_` into `-` (`Cart_Service` becomes `cart-service`). What remains may hold only the letters a to z, digits, `.` and `-`, starting with a letter or digit.
  - So the SDKs' default name `unknown_service:java` is dropped, and so is a name with a space.
  - Set `OTEL_SERVICE_NAME` on every service.
- **The scrub list.** It is the benchmark's leakage rule: it keeps a fault tool's own telemetry out of the evidence. On your system it means these services never appear, so a fault in flagd itself cannot be named.
- **Typical sources without a name.** The `docker_stats`, `kubelet_stats`, `host_metrics` and `file_log` receivers set no `service.name`, and neither do the receivers for Redis, PostgreSQL, nginx or HTTP checks.
- **What the transform of [§3.2](#32-a-collector-config-to-paste) does.** It names pod telemetry after `k8s.deployment.name`, which the k8s_attributes processor adds, and container telemetry after `container.name`, which `docker_stats` sets.
  - That name must equal the `service.name` your SDK sends, or the metrics land on a separate service. In Docker Compose, set each container's `container_name:` to its service's name, as the OpenTelemetry Demo does.
  - Host-level metrics name no service, so they stay dropped.

## 5. Warm-up, the alert watcher and Diagnose now

### 5.1 Warm-up: about 20 minutes

Every diagnosis compares an incident window with a baseline from before it:
- the baseline is [t − 20 min, t − 2 min], where t is the alert time;
- the incident window is [t − 2 min, t + 8 min], cut to the data the snapshot holds.

So wait until the buffer holds 20 minutes of data. The Live page's Buffer tile shows the time span. From the API, `(newest_ns − oldest_ns) / 6e10` of `/api/v1/live/status` must be at least 20.

The buffer keeps 30 minutes and lives in memory. Restarting the gateway, or the desktop app's engine, empties it, and the 20 minutes start again.

### 5.2 The alert watcher

Every 10 s, the watcher checks the latency p99 and the error rate of each entry service, in 10 s buckets. How it decides:
- A bucket with fewer than 5 entry spans is skipped, so entry services with sparse traffic can raise no alert ([#571](https://github.com/DuhItzAniket/Veyltrace/issues/571)).
- It judges a bucket against the trailing 5 minutes (after a 30 s gap), with at least 10 judged buckets in that baseline. So it judges nothing in the first 5.5 minutes of data.
- A breach is a robust z-score of 3 or more above that baseline, in 3 judged buckets in a row.
- Entry services come from the traces ([§6](#6-livesystem-entry-services-and-the-live-profile)). With no spans in the buffer at all, it reads the metrics of the entry services that a hint names.

When it fires:
1. The event feed shows `alert_fired`.
2. The watcher waits for 2 minutes of data after the breach start (`live.settle_s`).
3. It writes a snapshot of [breach − 20 min, breach + 2 min].
4. It queues the runs, one per `live.ai_modes`, AI off first.

To get the alert, and the finished run, as a notification on your phone, see [Connect phones and other devices](connect-devices.md#9-phone-alerts).

The next alert can fire 15 minutes later at the earliest (`watcher.cooldown_s`). Until then, the watcher skips the data that could not start a new alert, so `watcher.checks` stops growing for about 9.5 minutes after an alert (`cooldown_s` minus the 5.5 minutes it needs to judge a bucket), while `watcher.state` says `watching`. That is expected, not a hang.

The watcher sees only the entry services. A failure on a path that carries a small share of the entry traffic may not move them. In the trial, a checkout path that failed every request moved the entry error rate by about 2%, and the watcher stayed silent.

### 5.3 Diagnose now

Click **Diagnose now…** on the Live page, or `POST /api/v1/live/diagnose`.
- **The alert time.** The click time becomes t, the alert time, capped at the newest data the buffer holds.
- **The snapshot** holds [t − 20 min, t]. The dialog's "Minutes before now" changes the 20, from 1 up to 30.
- **When to click.** The incident window is then the last 2 minutes before the click, so click about 90 to 120 s after the problem starts.
  - Earlier, little degraded data has arrived.
  - Later, the start of the problem falls into the baseline and hides it.
  - Diagnose now cannot look at an earlier moment. If you notice a problem late, rely on the watcher's run, if it fired.
- **Metrics are coarse.** SDKs export metrics every 60 s by default (`OTEL_METRIC_EXPORT_INTERVAL`), so the last 2 minutes hold one or two metric points of each series. Spans arrive within seconds.
- **The dialog** says this in short, how many minutes of data the buffer holds, and, when the model does not answer, that the AI record run will fail. It says so as certain when `live.ai_modes` includes `record` and `jobs.default_ai_mode` is not `record`; when the default mode is `record`, it cannot tell and says "if `live.ai_modes` includes record". Its "Snapshot and diagnose" button stays off while the buffer is empty: no telemetry has arrived, so there is nothing to diagnose.
- **What happens.** The gateway writes the snapshot, then queues one run per `live.ai_modes`, AI off first. The run appears under Live runs.
  - In the trial, the snapshot took about 8 s to write, and the AI-off verdict was on disk 6 to 15 s later.
  - A second click with no new data returns the same run.

## 6. `live.system`, entry services and the live profile

`live.system` names the system, and through it the entry service that the watcher and the Live page's charts use:

| `live.system` | Entry service hint |
|---|---|
| `other` | none. The entries come from the traces: services that call another service and that no other service calls. `load-generator`, `loadgenerator` and `locust` are left out, because they are traffic sources |
| `otel` | `frontend-proxy` (OpenTelemetry Demo) |
| `ob` | `frontend` (Online Boutique, the lab's demo; the value in the shipped `config/gateway.yaml`) |
| `ss` | `front-end` (Sock Shop) |
| `tt` | `ts-ui-dashboard` (Train Ticket) |

- **A hint must show up in the traces.** When there are traces, a hinted service counts only if they show it in a call between two services; otherwise the trace rule decides.
- **A run ignores `live.system`.** A live run reads its snapshot as system `other`, so the entry services in a verdict come from the trace rule, or from a hint for `other` (below).

**Name your entry services.** With `other`, a service that calls others but is never called also counts as an entry: a cron job, for example, or a queue consumer that receives no trace context. To name the real entry services, give `other` a hint in the live profile. Every live run then uses it, and so do the watcher and the Live page while `live.system` is `other`:

```yaml
# config/profiles/live/causalith.yaml: the entry services of your system, for live runs only.
entry:
  hints:
    other: [api-gateway]   # your entry services, as their service.name reads after normalisation
```

**The live profile.** `config/profiles/live/` holds config files that apply only to live runs (dataset `live`), merged over the base config. Benchmark runs never read them.

- **What v1.0.1 ships.** The profile holds `anomara.yaml`, which floors a metric's grid step at 1 s and caps a series' grid at 10,000 steps.
  - Without it, metrics that arrive microseconds apart (the SDKs' `otel.sdk.*`) kept one diagnosis busy for more than 25 minutes. With it, the same snapshot took 5 s.
  - Keep the file.
- **Older config copies.** A config folder copied before v1.0.1 has no `profiles/` folder, so its live runs use the base config. Copy `profiles/` from v1.0.1.
- **What a profile file may hold.** One file per config section (`anomara.yaml`, `causalith.yaml`, …).
  - Mappings merge key by key, and any other value replaces the base value.
  - `gateway.yaml` and environment keys (`core.paths`, `causivra.signing`, `fetch`) are refused.
  - So is any other name in the folder, `.yml` included: write `causalith.yaml`, not `causalith.yml`. With live on, the gateway then stops at start-up (exit 4) with a config error that names the file it expected. Hidden files, such as `.DS_Store`, are ignored.
- **Replay.** A live run's `config.lock.json` records the merged values and `core.profile: live`, so replay needs no profile file.

The design is in [ADR live-profile](../adr/20261204-ak-live-profile.md).

## 7. Troubleshooting

**Where to look:**
- **The Live page** shows receiving, the buffer, the watcher and request counts.
- **`/api/v1/live/status`** has more, including the scrub counters, which the Live page does not show.
  - From a checkout, the API is on port 8000.
  - In the desktop app, the address is in the panel under the header's status chip.
- **The gateway log** is the gateway's terminal (from a checkout), or `engine.log` (desktop app: File > Open logs folder).

```sh
curl -s http://127.0.0.1:8000/api/v1/live/status
```

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status | ConvertTo-Json -Depth 4
```

If the gateway asks for a token (it listens on the network), add `-H "Authorization: Bearer <token>"`, or `-Headers @{Authorization = "Bearer <token>"}` in PowerShell. Never put the token in a URL.

| Field of `/live/status` | Meaning | Healthy |
|---|---|---|
| `receiving`, `seconds_since_last_batch` | a batch arrived in the last 60 s (`live.receiving_s`); the age of the last one | true; a few seconds |
| `rows`, `bytes` | buffer contents per source. `events` is always 0: live has no change feed | `spans` above 0 |
| `oldest_ns`, `newest_ns` | the data time the buffer spans | 20 minutes or more before you diagnose |
| `requests.accepted`, `duplicate`, `rejected` | OTLP requests: kept, retried copies, refused | `accepted` grows, `rejected` stays 0 |
| `dropped.too_large`, `future`, `no_time` | batches the buffer refused | 0 |
| `scrub.dropped_rows`, `scrub.dropped_attributes` | rows and attributes the scrub removed ([§4](#4-service-names)) | grows only with flagd, Chaos Mesh or Istio sidecars |
| `watcher.state` | `watching`; `settling` while an alert waits for its 2 minutes; `off` | `watching` |
| `watcher.checks`, `alerts`, `last_check_ms`, `last_error` | checks so far, alerts fired, the cost of the last check, the last failure | `checks` grows every 10 s, except for about 9.5 minutes after an alert ([§5.2](#52-the-alert-watcher)); `last_error` null |

| Symptom | Likely cause | What to do |
|---|---|---|
| Live page says "The live receiver is off"; the API answers 503 `live_disabled` | `live.enabled` is not true in the config the gateway reads | [§2](#2-turn-live-mode-on), then restart |
| Start-up fails: `gateway.live.otlp_host ... is not loopback` (exit 4) | `live.otlp_host` is not a loopback address | set it back to `127.0.0.1` ([§3.1](#31-the-endpoint)) |
| Start-up fails: `cannot listen for OTLP on 127.0.0.1:4319` | another program holds the port | set `live.otlp_port`, and the same port in the endpoint |
| Start-up fails: `config/profiles/live: causalith.yml is not a config section file` (exit 4) | a file in the live profile is not named `<section>.yaml` ([§6](#6-livesystem-entry-services-and-the-live-profile)) | rename it as the message says, or move it out of the folder |
| "not receiving"; `requests.accepted` stays 0 | the Collector cannot reach the receiver: `127.0.0.1` inside a container, Linux Docker Engine ([§3.1](#31-the-endpoint)), the exporter missing from a pipeline, or a wrong port | read the Collector's `Exporting failed` lines; fix the endpoint or the pipeline |
| The Collector logs `Exporting failed` with `EOF` now and then, but `requests.accepted` keeps growing | the receiver closed an idle connection as the Collector reused it; the Collector retries the request | nothing; if it happens often, check that `live.otlp_keep_alive_s` is above the Collector's idle-connection timeout |
| Start-up fails: `config/gateway.yaml: missing key live.otlp_keep_alive_s` | a config folder copied before v1.0.1 | add `otlp_keep_alive_s: 120` under `live:` |
| `requests.rejected` grows | the gateway log's `otlp_rejected` line gives the status and code: 415 `unsupported_encoding` (compression other than gzip), 415 `unsupported_media_type`, 413 `body_too_large` (a request over `live.max_body_mb`), 400 `malformed_body` or `invalid_capture`, 500 `conversion_failed` (a Veyltrace bug: please report it) | `compression: gzip` or `none`; smaller batches (`send_batch_max_size` of the batch processor) |
| `dropped.future` grows | a source's clock runs more than 5 minutes ahead of this machine | fix that clock (NTP) |
| A service, or its metrics or logs, is missing | no usable `service.name` ([§4](#4-service-names)) | look for `infralume.rows_dropped` in the gateway log; use the transform; set `OTEL_SERVICE_NAME` |
| Some metrics are missing for a service that is there | delta temporality, exponential histograms and summaries are skipped (gateway log: `infralume.otlp_metrics_skipped`) | keep the SDKs' default cumulative temporality and explicit-bucket histograms |
| No entry-service charts on the Live page; the watcher never fires | no entry service found, or fewer than 5 entry spans per 10 s | check that the entry service sends server spans and that callers propagate trace context; check `live.system`; name the entries ([§6](#6-livesystem-entry-services-and-the-live-profile)) |
| The header's health chip says the AI model is offline; `GET /api/v1/health` says `degraded` | `live.ai_modes` includes `record`, or `jobs.default_ai_mode` is `record`, and no model answers; `reason` in `/health` says which | `ai_modes: ["off"]` (and `default_ai_mode: "off"`), or start the model runtime |
| Diagnose now: 409 `buffer_empty` | no data in the snapshot's window | wait for data |
| Diagnose now: 409 `snapshot_conflict` | two different rows share one key | please report it, with the message |
| A run ends `failed` | see `error` in `GET /api/v1/runs/<run_id>`, and the gateway log | — |
| A live run takes minutes | the config folder has no live profile ([§6](#6-livesystem-entry-services-and-the-live-profile)), so metrics that arrive microseconds apart stall the analysis | copy `profiles/` from v1.0.1. With the profile, a series too long to score is skipped with a `series_not_scored` warning in the log |

## 8. Limits: read them before you trust a live verdict

**What every live verdict lacks:**
- **Calibration.** The candidate set is the top candidate only, with no coverage guarantee: the banner says "Uncalibrated". A CONFIRMED verdict has no measured error rate on live data.
- **Change evidence.** There is no change feed: deploys, config changes and flag flips are not evidence. The snapshot's `events` table is empty, so the change trial (T6) is untestable in every live verdict. Change-awareness applies to benchmark cases only, for now.
- **A real all-clear.** NO_FAULT means nothing judged anomalous enough was found in what could be judged. A service with too little traffic cannot be judged.

**One trial of v1.0.0 on the OpenTelemetry Demo.** This was a single trial on 3 Dec 2026: AI off, one PC, OpenTelemetry Demo 3.1.0 at 10 simulated users, 7 faults planted with the demo's feature flags. It is not a benchmark result.

| Window | Watcher alert | Verdict |
|---|---|---|
| 7 planned faults | 2 of 7 | right service in 0 of 7. 5 were NO_FAULT, and 1 was CONFIRMED with high confidence on the wrong service (frontend, for a cart failure). The five-candidate slate held the true service in 4 of 7, ranked first once |
| 1 unplanned, severe outage (product-catalog starved of memory) | yes | CONFIRMED, right service |
| 1 no-fault window | no alert in 3 hours of the clean pass | NO_FAULT |

**What explains the misses:**
- **Low traffic.** Payment (about 0.2 requests per second; 16 of its 25 requests in the incident window failed) and ad (about 0.3; 5 of 34 failed) both came back NO_FAULT. Below 5 spans per 10 s, a service has no latency signal, and the watcher judges only the entry services anyway.
- **An aggregate entry SLO.** Failures on a small share of the entry traffic do not move it ([§5.2](#52-the-alert-watcher)).
- **Metric names.** A runtime CPU metric such as `jvm.cpu.recent_utilization` is not recognised as CPU, so a CPU fault on a Java service read as context. Container metrics (`container.cpu.*`, `container.memory.*`, [§3.2](#32-a-collector-config-to-paste)) are recognised.
- **Candidates a person would not consider:** traffic sources such as `load-generator`, per-instance names such as `ad/<uuid>`, and raw IP addresses as graph nodes.

**What v1.0.1 changed.** It fixed the two stalls that the trial found:
- diagnoses run in a separate process, so the receiver and the watcher keep answering during a run;
- the live profile keeps sub-second metrics from stalling a diagnosis.

It did not change the detection and verdict limits above. A re-test of v1.0.1 on 4 Dec 2026, on the same PC and load, planted 3 of the same faults (payment, cart and recommendation failures): right service in 0 of 3, 2 NO_FAULT, the watcher fired on 1 (cart), and the cart verdict blamed frontend again (CONFIRMED, high, on the manual run). The no-fault window was NO_FAULT, and the watcher raised no false alarm in about 97 minutes. One run per window, so it says nothing about small differences from v1.0.0.

**Data stays on the machine.** The receiver, the buffer, the snapshots and the runs are all on this machine. An AI run calls a model runtime on this machine; a remote one needs the explicit opt-in `VEYLTRACE_ALLOW_REMOTE_LLM=1`. Snapshots and run folders hold your telemetry, span names, attributes and log bodies included, so treat the data folder as you treat your logs.
