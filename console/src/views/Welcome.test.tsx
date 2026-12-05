// First-run guide (#685 Phase 3, decision 3): the gate opens it once on a first start and never over
// a deep link or the Connection screen; Skip and Finish remember it; a computer gets the setup,
// engine check, setup step and sample run; the phone app gets what it does, pairing, alerts, done.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { type MockInstance, afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { NO_GATEWAY_EVENT, PIN_MISMATCH_EVENT, resolvedOrigin, setConnection } from "../api";
import { loadOnboarded, saveRoute } from "../prefs";
import { PAGE as CASES_PAGE } from "./CaseList";
import { navigation } from "../shell";
import { CONFIRMED, health, present, renderAt, stubGateway } from "../test/gateway";

const ONBOARDED = "veyltrace.onboarded";
const SHELL = {
  version: "1.1.0",
  updates: "off",
  autoCheck: false,
  dataDir: "C:\\Users\\me\\AppData\\Local\\dev.veyltrace.console\\data",
  configDir: "C:\\Users\\me\\AppData\\Local\\dev.veyltrace.console\\config",
  logsDir: "C:\\Users\\me\\AppData\\Local\\dev.veyltrace.console\\logs",
  lan: false,
};

function firstStart(): void {
  window.localStorage.removeItem(ONBOARDED);
}

const welcome = () => screen.findByRole("heading", { level: 2, name: "Welcome to Veyltrace" });
const stepHeading = (name: string) => screen.findByRole("heading", { level: 3, name });

let go: MockInstance<(href: string) => void>;

beforeEach(() => {
  go = vi.spyOn(navigation, "go").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "__VEYLTRACE_SHELL__");
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  Reflect.deleteProperty(navigator, "clipboard");
  setConnection({ origin: "", token: "", pin: "" });
});

describe("first-run gate", () => {
  it("opens the guide on a first start at the start page, once", async () => {
    firstStart();
    stubGateway();
    renderAt("/");
    expect(await welcome()).toBeTruthy();
    expect(loadOnboarded()).toBe(false); // only Finish or Skip remember it
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Cases" }),
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Welcome to Veyltrace" })).toBeNull();
  });

  it.each([
    ["a link to a run", `/runs/${CONFIRMED}`],
    ["a link with a dataset", "/?dataset=synth"],
    ["the Connection screen", "/connection?reason=unauthorized"],
  ])("never covers %s", async (_, path) => {
    firstStart();
    stubGateway();
    renderAt(path);
    await waitFor(() => {
      expect(screen.getByRole("main").textContent).not.toBe("");
    });
    // Let any pending effect run before asserting nothing redirected.
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByRole("heading", { name: "Welcome to Veyltrace" })).toBeNull();
  });

  it("stays away from a device that used the console before the guide existed", async () => {
    firstStart();
    window.localStorage.setItem("veyltrace.route", JSON.stringify({ origin: "x", route: "/live" }));
    stubGateway();
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Welcome to Veyltrace" })).toBeNull();
  });

  it("opens the guide again on the next start when it was neither finished nor skipped", async () => {
    // Before: the first start remembered "/" at once, so after an engine restart (the desktop shell
    // reloads the console on "/") or closing the app during the guide it never came back.
    firstStart();
    stubGateway();
    renderAt("/");
    expect(await welcome()).toBeTruthy();
    cleanup();
    expect(window.localStorage.getItem("veyltrace.route")).not.toBeNull(); // the device counts as used
    expect(loadOnboarded()).toBe(false);
    renderAt("/");
    expect(await welcome()).toBeTruthy();
    cleanup();
    // The apps reopen the remembered page on "/": the unfinished guide wins over it.
    saveRoute(resolvedOrigin(), `/runs/${CONFIRMED}`);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/"]}>
          <AppRoutes restoreRoute />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await welcome()).toBeTruthy();
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByRole("heading", { name: `Run ${CONFIRMED}` })).toBeNull();
  });

  it("does not open the guide again on the next start once it was skipped", async () => {
    firstStart();
    stubGateway();
    renderAt("/");
    fireEvent.click(await screen.findByRole("button", { name: "Skip setup" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    cleanup();
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Welcome to Veyltrace" })).toBeNull();
  });

  it("stays away once the guide was finished or skipped", async () => {
    stubGateway(); // the shared setup marks every test's device as onboarded
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
  });

  it("keeps the guide on screen when no gateway answers (the phone app's first start)", async () => {
    firstStart();
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    stubGateway();
    renderAt("/");
    expect(await welcome()).toBeTruthy();
    act(() => {
      window.dispatchEvent(new Event(NO_GATEWAY_EVENT));
    });
    expect(screen.getByRole("heading", { level: 2, name: "Welcome to Veyltrace" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: "Connection" })).toBeNull();
  });

  it("still opens the Connection screen over the guide when the paired certificate changed", async () => {
    // Before: every Connection event was held back on /welcome, the pin-mismatch warning too.
    firstStart();
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    stubGateway();
    renderAt("/");
    expect(await welcome()).toBeTruthy();
    act(() => {
      window.dispatchEvent(new Event(PIN_MISMATCH_EVENT));
    });
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/certificate of .+ changed/);
  });
});

