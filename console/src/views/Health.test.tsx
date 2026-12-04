// Gateway health chip and panel (docs/06 §5.2): the optional AI model being offline is neutral, not
// "Gateway degraded"; the panel says what each part means and what to do, in plain words. Whether the
// model is needed is the gateway's call (06 §3.2): `degraded` exactly then, with a `reason`.
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Health } from "../../../contracts/generated/ts/api";
import { ApiError, GatewayUnreachable, resolvedOrigin } from "../api";
import { health, present, renderAt, stubGateway, stubGatewayAway } from "../test/gateway";
import { healthChip, healthNote } from "./Health";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const ok = health as Health;
/** `reason` as the gateway words it for provider ollama (`_reason` in its app.py; test_probe.py). */
const REASON = {
  off: "AI is off; its model runtime (ollama) does not answer, which only AI record runs need.",
  replay:
    "AI replays recorded answers by default (jobs.default_ai_mode: replay); its model runtime (ollama) does not answer, which only AI record runs need.",
  record:
    "AI is on by default (jobs.default_ai_mode: record), but its model runtime (ollama) does not answer; AI-off runs and replays still work.",
  live: "Live diagnoses include an AI run (live.ai_modes: record), but its model runtime (ollama) does not answer; AI-off runs and replays still work.",
};
/**
 * The gateway's answer while its model runtime does not answer: `degraded` only when the defaults
 * need the model, new runs in AI record or (`liveRecord`) live on with record in `live.ai_modes`.
 */
const aiOffline = (mode: Health["ai"]["default_mode"], liveRecord = false): Health => {
  const needed = mode === "record" || liveRecord;
  return {
    ...ok,
    status: needed ? "degraded" : "ok",
    reason: mode === "record" ? REASON.record : liveRecord ? REASON.live : REASON[mode],
    ai: { ...ok.ai, default_mode: mode, reachable: false },
    live: liveRecord ? { enabled: true, receiving: true } : ok.live,
  };
};
/** A gateway before v1.0.1: no `reason`, and `degraded` whenever the model does not answer. */
const older = (mode: Health["ai"]["default_mode"]): Health => {
  const answer: Partial<Health> = { ...aiOffline(mode), status: "degraded" };
  delete answer.reason;
  return answer as Health;
};

/** The panel's item under heading `title`, as text. */
async function item(title: string, server = "Gateway"): Promise<string> {
  const panel = within(
    present((await screen.findByRole("heading", { name: `${server} health` })).parentElement),
  );
  return (await panel.findByRole("heading", { name: title })).closest("li")?.textContent ?? "";
}

