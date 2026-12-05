// Gateway API client (docs/06 §3.2). Routes and their response bodies are typed by the generated
// `paths` map (contracts/generated/ts/api, 06 §3.5): a route that is not in the gateway's OpenAPI
// document, or a wrong path parameter, fails to compile. This thin wrapper (instead of openapi-fetch)
// keeps one place for the runtime origin, the token and the 401 redirect.
//
// The gateway is chosen at runtime (06 §5.6): the saved connection's origin, else the build-time
// VITE_GATEWAY_ORIGIN, else the page's own origin (the gateway serves the console). A saved token
// goes in the Authorization header, never in a URL; a 401 sends the console to its Connection screen.
// A request that gets no answer at all fails with `GatewayUnreachable`, which the offline banner
// (views/Offline.tsx) and the retry policy (App.tsx) tell apart from the gateway's own errors. Every
// request carries `X-Veyltrace-Client: console`, which makes a browser POST non-simple (the gateway's
// CSRF guard refuses simple ones, ADR 20261204-ak-connections-and-security).
//
// In the phone app every gateway request goes through the app's link instead: a forwarder on
// 127.0.0.1 that speaks TLS to the gateway and accepts only the paired certificate, because a
// webview cannot pin one. The app names its port and key in `window.__VEYLTRACE_LINK__` before the
// page loads; the target origin and the pin travel in headers. The link's own failures carry
// `X-Veyltrace-Link-Error` and become `LinkError` (or `GatewayUnreachable` when the gateway is away).
import type { ConfigLock } from "../../contracts/generated/ts";
import type { ErrorBody, ImportRequest, RunRequest, paths } from "../../contracts/generated/ts/api";
import { type Connection, loadConnection, saveConnection } from "./connection";

/** Dispatched on `window` when the gateway answers 401, so the router can open the Connection screen. */
export const UNAUTHORIZED_EVENT = "veyltrace:unauthorized";
/**
 * Dispatched when the connection in use answers an API route with something other than JSON: no
 * gateway serves that origin. This is the phone app's first start (its own origin only holds the
 * bundled console, which answers every path with index.html) or a console opened from a static host.
 */
export const NO_GATEWAY_EVENT = "veyltrace:no-gateway";
/**
 * Dispatched when the phone app's link refuses the connection in use because the server's
 * certificate is not the paired one: a security warning (someone else may answer at that address),
 * so the router opens the Connection screen to pair again rather than showing "offline".
 */
export const PIN_MISMATCH_EVENT = "veyltrace:pin-mismatch";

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

/** True in the phone app's webview (`tauri://localhost`, `http(s)://tauri.localhost`): its own
 * origin holds only the bundled console, never a gateway, so "same origin" means "not set yet". */
export function pageHasNoGateway(loc: Pick<Location, "protocol" | "hostname"> = window.location): boolean {
  return loc.protocol === "tauri:" || loc.hostname === "tauri.localhost";
}

/**
 * True in the desktop and phone apps, false in a browser: Tauri marks every page its webviews show
 * with `window.isTauri` (the desktop app shows the console from the engine's own address, as a
 * browser would), and the phone apps' bundled console also has an origin of its own.
 */
export function inApp(): boolean {
  return Reflect.get(window, "isTauri") === true || pageHasNoGateway();
}

/** The origin requests really go to, for display; "" when none is set and the page has no gateway. */
export function resolvedOrigin(c: Connection = current): string {
  const origin = gatewayOrigin(c);
  if (origin !== "") return origin;
  return pageHasNoGateway() ? "" : window.location.origin;
}

/** The phone app's pinning forwarder, as the app announces it (ADR 20261204-ak-connections-and-security). */
export interface PhoneLink {
  port: number;
  key: string;
  platform: "android" | "ios";
  /**
   * The phone's model as a readable name ("Moto g35 5G"), from the Android app; iOS sends none. Never
   * a name the person set in the phone's settings.
   */
  device?: string;
}

