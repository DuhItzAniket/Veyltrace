// Gateway health in the header (docs/06 §5.2): one chip with a word and a shape from GET /health,
// and a panel that explains each part (the gateway, the AI model, live telemetry) in plain words with
// what to do. Whether an AI model that does not answer matters is the gateway's call (06 §3.2): it
// reports `degraded` only when what it is set to do needs the model (new runs use AI record by
// default, or live diagnoses queue an AI record run through `live.ai_modes`, which only it knows),
// and it sends a `reason` sentence whenever the model does not answer. So the chip is an amber "AI
// model offline" when the gateway says `degraded`, and a neutral "AI model offline (optional)" when
// it says `ok`, not an amber warning that every new user learns to ignore; the panel shows the
// gateway's `reason`. A gateway older than v1.0.1 sends no `reason` and degrades whenever the model
// does not answer: there only a default AI mode of record makes the model needed. Right after the
// gateway starts its first model check has not ended (`ai.reachable` null): the chip then says it is
// checking and asks again soon, instead of a green "Gateway ok" that turns into "AI model offline"
// half a minute later with nothing changed (v1.0.1 final review).
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";

import type { Health } from "../../../contracts/generated/ts/api";
import { api, gatewayOrigin, isUnreachable, pageHasNoGateway, resolvedOrigin } from "../api";
import { shellInfo } from "../shell";
import { Chip, Skeleton, type Tone } from "./ui";

const HEALTH_POLL_MS = 30_000; // a priori: notices a stopped gateway within half a minute when idle
// While `ai.reachable` is null: ask again this soon (a priori: the gateway's first probe ends within
// api.health_probe_timeout_s, 2 s, per request leg), this many times; after that null means the
// gateway does not check the model (api.health_probe off, fixture mode) and the chip stops waiting.
const AI_CHECK_MS = 2_000;
const AI_CHECK_TRIES = 5;

/** The gateway's sentence on a model that does not answer; undefined from a gateway before v1.0.1. */
function gatewayReason(h: Health): string | null | undefined {
  return (h as Partial<Health>).reason;
}

/**
 * Whether what the gateway is set to do needs the AI model. From v1.0.1 the gateway says so: it is
 * `degraded` exactly then (06 §3.2). An older one is `degraded` whenever the model does not answer,
 * so there only a default AI mode of record tells (replay reuses recorded answers).
 */
function aiNeeded(h: Health): boolean {
  return gatewayReason(h) === undefined ? h.ai.default_mode === "record" : h.status === "degraded";
}

/** The runtime a person starts to bring the model back, by `llm.provider` (08 §4). */
const RUNTIME: Record<string, string> = {
  ollama: "Ollama",
  llamacpp: "llama.cpp",
  openai_compat: "the OpenAI-compatible server",
};

export interface ChipState {
  tone: Tone;
  shape: string;
  /** The chip's text. */
  label: string;
  /** A word or two for a narrow header (a phone), where the full label does not fit. */
  short: string;
  /** The state in a few words, for the chip's accessible name. */
  word: string;
}

/**
 * The header chip for a /health answer (or its failure). `unset`: the phone app's first start, with
 * no gateway saved yet, which is not a failure.
 */
export function healthChip(
  h: Health | undefined,
  error: Error | null,
  unset: boolean,
  aiChecking = false,
): ChipState {
  if (unset)
    return { tone: "neutral", shape: "○", short: "Not set up", label: "No gateway set", word: "not set up" };
  if (error !== null) {
    return isUnreachable(error)
      ? { tone: "bad", shape: "✖", short: "Unreachable", label: "Gateway unreachable", word: "unreachable" }
      : { tone: "bad", shape: "✖", short: "Error", label: "Gateway error", word: "error" };
  }
  if (h === undefined)
    return { tone: "neutral", shape: "○", short: "Checking…", label: "Checking gateway…", word: "checking" };
  // `aiChecking`: the gateway's first model check may still be running; its answer decides the chip.
  if (aiChecking && h.ai.reachable === null && h.status === "ok") {
    return {
      tone: "neutral",
      shape: "○",
      short: "Connected",
      label: "Checking AI model…",
      word: "ok, checking the AI model",
    };
  }
  if (h.ai.reachable === false) {
    if (aiNeeded(h))
      return {
        tone: "warn",
        shape: "▲",
        short: "AI offline",
        label: "AI model offline",
        word: "AI model offline",
      };
    return {
      tone: "neutral",
      shape: "○",
      label: "AI model offline (optional)",
      short: "Connected",
      word: "ok, AI model offline (optional)",
    };
  }
  if (h.status === "ok")
    return { tone: "ok", shape: "●", short: "Connected", label: "Gateway ok", word: "ok" };
  return { tone: "warn", shape: "▲", short: "Degraded", label: "Gateway degraded", word: "degraded" };
}