describe("guide on a computer", () => {
  it("Skip remembers the guide and opens the cases", async () => {
    firstStart();
    stubGateway();
    renderAt("/welcome");
    fireEvent.click(await screen.findByRole("button", { name: "Skip setup" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadOnboarded()).toBe(true);
  });

  it("walks through setup, engine check and the phone step, moving focus to each step", async () => {
    firstStart();
    stubGateway();
    renderAt("/welcome");
    const steps = within(screen.getByRole("list", { name: "Setup steps" }));
    expect(steps.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "1Choose your setup",
      "2Check the engine",
      "3Set up",
      "4Try a sample incident",
    ]);
    const first = await stepHeading("Choose your setup");
    expect(document.activeElement).toBe(first);
    expect(screen.getByText("Step 1 of 4")).toBeTruthy();
    const choices = within(screen.getByRole("group", { name: "How will you use Veyltrace?" }));
    expect(choices.getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual([
      "pc",
      "phone",
      "docker",
    ]);
    expect(choices.getByRole("radio", { name: /PC only/ })).toHaveProperty("checked", true);
    fireEvent.click(choices.getByRole("radio", { name: /PC plus phone/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    const check = await stepHeading("Check the engine");
    expect(document.activeElement).toBe(check);
    expect(steps.getAllByRole("listitem")[0]?.textContent).toBe("✔Choose your setup (done)");
    expect(steps.getAllByRole("listitem")[1]?.getAttribute("aria-current")).toBe("step");
    expect(await screen.findByText("running")).toBeTruthy();
    expect(
      screen.getByText(`The Veyltrace engine answers: version ${health.version}, at`, { exact: false }),
    ).toBeTruthy();
    // The fixture's model was not checked: optional, never a failure.
    expect(screen.getByText("optional")).toBeTruthy();
    expect(screen.getByText(/^Not checked\. That is fine: analyses run with AI off/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(await stepHeading("Set up")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Devices" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Devices" })).toBeTruthy();
    expect(loadOnboarded()).toBe(true); // pairing ends the guide
    expect(go).not.toHaveBeenCalled();
  });

  it("asks the desktop app to turn on the local network and show a pairing code", async () => {
    firstStart();
    Reflect.set(window, "__VEYLTRACE_SHELL__", SHELL);
    stubGateway();
    renderAt("/welcome?step=3&setup=phone");
    fireEvent.click(await screen.findByRole("button", { name: "Show a pairing code" }));
    expect(go).toHaveBeenCalledWith("http://shell-action.invalid/lan-on-pair");
    expect(loadOnboarded()).toBe(true);
  });

  it("calls an AI model that does not answer optional, not a failure", async () => {
    stubGateway({ "/health": { ...health, ai: { ...health.ai, reachable: false } } });
    renderAt("/welcome?step=2");
    expect(await screen.findByText(/does not answer\. That is fine: analyses run with AI off/)).toBeTruthy();
    expect(screen.getByText("optional")).toBeTruthy();
    expect(screen.queryByText("error")).toBeNull();
  });

  it("says when the engine cannot be reached, and checks again", async () => {
    stubGateway();
    const gateway = globalThis.fetch;
    let down = true;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) =>
      down ? Promise.reject(new TypeError("Failed to fetch")) : gateway(input, init),
    );
    renderAt("/welcome?step=2");
    expect(await screen.findByText("not reachable")).toBeTruthy();
    expect(screen.getByText(/Can't reach the Veyltrace engine at/)).toBeTruthy();
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByText("running")).toBeTruthy();
  });

  it("shows the Docker commands to copy and the way to the Connection screen", async () => {
    stubGateway();
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderAt("/welcome?step=3&setup=docker");
    expect(
      await screen.findByText("docker compose -f deploy/docker/compose.yaml up -d --build"),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Copy: build and start" }));
    expect(writeText).toHaveBeenCalledWith("docker compose -f deploy/docker/compose.yaml up -d --build");
    expect(await screen.findByText("Copied")).toBeTruthy();
    expect(screen.getByText(/Never forward port 8443 to the internet/)).toBeTruthy();
    expect(
      within(screen.getByRole("main")).getByRole("link", { name: "Connection" }).getAttribute("href"),
    ).toBe("/connection");
  });

  it("starts a sample incident with AI off, opens its run and remembers the guide", async () => {
    firstStart();
    const calls = stubGateway();
    renderAt("/welcome?step=4");
    const samples = within(await screen.findByRole("group", { name: "Sample incident" }));
    const radios = samples.getAllByRole("radio");
    expect(radios).toHaveLength(5);
    expect(radios[0]).toHaveProperty("checked", true);
    fireEvent.click(present(radios[1]));
    fireEvent.click(screen.getByRole("button", { name: "Run this sample" }));
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Welcome to Veyltrace" })).toBeNull();
    });
    const post = present(calls.find((c) => c.method === "POST" && c.url.pathname === "/api/v1/runs"));
    expect(JSON.parse(present(post.body))).toEqual({
      dataset: "synth",
      case_id: present(radios[1]).getAttribute("value"),
      ai_mode: "off",
    });
    expect(loadOnboarded()).toBe(true);
    // The case list's page size, as under the same query key the case list caches its first page.
    const listed = present(calls.find((c) => c.url.pathname === "/api/v1/cases"));
    expect(listed.url.searchParams.get("limit")).toBe(String(CASES_PAGE));
    // The run page of the started run (the stub answers with the confirmed run's status).
    await waitFor(() => {
      expect(calls.some((c) => c.url.pathname === `/api/v1/runs/${CONFIRMED}`)).toBe(true);
    });
  });

  it("Finish without a sample remembers the guide", async () => {
    firstStart();
    stubGateway();
    renderAt("/welcome?step=4");
    fireEvent.click(await screen.findByRole("button", { name: "Finish without a sample" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadOnboarded()).toBe(true);
  });
});

describe("guide in the phone app", () => {
  it("has its own steps and leads to the Connection screen to pair, coming back afterwards", async () => {
    firstStart();
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    stubGateway();
    renderAt("/welcome");
    const steps = within(screen.getByRole("list", { name: "Setup steps" }));
    expect(steps.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "1What this app does",
      "2Pair this phone",
      "3Alerts",
      "4Done",
    ]);
    expect(await stepHeading("What this app does")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "How will you use Veyltrace?" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await stepHeading("Pair this phone")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Scan or type a pairing code" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    // The Connection screen knows where to return after pairing.
    expect(screen.getByRole("button", { name: "Save and continue" })).toBeTruthy();
  });

  it("shows the phone alerts and finishes", async () => {
    firstStart();
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    stubGateway({
      "/__veyltrace/watch": {
        enabled: false,
        background: false,
        state: "off",
        notifications: "prompt",
        background_supported: true,
        last_alert: null,
      },
    });
    renderAt("/welcome?step=3");
    expect(await screen.findByRole("heading", { name: "Phone alerts" })).toBeTruthy();
    expect(screen.getByText("Optional. You can change this later in Settings.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await stepHeading("Done")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));
    await waitFor(() => {
      expect(loadOnboarded()).toBe(true);
    });
  });
});