/** As many characters as the gateway keeps of a device name (devices.clean_name). */
export const DEVICE_NAME_MAX = 64;

/** The link's model name: a string, trimmed and at most DEVICE_NAME_MAX characters, else none. */
function linkDevice(raw: unknown): string | undefined {
  if (typeof raw !== "string") return undefined;
  const name = Array.from(raw.trim()).slice(0, DEVICE_NAME_MAX).join("").trim();
  return name === "" ? undefined : name;
}

/** The phone app's link, or null in a browser and in the desktop app (which need none). */
export function phoneLink(): PhoneLink | null {
  const raw: unknown = Reflect.get(window, "__VEYLTRACE_LINK__");
  if (typeof raw !== "object" || raw === null) return null;
  const port = "port" in raw ? raw.port : undefined;
  const key = "key" in raw ? raw.key : undefined;
  const platform = "platform" in raw ? raw.platform : undefined;
  if (typeof port !== "number" || !Number.isInteger(port) || port <= 0 || port > 65535) return null;
  if (typeof key !== "string" || key === "") return null;
  if (platform !== "android" && platform !== "ios") return null;
  const device = linkDevice("device" in raw ? raw.device : undefined);
  return device === undefined ? { port, key, platform } : { port, key, platform, device };
}

/** Sent on every request: a browser cannot add it to a cross-site form, so POSTs are never "simple". */
const CLIENT_HEADER = { "x-veyltrace-client": "console" } as const;

/** Where a request goes and what it carries, through the phone app's link when there is one. */
interface Target {
  href: string;
  headers: Record<string, string>;
}

function target(c: Connection, path: string, query: Query = {}, extra: Record<string, string> = {}): Target {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const qs = params.toString();
  const rest = `${path}${qs === "" ? "" : `?${qs}`}`;
  const headers: Record<string, string> = { ...extra, ...CLIENT_HEADER };
  if (c.token !== "") headers.authorization = `Bearer ${c.token}`;
  const origin = gatewayOrigin(c);
  const link = phoneLink();
  if (link === null || origin === "") return { href: `${origin}${rest}`, headers };
  headers["x-veyltrace-link"] = link.key;
  headers["x-veyltrace-target"] = origin;
  if (c.pin !== "") headers["x-veyltrace-pin"] = c.pin;
  return { href: `http://127.0.0.1:${String(link.port)}${rest}`, headers };
}

/**
 * A non-2xx gateway response, carrying the `{error: {code, message}}` body (06 §3.1). `body` is the
 * whole parsed answer, for the routes that add to the envelope (the import's per-file reports).
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly body: unknown = null,
  ) {
    super(message);
  }
}

/**
 * No answer at all: `fetch` itself failed. A stopped server, a wrong address, no network and a
 * cross-origin request the browser blocked all look the same from here. `message` is what a person
 * reads; `detail` keeps the browser's own words ("Failed to fetch") for the Details disclosure.
 */
export class GatewayUnreachable extends Error {
  constructor(
    readonly origin: string,
    readonly detail: string,
  ) {
    super("can't reach the Veyltrace server");
    this.name = "GatewayUnreachable";
  }
}

/**
 * The phone app's link refused or failed the request itself (it carries `X-Veyltrace-Link-Error`):
 * `pin_mismatch` (the server's certificate is not the paired one), `tls_failed`, `plain_http_refused`,
 * `bad_target` or `link_key`. Its `unreachable` becomes `GatewayUnreachable` instead.
 */
export class LinkError extends ApiError {
  constructor(status: number, code: string, message: string) {
    super(status, code, message);
    this.name = "LinkError";
  }
}

/** True when the phone app's link found another certificate than the paired one at the address. */
export function isPinMismatch(error: unknown): boolean {
  return error instanceof LinkError && error.code === "pin_mismatch";
}

