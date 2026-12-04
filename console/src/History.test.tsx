// History and memory (docs/06 §5.6): choices on a page (dataset, filters, views) replace the history
// entry, so the phone's Back button leaves the page instead of undoing them one by one; sheets are
// pushed, so Back closes them; the 401 notice leaves the history once the connection works again;
// theme changes never touch it. The last page and dataset are remembered across restarts.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect } from "react";
import {
  HashRouter,
  MemoryRouter,
  type NavigateFunction,
  useLocation,
  useNavigate,
  useNavigationType,
} from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App, AppRoutes } from "./App";
import { resolvedOrigin, setConnection } from "./api";
import { loadRoute, routeToRemember, saveRoute } from "./prefs";
import { CONFIRMED, Raw, present, stubGateway } from "./test/gateway";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window.navigator, "clipboard");
  Reflect.deleteProperty(window, "isTauri");
  setConnection({ origin: "", token: "", pin: "" });
});

interface Step {
  action: string;
  path: string;
}

/**
 * The app routes in a memory router at `entries` (the last one shown), with a log of every
 * navigation (PUSH, REPLACE or POP, and the path) and a handle to go back.
 */
function renderHistory(entries: string[], options: { restoreRoute?: boolean } = {}) {
  const log: Step[] = [];
  const handle: { navigate: NavigateFunction | null } = { navigate: null };
  function Probe() {
    const action = useNavigationType();
    const location = useLocation();
    const navigate = useNavigate();
    useEffect(() => {
      handle.navigate = navigate;
    }, [navigate]);
    useEffect(() => {
      log.push({ action, path: `${location.pathname}${location.search}` });
    }, [action, location]);
    return null;
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
        <AppRoutes restoreRoute={options.restoreRoute ?? false} />
        <Probe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const back = () => {
    act(() => {
      void handle.navigate?.(-1);
    });
  };
  return { log, back, last: () => log[log.length - 1] };
}

const unauthorized = new Raw(
  () =>
    new Response(JSON.stringify({ error: { code: "unauthorized", message: "missing or wrong token" } }), {
      status: 401,
      headers: { "content-type": "application/json" },
    }),
);

/** Two datasets, each with one case of its own, so the page shows which one is open. */
const twoDatasets = {
  "/datasets": [
    { dataset: "synth", cases: 1 },
    { dataset: "re2-ob", cases: 1 },
  ],
  "/cases": (at: URL) => {
    const dataset = at.searchParams.get("dataset") ?? "";
    const caseId = dataset === "synth" ? "aaaaaaaaaaaa" : "bbbbbbbbbbbb";
    return {
      items: [{ case_id: caseId, dataset, system: "ob", sources: null, runs: [] }],
      total: 1,
      limit: 50,
      offset: 0,
    };
  },
  "/runs": [],
};

describe("history on a page: choices replace, sheets push", () => {
  it("changes the dataset in place, so Back leaves the case list", async () => {
    stubGateway(twoDatasets);
    const h = renderHistory(["/live", "/"]);
    expect(await screen.findByText("aaaaaaaaaaaa")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Dataset"), { target: { value: "re2-ob" } });
    expect(await screen.findByText("bbbbbbbbbbbb")).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/?dataset=re2-ob" });
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/live" });
  });

  it("filters the evidence and switches views in place", async () => {
    stubGateway();
    const h = renderHistory(["/", `/runs/${CONFIRMED}`]);
    const evidence = within(await screen.findByRole("region", { name: "Evidence" }));
    await evidence.findByText("235 atoms, showing 1–50");
    fireEvent.change(evidence.getByLabelText("Candidate"), { target: { value: "payment" } });
    expect(h.last()).toEqual({ action: "REPLACE", path: `/runs/${CONFIRMED}?ev_candidate=payment` });
    fireEvent.click(
      within(screen.getByRole("region", { name: "Propagation graph" })).getByRole("link", { name: "Table" }),
    );
    expect(h.last()?.action).toBe("REPLACE");
    fireEvent.click(
      within(screen.getByRole("region", { name: "Timeline" })).getByRole("link", { name: "Table" }),
    );
    expect(h.last()).toEqual({
      action: "REPLACE",
      path: `/runs/${CONFIRMED}?ev_candidate=payment&graph=table&timeline=table`,
    });
    h.back(); // one Back leaves the run, whatever was chosen on it
    expect(h.last()).toEqual({ action: "POP", path: "/" });
  });

  it("pushes a sheet, so Back closes it, and its Close button goes back the same way", async () => {
    stubGateway();
    const h = renderHistory(["/", `/runs/${CONFIRMED}`]);
    const table = within(await screen.findByRole("table", { name: "Ranked candidates" }));
    const [badge] = table.getAllByRole("button", { name: "T1 fail" });
    if (badge === undefined) throw new Error("no failed T1 badge");
    fireEvent.click(badge);
    const dialog = await screen.findByRole("dialog", { name: "Trial T1 of checkout" });
    await waitFor(() => {
      expect(h.last()?.action).toBe("PUSH");
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(h.last()).toEqual({ action: "POP", path: `/runs/${CONFIRMED}` });
    fireEvent.click(badge);
    await screen.findByRole("dialog", { name: "Trial T1 of checkout" });
    h.back(); // the phone's Back button
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/" });
  });

  it("pushes the card.md sheet of the phone apps, so Back closes it", async () => {
    // The Android app's webview, which cannot save a file: card.md is copied and shown in a sheet.
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (Linux; Android 15; wv)");
    Object.defineProperty(window.navigator, "clipboard", {
      value: { writeText: () => Promise.resolve() },
      configurable: true,
    });
    stubGateway({
      [`/runs/${CONFIRMED}/card.md`]: new Raw(
        () => new Response("# card", { headers: { "content-type": "text/markdown" } }),
      ),
    });
    const h = renderHistory(["/", `/runs/${CONFIRMED}`]);
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    fireEvent.click(card.getByRole("button", { name: "Copy card.md" }));
    await screen.findByRole("dialog", { name: "card.md" });
    // The probe logs the navigation in an effect, which can run just after the sheet is on screen.
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "PUSH", path: `/runs/${CONFIRMED}?card=md` });
    });
    h.back(); // the phone's Back button
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/" });
  });

  it("closes a sheet that a shared link opened in place", async () => {
    stubGateway();
    const h = renderHistory([`/runs/${CONFIRMED}?trial=T1&rank=2`]);
    const dialog = await screen.findByRole("dialog", { name: "Trial T1 of checkout" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(h.last()).toEqual({ action: "REPLACE", path: `/runs/${CONFIRMED}` });
  });

  it("jumps to a verdict field's definition without a history entry, also in the phone's hash router", async () => {
    // Before: under HashRouter the `#def-margin` link opened "No such page".
    stubGateway();
    window.location.hash = `#/runs/${CONFIRMED}`;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <HashRouter>
          <AppRoutes />
        </HashRouter>
      </QueryClientProvider>,
    );
    const b = within(await screen.findByRole("region", { name: "Verdict" }));
    const link = b.getByRole("link", { name: "0.752427184" });
    expect(link.getAttribute("href")).toBe("#def-margin");
    fireEvent.click(link);
    expect(window.location.hash).toBe(`#/runs/${CONFIRMED}`);
    expect(screen.queryByText("No such page.")).toBeNull();
    const definition = present(document.getElementById("def-margin"));
    expect(definition.classList.contains("is-target")).toBe(true);
    expect(document.activeElement).toBe(definition);
    window.location.hash = "";
  });

  it("skips to the content without a history entry, also in the phone's hash router", async () => {
    // Before: under HashRouter the skip link's "#main" opened "No such page".
    stubGateway();
    window.location.hash = "#/live";
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <HashRouter>
          <AppRoutes />
        </HashRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Live" })).toBeTruthy();
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip.getAttribute("href")).toBe("#main");
    fireEvent.click(skip);
    expect(window.location.hash).toBe("#/live");
    expect(screen.queryByText("No such page.")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("main"));
    window.location.hash = "";
  });

  it("leaves the report off the history when Back to the run goes back to the run", async () => {
    // Before: the link pushed the run again, so the phone's Back from the run reopened the report.
    stubGateway();
    const h = renderHistory(["/", `/runs/${CONFIRMED}`]);
    const group = within(await screen.findByRole("group", { name: "Export report" }));
    fireEvent.click(group.getByRole("link", { name: "Open the report to save as PDF" }));
    fireEvent.click(await screen.findByRole("link", { name: "← Back to the run" }));
    expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "POP", path: `/runs/${CONFIRMED}` });
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/" });
  });

  it("puts the run in the report's place when the report was opened directly", async () => {
    stubGateway();
    const h = renderHistory(["/", `/runs/${CONFIRMED}/report`]);
    fireEvent.click(await screen.findByRole("link", { name: "← Back to the run" }));
    expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: `/runs/${CONFIRMED}` });
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/" });
  });

  it("never touches the history for a theme change", async () => {
    stubGateway();
    const h = renderHistory(["/settings"]);
    await screen.findByRole("heading", { level: 2, name: "Settings" });
    const steps = h.log.length;
    fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
    fireEvent.click(screen.getByRole("radio", { name: "Light" }));
    expect(h.log).toHaveLength(steps);
  });
});

