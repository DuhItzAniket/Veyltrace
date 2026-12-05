import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App, connectionRedirectAllowed } from "./App";
import { NO_GATEWAY_EVENT, resolvedOrigin, setConnection } from "./api";
import { loadConnection, normaliseOrigin, parsePairing } from "./connection";
import { CONFIRMED, Raw, present, renderAt, stubGateway } from "./test/gateway";
import { applyTheme, loadTheme } from "./theme";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  setConnection({ origin: "", token: "", pin: "" });
  applyTheme("system", false);
});

const unauthorized = new Raw(
  () =>
    new Response(JSON.stringify({ error: { code: "unauthorized", message: "missing or wrong token" } }), {
      status: 401,
      headers: { "content-type": "application/json" },
    }),
);

describe("app shell", () => {
  it("renders the brand heading, the main navigation and the main landmark", () => {
    stubGateway();
    render(<App />);
    expect(screen.getByRole("heading", { level: 1, name: "Veyltrace console" })).toBeTruthy();
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getAllByRole("link").map((a) => a.textContent)).toEqual([
      "Cases",
      "Live",
      "Devices",
      "Help",
      "Settings",
    ]);
    expect(screen.getByRole("main")).toBeTruthy();
    // The theme is chosen in Settings > Appearance, not in the header (AND-12).
    expect(screen.queryByRole("group", { name: "Theme" })).toBeNull();
  });

  it("names the product alone in the desktop app's header (W-13)", () => {
    stubGateway();
    Reflect.set(window, "isTauri", true);
    try {
      render(<App />);
      expect(screen.getByRole("heading", { level: 1, name: "Veyltrace" })).toBeTruthy();
    } finally {
      Reflect.deleteProperty(window, "isTauri");
    }
  });

  it("sets the document title per page (W-20)", async () => {
    stubGateway();
    renderAt("/help");
    expect(await screen.findByRole("heading", { level: 2, name: "Help" })).toBeTruthy();
    expect(document.title).toBe("Help · Veyltrace");
  });

  it("marks the current page in the navigation", async () => {
    stubGateway();
    renderAt("/devices");
    expect(await screen.findByRole("heading", { level: 2, name: "Devices" })).toBeTruthy();
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getByRole("link", { name: "Devices" }).getAttribute("aria-current")).toBe("page");
    expect(nav.getByRole("link", { name: "Cases" }).getAttribute("aria-current")).toBeNull();
  });

  it("puts a Help link beside a page heading, outside the heading's name", async () => {
    stubGateway();
    renderAt("/devices");
    expect(await screen.findByRole("heading", { level: 2, name: "Devices" })).toBeTruthy();
    const help = screen.getAllByRole("link", { name: /^Help: / }).map((a) => a.getAttribute("href"));
    expect(help).toEqual(["/help/devices", "/help/pairing"]);
  });

  it("keeps Settings current on the Connection screen, which Settings links to", async () => {
    stubGateway();
    renderAt("/connection");
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getByRole("link", { name: "Settings" }).getAttribute("aria-current")).toBe("page");
    expect(nav.getByRole("link", { name: "Cases" }).getAttribute("aria-current")).toBeNull();
  });

  it("keeps Cases current on a run page", () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getByRole("link", { name: "Cases" }).getAttribute("aria-current")).toBe("page");
  });

  it("shows gateway health with its version, commit, AI default and live state", async () => {
    stubGateway();
    renderAt("/");
    // The fixture gateway never checked its model (`reachable` null): the chip waits for that check.
    expect(await screen.findByText("Checking AI model…")).toBeTruthy();
    const panel = within(present(screen.getByRole("heading", { name: "Gateway health" }).parentElement));
    const item = (title: string) => panel.getByRole("heading", { name: title }).closest("li")?.textContent;
    expect(item("Gateway")).toContain(
      `Connected to ${resolvedOrigin()}: Veyltrace 1.0.0, build b3a368559dc2.`,
    );
    expect(item("AI model")).toContain(
      "The gateway is checking whether ollama qwen3.5:9b answers. New runs use AI off by default, so they do not need it.",
    );
    expect(item("Live telemetry")).toContain("This gateway does not receive OpenTelemetry data.");
    expect(panel.getByRole("link", { name: "Live" }).getAttribute("href")).toBe("/live");
  });

  it("says when the gateway is unreachable", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt("/live");
    expect(await screen.findByText("Gateway unreachable")).toBeTruthy();
  });
});

