// The gateway going away (docs/06 §5.1, §5.2): pages keep the last data they loaded, one plain-words
// banner with Retry says so (the browser's own words only under Details), the console asks again by
// itself and at once on 'online', focus and app resume, and everything loads again once it answers.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { newQueryClient, retryable } from "../App";
import { ApiError, GatewayUnreachable, api, isUnreachable } from "../api";
import casesSynth from "../fixtures/cases-synth.json";
import { CONFIRMED, Raw, present, renderAt, stubGateway, stubGatewayAway } from "../test/gateway";
import { dataTime } from "./Offline";
import { Failure } from "./ui";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** The banner's sentence, or null while it is closed. */
function bannerText(): string | null {
  return document.querySelector(".offline-text")?.textContent ?? null;
}

const LAST_DATA = /^Can't reach your Veyltrace server\. Showing the last data from .+\. Retrying…$/;

/** Refetch what is stale, as the app does when its window gets the focus back. */
function focusWindow() {
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
}

describe("offline banner", () => {
  it("keeps the last data on screen and says the server is away, then loads again on Retry", async () => {
    const { calls, away } = stubGatewayAway();
    renderAt("/");
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
    away.down = true;
    focusWindow(); // the case list refetches, and every request now fails
    await waitFor(() => {
      expect(bannerText()).toMatch(LAST_DATA);
    });
    // The list loaded before stays, with no error in its place.
    expect(screen.getByText("067c1ba0c360")).toBeTruthy();
    expect(screen.getByText("5 cases")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    // The header chip agrees: the banner asks /health through the chip's own query.
    expect(await screen.findByText("Gateway unreachable")).toBeTruthy();

    away.down = false;
    const before = calls.filter((c) => c.url.pathname === "/api/v1/cases").length;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(bannerText()).toBeNull();
    });
    // What failed while the server was away loads again, and the chip turns back.
    await waitFor(() => {
      expect(calls.filter((c) => c.url.pathname === "/api/v1/cases").length).toBeGreaterThan(before);
    });
    // The fixture gateway never checked its model, so the chip says it is checking, not unreachable.
    expect(await screen.findByText("Checking AI model…")).toBeTruthy();
  });

  it("has no old data to offer when nothing loaded yet, and says the page waits for the server", async () => {
    // Not an endless loading skeleton: nothing is loading while no server answers.
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/");
    await waitFor(() => {
      expect(bannerText()).toBe("Can't reach your Veyltrace server. Retrying…");
    });
    expect(
      screen.getByText("Waiting for your Veyltrace server: this part loads when it answers."),
    ).toBeTruthy();
    expect(screen.queryByText("Loading datasets…")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says so on a run page with no saved data, then loads it when the server answers", async () => {
    const { away } = stubGatewayAway();
    away.down = true;
    renderAt(`/runs/${CONFIRMED}`);
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    expect(
      screen.getAllByText("Waiting for your Veyltrace server: this part loads when it answers.").length,
    ).toBeGreaterThan(0);
    away.down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("region", { name: "Verdict" })).toBeTruthy();
    await waitFor(() => {
      expect(screen.queryByText(/^Waiting for your Veyltrace server/)).toBeNull();
    });
  });

  it("keeps Checking… up for a second on Retry, then says when it last tried", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/live");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    const checking = () => document.querySelector(".offline-checking")?.textContent ?? "";
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(checking()).toBe("Checking…");
    });
    // The refused request fails at once; the word stays long enough to read.
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(checking()).toBe("Checking…");
    await act(() => vi.advanceTimersByTimeAsync(700));
    expect(checking()).toMatch(/^Still can't reach it \(.+\)$/);
    vi.useRealTimers();
  });

  it("keeps the browser's words and any CORS hint out of the sentence, under Details", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/live");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    const banner = present(document.querySelector<HTMLElement>(".offline"));
    expect(bannerText()).not.toMatch(/fetch|CORS/i);
    const details = banner.querySelector("details");
    expect(details?.querySelector("summary")?.textContent).toBe("Details");
    expect(details?.textContent).toContain("Failed to fetch");
    expect(details?.textContent).toContain("CORS");
    expect(
      within(details as HTMLElement)
        .getByRole("link", { name: "Connection" })
        .getAttribute("href"),
    ).toBe("/connection");
    expect(banner.textContent).not.toMatch(/python/);
  });

  it("closes open Details, which hangs over the page on a phone, on a tap elsewhere or Escape", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/live");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    const details = present(document.querySelector<HTMLDetailsElement>(".offline details"));
    details.open = true;
    fireEvent.click(within(details).getByText(/^If Veyltrace runs on this computer/)); // inside: stays
    expect(details.open).toBe(true);
    fireEvent.click(document.body);
    expect(details.open).toBe(false);
    details.open = true;
    fireEvent.keyDown(document, { key: "Escape" });
    expect(details.open).toBe(false);
    expect(document.activeElement).toBe(details.querySelector("summary"));
  });

  it("names CORS only when no answer came: a proxy's 502 is an answer", async () => {
    // Before: the note that a browser reports a blocked cross-origin request "with this same error"
    // also stood under a proxy's HTTP 502, which is no such error.
    vi.stubGlobal("fetch", () =>
      Promise.resolve(
        new Response("Bad Gateway", { status: 502, headers: { "content-type": "text/plain" } }),
      ),
    );
    renderAt("/live");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    const details = present(document.querySelector<HTMLElement>(".offline details"));
    expect(details.textContent).toContain("HTTP 502, error code http_error.");
    expect(details.textContent).not.toContain("CORS");
    expect(within(details).getByRole("link", { name: "Connection" })).toBeTruthy();
  });

  it("asks again at once when the device is back online", async () => {
    const { away } = stubGatewayAway();
    away.down = true;
    renderAt("/");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    away.down = false;
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => {
      expect(bannerText()).toBeNull();
    });
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
  });

  it("asks again at once when the app comes back to the foreground", async () => {
    const { away } = stubGatewayAway();
    away.down = true;
    renderAt("/");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    away.down = false;
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => {
      expect(bannerText()).toBeNull();
    });
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
  });

  it("asks again by itself after a short wait", async () => {
    const { away } = stubGatewayAway();
    away.down = true;
    renderAt("/");
    await waitFor(() => {
      expect(bannerText()).not.toBeNull();
    });
    away.down = false;
    // No event at all: the first new try comes 2 s after the failure.
    expect(await screen.findByText("067c1ba0c360", {}, { timeout: 5000 })).toBeTruthy();
    expect(bannerText()).toBeNull();
  }, 10_000);

  it("keeps a finished run on screen while the server is away", async () => {
    const { away } = stubGatewayAway();
    renderAt(`/runs/${CONFIRMED}`);
    expect(await screen.findByRole("region", { name: "Verdict" })).toBeTruthy();
    away.down = true;
    focusWindow();
    await waitFor(() => {
      expect(bannerText()).toMatch(LAST_DATA);
    });
    expect(screen.getByRole("region", { name: "Verdict" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says in plain words that a run could not start while the server is away", async () => {
    const { away } = stubGatewayAway();
    renderAt("/");
    const row = (await screen.findByText("067c1ba0c360")).closest("tr") as HTMLElement;
    away.down = true;
    fireEvent.click(within(row).getByRole("button", { name: "Run 067c1ba0c360" }));
    const alert = await within(row).findByRole("alert");
    expect(alert.querySelector("p")?.textContent).toBe(
      "Could not start the run: can't reach your Veyltrace server. Check that it is running, then try again.",
    );
    await waitFor(() => {
      expect(bannerText()).toMatch(LAST_DATA);
    });
  });

  it("says when a refresh was refused, over the data it keeps, without the offline banner", async () => {
    // Before: a gateway error on a refetch left the old data on screen with no sign at all.
    let fail = false;
    const refused = new Raw(
      () =>
        new Response(JSON.stringify({ error: { code: "internal", message: "the gateway failed." } }), {
          status: 500,
          headers: { "content-type": "application/json" },
        }),
    );
    stubGateway({ "/cases": () => (fail ? refused : casesSynth) });
    renderAt("/");
    expect(await screen.findByText("067c1ba0c360")).toBeTruthy();
    expect(screen.queryByText(/^Could not refresh/)).toBeNull();
    fail = true;
    focusWindow(); // the case list refetches, and the gateway answers 500
    const line = await screen.findByText(
      "Could not refresh: the gateway failed. This is the last data that loaded.",
    );
    expect(line.closest("[role=status]")?.querySelector("details")?.textContent).toContain(
      "HTTP 500, error code internal.",
    );
    expect(screen.getByText("067c1ba0c360")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(bannerText()).toBeNull();
    fail = false;
    focusWindow();
    await waitFor(() => {
      expect(screen.queryByText(/^Could not refresh/)).toBeNull();
    });
  });

  it("does not open for an answer that is an error: that is the gateway's own reply", async () => {
    stubGateway();
    renderAt("/?dataset=nope"); // 404 from the gateway
    expect((await screen.findByRole("alert")).textContent).toContain("not_found");
    expect(bannerText()).toBeNull();
  });
});

describe("errors in plain words", () => {
  it("tells no answer apart from the gateway's own errors", async () => {
    expect(isUnreachable(new GatewayUnreachable("http://x", "Failed to fetch"))).toBe(true);
    // A proxy in front of a gateway that is away answers 502-504 without the gateway's error body.
    expect(isUnreachable(new ApiError(502, "http_error", "HTTP 502"))).toBe(true);
    expect(isUnreachable(new ApiError(503, "live_disabled", "the live receiver is off"))).toBe(false);
    expect(isUnreachable(new ApiError(404, "run_not_found", "no run"))).toBe(false);
    expect(isUnreachable(new TypeError("x is undefined"))).toBe(false);
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    await expect(api.health()).rejects.toBeInstanceOf(GatewayUnreachable);
    const abort = new DOMException("The operation was aborted.", "AbortError");
    vi.stubGlobal("fetch", () => Promise.reject(abort));
    await expect(api.health()).rejects.toBe(abort);
  });

  it("refetches stale data when the device is back online, though requests always go out", () => {
    // networkMode "always" turns refetchOnReconnect off unless it is set (06 §5.1).
    const options = newQueryClient().defaultQueryOptions({ queryKey: ["x"] });
    expect(options.networkMode).toBe("always");
    expect(options.refetchOnReconnect).toBe(true);
  });

  it("retries no answer and 5xx, never a 4xx", () => {
    expect(retryable(new GatewayUnreachable("http://x", "Failed to fetch"))).toBe(true);
    expect(retryable(new ApiError(500, "http_error", "HTTP 500"))).toBe(true);
    expect(retryable(new ApiError(404, "run_not_found", "no run"))).toBe(false);
    expect(retryable(new ApiError(401, "unauthorized", "missing or wrong token"))).toBe(false);
  });

  it("puts the error code and the browser's words under Details", () => {
    render(<Failure error={new ApiError(404, "run_not_found", "no run 0123456789abcdef.")} />);
    const alert = screen.getByRole("alert");
    expect(alert.querySelector("p")?.textContent).toBe("Could not load this: no run 0123456789abcdef.");
    expect(alert.querySelector("details")?.textContent).toBe("DetailsHTTP 404, error code run_not_found.");
    cleanup();
    render(
      <Failure
        error={new GatewayUnreachable("http://192.0.2.1:8000", "Failed to fetch")}
        action="load the run"
      />,
    );
    const unreachable = screen.getByRole("alert");
    expect(unreachable.querySelector("p")?.textContent).toBe(
      "Could not load the run: can't reach your Veyltrace server. Check that it is running, then try again.",
    );
    expect(unreachable.querySelector("details")?.textContent).toContain(
      "No answer from http://192.0.2.1:8000 (Failed to fetch).",
    );
  });

  it("dates the last data with a clock time, and the day when it is not today", () => {
    const noon = new Date(2026, 11, 4, 12, 5).getTime();
    const time = new Date(noon).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    expect(dataTime(noon, noon + 60_000)).toBe(time);
    const day = new Date(noon).toLocaleDateString(undefined, { day: "numeric", month: "short" });
    expect(dataTime(noon, noon + 86_400_000)).toBe(`${day}, ${time}`);
  });
});
