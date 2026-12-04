// Import telemetry (docs/06 §3.7, §5.2; #685): exported OpenTelemetry files become a case. A guided
// page: 1) what can be imported, with the Collector `file` exporter's config, 2) choose files (picker
// or drag and drop; the desktop app's WebView2 gets drops because the shell turns its own drop
// handler off), 3) an optional incident time and name, 4) check and import, with progress and every
// problem of every file as the engine reports it (file, line, reason), 5) the new case: a link to it
// on the case list and "Run diagnosis". The engine does all checking and converting; the page only
// reads the files as text and refuses what it can see is wrong first (too big, too many, compressed).
// The phone apps say that importing is done on the computer, and still list earlier imports.
import { HelpLink } from "./Help";
import "./Import.css";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type DragEvent, useId, useState } from "react";
import { Link, useNavigate } from "react-router";

import type {
  ImportFileReport,
  ImportRecord,
  ImportRejected,
  ImportRequest,
  ImportResult,
} from "../../../contracts/generated/ts/api";
import { ApiError, type JsonBody, api, jsonBody, pageHasNoGateway } from "../api";
import { useDocumentTitle } from "../title";
import { Failure, Skeleton, shownError } from "./ui";

/** The dataset imported cases join (the engine's snapshot dataset, veyltrace_gateway.imports). */
const IMPORT_DATASET = "live";
/** File endings of compressed or binary exports, which the engine cannot read as OTLP/JSON. */
const BINARY = /\.(gz|zst|zstd|zip|bz2|xz|tar|pb|binpb|proto)$/i;
const ACCEPT = ".json,.jsonl,.ndjson,.txt,application/json";
const NAME_MAX = 64; // as the engine keeps (api_models.IMPORT_NAME_MAX)
const MIB = 1024 * 1024;
const NS_PER_MS = 1_000_000;

/** The Collector `file` exporter, writing all three signals to one JSON-lines file. */
export const COLLECTOR_EXAMPLE = `exporters:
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
      exporters: [file/veyltrace]`;

/** "980 bytes", "12 KB", "3.4 MB" (1024-based, as the engine's limit). */
export function sizeText(bytes: number): string {
  if (bytes < 1024) return `${String(bytes)} bytes`;
  if (bytes < MIB) return `${String(Math.round(bytes / 1024))} KB`;
  return `${(bytes / MIB).toFixed(1)} MB`;
}

/** A data time (Unix ns) as this device shows dates, keeping the exact UTC value in the element. */
function DataTime({ ns }: { ns: number }) {
  const date = new Date(ns / NS_PER_MS);
  return <time dateTime={date.toISOString()}>{date.toLocaleString()}</time>;
}

/** A `datetime-local` value (this device's time zone) as Unix ns, or null when empty or invalid. */
export function incidentNs(value: string): number | null {
  if (value === "") return null;
  const ms = new Date(value).getTime();
  // Whole seconds: an integer number of seconds times 1e9 is exact in a double up to year 2255.
  return Number.isNaN(ms) ? null : Math.round(ms / 1000) * 1000 * NS_PER_MS;
}

/** The 422 answer of the import with every file's report (ImportRejected), else null. */
export function rejection(error: unknown): ImportRejected | null {
  if (!(error instanceof ApiError)) return null;
  const body = error.body;
  if (typeof body !== "object" || body === null || !("files" in body) || !Array.isArray(body.files))
    return null;
  return body as ImportRejected;
}

/**
 * The bytes of `text` as UTF-8, what the gateway's cap counts (its Content-Length), without making an
 * encoded copy of a body that may be tens of MB. JSON.stringify leaves no lone surrogates.
 */
export function utf8Length(text: string): number {
  let bytes = 0;
  for (let i = 0; i < text.length; i++) {
    const unit = text.charCodeAt(i);
    if (unit < 0x80) bytes += 1;
    else if (unit < 0x800) bytes += 2;
    else if (unit >= 0xd800 && unit <= 0xdbff && i + 1 < text.length) {
      bytes += 4; // a surrogate pair: one character outside the BMP
      i++;
    } else bytes += 3;
  }
  return bytes;
}

