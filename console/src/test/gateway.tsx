// Test harness: a fetch stub that serves the captured gateway responses (src/fixtures) by route,
// and a render helper that mounts the app routes at a URL (docs/06 §5.5).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import { AppRoutes } from "../App";
import casesSynth from "../fixtures/cases-synth.json";
import datasets from "../fixtures/datasets.json";
import health from "../fixtures/health.json";
import runsSynth from "../fixtures/runs-synth.json";
import aiAgentTrace from "../fixtures/synth-ai-record/agent-trace.json";
import aiAlert from "../fixtures/synth-ai-record/alert.json";
import aiCard from "../fixtures/synth-ai-record/card.json";
import aiChanges from "../fixtures/synth-ai-record/changes.json";
import aiConfigLock from "../fixtures/synth-ai-record/config-lock.json";
import aiEvidence from "../fixtures/synth-ai-record/evidence.json";
import aiGraph from "../fixtures/synth-ai-record/graph.json";
import aiOnsets from "../fixtures/synth-ai-record/onsets.json";
import aiProposals from "../fixtures/synth-ai-record/proposals.json";
import aiReceipt from "../fixtures/synth-ai-record/receipt.json";
import aiReplay from "../fixtures/synth-ai-record/replay.json";
import aiRunManifest from "../fixtures/synth-ai-record/run-manifest.json";
import aiSeriesCheckout from "../fixtures/synth-ai-record/series-checkout-cpu.json";
import aiSeriesFrontend from "../fixtures/synth-ai-record/series-frontend-latency_p99.json";
import aiStatus from "../fixtures/synth-ai-record/status.json";
import aiVerdict from "../fixtures/synth-ai-record/verdict.json";
import confirmedAlert from "../fixtures/synth-confirmed/alert.json";
import confirmedCard from "../fixtures/synth-confirmed/card.json";
import confirmedCase from "../fixtures/synth-confirmed/case.json";
import confirmedChanges from "../fixtures/synth-confirmed/changes.json";
import confirmedConfigLock from "../fixtures/synth-confirmed/config-lock.json";
import confirmedEvidence from "../fixtures/synth-confirmed/evidence.json";
import confirmedGraph from "../fixtures/synth-confirmed/graph.json";
import confirmedOnsets from "../fixtures/synth-confirmed/onsets.json";
import confirmedReceipt from "../fixtures/synth-confirmed/receipt.json";
import confirmedRunManifest from "../fixtures/synth-confirmed/run-manifest.json";
import confirmedSeriesCheckout from "../fixtures/synth-confirmed/series-checkout-log_error_rate.json";
import confirmedSeriesFrontend from "../fixtures/synth-confirmed/series-frontend-latency_p99.json";
import confirmedSeriesPayment from "../fixtures/synth-confirmed/series-payment-log_error_rate.json";
import confirmedStatus from "../fixtures/synth-confirmed/status.json";
import confirmedVerdict from "../fixtures/synth-confirmed/verdict.json";
import inconclusiveAlert from "../fixtures/synth-inconclusive/alert.json";
import inconclusiveCard from "../fixtures/synth-inconclusive/card.json";
import inconclusiveChanges from "../fixtures/synth-inconclusive/changes.json";
import inconclusiveGraph from "../fixtures/synth-inconclusive/graph.json";
import inconclusiveOnsets from "../fixtures/synth-inconclusive/onsets.json";
import inconclusiveReceipt from "../fixtures/synth-inconclusive/receipt.json";
import inconclusiveRunManifest from "../fixtures/synth-inconclusive/run-manifest.json";
import inconclusiveStatus from "../fixtures/synth-inconclusive/status.json";
import inconclusiveVerdict from "../fixtures/synth-inconclusive/verdict.json";
import noFaultAlert from "../fixtures/synth-no-fault/alert.json";
import noFaultCard from "../fixtures/synth-no-fault/card.json";
import noFaultChanges from "../fixtures/synth-no-fault/changes.json";
import noFaultGraph from "../fixtures/synth-no-fault/graph.json";
import noFaultOnsets from "../fixtures/synth-no-fault/onsets.json";
import noFaultReceipt from "../fixtures/synth-no-fault/receipt.json";
import noFaultRunManifest from "../fixtures/synth-no-fault/run-manifest.json";
import noFaultStatus from "../fixtures/synth-no-fault/status.json";
import noFaultVerdict from "../fixtures/synth-no-fault/verdict.json";

