// Connection screen (docs/06 §5.6): which gateway this console talks to and the bearer token it
// sends. Empty URL = the page's own origin (the gateway serves the console). "Test" checks both
// /health (reachable, version; exempt from auth) and /datasets (the token is accepted) before
// anything is saved. The shell routes here with `?reason=unauthorized` on a 401 and with
// `?reason=no-gateway` when the origin in use serves no API (the phone app's first start), passing
// the page it came from. A successful test drops that notice from the URL, and Save replaces this
// history entry with the page to continue on, so Back never returns to a stale notice. Pairing
// (paste the QR code's text) and the theme choice sit beside the form, so this is the one settings page.
import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";

import type { Health } from "../../../contracts/generated/ts/api";
import {
  ApiError,
  GatewayUnreachable,
  api,
  connection,
  gatewayOrigin,
  isUnreachable,
  pageHasNoGateway,
  resolvedOrigin,
  setConnection,
} from "../api";
import { type Connection as Saved, normaliseOrigin, parsePairing, saveConnection } from "../connection";
import { healthNote } from "./Health";
import { ThemeSwitch } from "./ThemeSwitch";
import { ErrorDetails } from "./ui";

type TestResult =
  | { kind: "ok"; health: Health }
  | { kind: "unauthorized"; tokenSent: boolean }
  | { kind: "error"; text: string; error: Error };

/** What a failed test means, in words a person can act on; the error itself goes under Details. */
function testFailureText(error: Error, where: string): string {
  if (isUnreachable(error))
    return `Can't reach ${where}. Check the address and port, that Veyltrace is running there, and that this device can reach it (the same Wi-Fi, or Tailscale).`;
  if (error instanceof ApiError && error.code === "not_a_gateway")
    return `Something answers at ${where}, but it is not a Veyltrace server. Check the address and the port.`;
  if (error instanceof ApiError)
    return `The server answered with an error: ${error.message.replace(/\.$/, "")}.`;
  return "The test did not finish: something unexpected went wrong.";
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
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const from = cameFrom(location.state);
  const saved = connection();
  const [origin, setOrigin] = useState(saved.origin);
  const [token, setToken] = useState(saved.token);
  const [show, setShow] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [pairing, setPairing] = useState("");
  const [pairingBad, setPairingBad] = useState(false);
  const normalised = normaliseOrigin(origin);
  const invalid = normalised === null;
  // A test is a request that can outlive this screen: these say, when it ends, whether the screen
  // is still there and which history entry is on screen.
  const mounted = useRef(false);
  const shown = useRef(location.key);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    shown.current = location.key;
  }, [location.key]);

  const candidate = (): Saved => ({ origin: normalised ?? "", token: token.trim() });

  const onTest = async () => {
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
    saveConnection(next);
    setConnection(next);
    client.clear(); // every cached response came from the old connection
    // Replace this entry: Back must not come back to the form or to its notice.
    void navigate(from ?? "/", { replace: true });
  };

  const onForget = () => {
    const next = { origin: "", token: "" };
    saveConnection(next);
    setConnection(next);
    setOrigin("");
    setToken("");
    setResult(null);
    client.clear();
  };

  const onPairing = () => {
    const parsed = parsePairing(pairing);
    setPairingBad(parsed === null);
    if (parsed === null) return;
    setOrigin(parsed.origin);
    setToken(parsed.token);
    setPairing("");
    setResult(null);
  };

  const target = gatewayOrigin(candidate());
  return (
    <section aria-labelledby="connection-heading">
      <div className="page-head">
        <div>
          <h2 id="connection-heading">Connection</h2>
          <p className="muted">
            The gateway this console reads from, the token it sends, and how it looks on this device.
          </p>
        </div>
      </div>
      {params.get("reason") === "no-gateway" && (
        <div role="status" className="notice notice-info">
          <span className="shape" aria-hidden="true">
            ●
          </span>
          <p>
            No Veyltrace gateway answers here yet. Enter the address and token of the computer that runs
            Veyltrace, or paste the pairing text from its Pair a phone window (in the desktop app: Engine &gt;
            Pair a phone…).
          </p>
        </div>
      )}
      {params.get("reason") === "unauthorized" && (
        <div role="alert" className="notice notice-warn">
          <span className="shape" aria-hidden="true">
            ▲
          </span>
          <div className="notice-body">
            <p>
              The gateway refused the request: it needs an access token, or the saved one is no longer
              accepted. Enter the token, or paste new pairing text under Pair with a QR code (in the desktop
              app: Engine &gt; Pair a phone…), then save.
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
      <div className="settings">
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
                pageHasNoGateway() ? "http://192.168.1.4:8000" : `${window.location.origin} (this page)`
              }
              value={origin}
              aria-invalid={invalid}
              aria-describedby="origin-help"
              onChange={(e) => {
                setOrigin(e.target.value);
                setResult(null);
              }}
            />
            <small id="origin-help">
              {invalid
                ? "Enter an http:// or https:// URL, for example https://laptop.tailnet.ts.net:8000."
                : target !== ""
                  ? `Requests go to ${target}/api/v1.`
                  : pageHasNoGateway()
                    ? "No gateway set yet: enter the address that the pair command or the desktop app's Pair a phone window shows."
                    : `Empty: requests go to this page's own origin, ${window.location.origin}/api/v1.`}
            </small>
          </div>
          <div className="field">
            <label htmlFor="token">Access token</label>
            <div className="token-row">
              <input
                id="token"
                type={show ? "text" : "password"}
                autoComplete="off"
                spellCheck={false}
                placeholder="Optional"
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
            <small id="token-help">
              Needed when the gateway requires one (any non-loopback gateway). Sent as an Authorization
              header, never in a URL. Kept in this browser&apos;s storage on this device only.
            </small>
          </div>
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
                    : "Reached the gateway, but it needs an access token. Enter the token, or paste the pairing text."}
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
            <button type="submit" className="btn btn-primary" disabled={invalid}>
              {from === null ? "Save and open cases" : "Save and continue"}
            </button>
            <button type="button" className="btn" disabled={invalid || testing} onClick={() => void onTest()}>
              {testing ? "Testing…" : "Test connection"}
            </button>
            <button type="button" className="btn btn-ghost" onClick={onForget}>
              Forget saved connection
            </button>
          </div>
        </form>
        <aside className="settings-side" aria-label="Pairing and appearance">
          <section className="card" aria-labelledby="pair-heading">
            <h3 id="pair-heading">Pair with a QR code</h3>
            <p className="muted small">
              On the gateway&apos;s machine, run <code>python -m veyltrace_gateway pair</code> (or open the
              desktop app&apos;s Pair a phone window) and scan the code with this device&apos;s camera app.
              Paste the text it reads here.
            </p>
            <div className="field">
              <label htmlFor="pairing">Pairing text</label>
              <textarea
                id="pairing"
                rows={3}
                autoComplete="off"
                spellCheck={false}
                placeholder='{"token":"…","url":"http://…","veyltrace_pair":1}'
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
                  ? "This is not the pairing text: paste the text of the QR code that the Pair a phone window shows (in the desktop app: Engine > Pair a phone…)."
                  : "Fills in the gateway URL and access token; nothing is saved until you save the form."}
              </small>
              <div className="actions">
                <button type="button" className="btn" disabled={pairing.trim() === ""} onClick={onPairing}>
                  Use pairing text
                </button>
              </div>
            </div>
          </section>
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
