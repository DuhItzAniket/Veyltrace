// Search (docs/06 §5.2 "/search"; #685): the page over `GET /search`, its two result groups with
// the matches marked, keyboard movement through the results, the empty and error states, and the
// header's field.
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SearchResults } from "../../../contracts/generated/ts/api";
import { CONFIRMED, INCONCLUSIVE, Raw, present, renderAt, stubGateway } from "../test/gateway";
import { matchParts, queryTerms } from "./Search";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const RESULTS: SearchResults = {
  query: "pay",
  limit: 20,
  cases: [
    { case_id: "067c1ba0c360", dataset: "synth", system: "other", runs: 1, index: 0 },
    { case_id: "0ad66f75c9ac", dataset: "re2-ob", system: "ob", runs: 0, index: 120 },
  ],
  runs: [
    {
      run_id: CONFIRMED,
      dataset: "synth",
      case_id: "067c1ba0c360",
      ai_mode: "off",
      state: "done",
      status: "CONFIRMED",
      root_service: "payment",
      finished_at: "2026-12-05T03:10:42Z",
    },
    {
      run_id: INCONCLUSIVE,
      dataset: "synth",
      case_id: "0ad66f75c9ac",
      ai_mode: "record",
      state: "done",
      status: "INCONCLUSIVE",
      root_service: "paywall",
      finished_at: null,
    },
  ],
  cases_total: 2,
  runs_total: 45,
};

/** The gateway's search route answering `body` for any query, recording the queries asked. */
function searchRoute(body: SearchResults, asked: string[] = []) {
  return {
    "/search": (url: URL) => {
      asked.push(url.searchParams.get("q") ?? "");
      return { ...body, query: url.searchParams.get("q") ?? "" };
    },
  };
}

describe("matching words", () => {
  it("splits a query into case-folded words and marks every match", () => {
    expect(queryTerms("  Pay  CONFIRMED ")).toEqual(["pay", "confirmed"]);
    expect(matchParts("payment-pay", ["pay"])).toEqual([
      { text: "pay", hit: true },
      { text: "ment-", hit: false },
      { text: "pay", hit: true },
    ]);
    expect(matchParts("checkout", ["out", "check"])).toEqual([{ text: "checkout", hit: true }]);
    expect(matchParts("frontend", [])).toEqual([{ text: "frontend", hit: false }]);
    // Before: "İ" lowers to two characters, which shifted every mark after it by one.
    expect(matchParts("İstanbul-pay", ["pay"])).toEqual([
      { text: "İstanbul-", hit: false },
      { text: "pay", hit: true },
    ]);
    expect(matchParts("İstanbul", ["i"])).toEqual([
      { text: "İ", hit: true },
      { text: "stanbul", hit: false },
    ]);
  });
});