/** HTTP statuses a proxy in front of the gateway answers when the gateway behind it is away. */
const PROXY_AWAY = new Set([502, 503, 504]);

/**
 * True when a failure says only that no answer came, not that the request was wrong: fetch failed,
 * or a proxy answered 502, 503 or 504 without the gateway's error body. These are retried, and
 * they open the offline banner; every other error is the gateway's own answer.
 */
export function isUnreachable(error: unknown): boolean {
  if (error instanceof GatewayUnreachable) return true;
  return error instanceof ApiError && error.code === "http_error" && PROXY_AWAY.has(error.status);
}

function isAbort(error: unknown): boolean {
  return typeof error === "object" && error !== null && "name" in error && error.name === "AbortError";
}

/** `fetch`, with a failure to get any answer turned into `GatewayUnreachable` (an abort stays an abort). */
async function reach(c: Connection, target: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(target, init);
  } catch (error) {
    if (isAbort(error)) throw error;
    const where = resolvedOrigin(c) === "" ? "this page's origin" : resolvedOrigin(c);
    throw new GatewayUnreachable(where, error instanceof Error ? error.message : String(error));
  }
}

type Query = Record<string, string | number | undefined>;

/** A gateway route of the generated `paths` map that answers `method`. */
type Route<M extends "get" | "post"> = {
  [P in keyof paths]: paths[P] extends Record<M, unknown> ? P : never;
}[keyof paths];
type Operation<P extends keyof paths, M extends "get" | "post"> =
  paths[P] extends Record<M, infer O> ? O : never;
type JsonOf<R> = R extends { content: { "application/json": infer B } } ? B : never;
/** The JSON body of the route's success response (200, else 201, else 202). */
type Ok<O> = O extends { responses: infer R }
  ? R extends { 200: infer A }
    ? JsonOf<A>
    : R extends { 201: infer C }
      ? JsonOf<C>
      : R extends { 202: infer B }
        ? JsonOf<B>
        : never
  : never;
/** The route's path parameters (none: an empty object). */
type PathParams<O> = O extends { parameters: { path: infer PP } } ? PP : Record<string, never>;

/** One URL path segment: a route param that decodes to "?", "#" or "../" must not reach another path. */
const seg = (part: string): string => encodeURIComponent(part);

/** `template` with each `{name}` replaced by its encoded parameter. */
function fill(template: string, params: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => {
    const value = params[name];
    if (value === undefined) throw new Error(`missing path parameter ${name} for ${template}`);
    return seg(value);
  });
}

async function failure(response: Response, c: Connection): Promise<ApiError | GatewayUnreachable> {
  const body = (await response.json().catch(() => null)) as ErrorBody | null;
  if (response.headers.get("x-veyltrace-link-error") !== null) {
    const code = body?.error.code ?? "link_error";
    const message = body?.error.message ?? `HTTP ${String(response.status)}`;
    // The link answered for a gateway that did not: the same as no answer at all.
    if (code === "unreachable") return new GatewayUnreachable(gatewayOrigin(c), message);
    if (code === "pin_mismatch" && c === current) window.dispatchEvent(new Event(PIN_MISMATCH_EVENT));
    return new LinkError(response.status, code, message);
  }
  // Only the connection in use is "unauthorized"; testing another one on the Connection screen
  // reports its 401 inline instead.
  if (response.status === 401 && c === current) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  return new ApiError(
    response.status,
    body?.error.code ?? "http_error",
    body?.error.message ?? `HTTP ${String(response.status)}`,
    body,
  );
}

interface Init {
  method?: string;
  body?: string;
}

async function send(path: string, query: Query, init: Init, c: Connection): Promise<Response> {
  const extra: Record<string, string> = init.body === undefined ? {} : { "content-type": "application/json" };
  const to = target(c, path, query, extra);
  const response = await reach(c, to.href, { ...init, headers: to.headers });
  if (!response.ok) throw await failure(response, c);
  return response;
}

