// The API client (docs/06 §3.2): the page's own origin in the phone app, the CSRF header on every
// request, and the phone app's pinning link (ADR 20261204-ak-connections-and-security): with a link,
// every gateway request goes to 127.0.0.1:<port> with the key, the target and the pin; without one,
// none of these leave the page.
import { afterEach, describe, expect, it, vi } from "vitest";

import { retryable } from "./App";
import {
  ApiError,
  GatewayUnreachable,
  LinkError,
  PIN_MISMATCH_EVENT,
  api,
  isPinMismatch,
  isUnreachable,
  linkPeer,
  pageHasNoGateway,
  setConnection,
  streamRunEvents,
  switchConnection,
} from "./api";
import { loadConnection } from "./connection";
import { CONFIRMED, Raw, sse, stubGateway } from "./test/gateway";

const PIN = "ab12cd34ef560718293a4b5c6d7e8f90ab12cd34ef560718293a4b5c6d7e8f90";
const LAN = "https://192.168.1.4:8443";

function setLink(): void {
  Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
}

function linkFailure(code: string): Raw {
  return new Raw(
    () =>
      new Response(JSON.stringify({ error: { code, message: `link: ${code}` } }), {
        status: 502,
        headers: { "content-type": "application/json", "x-veyltrace-link-error": "1" },
      }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  setConnection({ origin: "", token: "", pin: "" });
});

describe("gateway origin", () => {
  it("treats the phone app's webview origin as 'no gateway set', and any other page as one", () => {
    // Final review of #679: the phone app said "Same origin as this page" for a page that holds
    // only the bundled console.
    expect(pageHasNoGateway({ protocol: "tauri:", hostname: "localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "http:", hostname: "tauri.localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "https:", hostname: "tauri.localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "http:", hostname: "127.0.0.1" })).toBe(false);
  });
});

describe("requests", () => {
  it("send X-Veyltrace-Client on every request, GET, POST and event stream", async () => {
    const calls = stubGateway({ [`/runs/${CONFIRMED}/events`]: sse({ event: "state", data: {} }) });
    await api.health();
    await api.startReplay(CONFIRMED);
    await streamRunEvents(CONFIRMED, () => undefined, new AbortController().signal);
    expect(calls.map((c) => c.method)).toEqual(["GET", "POST", "GET"]);
    expect(calls.every((c) => c.headers.get("x-veyltrace-client") === "console")).toBe(true);
  });

  it("go through the phone app's link with its key, the target and the pin", async () => {
    setLink();
    setConnection({ origin: LAN, token: "dev-token", pin: PIN });
    const calls = stubGateway({ [`/runs/${CONFIRMED}/events`]: sse({ event: "state", data: {} }) });
    await api.datasets();
    await streamRunEvents(CONFIRMED, () => undefined, new AbortController().signal);
    expect(calls).toHaveLength(2);
    for (const call of calls) {
      expect(call.url.origin).toBe("http://127.0.0.1:47123");
      expect(call.url.pathname.startsWith("/api/v1/")).toBe(true);
      expect(call.headers.get("x-veyltrace-link")).toBe("link-key");
      expect(call.headers.get("x-veyltrace-target")).toBe(LAN);
      expect(call.headers.get("x-veyltrace-pin")).toBe(PIN);
      expect(call.headers.get("authorization")).toBe("Bearer dev-token");
    }
  });

  it("send no pin header when the connection has no pin", async () => {
    setLink();
    setConnection({ origin: "https://box.example.ts.net", token: "", pin: "" });
    const calls = stubGateway();
    await api.health();
    expect(calls[0]?.headers.get("x-veyltrace-target")).toBe("https://box.example.ts.net");
    expect(calls[0]?.headers.has("x-veyltrace-pin")).toBe(false);
  });

  it("never carry the link key, target or pin without a link", async () => {
    setConnection({ origin: LAN, token: "dev-token", pin: PIN });
    const calls = stubGateway();
    await api.datasets();
    expect(calls[0]?.url.origin).toBe(LAN);
    for (const name of ["x-veyltrace-link", "x-veyltrace-target", "x-veyltrace-pin"])
      expect(calls[0]?.headers.has(name)).toBe(false);
  });
});

describe("link failures", () => {
  it("say a changed certificate is a pin mismatch, not 'unreachable', and open the Connection screen", async () => {
    setLink();
    setConnection({ origin: LAN, token: "t", pin: PIN });
    stubGateway({ "/datasets": linkFailure("pin_mismatch") });
    const opened = vi.fn();
    window.addEventListener(PIN_MISMATCH_EVENT, opened);
    try {
      const error: unknown = await api.datasets().catch((e: unknown) => e);
      expect(error).toBeInstanceOf(LinkError);
      expect(isPinMismatch(error)).toBe(true);
      expect(isUnreachable(error)).toBe(false);
      expect(opened).toHaveBeenCalledOnce();
    } finally {
      window.removeEventListener(PIN_MISMATCH_EVENT, opened);
    }
  });

  it("treat the link's 'unreachable' like no answer at all", async () => {
    setLink();
    setConnection({ origin: LAN, token: "t", pin: PIN });
    stubGateway({ "/datasets": linkFailure("unreachable") });
    const error: unknown = await api.datasets().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(GatewayUnreachable);
    expect(isUnreachable(error)).toBe(true);
  });

  it("asks the link for a server's certificate with the key and the target", async () => {
    setLink();
    const calls = stubGateway({ "/__veyltrace/peer": { fingerprint: PIN } });
    expect(await linkPeer(LAN)).toBe(PIN);
    expect(calls[0]?.url.href).toBe("http://127.0.0.1:47123/__veyltrace/peer");
    expect(calls[0]?.headers.get("x-veyltrace-link")).toBe("link-key");
    expect(calls[0]?.headers.get("x-veyltrace-target")).toBe(LAN);
  });
});

describe("retries", () => {
  it("never retry a refusal of the phone app's link, only no answer or a gateway 5xx", () => {
    for (const code of ["pin_mismatch", "tls_failed", "plain_http_refused", "bad_target", "link_key"])
      expect(retryable(new LinkError(502, code, code))).toBe(false);
    expect(retryable(new GatewayUnreachable(LAN, "link: unreachable"))).toBe(true);
    expect(retryable(new ApiError(503, "busy", "busy"))).toBe(true);
    expect(retryable(new ApiError(404, "not_found", "no"))).toBe(false);
  });
});

describe("the alert watcher follows the saved connection", () => {
  const watching = (enabled: boolean) => ({
    enabled,
    background: true,
    state: enabled ? "connected" : "off",
    notifications: "granted",
    background_supported: true,
    last_alert: null,
  });
  const posts = (calls: ReturnType<typeof stubGateway>) =>
    calls
      .filter((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch")
      .map((c) => JSON.parse(c.body ?? "null") as unknown);

  it("re-points an enabled watcher at a new connection that has a token", async () => {
    setLink();
    setConnection({ origin: LAN, token: "old", pin: PIN });
    const calls = stubGateway({ "/__veyltrace/watch": watching(true) });
    await switchConnection({ origin: "https://box.example.ts.net", token: "new", pin: "" });
    expect(loadConnection()).toEqual({ origin: "https://box.example.ts.net", token: "new", pin: "" });
    expect(posts(calls)).toEqual([
      { enabled: true, background: true, target: "https://box.example.ts.net", pin: null, token: "new" },
    ]);
  });

  it("turns the watcher off, forgetting its copy, when the new connection has no token", async () => {
    setLink();
    setConnection({ origin: LAN, token: "old", pin: PIN });
    const calls = stubGateway({ "/__veyltrace/watch": watching(true) });
    await switchConnection({ origin: LAN, token: "", pin: PIN });
    expect(posts(calls)).toEqual([{ enabled: false, background: false, target: "", pin: null, token: "" }]);
  });

  it("turns a disabled watcher off again so the app drops old credentials, and does nothing without a change or a link", async () => {
    setLink();
    setConnection({ origin: LAN, token: "old", pin: PIN });
    const calls = stubGateway({ "/__veyltrace/watch": watching(false) });
    await switchConnection({ origin: LAN, token: "new", pin: PIN });
    expect(posts(calls)).toEqual([{ enabled: false, background: false, target: "", pin: null, token: "" }]);
    await switchConnection({ origin: LAN, token: "new", pin: PIN });
    expect(posts(calls)).toHaveLength(1);
    Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
    await switchConnection({ origin: "", token: "", pin: "" });
    expect(calls.filter((c) => c.url.pathname.startsWith("/__veyltrace/"))).toHaveLength(2);
  });
});
