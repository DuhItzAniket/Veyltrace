// Keyboard shortcuts (#685, ADR decision 7): the list on "?" as a modal dialog (focus in, Tab kept
// inside, Escape closes and gives the focus back), "/" to search, "g" then a letter to a page,
// "j" and "k" through a run's parts, and nothing while typing or with a modifier held.
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CONFIRMED, renderAt, stubGateway } from "../test/gateway";
import { HEADER_SEARCH_COLLAPSED } from "./Search";
import { openShortcuts, typingIn } from "./Shortcuts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** A key press on whatever has the focus (the body when nothing does), as a person's would be. */
function press(key: string, init: KeyboardEventInit = {}) {
  const target = document.activeElement ?? document.body;
  fireEvent.keyDown(target, { key, bubbles: true, ...init });
}

function current(name: string): string | null {
  const nav = within(screen.getByRole("navigation", { name: "Main" }));
  return nav.getByRole("link", { name }).getAttribute("aria-current");
}

describe("the list of shortcuts", () => {
  it("opens on ?, keeps the focus inside, and Escape closes it and gives the focus back", async () => {
    stubGateway();
    renderAt("/");
    const opener = screen.getByRole("link", { name: "Live" });
    opener.focus();
    press("?", { shiftKey: true });
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.contains(document.activeElement)).toBe(true);
    const list = within(dialog);
    const rows = list.getAllByRole("row").map((r) => r.textContent);
    expect(rows).toContain("?Show this list");
    expect(rows).toContain("/Search cases and runs");
    expect(rows).toContain("g then cGo to Cases");
    expect(rows).toContain("g then sGo to Settings");
    expect(rows).toContain("EscClose a dialog or a panel");
    // Tab from the last control comes back to the first: the only control is Close.
    const close = list.getByRole("button", { name: "Close" });
    close.focus();
    press("Tab");
    expect(document.activeElement).toBe(close);
    // Other shortcuts do nothing while the dialog is open.
    press("g");
    press("l");
    expect(current("Live")).toBeNull();
    press("Escape");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });

  it("opens from openShortcuts(), for a link in Help", async () => {
    stubGateway();
    renderAt("/");
    act(() => {
      openShortcuts();
    });
    expect(await screen.findByRole("dialog", { name: "Keyboard shortcuts" })).toBeTruthy();
  });
});

describe("shortcuts", () => {
  it("goes to a page with g and its letter", async () => {
    stubGateway();
    renderAt("/");
    press("g");
    press("l");
    await waitFor(() => {
      expect(current("Live")).toBe("page");
    });
    press("g");
    press("s");
    await waitFor(() => {
      expect(current("Settings")).toBe("page");
    });
    press("g");
    press("c");
    await waitFor(() => {
      expect(current("Cases")).toBe("page");
    });
    press("l"); // without g first: nothing
    expect(current("Live")).toBeNull();
  });

  it("forgets a lone g after a pause", () => {
    vi.useFakeTimers();
    try {
      stubGateway();
      renderAt("/");
      press("g");
      act(() => {
        vi.advanceTimersByTime(2_000); // longer than the wait for the second key (1.5 s)
      });
      press("l");
      expect(current("Live")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("puts the focus in the header's search field on /", () => {
    stubGateway();
    renderAt("/");
    press("/");
    const field = within(screen.getByRole("banner")).getByRole("searchbox", {
      name: "Search cases and runs",
    });
    expect(document.activeElement).toBe(field);
  });

  it("opens the search page on / where the header shows only the search icon", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === HEADER_SEARCH_COLLAPSED,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    stubGateway();
    renderAt("/");
    press("/");
    await screen.findByRole("heading", { level: 2, name: "Search" });
    expect(document.activeElement).toBe(screen.getByRole("searchbox", { name: /Search cases and runs/ }));
  });

  it("does nothing while the person types in a field or holds Ctrl, Alt or ⌘", () => {
    stubGateway();
    renderAt("/");
    const field = within(screen.getByRole("banner")).getByRole("searchbox", {
      name: "Search cases and runs",
    });
    field.focus();
    press("?", { shiftKey: true });
    press("g");
    press("l");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(current("Live")).toBeNull();
    field.blur();
    press("?", { ctrlKey: true, shiftKey: true });
    press("?", { altKey: true, shiftKey: true });
    press("?", { metaKey: true, shiftKey: true });
    press("/", { ctrlKey: true });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).not.toBe(field);
  });

  it("knows a field when it sees one", () => {
    const input = document.createElement("input");
    const area = document.createElement("textarea");
    const select = document.createElement("select");
    const editable = document.createElement("div");
    editable.setAttribute("contenteditable", "true");
    const inside = document.createElement("span");
    editable.append(inside);
    const button = document.createElement("button");
    document.body.append(input, area, select, editable, button);
    try {
      expect([input, area, select, inside].map(typingIn)).toEqual([true, true, true, true]);
      expect(typingIn(button)).toBe(false);
      expect(typingIn(null)).toBe(false);
    } finally {
      for (const node of [input, area, select, editable, button]) node.remove();
    }
  });

  it("counts only inputs that take text as fields", () => {
    // Before: a focused radio, checkbox, button or slider swallowed every shortcut.
    const of = (type: string) => {
      const input = document.createElement("input");
      input.type = type;
      document.body.append(input);
      try {
        return typingIn(input);
      } finally {
        input.remove();
      }
    };
    for (const type of ["text", "search", "email", "url", "tel", "password", "number", "datetime-local"])
      expect(of(type), type).toBe(true);
    for (const type of ["radio", "checkbox", "button", "submit", "reset", "range", "color", "file"])
      expect(of(type), type).toBe(false);
  });

  it("steps through a finished run's parts with j and k", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const bar = within(await screen.findByRole("navigation", { name: "Run sections" }));
    const link = (name: string) => bar.getByRole("link", { name });
    // jsdom lays nothing out, so to the bar's scroll spy the last part, Receipt, is on screen.
    await waitFor(() => {
      expect(link("Receipt").getAttribute("aria-current")).toBe("location");
    });
    press("k");
    expect(link("Evidence").getAttribute("aria-current")).toBe("location");
    expect(document.activeElement?.closest("#run-evidence")).not.toBeNull();
    press("k");
    expect(link("Card").getAttribute("aria-current")).toBe("location");
    press("j");
    expect(link("Evidence").getAttribute("aria-current")).toBe("location");
  });
});