/** The JSON body of a gateway answer; anything else means no gateway serves this origin. */
async function json<T>(response: Response, c: Connection): Promise<T> {
  const type = response.headers.get("content-type") ?? "";
  if (!type.includes("json")) {
    if (c === current) window.dispatchEvent(new Event(NO_GATEWAY_EVENT));
    const where = gatewayOrigin(c) === "" ? "this page's origin" : gatewayOrigin(c);
    throw new ApiError(response.status, "not_a_gateway", `no Veyltrace gateway answered at ${where}`);
  }
  return (await response.json()) as T;
}

async function get<P extends Route<"get">>(
  route: P,
  params: PathParams<Operation<P, "get">>,
  query: Query = {},
  c: Connection = current,
): Promise<Ok<Operation<P, "get">>> {
  const path = fill(route, params as Record<string, string>);
  return json<Ok<Operation<P, "get">>>(await send(path, query, {}, c), c);
}

async function post<P extends Route<"post">>(
  route: P,
  params: PathParams<Operation<P, "post">>,
  body?: unknown,
  c: Connection = current,
): Promise<Ok<Operation<P, "post">>> {
  const init: Init = body === undefined ? { method: "POST" } : { method: "POST", body: JSON.stringify(body) };
  const path = fill(route, params as Record<string, string>);
  return json<Ok<Operation<P, "post">>>(await send(path, {}, init, c), c);
}

/** POST a body serialised by `jsonBody`, so a large one is measured and sent without another copy. */
async function postJson<P extends Route<"post">>(
  route: P,
  params: PathParams<Operation<P, "post">>,
  body: string,
  c: Connection = current,
): Promise<Ok<Operation<P, "post">>> {
  const path = fill(route, params as Record<string, string>);
  return json<Ok<Operation<P, "post">>>(await send(path, {}, { method: "POST", body }, c), c);
}

declare const jsonOf: unique symbol;
/** The JSON text of a `T`, made only by `jsonBody`: the type keeps which request it is. */
export type JsonBody<T> = string & { readonly [jsonOf]: T };

/** Serialise a request once (Import.tsx measures the bytes the gateway will count, then sends it). */
export function jsonBody<T>(value: T): JsonBody<T> {
  return JSON.stringify(value) as JsonBody<T>;
}

export interface EvidenceQuery {
  candidate?: string | undefined;
  kind?: string | undefined;
  origin?: string | undefined;
  limit: number;
  offset: number;
}

