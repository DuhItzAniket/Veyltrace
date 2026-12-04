// Pairing and devices (ADR 20261204-ak-connections-and-security): the Devices page lists and revokes
// paired devices and makes one-time codes; the Connection screen claims a code for this device's own
// token, typed in a browser, typed in the phone app (after the person compares the certificate's
// fingerprint), scanned, or pasted. The gateway answers are typed with the generated API types.
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DeviceList, PairingClaim, PairingCode } from "../../../contracts/generated/ts/api";
import { setConnection } from "../api";
import { loadConnection, saveConnection } from "../connection";
import { Raw, present, renderAt, stubGateway } from "../test/gateway";
import { SCANNING_CLASS } from "./scanSession";

const scanner = vi.hoisted(() => ({
  requestPermissions: vi.fn<() => Promise<string>>(),
  scan: vi.fn<() => Promise<{ content: string; format: string; bounds: unknown }>>(),
  cancel: vi.fn<() => Promise<void>>(),
}));
vi.mock("@tauri-apps/plugin-barcode-scanner", () => ({
  Format: { QRCode: "QR_CODE" },
  requestPermissions: scanner.requestPermissions,
  scan: scanner.scan,
  cancel: scanner.cancel,
}));
// Android's own scanner plugin ("veyltrace-scanner"), reached through Tauri's core IPC.
const core = vi.hoisted(() => ({
  requestPermissions: vi.fn<(plugin: string) => Promise<unknown>>(),
  invoke: vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>(),
}));
vi.mock("@tauri-apps/api/core", () => ({
  requestPermissions: core.requestPermissions,
  invoke: core.invoke,
}));

type Platform = "android" | "ios";
const SCAN = "plugin:veyltrace-scanner|scan";
const CANCEL = "plugin:veyltrace-scanner|cancel";

/**
 * The phone's camera as the console sees it on `platform`: Android's veyltrace-scanner plugin or the
 * iOS barcode plugin, driven the same way by the tests and checked for the platform's own calls.
 */
function camera(platform: Platform) {
  const android = platform === "android";
  let scanImpl: () => Promise<string> = () => Promise.reject(new Error("no scan set up"));
  let cancelImpl: () => Promise<void> = () => Promise.resolve();
  if (android) {
    core.invoke.mockImplementation(async (cmd) => {
      if (cmd === SCAN) return { content: await scanImpl() };
      if (cmd === CANCEL) return cancelImpl();
      throw new Error(`unexpected command ${cmd}`);
    });
  } else {
    scanner.scan.mockImplementation(async () => ({
      content: await scanImpl(),
      format: "QR_CODE",
      bounds: null,
    }));
    scanner.cancel.mockImplementation(() => cancelImpl());
  }
  const calls = (cmd: string) => core.invoke.mock.calls.filter(([c]) => c === cmd);
  return {
    permission(state: string) {
      if (android) core.requestPermissions.mockResolvedValue({ camera: state });
      else scanner.requestPermissions.mockResolvedValue(state);
    },
    permissionAsks(): number {
      return (android ? core.requestPermissions : scanner.requestPermissions).mock.calls.length;
    },
    scanGives(content: string) {
      scanImpl = () => Promise.resolve(content);
    },
    scanFails(error: Error) {
      scanImpl = () => Promise.reject(error);
    },
    /** A scan that waits until cancel (or `finish`) ends it, as the real plugins do. */
    pending() {
      let finish: (content: string) => void = () => undefined;
      scanImpl = () =>
        new Promise((resolve, reject) => {
          finish = resolve;
          cancelImpl = () => {
            reject(new Error("cancelled")); // what both plugins reject a cancelled scan with
            return Promise.resolve();
          };
        });
      return {
        finish: (content: string) => {
          finish(content);
        },
      };
    },
    scans(): number {
      if (!android) {
        for (const args of scanner.scan.mock.calls)
          expect(args).toEqual([{ formats: ["QR_CODE"], windowed: true }]);
        expect(core.invoke).not.toHaveBeenCalled();
        return scanner.scan.mock.calls.length;
      }
      for (const args of calls(SCAN)) expect(args).toEqual([SCAN, { windowed: true }]);
      for (const [plugin] of core.requestPermissions.mock.calls) expect(plugin).toBe("veyltrace-scanner");
      expect(scanner.scan).not.toHaveBeenCalled(); // the barcode plugin is not in the Android build
      expect(scanner.requestPermissions).not.toHaveBeenCalled();
      return calls(SCAN).length;
    },
    cancels(): number {
      if (!android) return scanner.cancel.mock.calls.length;
      expect(scanner.cancel).not.toHaveBeenCalled();
      for (const args of calls(CANCEL)) expect(args).toEqual([CANCEL]);
      return calls(CANCEL).length;
    },
  };
}

const PIN = "ab12cd34ef560718293a4b5c6d7e8f90ab12cd34ef560718293a4b5c6d7e8f90";
const LAN = "https://192.168.1.4:8443";
const LINK = "http://127.0.0.1:47123";