describe("history around the Connection screen", () => {
  it("drops the 401 notice once a test connects, and Save returns to the refused page in its place", async () => {
    let refuse = true;
    stubGateway({ "/datasets": () => (refuse ? unauthorized : [{ dataset: "synth", cases: 5 }]) });
    const h = renderHistory(["/live", "/"]);
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/connection?reason=unauthorized" });
    });
    expect(screen.getByRole("alert").textContent).toContain("needs an access token");
    expect(screen.getByRole("alert").textContent).not.toMatch(/python/);

    refuse = false; // the right token now
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "t0k" } });
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText(/^Connected: Veyltrace 1\.0\.0/)).toBeTruthy();
    // The stale notice goes, in place.
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/connection" });
    });
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/" });
    });
    h.back(); // no Connection screen, no 401 notice: the page before the refused one
    expect(h.last()).toEqual({ action: "POP", path: "/live" });
  });

  it("keeps the refused page when several requests are refused at once", async () => {
    // A link with ?dataset= starts the datasets, cases and runs requests together: three 401s.
    let refuse = true;
    const answer = (body: unknown) => () => (refuse ? unauthorized : body);
    stubGateway({
      "/datasets": answer([{ dataset: "synth", cases: 1 }]),
      "/cases": answer({
        items: [{ case_id: "aaaaaaaaaaaa", dataset: "synth", system: "ob", sources: null, runs: [] }],
        total: 1,
        limit: 50,
        offset: 0,
      }),
      "/runs": answer([]),
    });
    // The later refusals arrive after the Connection screen opened, as over a real network.
    let release: () => void = () => undefined;
    const later = new Promise<void>((resolve) => {
      release = resolve;
    });
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      const path = new URL(input instanceof Request ? input.url : input.toString()).pathname;
      return path === "/api/v1/datasets" ? gateway(input, init) : later.then(() => gateway(input, init));
    });
    const h = renderHistory(["/live", "/?dataset=synth"]);
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    release();
    await new Promise((resolve) => setTimeout(resolve, 50)); // the cases and runs refusals
    refuse = false;
    fireEvent.click(await screen.findByRole("button", { name: "Save and continue" }));
    expect(await screen.findByText("aaaaaaaaaaaa")).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/?dataset=synth" });
    });
  });

  it("leaves the page the person went to alone when a test connects after they left", async () => {
    // Before: the test's late "drop the notice" resolved against /connection and replaced the page
    // the person had gone to (Cases, or the page Back led to) with the Connection screen.
    stubGateway();
    const gateway = globalThis.fetch;
    let release: () => void = () => undefined;
    const answer = new Promise<void>((resolve) => {
      release = resolve;
    });
    let hold = false;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      const path = new URL(input instanceof Request ? input.url : input.toString()).pathname;
      return hold && path === "/api/v1/datasets"
        ? answer.then(() => gateway(input, init))
        : gateway(input, init);
    });
    const h = renderHistory(["/live", "/connection?reason=unauthorized"]);
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    hold = true; // the test's second request (/datasets) answers only after the person left
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Cases" }),
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "PUSH", path: "/" });
    });
    release();
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy(); // the held answers came
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(h.last()).toEqual({ action: "PUSH", path: "/" });
    expect(screen.queryByRole("heading", { level: 2, name: "Connection" })).toBeNull();
  });

  it("leaves the page Back led to alone when a test connects afterwards", async () => {
    stubGateway();
    const gateway = globalThis.fetch;
    let release: () => void = () => undefined;
    const answer = new Promise<void>((resolve) => {
      release = resolve;
    });
    let hold = false;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      const path = new URL(input instanceof Request ? input.url : input.toString()).pathname;
      return hold && path === "/api/v1/datasets"
        ? answer.then(() => gateway(input, init))
        : gateway(input, init);
    });
    const h = renderHistory(["/live", "/connection?reason=unauthorized"]);
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    hold = true;
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    h.back();
    expect(await screen.findByRole("heading", { level: 2, name: "Live" })).toBeTruthy();
    release();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(h.last()).toEqual({ action: "POP", path: "/live" });
    expect(screen.getByRole("heading", { level: 2, name: "Live" })).toBeTruthy();
  });

  it("replaces the Connection screen with the cases on Save", async () => {
    stubGateway();
    const h = renderHistory(["/live", "/connection"]);
    fireEvent.click(await screen.findByRole("button", { name: "Save and open cases" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: "/" });
    });
    h.back();
    expect(h.last()).toEqual({ action: "POP", path: "/live" });
  });
});

