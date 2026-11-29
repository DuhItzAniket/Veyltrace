// Connection screen (docs/06 §5.6): which gateway this console talks to and the bearer token it
// sends. Empty URL = the page's own origin (the gateway serves the console). "Test" checks both
// /health (reachable, version; exempt from auth) and /datasets (the token is accepted) before
// anything is saved. The shell routes here with `?reason=unauthorized` on a 401 and with
// `?reason=no-gateway` when the origin in use serves no API (the phone app's first start). Pairing
// (paste the QR code's text) and the theme choice sit beside the form, so this is the one settings page.
import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import type { Health } from "../../../contracts/generated/ts/api";
import { ApiError, api, connection, gatewayOrigin, pageHasNoGateway, setConnection } from "../api";
import { type Connection as Saved, normaliseOrigin, parsePairing, saveConnection } from "../connection";
import { ThemeSwitch } from "./ThemeSwitch";

type TestResult =
  { kind: "ok"; health: Health } | { kind: "unauthorized" } | { kind: "error"; message: string };

async function test(candidate: Saved): Promise<TestResult> {
  try {
    const health = await api.health(candidate);
    await api.datasets(candidate);
    return { kind: "ok", health };
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return { kind: "unauthorized" };
    const text = error instanceof Error ? error.message : String(error);
    return { kind: "error", message: `${text}. Check the URL, that the gateway runs, and its CORS list.` };
  }
}

export function Connection() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const client = useQueryClient();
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

  const candidate = (): Saved => ({ origin: normalised ?? "", token: token.trim() });

  const onTest = async () => {
    setTesting(true);
    setResult(await test(candidate()));
    setTesting(false);
  };

  const onSave = (e: SyntheticEvent) => {
    e.preventDefault();
    if (invalid) return;
    const next = candidate();
    saveConnection(next);
    setConnection(next);
    client.clear(); // every cached response came from the old connection
    void navigate("/");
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
            No Veyltrace gateway answers here yet. Enter the address and token of your engine, or paste the
            pairing text from <code>python -m veyltrace_gateway pair</code> or the desktop app&apos;s Pair a
            phone window.
          </p>
        </div>
      )}
      {params.get("reason") === "unauthorized" && (
        <div role="alert" className="notice notice-warn">
          <span className="shape" aria-hidden="true">
            ▲
          </span>
          <p>
            The gateway refused the request (401): it needs a token, or the saved one is wrong. Enter the
            token that <code>python -m veyltrace_gateway pair</code> printed.
          </p>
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
                  Connected: gateway {result.health.version}, status {result.health.status}, commit{" "}
                  <code>{result.health.code_commit.slice(0, 12)}</code>.
                </p>
              </div>
            )}
            {result?.kind === "unauthorized" && (
              <div className="notice notice-bad">
                <span className="shape" aria-hidden="true">
                  ✖
                </span>
                <p>Reached the gateway, but it refused this token (401).</p>
              </div>
            )}
            {result?.kind === "error" && (
              <div className="notice notice-bad">
                <span className="shape" aria-hidden="true">
                  ✖
                </span>
                <p>Could not reach the gateway: {result.message}</p>
              </div>
            )}
          </div>
          <div className="actions">
            <button type="submit" className="btn btn-primary" disabled={invalid}>
              Save and open cases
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
                  ? "This is not the pairing text: paste what the QR code of python -m veyltrace_gateway pair (or the desktop app's Pair a phone window) holds."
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
