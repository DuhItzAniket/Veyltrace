// Gateway health chip and panel (docs/06 §5.2): the optional AI model being offline is neutral, not
// "Gateway degraded"; the panel says what each part means and what to do, in plain words.
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Health } from "../../../contracts/generated/ts/api";
import { ApiError, GatewayUnreachable, resolvedOrigin } from "../api";
import { health, present, renderAt, stubGateway } from "../test/gateway";
import { healthChip, healthNote } from "./Health";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ok = health as Health;
const aiOffline = (mode: Health["ai"]["default_mode"]): Health => ({
  ...ok,
  status: "degraded",
  ai: { ...ok.ai, default_mode: mode, reachable: false },
});

/** The panel's item under heading `title`, as text. */
async function item(title: string): Promise<string> {
  const panel = within(
    present((await screen.findByRole("heading", { name: "Gateway health" })).parentElement),
  );
  return (await panel.findByRole("heading", { name: title })).closest("li")?.textContent ?? "";
}

describe("health chip", () => {
  it("says what the gateway's answer means for runs", () => {
    const label = (h: Health | undefined, error: Error | null = null, unset = false) =>
      healthChip(h, error, unset);
    expect(label(ok)).toMatchObject({ tone: "ok", label: "Gateway ok" });
    // The model is optional while new runs use AI off or replay: neutral, not amber.
    expect(label(aiOffline("off"))).toMatchObject({ tone: "neutral", label: "AI model offline (optional)" });
    expect(label(aiOffline("replay"))).toMatchObject({
      tone: "neutral",
      label: "AI model offline (optional)",
    });
    // New runs need it under AI record: a warning that names the real problem.
    expect(label(aiOffline("record"))).toMatchObject({ tone: "warn", label: "AI model offline" });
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
    expect(ai).toContain(
      "ollama qwen3.5:9b does not answer. New runs use AI off by default, so they do not need it.",
    );
    expect(ai).toContain("To use AI, start Ollama with qwen3.5:9b on the computer that runs Veyltrace.");
    expect(await item("Gateway")).toContain("connected");
  });

  it("warns when new runs need the offline model, and says how to run without it", async () => {
    stubGateway({ "/health": aiOffline("record") });
    renderAt("/");
    expect(await screen.findByText("AI model offline")).toBeTruthy();
    const ai = await item("AI model");
    expect(ai).toContain("new runs use AI record by default, so their AI step fails.");
    expect(ai).toContain("or choose AI off when you start a run.");
  });

  it("does not call the model optional while live diagnoses may need it", async () => {
    // Customer trial D5: with live on, live.ai_modes (off and record by default; not in /health)
    // also queues AI record runs, so "New runs use AI off ..., so they do not need it" was wrong.
    const live = { ...aiOffline("off"), live: { enabled: true, receiving: true } };
    expect(healthChip(live, null, false)).toMatchObject({ tone: "neutral", label: "AI model offline" });
    expect(healthNote(live)).toBe(
      "The AI model is offline: runs with AI off work, and live diagnoses with AI record (live.ai_modes) need it.",
    );
    stubGateway({ "/health": live });
    renderAt("/");
    expect(await screen.findByText("AI model offline")).toBeTruthy();
    expect(screen.queryByText("AI model offline (optional)")).toBeNull();
    const ai = await item("AI model");
    expect(ai).toContain("Runs you start use AI off by default, so they do not need it.");
    expect(ai).toContain("A live diagnosis also queues an AI record run when the gateway's live.ai_modes");
    expect(ai).toContain("set live.ai_modes to [off] in the gateway's gateway.yaml.");
    expect(ai).not.toContain("optional");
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
    await screen.findByText("Gateway ok");
    const box = present(document.querySelector<HTMLDetailsElement>("details.health"));
    box.open = true;
    fireEvent.keyDown(document, { key: "Escape" });
    expect(box.open).toBe(false);
    expect(document.activeElement).toBe(box.querySelector("summary"));
  });

  it("adds one plain sentence about the AI model to a successful connection test", () => {
    expect(healthNote(ok)).toBe("");
    expect(healthNote(aiOffline("off"))).toBe("The optional AI model is offline: runs with AI off work.");
    expect(healthNote(aiOffline("record"))).toMatch(/^The AI model is offline, and new runs use AI record/);
  });
});
