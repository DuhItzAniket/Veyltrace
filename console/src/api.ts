// Gateway API client (docs/06 §3.2). Responses are typed with the generated types only
// (contracts/generated/ts). That module has the OpenAPI components but no `paths` map yet, so
// openapi-fetch cannot type the routes; this thin wrapper names each route instead until it does.
//
// The gateway is chosen at runtime (06 §5.6): the saved connection's origin, else the build-time
// VITE_GATEWAY_ORIGIN, else the page's own origin (the gateway serves the console). A saved token
// goes in the Authorization header, never in a URL; a 401 sends the console to its Connection screen.
import type { ConfigLock } from "../../contracts/generated/ts";
import type {
  AgentTrace,
  Alert,
  Card,
  CaseManifest,
  CasePage,
  ChangesRow,
  DatasetSummary,
  ErrorBody,
  EvidencePage,
  EvidenceRow,
  GraphView,
  Health,
  Onsets,
  Proposals,
  Receipt,
  ReplayReport,
  RunManifest,
  RunRequest,
  RunStatus,
  SignalCubeSeriesRow,
  Verdict,
} from "../../contracts/generated/ts/api";
import { type Connection, loadConnection } from "./connection";

/** Dispatched on `window` when the gateway answers 401, so the router can open the Connection screen. */
export const UNAUTHORIZED_EVENT = "veyltrace:unauthorized";

// Dev: the Vite server talks to a gateway on loopback (its CORS list must name the dev origin, 06 §3.6).
const BUILD_ORIGIN =
  import.meta.env.VITE_GATEWAY_ORIGIN ?? (import.meta.env.DEV ? "http://127.0.0.1:8000" : "");

let current: Connection = loadConnection();

/** The connection in use; `setConnection` replaces it for every later call. */
export function connection(): Connection {
  return current;
}

export function setConnection(next: Connection): void {
  current = next;
}

/** The gateway origin calls go to ("" = this page's origin). */
export function gatewayOrigin(c: Connection = current): string {
  return c.origin !== "" ? c.origin : BUILD_ORIGIN;
}

function headers(c: Connection, extra: Record<string, string> = {}): Record<string, string> {
  return c.token === "" ? extra : { ...extra, authorization: `Bearer ${c.token}` };
}

/** A non-2xx gateway response, carrying the `{error: {code, message}}` body (06 §3.1). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

type Query = Record<string, string | number | undefined>;

function url(c: Connection, path: string, query: Query = {}): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const qs = params.toString();
  return `${gatewayOrigin(c)}/api/v1${path}${qs === "" ? "" : `?${qs}`}`;
}

async function failure(response: Response, c: Connection): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as ErrorBody | null;
  // Only the connection in use is "unauthorized"; testing another one on the Connection screen
  // reports its 401 inline instead.
  if (response.status === 401 && c === current) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  return new ApiError(
    response.status,
    body?.error.code ?? "http_error",
    body?.error.message ?? `HTTP ${String(response.status)}`,
  );
}

interface Init {
  method?: string;
  body?: string;
}

async function send(path: string, query: Query, init: Init, c: Connection): Promise<Response> {
  const extra: Record<string, string> = init.body === undefined ? {} : { "content-type": "application/json" };
  const response = await fetch(url(c, path, query), { ...init, headers: headers(c, extra) });
  if (!response.ok) throw await failure(response, c);
  return response;
}

async function call<T>(
  path: string,
  query: Query = {},
  init: Init = {},
  c: Connection = current,
): Promise<T> {
  return (await (await send(path, query, init, c)).json()) as T;
}

export interface EvidenceQuery {
  candidate?: string | undefined;
  kind?: string | undefined;
  origin?: string | undefined;
  limit: number;
  offset: number;
}

/** One URL path segment: a route param that decodes to "?", "#" or "../" must not reach another path. */
const seg = (part: string): string => encodeURIComponent(part);

