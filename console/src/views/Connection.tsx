// Connection screen (docs/06 §5.6): which gateway this console talks to and the bearer token it
// sends. Empty URL = the page's own origin (the gateway serves the console). "Test" checks both
// /health (reachable, version; exempt from auth) and /datasets (the token is accepted) before
// anything is saved. The shell routes here with `?reason=unauthorized` on a 401, with
// `?reason=no-gateway` when the origin in use serves no API (the phone app's first start) and with
// `?reason=pin-mismatch` when the phone app's link finds another certificate than the paired one,
// passing the page it came from. A successful test drops that notice from the URL, and Save replaces
// this history entry with the page to continue on, so Back never returns to a stale notice.
//
// Pairing comes first (ADR 20261204-ak-connections-and-security): the phone app scans the computer's
// QR code; anyone can type the server address and the one-time code; the QR code's text can still be
// pasted. A v2 code is claimed for this device's own token, which is saved at once and never shown;
// in the phone app a typed https address first shows the server certificate's fingerprint for the
// person to compare, and only a confirmed one is pinned. A v1 code (gateways before v1.1) fills in
// the form as before. The phone alerts and the theme choice sit beside it, so this is the one
// settings page.
import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation, useNavigate, useSearchParams } from "react-router";

import type { Health } from "../../../contracts/generated/ts/api";
import {
  ApiError,
  DEVICE_NAME_MAX,
  GatewayUnreachable,
  LinkError,
  type PhoneLink,
  api,
  connection,
  gatewayOrigin,
  isPinMismatch,
  isUnreachable,
  linkPeer,
  pageHasNoGateway,
  phoneLink,
  resolvedOrigin,
  switchConnection,
} from "../api";
import {
  type Pairing,
  type Connection as Saved,
  formatFingerprint,
  isPlainRemote,
  normaliseOrigin,
  normalisePin,
  parsePairing,
} from "../connection";
import { cancelScan, requestCameraPermission, scanQr } from "../scanner";
import { vaultActive } from "../vault";
import { useDocumentTitle } from "../title";
import { healthNote } from "./Health";
import { PhoneAlerts } from "./PhoneAlerts";
import { type ScanSession, startScanSession } from "./scanSession";
import { ThemeSwitch } from "./ThemeSwitch";
import { ErrorDetails } from "./ui";

type TestResult =
  | { kind: "ok"; health: Health }
  | { kind: "unauthorized"; tokenSent: boolean }
  | { kind: "error"; text: string; error: Error };

const PLAIN_HTTP =
  "Plain http:// works only for this device itself (127.0.0.1). Use the https:// address that the computer shows.";
const REFUSED = "This code is wrong, expired or already used. Make a new one on the computer.";
const PIN_MISMATCH =
  "The server presents another certificate than the one this device paired with. Someone else may be answering at this address. Pair this device again from the computer (Devices > Pair a device), and do not continue if nobody replaced the server's certificate.";

/** What a failed test means, in words a person can act on; the error itself goes under Details. */
function testFailureText(error: Error, where: string): string {
  if (isPinMismatch(error)) return PIN_MISMATCH;
  if (error instanceof LinkError && error.code === "plain_http_refused") return PLAIN_HTTP;
  if (error instanceof LinkError && error.code === "tls_failed")
    return `Could not set up a secure connection to ${where}. Check the address and the port (https://, the port that the computer shows).`;
  if (isUnreachable(error))
    return `Can't reach ${where}. Check the address and port, that Veyltrace is running there, and that this device can reach it (the same Wi-Fi, or Tailscale).`;
  if (error instanceof ApiError && error.code === "not_a_gateway")
    return `Something answers at ${where}, but it is not a Veyltrace server. Check the address and the port.`;
  if (error instanceof ApiError)
    return `The server answered with an error: ${error.message.replace(/\.$/, "")}.`;
  return "The test did not finish: something unexpected went wrong.";
}

/** What a failed pairing claim means; the error itself goes under Details. */
function claimFailureText(error: Error, where: string): string {
  if (error instanceof ApiError && error.status === 401 && error.code === "pairing_refused") return REFUSED;
  if (error instanceof ApiError && error.status === 429) return "Too many tries; wait a minute.";
  return testFailureText(error, where);
}