const deviceList: DeviceList = {
  items: [
    {
      device_id: "0a1b2c3d4e5f6071",
      name: "Pixel 8",
      scope: "device",
      created_at: "2026-12-04T09:00:00Z",
      last_seen_at: "2026-12-04T10:30:00Z",
      legacy: false,
      current: false,
    },
    {
      device_id: "1a2b3c4d5e6f7081",
      name: "Work laptop",
      scope: "admin",
      created_at: "2026-12-03T08:00:00Z",
      last_seen_at: null,
      legacy: false,
      current: true,
    },
    {
      device_id: "2a3b4c5d6e7f8091",
      name: "Token paired before v1.1",
      scope: "admin",
      created_at: "2026-11-20T12:00:00Z",
      last_seen_at: null,
      legacy: true,
      current: false,
    },
  ],
  pairing_url: LAN,
  fingerprint: PIN,
};

const QR_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>';

function pairingCode(overrides: Partial<PairingCode> = {}): PairingCode {
  return {
    code: "ABCDE-FGHJK",
    url: LAN,
    fingerprint: PIN,
    scope: "device",
    expires_at: "2026-12-04T10:35:00Z",
    expires_in_s: 300,
    payload: JSON.stringify({ code: "ABCDE-FGHJK", fp: PIN, url: LAN, veyltrace_pair: 2 }),
    qr_svg: QR_SVG,
    reachable_off_machine: true,
    ...overrides,
  };
}

const claimed: PairingClaim = {
  token: "new-device-token",
  device: { ...present(deviceList.items[0]), current: true, last_seen_at: null },
};

function answer(status: number, body: unknown): Raw {
  return new Raw(
    () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
}

const error = (status: number, code: string) => answer(status, { error: { code, message: code } });

function setLink(platform: "android" | "ios" = "android"): void {
  Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  setConnection({ origin: "", token: "", pin: "" });
  scanner.requestPermissions.mockReset();
  scanner.scan.mockReset();
  scanner.cancel.mockReset();
  core.requestPermissions.mockReset();
  core.invoke.mockReset();
  document.documentElement.classList.remove("qr-scanning");
});

