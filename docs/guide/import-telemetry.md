# Import telemetry: diagnose an outage from exported files

> For anyone who has OpenTelemetry data from their own system in files and wants Veyltrace to diagnose it, with no live connection and no configuration files to edit. Applies to the console in a browser and the desktop app, from v1.1 (#685). Checked against the code on 5 Dec 2026.

Live mode ([live setup](live-setup.md)) watches a running system. An import works afterwards: you export traces, metrics and logs while the problem happens, then give the files to Veyltrace. It turns them into a case, and the same pipeline that diagnoses live snapshots and the benchmark cases runs on it. The verdict replays like any other.

## 1. Export the data with the Collector's `file` exporter

The OpenTelemetry Collector's `file` exporter (in the contrib distribution, `otelcol-contrib`) writes every export request as one line of OTLP/JSON. Add it next to the exporters you already have, in every pipeline:

```yaml
exporters:
  file/veyltrace:
    path: ./veyltrace-telemetry.jsonl   # one OTLP/JSON request per line (format: json, the default)

service:
  pipelines:
    traces:
      receivers: [otlp]
      exporters: [file/veyltrace]
    metrics:
      receivers: [otlp]
      exporters: [file/veyltrace]
    logs:
      receivers: [otlp]
      exporters: [file/veyltrace]
```

- Keep the default `format: json` and leave `compression` off: Veyltrace reads plain OTLP/JSON only. A `.gz` or `.zst` file must be unpacked first; `format: proto` files cannot be read.
- One file may hold all three signals (each line is one signal's request), or use one file per signal. Rotated files (`rotation:`) can be imported together.
- Let it run from well before the problem to a few minutes after it. Veyltrace compares the incident with the **20 minutes before it** (the baseline) and needs **more than 2 minutes** of data before the incident at the very least.
- Every service needs the `service.name` resource attribute (the SDKs set it from `OTEL_SERVICE_NAME`). Spans, metrics and logs without it cannot be placed and are left out.

A file holding a single export request (for example one saved by hand from an OTLP/HTTP call) can be imported too, pretty-printed or not.

## 2. Import the files in the console

Open **Cases**, then **Import telemetry** (in the desktop app also **File > Import telemetry…**; from the keyboard, `g` then `i`). The page has five numbered steps. Step 1, **What you can import**, repeats the section above and has the **Example Collector configuration**.

1. **Choose the files**: drop them on the page or click **Choose files…**. The page shows each file and its size and refuses compressed files before sending anything.
2. **When did the problem start? (optional)**: the **Incident time**, when the problem started or was noticed, in your computer's time zone. Left empty, the newest data in the files is used, as **Diagnose now** does in live mode. Giving the start of the problem is better: the baseline then holds normal behaviour only.
3. **Name (optional)**, in the same step: a label for the list of imports. It never changes the diagnosis.
4. **Check and import**. The Veyltrace server reads every file and reports, per file, how many spans, metric points and log records it found, or every problem it found.
5. **Diagnose it**: on success, **Run diagnosis** starts a run with AI off (or your default AI mode) and opens it. The case also appears on the case list under the dataset `live`, next to the live snapshots.

**Your imports**, at the bottom of the page, lists earlier imports, each with its own **Run diagnosis**.

The phone app shows a short note instead: import on the computer, then the case and its runs show up on the phone too.

## 3. What the importer checks

Nothing is written while any file has a problem. Each problem names the file, the line (for a JSON-lines file) and the reason, for example:

| Message | What to do |
|---|---|
| `line 3 is not JSON (…)` | The line was cut off or edited. A file exporter stopped mid-write leaves a broken last line: delete it. |
| `line 4 has no resourceSpans, resourceMetrics or resourceLogs` | The line is JSON but not an OTLP export request. |
| `the file is a JSON array; …` | Write one request per line, not a list. |
| `the spans have no service.name, …` | Set `service.name` (SDK: `OTEL_SERVICE_NAME`; Collector: the `resource` processor). |
| `all log records have timestamp 0 (or none), …` | The producer sent no timestamps; such data cannot be placed in time. |
| `none of the data in the file could be used; …` | Veyltrace reads spans, log records, gauges and cumulative sums and histograms. Delta metrics, exponential histograms and summaries are skipped. |
| `the incident time … is after the newest data in the files (…)` | Choose a time inside the span shown, or leave it empty. |
| `the files hold no data from the incident time … (a gap in the export?)` | The export has a hole there; choose a time when data was being recorded. |
| `the files cover only 40 s before the incident time …; Veyltrace needs more than 2 min …` | Export a longer stretch that starts well before the problem. |

At most 20 problems are listed per file; the rest are counted. Notes that do not stop the import (some records without a service name, less than 20 minutes of baseline, rows outside the case's time window) are shown with the result.

**What the case keeps.** The 20 minutes before the incident time and 8 minutes after it (the analysis windows of the engine); rows outside that are counted and left out. Names are normalised and secrets scrubbed by the same rules as live telemetry.

**Same files, same case.** The case id is derived from the data and the incident time, so importing the same files again (in any order, under any name) gives the same case, and the page says it was imported before.

## 4. Limits

- **Size:** at most 64 MiB of files per import, 20 files and 20,000 export requests (`imports.max_mb`, `imports.max_files`, `imports.max_requests` in `config/gateway.yaml`). One import runs at a time; a second one started meanwhile is refused until the first ends. The files travel to the Veyltrace server as text and are read in memory there, which needs several times their size in RAM. Reading takes about a second per MB on a typical PC (*estimate*). For more data, import a shorter stretch around the problem.
- **Who may import:** the computer that runs Veyltrace, and any paired device (an import counts as a state-changing request: it needs the device token where one is required, it is refused from other web sites, and it is written to the audit log as `import_requested`).
- **No change feed:** like live mode, an import has no deploy or flag-change events, so changes are not evidence.
- **Uncalibrated:** verdicts on your own system are uncalibrated, as live verdicts are. Read the [live limits](live-setup.md#8-limits-read-them-before-you-trust-a-live-verdict) before you act on one.

## 5. For developers: the API

`POST /api/v1/imports` with `{files: [{name, content}], incident_ns?, name?}` answers 201 with the case, or 422 with the error envelope plus a report per file; `POST /api/v1/imports/{case_id}/diagnose` queues a run with the live alert protocol; `GET /api/v1/imports` lists the imports and the limits. Details: [06 §3.7](../06-gateway-and-console.md#37-telemetry-import).