/**
 * One sentence on what the AI model's state means for runs, "" when there is nothing to say: the
 * gateway's own `reason` while the model does not answer, and the console's words for an older one.
 */
export function healthNote(h: Health): string {
  if (h.ai.reachable !== false) return h.status === "ok" ? "" : "The gateway reports a problem.";
  const reason = gatewayReason(h);
  if (typeof reason === "string") return reason;
  return aiNeeded(h)
    ? "The AI model is offline, and new runs use AI record by default: choose AI off for a run, or start the model."
    : "The optional AI model is offline: runs with AI off work.";
}

function defaultModeText(h: Health): string {
  switch (h.ai.default_mode) {
    case "off":
      return h.live.enabled
        ? "Runs you start use AI off by default, so they do not need it."
        : "New runs use AI off by default, so they do not need it.";
    case "record":
      return "New runs use AI record by default: the model proposes candidates and the verifier checks them.";
    case "replay":
      return "New runs use AI replay by default: they reuse recorded model answers and do not call it.";
  }
}

interface Item {
  title: string;
  tone: Tone;
  shape: string;
  word: string;
  text: ReactNode;
  todo?: ReactNode;
}

function gatewayItem(h: Health | undefined, error: Error | null, unset: boolean, address: string): Item {
  const connection = <Link to="/connection">Connection</Link>;
  if (unset) {
    return {
      title: "Gateway",
      tone: "neutral",
      shape: "○",
      word: "not set up",
      text: "No gateway is set on this device yet.",
      todo: <>Open {connection} and enter its address and token, or paste the pairing text.</>,
    };
  }
  if (error !== null) {
    return isUnreachable(error)
      ? {
          title: "Gateway",
          tone: "bad",
          shape: "✖",
          word: "unreachable",
          text: (
            <>
              Can&apos;t reach <code>{address}</code>.
            </>
          ),
          todo: (
            <>
              Check that Veyltrace is running there and that this device can reach it. To use another gateway,
              open {connection}.
            </>
          ),
        }
      : {
          title: "Gateway",
          tone: "bad",
          shape: "✖",
          word: "error",
          text: (
            <>
              <code>{address}</code> answered with an error.
            </>
          ),
          todo: <>Check the address in {connection}.</>,
        };
  }
  if (h === undefined) {
    return {
      title: "Gateway",
      tone: "neutral",
      shape: "○",
      word: "checking",
      text: <Skeleton label={`Checking ${address}…`} lines={1} />,
    };
  }
  return {
    title: "Gateway",
    tone: "ok",
    shape: "●",
    word: "connected",
    text: (
      <>
        Connected to <code>{address}</code>: Veyltrace {h.version}, build{" "}
        <code title={h.code_commit}>{h.code_commit.slice(0, 12)}</code>.
      </>
    ),
  };
}

function aiItem(h: Health, checking: boolean): Item {
  const model = `${h.ai.provider} ${h.ai.model}`;
  const runtime = RUNTIME[h.ai.provider] ?? h.ai.provider;
  const mode = defaultModeText(h);
  if (h.ai.reachable === true) {
    return {
      title: "AI model",
      tone: "ok",
      shape: "●",
      word: "reachable",
      text: `${model} answers. ${mode}`,
    };
  }
  if (h.ai.reachable === null && checking) {
    return {
      title: "AI model",
      tone: "neutral",
      shape: "○",
      word: "checking",
      text: `The gateway is checking whether ${model} answers. ${mode}`,
    };
  }
  if (h.ai.reachable === null) {
    return {
      title: "AI model",
      tone: "neutral",
      shape: "○",
      word: "not checked",
      text: `The gateway has not checked ${model}. ${mode}`,
    };
  }
  // The gateway's `reason` says why the model matters here or not; the console's own words are only
  // for a gateway before v1.0.1, which sends none.
  const reason = gatewayReason(h);
  if (aiNeeded(h)) {
    const start = `Start ${runtime} with ${h.ai.model} on the computer that runs Veyltrace`;
    return {
      title: "AI model",
      tone: "warn",
      shape: "▲",
      word: "offline",
      text:
        reason ?? `${model} does not answer, and new runs use AI record by default, so their AI step fails.`,
      // Needed without AI record by default only because live diagnoses queue it (06 §3.2).
      todo:
        h.ai.default_mode === "record"
          ? `${start}, or choose AI off when you start a run.`
          : `${start}, or, to diagnose live with AI off only, set live.ai_modes to [off] in the gateway's gateway.yaml.`,
    };
  }
  return {
    title: "AI model",
    tone: "neutral",
    shape: "○",
    word: "offline (optional)",
    text: reason ?? `${model} does not answer. ${mode}`,
    todo: `To use AI, start ${runtime} with ${h.ai.model} on the computer that runs Veyltrace.`,
  };
}