describe("search page", () => {
  it("shows cases and runs in two groups with the matches marked and the totals", async () => {
    const asked: string[] = [];
    stubGateway(searchRoute(RESULTS, asked));
    renderAt("/search?q=pay");
    const cases = within(await screen.findByRole("region", { name: "Cases (2)" }));
    const runs = within(screen.getByRole("region", { name: "Runs (45)" }));
    expect(asked).toEqual(["pay"]);
    expect(screen.getByRole("status").textContent).toBe("2 cases and 45 runs match “pay”.");
    // A case links to the page of the case list that holds it (50 cases a page).
    const links = cases.getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "/?dataset=synth",
      "/?dataset=re2-ob&offset=100",
    ]);
    const confirmed = runs.getByRole("link", { name: new RegExp(`^${CONFIRMED}`) });
    expect(confirmed.getAttribute("href")).toBe(`/runs/${CONFIRMED}`);
    expect(confirmed.textContent).toContain("CONFIRMED");
    expect(confirmed.textContent).toContain("root payment");
    expect(confirmed.textContent).toContain("finished 2026-12-05 03:10 UTC");
    expect([...confirmed.querySelectorAll("mark")].map((m) => m.textContent)).toEqual(["pay"]);
    // INCONCLUSIVE names its root as the leading candidate, not as the root cause.
    const inconclusive = runs.getByRole("link", { name: new RegExp(`^${INCONCLUSIVE}`) });
    expect(inconclusive.textContent).toContain("leading candidate paywall");
    expect(runs.getByText("Showing the first 2 of 45 runs. Add a word to narrow the search.")).toBeTruthy();
  });

  it("moves through the results with the arrow keys, Home and End, and back with Escape", async () => {
    stubGateway(searchRoute(RESULTS));
    renderAt("/search?q=pay");
    await screen.findByRole("region", { name: "Cases (2)" });
    const input = screen.getByRole("searchbox", { name: /Search cases and runs/ });
    const hits = screen.getAllByRole("link").filter((a) => a.classList.contains("search-hit"));
    expect(hits).toHaveLength(4);
    expect(document.activeElement).toBe(input); // the page opens with the focus in its field
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(document.activeElement).toBe(hits[0]);
    fireEvent.keyDown(present(hits[0]), { key: "ArrowDown" });
    fireEvent.keyDown(present(hits[1]), { key: "ArrowDown" }); // from the last case to the first run
    expect(document.activeElement).toBe(hits[2]);
    fireEvent.keyDown(present(hits[2]), { key: "End" });
    expect(document.activeElement).toBe(hits[3]);
    fireEvent.keyDown(present(hits[3]), { key: "Home" });
    expect(document.activeElement).toBe(hits[0]);
    fireEvent.keyDown(present(hits[0]), { key: "ArrowUp" });
    expect(document.activeElement).toBe(input);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(present(hits[0]), { key: "Escape" });
    expect(document.activeElement).toBe(input);
  });

  it("asks again as the person types, with the query in the address", async () => {
    const asked: string[] = [];
    stubGateway(searchRoute(RESULTS, asked));
    renderAt("/search");
    expect(screen.getByText("Type a word to search every case and run.")).toBeTruthy();
    const input = screen.getByRole("searchbox", { name: /Search cases and runs/ });
    fireEvent.change(input, { target: { value: "payment confirmed" } });
    await screen.findByRole("region", { name: "Runs (45)" });
    expect(asked).toEqual(["payment confirmed"]); // once, after the typing pause
    expect((input as HTMLInputElement).value).toBe("payment confirmed");
  });

  it("says plainly when nothing matches", async () => {
    stubGateway(searchRoute({ ...RESULTS, cases: [], runs: [], cases_total: 0, runs_total: 0 }));
    renderAt("/search?q=nothing");
    expect(await screen.findByText(/^Nothing matches “nothing”\./)).toBeTruthy();
    expect(screen.queryByRole("region", { name: /^Cases/ })).toBeNull();
  });

  it("names an empty group and keeps the other", async () => {
    stubGateway(searchRoute({ ...RESULTS, cases: [], cases_total: 0 }));
    renderAt("/search?q=pay");
    const cases = within(await screen.findByRole("region", { name: "Cases (0)" }));
    expect(cases.getByText("No cases match.")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Runs (45)" })).toBeTruthy();
  });

  it("says in plain words when the search failed", async () => {
    const failed = new Raw(
      () =>
        new Response(JSON.stringify({ error: { code: "internal_error", message: "disk on fire" } }), {
          status: 422,
          headers: { "content-type": "application/json" },
        }),
    );
    stubGateway({ "/search": failed });
    renderAt("/search?q=pay");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not search: disk on fire.");
  });
});

describe("header search", () => {
  it("opens the search page with the typed words, and is not shown there", async () => {
    const asked: string[] = [];
    stubGateway(searchRoute(RESULTS, asked));
    renderAt("/");
    const banner = within(screen.getByRole("banner"));
    const form = banner.getByRole("search", { name: "Cases and runs" });
    const input = within(form).getByRole("searchbox", { name: "Search cases and runs" });
    expect(input.getAttribute("aria-keyshortcuts")).toBe("/");
    // The phone's icon button goes to the same page.
    expect(banner.getByRole("link", { name: "Search" }).getAttribute("href")).toBe("/search");
    fireEvent.change(input, { target: { value: " pay " } });
    act(() => {
      fireEvent.submit(form);
    });
    await screen.findByRole("heading", { level: 2, name: "Search" });
    await waitFor(() => {
      expect(asked).toEqual(["pay"]);
    });
    expect(within(screen.getByRole("banner")).queryByRole("search")).toBeNull();
    expect(screen.getAllByRole("searchbox")).toHaveLength(1);
  });
});