export const CONFIRMED = confirmedStatus.run_id;
export const INCONCLUSIVE = inconclusiveStatus.run_id;
export const NO_FAULT = noFaultStatus.run_id;
/** The AI-on run: record mode with a scripted fake provider (fixtures/README.md). */
export const AI_RECORD = aiStatus.run_id;
export {
  aiEvidence,
  aiReplay,
  aiVerdict,
  confirmedAlert,
  confirmedCard,
  confirmedChanges,
  confirmedConfigLock,
  confirmedEvidence,
  confirmedGraph,
  confirmedOnsets,
  confirmedRunManifest,
  confirmedStatus,
  confirmedVerdict,
  health,
};

const runs: Record<string, Record<string, unknown>> = {
  [CONFIRMED]: {
    "": confirmedStatus,
    verdict: confirmedVerdict,
    card: confirmedCard,
    alert: confirmedAlert,
    "config-lock": confirmedConfigLock,
    "run-manifest": confirmedRunManifest,
    graph: confirmedGraph,
    onsets: confirmedOnsets,
    changes: confirmedChanges,
    receipt: confirmedReceipt,
  },
  [INCONCLUSIVE]: {
    "": inconclusiveStatus,
    verdict: inconclusiveVerdict,
    card: inconclusiveCard,
    alert: inconclusiveAlert,
    "run-manifest": inconclusiveRunManifest,
    graph: inconclusiveGraph,
    onsets: inconclusiveOnsets,
    changes: inconclusiveChanges,
    receipt: inconclusiveReceipt,
  },
  [NO_FAULT]: {
    "": noFaultStatus,
    verdict: noFaultVerdict,
    card: noFaultCard,
    alert: noFaultAlert,
    "run-manifest": noFaultRunManifest,
    graph: noFaultGraph,
    onsets: noFaultOnsets,
    changes: noFaultChanges,
    receipt: noFaultReceipt,
  },
  [AI_RECORD]: {
    "": aiStatus,
    verdict: aiVerdict,
    card: aiCard,
    alert: aiAlert,
    "config-lock": aiConfigLock,
    "run-manifest": aiRunManifest,
    graph: aiGraph,
    onsets: aiOnsets,
    changes: aiChanges,
    receipt: aiReceipt,
    proposals: aiProposals,
    "agent-trace": aiAgentTrace,
  },
};

/** Captured series by run and `service|signal`; any other query is an empty list, as the gateway's. */
const series: Record<string, Record<string, unknown[]>> = {
  [CONFIRMED]: {
    "payment|log_error_rate": confirmedSeriesPayment,
    "checkout|log_error_rate": confirmedSeriesCheckout,
    "frontend|latency_p99": confirmedSeriesFrontend,
  },
  [AI_RECORD]: { "checkout|cpu": aiSeriesCheckout, "frontend|latency_p99": aiSeriesFrontend },
};

type EvidenceFixture = typeof confirmedEvidence;
const evidence: Record<string, EvidenceFixture> = {
  [CONFIRMED]: confirmedEvidence,
  [AI_RECORD]: aiEvidence as EvidenceFixture,
};

/** A response a test builds itself (a status code, a stream), instead of a JSON body. */
export class Raw {
  constructor(readonly make: () => Response) {}
}

/**
 * Paths (without /api/v1) whose response a test replaces, e.g. `/runs/<id>/verdict`: a JSON body,
 * a `Raw` response, or a function called per request (with the request URL) that returns either.
 */
export type Overrides = Record<string, unknown>;

