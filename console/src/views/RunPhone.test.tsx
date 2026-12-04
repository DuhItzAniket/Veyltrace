// The run view on a phone and in the phone apps (docs/06 §5.2, v1.0.1): the sticky section bar, the
// evidence table collapsed to 10 rows with "Show more", the graph's zoom buttons and keys and its
// opening on the card path, and card.md where a file cannot be saved (v1.0 Android audit AND-02,
// AND-04 and AND-05).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { HashRouter, MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes, newQueryClient } from "../App";
import {
  CONFIRMED,
  Raw,
  confirmedGraph,
  confirmedStatus,
  present,
  renderAt,
  stubGateway,
  stubGatewayAway,
} from "../test/gateway";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window.navigator, "clipboard");
  Reflect.deleteProperty(window.navigator, "share");
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

const CARD_MD = "# CONFIRMED · payment · exception\n\nRoot cause: payment.\n";
const cardMd = {
  [`/runs/${CONFIRMED}/card.md`]: new Raw(
    () => new Response(CARD_MD, { headers: { "content-type": "text/markdown; charset=utf-8" } }),
  ),
};

/** A phone-sized screen: the styles' `max-width: 760px` query matches (jsdom has no matchMedia). */
function phoneScreen() {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 760px)",
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

/** The Android app's webview: its user agent carries "; wv)" and it has no download handler. */
function inAndroidApp() {
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(
    "Mozilla/5.0 (Linux; Android 15; moto g35 5G Build/V1UGS35H; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/141.0.0.0 Mobile Safari/537.36",
  );
}

function lend(target: object, name: string, value: unknown) {
  Object.defineProperty(target, name, { value, configurable: true });
}