/** A short guess at this device's kind, from the browser's user agent string. */
function platformGuess(ua: string): string {
  if (ua.includes("iPhone")) return "iPhone";
  if (ua.includes("iPad")) return "iPad";
  if (ua.includes("Android")) return "Android";
  if (ua.includes("CrOS")) return "ChromeOS";
  if (/Windows|win32/i.test(ua)) return "Windows";
  if (ua.includes("Macintosh") || ua.includes("Mac OS X")) return "Mac";
  if (ua.includes("Linux")) return "Linux";
  return "this device";
}

/**
 * The name this device gets in the Devices list unless the person types another: in the phone app the
 * model, never a name set in the phone's settings. Android's app sends it ("Moto g35 5G"); iOS gives
 * only "iPhone" or "iPad" (an iPad's webview may say Macintosh, which an iPhone never does).
 */
export function defaultDeviceName(link: PhoneLink | null, ua: string = navigator.userAgent): string {
  if (link?.platform === "android") {
    const model = link.device?.trim() ?? "";
    return model !== "" ? model : "Android phone";
  }
  if (link?.platform === "ios") return ua.includes("iPad") || ua.includes("Macintosh") ? "iPad" : "iPhone";
  return `Browser on ${platformGuess(ua)}`;
}

/** Where pairing stands; `source` says which card shows it. */
type PairState =
  | { kind: "idle" }
  | { kind: "busy"; text: string }
  | { kind: "confirm"; origin: string; code: string; fingerprint: string }
  /** A scanned or pasted code for another server than the saved one: replace it only if asked. */
  | { kind: "replace"; saved: string; origin: string; code: string; pin: string; showPin: boolean }
  | { kind: "info"; text: string }
  | { kind: "error"; text: string; error: Error | null };

function toError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error));
}

/** The status line of a pairing attempt: progress, a note, or an error with its Details. */
function PairStatus({ state }: { state: PairState }) {
  if (state.kind === "busy") return <p className="muted small">{state.text}</p>;
  if (state.kind === "info")
    return (
      <div className="notice notice-info">
        <span className="shape" aria-hidden="true">
          ●
        </span>
        <p>{state.text}</p>
      </div>
    );
  if (state.kind !== "error") return null;
  return (
    <div className="notice notice-bad">
      <span className="shape" aria-hidden="true">
        ✖
      </span>
      <div className="notice-body">
        <p>{state.text}</p>
        {state.error !== null && <ErrorDetails error={state.error} />}
      </div>
    </div>
  );
}

/** "Replace the connection to A with B?" for a scanned or pasted code, in the card it came from. */
function ReplaceStep(props: {
  state: Extract<PairState, { kind: "replace" }>;
  onReplace: () => void;
  onCancel: () => void;
}) {
  const { state, onReplace, onCancel } = props;
  return (
    <div className="pair-confirm" role="group" aria-labelledby="replace-heading">
      <h4 id="replace-heading">
        Replace the connection to {state.saved} with {state.origin}?
      </h4>
      {state.showPin && (
        <p>
          {state.pin === "" ? (
            "This code names no certificate fingerprint: the server must have a public certificate."
          ) : (
            <>
              Certificate in this text: <code className="fingerprint">{formatFingerprint(state.pin)}</code>.
              Check that it matches the certificate shown on the computer.
            </>
          )}
        </p>
      )}
      <div className="actions">
        <button type="button" className="btn btn-primary" onClick={onReplace}>
          Replace and pair
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

/**
 * The viewfinder over the camera while a QR scan runs (the plugin's windowed mode shows the camera
 * behind the see-through page). Rendered into <body>, outside the hidden app root.
 */
function ScanOverlay({ onCancel }: { onCancel: () => void }) {
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    cancel.current?.focus();
  }, []);
  return createPortal(
    <div className="scan-overlay" role="dialog" aria-modal="true" aria-label="Scanning a QR code">
      <div className="scan-frame" aria-hidden="true" />
      <p>Point the camera at the QR code on your computer</p>
      <button ref={cancel} type="button" className="btn scan-cancel" onClick={onCancel}>
        Cancel
      </button>
    </div>,
    document.body,
  );
}

