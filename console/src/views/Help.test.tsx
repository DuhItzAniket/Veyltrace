// Offline Help (#685, Phase 3, decision 4): every topic renders with its heading focused, related
// links lead to their topic, the search box filters the list as you type with matches marked, "no
// results" offers a near spelling, the arrow keys move between results, an unknown topic shows the
// topic list, the HelpLink helper has a plain accessible name, and nothing on the page calls fetch.
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { SHORTCUTS_EVENT, TOPICS } from "../help/topics";
import { present } from "../test/gateway";
import { Help, HelpLink } from "./Help";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** Shows the router's location, so a test can see where a link or key went. */
function Where() {
  const location = useLocation();
  return <div data-testid="where">{`${location.pathname}${location.search}`}</div>;
}

function renderHelp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/help" element={<Help />} />
        <Route path="/help/:topic" element={<Help />} />
        <Route path="*" element={<p>another page</p>} />
      </Routes>
      <Where />
    </MemoryRouter>,
  );
}

const where = () => screen.getByTestId("where").textContent;
const searchBox = () => screen.getByRole("searchbox", { name: "Search help" });
const type = (text: string) => {
  fireEvent.change(searchBox(), { target: { value: text } });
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

describe("help: topics", () => {
  it("lists every topic with its summary on the start page", () => {
    renderHelp("/help");
    expect(screen.getByRole("heading", { level: 2, name: "Help" })).toBeTruthy();
    for (const t of TOPICS) {
      expect(screen.getByRole("link", { name: t.title }).getAttribute("href")).toBe(`/help/${t.id}`);
      expect(screen.getByText(t.summary)).toBeTruthy();
    }
  });

  it("renders every topic with its heading focused, its sections and related topics", () => {
    for (const t of TOPICS) {
      renderHelp(`/help/${t.id}`);
      const heading = screen.getByRole("heading", { level: 2, name: t.title });
      expect(document.activeElement).toBe(heading);
      for (const s of t.sections)
        if (s.heading !== undefined)
          expect(screen.getByRole("heading", { level: 3, name: s.heading })).toBeTruthy();
      const related = within(screen.getByRole("navigation", { name: "Related topics" }));
      expect(related.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
        t.related.map((id) => `/help/${id}`),
      );
      const current = within(screen.getByRole("navigation", { name: "Help topics" })).getByRole("link", {
        name: t.title,
      });
      expect(current.getAttribute("aria-current")).toBe("page");
      cleanup();
    }
  });

  it("moves the focus to the new topic's heading when a related link is followed", () => {
    renderHelp("/help/verdict");
    const related = within(screen.getByRole("navigation", { name: "Related topics" }));
    fireEvent.click(related.getByRole("link", { name: "Evidence" }));
    expect(where()).toBe("/help/evidence");
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Evidence" }));
  });

  it("links a topic's full documentation on GitHub, outside the app", () => {
    renderHelp("/help/pairing");
    const docs = screen.getByRole("link", { name: /Full documentation on GitHub/ });
    expect(docs.getAttribute("href")).toBe(
      "https://github.com/DuhItzAniket/Veyltrace/blob/main/docs/guide/connect-devices.md",
    );
    expect(docs.getAttribute("target")).toBe("_blank");
    expect(docs.getAttribute("rel")).toBe("noreferrer");
  });

  it("shows a friendly page with every topic for an unknown topic", () => {
    renderHelp("/help/no-such-topic");
    const heading = screen.getByRole("heading", { level: 2, name: "No help topic here" });
    expect(document.activeElement).toBe(heading);
    expect(screen.getByText(/There is no help topic called “no-such-topic”/)).toBeTruthy();
    const main = present(heading.parentElement, "the not-found page");
    for (const t of TOPICS) expect(within(main).getByRole("link", { name: t.title })).toBeTruthy();
    expect(searchBox()).toBeTruthy();
  });

  it("links to the setup guide from Getting started", () => {
    renderHelp("/help/getting-started");
    expect(screen.getByRole("link", { name: "open the setup guide" }).getAttribute("href")).toBe("/welcome");
  });

  it("opens the keyboard shortcuts list through the shortcuts event", () => {
    const opened = vi.fn();
    window.addEventListener(SHORTCUTS_EVENT, opened);
    renderHelp("/help/shortcuts");
    fireEvent.click(screen.getByRole("button", { name: "Show the shortcuts list" }));
    expect(opened).toHaveBeenCalledTimes(1);
    window.removeEventListener(SHORTCUTS_EVENT, opened);
  });

  it("folds the topic list on a phone and opens it on request", () => {
    phoneScreen();
    renderHelp("/help/verdict");
    const fold = screen.getByText(`All help topics (${String(TOPICS.length)})`);
    const details = present(fold.closest("details"), "the folded list");
    expect(details.open).toBe(false);
    expect(screen.getByRole("heading", { level: 2, name: "What a verdict means" })).toBeTruthy();
  });
});

describe("help: search", () => {
  it("filters the topic list as you type, by keyword, with matches marked", () => {
    const { container } = renderHelp("/help");
    type("fingerprint");
    expect(where()).toBe("/help?q=fingerprint");
    const results = within(screen.getByRole("list", { name: "Search results" }));
    const links = results.getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toContain("/help/pairing?q=fingerprint");
    // The full list is gone while searching.
    expect(screen.queryByText(TOPICS[0]?.summary ?? "")).toBeNull();
    const marks = [...container.querySelectorAll("mark")].map((m) => m.textContent.toLowerCase());
    expect(marks.length).toBeGreaterThan(0);
    expect(new Set(marks)).toEqual(new Set(["fingerprint"]));
    expect(screen.getByRole("status").textContent).toMatch(/^\d+ topics? found$/);
  });

  it("finds a topic by body text and shows the snippet around the match", () => {
    renderHelp("/help");
    type("six-service");
    const results = within(screen.getByRole("list", { name: "Search results" }));
    const only = results.getByRole("link");
    expect(only.getAttribute("href")).toBe("/help/getting-started?q=six-service");
    expect(only.textContent).toContain("Getting started");
    expect(within(only).getByText("six-service").tagName).toBe("MARK");
  });

  it("says when nothing matches and offers a near spelling", () => {
    renderHelp("/help");
    type("certifcate");
    expect(screen.getByText("No help topic matches “certifcate”.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "certificate" }));
    expect((searchBox() as HTMLInputElement).value).toBe("certificate");
    expect(screen.getByRole("list", { name: "Search results" })).toBeTruthy();
  });

  it("says what to try when no word is near", () => {
    renderHelp("/help");
    type("zzqqxx");
    expect(screen.getByText("No help topic matches “zzqqxx”.")).toBeTruthy();
    expect(screen.getByText(/Try fewer or other words/)).toBeTruthy();
  });

  it("moves between results with the arrow keys and back to the box", () => {
    renderHelp("/help");
    type("phone");
    const links = within(screen.getByRole("list", { name: "Search results" })).getAllByRole("link");
    expect(links.length).toBeGreaterThan(2);
    const [first, second] = links;
    fireEvent.keyDown(searchBox(), { key: "ArrowDown" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(present(first), { key: "ArrowDown" });
    expect(document.activeElement).toBe(second);
    fireEvent.keyDown(present(second), { key: "End" });
    expect(document.activeElement).toBe(links.at(-1));
    fireEvent.keyDown(present(links.at(-1)), { key: "Home" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(present(first), { key: "ArrowUp" });
    expect(document.activeElement).toBe(searchBox());
    fireEvent.keyDown(present(first), { key: "Escape" });
    expect(document.activeElement).toBe(searchBox());
  });

  it("opens the first result with Enter and clears the box with Escape", () => {
    renderHelp("/help");
    type("hotkeys");
    fireEvent.keyDown(searchBox(), { key: "Enter" });
    expect(where()).toBe("/help/shortcuts?q=hotkeys");
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: "Keyboard shortcuts" }),
    );
    // The results stay beside the topic on a wide screen, the open one marked.
    const result = within(screen.getByRole("list", { name: "Search results" })).getByRole("link");
    expect(result.getAttribute("aria-current")).toBe("page");
    fireEvent.keyDown(searchBox(), { key: "Escape" });
    expect((searchBox() as HTMLInputElement).value).toBe("");
    expect(where()).toBe("/help/shortcuts");
  });

  it("marks the search words in the open topic's text", () => {
    const { container } = renderHelp("/help/pairing?q=firewall");
    const article = present(container.querySelector("article"), "the topic");
    expect([...article.querySelectorAll("mark")].map((m) => m.textContent.toLowerCase())).toContain(
      "firewall",
    );
  });

  it("drops the search from a result's link on a phone, where the list would push the topic down", () => {
    phoneScreen();
    renderHelp("/help");
    type("receipt");
    const first = within(screen.getByRole("list", { name: "Search results" })).getAllByRole("link")[0];
    expect(present(first).getAttribute("href")).toBe("/help/receipt");
  });
});

describe("help: offline", () => {
  it("never calls fetch, on any topic or search", async () => {
    const fetch = vi.fn(() => Promise.reject(new TypeError("Help must not fetch")));
    vi.stubGlobal("fetch", fetch);
    renderHelp("/help");
    type("verdict");
    for (const t of TOPICS) {
      cleanup();
      renderHelp(`/help/${t.id}?q=phone`);
    }
    renderHelp("/help/unknown");
    await act(() => Promise.resolve());
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("HelpLink", () => {
  it("is a ? link named after its topic", () => {
    render(
      <MemoryRouter>
        <HelpLink topic="verdict" />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: "Help: What a verdict means" });
    expect(link.getAttribute("href")).toBe("/help/verdict");
    expect(link.textContent).toBe("?");
  });
});