/** The plain message for files over the import cap (the local check and the request's real size). */
function tooBigText(bytes: number, maxBytes: number): string {
  return `The files are ${sizeText(bytes)} together; one import takes at most ${sizeText(maxBytes)}. Import fewer or shorter files.`;
}

/** "2 spans, 10 metric points, no log records". */
function rowsText(rows: Record<string, number>): string {
  const part = (n: number | undefined, one: string, many: string) =>
    n === undefined || n === 0 ? `no ${many}` : `${String(n)} ${n === 1 ? one : many}`;
  return [
    part(rows.spans, "span", "spans"),
    part(rows.metrics, "metric point", "metric points"),
    part(rows.logs, "log record", "log records"),
  ].join(", ");
}

interface Chosen {
  key: string;
  file: File;
}

/** What the person can see is wrong before anything is sent (the engine checks the rest). */
function localProblems(
  chosen: Chosen[],
  maxBytes: number | undefined,
  maxFiles: number | undefined,
): string[] {
  const problems: string[] = [];
  for (const { file } of chosen) {
    if (BINARY.test(file.name))
      problems.push(
        `${file.name} looks compressed or binary. Export OTLP as JSON (the file exporter's default) and unpack .gz or .zst files first.`,
      );
  }
  const total = chosen.reduce((sum, c) => sum + c.file.size, 0);
  if (maxBytes !== undefined && total > maxBytes) problems.push(tooBigText(total, maxBytes));
  if (maxFiles !== undefined && chosen.length > maxFiles)
    problems.push(`That is ${String(chosen.length)} files; one import takes at most ${String(maxFiles)}.`);
  return problems;
}

