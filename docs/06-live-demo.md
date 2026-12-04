# 06a · Live demo script and X-10 rehearsal runbook

> Status: v0.1 · Lane: Explain · Issues: X-13 (#50), X-10 (#43) · Parent spec: [06 Gateway and console](06-gateway-and-console.md) · Lab: [05](05-fault-lab-and-dataset.md), [docs/team/cl.md](team/cl.md) (laptop 1) · Last updated: 2026-11-29

> **Setting up live mode on your own system?** Read the [live setup guide](guide/live-setup.md). This page is the lab's internal demo script and rehearsal runbook.

> **Update 2026-11-29: gates G1–G3 are closed.** #508 (Infralume's `otlp_live` adapter, G1) and #509 (the converter wired into the receiver, G2) merged on 25 Nov; G3 was already closed (table in §0). So `main` has every piece of the live path, and the next rehearsal needs no local merges, only the local `config/gateway.yaml` change of §A.1 (`live.enabled: true`). §0 below is the 24 Nov state, kept as the record of what the runs below were made on. Results: §B.4 (two dry runs, 25 Nov) and §A.1 (the 25 Nov recording); all three met X-10's ≤ 5 min check with replay exit 0, and all three ran on local merges of #508 and #509 before they landed. The X-10 close-out on #43 and [the retrospective ADR](adr/20261125-cl-retrospective-post-month-plan.md) repeat these figures. The console still has no live view, so §0's notes on terminal shots still hold.

Part A is the 3-minute video, which a person records after the rehearsal. Part B is the Thu 26 Nov rehearsal that checks X-10's acceptance: injected fault → AI-off verdict on screen in ≤ 5 min, with RAM measured and recorded. Every command below exists on `main` at 2e9a7348 unless §0 lists it as missing.

## 0. What exists today and what is still missing (24 Nov, `main` 2e9a7348)

The gateway's live path is merged: the receiver, buffer, snapshot writer, `/api/v1/live/{status,snapshot,diagnose}` and the round-trip test (#473, #474, #476, #477, #491). **It does not yet run end to end against the lab.** The rehearsal can only start once gates G1–G3 below are closed:

| Gate | Today on `main` | Closed by | How to check |
|---|---|---|---|
| G1 converter and adapter | O-07's converter `veyltrace_infralume.otlp` is merged (#500, #501) and the gateway depends on Infralume (#507), but there is no `otlp_live` adapter, so `POST /live/diagnose` answers 503 `adapter_missing` (it checks the adapter before the converter) | the `otlp_live` adapter (Observe lane, #508, open) | `uv run python -c "import veyltrace_infralume.otlp"` exits 0 (already true), and `uv run python -c "from veyltrace_core.adapters import find_adapter; print(find_adapter('live'))"` prints an adapter, not `None` |
| G2 converter wired into the CLI | Wired (#504): `python -m veyltrace_gateway` imports `veyltrace_infralume.otlp` at start-up and passes it to the receiver. If `veyltrace_infralume.otlp` is not installed, start-up logs `otlp_converter_missing`, every `POST /v1/*` answers 503 and `/live/snapshot` answers 503 `converter_missing` | #507 + #509, with O-07's converter (#500, #501) | start-up logs no `otlp_converter_missing` line, and `requests.accepted` in `/live/status` grows (B.1 step 8) |
| G3 Collector → gateway | Closed by #489: `lab/up.py --profile ob --live-export` adds the `otlp_http/gateway` exporter (`encoding: json`, `compression: gzip`; since #679 the receiver also reads protobuf, the OTLP default, so the setting is optional) to `http://host.docker.internal:4319`, which reaches the gateway on Windows loopback (06 §11 OQ-7, measured 24 Nov). Without the flag the committed `lab/ob/collector.yaml` is applied, so campaigns are unchanged | — | `/api/v1/health` shows `live.receiving: true` while Online Boutique runs |

When the video was recorded, the console had only the case list (`/`) and the run view (`/runs/:runId`): run progress polled every 2 s, status banner, candidate set, ranked table with trial badges and trial drawer, evidence table with atom drawer, and the card's propagation path and timeline as plain lists. It had no live view, no "Diagnose now" button, no receipt or replay view and no card summary or narrator line, so in both parts the live status and "Diagnose now" are calls to the gateway API from a terminal, the receipt is the JSON route opened in a browser tab, and replay is the CLI. Since #679 the console has more: run progress from the gateway's event stream, the propagation graph (Cytoscape) and the timeline chart (ECharts), the card summary with its narrator line, the proposals panel, the receipt view with a Replay button and the replay's checks, and a `/live` page with the buffer and watcher state, the entry services' RED charts, the live event feed, the live runs and a "Diagnose now" button with a confirmation, so the terminal call can become a click. The video predates these views; a re-recording can show them instead of the terminal and the JSON tab. Since #679 the gateway also runs the alert watcher (06 §3.4) whenever `live.enabled` is true, as it is for the demo, so a breach can start a diagnosis by itself (`alert_fired` in `/live/events`, `watcher` in `/live/status`); this script still clicks "Diagnose now" at a set time after the injection (the click time becomes the alert time, and the snapshot runs up to it), and a watcher run may appear next to the manual one. No ADR on `main` records the console cuts; [20261123-cl-explain-scope-cuts](adr/20261123-cl-explain-scope-cuts.md) covers only X-11 and X-12.

If any of this lands before Thu (a console live view, for example), update the shot list rather than showing a terminal for it.

**Demo fault.** F04 network delay, L1 (200 ms, 10% jitter) on `currencyservice`, from `lab/plans/x02-smoke.yaml`. F04 is one of the 7 types validated on laptop 1 ([ADR 20261110-cl-lab-validation](adr/20261110-cl-lab-validation.md)) and needs `sch_netem`, which loads there ([cl.md](team/cl.md)). The manifest is [lab/demo/f04-currencyservice-l1.yaml](../lab/demo/f04-currencyservice-l1.yaml); `lab/tests/test_demo_manifest.py` checks it equals what `vlab.faults.injection()` builds, so the demo injects exactly the catalog fault. It ends by itself after 600 s.

**Narration is not in the video.** When it was recorded the console did not show the card summary or narrator line (06 §5.2 h is built since #679), and laptop 1 has no LLM (AI-arm runs are recorded on the recording host, [ak.md](team/ak.md#local-llm)), so the video is AI off. An AI-on shot (cassette replay) can now show the narration in the console.

**When to click "Diagnose now".** The click time is the alert time. Core's windows are baseline [t − 20 min, t − 2 min] and incident [t − 2 min, t + 8 min], clamped to the data ([02 §5.1](02-architecture.md#51-alert-time-and-windows)), and a manual snapshot holds only data up to the click. So: (1) the gateway must have received data for at least 20 min before the injection; (2) click about 90 s after the injection, so the onset lies inside the last 2 min and some degraded data exists. The 90 s is *a priori*; adjust it from the rehearsal.

## Part A · 3-minute demo script

Setup before recording: everything in B.1 done, the 20-min warm-up passed, the fault not yet injected, one finished run already in the case list (for example the rehearsal's own live run). Screen: browser on the left (console tab, Online Boutique tab, receipt tab), PowerShell on the right in the repo root. `[cut]` marks a wait the editor removes; the on-screen clock (`Get-Date`) shows the real elapsed time across cuts.

| Time | On screen | Do (exact command or click) | Say |
|---|---|---|---|
| 0:00–0:15 | Console case list, `http://127.0.0.1:5173/` | open the tab | "This is Veyltrace, a root-cause engine for microservice outages. Statistical rankers propose candidates, a deterministic verifier decides, and every verdict can be replayed." |
| 0:15–0:35 | Online Boutique at `http://127.0.0.1:8080/`, then the terminal | `Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status` | "Online Boutique runs on a kind cluster on this laptop. Its OpenTelemetry Collector streams traces, metrics and logs to the gateway, which keeps the last 30 minutes in memory. `receiving` is true." |
| 0:35–0:55 | Terminal | `Get-Date -Format o; kubectl --context kind-veyllab apply -f lab/demo/f04-currencyservice-l1.yaml` | "Now we break something: Chaos Mesh adds 200 milliseconds of network delay to one service. Veyltrace is not told which one." |
| `[cut]` | | wait about 90 s | |
| 0:55–1:10 | Terminal | `Get-Date -Format o; $run = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/live/diagnose -ContentType 'application/json' -Body '{}'; $run` | "Diagnose now. The click time becomes the alert time. The gateway writes the last 20 minutes to disk as a content-addressed snapshot, so this live case can be replayed like any benchmark case, and queues the AI-off run." |
| 1:10–1:20 | Console run view | open `http://127.0.0.1:5173/runs/<run_id>` with `$run.run_id` | "The run view shows the pipeline's progress, step by step." |
| `[cut]` | | until the banner appears | |
| 1:20–1:45 | Status banner and candidate set | scroll to the top | "This is the verdict with AI off: a status word, a confidence level and a split-conformal candidate set, not a probability. The banner also shows AI mode off and the live alert protocol." |
| 1:45–2:05 | Ranked table, then a trial drawer | click one trial badge of the top candidate | "Each candidate gets nine trials, run as code. Each badge says pass, fail or untestable, and opens the evidence behind it." |
| 2:05–2:25 | Evidence table, atom drawer, path and timeline lists | click one atom link, then scroll to the path | "Every number links to an evidence atom: one row computed from the telemetry. Below are the propagation path and the timeline, each citing atoms." |
| 2:25–2:40 | Receipt tab | open `http://127.0.0.1:8000/api/v1/runs/<run_id>/receipt` | "The receipt records the hash of every input, the config, the code commit and the verdict." |
| 2:40–3:00 | Terminal | `uv run veyltrace replay runs/live/$($run.case_id)/$($run.run_id)/receipt.json; $LASTEXITCODE` | "Replay checks the inputs against the receipt and recomputes the verdict. Exit code zero: the same verdict, bit for bit." |

After recording: `kubectl --context kind-veyllab -n veyllab-app delete networkchaos vl-demo-f04 --ignore-not-found`.

An AI-off run shows nine trials per candidate (T1–T9); T10 runs only for a candidate the investigator proposed (09 §3.4).

### A.1 Recording of 25 Nov (laptop 1)

The 2 min 16 s video (`veyltrace-demo-2026-11-25.mp4`, 1280×720, H.264 + AAC, 5.2 MB) follows the table above, apart from the cuts.
- **Branch:** local `demo/50` = `main` 21770eef + #509 + #508, merge e127a153. The local `config/gateway.yaml` has `live.enabled: true` and `ai_modes: ["off"]`.
- **Capture:** each shot was scripted with Playwright driving the installed Edge (headless, 1280×720 page video), so the timing is the real one. The terminal shots run the exact command shown in PowerShell at that moment and print its real output in a terminal-styled page. The voice-over is the Windows SAPI voice Microsoft Zira, placed at each shot's start with ffmpeg.
- **Run:**
  - warm-up 20.5 min;
  - T0 injection 17:00:26 IST;
  - "Diagnose now" about 95 s later;
  - run `7ded03ef4d1fb25f` (case `415aff6075c1`) done at 17:02:37 IST (polled every 2 s), about 2 min 11 s after T0.
- **Verdict:** INCONCLUSIVE, confidence low, candidate set {frontend} (V 0.225). The verdict asks for T1 on frontend (no internal anomaly) and for telemetry events (T6). currencyservice, the injected service, is not on the 5-candidate slate. The narration says so; diagnostic accuracy is measured on the benchmark, not in this demo.
- **Replay:** `veyltrace replay` exit 0; R1–R8 all ok; verdict and card hashes reproduced.
- **RAM:** gateway peak 548 MiB, 391 MiB now; kind node 1.82 GiB.

## Part B · Thu 26 Nov X-10 rehearsal runbook

Acceptance for #43: injected fault → AI-off verdict on screen ≤ 5 min; RAM measured and recorded. Run on laptop 1, **on mains power** (on battery the laptop entered Modern Standby under lab load, [cl.md](team/cl.md)).

### B.1 Pre-flight checklist (start ≥ 40 min before the injection)

1. [ ] Gates G1–G3 of §0 are closed on the branch you run, and `uv sync --all-packages` and `pnpm -C console install` have run on it.
2. [ ] Local edits to `config/gateway.yaml`, **not committed**: `live.enabled: true`, and `live.ai_modes: ["off"]` (laptop 1 has no LLM; 06 §3.4). Leave `live.otlp_host` at `127.0.0.1`: the OQ-7 route (#489) reaches loopback.
3. [ ] `$env:VEYLTRACE_DATA` is unset (default `~/veyltrace-data`) or points outside the repo; the data root refuses a path inside a git work tree.
4. [ ] Docker Desktop is running. `uv run python lab/up.py --profile ob --live-export` ends with `up: profile ob ready; frontend at http://127.0.0.1:8080/`.
5. [ ] `uv run python lab/campaign.py --cleanup` (removes leftover chaos objects and restores the overlay; run it before the warm-up, as it restarts the app), then `kubectl --context kind-veyllab -n veyllab-obs rollout status deploy/veyllab-collector` and `(Invoke-WebRequest http://127.0.0.1:8080/ -UseBasicParsing).StatusCode` → 200.
6. [ ] Gateway, in its own terminal: `uv run python -m veyltrace_gateway`, without `--allow-lan` (the OQ-7 route reaches loopback, #489).
7. [ ] Console, in its own terminal: `pnpm -C console dev`, then open `http://127.0.0.1:5173/`.
8. [ ] `Invoke-RestMethod http://127.0.0.1:8000/api/v1/health` shows `live.enabled` and `live.receiving` true; `(Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status).requests` shows `accepted` growing and `rejected` at 0.
9. [ ] Gateway PID (the Python process that owns port 8000; the OTLP receiver and the job runner run inside it): `$gw = (Get-NetTCPConnection -LocalPort 8000 -State Listen).OwningProcess; $gw`.
10. [ ] Warm-up of ≥ 20 min of buffered data: `$s = Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status; ($s.newest_ns - $s.oldest_ns) / 6e10` prints ≥ 20 (minutes).

### B.2 Stopwatch points

Take every time with `Get-Date -Format o` in the same terminal, so all points share one clock.

| Point | Event | Action | Where the time comes from |
|---|---|---|---|
| T0 | injection | `Get-Date -Format o; kubectl --context kind-veyllab apply -f lab/demo/f04-currencyservice-l1.yaml` | the printed time |
| T1 | "Diagnose now" (≈ T0 + 90 s) | `Get-Date -Format o; $run = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/live/diagnose -ContentType 'application/json' -Body '{}'; Get-Date -Format o; $run` | the first printed time |
| T2 | snapshot on disk, run queued | the same call returns after the snapshot is written | the second printed time; `(Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status).snapshots` lists the id |
| T3 | run done | repeat `Get-Date -Format o; (Invoke-RestMethod http://127.0.0.1:8000/api/v1/runs/$($run.run_id)).state` until `done` (or `failed`: record `error`) | the time printed with `done` |
| T4 | verdict on screen | open `http://127.0.0.1:5173/runs/<run_id>`; press the stopwatch when the status banner appears (the page polls every 2 s) | a phone stopwatch started at T0 |

**Pass:** T4 − T0 ≤ 5 min. The deliberate wait T1 − T0 counts. 06 §8 *estimates* a deterministic path of ≤ 30 s; record what you measure.

Then check replay and remove the fault:

```powershell
uv run veyltrace replay runs/live/$($run.case_id)/$($run.run_id)/receipt.json; $LASTEXITCODE
```

```powershell
kubectl --context kind-veyllab -n veyllab-app delete networkchaos vl-demo-f04 --ignore-not-found
```

Replay exit codes ([10 §3.9](engines/10-causivra.md#39-replay)): 0 reproduced, 1 malformed receipt or exception, 2 verdict or trace hash differs, 3 inputs changed, 4 config, 5 environment drift, 6 only the card differs.

### B.3 Peak RAM

The job runner is a thread of the gateway process (`jobs.workers = 1`), so the gateway's peak covers the receiver, the 30-min buffer and the AI-off pipeline run. Restart the gateway before each measured attempt, because the peak counts from process start, and read it after T3.

| What | Command | Notes |
|---|---|---|
| Gateway + pipeline, peak and current (Windows) | `Get-Process -Id $gw \| Select-Object Id, @{n='peak_MiB';e={[math]::Round($_.PeakWorkingSet64/1MB)}}, @{n='now_MiB';e={[math]::Round($_.WorkingSet64/1MB)}}` | peak working set since start |
| Gateway in WSL instead (OQ-7 fallback) | `ss -ltnp 'sport = :8000'` for the PID, then `grep -E 'VmHWM\|VmRSS' /proc/<pid>/status` | VmHWM is the peak resident set |
| Lab: kind node (app, Chaos Mesh, Collector) | `docker stats --no-stream veyllab-control-plane` | as measured on 9–10 Nov (1.71 GiB idle) |
| WSL / Docker VM as a whole | `Get-Process vmmem* \| Select-Object Name, @{n='MiB';e={[math]::Round($_.WorkingSet64/1MB)}}` | the VM process is `vmmem` or `vmmemWSL`, depending on the setup |
| Buffer bytes (Arrow, not RSS) | `(Invoke-RestMethod http://127.0.0.1:8000/api/v1/live/status).bytes` | cap `live.buffer_max_mb` = 512 |

`scripts/observe/perf_check.py` measures the pipeline alone (peak RSS per case in a child process, budget 3 GB). It reads cases through the dataset adapter's `list_cases`, so `uv run python scripts/observe/perf_check.py live --runs-root <temp dir>` works only if the O-07 `otlp_live` adapter lists snapshots. That is unverified until the adapter lands (#508); if it does not, record "not measured" for that row.

### B.4 Results (dry run Wed 25 Nov, laptop 1; copy into #43)

| Item | Attempt 1 | Attempt 2 | Route check, 24 Nov (#489) |
|---|---|---|---|
| Branch and commit | local `dryrun/43` = `main` 2e9a7348 + #509 + #508, merge 99e62baa (+ local `config/gateway.yaml`: `live.enabled: true`, `ai_modes: ["off"]`) | as attempt 1 + #518, merge 8eb2dd0f; the Collector re-applied and restarted, the gateway restarted |
| Gates G1–G3 closed by (PRs) | G1 #500, #501 + #508 (not merged); G2 #507 + #509 (not merged); G3 #503 | as attempt 1 |
| OQ-7 route used | `host.docker.internal:4319` → `127.0.0.1:4319`, no `--allow-lan` (Docker Desktop 29.8.2) | as attempt 1 |
| T0 injection | 14:05:16.17 IST, 25 Nov, after a 20.9-min warm-up | 14:29:54.74 IST, after a 20.7-min warm-up |
| T1 Diagnose now (T1 − T0) | 14:06:47.10 (90.9 s) | 14:31:25.39 (90.7 s) |
| T2 snapshot written (T2 − T1) | 14:06:50.36 (3.3 s) | 14:31:47.95 (22.6 s) |
| T3 run done (T3 − T2) | 14:07:27.76 (37.4 s) | 14:33:10.22 (82.3 s) |
| T4 verdict on screen; **T4 − T0 (≤ 5 min?)** | 14:07:28.49; **2 min 12 s: pass** | 14:33:11.35; **3 min 17 s: pass** |
| Verdict status, confidence level, candidate set | INCONCLUSIVE, low, {frontend} (V 0.25); currencyservice 2nd on the slate | INCONCLUSIVE, low, {frontend/frontend-779f47b464-c2jhd} (V 0.225); currencyservice 2nd on the slate |
| Replay exit code | 0 | 0 |
| Gateway peak MiB / now MiB | 368 / 286 | 463 / 389 |
| kind node MiB (`docker stats`) | 1.674–1.692 GiB (every 5 s from T0 to T3) | 1.760–1.787 GiB |
| VM MiB (`vmmem*`) | `vmmemWSL` 7,999 | `vmmemWSL` 3,095 |
| Buffer MiB, `requests.rejected`, `dropped` | 28.9 (spans only: metrics 0, logs 0); 0 of 5,072; none | 54.5 (spans 29.8, logs 21.4, metrics 3.3); 0 of 5,490; none |
| `perf_check.py` pipeline peak MiB (or "not measured") | 257 max, 250 median over both live snapshots; time 18.8 s median, 25.0 s max (budget 30 s) | (same run) |
| Power, other apps open | mains; Docker Desktop (plus one unrelated container), Claude desktop app with its browser pane | as attempt 1 |

Notes on the 25 Nov dry run:

- T4 was read from a timer in the run view page, not a phone: a script polled for the status banner every 100–250 ms. T0–T3 come from `Get-Date -Format o` in one PowerShell session.
- Attempt 1 buffered spans only. Infralume dropped every metric and log record: `kubelet_stats` and `file_log` resources carry no `service.name`, and the converter drops a resource without one (01 §3.9). #518 fixes this in the Collector. Attempt 2 ran with it applied.
- A ConfigMap change alone does not restart the Collector: `lab/up.py` restarts it only when `--live-export` is toggled. After applying a new `collector.yaml`, run `kubectl --context kind-veyllab -n veyllab-obs rollout restart deploy/veyllab-collector`.
- In attempt 2, T3 − T2 (82 s) is about 3× the same pipeline outside the gateway (`perf_check.py`: 25 s max). The job runner shares the gateway process with the OTLP receiver, which keeps converting batches during the run (*estimate* of the cause, not profiled).
- Both verdicts are INCONCLUSIVE with frontend leading and currencyservice second. Diagnostic accuracy is not part of #43's acceptance.

### B.5 If it fails

Record the failure in the table; never fill in a time that was not measured.

| Symptom | Meaning |
|---|---|
| 503 `live_disabled` | `live.enabled` is not true in the local `config/gateway.yaml` |
| 503 `converter_missing` / `adapter_missing` | G1 is not closed (O-07's converter / `otlp_live` adapter is not installed; start-up also logs `otlp_converter_missing`): no live demo on this branch |
| `live.receiving` false, `accepted` stays 0 | G3: the Collector does not reach the receiver; check the #489 route |
| 409 `buffer_empty` | no data in the last 20 min of the buffer |
| 409 `snapshot_conflict` | two different rows with one key across requests; attach the message to #24 |
| run `failed` | read `error` in `GET /api/v1/runs/<run_id>`; the run directory keeps the steps that finished |