export const api = {
  /** `c` tests a connection other than the one in use (the Connection screen). */
  health: (c?: Connection) => call<Health>("/health", {}, {}, c),
  datasets: (c?: Connection) => call<DatasetSummary[]>("/datasets", {}, {}, c),
  cases: (dataset: string, limit: number, offset: number) =>
    call<CasePage>("/cases", { dataset, limit, offset }),
  caseManifest: (dataset: string, caseId: string) =>
    call<CaseManifest>(`/cases/${seg(dataset)}/${seg(caseId)}`),
  runs: (dataset: string) => call<RunStatus[]>("/runs", { dataset }),
  run: (runId: string) => call<RunStatus>(`/runs/${seg(runId)}`),
  startRun: (request: RunRequest) =>
    call<RunStatus>("/runs", {}, { method: "POST", body: JSON.stringify(request) }),
  verdict: (runId: string) => call<Verdict>(`/runs/${seg(runId)}/verdict`),
  card: (runId: string) => call<Card>(`/runs/${seg(runId)}/card`),
  alert: (runId: string) => call<Alert>(`/runs/${seg(runId)}/alert`),
  runManifest: (runId: string) => call<RunManifest>(`/runs/${seg(runId)}/run-manifest`),
  configLock: (runId: string) => call<ConfigLock>(`/runs/${seg(runId)}/config-lock`),
  evidence: (runId: string, q: EvidenceQuery) => call<EvidencePage>(`/runs/${seg(runId)}/evidence`, { ...q }),
  atom: (runId: string, atomId: string) => call<EvidenceRow>(`/runs/${seg(runId)}/evidence/${seg(atomId)}`),
  graph: (runId: string) => call<GraphView>(`/runs/${seg(runId)}/graph`),
  onsets: (runId: string) => call<Onsets>(`/runs/${seg(runId)}/onsets`),
  changes: (runId: string) => call<ChangesRow[]>(`/runs/${seg(runId)}/changes`),
  /** At most `api.series_max_points` points per series, chosen by the gateway (display only). */
  series: (runId: string, service: string, signal: string) =>
    call<SignalCubeSeriesRow[]>(`/runs/${seg(runId)}/series`, { service, signal }),
  /** 404 `artifact_missing` when AI was off (no proposals.json). */
  proposals: (runId: string) => call<Proposals>(`/runs/${seg(runId)}/proposals`),
  /** The trace lines and the gateway's hash-chain check; 404 when AI was off. */
  agentTrace: (runId: string) => call<AgentTrace>(`/runs/${seg(runId)}/agent-trace`),
  receipt: (runId: string) => call<Receipt>(`/runs/${seg(runId)}/receipt`),
  /** card.md as text: fetched with the token, so the download works behind auth too. */
  cardMarkdown: async (runId: string) => (await send(`/runs/${seg(runId)}/card.md`, {}, {}, current)).text(),
  startReplay: (runId: string) => call<ReplayReport>(`/runs/${seg(runId)}/replay`, {}, { method: "POST" }),
  /** 404 `replay_not_found` until a replay was requested (replays live in gateway memory). */
  replay: (runId: string) => call<ReplayReport>(`/runs/${seg(runId)}/replay`),
};

/** One server-sent event: its `event:` name and its `data:` text (06 §3.2 run events). */
export interface SseMessage {
  event: string;
  data: string;
}

/**
 * Split an event-stream buffer into complete messages and the unfinished rest (the SSE framing of the
 * HTML standard: one field per line, a blank line ends a message, `event` defaults to "message").
 */
export function parseSse(buffer: string): { messages: SseMessage[]; rest: string } {
  const blocks = buffer.replace(/\r\n?/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  const messages: SseMessage[] = [];
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line === "" || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (data.length > 0 || event !== "message") messages.push({ event, data: data.join("\n") });
  }
  return { messages, rest };
}

/**
 * Read `GET /runs/{id}/events` until it ends, calling `onMessage` per event. Uses fetch rather than
 * EventSource, which cannot send the Authorization header (the token never goes in a URL). Rejects
 * when the stream cannot be opened or breaks, so the caller can fall back to polling.
 */
export async function streamRunEvents(
  runId: string,
  onMessage: (message: SseMessage) => void,
  signal: AbortSignal,
): Promise<void> {
  const c = current;
  const response = await fetch(url(c, `/runs/${seg(runId)}/events`), {
    headers: headers(c, { accept: "text/event-stream" }),
    signal,
  });
  if (!response.ok) throw await failure(response, c);
  if (response.body === null) throw new Error("the event stream has no body");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const parsed = parseSse(buffer + value);
    buffer = parsed.rest;
    parsed.messages.forEach(onMessage);
  }
  parseSse(`${buffer}\n\n`).messages.forEach(onMessage);
}
