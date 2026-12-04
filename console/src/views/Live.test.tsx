// Live view (docs/06 §5.2 "/live", §3.4): the receiver-off explanation, the status tiles, the RED
// panels and their table, the event feed read with fetch (Last-Event-ID, step events skipped), the
// live runs list, and "Diagnose now" behind a confirmation.
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { LiveSeries, LiveStatus, RunStatus } from "../../../contracts/generated/ts/api";
import { parseSse } from "../api";
import { Raw, health, renderAt, stubGateway } from "../test/gateway";
import { readTokens } from "../tokens";
import { bufferAdvice, feedKey } from "./Live";
import { formatValue, linesFor, liveOption } from "./liveOption";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const T0 = 1_795_925_000_000_000_000;
const RUN = "0123456789abcdef";

const liveHealth = { ...health, live: { enabled: true, receiving: true } };

const status: LiveStatus = {
  receiving: true,
  seconds_since_last_batch: 0.5,
  rows: { metrics: 0, logs: 0, spans: 32000, events: 0 },
  bytes: { metrics: 0, logs: 0, spans: 5 * 1024 * 1024, events: 0 },
  oldest_ns: T0 - 1_440_000_000_000,
  newest_ns: T0,
  requests: { accepted: 95, duplicate: 2, rejected: 1 },
  dropped: { too_large: 3 },
  scrub: {},
  snapshots: ["snap"],
  run_ids: [RUN],
  watcher: {
    state: "settling",
    interval_s: 10,
    cooldown_s: 900,
    settle_s: 120,
    last_alert_ns: T0,
    pending_trigger_ns: T0,
    alerts: 1,
    checks: 11,
    last_check_ms: 78,
    last_error: null,
  },
};

const series: LiveSeries = {
  bucket_s: 10,
  entry_services: ["frontend"],
  series: [
    {
      service: "frontend",
      signal: "latency",
      sli: "latency_p99",
      unit: "ms",
      t_ns: [T0, T0 + 1e10],
      value: [40, 673],
    },
    { service: "frontend", signal: "errors", sli: "error_rate", unit: "ratio", t_ns: [T0], value: [0.29] },
    { service: "frontend", signal: "span_rate", sli: "span_rate", unit: "1/s", t_ns: [T0], value: [6.2] },
  ],
};

const liveRun: RunStatus = {
  run_id: RUN,
  dataset: "live",
  case_id: "aaaaaaaaaaaa",
  ai_mode: "off",
  state: "running",
  step: 3,
  step_name: "anomara",
  error: null,
};