describe("theme", () => {
  it("defaults to the system theme and saves an explicit choice on <html>", async () => {
    stubGateway();
    renderAt("/settings");
    expect(await screen.findByRole("heading", { level: 2, name: "Settings" })).toBeTruthy();
    expect(loadTheme()).toBe("system");
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "System" }).checked).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("veyltrace.theme")).toBe("dark");
    fireEvent.click(screen.getByRole("radio", { name: "System" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(window.localStorage.getItem("veyltrace.theme")).toBeNull();
  });
});

describe("connection", () => {
  it("normalises a typed gateway URL to its origin and refuses other schemes", () => {
    expect(normaliseOrigin("")).toBe("");
    expect(normaliseOrigin(" https://my-pc.example.ts.net:8443/console/ ")).toBe(
      "https://my-pc.example.ts.net:8443",
    );
    expect(normaliseOrigin("ftp://x")).toBeNull();
    expect(normaliseOrigin("my-pc:8000")).toBeNull();
  });

  it("sends the saved token as a bearer header to the saved origin, never in the URL", async () => {
    const calls = stubGateway();
    renderAt("/connection");
    fireEvent.change(await screen.findByLabelText("Gateway URL"), {
      target: { value: "https://192.0.2.10:8443/" },
    });
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "s3cret-token" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and open cases" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: "https://192.0.2.10:8443", token: "s3cret-token", pin: "" });
    const later = calls.filter((c) => c.url.pathname === "/api/v1/datasets").at(-1);
    expect(later?.url.origin).toBe("https://192.0.2.10:8443");
    expect(later?.headers.get("authorization")).toBe("Bearer s3cret-token");
    expect(calls.every((c) => !c.url.search.includes("s3cret"))).toBe(true);
  });

  it("tests a connection: reachable and the token accepted", async () => {
    stubGateway();
    renderAt("/connection");
    fireEvent.click(await screen.findByRole("button", { name: "Test connection" }));
    expect((await screen.findByText(/^Connected: Veyltrace 1\.0\.0/)).textContent).toBe(
      "Connected: Veyltrace 1.0.0, build b3a368559dc2. ",
    );
  });

  it("tests a connection whose token the gateway refuses, without leaving the screen", async () => {
    stubGateway({ "/datasets": unauthorized });
    renderAt("/connection");
    fireEvent.change(await screen.findByLabelText("Access token"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(
      await screen.findByText(
        "Reached the gateway, but it refused this token. Check the token, or pair again.",
      ),
    ).toBeTruthy();
  });

  it("opens the Connection screen when the gateway answers 401", async () => {
    stubGateway({ "/datasets": unauthorized });
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect((await screen.findByRole("alert")).textContent).toContain("401");
  });

  it("opens the Connection screen when no gateway answers at the page's origin", async () => {
    // The phone app's first start: its own origin serves only the bundled console, so every API
    // path comes back as index.html with status 200.
    const page = new Raw(
      () => new Response("<!doctype html><div id=root></div>", { headers: { "content-type": "text/html" } }),
    );
    stubGateway({ "/datasets": page, "/health": page });
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    const notices = await screen.findAllByRole("status");
    expect(notices.some((n) => n.textContent.includes("No Veyltrace gateway answers here yet"))).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("reports a tested address that serves no API inline, without leaving for the first-start notice", async () => {
    // Only the candidate's origin serves an HTML page; the connection in use is a real gateway.
    stubGateway();
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : input.toString());
      if (url.origin !== "http://192.0.2.20:8000") return gateway(input, init);
      return Promise.resolve(
        new Response("<!doctype html><p>router</p>", { headers: { "content-type": "text/html" } }),
      );
    });
    const noGateway = vi.fn();
    window.addEventListener(NO_GATEWAY_EVENT, noGateway);
    try {
      renderAt("/connection");
      fireEvent.change(await screen.findByLabelText("Gateway URL"), {
        target: { value: "http://192.0.2.20:8000" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
      const result = await screen.findByText(
        "Something answers at http://192.0.2.20:8000, but it is not a Veyltrace server. Check the address and the port.",
      );
      // The code stays available to a developer, under Details.
      expect(result.parentElement?.querySelector("details")?.textContent).toContain("not_a_gateway");
      expect(noGateway).not.toHaveBeenCalled();
      expect(screen.queryByText(/No Veyltrace gateway answers here yet/)).toBeNull();
    } finally {
      window.removeEventListener(NO_GATEWAY_EVENT, noGateway);
    }
  });

  it("names CORS under a failed test only when no answer came at all", async () => {
    stubGateway();
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : input.toString());
      if (url.origin === "http://192.0.2.21:8000")
        return Promise.resolve(
          new Response("Bad Gateway", { status: 502, headers: { "content-type": "text/plain" } }),
        );
      if (url.origin === "http://192.0.2.22:8000") return Promise.reject(new TypeError("Failed to fetch"));
      return gateway(input, init);
    });
    renderAt("/connection");
    const test = async (origin: string) => {
      fireEvent.change(await screen.findByLabelText("Gateway URL"), { target: { value: origin } });
      fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
      const text = await screen.findByText((content) => content.startsWith(`Can't reach ${origin}.`));
      return present(text.parentElement?.querySelector("details")).textContent;
    };
    // A proxy's 502 is an answer: its status, and no word about CORS.
    const proxy = await test("http://192.0.2.21:8000");
    expect(proxy).toContain("HTTP 502, error code http_error.");
    expect(proxy).not.toContain("CORS");
    expect(await test("http://192.0.2.22:8000")).toContain("CORS");
  });

  it("reads the pairing QR text and refuses anything else", () => {
    const text = '{"token":"t0k","url":"http://192.168.1.5:8107/","veyltrace_pair":1}';
    expect(parsePairing(text)).toEqual({ version: 1, origin: "http://192.168.1.5:8107", token: "t0k" });
    // A v2 payload carries a code, never a token.
    expect(parsePairing('{"token":"t","url":"https://x","veyltrace_pair":2}')).toBeNull();
    expect(parsePairing('{"token":"t","url":"ftp://x","veyltrace_pair":1}')).toBeNull();
    expect(parsePairing("not json")).toBeNull();
  });

  it("fills the URL and token from pasted pairing text", async () => {
    stubGateway();
    renderAt("/connection");
    fireEvent.change(await screen.findByLabelText("Pairing text"), {
      target: { value: '{"token":"t0k","url":"https://box.example.ts.net","veyltrace_pair":1}' },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    expect(screen.getByLabelText<HTMLInputElement>("Gateway URL").value).toBe("https://box.example.ts.net");
    expect(screen.getByLabelText<HTMLInputElement>("Access token").value).toBe("t0k");
  });

  it("disables saving an origin that is not an http(s) URL", async () => {
    stubGateway();
    renderAt("/connection");
    fireEvent.change(await screen.findByLabelText("Gateway URL"), { target: { value: "my-pc:8000" } });
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save and open cases" }).disabled).toBe(
      true,
    );
    expect(screen.getByText(/Enter an http:\/\/ or https:\/\/ URL/)).toBeTruthy();
  });

  it("keeps the run view working through the default same-origin connection", async () => {
    const calls = stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    expect(await screen.findByRole("region", { name: "Verdict" })).toBeTruthy();
    expect(calls.every((c) => c.headers.get("authorization") === null)).toBe(true);
  });
});

describe("when a refused request opens the Connection screen", () => {
  it("never over the first-run guide or while it opens, except for a changed certificate", () => {
    // On a Moto g35 the phone app's first start showed Connection instead of the guide: its
    // "no gateway" event landed while the guide was still opening (#685, release APK, 5 Dec 2026).
    expect(connectionRedirectAllowed("/", "no-gateway", true)).toBe(false);
    expect(connectionRedirectAllowed("/", "unauthorized", true)).toBe(false);
    expect(connectionRedirectAllowed("/", "no-gateway", false)).toBe(true);
    expect(connectionRedirectAllowed("/welcome?step=2", "no-gateway", false)).toBe(false);
    expect(connectionRedirectAllowed("/", "pin-mismatch", true)).toBe(true);
    expect(connectionRedirectAllowed("/welcome", "pin-mismatch", false)).toBe(true);
    expect(connectionRedirectAllowed("/connection?reason=no-gateway", "pin-mismatch", false)).toBe(false);
    expect(connectionRedirectAllowed("/runs/abc", "unauthorized", false)).toBe(true);
  });
});