describe("Devices page", () => {
  it("lists the paired devices with their access, dates and badges", async () => {
    stubGateway({ "/devices": deviceList });
    renderAt("/devices");
    const table = within(await screen.findByRole("table", { name: "Paired devices" }));
    const row = (name: string) =>
      present(table.getByRole("rowheader", { name: new RegExp(name) }).closest("tr"));
    expect(within(row("Pixel 8")).getByText("Device")).toBeTruthy();
    expect(within(row("Work laptop")).getByText("Admin")).toBeTruthy();
    expect(within(row("Work laptop")).getByText("This device")).toBeTruthy();
    expect(within(row("Work laptop")).getByText("Not yet")).toBeTruthy();
    expect(within(row("Token paired before v1.1")).getByText("Paired before v1.1")).toBeTruthy();
    expect(row("Pixel 8").querySelector("time")?.getAttribute("dateTime")).toBe("2026-12-04T09:00:00Z");
  });

  it("revokes a device only after a confirmation that names it", async () => {
    const calls = stubGateway({
      "/devices": deviceList,
      "/devices/0a1b2c3d4e5f6071/revoke": deviceList.items[0],
    });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Pixel 8" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Revoke Pixel 8?" }));
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Revoke Pixel 8" }));
    const again = within(await screen.findByRole("dialog", { name: "Revoke Pixel 8?" }));
    const before = calls.filter((c) => c.url.pathname === "/api/v1/devices").length;
    fireEvent.click(again.getByRole("button", { name: "Revoke Pixel 8" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.url.pathname)).toEqual(["/api/v1/devices/0a1b2c3d4e5f6071/revoke"]);
    expect(posts[0]?.headers.get("x-veyltrace-client")).toBe("console");
    await waitFor(() => {
      expect(calls.filter((c) => c.url.pathname === "/api/v1/devices").length).toBeGreaterThan(before);
    });
  });

  it("signs this console out when it revokes its own device", async () => {
    const own = { origin: "", token: "my-token", pin: "" };
    saveConnection(own);
    setConnection(own);
    stubGateway({ "/devices": deviceList, "/devices/1a2b3c4d5e6f7081/revoke": deviceList.items[1] });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Work laptop" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Revoke Work laptop?" }));
    expect(dialog.getByText("This is the device you are using.")).toBeTruthy();
    fireEvent.click(dialog.getByRole("button", { name: "Revoke Work laptop" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect(loadConnection().token).toBe("");
  });

  it("says who may manage devices when the gateway answers 403 admin_required", async () => {
    stubGateway({ "/devices": error(403, "admin_required") });
    renderAt("/devices");
    expect(
      await screen.findByText(
        "Only the computer that runs Veyltrace, or an admin device, can manage devices.",
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Make a pairing code" })).toBeNull();
  });
});

describe("pairing panel", () => {
  it("shows the QR code, the code, the address, the fingerprint and a live countdown", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const calls = stubGateway({ "/devices": deviceList, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Make a pairing code" }));
    const qr = await screen.findByRole<HTMLImageElement>("img", {
      name: `QR code to pair a device with ${LAN}`,
    });
    expect(qr.src.startsWith("data:image/svg+xml;base64,")).toBe(true);
    expect(atob(qr.src.slice("data:image/svg+xml;base64,".length))).toBe(QR_SVG);
    expect(screen.getByText("ABCDE-FGHJK").className).toContain("code-big");
    expect(screen.getByText(LAN)).toBeTruthy();
    expect(screen.getByText(/^AB12 CD34 EF56 0718 /)).toBeTruthy();
    expect(screen.getByRole("timer").textContent).toBe("5:00");
    expect(screen.queryByText(/Other devices can't reach this gateway yet/)).toBeNull();
    // Let the countdown's effect start its timer, then move the clock on.
    await act(async () => {
      await Promise.resolve();
    });
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    // Three seconds later (plus whatever real time the test took: the fake clock also runs).
    const [min = "", sec = ""] = screen.getByRole("timer").textContent.split(":");
    const left = Number(min) * 60 + Number(sec);
    expect(left).toBeLessThanOrEqual(297);
    expect(left).toBeGreaterThan(285);
    expect(JSON.parse(present(calls.find((c) => c.url.pathname === "/api/v1/pairing")?.body))).toEqual({
      scope: "device",
    });
    expect(screen.getByRole("button", { name: "New code" })).toBeTruthy();
  });

  it("warns when other devices cannot reach the gateway, and says when the certificate is public", async () => {
    stubGateway({
      "/devices": deviceList,
      "/pairing": answer(
        201,
        pairingCode({ reachable_off_machine: false, fingerprint: null, url: "http://127.0.0.1:8000" }),
      ),
    });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Make a pairing code" }));
    expect(
      await screen.findByText(
        "Other devices can't reach this gateway yet. In the desktop app turn on Engine > Listen on the local network; from a checkout, start it with --allow-lan --lan-port 8443.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("none: public certificate")).toBeTruthy();
  });

  it("makes a code at once for ?pair=1, and an admin code on request", async () => {
    const calls = stubGateway({ "/devices": deviceList, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices?pair=1");
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pair an admin browser" }));
    await waitFor(() => {
      expect(calls.filter((c) => c.url.pathname === "/api/v1/pairing")).toHaveLength(2);
    });
    const bodies = calls.filter((c) => c.url.pathname === "/api/v1/pairing").map((c) => c.body);
    expect(bodies).toEqual(['{"scope":"device"}', '{"scope":"admin"}']);
    // The code never goes into a URL.
    expect(calls.every((c) => !c.url.href.includes("ABCDE"))).toBe(true);
  });
});

/** The code, its QR code and its countdown are nowhere in the page. */
function expectNoCode() {
  expect(document.body.innerHTML).not.toContain("ABCDE");
  expect(screen.queryByRole("img", { name: /^QR code to pair/ })).toBeNull();
  expect(screen.queryByRole("timer")).toBeNull();
}

describe("pairing code as a secret on screen", () => {
  it("shows no code until a button is pressed", async () => {
    const calls = stubGateway({ "/devices": deviceList, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices");
    expect(await screen.findByRole("button", { name: "Make a pairing code" })).toBeTruthy();
    expectNoCode();
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing")).toBe(false);
  });

  it("drops the code once a new device shows up in the list, names it, and pairs another on request", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const kitchen = {
      ...present(deviceList.items[0]),
      device_id: "3a4b5c6d7e8f9001",
      name: "Kitchen tablet",
      last_seen_at: null,
    };
    let listed = deviceList;
    const calls = stubGateway({ "/devices": () => listed, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    // A poll with the same devices leaves the code up.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(screen.getByText("ABCDE-FGHJK")).toBeTruthy();

    listed = { ...deviceList, items: [...deviceList.items, kitchen] };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(await screen.findByText("Paired: Kitchen tablet")).toBeTruthy();
    expectNoCode();
    expect(screen.queryByRole("button", { name: "New code" })).toBeNull();
    expect(screen.getByRole("rowheader", { name: /Kitchen tablet/ })).toBeTruthy();

    // Polling stops with the code gone.
    const polls = calls.filter((c) => c.url.pathname === "/api/v1/devices").length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12_000);
    });
    expect(calls.filter((c) => c.url.pathname === "/api/v1/devices").length).toBe(polls);

    fireEvent.click(screen.getByRole("button", { name: "Pair another device" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    expect(screen.queryByText("Paired: Kitchen tablet")).toBeNull();
    expect(calls.filter((c) => c.url.pathname === "/api/v1/pairing").map((c) => c.body)).toEqual([
      '{"scope":"device"}',
      '{"scope":"device"}',
    ]);
  });

  it("keeps 'Pair an admin browser' after a device pairs, and says the code goes within seconds", async () => {
    // Review of #685: the claimed stage offered only "Pair another device", and the help text said the
    // code goes "as soon as" a device uses it while the list is polled every 5 s.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const kitchen = {
      ...present(deviceList.items[0]),
      device_id: "3a4b5c6d7e8f9001",
      name: "Kitchen tablet",
      last_seen_at: null,
    };
    let listed = deviceList;
    const calls = stubGateway({ "/devices": () => listed, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices");
    expect(
      await screen.findByText(/disappears from this page within a few seconds of a device using it\./),
    ).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    listed = { ...deviceList, items: [...deviceList.items, kitchen] };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(await screen.findByText("Paired: Kitchen tablet")).toBeTruthy();
    expectNoCode();
    fireEvent.click(screen.getByRole("button", { name: "Pair an admin browser" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    expect(calls.filter((c) => c.url.pathname === "/api/v1/pairing").map((c) => c.body)).toEqual([
      '{"scope":"device"}',
      '{"scope":"admin"}',
    ]);
  });

  it("drops the code when its countdown reaches zero", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stubGateway({ "/devices": deviceList, "/pairing": answer(201, pairingCode({ expires_in_s: 3 })) });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(await screen.findByText("This code expired; make a new one.")).toBeTruthy();
    expectNoCode();
    expect(screen.getByRole("button", { name: "Make a pairing code" })).toBeTruthy();
  });

  it("keeps the code out of storage", async () => {
    stubGateway({ "/devices": deviceList, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices?pair=1");
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    const stored = [localStorage, sessionStorage].flatMap((s) =>
      Array.from({ length: s.length }, (_, i) => `${s.key(i) ?? ""}=${s.getItem(s.key(i) ?? "") ?? ""}`),
    );
    expect(stored.some((entry) => entry.includes("ABCDE"))).toBe(false);
  });

  it("does not name a device paired elsewhere while idle as the code's claimant", async () => {
    // Review of #691 at c9dc12ce (Devices.tsx ~657): `before` came from the cached list, which is not
    // polled while no code is shown, so a device paired meanwhile (CLI `pair`, another admin browser)
    // showed up as "Paired: …" on the first poll and took the fresh code off the screen.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const viaCli = { ...present(deviceList.items[0]), device_id: "4a5b6c7d8e9f0012", name: "CLI laptop" };
    const kitchen = {
      ...present(deviceList.items[0]),
      device_id: "3a4b5c6d7e8f9001",
      name: "Kitchen tablet",
    };
    let listed = deviceList;
    stubGateway({ "/devices": () => listed, "/pairing": answer(201, pairingCode()) });
    renderAt("/devices");
    expect(await screen.findByRole("rowheader", { name: /Pixel 8/ })).toBeTruthy();
    listed = { ...deviceList, items: [...deviceList.items, viaCli] }; // paired elsewhere; no refetch here
    fireEvent.click(screen.getByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(screen.queryByText("Paired: CLI laptop")).toBeNull();
    expect(screen.getByText("ABCDE-FGHJK")).toBeTruthy();
    expect(screen.getByRole("rowheader", { name: /CLI laptop/ })).toBeTruthy();

    // The device that does use this code is still named.
    listed = { ...listed, items: [...listed.items, kitchen] };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(await screen.findByText("Paired: Kitchen tablet")).toBeTruthy();
    expectNoCode();
  });

  it("falls back to the first poll for the devices listed before the code when the list cannot be read", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const kitchen = {
      ...present(deviceList.items[0]),
      device_id: "3a4b5c6d7e8f9001",
      name: "Kitchen tablet",
    };
    let listed = deviceList;
    let failNext = false;
    stubGateway({
      "/devices": () => {
        if (!failNext) return listed;
        failNext = false;
        return error(503, "unavailable");
      },
      "/pairing": answer(201, pairingCode()),
    });
    renderAt("/devices");
    expect(await screen.findByRole("rowheader", { name: /Pixel 8/ })).toBeTruthy();
    failNext = true; // the read right after the code is made fails
    fireEvent.click(screen.getByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    expect(failNext).toBe(false);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(screen.getByText("ABCDE-FGHJK")).toBeTruthy();
    listed = { ...deviceList, items: [...deviceList.items, kitchen] };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(await screen.findByText("Paired: Kitchen tablet")).toBeTruthy();
    expectNoCode();
  });

  it("does not name a device paired elsewhere while idle when the list cannot be read", async () => {
    // Review of #685: with the read after the code failing, the stale cached list stood in for it,
    // so a device paired meanwhile from the CLI was shown as this code's claimant.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const elsewhere = {
      ...present(deviceList.items[0]),
      device_id: "3a4b5c6d7e8f9002",
      name: "CLI laptop",
    };
    let listed = deviceList;
    let failNext = false;
    stubGateway({
      "/devices": () => {
        if (!failNext) return listed;
        failNext = false;
        return error(503, "unavailable");
      },
      "/pairing": answer(201, pairingCode()),
    });
    renderAt("/devices");
    expect(await screen.findByRole("rowheader", { name: /Pixel 8/ })).toBeTruthy();
    listed = { ...deviceList, items: [...deviceList.items, elsewhere] }; // paired from the CLI, unseen
    failNext = true;
    fireEvent.click(screen.getByRole("button", { name: "Make a pairing code" }));
    expect(await screen.findByText("ABCDE-FGHJK")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(screen.queryByText("Paired: CLI laptop")).toBeNull();
    expect(screen.getByText("ABCDE-FGHJK")).toBeTruthy();
  });
});

/** Fill the manual pairing form and press Pair. */
async function pairByHand(address: string, code = "abcde-fghjk", name?: string) {
  fireEvent.change(await screen.findByLabelText("Server address"), { target: { value: address } });
  fireEvent.change(screen.getByLabelText("Pairing code"), { target: { value: code } });
  if (name !== undefined)
    fireEvent.change(screen.getByLabelText("This device's name"), { target: { value: name } });
  fireEvent.click(screen.getByRole("button", { name: "Pair" }));
}

describe("pairing on the Connection screen", () => {
  it("claims a typed code in a browser and saves the token without a pin", async () => {
    const calls = stubGateway({ "/pairing/claim": answer(201, claimed) });
    renderAt("/connection");
    expect(screen.getByLabelText<HTMLInputElement>("This device's name").value).toMatch(/^Browser on /);
    expect(screen.queryByRole("button", { name: "Scan QR code" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Phone alerts" })).toBeNull();
    await pairByHand(LAN, "abcde-fghjk", "Kitchen tablet");
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: LAN, token: "new-device-token", pin: "" });
    const claim = present(calls.find((c) => c.url.pathname === "/api/v1/pairing/claim"));
    expect(claim.url.origin).toBe(LAN);
    expect(claim.method).toBe("POST");
    expect(JSON.parse(present(claim.body))).toEqual({ code: "abcde-fghjk", name: "Kitchen tablet" });
    expect(claim.headers.has("authorization")).toBe(false);
    expect(claim.headers.has("x-veyltrace-link")).toBe(false);
    // Later requests carry the new token; the token is never shown on the screen.
    await waitFor(() => {
      expect(calls.at(-1)?.headers.get("authorization")).toBe("Bearer new-device-token");
    });
  });

  it("says a refused code is wrong, expired or used, and too many tries means wait", async () => {
    let refusal = error(401, "pairing_refused");
    stubGateway({ "/pairing/claim": () => refusal });
    renderAt("/connection");
    await pairByHand(LAN);
    expect(
      await screen.findByText("This code is wrong, expired or already used. Make a new one on the computer."),
    ).toBeTruthy();
    // A refused claim is not a 401 of the connection in use: the screen stays, with no 401 notice.
    expect(screen.queryByRole("alert")).toBeNull();
    refusal = error(429, "rate_limited");
    fireEvent.click(screen.getByRole("button", { name: "Pair" }));
    expect(await screen.findByText("Too many tries; wait a minute.")).toBeTruthy();
    expect(loadConnection().token).toBe("");
  });

  it("refuses plain HTTP to another machine before sending the code", async () => {
    const calls = stubGateway();
    renderAt("/connection");
    await pairByHand("http://192.168.1.4:8000");
    expect(await screen.findByText(/^Plain http:\/\/ works only for this device itself/)).toBeTruthy();
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);
  });

  it("in the phone app shows the certificate's fingerprint and claims only once the person confirms", async () => {
    setLink();
    const calls = stubGateway({
      "/__veyltrace/peer": { fingerprint: PIN },
      "/pairing/claim": answer(201, claimed),
    });
    renderAt("/connection");
    expect(screen.getByLabelText<HTMLInputElement>("This device's name").value).toBe("Android phone");
    await pairByHand(LAN);
    const confirm = within(await screen.findByRole("group", { name: `Certificate of ${LAN}` }));
    expect(confirm.getByText(/^AB12 CD34 EF56 0718 /).textContent.split(" ")).toHaveLength(16);
    expect(confirm.getByText("Check that this matches the certificate shown on the computer.")).toBeTruthy();
    const peer = present(calls.find((c) => c.url.pathname === "/__veyltrace/peer"));
    expect(peer.headers.get("x-veyltrace-target")).toBe(LAN);
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);

    fireEvent.click(confirm.getByRole("button", { name: "It matches, pair" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    const claim = present(calls.find((c) => c.url.pathname === "/api/v1/pairing/claim"));
    expect(claim.url.origin).toBe(LINK);
    expect(claim.headers.get("x-veyltrace-target")).toBe(LAN);
    expect(claim.headers.get("x-veyltrace-pin")).toBe(PIN);
    expect(loadConnection()).toEqual({ origin: LAN, token: "new-device-token", pin: PIN });
  });

  it("in the phone app drops the claim when the person cancels the fingerprint check", async () => {
    setLink("ios");
    const calls = stubGateway({ "/__veyltrace/peer": { fingerprint: PIN } });
    renderAt("/connection");
    expect(screen.getByLabelText<HTMLInputElement>("This device's name").value).toBe("iPhone");
    await pairByHand(LAN);
    const confirm = within(await screen.findByRole("group", { name: `Certificate of ${LAN}` }));
    fireEvent.click(confirm.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("group", { name: `Certificate of ${LAN}` })).toBeNull();
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);
  });

  it.each<Platform>(["android", "ios"])(
    "scans a v2 QR code in the %s app and pairs with the pin it carries",
    async (platform) => {
      setLink(platform);
      const cam = camera(platform);
      cam.permission("granted");
      cam.scanGives(pairingCode().payload);
      const calls = stubGateway({ "/pairing/claim": answer(201, claimed) });
      renderAt("/connection");
      fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
      expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
      expect(cam.scans()).toBe(1);
      const claim = present(calls.find((c) => c.url.pathname === "/api/v1/pairing/claim"));
      expect(claim.headers.get("x-veyltrace-pin")).toBe(PIN);
      expect(loadConnection()).toEqual({ origin: LAN, token: "new-device-token", pin: PIN });
    },
  );

  it.each<Platform>(["android", "ios"])(
    "on %s says so when the camera is not allowed or the scan is cancelled",
    async (platform) => {
      setLink(platform);
      const cam = camera(platform);
      cam.permission("denied");
      stubGateway();
      renderAt("/connection");
      fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
      expect(await screen.findByText(/^Veyltrace may not use the camera\./)).toBeTruthy();
      expect(cam.scans()).toBe(0);
      cam.permission("prompt-with-rationale"); // still not an answer: never scan without a grant
      fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
      await waitFor(() => {
        expect(cam.permissionAsks()).toBe(2);
      });
      expect(await screen.findByText(/^Veyltrace may not use the camera\./)).toBeTruthy();
      expect(cam.scans()).toBe(0);
      cam.permission("granted");
      cam.scanFails(new Error("Cancelled"));
      fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
      expect(await screen.findByText(/^Scanning was cancelled\./)).toBeTruthy();
      cam.scanFails(new Error("camera busy"));
      fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
      expect(await screen.findByText(/^The camera could not scan a code\./)).toBeTruthy();
      expect(cam.scans()).toBe(2);
    },
  );

  it("claims pasted v2 pairing text, and fills in the form from v1 text", async () => {
    const calls = stubGateway({ "/pairing/claim": answer(201, claimed) });
    renderAt("/connection");
    fireEvent.change(screen.getByLabelText("Pairing text"), {
      target: { value: '{"token":"t0k","url":"https://box.example.ts.net","veyltrace_pair":1}' },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    expect(screen.getByLabelText<HTMLInputElement>("Gateway URL").value).toBe("https://box.example.ts.net");
    expect(screen.getByLabelText<HTMLInputElement>("Access token").value).toBe("t0k");
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);

    fireEvent.change(screen.getByLabelText("Pairing text"), { target: { value: pairingCode().payload } });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: LAN, token: "new-device-token", pin: PIN });
  });

  it("never shows a saved token again", async () => {
    const saved = { origin: LAN, token: "secret-saved-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    stubGateway();
    renderAt("/connection");
    expect(await screen.findByText(/token saved/)).toBeTruthy();
    expect(screen.getByLabelText<HTMLInputElement>("Access token").value).toBe("");
    expect(document.body.textContent).not.toContain("secret-saved-token");
  });
});

describe("phone alerts", () => {
  it("shows the watcher's state in the phone app and turns alerts on for the saved connection", async () => {
    setLink();
    const saved = { origin: LAN, token: "dev-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    const status = {
      enabled: false,
      background: false,
      state: "off",
      notifications: "prompt",
      background_supported: true,
      last_alert: null,
    };
    let watching = false;
    const calls = stubGateway({
      "/__veyltrace/watch": () => ({ ...status, enabled: watching, state: watching ? "connected" : "off" }),
    });
    renderAt("/connection");
    const card = within(present(screen.getByRole("heading", { name: "Phone alerts" }).parentElement));
    expect(await card.findByText("Off")).toBeTruthy();
    expect(card.getByText(/^Not asked yet/)).toBeTruthy();
    watching = true;
    fireEvent.click(card.getByRole("switch", { name: "Notify me when an alert fires" }));
    expect(await card.findByText("Watching: connected to the server")).toBeTruthy();
    const post = present(calls.find((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch"));
    expect(JSON.parse(present(post.body))).toEqual({
      enabled: true,
      background: false,
      target: LAN,
      pin: PIN,
      token: "dev-token",
    });
    expect(card.getByRole("switch", { name: "Keep watching with the screen off" })).toBeTruthy();
  });

  it.each([
    ["a saved server but no token (this device was revoked)", { origin: LAN, token: "", pin: PIN }],
    ["no saved server", { origin: "", token: "", pin: "" }],
  ])("keeps both switches off with %s, and says to pair first", async (_, saved) => {
    // Review of #685: "Notify me" could be turned on with no token, so the watcher was refused at once.
    setLink();
    saveConnection(saved);
    setConnection(saved);
    const calls = stubGateway({
      "/__veyltrace/watch": {
        enabled: false,
        background: false,
        state: "off",
        notifications: "granted",
        background_supported: true,
        last_alert: null,
      },
    });
    renderAt("/connection");
    const card = within(present(screen.getByRole("heading", { name: "Phone alerts" }).parentElement));
    expect(await card.findByText("Off")).toBeTruthy();
    expect(card.getByText("Pair this phone first")).toBeTruthy();
    const notify = card.getByRole<HTMLInputElement>("switch", { name: "Notify me when an alert fires" });
    const background = card.getByRole<HTMLInputElement>("switch", {
      name: "Keep watching with the screen off",
    });
    expect(notify.disabled).toBe(true);
    expect(background.disabled).toBe(true);
    expect(notify.getAttribute("aria-describedby")).toBe("alerts-unpaired");
    // Even a click that reaches the disabled switch (jsdom dispatches it) sends nothing.
    fireEvent.click(notify);
    expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch")).toBe(false);
  });

  it("turns the watcher off when this phone revokes itself, and then asks to pair first", async () => {
    // The token goes away while alerts are on: switchConnection's sync turns the watcher off.
    setLink();
    const saved = { origin: LAN, token: "dev-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    let watching = true;
    const calls = stubGateway({
      "/devices": deviceList,
      "/devices/1a2b3c4d5e6f7081/revoke": deviceList.items[1],
      // The stub records each call before it answers, so the last call is this request.
      "/__veyltrace/watch": () => {
        if (calls.at(-1)?.method === "POST") watching = false;
        return {
          enabled: watching,
          background: false,
          state: watching ? "connected" : "off",
          notifications: "granted",
          background_supported: true,
          last_alert: null,
        };
      },
    });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Work laptop" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Revoke Work laptop?" }));
    fireEvent.click(dialog.getByRole("button", { name: "Revoke Work laptop" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: LAN, token: "", pin: PIN });
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch")).toBe(true);
    });
    const posts = calls.filter((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch");
    expect(posts.map((c) => JSON.parse(present(c.body)) as unknown)).toEqual([
      { enabled: false, background: false, target: "", pin: null, token: "" },
    ]);
    const card = within(present(screen.getByRole("heading", { name: "Phone alerts" }).parentElement));
    expect(await card.findByText("Pair this phone first")).toBeTruthy();
    expect(
      card.getByRole<HTMLInputElement>("switch", { name: "Notify me when an alert fires" }).disabled,
    ).toBe(true);
  });
});

describe("pairing review fixes", () => {
  it("in the phone app pairs without a pin when the computer shows no fingerprint (public certificate)", async () => {
    setLink();
    const calls = stubGateway({
      "/__veyltrace/peer": { fingerprint: PIN },
      "/pairing/claim": answer(201, claimed),
    });
    renderAt("/connection");
    await pairByHand("https://box.example.ts.net");
    const confirm = within(
      await screen.findByRole("group", { name: "Certificate of https://box.example.ts.net" }),
    );
    fireEvent.click(confirm.getByRole("button", { name: "The computer shows no certificate fingerprint" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    const claim = present(calls.find((c) => c.url.pathname === "/api/v1/pairing/claim"));
    expect(claim.headers.get("x-veyltrace-target")).toBe("https://box.example.ts.net");
    expect(claim.headers.has("x-veyltrace-pin")).toBe(false);
    expect(loadConnection()).toEqual({
      origin: "https://box.example.ts.net",
      token: "new-device-token",
      pin: "",
    });
  });

  it("ignores a certificate read for an address the person has since changed", async () => {
    setLink();
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    stubGateway({ "/__veyltrace/peer": { fingerprint: PIN } });
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) =>
      (input instanceof Request ? input.url : input.toString()).includes("/__veyltrace/peer")
        ? held.then(() => gateway(input, init))
        : gateway(input, init),
    );
    renderAt("/connection");
    await pairByHand(LAN);
    fireEvent.change(screen.getByLabelText("Server address"), {
      target: { value: "https://other.example:8443" },
    });
    release();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole("group", { name: `Certificate of ${LAN}` })).toBeNull();
    expect(screen.getByRole("button", { name: "Pair" })).toBeTruthy();
  });

  it("asks before a pasted code replaces another saved server, showing its fingerprint", async () => {
    const saved = { origin: "https://old.example:8443", token: "old-token", pin: "" };
    saveConnection(saved);
    setConnection(saved);
    const calls = stubGateway({ "/pairing/claim": answer(201, claimed) });
    renderAt("/connection");
    fireEvent.change(screen.getByLabelText("Pairing text"), { target: { value: pairingCode().payload } });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    const ask = within(
      await screen.findByRole("group", {
        name: `Replace the connection to https://old.example:8443 with ${LAN}?`,
      }),
    );
    expect(ask.getByText(/^AB12 CD34 EF56 0718 /)).toBeTruthy();
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);
    fireEvent.click(ask.getByRole("button", { name: "Cancel" }));
    expect(loadConnection()).toEqual(saved);

    fireEvent.change(screen.getByLabelText("Pairing text"), { target: { value: pairingCode().payload } });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    fireEvent.click(await screen.findByRole("button", { name: "Replace and pair" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: LAN, token: "new-device-token", pin: PIN });
  });

  it("asks before a scanned code replaces another saved server", async () => {
    setLink();
    const saved = { origin: "https://old.example:8443", token: "old-token", pin: "" };
    saveConnection(saved);
    setConnection(saved);
    const cam = camera("android");
    cam.permission("granted");
    cam.scanGives(pairingCode().payload);
    const calls = stubGateway({ "/pairing/claim": answer(201, claimed) });
    renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
    expect(
      await screen.findByRole("group", {
        name: `Replace the connection to https://old.example:8443 with ${LAN}?`,
      }),
    ).toBeTruthy();
    expect(calls.some((c) => c.url.pathname === "/api/v1/pairing/claim")).toBe(false);
  });

  it("refuses to send a token over plain HTTP to another machine, from the form or older pairing text", () => {
    const calls = stubGateway();
    renderAt("/connection");
    fireEvent.change(screen.getByLabelText("Gateway URL"), { target: { value: "http://192.168.1.5:8000" } });
    // No token: it may still be tested.
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Test connection" }).disabled).toBe(false);
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "t0k" } });
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save and open cases" }).disabled).toBe(
      true,
    );
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Test connection" }).disabled).toBe(true);
    expect(screen.getByText(/^Plain http:\/\/ works only for this device itself/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Pairing text"), {
      target: { value: '{"token":"t0k","url":"http://192.168.1.6:8107","veyltrace_pair":1}' },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    expect(screen.getAllByText(/^Plain http:\/\/ works only for this device itself/)).toHaveLength(2);
    expect(screen.getByLabelText<HTMLInputElement>("Gateway URL").value).toBe("http://192.168.1.5:8000");
    expect(calls.some((c) => c.url.hostname.startsWith("192.168.1."))).toBe(false);
  });

  it("keeps the saved pin when older pairing text names the saved server", async () => {
    const saved = { origin: LAN, token: "old-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    stubGateway();
    renderAt("/connection");
    fireEvent.change(screen.getByLabelText("Pairing text"), {
      target: { value: `{"token":"t1","url":"${LAN}","veyltrace_pair":1}` },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use pairing text" }));
    fireEvent.click(screen.getByRole("button", { name: "Save and open cases" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: LAN, token: "t1", pin: PIN });
  });

  it("turns the phone's alert watcher off when the saved connection is forgotten", async () => {
    setLink();
    const saved = { origin: LAN, token: "dev-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    const calls = stubGateway({
      "/__veyltrace/watch": {
        enabled: true,
        background: false,
        state: "connected",
        notifications: "granted",
        background_supported: true,
        last_alert: null,
      },
    });
    renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Forget saved connection" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch")).toBe(true);
    });
    const post = present(calls.find((c) => c.method === "POST" && c.url.pathname === "/__veyltrace/watch"));
    expect(JSON.parse(present(post.body))).toEqual({
      enabled: false,
      background: false,
      target: "",
      pin: null,
      token: "",
    });
  });
});

const isScanning = () => document.documentElement.classList.contains(SCANNING_CLASS);
const scanEntry = () => {
  const state: unknown = window.history.state;
  return typeof state === "object" && state !== null && "veyltraceScan" in state;
};

describe.each<Platform>(["android", "ios"])("QR scan overlay (%s app)", (platform) => {
  it("makes the page see-through with its own viewfinder, and Cancel stops the scan and restores it", async () => {
    setLink(platform);
    const cam = camera(platform);
    cam.permission("granted");
    cam.pending();
    stubGateway();
    renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
    const overlay = within(await screen.findByRole("dialog", { name: "Scanning a QR code" }));
    expect(overlay.getByText("Point the camera at the QR code on your computer")).toBeTruthy();
    expect(isScanning()).toBe(true);
    expect(scanEntry()).toBe(true); // Back now has an entry of its own to pop
    expect(cam.scans()).toBe(1);

    fireEvent.click(overlay.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText(/^Scanning was cancelled\./)).toBeTruthy();
    expect(cam.cancels()).toBe(1);
    expect(screen.queryByRole("dialog", { name: "Scanning a QR code" })).toBeNull();
    expect(isScanning()).toBe(false);
    await waitFor(() => {
      expect(scanEntry()).toBe(false);
    });
  });

  it("cancels the scan on Back", async () => {
    setLink(platform);
    const cam = camera(platform);
    cam.permission("granted");
    cam.pending();
    stubGateway();
    renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
    await screen.findByRole("dialog", { name: "Scanning a QR code" });
    act(() => {
      window.history.back(); // what Android Back does in the webview
    });
    expect(await screen.findByText(/^Scanning was cancelled\./)).toBeTruthy();
    expect(cam.cancels()).toBe(1);
    expect(isScanning()).toBe(false);
    expect(scanEntry()).toBe(false); // Back itself left the entry; nothing more is popped
  });

  it("restores the page and drops its history entry when a code is read", async () => {
    setLink(platform);
    const cam = camera(platform);
    cam.permission("granted");
    const scan = cam.pending();
    stubGateway({ "/pairing/claim": answer(201, claimed) });
    renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
    await screen.findByRole("dialog", { name: "Scanning a QR code" });
    act(() => {
      scan.finish(pairingCode().payload);
    });
    expect(await screen.findByRole("heading", { level: 2, name: "Cases" })).toBeTruthy();
    expect(isScanning()).toBe(false);
    expect(screen.queryByRole("dialog", { name: "Scanning a QR code" })).toBeNull();
    await waitFor(() => {
      expect(scanEntry()).toBe(false);
    });
    expect(cam.cancels()).toBe(0);
  });

  it("cancels the scan and restores the page when the screen goes away mid-scan", async () => {
    setLink(platform);
    const cam = camera(platform);
    cam.permission("granted");
    cam.pending();
    stubGateway();
    const { unmount } = renderAt("/connection");
    fireEvent.click(screen.getByRole("button", { name: "Scan QR code" }));
    await screen.findByRole("dialog", { name: "Scanning a QR code" });
    unmount();
    expect(cam.cancels()).toBe(1);
    expect(isScanning()).toBe(false);
    await waitFor(() => {
      expect(scanEntry()).toBe(false); // and the scan's history entry goes with it
    });
  });
});