/**
 * The name this device is paired under. One field on screen at a time: in the form, or on the
 * certificate step (which hides the form's), so the person can still change it before pairing.
 */
function DeviceNameField({
  id,
  value,
  onChange,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="field">
      <label htmlFor={id}>This device&apos;s name</label>
      <input
        id={id}
        type="text"
        autoComplete="off"
        maxLength={DEVICE_NAME_MAX}
        value={value}
        aria-describedby={`${id}-help`}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      />
      <small id={`${id}-help`}>Shown in the computer&apos;s Devices list, where it can be revoked.</small>
    </div>
  );
}

async function test(candidate: Saved): Promise<TestResult> {
  try {
    const health = await api.health(candidate);
    await api.datasets(candidate);
    return { kind: "ok", health };
  } catch (error) {
    if (error instanceof ApiError && error.status === 401)
      return { kind: "unauthorized", tokenSent: candidate.token !== "" };
    const e = error instanceof Error ? error : new Error(String(error));
    const where = resolvedOrigin(candidate) === "" ? "this address" : resolvedOrigin(candidate);
    return { kind: "error", text: testFailureText(e, where), error: e };
  }
}

/** The page the shell left for this screen (a 401 or no gateway), to continue on after Save. */
function cameFrom(state: unknown): string | null {
  if (typeof state !== "object" || state === null || !("from" in state)) return null;
  const from = state.from;
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("/connection") ? from : null;
}