export interface Call {
  method: string;
  url: URL;
  body: string | null;
  headers: Headers;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const notFound = () => json({ error: { code: "not_found", message: "no such route in the stub" } }, 404);

function evidencePage(url: URL, all: EvidenceFixture): Response {
  const q = url.searchParams;
  const rows = all.items.filter(
    (row) =>
      (q.get("candidate") ?? row.candidate) === row.candidate &&
      (q.get("kind") ?? row.kind) === row.kind &&
      (q.get("origin") ?? row.origin) === row.origin,
  );
  const limit = Number(q.get("limit") ?? "200");
  const offset = Number(q.get("offset") ?? "0");
  return json({ items: rows.slice(offset, offset + limit), total: rows.length, limit, offset });
}

/** A `text/event-stream` body with these messages, then the end of the stream. */
export function sse(...messages: { event: string; data: unknown }[]): Raw {
  const text = messages
    .map(
      (m) => `event: ${m.event}
data: ${JSON.stringify(m.data)}

`,
    )
    .join("");
  return new Raw(() => new Response(text, { headers: { "content-type": "text/event-stream" } }));
}

/** Replays requested in this stub's lifetime: GET answers 404 until a POST asked for one. */
type Replays = Set<string>;

function replayRoute(method: string, runId: string, replays: Replays): Response {
  if (method === "POST") {
    if (runs[runId] === undefined) return notFound();
    replays.add(runId);
    const queued = { run_id: runId, state: "queued", exit_code: null, meaning: null, error: null };
    return json({ ...queued, checks: [], env_drift: [], first_divergence: null }, 202);
  }
  if (!replays.has(runId))
    return json({ error: { code: "replay_not_found", message: "no replay was requested" } }, 404);
  return json({ ...aiReplay, run_id: runId });
}

function route(method: string, url: URL, overrides: Overrides, replays: Replays): Response {
  const path = url.pathname.replace(/^\/api\/v1/, "");
  if (path in overrides) {
    const given = overrides[path];
    const body: unknown = typeof given === "function" ? (given as (at: URL) => unknown)(url) : given;
    return body instanceof Raw ? body.make() : json(body);
  }
  if (method === "POST" && path === "/runs") return json(confirmedStatus, 200);
  if (path === "/health") return json(health);
  if (path === "/datasets") return json(datasets);
  if (path === `/cases/synth/${confirmedCase.case_id}`) return json(confirmedCase);
  if (path === "/cases" && url.searchParams.get("dataset") === "synth") return json(casesSynth);
  if (path === "/runs" && url.searchParams.get("dataset") === "synth") return json(runsSynth);
  const match = /^\/runs\/([0-9a-f]{16})(?:\/(.*))?$/.exec(path);
  if (match?.[1] === undefined) return notFound();
  const [, runId, rest = ""] = match;
  const atoms = evidence[runId];
  if (atoms !== undefined && rest === "evidence") return evidencePage(url, atoms);
  const atom = /^evidence\/(E[0-9a-f]{10})$/.exec(rest)?.[1];
  if (atoms !== undefined && atom !== undefined) {
    const row = atoms.items.find((r) => r.atom_id === atom);
    return row === undefined ? notFound() : json(row);
  }
  if (rest === "replay") return replayRoute(method, runId, replays);
  if (rest === "series" && runs[runId] !== undefined) {
    const key = `${url.searchParams.get("service") ?? ""}|${url.searchParams.get("signal") ?? ""}`;
    return json(series[runId]?.[key] ?? []);
  }
  const body = runs[runId]?.[rest];
  if (body === undefined && runs[runId] !== undefined && (rest === "proposals" || rest === "agent-trace"))
    return json({ error: { code: "artifact_missing", message: `no ${rest} in this run` } }, 404);
  return body === undefined ? notFound() : json(body);
}

/** `value`, or a failed test when the page lacks it (instead of a non-null assertion). */
export function present<T>(value: T | null | undefined, what = "the element"): T {
  if (value === null || value === undefined) throw new Error(`${what} is not on the page`);
  return value;
}

/** Replace `fetch` with the fixture gateway; returns the list of calls the app made. */
export function stubGateway(overrides: Overrides = {}): Call[] {
  const calls: Call[] = [];
  const replays: Replays = new Set();
  vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(input instanceof Request ? input.url : input.toString());
    const method = init?.method ?? "GET";
    calls.push({
      method,
      url,
      body: typeof init?.body === "string" ? init.body : null,
      headers: new Headers(init?.headers),
    });
    return Promise.resolve(route(method, url, overrides, replays));
  });
  return calls;
}

/**
 * The fixture gateway behind a switch: while `away.down` is true every request fails the way fetch
 * fails when no server answers (a stopped gateway, no network).
 */
export function stubGatewayAway(overrides: Overrides = {}): { calls: Call[]; away: { down: boolean } } {
  const calls = stubGateway(overrides);
  const gateway = globalThis.fetch;
  const away = { down: false };
  vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) =>
    away.down ? Promise.reject(new TypeError("Failed to fetch")) : gateway(input, init),
  );
  return { calls, away };
}

export function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
