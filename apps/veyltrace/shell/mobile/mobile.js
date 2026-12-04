// The phone app's stand-in Connection screen: check the engine and the token, and save the
// connection under the console's key. It does not open the console the engine serves: that console
// runs on the engine's origin, never sees the token saved here, and would answer every request
// with 401. A phone app built with a console that has its own Connection screen (same app origin,
// same key) picks the saved connection up.
import {
  AUTH_PROBE_PATH,
  HEALTH_PATH,
  authHeaders,
  explainFailure,
  normaliseOrigin,
  parsePairing,
  readConnection,
  writeConnection,
} from "./connect-lib.js";

/** Per-request timeout (a priori: a LAN answer takes milliseconds, a sleeping laptop never answers). */
const REQUEST_TIMEOUT_MS = 8000;

const $ = (id) => document.getElementById(id);
const form = $("connect");
const pairing = $("pairing");
const originField = $("origin");
const tokenField = $("token");
const go = $("go");
const statusLine = $("status");

function show(text, tone) {
  statusLine.textContent = text;
  statusLine.dataset.tone = tone ?? "";
}

async function get(url, token) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), REQUEST_TIMEOUT_MS);
  try {
    const res = await fetch(url, { headers: authHeaders(token), signal: ctrl.signal, cache: "no-store" });
    return { status: res.status, body: res.ok ? await res.json().catch(() => null) : null };
  } catch {
    return { status: 0, body: null };
  } finally {
    clearTimeout(timer);
  }
}

async function connect(origin, token) {
  go.disabled = true;
  show(`Checking ${origin} …`, "busy");
  try {
    const health = await get(origin + HEALTH_PATH, "");
    if (health.status !== 200 || typeof health.body?.version !== "string") {
      show(explainFailure("health", health.status === 200 ? 502 : health.status, origin), "bad");
      return;
    }
    const auth = await get(origin + AUTH_PROBE_PATH, token);
    if (auth.status !== 200) {
      show(explainFailure("auth", auth.status, origin), "bad");
      return;
    }
    writeConnection(window.localStorage, { origin, token });
    show(
      `Veyltrace ${health.body.version} answers and accepts the token; the connection is saved. ` +
        "This build of the app has only this stand-in screen and cannot show your runs yet: " +
        "install an app built with the console's Connection screen, which uses the saved connection.",
      "warn",
    );
  } finally {
    go.disabled = false;
  }
}

pairing.addEventListener("input", () => {
  const paired = parsePairing(pairing.value);
  if (paired === null) {
    if (pairing.value.trim() !== "") show("That is not a Veyltrace pairing code.", "warn");
    return;
  }
  originField.value = paired.origin;
  tokenField.value = paired.token;
  show("Pairing code read. Tap Connect.", "ok");
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const origin = normaliseOrigin(originField.value);
  if (origin === null || origin === "") {
    show("Enter the engine address, for example http://192.168.1.20:8765.", "warn");
    originField.focus();
    return;
  }
  originField.value = origin;
  void connect(origin, tokenField.value.trim());
});

$("forget").addEventListener("click", () => {
  writeConnection(window.localStorage, { origin: "", token: "" });
  pairing.value = "";
  originField.value = "";
  tokenField.value = "";
  show("Forgotten. This phone no longer keeps an engine address or token.", "");
});

// Prefill from the last connection.
const saved = readConnection(window.localStorage);
originField.value = saved.origin;
tokenField.value = saved.token;
if (saved.origin !== "") show(`Last engine: ${saved.origin}. Tap Connect to check it again.`, "");