export const api = {
  /** `c` tests a connection other than the one in use (the Connection screen). */
  health: (c?: Connection) => get("/api/v1/health", {}, {}, c),
  datasets: (c?: Connection) => get("/api/v1/datasets", {}, {}, c),
  cases: (dataset: string, limit: number, offset: number) =>
    get("/api/v1/cases", {}, { dataset, limit, offset }),
  caseManifest: (dataset: string, caseId: string) =>
    get("/api/v1/cases/{dataset}/{case_id}", { dataset, case_id: caseId }),
  runs: (dataset: string) => get("/api/v1/runs", {}, { dataset }),
  /** Cases and runs of every dataset matching every word of `q`; the gateway's default limit when
   * `limit` is omitted (`api.search_limit`). */
  search: (q: string, limit?: number) => get("/api/v1/search", {}, { q, limit }),
  run: (runId: string) => get("/api/v1/runs/{run_id}", { run_id: runId }),
  startRun: (request: RunRequest) => post("/api/v1/runs", {}, request),
  verdict: (runId: string) => get("/api/v1/runs/{run_id}/verdict", { run_id: runId }),
  card: (runId: string) => get("/api/v1/runs/{run_id}/card", { run_id: runId }),
  alert: (runId: string) => get("/api/v1/runs/{run_id}/alert", { run_id: runId }),
  runManifest: (runId: string) => get("/api/v1/runs/{run_id}/run-manifest", { run_id: runId }),
  /** OpenAPI types this route as JsonValue (its schema is recursive, gen_contracts.py); the body is
   * the run's config.lock.json, so it is typed with the contract's own ConfigLock. */
  configLock: async (runId: string) =>
    (await get("/api/v1/runs/{run_id}/config-lock", { run_id: runId })) as unknown as ConfigLock,
  evidence: (runId: string, q: EvidenceQuery) =>
    get("/api/v1/runs/{run_id}/evidence", { run_id: runId }, { ...q }),
  atom: (runId: string, atomId: string) =>
    get("/api/v1/runs/{run_id}/evidence/{atom_id}", { run_id: runId, atom_id: atomId }),
  graph: (runId: string) => get("/api/v1/runs/{run_id}/graph", { run_id: runId }),
  onsets: (runId: string) => get("/api/v1/runs/{run_id}/onsets", { run_id: runId }),
  changes: (runId: string) => get("/api/v1/runs/{run_id}/changes", { run_id: runId }),
  /** At most `api.series_max_points` points per series, chosen by the gateway (display only). */
  series: (runId: string, service: string, signal: string) =>
    get("/api/v1/runs/{run_id}/series", { run_id: runId }, { service, signal }),
  /** 404 `artifact_missing` when AI was off (no proposals.json). */
  proposals: (runId: string) => get("/api/v1/runs/{run_id}/proposals", { run_id: runId }),
  /** The trace lines and the gateway's hash-chain check; 404 when AI was off. */
  agentTrace: (runId: string) => get("/api/v1/runs/{run_id}/agent-trace", { run_id: runId }),
  receipt: (runId: string) => get("/api/v1/runs/{run_id}/receipt", { run_id: runId }),
  /** card.md as text: fetched with the token, so the download works behind auth too. */
  cardMarkdown: async (runId: string) =>
    (await send(fill("/api/v1/runs/{run_id}/card.md", { run_id: runId }), {}, {}, current)).text(),
  startReplay: (runId: string) => post("/api/v1/runs/{run_id}/replay", { run_id: runId }),
  /** 404 `replay_not_found` until a replay was requested (replays live in gateway memory). */
  replay: (runId: string) => get("/api/v1/runs/{run_id}/replay", { run_id: runId }),
  /** 503 `live_disabled` when the gateway runs without `live.enabled` (06 §3.4). */
  liveStatus: () => get("/api/v1/live/status", {}),
  /** The entry services' RED series of the buffer (display only, 06 §3.4). */
  liveSeries: () => get("/api/v1/live/series", {}),
  /** "Diagnose now": snapshot the last `beforeMin` minutes (gateway default when omitted), queue the runs. */
  liveDiagnose: (beforeMin?: number) =>
    post("/api/v1/live/diagnose", {}, beforeMin === undefined ? {} : { before_min: beforeMin }),
  /** Imports on this machine, newest first, and the size and file limits of a new one (06 §3.7). */
  imports: () => get("/api/v1/imports", {}),
  /**
   * Turn exported OTLP/JSON files into a case (201). 422 `import_invalid` (and the time refusals)
   * carry every file's report in `ApiError.body` (`ImportRejected`); 413 when the files are too big.
   */
  /** The body is serialised by the caller (`jsonBody`), which checks its size against the cap first. */
  importTelemetry: (body: JsonBody<ImportRequest>) => postJson("/api/v1/imports", {}, body),
  /** Run an imported case with the live alert protocol, as "Diagnose now" would (06 §3.7). */
  diagnoseImport: (caseId: string, aiMode?: "off" | "record") =>
    post(
      "/api/v1/imports/{case_id}/diagnose",
      { case_id: caseId },
      aiMode === undefined ? {} : { ai_mode: aiMode },
    ),
  /** Paired devices; 403 `admin_required` unless this is the gateway's computer or an admin device. */
  devices: () => get("/api/v1/devices", {}),
  /** A one-time pairing code (201), its QR code and where devices should connect; admin only. */
  createPairing: (scope?: "device" | "admin") =>
    post("/api/v1/pairing", {}, scope === undefined ? {} : { scope }),
  /** Forget a device: its token fails on its next request. */
  revokeDevice: (deviceId: string) => post("/api/v1/devices/{device_id}/revoke", { device_id: deviceId }),
  /** Give a device another name (cleaned by the gateway); admin only; 409 for the v1.0 token. */
  renameDevice: (deviceId: string, name: string) =>
    post("/api/v1/devices/{device_id}/rename", { device_id: deviceId }, { name }),
  /**
   * Trade a pairing code for this device's own token (201), at `gateway` rather than the connection
   * in use: no token is sent (the code is the credential), only the origin and the pin. 401
   * `pairing_refused` for a wrong, expired or used code; 429 `rate_limited` after too many tries.
   */
  claimPairing: (gateway: Connection, code: string, name: string) =>
    post(
      "/api/v1/pairing/claim",
      {},
      { code, name },
      { origin: gateway.origin, token: "", pin: gateway.pin },
    ),
};