export function Connection() {
  useDocumentTitle("Connection");
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const from = cameFrom(location.state);
  const saved = connection();
  const link = phoneLink();
  const [origin, setOrigin] = useState(saved.origin);
  // Never shown again after a save: the field starts empty, and an empty field keeps the saved token.
  const [token, setToken] = useState("");
  // A saved token is shown as "Token saved · Replace", not as an input: no field holds it, so nothing
  // in the page or its accessibility tree does (audit AND-16). Replace opens an empty field.
  const [replacing, setReplacing] = useState(false);
  const tokenHidden = saved.token !== "" && !replacing && token === "";
  const tokenInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (replacing) tokenInput.current?.focus();
  }, [replacing]);
  const [pin, setPin] = useState({ origin: saved.origin, pin: saved.pin });
  const [show, setShow] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [pairing, setPairing] = useState("");
  const [pairingBad, setPairingBad] = useState(false);
  const [address, setAddress] = useState(saved.origin);
  const [code, setCode] = useState("");
  const [deviceName, setDeviceName] = useState(() => defaultDeviceName(link));
  const [pairState, setPairState] = useState<PairState>({ kind: "idle" });
  const [pairSource, setPairSource] = useState<"pair" | "paste">("pair");
  const [scanning, setScanning] = useState(false);
  // The scan in progress, so leaving the screen cancels it and restores the page.
  const scanSession = useRef<ScanSession | null>(null);
  const reason = params.get("reason");
  // Open at first after a 401, where the token is the thing to fix; the person decides after that.
  const [advancedOpen] = useState(reason === "unauthorized");
  const normalised = normaliseOrigin(origin);
  const invalid = normalised === null;
  // A test is a request that can outlive this screen: these say, when it ends, whether the screen
  // is still there and which history entry is on screen.
  const mounted = useRef(false);
  const shown = useRef(location.key);
  // Bumped by every manual attempt and every edit of its fields: a certificate read for an older
  // attempt (another address or code) must not open the confirm step.
  const attempt = useRef(0);
  // A claim in flight is not undone by an edit: its code may already be used up.
  const claiming = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      const session = scanSession.current;
      scanSession.current = null;
      if (session !== null) {
        session.cancel();
        void session.end();
      }
    };
  }, []);
  useEffect(() => {
    shown.current = location.key;
  }, [location.key]);

  const candidate = (): Saved => {
    const at = normalised ?? "";
    const typed = token.trim();
    return {
      origin: at,
      // The saved token stays with the saved gateway only.
      token: typed !== "" ? typed : at === saved.origin ? saved.token : "",
      pin: at === pin.origin ? pin.pin : "",
    };
  };

  // Plain HTTP carries the token in the clear: only to this device itself (06 §3.6).
  const plainWithToken = (c: Saved) => isPlainRemote(c.origin) && c.token !== "";

  const onTest = async () => {
    if (plainWithToken(candidate())) return;
    const entry = location.key;
    setTesting(true);
    const outcome = await test(candidate());
    // The person left this screen while the test ran (another page, or Back): its result is no
    // longer theirs to see, and the page now on screen is not this one to rewrite.
    if (!mounted.current) return;
    setResult(outcome);
    setTesting(false);
    // A test that connects makes the 401 or no-gateway notice stale: drop it from this entry, if
    // this entry is still the one on screen.
    if (outcome.kind === "ok" && params.get("reason") !== null && shown.current === entry)
      void navigate({ search: "" }, { replace: true, state: location.state as unknown });
  };

  const onSave = (e: SyntheticEvent) => {
    e.preventDefault();
    if (invalid) return;
    const next = candidate();
    if (plainWithToken(next)) return;
    void switchConnection(next);
    client.clear(); // every cached response came from the old connection
    // Replace this entry: Back must not come back to the form or to its notice.
    void navigate(from ?? "/", { replace: true });
  };

  const onForget = () => {
    void switchConnection({ origin: "", token: "", pin: "" });
    setOrigin("");
    setToken("");
    setPin({ origin: "", pin: "" });
    setResult(null);
    client.clear();
  };

  /** Trade a one-time code for this device's token at `at`, save it and continue, as Save does. */
  const claim = async (at: string, pinned: string, oneTime: string) => {
    if (isPlainRemote(at)) {
      setPairState({ kind: "error", text: PLAIN_HTTP, error: null });
      return;
    }
    const entry = location.key;
    claiming.current = true;
    setPairState({ kind: "busy", text: "Pairing…" });
    const name = deviceName.trim() === "" ? defaultDeviceName(link) : deviceName.trim();
    try {
      const claimed = await api.claimPairing({ origin: at, token: "", pin: pinned }, oneTime, name);
      // The code is used up: keep the token even if the person left this screen meanwhile.
      void switchConnection({ origin: at, token: claimed.token, pin: pinned });
      client.clear();
      if (!mounted.current || shown.current !== entry) return;
      void navigate(from ?? "/", { replace: true });
    } catch (error) {
      if (!mounted.current) return;
      const e = toError(error);
      setPairState({ kind: "error", text: claimFailureText(e, at), error: e });
    } finally {
      claiming.current = false;
    }
  };

  /**
   * A scanned or pasted pairing. v2 is claimed at once, unless another server is saved: then the
   * person first agrees to replace it (seeing a pasted code's fingerprint). v1 fills in the form.
   */
  const applyPairing = async (parsed: Pairing, pasted: boolean) => {
    if (parsed.version === 2) {
      if (saved.origin !== "" && saved.origin !== parsed.origin) {
        setPairState({
          kind: "replace",
          saved: saved.origin,
          origin: parsed.origin,
          code: parsed.code,
          pin: parsed.pin,
          showPin: pasted,
        });
        return;
      }
      await claim(parsed.origin, parsed.pin, parsed.code);
      return;
    }
    if (isPlainRemote(parsed.origin) && parsed.token !== "") {
      setPairState({ kind: "error", text: PLAIN_HTTP, error: null });
      return;
    }
    setOrigin(parsed.origin);
    setToken(parsed.token);
    // The saved server's pin still holds for it: an older code has none of its own.
    setPin({ origin: parsed.origin, pin: parsed.origin === saved.origin ? saved.pin : "" });
    setResult(null);
    setPairState({
      kind: "info",
      text: "Filled in the gateway URL and access token from an older Veyltrace server's code. Test the connection, then save.",
    });
  };

  const onPairing = () => {
    const parsed = parsePairing(pairing);
    setPairingBad(parsed === null);
    if (parsed === null) return;
    setPairSource("paste");
    setPairing("");
    void applyPairing(parsed, true);
  };

  const onScan = async () => {
    setPairSource("pair");
    setPairState({ kind: "busy", text: "Opening the camera…" });
    let content: string;
    try {
      // Only the phone app shows this button: the scanner module loads its plugin lazily.
      const permission = await requestCameraPermission();
      if (permission !== "granted") {
        if (!mounted.current) return;
        setPairState({
          kind: "error",
          text: "Veyltrace may not use the camera. Allow the camera for Veyltrace in the phone's settings, or type the server address and pairing code below.",
          error: null,
        });
        return;
      }
      // Windowed: the camera shows behind the page, under this screen's own overlay and Cancel.
      const session = startScanSession(cancelScan);
      scanSession.current = session;
      setScanning(true);
      try {
        content = await scanQr();
      } finally {
        if (scanSession.current === session) scanSession.current = null;
        await session.end();
        if (mounted.current) setScanning(false);
      }
    } catch (error) {
      if (!mounted.current) return;
      const e = toError(error);
      setPairState(
        /cancel/i.test(e.message)
          ? {
              kind: "info",
              text: "Scanning was cancelled. Scan again, or type the server address and pairing code below.",
            }
          : {
              kind: "error",
              text: "The camera could not scan a code. Type the server address and pairing code below instead.",
              error: e,
            },
      );
      return;
    }
    if (!mounted.current) return;
    const parsed = parsePairing(content);
    if (parsed === null) {
      setPairState({
        kind: "error",
        text: "This QR code is not a Veyltrace pairing code. Scan the code in the computer's Pair a device panel (Devices > Pair a device).",
        error: null,
      });
      return;
    }
    await applyPairing(parsed, false);
  };

  const onManual = async (e: SyntheticEvent) => {
    e.preventDefault();
    setPairSource("pair");
    const mine = ++attempt.current;
    const at = normaliseOrigin(address);
    if (at === null || at === "") {
      setPairState({
        kind: "error",
        text: "Enter the server address that the computer shows, for example https://192.168.1.4:8443.",
        error: null,
      });
      return;
    }
    const oneTime = code.trim();
    if (oneTime === "") {
      setPairState({ kind: "error", text: "Enter the pairing code that the computer shows.", error: null });
      return;
    }
    if (isPlainRemote(at)) {
      setPairState({ kind: "error", text: PLAIN_HTTP, error: null });
      return;
    }
    // A browser checks the certificate itself; the phone app pins it, so the person compares it first.
    if (link === null || !at.startsWith("https:")) {
      await claim(at, "", oneTime);
      return;
    }
    setPairState({ kind: "busy", text: "Reading the server's certificate…" });
    try {
      const fingerprint = normalisePin(await linkPeer(at));
      if (!mounted.current || attempt.current !== mine) return;
      if (fingerprint === null) {
        setPairState({
          kind: "error",
          text: "The app could not read the server's certificate.",
          error: null,
        });
        return;
      }
      setPairState({ kind: "confirm", origin: at, code: oneTime, fingerprint });
    } catch (error) {
      if (!mounted.current || attempt.current !== mine) return;
      const err = toError(error);
      setPairState({ kind: "error", text: claimFailureText(err, at), error: err });
    }
  };

  /** An edit of the manual form: an older certificate read or note no longer applies. */
  const edited = () => {
    attempt.current += 1;
    if (!claiming.current) setPairState({ kind: "idle" });
  };

  const target = gatewayOrigin(candidate());
  const pinned = candidate().pin;
  const plainRefused = !invalid && plainWithToken(candidate());
  const tokenHelp = `Pairing fills this in. Needed when the gateway requires one (any non-loopback gateway). Sent as an Authorization header, never in a URL. ${
    vaultActive()
      ? "Kept on this phone only, encrypted with a key that never leaves the phone's Android Keystore"
      : "Kept in this browser's storage on this device only"
  }, and not shown again once saved.`;
  const pairBusy = pairState.kind === "busy";
  return (
    <section aria-labelledby="connection-heading">
      {scanning && (
        <ScanOverlay
          onCancel={() => {
            scanSession.current?.cancel();
          }}
        />
      )}
      <div className="page-head">
        <div>
          <h2 id="connection-heading">Connection</h2>
          <p className="muted">
            Pair this device with the computer that runs Veyltrace, the gateway it reads from, and how it
            looks on this device.
          </p>
        </div>
      </div>
      {reason === "no-gateway" && (
        <div role="status" className="notice notice-info">
          <span className="shape" aria-hidden="true">
            ●
          </span>
          <p>
            No Veyltrace gateway answers here yet. Pair this device with the computer that runs Veyltrace: on
            the computer open Devices &gt; Pair a device (in the desktop app: Engine &gt; Pair a phone…), then
            scan its QR code or type its address and pairing code below.
          </p>
        </div>
      )}
      {reason === "unauthorized" && (
        <div role="alert" className="notice notice-warn">
          <span className="shape" aria-hidden="true">
            ▲
          </span>
          <div className="notice-body">
            <p>
              The gateway refused the request: it needs an access token, or the saved one is no longer
              accepted (a revoked device). Pair this device again with a new code from the computer (Devices
              &gt; Pair a device; in the desktop app: Engine &gt; Pair a phone…).
            </p>
            <details className="error-details">
              <summary>Details</summary>
              <p className="small">
                <code>
                  HTTP 401 Unauthorized from {resolvedOrigin() === "" ? "this page" : resolvedOrigin()}.
                </code>
              </p>
            </details>
          </div>
        </div>
      )}
      {reason === "pin-mismatch" && (
        <div role="alert" className="notice notice-bad">
          <span className="shape" aria-hidden="true">
            ✖
          </span>
          <p>
            The certificate of {saved.origin === "" ? "the server" : saved.origin} changed: it is not the one
            this device paired with, so nothing was sent to it. Someone else may be answering at this address.
            If the server&apos;s certificate was replaced on purpose, pair this device again; otherwise, do
            not continue.
          </p>
        </div>
      )}
      <div className="settings">
        <div className="settings-main">
          <section className="card pair-card" aria-labelledby="pair-heading">
            <h3 id="pair-heading">Pair this device</h3>
            <p className="muted small">
              On the computer that runs Veyltrace, open Devices &gt; Pair a device (in the desktop app: Engine
              &gt; Pair a phone…). It shows a QR code and a one-time code that works for a few minutes.
            </p>
            {link !== null && (
              <div className="actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={pairBusy}
                  onClick={() => void onScan()}
                >
                  Scan QR code
                </button>
              </div>
            )}
            <form className="pair-form" onSubmit={(e) => void onManual(e)} aria-labelledby="manual-heading">
              <h4 id="manual-heading">{link !== null ? "Or type it in" : "Type in the code"}</h4>
              <div className="field">
                <label htmlFor="pair-address">Server address</label>
                <input
                  id="pair-address"
                  type="url"
                  inputMode="url"
                  autoComplete="url"
                  spellCheck={false}
                  placeholder="https://192.168.1.4:8443"
                  value={address}
                  onChange={(e) => {
                    setAddress(e.target.value);
                    edited();
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor="pair-code">Pairing code</label>
                <input
                  id="pair-code"
                  type="text"
                  className="code-input"
                  autoComplete="one-time-code"
                  autoCapitalize="characters"
                  spellCheck={false}
                  placeholder="XXXXX-XXXXX"
                  value={code}
                  onChange={(e) => {
                    setCode(e.target.value);
                    edited();
                  }}
                />
              </div>
              {pairState.kind !== "confirm" && (
                <DeviceNameField id="pair-name" value={deviceName} onChange={setDeviceName} />
              )}
              {pairState.kind !== "confirm" && (
                <div className="actions">
                  <button
                    type="submit"
                    className={link === null ? "btn btn-primary" : "btn"}
                    disabled={pairBusy}
                  >
                    Pair
                  </button>
                </div>
              )}
            </form>
            <div aria-live="polite">
              {pairState.kind === "confirm" && (
                <div className="pair-confirm" role="group" aria-labelledby="confirm-heading">
                  <h4 id="confirm-heading">Certificate of {pairState.origin}</h4>
                  <p>
                    <code className="fingerprint">{formatFingerprint(pairState.fingerprint)}</code>
                  </p>
                  <p>Check that this matches the certificate shown on the computer.</p>
                  <p className="small muted">
                    If the computer shows &quot;none: public certificate&quot;, there is nothing to compare:
                    the app then checks the certificate against the public certificate authorities instead.
                  </p>
                  <DeviceNameField id="confirm-name" value={deviceName} onChange={setDeviceName} />
                  <div className="actions">
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => void claim(pairState.origin, pairState.fingerprint, pairState.code)}
                    >
                      It matches, pair
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => void claim(pairState.origin, "", pairState.code)}
                    >
                      The computer shows no certificate fingerprint
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => {
                        setPairState({ kind: "idle" });
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
              {pairSource === "pair" && pairState.kind === "replace" && (
                <ReplaceStep
                  state={pairState}
                  onReplace={() => void claim(pairState.origin, pairState.pin, pairState.code)}
                  onCancel={() => {
                    setPairState({ kind: "idle" });
                  }}
                />
              )}
              {pairSource === "pair" && <PairStatus state={pairState} />}
            </div>
          </section>
          <form className="card connect-form" onSubmit={onSave} aria-labelledby="gateway-heading">
            <div className="card-head">
              <h3 id="gateway-heading">Gateway</h3>
              <span className="muted small">
                {saved.origin !== ""
                  ? saved.origin
                  : pageHasNoGateway()
                    ? "no gateway set"
                    : `this page (${window.location.origin})`}
                {saved.token === "" ? "" : " · token saved"}
                {saved.pin === "" ? "" : " · certificate pinned"}
              </span>
            </div>
            <div className="field">
              <label htmlFor="origin">Gateway URL</label>
              <input
                id="origin"
                type="url"
                inputMode="url"
                autoComplete="url"
                spellCheck={false}
                placeholder={
                  pageHasNoGateway() ? "https://192.168.1.4:8443" : `${window.location.origin} (this page)`
                }
                value={origin}
                aria-invalid={invalid || plainRefused}
                aria-describedby="origin-help"
                onChange={(e) => {
                  setOrigin(e.target.value);
                  setResult(null);
                }}
              />
              <small id="origin-help">
                {invalid
                  ? "Enter an http:// or https:// URL, for example https://my-pc.tailnet.ts.net:8443."
                  : plainRefused
                    ? PLAIN_HTTP
                    : target !== ""
                      ? `Requests go to ${target}/api/v1.`
                      : pageHasNoGateway()
                        ? "No gateway set yet: pair this device above, or enter the address that the computer shows."
                        : `Empty: requests go to this page's own origin, ${window.location.origin}/api/v1.`}
              </small>
              {pinned !== "" && (
                <small>
                  Certificate pinned: <code className="fingerprint">{formatFingerprint(pinned)}</code>
                </small>
              )}
            </div>
            <details className="disclosure advanced" open={advancedOpen}>
              <summary>Advanced: access token</summary>
              {tokenHidden ? (
                <div className="field">
                  <span>Access token</span>
                  <div className="inline-field">
                    <span>Token saved</span>
                    <button
                      type="button"
                      className="btn"
                      aria-label="Replace token"
                      aria-describedby="token-help"
                      onClick={() => {
                        setReplacing(true);
                      }}
                    >
                      Replace
                    </button>
                  </div>
                  <small id="token-help">{tokenHelp}</small>
                </div>
              ) : (
                <div className="field">
                  <label htmlFor="token">Access token</label>
                  <div className="token-row">
                    <input
                      ref={tokenInput}
                      id="token"
                      type={show ? "text" : "password"}
                      autoComplete="off"
                      spellCheck={false}
                      placeholder={
                        saved.token === "" ? "Filled in by pairing" : "Saved; type a new one to replace it"
                      }
                      value={token}
                      aria-describedby="token-help"
                      onChange={(e) => {
                        setToken(e.target.value);
                        setResult(null);
                      }}
                    />
                    <button
                      type="button"
                      className="btn"
                      aria-pressed={show}
                      onClick={() => {
                        setShow(!show);
                      }}
                    >
                      {show ? "Hide" : "Show"}
                    </button>
                  </div>
                  <small id="token-help">{tokenHelp}</small>
                </div>
              )}
            </details>
            <div aria-live="polite">
              {result?.kind === "ok" && (
                <div className="notice notice-ok">
                  <span className="shape" aria-hidden="true">
                    ✔
                  </span>
                  <p>
                    Connected: Veyltrace {result.health.version}, build{" "}
                    <code>{result.health.code_commit.slice(0, 12)}</code>. {healthNote(result.health)}
                  </p>
                </div>
              )}
              {result?.kind === "unauthorized" && (
                <div className="notice notice-bad">
                  <span className="shape" aria-hidden="true">
                    ✖
                  </span>
                  <p>
                    {result.tokenSent
                      ? "Reached the gateway, but it refused this token. Check the token, or pair again."
                      : "Reached the gateway, but it needs an access token. Pair this device, or enter the token."}
                  </p>
                </div>
              )}
              {result?.kind === "error" && (
                <div className="notice notice-bad">
                  <span className="shape" aria-hidden="true">
                    ✖
                  </span>
                  <div className="notice-body">
                    <p>{result.text}</p>
                    <ErrorDetails error={result.error}>
                      {/* Only a request that got no answer at all: a proxy's 502 to 504 is an answer. */}
                      {result.error instanceof GatewayUnreachable && (
                        <p className="small muted">
                          A browser reports a stopped server, a wrong address, a missing network and a request
                          that its cross-origin (CORS) rules block, such as a console origin missing from the
                          gateway&apos;s <code>api.cors_origins</code>, all with this same error.
                        </p>
                      )}
                    </ErrorDetails>
                  </div>
                </div>
              )}
            </div>
            <div className="actions">
              <button type="submit" className="btn btn-primary" disabled={invalid || plainRefused}>
                {from === null ? "Save and open cases" : "Save and continue"}
              </button>
              <button
                type="button"
                className="btn"
                disabled={invalid || plainRefused || testing}
                onClick={() => void onTest()}
              >
                {testing ? "Testing…" : "Test connection"}
              </button>
              <button type="button" className="btn btn-ghost" onClick={onForget}>
                Forget saved connection
              </button>
            </div>
          </form>
        </div>
        <aside className="settings-side" aria-label="Pairing text, alerts and appearance">
          <section className="card" aria-labelledby="paste-heading">
            <h3 id="paste-heading">Paste pairing text</h3>
            <p className="muted small">
              The text inside the computer&apos;s pairing QR code, as a camera app reads it. Also accepts the
              older text of servers before v1.1, which carries the token itself.
            </p>
            <div className="field">
              <label htmlFor="pairing">Pairing text</label>
              <textarea
                id="pairing"
                rows={3}
                autoComplete="off"
                spellCheck={false}
                placeholder='{"code":"…","url":"https://…","veyltrace_pair":2}'
                value={pairing}
                aria-invalid={pairingBad}
                aria-describedby="pairing-help"
                onChange={(e) => {
                  setPairing(e.target.value);
                  setPairingBad(false);
                }}
              />
              <small id="pairing-help">
                {pairingBad
                  ? "This is not the pairing text: paste the text of the QR code in the computer's Pair a device panel (Devices > Pair a device)."
                  : "A current code pairs this device at once; an older one fills in the gateway URL and token for you to save."}
              </small>
              <div className="actions">
                <button
                  type="button"
                  className="btn"
                  disabled={pairing.trim() === "" || pairBusy}
                  onClick={onPairing}
                >
                  Use pairing text
                </button>
              </div>
              <div aria-live="polite">
                {pairSource === "paste" && pairState.kind === "replace" && (
                  <ReplaceStep
                    state={pairState}
                    onReplace={() => void claim(pairState.origin, pairState.pin, pairState.code)}
                    onCancel={() => {
                      setPairState({ kind: "idle" });
                    }}
                  />
                )}
                {pairSource === "paste" && <PairStatus state={pairState} />}
              </div>
            </div>
          </section>
          {link !== null && <PhoneAlerts />}
          <section className="card" aria-labelledby="appearance-heading">
            <h3 id="appearance-heading">Appearance</h3>
            <p className="muted small">
              Saved on this device. System follows the operating system&apos;s light or dark setting.
            </p>
            <ThemeSwitch name="theme-settings" large />
          </section>
        </aside>
      </div>
    </section>
  );
}