/** The live event stream with ids, as the gateway writes it (06 §3.4). */
function liveEvents(): Raw {
  const events: [number, string, unknown][] = [
    [
      1,
      "alert_fired",
      { t_alert_ns: T0, entry_services: ["frontend"], signal: "latency_p99", threshold: 3, settle_s: 120 },
    ],
    [
      2,
      "snapshot_written",
      {
        snapshot_id: "abcdef0123456789",
        case_id: "aaaaaaaaaaaa",
        t_trigger_ns: T0,
        trigger: "watcher",
        rows: { spans: 1200, metrics: 0 },
      },
    ],
    [
      3,
      "run_progress",
      {
        run_id: RUN,
        case_id: "aaaaaaaaaaaa",
        ai_mode: "off",
        event: "queued",
        state: "queued",
        snapshot_id: "abcdef0123456789",
      },
    ],
    [4, "run_progress", { run_id: RUN, step: 0, step_name: "infralume", event: "start" }],
  ];
  const text = `: live events\n\n${events.map(([id, event, data]) => `id: ${String(id)}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join("")}`;
  return new Raw(() => new Response(text, { headers: { "content-type": "text/event-stream" } }));
}

function stubLive(extra: Record<string, unknown> = {}) {
  return stubGateway({
    "/health": liveHealth,
    "/live/status": status,
    "/live/series": series,
    "/live/events": () => liveEvents(),
    "/runs": [liveRun],
    ...extra,
  });
}

describe("live view, receiver off", () => {
  it("explains how to turn the receiver on and calls no live route", async () => {
    const calls = stubGateway({ "/runs": [] });
    renderAt("/live");
    expect(await screen.findByRole("heading", { name: "The live receiver is off" })).toBeTruthy();
    expect(screen.getByText("live.enabled: true")).toBeTruthy();
    // #685 trial D1: 127.0.0.1 inside a container is the container; the guide has the details.
    expect(screen.getByText("http://host.docker.internal:4319")).toBeTruthy();
    const guide = screen.getByRole("link", { name: "live setup guide" });
    expect(guide.getAttribute("href")).toMatch(/\/docs\/guide\/live-setup\.md$/);
    expect(screen.queryByRole("button", { name: /Diagnose now/ })).toBeNull();
    expect(await screen.findByText(/No live runs yet/)).toBeTruthy();
    expect(calls.some((c) => c.url.pathname.startsWith("/api/v1/live/"))).toBe(false);
  });

  it("treats a 503 live_disabled from /live/status as off", async () => {
    const off = new Raw(
      () =>
        new Response(
          JSON.stringify({ error: { code: "live_disabled", message: "the live receiver is off" } }),
          {
            status: 503,
            headers: { "content-type": "application/json" },
          },
        ),
    );
    stubLive({ "/live/status": off, "/live/events": off });
    renderAt("/live");
    expect(await screen.findByRole("heading", { name: "The live receiver is off" })).toBeTruthy();
  });
});

describe("live view, receiver on", () => {
  it("shows receiving, buffer, watcher and receiver counts as words", async () => {
    stubLive();
    renderAt("/live");
    const tiles = within(await screen.findByLabelText("Live status"));
    expect(tiles.getByText("receiving")).toBeTruthy();
    expect(tiles.getByText("32,000")).toBeTruthy();
    expect(tiles.getByText("settling")).toBeTruthy();
    expect(tiles.getByText("11 checks · 1 alert · last check took 78 ms")).toBeTruthy();
    expect(tiles.getByText("2 duplicate · 1 rejected · 3 dropped")).toBeTruthy();
  });

  it("draws one panel per RED signal with its last complete bucket, and a table alternative", async () => {
    stubLive();
    const view = renderAt("/live");
    // Latency has two buckets: the newest (673 ms) is still filling, so the headline is 40 ms.
    expect(await screen.findByText("40 ms")).toBeTruthy();
    expect(screen.queryByText("673 ms")).toBeNull();
    expect(screen.getByText("frontend · latency_p99, last complete bucket")).toBeTruthy();
    expect(screen.getByText("frontend · error_rate, partial bucket")).toBeTruthy();
    expect(screen.getByText("29%")).toBeTruthy();
    expect(screen.getByText("6.2/s")).toBeTruthy();
    expect(screen.getAllByTestId("live-chart").map((c) => c.textContent)).toEqual([
      "Request rate of frontend",
      "Errors of frontend",
      "Latency of frontend",
    ]);
    view.unmount();
    renderAt("/live?charts=table");
    expect(await screen.findByText("Latency · frontend (latency_p99, 2 points)")).toBeTruthy();
    expect(screen.queryByTestId("live-chart")).toBeNull();
  });

  it("reads the event stream with the token header and Last-Event-ID, skipping step events", async () => {
    const calls = stubLive();
    renderAt("/live");
    const feed = within(await screen.findByRole("region", { name: "Events" }));
    expect(await feed.findByText(/SLO breach on/)).toBeTruthy();
    expect(feed.getByText(/robust z ≥ 3 over the baseline/)).toBeTruthy();
    expect(feed.getByText(/by the alert watcher/)).toBeTruthy();
    expect(feed.getByText(/written, 1,200 spans/)).toBeTruthy();
    expect(feed.getByText(/queued with AI off/)).toBeTruthy();
    expect(feed.getAllByRole("listitem")).toHaveLength(3); // the step "start" event is not listed
    const stream = calls.find((c) => c.url.pathname === "/api/v1/live/events");
    expect(stream?.headers.get("last-event-id")).toBe("0");
    expect(stream?.headers.get("accept")).toBe("text/event-stream");
  });

  it("lists live runs with their step while running", async () => {
    stubLive();
    renderAt("/live");
    const runs = within(await screen.findByRole("region", { name: "Live runs" }));
    expect(await runs.findByText(RUN)).toBeTruthy();
    const step = runs.getByText("step 4 of 14 (anomara)");
    // The step sits inside its run's list item, so it is announced with the run.
    expect(step.closest("li")?.textContent).toContain(RUN);
  });

  it("asks before Diagnose now, then posts and links the queued run", async () => {
    const calls = stubLive({ "/live/diagnose": { ...liveRun, state: "queued", step: 0 } });
    renderAt("/live");
    fireEvent.click(await screen.findByRole("button", { name: "Diagnose now…" }));
    expect(screen.getByRole("heading", { name: "Diagnose now?" })).toBeTruthy();
    expect(calls.some((c) => c.url.pathname === "/api/v1/live/diagnose")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Diagnose now?" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Diagnose now…" }));
    fireEvent.change(screen.getByLabelText("Minutes before now"), { target: { value: "15" } });
    fireEvent.click(screen.getByRole("button", { name: "Snapshot and diagnose" }));
    expect(await screen.findByRole("heading", { name: "Diagnosis queued" })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/v1/live/diagnose");
    expect(post?.body).toBe(JSON.stringify({ before_min: 15 }));
    expect(screen.getByRole("link", { name: "Open the run" }).getAttribute("href")).toBe(`/runs/${RUN}`);
  });

  it("says in plain words when to click, and keeps the button off with an empty buffer", async () => {
    // v1.0 customer trial, item 6: the panel spoke in config keys and snapshotted an empty buffer.
    const empty = {
      ...status,
      rows: { metrics: 0, logs: 0, spans: 0, events: 0 },
      oldest_ns: null,
      newest_ns: null,
    };
    const calls = stubLive({
      "/live/status": { ...empty, seconds_since_last_batch: null, receiving: false },
    });
    renderAt("/live");
    fireEvent.click(await screen.findByRole("button", { name: "Diagnose now…" }));
    expect(screen.getByText(/Wait about 90 seconds to 2 minutes after the problem starts/)).toBeTruthy();
    const go = await screen.findByRole<HTMLButtonElement>("button", { name: "Snapshot and diagnose" });
    await waitFor(() => {
      expect(go.disabled).toBe(true);
    });
    const reason = document.getElementById(go.getAttribute("aria-describedby") ?? "");
    expect(reason?.textContent).toMatch(/^Nothing to diagnose yet: no telemetry has arrived\./);
    fireEvent.click(go);
    expect(calls.some((c) => c.url.pathname === "/api/v1/live/diagnose")).toBe(false);
  });

  it("refuses a minutes value that is not a whole number of 1 or more", async () => {
    stubLive();
    renderAt("/live");
    fireEvent.click(await screen.findByRole("button", { name: "Diagnose now…" }));
    fireEvent.change(screen.getByLabelText("Minutes before now"), { target: { value: "0" } });
    await waitFor(() => {
      expect(screen.getByRole<HTMLButtonElement>("button", { name: "Snapshot and diagnose" }).disabled).toBe(
        true,
      );
    });
  });

  it("says the AI record run will fail only when the gateway says live diagnoses need the model", async () => {
    // v1.0.1 final review: a gateway degraded by jobs.default_ai_mode: record, with live.ai_modes
    // [off], queues no record run, yet the panel said that run would fail.
    const down = (reason: string) => ({
      ...liveHealth,
      status: "degraded",
      reason,
      ai: { ...liveHealth.ai, reachable: false },
    });
    const sure =
      "The AI model does not answer, so the AI record run this queues will fail; the AI off run still works.";
    const maybe =
      "The AI model does not answer. If live.ai_modes includes record, the AI record run this queues will fail; the AI off run still works.";
    stubLive({
      "/health": down(
        "Live diagnoses include an AI run (live.ai_modes: record), but its model runtime (ollama) does not answer; AI-off runs and replays still work.",
      ),
    });
    renderAt("/live");
    fireEvent.click(await screen.findByRole("button", { name: "Diagnose now…" }));
    expect(screen.getByText(sure)).toBeTruthy();
    cleanup();

    stubLive({
      "/health": down(
        "AI is on by default (jobs.default_ai_mode: record), but its model runtime (ollama) does not answer; AI-off runs and replays still work.",
      ),
    });
    renderAt("/live");
    fireEvent.click(await screen.findByRole("button", { name: "Diagnose now…" }));
    expect(screen.getByText(maybe)).toBeTruthy();
    expect(screen.queryByText(sure)).toBeNull();
  });
});

describe("live helpers", () => {
  it("says how much data the buffer holds against the 20-minute baseline", () => {
    expect(bufferAdvice(undefined)).toBeNull();
    expect(bufferAdvice({ ...status, rows: { spans: 0 } })?.empty).toBe(true);
    expect(bufferAdvice(status)).toEqual({
      empty: false,
      text: "The buffer holds 24 minutes of data, enough for a diagnosis.",
    });
    const short = { ...status, oldest_ns: T0 - 5 * 60_000_000_000 };
    expect(bufferAdvice(short)?.text).toMatch(/^The buffer holds 5 minutes of data\. A diagnosis compares/);
  });

  it("keeps the SSE id field", () => {
    expect(parseSse("id: 7\nevent: alert_fired\ndata: {}\n\n").messages).toEqual([
      { event: "alert_fired", data: "{}", id: "7" },
    ]);
  });

  it("lists alerts, snapshots, a queued run and one end per run", () => {
    const item = (id: string, event: string, data: Record<string, unknown>) => ({ id, event, data });
    expect(feedKey(item("1", "alert_fired", {}))).toBe("1");
    expect(feedKey(item("2", "run_progress", { run_id: RUN, event: "queued" }))).toBe(`${RUN}:queued`);
    expect(
      feedKey(item("3", "run_progress", { run_id: RUN, event: "done", step_name: "infralume" })),
    ).toBeNull();
    expect(
      feedKey(item("4", "run_progress", { run_id: RUN, event: "done", step_name: "causivra.receipt" })),
    ).toBe(`${RUN}:end`);
    expect(feedKey(item("5", "run_progress", { run_id: RUN, event: "failed" }))).toBe(`${RUN}:end`);
  });

  it("formats values by unit and starts ratio and rate axes at zero", () => {
    expect(formatValue(0.2912, "ratio")).toBe("29.1%");
    expect(formatValue(6.25, "1/s")).toBe("6.25/s");
    expect(formatValue(673.4, "ms")).toBe("673 ms");
    const errors = liveOption(linesFor(series, "errors"), readTokens(), false);
    expect(errors.yAxis).toMatchObject({ min: 0 });
    const latency = liveOption(linesFor(series, "latency"), readTokens(), true);
    expect(latency.yAxis).toMatchObject({ scale: true });
    expect(latency.animation).toBe(false);
  });

  it("orders entry services first", () => {
    const [latency] = series.series;
    if (latency === undefined) throw new Error("fixture without a series");
    const two: LiveSeries = {
      ...series,
      entry_services: ["web"],
      series: [
        { ...latency, service: "api" },
        { ...latency, service: "web" },
      ],
    };
    expect(linesFor(two, "latency").map((l) => l.service)).toEqual(["web", "api"]);
  });
});
