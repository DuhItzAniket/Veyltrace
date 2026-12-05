// First-run guide (#685 Phase 3, decision 3; audit W-03): a few steps that say what Veyltrace needs and
// end on a real analysis. On a computer (the desktop app or a browser): choose a setup (this PC alone,
// the PC plus a phone, or a server with Docker), check the engine (AI is optional and never a
// failure), the setup's own step (pair a phone, or the Docker commands), and a sample incident run with
// AI off. In the phone app: what the app does, pair (the Connection screen's scan), alerts, done.
//
// `FirstRunGate` opens the guide once per start until it is finished or skipped (`veyltrace.onboarded`,
// prefs.ts), only when the console starts on the bare start page "/" of a device that never used the
// console before, or whose guide the gate opened and that was not finished (a restart partway through:
// the gate marks it pending): never over a link to a run or any other page, and never over the
// Connection screen that a 401 or a missing gateway opened. While the guide is on screen the 401 and
// no-gateway events leave it in place (App.tsx AuthWatcher): its own steps say what to do, and its
// pairing step leads to that screen.
// The step and the chosen setup live in the URL (`?step=2&setup=phone`), replaced, not pushed.
import { useMutation, useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import type { Health } from "../../../contracts/generated/ts/api";
import { ApiError, api, connection, isUnreachable, phoneLink, resolvedOrigin } from "../api";
import { guideDue, markOnboardingPending, saveOnboarded } from "../prefs";
import { shellAction, shellInfo } from "../shell";
import { useDocumentTitle } from "../title";
import { PAGE as CASES_PAGE } from "./CaseList";
import { PhoneAlerts } from "./PhoneAlerts";
import { Chip, ErrorDetails, Failure } from "./ui";

import "./Welcome.css";

export const WELCOME_PATH = "/welcome";

/**
 * True from the moment the gate decides to open the guide until the app has left the bare start
 * page (AuthWatcher's location effect calls `clearGuideStarting`). The
 * phone app's first start sends "no gateway answers here" for its first requests, and on a phone
 * that event could land between the gate's navigation and the guide's first render, so the
 * Connection screen replaced the guide (seen on a Moto g35 with the release APK, #685).
 */
let guideStarting = false;

export function guideIsStarting(): boolean {
  return guideStarting;
}

/** Ends the opening window: AuthWatcher calls it once the app is off the bare start page. */
export function clearGuideStarting(): void {
  guideStarting = false;
}

/** Opens the first-run guide once, on a first start (module comment). */
export function FirstRunGate() {
  const navigate = useNavigate();
  const location = useLocation();
  // Read while rendering the first page, before any effect remembers it as "used" (RouteMemory).
  const [first] = useState(() => location.pathname === "/" && location.search === "" && guideDue());
  const sent = useRef(false);
  useEffect(() => {
    if (!first || sent.current) return;
    sent.current = true;
    // Until Finish, Skip or the sample run, the next start on "/" opens the guide again.
    markOnboardingPending();
    guideStarting = true;
    void navigate(WELCOME_PATH, { replace: true });
  }, [first, navigate]);
  return null;
}

type Setup = "pc" | "phone" | "docker";

const SETUPS: readonly { id: Setup; title: string; line: string }[] = [
  {
    id: "pc",
    title: "PC only",
    line: "Analyse incidents on this computer. Nothing else to set up.",
  },
  {
    id: "phone",
    title: "PC plus phone",
    line: "Also read verdicts and get alerts on your phone, paired with this computer over your Wi-Fi.",
  },
  {
    id: "docker",
    title: "Server with Docker",
    line: "Run the engine on a server or home machine; this computer and phones connect to it.",
  },
];

const COMPUTER_STEPS = ["Choose your setup", "Check the engine", "Set up", "Try a sample incident"];
const PHONE_STEPS = ["What this app does", "Pair this phone", "Alerts", "Done"];

const SAMPLE_DATASET = "synth"; // the bundled synthetic incidents (docs/04)

function setupOf(raw: string | null): Setup {
  // "laptop" was this setup's id before the copy said "PC"; an old bookmarked link still opens it.
  const id = raw === "laptop" ? "pc" : raw;
  return SETUPS.find((s) => s.id === id)?.id ?? "pc";
}

function stepOf(raw: string | null, count: number): number {
  const n = Number(raw ?? "1");
  return Number.isInteger(n) && n >= 1 && n <= count ? n : 1;
}

/** Put `text` on the clipboard; fails where there is none (an old webview, a page not over https). */
function copyText(text: string): Promise<void> {
  const clipboard: unknown = Reflect.get(navigator, "clipboard");
  if (typeof clipboard !== "object" || clipboard === null || !("writeText" in clipboard))
    return Promise.reject(new Error("no clipboard here"));
  return (clipboard as Clipboard).writeText(text);
}

/** A command to copy, with a button that copies it (the text stays selectable where copying fails). */
function Command({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="welcome-command">
      <pre>
        <code>{text}</code>
      </pre>
      <button
        type="button"
        className="btn btn-small"
        aria-label={`Copy: ${label}`}
        onClick={() => {
          void copyText(text)
            .then(() => {
              setCopied(true);
            })
            .catch(() => {
              setCopied(false);
            });
        }}
      >
        Copy
      </button>
      <span className="muted small" aria-live="polite">
        {copied ? "Copied" : ""}
      </span>
    </div>
  );
}

function ChooseStep({ setup, onChoose }: { setup: Setup; onChoose: (s: Setup) => void }) {
  return (
    <fieldset className="welcome-choices">
      <legend>How will you use Veyltrace?</legend>
      {SETUPS.map((s) => (
        <label key={s.id} className="welcome-choice">
          <input
            type="radio"
            name="welcome-setup"
            value={s.id}
            checked={setup === s.id}
            onChange={() => {
              onChoose(s.id);
            }}
          />
          <span>
            <strong>{s.title}</strong>
            <span className="muted small">{s.line}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

function aiLine(h: Health): ReactNode {
  const model = `${h.ai.provider} ${h.ai.model}`;
  if (h.ai.reachable === true) return `${model} answers. Analyses can use it, and work without it too.`;
  return h.ai.reachable === false
    ? `${model} does not answer. That is fine: analyses run with AI off, and you can add a model later.`
    : "Not checked. That is fine: analyses run with AI off, and you can add a model later.";
}

function HealthStep() {
  const health = useQuery({ queryKey: ["welcome-health"], queryFn: () => api.health(), retry: false });
  const address = resolvedOrigin() === "" ? "this page's origin" : resolvedOrigin();
  const h = health.data;
  const error = health.error;
  return (
    <div className="welcome-body">
      <ul className="plain welcome-checks" aria-live="polite">
        <li>
          <div className="welcome-check-head">
            <strong>Engine</strong>
            {h !== undefined ? (
              <Chip tone="ok" shape="✔">
                running
              </Chip>
            ) : error !== null ? (
              <Chip tone="bad" shape="✖">
                {isUnreachable(error) ? "not reachable" : "error"}
              </Chip>
            ) : (
              <Chip tone="neutral" shape="○">
                checking
              </Chip>
            )}
          </div>
          {h !== undefined && (
            <p>
              The Veyltrace engine answers: version {h.version}, at <code>{address}</code>.
            </p>
          )}
          {error !== null && (
            <>
              <p>
                {isUnreachable(error) ? (
                  <>
                    Can&apos;t reach the Veyltrace engine at <code>{address}</code>.{" "}
                    {shellInfo() !== null
                      ? "Try Engine > Restart engine in the menu, then check again."
                      : "Check that Veyltrace is running there, or choose another server on the Connection screen."}
                  </>
                ) : (
                  <>
                    <code>{address}</code> answered with an error. Check the address on the Connection screen.
                  </>
                )}
              </p>
              <ErrorDetails error={error} />
            </>
          )}
        </li>
        {h !== undefined && (
          <li>
            <div className="welcome-check-head">
              <strong>AI model</strong>
              <Chip
                tone={h.ai.reachable === true ? "ok" : "neutral"}
                shape={h.ai.reachable === true ? "●" : "○"}
              >
                optional
              </Chip>
            </div>
            <p>{aiLine(h)}</p>
          </li>
        )}
      </ul>
      <div className="actions">
        <button
          type="button"
          className="btn"
          disabled={health.isFetching}
          onClick={() => void health.refetch()}
        >
          {health.isFetching ? "Checking…" : "Check again"}
        </button>
        {error !== null && shellInfo() === null && <Link to="/connection">Open Connection</Link>}
      </div>
    </div>
  );
}

const DOCKER_UP = "docker compose -f deploy/docker/compose.yaml up -d --build";
const DOCKER_SAMPLES = "docker exec -it veyltrace veyltrace data fetch synth";
const DOCKER_PAIR =
  "docker exec -it veyltrace python -m veyltrace_gateway pair --host 0.0.0.0 --port 8443 --url https://<server address>:8443";

function SetupStep({ setup }: { setup: Setup }) {
  if (setup === "pc") {
    return (
      <div className="welcome-body">
        <div className="notice notice-ok">
          <span className="shape" aria-hidden="true">
            ✔
          </span>
          <p>Nothing else to set up: the engine runs on this computer and keeps its data here.</p>
        </div>
      </div>
    );
  }
  if (setup === "phone") return <PhoneSetup />;
  return (
    <div className="welcome-body">
      <p>
        On the server, in a copy of the Veyltrace repository, build and start the engine. It listens on HTTPS
        port 8443, on the server itself at first.
      </p>
      <Command text={DOCKER_UP} label="build and start" />
      <p>Optional: the sample incidents, for the next step.</p>
      <Command text={DOCKER_SAMPLES} label="fetch the samples" />
      <p>Then make a pairing code for this computer or a phone (use the server&apos;s own address):</p>
      <Command text={DOCKER_PAIR} label="make a pairing code" />
      <div className="notice notice-warn">
        <span className="shape" aria-hidden="true">
          ▲
        </span>
        <p>
          Never forward port 8443 to the internet: reach it over your local network, a VPN or a tailnet.
          deploy/docker/README.md says how to open the port to your network.
        </p>
      </div>
      <p>
        Then, on this computer, open <Link to="/connection">Connection</Link> and type the server&apos;s
        address and the pairing code.
      </p>
    </div>
  );
}

function PhoneSetup() {
  const navigate = useNavigate();
  const desktop = shellInfo() !== null;
  return (
    <div className="welcome-body">
      <p>
        Install the Veyltrace app on your phone. It connects to this computer over your local network, with an
        access token of its own that you can revoke at any time on the Devices page.
      </p>
      <ol className="welcome-howto">
        <li>
          {desktop
            ? "Turn on the local network and show a pairing code on this computer."
            : "Make a pairing code on the Devices page."}
        </li>
        <li>On the phone, open Veyltrace and tap Scan QR code.</li>
      </ol>
      <div className="actions">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            // Pairing leaves the guide: it counts as finished, and Settings opens it again.
            saveOnboarded();
            if (!shellAction("lan-on-pair")) void navigate("/devices", { replace: true });
          }}
        >
          {desktop ? "Show a pairing code" : "Open Devices"}
        </button>
      </div>
      <p className="muted small">
        This ends the guide. You can also pair later: {desktop ? "Engine > Pair a phone…, or " : ""}Devices
        &gt; Pair a device.
      </p>
    </div>
  );
}

function SampleStep({ onRun }: { onRun: (runId: string) => void }) {
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api.datasets() });
  const has = datasets.data?.some((d) => d.dataset === SAMPLE_DATASET && d.cases > 0) === true;
  const cases = useQuery({
    queryKey: ["cases", SAMPLE_DATASET, 0],
    // The case list's page size, under the same query key, so both share one cached page.
    queryFn: () => api.cases(SAMPLE_DATASET, CASES_PAGE, 0),
    enabled: has,
  });
  const [chosen, setChosen] = useState<string | null>(null);
  const items = cases.data?.items ?? [];
  const caseId = chosen ?? items[0]?.case_id ?? null;
  const run = useMutation({
    mutationFn: (id: string) => api.startRun({ dataset: SAMPLE_DATASET, case_id: id, ai_mode: "off" }),
    onSuccess: (status) => {
      onRun(status.run_id);
    },
  });
  const error = datasets.error ?? cases.error;
  if (error !== null) {
    const refused = error instanceof ApiError && error.status === 401;
    return (
      <div className="welcome-body">
        {refused ? (
          <div className="notice notice-info">
            <span className="shape" aria-hidden="true">
              ●
            </span>
            <p>
              This server needs this device to be paired first: open <Link to="/connection">Connection</Link>.
            </p>
          </div>
        ) : (
          <Failure error={error} action="load the sample incidents" />
        )}
      </div>
    );
  }
  if (datasets.data === undefined || (has && cases.data === undefined))
    return <p className="muted">Loading the sample incidents…</p>;
  if (!has || items.length === 0) {
    return (
      <div className="welcome-body">
        <p className="empty">
          No sample incidents are installed with this engine. Finish to open the case list.
        </p>
      </div>
    );
  }
  return (
    <div className="welcome-body">
      <p>
        Each sample is a small synthetic outage that comes with Veyltrace. The engine reads its metrics, logs
        and traces, ranks the likely root causes and checks them, with AI off.
      </p>
      <fieldset className="welcome-choices">
        <legend>Sample incident</legend>
        {items.map((c, i) => (
          <label key={c.case_id} className="welcome-choice">
            <input
              type="radio"
              name="welcome-sample"
              value={c.case_id}
              checked={caseId === c.case_id}
              onChange={() => {
                setChosen(c.case_id);
              }}
            />
            <span>
              <strong>Sample incident {i + 1}</strong>
              <span className="muted small">
                case <code>{c.case_id}</code>
              </span>
            </span>
          </label>
        ))}
      </fieldset>
      {run.error !== null && <Failure error={run.error} action="start the sample" />}
      <div className="actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={caseId === null || run.isPending}
          onClick={() => {
            if (caseId !== null) run.mutate(caseId);
          }}
        >
          {run.isPending ? "Starting…" : "Run this sample"}
        </button>
      </div>
    </div>
  );
}

function PhoneIntro() {
  return (
    <div className="welcome-body">
      <p>
        This app shows what the Veyltrace engine on your computer or server found: the cases, each analysis
        with its verdict and evidence, and the Live page. It can notify you when an alert fires.
      </p>
      <p>
        The phone does no analysis itself, and it sends nothing anywhere except to the server you pair it
        with.
      </p>
    </div>
  );
}

function PhonePair({ here }: { here: string }) {
  const navigate = useNavigate();
  const saved = connection();
  const paired = saved.origin !== "" && saved.token !== "";
  const open = () => {
    // The Connection screen returns here after a pairing (its `from`).
    void navigate("/connection", { state: { from: here } });
  };
  return (
    <div className="welcome-body">
      {paired ? (
        <div className="notice notice-ok">
          <span className="shape" aria-hidden="true">
            ✔
          </span>
          <p>
            This phone is paired with <code>{saved.origin}</code>.
          </p>
        </div>
      ) : (
        <p>
          On the computer, open Devices &gt; Pair a device (in the desktop app: Engine &gt; Pair a phone…).
          Then scan its QR code here, or type its address and code.
        </p>
      )}
      <div className="actions">
        <button type="button" className={paired ? "btn" : "btn btn-primary"} onClick={open}>
          {paired ? "Pair again" : "Scan or type a pairing code"}
        </button>
      </div>
    </div>
  );
}

export function Welcome() {
  useDocumentTitle("Welcome");
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const phone = phoneLink() !== null;
  const steps = phone ? PHONE_STEPS : COMPUTER_STEPS;
  const step = stepOf(params.get("step"), steps.length);
  const setup = setupOf(params.get("setup"));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [step]);

  const go = (next: number, changes: Record<string, string> = {}) => {
    setParams(
      (p) => {
        p.set("step", String(next));
        for (const [key, value] of Object.entries(changes)) p.set(key, value);
        return p;
      },
      { replace: true },
    );
  };
  const finish = (to = "/") => {
    saveOnboarded();
    void navigate(to, { replace: true });
  };
  const last = step === steps.length;

  let body: ReactNode;
  if (phone) {
    if (step === 1) body = <PhoneIntro />;
    else if (step === 2) body = <PhonePair here={`${location.pathname}${location.search}`} />;
    else if (step === 3)
      body = (
        <div className="welcome-body">
          <p className="muted">Optional. You can change this later in Settings.</p>
          <PhoneAlerts />
        </div>
      );
    else
      body = (
        <div className="welcome-body">
          <p>You&apos;re set. The case list shows every analysis; Live shows what the server sees now.</p>
        </div>
      );
  } else if (step === 1) {
    body = (
      <ChooseStep
        setup={setup}
        onChoose={(s) => {
          go(1, { setup: s });
        }}
      />
    );
  } else if (step === 2) body = <HealthStep />;
  else if (step === 3) body = <SetupStep setup={setup} />;
  else
    body = (
      <SampleStep
        onRun={(runId) => {
          finish(`/runs/${runId}`);
        }}
      />
    );

  return (
    <section aria-labelledby="welcome-heading" className="welcome">
      <div className="page-head">
        <div>
          <h2 id="welcome-heading">Welcome to Veyltrace</h2>
          <p className="muted">
            {phone
              ? "A few short steps to connect this phone."
              : "A few steps to check your setup and see a first analysis."}
          </p>
        </div>
      </div>
      <ol className="welcome-steps" aria-label="Setup steps">
        {steps.map((label, i) => {
          const n = i + 1;
          const state = n < step ? "done" : n === step ? "current" : "pending";
          return (
            <li key={label} className={state} aria-current={state === "current" ? "step" : undefined}>
              <span className="welcome-step-mark" aria-hidden="true">
                {state === "done" ? "✔" : n}
              </span>
              <span>
                {label}
                {state === "done" && <span className="visually-hidden"> (done)</span>}
              </span>
            </li>
          );
        })}
      </ol>
      <div className="card welcome-card">
        <div className="welcome-card-top">
          <p className="muted small welcome-count">
            Step {step} of {steps.length}
          </p>
          <button
            type="button"
            className="btn btn-ghost btn-small"
            onClick={() => {
              finish();
            }}
          >
            Skip setup
          </button>
        </div>
        <h3 ref={heading} tabIndex={-1} className="welcome-step-heading">
          {steps[step - 1]}
        </h3>
        {body}
        <div className="actions welcome-nav">
          {step > 1 && (
            <button
              type="button"
              className="btn"
              onClick={() => {
                go(step - 1);
              }}
            >
              Back
            </button>
          )}
          {last ? (
            <button
              type="button"
              className={phone ? "btn btn-primary" : "btn"}
              onClick={() => {
                finish();
              }}
            >
              {phone ? "Finish" : "Finish without a sample"}
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                go(step + 1);
              }}
            >
              Next
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
