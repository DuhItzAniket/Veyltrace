// Pure helpers of the phone app's stand-in Connection screen (no DOM, so node --test can load them).
// Same storage key and shape as the console's own connection (console/src/connection.ts), so a
// later console build with its own Connection screen finds what was entered here.

export const CONNECTION_KEY = "veyltrace.connection";
export const HEALTH_PATH = "/api/v1/health";
/** An endpoint behind the token (any authenticated GET works; runs is the cheapest). */
export const AUTH_PROBE_PATH = "/api/v1/runs";
/** The pairing payload version this page understands (veyltrace_gateway.pair, PAIR_VERSION). */
export const PAIR_VERSION = 1;

/**
 * `http(s)://host[:port]` from what a person typed, "" for an empty field, or null when it is not
 * an http(s) URL. A bare host gets `http://`, because that is what a LAN pairing prints.
 */
export function normaliseOrigin(text) {
  const trimmed = String(text ?? "").trim();
  if (trimmed === "") return "";
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
  try {
    const url = new URL(withScheme);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    if (url.hostname === "") return null;
    return url.origin;
  } catch {
    return null;
  }
}

/** `{origin, token}` from the pairing QR code's text, or null when it is not a pairing payload. */
export function parsePairing(text) {
  const trimmed = String(text ?? "").trim();
  if (trimmed === "") return null;
  let body;
  try {
    body = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (typeof body !== "object" || body === null) return null;
  if (body.veyltrace_pair !== PAIR_VERSION) return null;
  if (typeof body.url !== "string" || typeof body.token !== "string") return null;
  const origin = normaliseOrigin(body.url);
  if (origin === null || origin === "") return null;
  return { origin, token: body.token };
}

/** The saved connection, or an empty one when storage is blocked, absent or malformed. */
export function readConnection(storage) {
  try {
    const raw = storage.getItem(CONNECTION_KEY);
    if (raw === null) return { origin: "", token: "" };
    const parsed = JSON.parse(raw);
    const origin = typeof parsed?.origin === "string" ? (normaliseOrigin(parsed.origin) ?? "") : "";
    const token = typeof parsed?.token === "string" ? parsed.token : "";
    return { origin, token };
  } catch {
    return { origin: "", token: "" };
  }
}

export function writeConnection(storage, connection) {
  try {
    if (connection.origin === "" && connection.token === "") storage.removeItem(CONNECTION_KEY);
    else storage.setItem(CONNECTION_KEY, JSON.stringify(connection));
    return true;
  } catch {
    return false;
  }
}

/** Request headers for the gateway: the bearer token only when there is one. */
export function authHeaders(token) {
  return token === "" ? {} : { Authorization: `Bearer ${token}` };
}

/**
 * What a failed check means for the person holding the phone. `stage` is "health" or "auth";
 * `status` is the HTTP status, or 0 when the request never got an answer.
 */
export function explainFailure(stage, status, origin) {
  if (status === 0) {
    const tls = origin.startsWith("https:")
      ? " If the engine uses its own TLS certificate, install that certificate on this phone first."
      : "";
    return (
      `No answer from ${origin}. Check that the engine is running with --allow-lan (or Listen on the ` +
      `local network), that this phone is on the same network, and the address and port.${tls}`
    );
  }
  if (stage === "auth" && (status === 401 || status === 403)) {
    return "The engine refused the token. Pair again on the computer and enter the new token.";
  }
  if (stage === "health") return `${origin} answered ${status}, so it is not a Veyltrace engine.`;
  return `The engine answered ${status}.`;
}
