// The run view on a phone and in the phone apps (docs/06 §5.2, v1.0.1): the sticky section bar, the
// evidence table collapsed to 10 rows with "Show more", the graph's zoom buttons and keys, and card.md
// where a file cannot be saved (v1.0 Android audit AND-02, AND-04 and AND-05).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { HashRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { CONFIRMED, Raw, confirmedStatus, present, renderAt, stubGateway } from "../test/gateway";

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
    const frame = graph.getByRole("img", { name: /^Dependency graph with 7 nodes/ });
    expect(frame.tabIndex).toBe(0);
    expect(frame.getAttribute("aria-keyshortcuts")).toContain("ArrowLeft");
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
});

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
