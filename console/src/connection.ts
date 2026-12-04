// Runtime gateway connection (docs/06 §5.6): which gateway the console talks to, the bearer token it
// sends and, for a gateway with a self-signed certificate, the certificate's SHA-256 that the phone
// app's link pins (ADR 20261204-ak-connections-and-security). Same origin by default (the gateway
// serves the console); a phone or a split demo saves another origin and its own device token, which
// pairing fills in. This and the theme are the console's only runtime state, kept in this device's
// localStorage and never sent anywhere else. In the Android app the token alone is kept apart, in the
// app's vault (vault.ts: encrypted with a key in the Android Keystore), never in localStorage.

export interface Connection {
  /** `http(s)://host[:port]` without a trailing slash, or "" for the page's own origin. */
  origin: string;
  /** This device's bearer token, or "" when the gateway needs none. */
  token: string;
  /** The gateway certificate's SHA-256 (64 lower-case hex) that the phone app pins, or "" for none. */
  pin: string;
}

const KEY = "veyltrace.connection";
const EMPTY: Connection = { origin: "", token: "", pin: "" };
const FINGERPRINT = /^[0-9a-f]{64}$/i;

/** `text` as a pin (64 lower-case hex), or null when it is not a SHA-256 in hex. */
export function normalisePin(text: string): string | null {
  const trimmed = text.trim();
  return FINGERPRINT.test(trimmed) ? trimmed.toLowerCase() : null;
}

/**
 * Where the token is kept instead of localStorage: the Android app's vault (vault.ts). While one is
 * set, `loadConnection` takes the token from it, and `saveConnection` hands the token to it and writes
 * only the origin and the pin to localStorage. Null everywhere else (browser, desktop app, iOS).
 */
export interface TokenStore {
  /** The token in force ("" for none). */
  token: () => string;
  /** Keep `token` from now on ("" forgets it). */
  keep: (token: string) => void;
}

let tokenStore: TokenStore | null = null;

/** Set (or, with null, remove) the store that keeps the token instead of localStorage. */
export function setTokenStore(store: TokenStore | null): void {
  tokenStore = store;
}

/**
 * The connection as localStorage holds it, with the token if one is there. In the Android app that is
 * only a token saved before the vault existed, which vault.ts moves into the vault once. Read once per
 * call: storage can be blocked (private window), so every access is guarded.
 */
export function readStoredConnection(): Connection {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === null) return EMPTY;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return EMPTY;
    const origin = "origin" in parsed && typeof parsed.origin === "string" ? parsed.origin : "";
    const token = "token" in parsed && typeof parsed.token === "string" ? parsed.token : "";
    // Saved before v1.1: no pin.
    const pin = "pin" in parsed && typeof parsed.pin === "string" ? (normalisePin(parsed.pin) ?? "") : "";
    return { origin: normaliseOrigin(origin) ?? "", token, pin };
  } catch {
    return EMPTY;
  }
}

/** Write the origin and the pin to localStorage without any token (the vault keeps it). */
export function writeStoredConnectionWithoutToken(connection: Connection): void {
  write(
    connection.origin === "" && connection.pin === ""
      ? null
      : { origin: connection.origin, pin: connection.pin },
  );
}

function write(value: object | null): void {
  try {
    if (value === null) window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, JSON.stringify(value));
  } catch {
    // Storage blocked: the connection then lasts until the page reloads (kept in memory by callers).
  }
}

/** The saved connection: localStorage, with the token from the token store when one is set. */
export function loadConnection(): Connection {
  const stored = readStoredConnection();
  return tokenStore === null ? stored : { ...stored, token: tokenStore.token() };
}

export function saveConnection(connection: Connection): void {
  if (tokenStore !== null) {
    writeStoredConnectionWithoutToken(connection);
    tokenStore.keep(connection.token);
    return;
  }
  const empty = connection.origin === "" && connection.token === "" && connection.pin === "";
  write(empty ? null : connection);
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

const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);

/**
 * True for a plain `http://` origin on another machine. Plain HTTP is loopback only (adb reverse, a
 * gateway on this computer): anything else must be HTTPS, so pairing refuses it before sending a code.
 */
export function isPlainRemote(origin: string): boolean {
  try {
    const url = new URL(origin);
    return url.protocol === "http:" && !LOOPBACK.has(url.hostname);
  } catch {
    return false;
  }
}

/**
 * What a pairing QR code says (06 §3.6). v1 (gateways before v1.1) carried the token itself; v2
 * carries a one-time code to claim a token with, and the certificate's fingerprint when the gateway
 * uses a self-signed one (`pin` "" when it has a public certificate or speaks loopback HTTP).
 */
export type Pairing =
  { version: 1; origin: string; token: string } | { version: 2; origin: string; code: string; pin: string };

/**
 * The pairing from the QR code's compact JSON — `{"token","url","veyltrace_pair":1}` or
 * `{"code","url","veyltrace_pair":2,"fp"?}` — or null when the text is not a pairing payload, has an
 * unknown version, a malformed fingerprint, or (v2) a plain-HTTP address on another machine.
 */
export function parsePairing(text: string): Pairing | null {
  let body: unknown;
  try {
    body = JSON.parse(text.trim());
  } catch {
    return null;
  }
  if (typeof body !== "object" || body === null) return null;
  if (!("url" in body) || typeof body.url !== "string") return null;
  const origin = normaliseOrigin(body.url);
  if (origin === null || origin === "") return null;
  const version = "veyltrace_pair" in body ? body.veyltrace_pair : undefined;
  if (version === 1) {
    if (!("token" in body) || typeof body.token !== "string") return null;
    return { version: 1, origin, token: body.token };
  }
  if (version === 2) {
    if (!("code" in body) || typeof body.code !== "string" || body.code.trim() === "") return null;
    if (isPlainRemote(origin)) return null;
    let pin = "";
    if ("fp" in body) {
      const fp = typeof body.fp === "string" ? normalisePin(body.fp) : null;
      if (fp === null) return null;
      pin = fp;
    }
    return { version: 2, origin, code: body.code.trim(), pin };
  }
  return null;
}

/** A certificate fingerprint as people compare it: upper case, in groups of four ("AB12 CD34 …"). */
export function formatFingerprint(hex: string): string {
  return (hex.toUpperCase().match(/.{1,4}/g) ?? []).join(" ");
}