describe("health chip", () => {
  it("says what the gateway's answer means for runs", () => {
    const label = (h: Health | undefined, error: Error | null = null, unset = false) =>
      healthChip(h, error, unset);
    expect(label(ok)).toMatchObject({ tone: "ok", label: "Gateway ok" });
    expect(healthChip(ok, null, false, true)).toMatchObject({ tone: "neutral", label: "Checking AI model…" });
    expect(healthChip(aiOffline("off"), null, false, true)).toMatchObject({
      label: "AI model offline (optional)",
    });
    // The gateway stays ok while nothing it is set to do needs the model: neutral, not amber.
    expect(label(aiOffline("off"))).toMatchObject({ tone: "neutral", label: "AI model offline (optional)" });
    expect(label(aiOffline("replay"))).toMatchObject({
      tone: "neutral",
      label: "AI model offline (optional)",
    });
    // It is degraded when new runs use AI record, or live diagnoses queue it: a warning that names
    // the real problem.
    expect(label(aiOffline("record"))).toMatchObject({ tone: "warn", label: "AI model offline" });
    expect(label(aiOffline("off", true))).toMatchObject({ tone: "warn", label: "AI model offline" });
    expect(label(aiOffline("replay", true))).toMatchObject({ tone: "warn", label: "AI model offline" });
    // A degraded gateway for any other reason stays a warning.
    expect(label({ ...ok, status: "degraded" })).toMatchObject({ tone: "warn", label: "Gateway degraded" });
    expect(label(ok, new GatewayUnreachable("http://x", "Failed to fetch"))).toMatchObject({
      tone: "bad",
      label: "Gateway unreachable",
    });
    expect(label(ok, new ApiError(500, "http_error", "HTTP 500"))).toMatchObject({ label: "Gateway error" });
    expect(label(undefined)).toMatchObject({ tone: "neutral", label: "Checking gateway…" });
    expect(label(undefined, null, true)).toMatchObject({ tone: "neutral", label: "No gateway set" });
  });

  it("shows the optional AI model offline as neutral, with what it means and how to turn it on", async () => {
    stubGateway({ "/health": aiOffline("off") });
    renderAt("/");
    expect(await screen.findByText("AI model offline (optional)")).toBeTruthy();
    expect(screen.queryByText("Gateway degraded")).toBeNull();
    expect(screen.getByLabelText("Gateway health: ok, AI model offline (optional)")).toBeTruthy();
    const ai = await item("AI model");
    expect(ai).toContain("offline (optional)");
    expect(ai).toContain(REASON.off);
    expect(ai).toContain("To use AI, start Ollama with qwen3.5:9b on the computer that runs Veyltrace.");
    expect(await item("Gateway")).toContain("connected");
  });

  it("warns when new runs need the offline model, and says how to run without it", async () => {
    stubGateway({ "/health": aiOffline("record") });
    renderAt("/");
    expect(await screen.findByText("AI model offline")).toBeTruthy();
    const ai = await item("AI model");
    expect(ai).toContain(REASON.record);
    expect(ai).toContain("or choose AI off when you start a run.");
  });

  it("warns when live diagnoses need the offline model, as the gateway says", async () => {
    // Customer trial D5: live.ai_modes is not in /health, so only the gateway can tell that live
    // diagnoses queue an AI record run (#685); it reports degraded and says so in `reason`.
    const live = aiOffline("off", true);
    expect(healthNote(live)).toBe(REASON.live);
    stubGateway({ "/health": live });
    renderAt("/");
    expect(await screen.findByText("AI model offline")).toBeTruthy();
    expect(screen.queryByText("AI model offline (optional)")).toBeNull();
    const ai = await item("AI model");
    expect(ai).toContain(REASON.live);
    expect(ai).toContain("set live.ai_modes to [off] in the gateway's gateway.yaml.");
    expect(ai).not.toContain("optional");
  });

  it("calls the model optional with live on when live.ai_modes leaves record out", async () => {
    // The live guide's setting without a model runtime, ai_modes: [off]: the gateway stays ok, so
    // the panel must not advise setting what is already set (#685 review).
    const live = { ...aiOffline("off"), live: { enabled: true, receiving: true } };
    expect(healthChip(live, null, false)).toMatchObject({
      tone: "neutral",
      label: "AI model offline (optional)",
    });
    stubGateway({ "/health": live });
    renderAt("/");
    expect(await screen.findByText("AI model offline (optional)")).toBeTruthy();
    const ai = await item("AI model");
    expect(ai).toContain(REASON.off);
    expect(ai).not.toContain("live.ai_modes");
  });

  it("reads a gateway before v1.0.1, which degrades whenever the model does not answer", () => {
    // The phone apps may connect to an older desktop app: its answer has no `reason`.
    expect(healthChip(older("off"), null, false)).toMatchObject({
      tone: "neutral",
      label: "AI model offline (optional)",
    });
    expect(healthChip(older("replay"), null, false)).toMatchObject({ tone: "neutral" });
    expect(healthChip(older("record"), null, false)).toMatchObject({
      tone: "warn",
      label: "AI model offline",
    });
    expect(healthNote(older("off"))).toBe("The optional AI model is offline: runs with AI off work.");
    expect(healthNote(older("record"))).toMatch(/^The AI model is offline, and new runs use AI record/);
  });

  it("says when it cannot reach the gateway and where to change it, hiding the stale parts", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/");
    expect(await screen.findByText("Gateway unreachable")).toBeTruthy();
    const gateway = await item("Gateway");
    expect(gateway).toContain(`Can't reach ${resolvedOrigin()}.`);
    expect(gateway).toContain("Check that Veyltrace is running there");
    expect(gateway).not.toMatch(/fetch|CORS|python/i);
    expect(screen.queryByRole("heading", { name: "AI model" })).toBeNull();
    const panel = present((await screen.findByRole("heading", { name: "Gateway health" })).parentElement);
    expect(within(panel).getByRole("link", { name: "Connection" }).getAttribute("href")).toBe("/connection");
  });

  it("calls its server the engine in the desktop app (audit W-13)", async () => {
    Reflect.set(window, "__VEYLTRACE_SHELL__", {
      version: "1.1.0",
      updates: "off",
      autoCheck: false,
      dataDir: "D",
      configDir: "C",
      logsDir: "L",
      lan: false,
    });
    try {
      vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
      renderAt("/");
      expect(await screen.findByText("Engine unreachable")).toBeTruthy();
      expect(screen.queryByText("Gateway unreachable")).toBeNull();
      expect(await screen.findByRole("heading", { name: "Engine health" })).toBeTruthy();
      expect(await item("Engine", "Engine")).toContain("Check that Veyltrace is running there");
    } finally {
      Reflect.deleteProperty(window, "__VEYLTRACE_SHELL__");
    }
  });

  it("says it is checking the AI model while the gateway's first check runs, with no ok-then-offline flip", async () => {
    // Right after a gateway starts, its first model check has not ended (`reachable` null). The chip
    // used to show a green "Gateway ok" and turn into "AI model offline" half a minute later.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let answers = 0;
    const calls = stubGateway({
      "/health": () => {
        answers += 1;
        return answers < 3 ? ok : aiOffline("off");
      },
    });
    renderAt("/connection");
    expect(await screen.findByText("Checking AI model…")).toBeTruthy();
    expect(screen.queryByText("Gateway ok")).toBeNull();
    expect(await item("AI model")).toContain("The gateway is checking whether ollama qwen3.5:9b answers.");
    // It asks again within seconds, not at the 30 s poll.
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(await screen.findByText("AI model offline (optional)")).toBeTruthy();
    expect(screen.queryByText("Gateway ok")).toBeNull();
    expect(calls.filter((c) => c.url.pathname === "/api/v1/health").length).toBeGreaterThanOrEqual(3);
  });

  it("stops waiting after a few answers from a gateway that does not check the model", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stubGateway(); // `reachable` null in every answer (api.health_probe off, fixture mode)
    renderAt("/connection");
    expect(await screen.findByText("Checking AI model…")).toBeTruthy();
    for (let i = 0; i < 5; i += 1) await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(await screen.findByText("Gateway ok")).toBeTruthy();
    expect(await item("AI model")).toContain("The gateway has not checked ollama qwen3.5:9b.");
  });

  it("does not ask every 2 s while the gateway is away, even after an answer with no model check", async () => {
    // The last answer had `reachable` null and every failed check started the count again, so the
    // chip used to poll every 2 s until the gateway answered, over the offline banner's back-off.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { away } = stubGatewayAway(); // `reachable` null in every answer
    // Every request, also those that fail (stubGatewayAway records only the answered ones).
    const tried: string[] = [];
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      tried.push(new URL(input instanceof Request ? input.url : input.toString()).pathname);
      return gateway(input, init);
    });
    const healthTries = () => tried.filter((p) => p === "/api/v1/health").length;
    renderAt("/connection");
    expect(await screen.findByText("Checking AI model…")).toBeTruthy();
    away.down = true;
    for (let i = 0; i < 15; i += 1) await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(await screen.findByText("Gateway unreachable")).toBeTruthy();
    // The next minute: the banner's back-off (16 then 30 s by now) and the chip's 30 s poll, not
    // a try every 2 s.
    const before = healthTries();
    for (let i = 0; i < 30; i += 1) await act(() => vi.advanceTimersByTimeAsync(2_000));
    const during = healthTries() - before;
    expect(during).toBeGreaterThan(0);
    expect(during).toBeLessThanOrEqual(6);
  });

  it("explains live telemetry that is on but waiting for data", async () => {
    stubGateway({ "/health": { ...ok, live: { enabled: true, receiving: false } } });
    renderAt("/connection");
    const live = await item("Live telemetry");
    expect(live).toContain("waiting");
    expect(live).toContain("The receiver is on, but no data arrived recently.");
  });

  it("closes its panel on Escape and gives the focus back to the chip", async () => {
    stubGateway();
    renderAt("/");
    await screen.findByText("Checking AI model…");
    const box = present(document.querySelector<HTMLDetailsElement>("details.health"));
    box.open = true;
    fireEvent.keyDown(document, { key: "Escape" });
    expect(box.open).toBe(false);
    expect(document.activeElement).toBe(box.querySelector("summary"));
  });

  it("adds the gateway's sentence about the AI model to a successful connection test", () => {
    expect(healthNote(ok)).toBe("");
    expect(healthNote(aiOffline("off"))).toBe(REASON.off);
    expect(healthNote(aiOffline("replay"))).toBe(REASON.replay);
    expect(healthNote(aiOffline("record"))).toBe(REASON.record);
  });
});