/** What the phone app's alert watcher is doing (its link's `/__veyltrace/watch`, not a gateway route). */
export interface LinkWatchStatus {
  enabled: boolean;
  background: boolean;
  /** "refused": the gateway no longer accepts the saved token (a revoked device). */
  state: "off" | "connecting" | "connected" | "retrying" | "refused";
  notifications: "granted" | "denied" | "prompt" | "unknown";
  /** Android only: a foreground service keeps watching with the screen off. */
  background_supported: boolean;
  last_alert: string | null;
}

/** Turn the phone app's alert watcher on or off, for the saved connection. */
export interface LinkWatchRequest {
  enabled: boolean;
  background: boolean;
  target: string;
  pin: string | null;
  token: string;
}

/** A request to the phone app's link itself (`/__veyltrace/...`); fails when there is no link. */
async function linkRequest<T>(path: string, init: RequestInit, extra: Record<string, string>): Promise<T> {
  const link = phoneLink();
  if (link === null) throw new Error("no phone-app link on this page");
  const href = `http://127.0.0.1:${String(link.port)}${path}`;
  const headers = { ...extra, ...CLIENT_HEADER, "x-veyltrace-link": link.key };
  let response: Response;
  try {
    response = await fetch(href, { ...init, headers });
  } catch (error) {
    if (isAbort(error)) throw error;
    // The app's own link, not the gateway, gave no answer: not a reason for the offline banner.
    const detail = error instanceof Error ? error.message : String(error);
    throw new LinkError(0, "link_down", `the app's secure link did not answer (${detail})`);
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as ErrorBody | null;
    const code = body?.error.code ?? "link_error";
    const message = body?.error.message ?? `HTTP ${String(response.status)}`;
    const where = extra["x-veyltrace-target"] ?? href;
    if (code === "unreachable") throw new GatewayUnreachable(where, message);
    throw new LinkError(response.status, code, message);
  }
  return (await response.json()) as T;
}

/** The SHA-256 (64 hex) of the certificate `target` (an https origin) presents, for a person to compare. */
export async function linkPeer(gateway: string): Promise<string> {
  const body = await linkRequest<{ fingerprint: string }>(
    "/__veyltrace/peer",
    {},
    { "x-veyltrace-target": gateway },
  );
  return body.fingerprint;
}

export function linkWatchStatus(): Promise<LinkWatchStatus> {
  return linkRequest<LinkWatchStatus>("/__veyltrace/watch", {}, {});
}

export function linkWatch(body: LinkWatchRequest): Promise<LinkWatchStatus> {
  return linkRequest<LinkWatchStatus>(
    "/__veyltrace/watch",
    { method: "POST", body: JSON.stringify(body) },
    { "content-type": "application/json" },
  );
}

const WATCH_OFF: LinkWatchRequest = { enabled: false, background: false, target: "", pin: null, token: "" };