describe("section bar", () => {
  it("links the parts of a finished run in page order", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const bar = within(await screen.findByRole("navigation", { name: "Run sections" }));
    const links = bar.getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      "Verdict",
      "Candidates",
      "Graph",
      "Timeline",
      "Card",
      "Evidence",
      "Receipt",
    ]);
    for (const link of links) {
      const id = (link.getAttribute("href") ?? "").slice(1);
      expect(document.getElementById(id)?.classList.contains("run-part")).toBe(true);
    }
  });

  it("jumps to a part without touching the URL, also in the phone's hash router, and focuses it", async () => {
    stubGateway();
    const scrolled: Element[] = [];
    vi.spyOn(Element.prototype, "scrollIntoView").mockImplementation(function (this: Element) {
      scrolled.push(this);
    });
    window.location.hash = `#/runs/${CONFIRMED}`;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <HashRouter>
          <AppRoutes />
        </HashRouter>
      </QueryClientProvider>,
    );
    const bar = within(await screen.findByRole("navigation", { name: "Run sections" }));
    const graph = await screen.findByRole("region", { name: "Propagation graph" });
    fireEvent.click(bar.getByRole("link", { name: "Graph" }));
    expect(window.location.hash).toBe(`#/runs/${CONFIRMED}`);
    expect(screen.queryByText("No such page.")).toBeNull();
    expect(scrolled).toEqual([document.getElementById("run-graph")]);
    expect(document.activeElement).toBe(graph);
    expect(bar.getByRole("link", { name: "Graph" }).getAttribute("aria-current")).toBe("location");
    window.location.hash = "";
  });

  it("keeps the part it jumps to marked while the jump scrolls, then follows the page again", async () => {
    // Before: the smooth scroll moved the mark through every part it passed. (jsdom lays nothing
    // out, so to its scroll spy the last part, Receipt, is the one on screen.)
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const bar = within(await screen.findByRole("navigation", { name: "Run sections" }));
    const link = (name: string) => bar.getByRole("link", { name });
    await waitFor(() => {
      expect(link("Receipt").getAttribute("aria-current")).toBe("location");
    });
    fireEvent.click(link("Graph"));
    for (let i = 0; i < 3; i++) {
      act(() => {
        window.dispatchEvent(new Event("scroll"));
      });
      await new Promise((resolve) => setTimeout(resolve, 40)); // one frame of the scroll each
    }
    expect(link("Graph").getAttribute("aria-current")).toBe("location");
    await new Promise((resolve) => setTimeout(resolve, 200)); // the scroll has stopped
    act(() => {
      window.dispatchEvent(new Event("scroll")); // the person scrolls on
    });
    await waitFor(() => {
      expect(link("Receipt").getAttribute("aria-current")).toBe("location");
    });
  });

  it("is not there while the run is still running", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}`]: { ...confirmedStatus, state: "running", step: 4, step_name: "causync" },
    });
    renderAt(`/runs/${CONFIRMED}`);
    await screen.findByRole("status");
    expect(screen.queryByRole("navigation", { name: "Run sections" })).toBeNull();
  });
});

describe("evidence on a phone", () => {
  const dataRows = (region: HTMLElement) =>
    within(within(region).getByRole("table")).getAllByRole("row").slice(1);

  it("shows 10 rows, and Show more adds 10 at a time with the focus on the first new row", async () => {
    phoneScreen();
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = await screen.findByRole("region", { name: "Evidence" });
    const evidence = within(region);
    expect(await evidence.findByText("235 atoms, showing 1–10")).toBeTruthy();
    expect(dataRows(region)).toHaveLength(10);
    expect(evidence.getByText("40 more on this page")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Show more" }));
    expect(await evidence.findByText("235 atoms, showing 1–20")).toBeTruthy();
    const rows = dataRows(region);
    expect(rows).toHaveLength(20);
    expect(document.activeElement).toBe(within(present(rows[10], "row 11")).getByRole("link"));
    // The pages of 50 stay; another filter starts again at 10 rows.
    fireEvent.change(evidence.getByLabelText("Candidate"), { target: { value: "payment" } });
    expect(await evidence.findByText("40 atoms, showing 1–10")).toBeTruthy();
  });

  it("moves on from the last row shown with Next page, so no atom is skipped", async () => {
    // v1.0.1 final review: 1–10 went straight to 51–60 (the gateway's page of 50).
    phoneScreen();
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = await screen.findByRole("region", { name: "Evidence" });
    const evidence = within(region);
    expect(await evidence.findByText("235 atoms, showing 1–10")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Next page" }));
    expect(await evidence.findByText("235 atoms, showing 11–20")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Show more" }));
    expect(await evidence.findByText("235 atoms, showing 11–30")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Next page" }));
    expect(await evidence.findByText("235 atoms, showing 31–40")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Previous page" }));
    expect(await evidence.findByText("235 atoms, showing 21–30")).toBeTruthy();
  });

  it("steps back by 10 rows with Previous page after Show more, so no atom is skipped going back", async () => {
    // v1.0.1 final review: at 31–40, Show more gave 31–50 and Previous went to 11–20 (by the 20 rows
    // shown), skipping 21–30.
    phoneScreen();
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = await screen.findByRole("region", { name: "Evidence" });
    const evidence = within(region);
    expect(await evidence.findByText("235 atoms, showing 1–10")).toBeTruthy();
    for (const shown of ["11–20", "21–30", "31–40"]) {
      fireEvent.click(evidence.getByRole("button", { name: "Next page" }));
      expect(await evidence.findByText(`235 atoms, showing ${shown}`)).toBeTruthy();
    }
    fireEvent.click(evidence.getByRole("button", { name: "Show more" }));
    expect(await evidence.findByText("235 atoms, showing 31–50")).toBeTruthy();
    fireEvent.click(evidence.getByRole("button", { name: "Previous page" }));
    expect(await evidence.findByText("235 atoms, showing 21–30")).toBeTruthy();
  });

  it("shows the whole page of 50 on a wider screen", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = await screen.findByRole("region", { name: "Evidence" });
    const evidence = within(region);
    expect(await evidence.findByText("235 atoms, showing 1–50")).toBeTruthy();
    expect(dataRows(region)).toHaveLength(50);
    expect(evidence.queryByRole("button", { name: "Show more" })).toBeNull();
  });
});

describe("graph zoom and pan", () => {
  it("zooms with the buttons and keys, fits again, and keeps the table view", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const graph = within(await screen.findByRole("region", { name: "Propagation graph" }));
    const canvas = await graph.findByTestId("graph-canvas");
    const zoomIn = graph.getByRole("button", { name: "Zoom in" });
    await waitFor(() => {
      expect(zoomIn.hasAttribute("disabled")).toBe(false);
    });
    fireEvent.click(zoomIn);
    expect(canvas.dataset.zoom).toBe("1.5");
    fireEvent.click(graph.getByRole("button", { name: "Zoom out" }));
    expect(canvas.dataset.zoom).toBe("1");
    // An application, so a screen reader passes it the arrow keys; "=" names zoom in, since "+"
    // joins keys in aria-keyshortcuts.
    const frame = graph.getByRole("application", { name: /^Dependency graph with 7 nodes/ });
    expect(frame.getAttribute("aria-roledescription")).toBe("graph");
    expect(frame.tabIndex).toBe(0);
    expect(frame.getAttribute("aria-keyshortcuts")).toBe("ArrowLeft ArrowRight ArrowUp ArrowDown = - 0");
    // A press on the drawing gives the frame the focus that Cytoscape takes away, so the keys work.
    fireEvent.mouseDown(canvas);
    expect(document.activeElement).toBe(frame);
    fireEvent.keyDown(frame, { key: "+" });
    expect(canvas.dataset.zoom).toBe("1.5");
    // An arrow key moves the graph and not the page.
    expect(fireEvent.keyDown(frame, { key: "ArrowRight" })).toBe(false);
    expect(canvas.dataset.pan).toBe("-60,0");
    expect(fireEvent.keyDown(frame, { key: "Tab" })).toBe(true);
    fireEvent.click(graph.getByRole("button", { name: "Fit" }));
    expect([canvas.dataset.zoom, canvas.dataset.pan]).toEqual(["1", "0,0"]);
    fireEvent.click(graph.getByRole("link", { name: "Table" }));
    expect(await graph.findByRole("table", { name: "Nodes" })).toBeTruthy();
    expect(graph.queryByRole("button", { name: "Zoom in" })).toBeNull();
  });

  it("opens a graph too large to read whole on the card path, and Fit shows all of it", async () => {
    // AND-04: a 46-node graph opened as a thin unreadable strip on a phone. The canvas stub opens
    // any graph of more than 20 nodes on its focus; GraphCanvas measures (focusView, graphView.ts).
    const extra = Array.from({ length: 40 }, (_, i) => `svc-${String(i).padStart(2, "0")}`);
    stubGateway({
      [`/runs/${CONFIRMED}/graph`]: {
        ...confirmedGraph,
        nodes: [
          ...confirmedGraph.nodes,
          ...extra.map((node) => ({ node, kind: "service", is_entry: false, provenance: ["traces"] })),
        ],
        edges: [
          ...confirmedGraph.edges,
          ...extra.map((dst) => ({
            src: "frontend",
            dst,
            provenance: ["traces"],
            calls_incident: 1,
            weight: 1,
            anomalous: false,
          })),
        ],
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const graph = within(await screen.findByRole("region", { name: "Propagation graph" }));
    expect(
      await graph.findByText("Opened on the card path at a size you can read. Fit shows all 47 nodes."),
    ).toBeTruthy();
    const fit = graph.getByRole("button", { name: "Fit" });
    await waitFor(() => {
      expect(fit.hasAttribute("disabled")).toBe(false);
    });
    fireEvent.click(fit);
    await waitFor(() => {
      expect(graph.queryByText(/^Opened on/)).toBeNull();
    });
  });

  it("opens a graph that reads well whole as it is, with no note", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const graph = within(await screen.findByRole("region", { name: "Propagation graph" }));
    await graph.findByTestId("graph-canvas");
    expect(graph.queryByText(/^Opened on/)).toBeNull();
  });
});

const STEP_MS = 50; // a priori: well under the client's first retry delay of 1 s
/** Under the first retry delay (App.tsx: 1 s), so an alert that waited for a retry fails the bound. */
const NO_RETRY_MS = 500;
/** Both retry delays of the app's query client, 1 s then 2 s, and a margin. */
const RETRY_DELAYS_MS = 4_000;

/**
 * Advance fake time in `STEP_MS` steps, each inside `act()` so React flushes its renders between
 * steps, until `done()` holds; fail after `limitMs` of fake time (as Pairing.test.tsx does). The
 * bound is fake time, so a slow runner only takes longer in real time.
 */
async function advanceUntil(done: () => boolean, what: string, limitMs: number): Promise<void> {
  for (let waited = 0; !done(); waited += STEP_MS) {
    if (waited >= limitMs) throw new Error(`still waiting after ${String(limitMs)} ms of fake time: ${what}`);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(STEP_MS);
    });
  }
}

describe("card.md", () => {
  it("downloads card.md in a browser and in the desktop app", async () => {
    stubGateway(cardMd);
    lend(URL, "createObjectURL", () => "blob:card");
    lend(URL, "revokeObjectURL", () => undefined);
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(`${this.download} ${this.href}`);
    });
    renderAt(`/runs/${CONFIRMED}`);
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    fireEvent.click(card.getByRole("button", { name: "Download card.md" }));
    await waitFor(() => {
      expect(saved).toEqual([`card-${CONFIRMED}.md blob:card`]);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says at once that card.md could not be fetched, without the retries of a page's queries", async () => {
    // Before: the tap's query took the app's two retries (1 s, then 2 s) before saying anything,
    // which in the phone apps could also outlast the tap's user activation that sharing needs.
    const { away } = stubGatewayAway(cardMd);
    const gateway = globalThis.fetch;
    let tries = 0;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      if (new URL(input instanceof Request ? input.url : input.toString()).pathname.endsWith("/card.md"))
        tries += 1;
      return gateway(input, init);
    });
    render(
      <QueryClientProvider client={newQueryClient()}>
        <MemoryRouter initialEntries={[`/runs/${CONFIRMED}`]}>
          <AppRoutes />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    away.down = true;
    // Time stands still from here on and moves only as the test advances it, so "at once" is
    // measured in fake time: a load on the test machine cannot make it late, and a retry (the
    // client's first one waits 1 s) cannot happen within the bound. A wall-clock bound flaked in CI.
    vi.useFakeTimers();
    try {
      fireEvent.click(card.getByRole("button", { name: "Download card.md" }));
      await advanceUntil(() => card.queryByRole("alert") !== null, "the card.md alert", NO_RETRY_MS);
      const alert = card.getByRole("alert");
      expect(alert.querySelector("p")?.textContent).toMatch(/^Could not download card\.md: can't reach/);
      // Well past both retry delays (1 s, then 2 s): still the one request.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_DELAYS_MS);
      });
      expect(tries).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("copies card.md in the Android app and shows the text in a sheet", async () => {
    inAndroidApp();
    stubGateway(cardMd);
    const writeText = vi.fn(() => Promise.resolve());
    lend(window.navigator, "clipboard", { writeText });
    renderAt(`/runs/${CONFIRMED}`);
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    expect(card.queryByRole("button", { name: "Download card.md" })).toBeNull();
    fireEvent.click(card.getByRole("button", { name: "Copy card.md" }));
    const sheet = within(await screen.findByRole("dialog", { name: "card.md" }));
    expect(writeText).toHaveBeenCalledWith(CARD_MD);
    expect(sheet.getByRole("status").textContent).toBe(
      "Copied to the clipboard. Paste it into a message, a ticket or a file.",
    );
    expect(sheet.getByText(/^This app cannot save files/)).toBeTruthy();
    expect(
      (await sheet.findByRole<HTMLTextAreaElement>("textbox", { name: `card-${CONFIRMED}.md` })).value,
    ).toBe(CARD_MD);
    fireEvent.click(sheet.getByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("says when the copy failed, and its Copy button tries again", async () => {
    inAndroidApp();
    stubGateway(cardMd);
    const writeText = vi
      .fn<(text: string) => Promise<void>>()
      .mockRejectedValueOnce(new DOMException("denied", "NotAllowedError"))
      .mockResolvedValue(undefined);
    lend(window.navigator, "clipboard", { writeText });
    renderAt(`/runs/${CONFIRMED}`);
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    fireEvent.click(card.getByRole("button", { name: "Copy card.md" }));
    const sheet = within(await screen.findByRole("dialog", { name: "card.md" }));
    expect(sheet.getByRole("status").textContent).toBe(
      "Could not copy it by itself. Tap Copy, or select the text and copy it.",
    );
    await sheet.findByRole("textbox");
    fireEvent.click(sheet.getByRole("button", { name: "Copy" }));
    await waitFor(() => {
      expect(sheet.getByRole("status").textContent).toMatch(/^Copied to the clipboard/);
    });
    expect(writeText).toHaveBeenCalledTimes(2);
  });

  it("opens the share sheet where the webview has one, and the text when it does not open", async () => {
    inAndroidApp();
    stubGateway(cardMd);
    const share = vi
      .fn<(data: ShareData) => Promise<void>>()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new DOMException("closed", "AbortError"))
      .mockRejectedValue(new DOMException("no gesture", "NotAllowedError"));
    lend(window.navigator, "share", share);
    renderAt(`/runs/${CONFIRMED}`);
    const card = within(await screen.findByRole("region", { name: "Incident card" }));
    const button = card.getByRole("button", { name: "Share card.md" });
    fireEvent.click(button);
    await waitFor(() => {
      expect(share).toHaveBeenCalledWith({ title: `card-${CONFIRMED}.md`, text: CARD_MD });
    });
    fireEvent.click(button); // the person closes the share sheet: nothing more happens
    await waitFor(() => {
      expect(share).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(button);
    const sheet = within(await screen.findByRole("dialog", { name: "card.md" }));
    expect(sheet.getByRole("status").textContent).toMatch(/^The share sheet did not open/);
    expect(sheet.getByRole("button", { name: "Copy" })).toBeTruthy();
    expect(sheet.getByRole("button", { name: "Share…" })).toBeTruthy();
  });
});
