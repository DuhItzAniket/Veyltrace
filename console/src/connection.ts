// Runtime gateway connection (docs/06 §5.6): which gateway the console talks to and the bearer token
// it sends. Same origin by default (the gateway serves the console); a phone or a split demo saves
// another origin and the per-install token on the Connection screen. This and the theme are the
// console's only runtime state, kept in this device's localStorage and never sent anywhere else.

export interface Connection {
  /** `http(s)://host[:port]` without a trailing slash, or "" for the page's own origin. */
  origin: string;
  /** The gateway's per-install bearer token, or "" when the gateway needs none. */
  token: string;
}

const KEY = "veyltrace.connection";
const EMPTY: Connection = { origin: "", token: "" };

/** Read once per call: storage can be blocked (private window), so every access is guarded. */
export function loadConnection(): Connection {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === null) return EMPTY;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return EMPTY;
    const origin = "origin" in parsed && typeof parsed.origin === "string" ? parsed.origin : "";
    const token = "token" in parsed && typeof parsed.token === "string" ? parsed.token : "";
    return { origin: normaliseOrigin(origin) ?? "", token };
  } catch {
    return EMPTY;
  }
}

export function saveConnection(connection: Connection): void {
  try {
    if (connection.origin === "" && connection.token === "") window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, JSON.stringify(connection));
  } catch {
    // Storage blocked: the connection then lasts until the page reloads (kept in memory by callers).
  }
}

/**
 * `https://host:port` from what a person typed (scheme required, path, query and hash dropped), ""
 * for an empty field, or null when it is not an http(s) URL.
 */
export function normaliseOrigin(text: string): string | null {
  const trimmed = text.trim();
  if (trimmed === "") return "";
  try {
    const url = new URL(trimmed);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return url.origin;
  } catch {
    return null;
  }
}

/** The `veyltrace_pair` version `python -m veyltrace_gateway pair` writes into its QR code (06 §3.6). */
const PAIR_VERSION = 1;

/**
 * `{origin, token}` from the pairing text (the QR code's compact JSON
 * `{"token": ..., "url": ..., "veyltrace_pair": 1}`), or null when the text is not a pairing payload.
 */
export function parsePairing(text: string): Connection | null {
  let body: unknown;
  try {
    body = JSON.parse(text.trim());
  } catch {
    return null;
  }
  if (typeof body !== "object" || body === null) return null;
  if (!("veyltrace_pair" in body) || body.veyltrace_pair !== PAIR_VERSION) return null;
  if (!("url" in body) || typeof body.url !== "string") return null;
  if (!("token" in body) || typeof body.token !== "string") return null;
  const origin = normaliseOrigin(body.url);
  if (origin === null || origin === "") return null;
  return { origin, token: body.token };
}
