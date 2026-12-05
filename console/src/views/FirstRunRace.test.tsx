// The first-run guide against the Connection redirects that race it (#685): on a phone's first
// start the "no gateway answers here" event of the first requests could land between the gate's
// navigation to /welcome and the guide's first render (seen on a Moto g35). A sibling rendered after
// the routes fires the event from its own effect, which runs after the gate's effect has asked for
// /welcome and before that navigation commits, so these tests drive the real window, not a mock.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { NO_GATEWAY_EVENT, PIN_MISMATCH_EVENT } from "../api";
import { stubGateway } from "../test/gateway";
import { clearGuideStarting } from "./Welcome";

/** Dispatches `event` on window from a passive effect, after every effect of the routes before it. */
function Fire({ event }: { event: string }) {
  useEffect(() => {
    window.dispatchEvent(new Event(event));
  }, [event]);
  return null;
}

function startAtHome(event?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/"]}>
        <AppRoutes />
        {event !== undefined && <Fire event={event} />}
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const connectionHeading = () => screen.findByRole("heading", { level: 2, name: "Connection" });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  clearGuideStarting(); // module state: one test's opening window never leaks into the next
});

describe("first-run guide and the Connection redirects", () => {
  it("a no-gateway event that lands while the guide opens leaves the guide on screen", async () => {
    window.localStorage.removeItem("veyltrace.onboarded");
    stubGateway();
    startAtHome(NO_GATEWAY_EVENT);
    expect(await screen.findByRole("heading", { level: 2, name: "Welcome to Veyltrace" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: "Connection" })).toBeNull();
  });

  it("after Skip setup, a no-gateway event on the case list opens Connection", async () => {
    window.localStorage.removeItem("veyltrace.onboarded");
    stubGateway();
    startAtHome();
    fireEvent.click(await screen.findByRole("button", { name: "Skip setup" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    act(() => {
      window.dispatchEvent(new Event(NO_GATEWAY_EVENT));
    });
    expect(await connectionHeading()).toBeTruthy();
  });

  it("a changed certificate while the guide opens still opens Connection, and later redirects still work", async () => {
    window.localStorage.removeItem("veyltrace.onboarded");
    stubGateway();
    startAtHome(PIN_MISMATCH_EVENT);
    expect(await connectionHeading()).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/certificate of .+ changed/);
    // The guide never showed; the opening window must have ended anyway (the stuck-flag case).
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Cases" }),
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    act(() => {
      window.dispatchEvent(new Event(NO_GATEWAY_EVENT));
    });
    expect(await connectionHeading()).toBeTruthy();
  });
});