describe("the last page and dataset across restarts", () => {
  it("remembers the page on screen without its notices or open sheets", async () => {
    stubGateway();
    renderHistory([`/runs/${CONFIRMED}?trial=T1&rank=2&timeline=table`]);
    await screen.findByRole("dialog", { name: "Trial T1 of checkout" });
    expect(loadRoute(resolvedOrigin())).toBe(`/runs/${CONFIRMED}?timeline=table`);
  });

  it("reopens the last page when the app starts on its start page", async () => {
    stubGateway();
    saveRoute(resolvedOrigin(), `/runs/${CONFIRMED}`);
    const h = renderHistory(["/"], { restoreRoute: true });
    expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    await waitFor(() => {
      expect(h.last()).toEqual({ action: "REPLACE", path: `/runs/${CONFIRMED}` });
    });
  });

  it("does not reopen a page of another gateway, nor replace a page the app was opened on", async () => {
    stubGateway();
    saveRoute("http://192.0.2.30:8000", `/runs/${CONFIRMED}`);
    renderHistory(["/"], { restoreRoute: true });
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
    cleanup();
    saveRoute(resolvedOrigin(), `/runs/${CONFIRMED}`);
    renderHistory(["/live"], { restoreRoute: true });
    expect(await screen.findByRole("heading", { level: 2, name: "Live" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: `Run ${CONFIRMED}` })).toBeNull();
  });

  it("reopens the last page in the desktop and phone apps only, not in a browser", async () => {
    // Before: a browser opened on the bare address jumped to the page remembered there.
    stubGateway();
    saveRoute(resolvedOrigin(), `/runs/${CONFIRMED}`);
    try {
      render(<App />); // a browser tab on "/"
      expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
      expect(window.location.pathname).toBe("/");
      cleanup();
      saveRoute(resolvedOrigin(), `/runs/${CONFIRMED}`);
      Reflect.set(window, "isTauri", true); // what Tauri sets on every page of the apps' webviews
      render(<App />);
      expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("does not remember the Connection screen: the app reopens the page before it", async () => {
    stubGateway();
    renderHistory([`/runs/${CONFIRMED}`]);
    expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    // The header has no Connection link: the health panel's link leads there from any page.
    fireEvent.click(screen.getByRole("link", { name: "Open Connection" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect(loadRoute(resolvedOrigin())).toBe(`/runs/${CONFIRMED}`);
  });

  it("keeps only pages, and of them only what outlives the moment", () => {
    // Not Connection: reopened by itself it would show none of the notices that explain it.
    expect(routeToRemember("/connection", "?reason=unauthorized")).toBeNull();
    expect(routeToRemember("/connection", "")).toBeNull();
    expect(routeToRemember("/live", "?charts=table")).toBe("/live?charts=table");
    expect(routeToRemember(`/runs/${CONFIRMED}`, "?atom=Ed5c1d9ce83&ev_kind=spectrum")).toBe(
      `/runs/${CONFIRMED}?ev_kind=spectrum`,
    );
    expect(routeToRemember(`/runs/${CONFIRMED}`, "?card=md&graph=table")).toBe(
      `/runs/${CONFIRMED}?graph=table`,
    );
    expect(routeToRemember("/", "?dataset=synth&offset=50")).toBe("/?dataset=synth&offset=50");
    expect(routeToRemember("/no/such/page", "")).toBeNull();
  });

  it("opens the dataset chosen last time, when this gateway still has it", async () => {
    stubGateway(twoDatasets);
    renderHistory(["/"]);
    await screen.findByText("aaaaaaaaaaaa");
    fireEvent.change(screen.getByLabelText("Dataset"), { target: { value: "re2-ob" } });
    await screen.findByText("bbbbbbbbbbbb");
    cleanup(); // a restart
    renderHistory(["/"]);
    expect(await screen.findByText("bbbbbbbbbbbb")).toBeTruthy();
    expect(screen.getByLabelText<HTMLSelectElement>("Dataset").value).toBe("re2-ob");
    cleanup();
    window.localStorage.setItem("veyltrace.dataset", "gone"); // not on this gateway
    renderHistory(["/"]);
    expect(await screen.findByText("aaaaaaaaaaaa")).toBeTruthy();
  });
});