/** One file's report: rows found, then its problems (with their line) or notes. */
function FileReport({ report }: { report: ImportFileReport }) {
  const failed = report.problems.length > 0 || report.more > 0;
  return (
    <li className={`import-report ${failed ? "import-report-bad" : ""}`}>
      <p className="import-report-head">
        <span className="shape" aria-hidden="true">
          {failed ? "✖" : "✔"}
        </span>{" "}
        <strong>{report.name}</strong>{" "}
        <span className="muted">
          {failed
            ? "has problems"
            : `${String(report.requests)} export ${report.requests === 1 ? "request" : "requests"}: ${rowsText(report.rows)}`}
        </span>
      </p>
      {failed && (
        <ul className="import-problems" aria-label={`Problems in ${report.name}`}>
          {report.problems.map((p, i) => (
            <li key={`${String(p.line)}-${String(i)}`}>{p.message}</li>
          ))}
          {report.more > 0 && (
            <li className="muted">
              and {report.more} more {report.more === 1 ? "problem" : "problems"}
            </li>
          )}
        </ul>
      )}
      {report.warnings.length > 0 && (
        <ul className="import-notes" aria-label={`Notes on ${report.name}`}>
          {report.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

/** "Run diagnosis" for an imported case: queues the run and opens it. */
function DiagnoseButton({ record, primary = false }: { record: ImportRecord; primary?: boolean }) {
  const navigate = useNavigate();
  const start = useMutation({
    mutationFn: () => api.diagnoseImport(record.case_id),
    onSuccess: (status) => void navigate(`/runs/${status.run_id}`),
  });
  return (
    <>
      <button
        type="button"
        className={primary ? "btn btn-primary" : "btn btn-run"}
        aria-label={primary ? undefined : `Run diagnosis on ${record.name ?? record.case_id}`}
        disabled={start.isPending}
        onClick={() => {
          start.mutate();
        }}
      >
        {start.isPending ? "Starting…" : "Run diagnosis"}
      </button>
      {start.error !== null && <Failure error={start.error} action="start the diagnosis" />}
    </>
  );
}

/** Step 5: the new case. */
function Imported({ result }: { result: ImportResult }) {
  const record = result.case;
  return (
    <div className="notice notice-ok import-done" role="status">
      <span className="shape" aria-hidden="true">
        ✔
      </span>
      <div className="notice-body">
        <p>
          {result.already_imported ? "These files were imported before: " : "Imported: "}
          case <code>{record.case_id}</code>
          {record.name !== null && <> ({record.name})</>} in the <strong>{record.dataset}</strong> dataset,{" "}
          {rowsText(record.rows)}. Incident time <DataTime ns={record.incident_ns} />
          {record.incident_given ? "" : " (the newest data)"}.
        </p>
        {result.warnings.length > 0 && (
          <ul className="import-notes">
            {result.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}
        <div className="toolbar import-actions">
          <DiagnoseButton record={record} primary />
          <Link className="btn" to={`/?dataset=${IMPORT_DATASET}`}>
            Open on the case list
          </Link>
        </div>
      </div>
    </div>
  );
}

/**
 * The import request as the JSON text that is sent: the files are read one by one (`onRead` before
 * each) and serialised once; the list of their contents is dropped when this returns, so only the
 * body (and the copy fetch makes of it) stays in memory.
 */
async function requestBody(
  chosen: Chosen[],
  incident: number | null,
  name: string,
  onRead: (done: number) => void,
): Promise<JsonBody<ImportRequest>> {
  const files: ImportRequest["files"] = [];
  for (const [i, { file }] of chosen.entries()) {
    onRead(i);
    files.push({ name: file.name, content: await file.text() });
  }
  const request: ImportRequest = { files };
  if (incident !== null) request.incident_ns = incident;
  if (name !== "") request.name = name;
  return jsonBody(request);
}

type Stage =
  | { kind: "idle" }
  | { kind: "reading"; done: number; total: number }
  | { kind: "sending" }
  | { kind: "done"; result: ImportResult };

/** Steps 2 to 5. */
function ImportFlow({ maxBytes, maxFiles }: { maxBytes: number | undefined; maxFiles: number | undefined }) {
  const client = useQueryClient();
  const ids = { input: useId(), when: useId(), name: useId(), whenHelp: useId(), nameHelp: useId() };
  const [chosen, setChosen] = useState<Chosen[]>([]);
  const [over, setOver] = useState(false);
  const [when, setWhen] = useState("");
  const [name, setName] = useState("");
  const [stage, setStage] = useState<Stage>({ kind: "idle" });
  const [error, setError] = useState<Error | null>(null);
  // The request as sent is larger than the files (JSON escapes their contents): over the cap.
  const [tooBig, setTooBig] = useState<string | null>(null);
  const busy = stage.kind === "reading" || stage.kind === "sending";

  const add = (list: FileList | null) => {
    // While an import is on its way the choice is fixed: a new file would re-enable the button.
    if (list === null || busy) return;
    const added = Array.from(list).map((file) => ({
      key: `${file.name}|${String(file.size)}|${String(file.lastModified)}`,
      file,
    }));
    setChosen((before) => [...before, ...added.filter((a) => !before.some((b) => b.key === a.key))]);
    setStage({ kind: "idle" });
    setError(null);
    setTooBig(null);
  };
  const drop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault(); // also while busy: the browser must not open the dropped file instead
    setOver(false);
    add(e.dataTransfer.files);
  };
  const local = localProblems(chosen, maxBytes, maxFiles);
  const incident = incidentNs(when);

  const run = async () => {
    setError(null);
    setTooBig(null);
    try {
      const total = chosen.length;
      const body = await requestBody(chosen, incident, name.trim(), (done) => {
        setStage({ kind: "reading", done, total });
      });
      const bytes = utf8Length(body);
      if (maxBytes !== undefined && bytes > maxBytes) {
        setStage({ kind: "idle" });
        setTooBig(tooBigText(bytes, maxBytes));
        return;
      }
      setStage({ kind: "sending" });
      const result = await api.importTelemetry(body);
      setStage({ kind: "done", result });
      void client.invalidateQueries({ queryKey: ["imports"] });
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["cases", IMPORT_DATASET] });
    } catch (caught) {
      setStage({ kind: "idle" });
      setError(caught instanceof Error ? caught : new Error(String(caught)));
    }
  };
  const rejected = rejection(error);
  const progress =
    stage.kind === "reading"
      ? `Reading file ${String(stage.done + 1)} of ${String(stage.total)}…`
      : stage.kind === "sending"
        ? "Checking and converting the files on the Veyltrace server…"
        : "";

  return (
    <>
      <li className="card import-step">
        <h3>2. Choose the files</h3>
        <div
          className={`import-drop ${over ? "import-drop-over" : ""}`}
          data-busy={busy ? "" : undefined}
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setOver(true);
          }}
          onDragLeave={() => {
            setOver(false);
          }}
          onDrop={drop}
        >
          <p>Drop exported files here, or</p>
          <label className="btn" htmlFor={ids.input}>
            Choose files…
          </label>
          <input
            id={ids.input}
            className="visually-hidden"
            type="file"
            multiple
            accept={ACCEPT}
            disabled={busy}
            onChange={(e) => {
              add(e.target.files);
              e.target.value = ""; // choosing the same file again still counts
            }}
          />
          {maxBytes !== undefined && (
            <p className="muted small">
              Up to {maxFiles ?? "a few"} files and {sizeText(maxBytes)} together.
            </p>
          )}
        </div>
        {chosen.length > 0 && (
          <ul className="plain import-files" aria-label="Chosen files">
            {chosen.map((c) => (
              <li key={c.key}>
                <span className="import-file-name">{c.file.name}</span>{" "}
                <span className="muted">{sizeText(c.file.size)}</span>{" "}
                <button
                  type="button"
                  className="btn btn-ghost btn-small"
                  aria-label={`Remove ${c.file.name}`}
                  disabled={busy}
                  onClick={() => {
                    setChosen((before) => before.filter((b) => b.key !== c.key));
                    setError(null);
                    setTooBig(null);
                  }}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
        {local.map((p) => (
          <p key={p} className="notice notice-warn">
            <span className="shape" aria-hidden="true">
              ▲
            </span>{" "}
            {p}
          </p>
        ))}
        {tooBig !== null && (
          // Found only after "Check and import" was pressed, so it is announced.
          <p role="alert" className="notice notice-warn">
            <span className="shape" aria-hidden="true">
              ▲
            </span>{" "}
            {tooBig}
          </p>
        )}
      </li>
      <li className="card import-step">
        <h3>3. When did the problem start? (optional)</h3>
        <div className="import-fields">
          <div className="field">
            <label htmlFor={ids.when}>Incident time</label>
            <input
              id={ids.when}
              type="datetime-local"
              step="1"
              value={when}
              aria-describedby={ids.whenHelp}
              onChange={(e) => {
                setWhen(e.target.value);
              }}
            />
            <small id={ids.whenHelp}>
              When the problem started or was noticed, in this computer's time zone. Leave it empty to use the
              newest data in the files.
            </small>
          </div>
          <div className="field">
            <label htmlFor={ids.name}>Name (optional)</label>
            <input
              id={ids.name}
              type="text"
              maxLength={NAME_MAX}
              placeholder="e.g. Checkout slow on Friday"
              value={name}
              aria-describedby={ids.nameHelp}
              onChange={(e) => {
                setName(e.target.value);
              }}
            />
            <small id={ids.nameHelp}>Only for the list of imports; it never changes the diagnosis.</small>
          </div>
        </div>
      </li>
      <li className="card import-step">
        <h3>4. Check and import</h3>
        <p className="muted">
          The Veyltrace server checks every file, converts it and keeps the 20 minutes before the incident and
          a few minutes after it as a new case. Nothing is written while a file has a problem.
        </p>
        <button
          type="button"
          className="btn btn-primary"
          disabled={chosen.length === 0 || local.length > 0 || tooBig !== null || busy}
          onClick={() => {
            void run();
          }}
        >
          {busy ? "Importing…" : "Check and import"}
        </button>
        <p className="import-progress" aria-live="polite">
          {progress}
        </p>
        {rejected !== null ? (
          <div role="alert" className="notice notice-bad">
            <span className="shape" aria-hidden="true">
              ✖
            </span>
            <div className="notice-body">
              <p>{`Not imported: ${rejected.error.message.replace(/\.$/, "")}.`}</p>
            </div>
          </div>
        ) : (
          error !== null && <Failure error={error} action="import the files" />
        )}
        {rejected !== null && rejected.files.length > 0 && (
          <ul className="plain import-reports" aria-label="Files checked">
            {rejected.files.map((r, i) => (
              <FileReport key={`${r.name}-${String(i)}`} report={r} />
            ))}
          </ul>
        )}
        {stage.kind === "done" && (
          <>
            <ul className="plain import-reports" aria-label="Files imported">
              {stage.result.files.map((r, i) => (
                <FileReport key={`${r.name}-${String(i)}`} report={r} />
              ))}
            </ul>
          </>
        )}
      </li>
      {stage.kind === "done" && (
        <li className="card import-step">
          <h3>5. Diagnose it</h3>
          <Imported result={stage.result} />
        </li>
      )}
    </>
  );
}

/** Earlier imports on this machine, newest first. */
function EarlierImports({ items }: { items: ImportRecord[] }) {
  if (items.length === 0) return <p className="empty">No imports on this machine yet.</p>;
  return (
    <ul className="plain import-list">
      {items.map((r) => (
        <li key={r.case_id} className="import-item">
          <div>
            <strong>{r.name ?? "Unnamed import"}</strong> <code className="muted">{r.case_id}</code>
            <p className="muted small">
              {r.files.length} {r.files.length === 1 ? "file" : "files"}, {rowsText(r.rows)}; incident{" "}
              <DataTime ns={r.incident_ns} />
            </p>
          </div>
          <DiagnoseButton record={r} />
        </li>
      ))}
    </ul>
  );
}

export function Import() {
  useDocumentTitle("Import telemetry");
  const imports = useQuery({ queryKey: ["imports"], queryFn: () => api.imports() });
  const phone = pageHasNoGateway();
  const listError = shownError(imports);
  return (
    <section aria-labelledby="import-heading" className="import-page">
      <div className="page-head">
        <div>
          <div className="title-row">
            <h2 id="import-heading">Import telemetry</h2>
            <HelpLink topic="import" />
          </div>
          <p className="muted">
            Turn OpenTelemetry data you exported from your own system into a case, then diagnose it.
          </p>
        </div>
      </div>
      {phone ? (
        <div className="notice notice-info">
          <span className="shape" aria-hidden="true">
            ℹ
          </span>
          <div className="notice-body">
            <p>
              Importing is done on the computer: open Veyltrace there, choose Import telemetry and pick the
              exported files. Imported cases then appear here, under Cases, in the {IMPORT_DATASET} dataset.
            </p>
          </div>
        </div>
      ) : (
        <ol className="plain import-steps">
          <li className="card import-step">
            <h3>1. What you can import</h3>
            <p>
              Traces, metrics and logs in OTLP/JSON, as the OpenTelemetry Collector&apos;s <code>file</code>{" "}
              exporter writes them (one request per line), or a file holding one such request. Export at least
              a few minutes before the problem; 20 minutes or more is best.
            </p>
            <details className="import-example">
              <summary>Example Collector configuration</summary>
              <pre>
                <code>{COLLECTOR_EXAMPLE}</code>
              </pre>
              <p className="muted small">
                Add this to your Collector (the contrib distribution has the file exporter), let it run
                through the problem, then import the file. Keep the default JSON format and leave compression
                off.
              </p>
            </details>
          </li>
          <ImportFlow maxBytes={imports.data?.max_bytes} maxFiles={imports.data?.max_files} />
        </ol>
      )}
      <section aria-labelledby="imports-heading" className="page-section import-earlier">
        <h3 id="imports-heading">Your imports</h3>
        {listError !== null && <Failure error={listError} action="list the imports" />}
        {imports.data === undefined ? (
          listError === null && <Skeleton label="Loading imports…" lines={2} />
        ) : (
          <EarlierImports items={imports.data.items} />
        )}
      </section>
    </section>
  );
}