/**
 * Point the phone app's alert watcher at `next`: an enabled watcher follows a connection that has a
 * token; otherwise it is turned off, and the app forgets its saved copy of the old target and token.
 * A watcher whose state cannot be read is turned off too, so it never keeps old credentials.
 */
export async function syncWatch(next: Connection): Promise<LinkWatchStatus | null> {
  try {
    let status: LinkWatchStatus | null = null;
    try {
      status = await linkWatchStatus();
    } catch {
      status = null;
    }
    if (status?.enabled === true && next.origin !== "" && next.token !== "")
      return await linkWatch({
        enabled: true,
        background: status.background,
        target: next.origin,
        pin: next.pin === "" ? null : next.pin,
        token: next.token,
      });
    return await linkWatch(WATCH_OFF);
  } catch {
    // The link did not take it (its own failure is shown by the Phone alerts card on its next poll).
    return null;
  }
}

/**
 * Save `next` on this device, use it for every later call, and, in the phone app, keep the alert
 * watcher in step when the origin, token or pin changed. Every path that changes the saved
 * connection (Save, Forget, a claimed pairing, revoking this device) goes through here.
 */
export function switchConnection(next: Connection): Promise<LinkWatchStatus | null> {
  const before = current;
  saveConnection(next);
  current = next;
  const same = before.origin === next.origin && before.token === next.token && before.pin === next.pin;
  if (same || phoneLink() === null) return Promise.resolve(null);
  return syncWatch(next);
}

/** One server-sent event: its `event:` name and its `data:` text (06 §3.2 run events). */
export interface SseMessage {
  event: string;
  data: string;
  /** The message's `id:` field, when it has one (the live stream numbers its events). */
  id?: string;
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
    let id: string | undefined;
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line === "" || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
      else if (field === "id") id = value;
    }
    if (data.length > 0 || event !== "message") {
      const message: SseMessage = { event, data: data.join("\n") };
      if (id !== undefined) message.id = id;
      messages.push(message);
    }
  }
  return { messages, rest };
}

/** Read one event stream until it ends (fetch + a streamed body; module comment of streamRunEvents). */
async function streamEvents(
  path: string,
  onMessage: (message: SseMessage) => void,
  signal: AbortSignal,
  lastEventId?: string,
  onOpen?: () => void,
): Promise<void> {
  const c = current;
  const extra: Record<string, string> = { accept: "text/event-stream" };
  if (lastEventId !== undefined) extra["last-event-id"] = lastEventId;
  const to = target(c, path, {}, extra);
  const response = await reach(c, to.href, { headers: to.headers, signal });
  if (!response.ok) throw await failure(response, c);
  if (response.body === null) throw new Error("the event stream has no body");
  onOpen?.();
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

/**
 * Read `GET /runs/{id}/events` until it ends, calling `onMessage` per event. Uses fetch rather than
 * EventSource, which cannot send the Authorization header (the token never goes in a URL). Rejects
 * when the stream cannot be opened or breaks, so the caller can fall back to polling.
 */
export function streamRunEvents(
  runId: string,
  onMessage: (message: SseMessage) => void,
  signal: AbortSignal,
): Promise<void> {
  return streamEvents(fill("/api/v1/runs/{run_id}/events", { run_id: runId }), onMessage, signal);
}

/**
 * Read `GET /live/events` (06 §3.4) until it ends or breaks. `lastEventId` is sent as the
 * `Last-Event-ID` header on a reconnect, so the gateway replays the events missed meanwhile; the
 * caller keeps the last id it saw and reconnects (EventSource would do this, but cannot send the token).
 */
export function streamLiveEvents(
  onMessage: (message: SseMessage) => void,
  signal: AbortSignal,
  lastEventId?: string,
  onOpen?: () => void,
): Promise<void> {
  return streamEvents("/api/v1/live/events", onMessage, signal, lastEventId, onOpen);
}