function liveItem(h: Health): Item {
  const live = <Link to="/live">Live</Link>;
  if (!h.live.enabled) {
    return {
      title: "Live telemetry",
      tone: "off",
      shape: "○",
      word: "off",
      text: "This gateway does not receive OpenTelemetry data.",
      todo: <>{live} says how to turn it on.</>,
    };
  }
  return h.live.receiving
    ? {
        title: "Live telemetry",
        tone: "ok",
        shape: "●",
        word: "receiving",
        text: "OpenTelemetry data is arriving.",
      }
    : {
        title: "Live telemetry",
        tone: "neutral",
        shape: "○",
        word: "waiting",
        text: "The receiver is on, but no data arrived recently.",
        todo: <>Check that your OpenTelemetry Collector or SDK exports to this gateway (see {live}).</>,
      };
}

/**
 * What the desktop app calls its server: the engine it runs itself (audit W-13: "gateway" is a word
 * of the docs, not of the app). Elsewhere it stays the gateway the device connects to.
 */
function serverName(): "Engine" | "Gateway" {
  return shellInfo() === null ? "Gateway" : "Engine";
}

/** The chip's words with "Engine" for "Gateway" in the desktop app. */
function inDesktopApp(chip: ChipState): ChipState {
  if (serverName() === "Gateway") return chip;
  return { ...chip, label: chip.label.replace(/^Gateway\b/, "Engine").replace(/\bgateway\b/, "engine") };
}

/** Gateway health from GET /health (06 §3.2): status as word and shape, the details in plain words. */
export function HealthChip() {
  // Answers in a row with `ai.reachable` null; a failed check starts the count again, so a gateway
  // that comes back (a restart) gets the quick re-checks too. While the last check failed the chip
  // keeps its 30 s poll: the offline banner asks again meanwhile, with its back-off from 2 to 30 s,
  // and the last answer's null must not turn that into a 2 s poll for as long as the gateway is away
  // (v1.0.1 final review).
  const [nullAnswers, setNullAnswers] = useState(0);
  const aiChecking = nullAnswers < AI_CHECK_TRIES;
  const health = useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      try {
        const h = await api.health();
        setNullAnswers((n) => (h.ai.reachable === null ? n + 1 : 0));
        return h;
      } catch (e) {
        setNullAnswers(0);
        throw e;
      }
    },
    staleTime: HEALTH_POLL_MS,
    refetchInterval: (query) =>
      query.state.status !== "error" && query.state.data?.ai.reachable === null && aiChecking
        ? AI_CHECK_MS
        : HEALTH_POLL_MS,
  });
  const box = useRef<HTMLDetailsElement>(null);
  const location = useLocation();
  useEffect(() => {
    if (box.current !== null) box.current.open = false;
  }, [location]);
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (box.current?.open === true && e.target instanceof Node && !box.current.contains(e.target)) {
        box.current.open = false;
      }
    };
    // Escape closes the panel and gives focus back to the chip, like the run view's sheets.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || box.current?.open !== true) return;
      box.current.open = false;
      box.current.querySelector("summary")?.focus();
    };
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, []);
  const h = health.data;
  // The phone app's first start: nothing is set up yet, which is not a failure (no red ✖).
  const unset = gatewayOrigin() === "" && pageHasNoGateway();
  const chip = inDesktopApp(healthChip(h, health.error, unset, aiChecking));
  const address = resolvedOrigin() === "" ? "this page's origin" : resolvedOrigin();
  // A failed check hides the rest: the AI and live parts would be the last answer's, not now's.
  const items: Item[] = [{ ...gatewayItem(h, health.error, unset, address), title: serverName() }];
  if (h !== undefined && health.error === null && !unset) items.push(aiItem(h, aiChecking), liveItem(h));
  return (
    <details className="health" ref={box}>
      <summary aria-label={`${serverName()} health: ${chip.word}`}>
        <Chip tone={chip.tone} shape={chip.shape}>
          <span className="chip-label">{chip.label}</span>
          <span className="chip-label-short" aria-hidden="true">
            {chip.short}
          </span>
        </Chip>
      </summary>
      <div className="health-panel">
        <h2>{serverName()} health</h2>
        <ul className="plain health-items">
          {items.map((item) => (
            <li key={item.title} className="health-item">
              <div className="health-item-head">
                <h3>{item.title}</h3>
                <Chip tone={item.tone} shape={item.shape}>
                  {item.word}
                </Chip>
              </div>
              <div className="health-item-text">{item.text}</div>
              {item.todo !== undefined && <p className="muted small">{item.todo}</p>}
            </li>
          ))}
        </ul>
        {/* The header has no Connection link: this panel and Settings lead there. */}
        <p className="health-foot">
          <Link to="/connection">Open Connection</Link>
        </p>
      </div>
    </details>
  );
}
