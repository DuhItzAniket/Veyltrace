// Settings (#685 Phase 3) and renaming a device (decision 8): each section per platform (a browser,
// the desktop app through `window.__VEYLTRACE_SHELL__`, the phone app through its link), the shell
// actions, forgetting the connection after a confirmation, and Rename on the Devices page and here.
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { type MockInstance, afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DeviceInfo, DeviceList } from "../../../contracts/generated/ts/api";
import { setConnection } from "../api";
import { loadConnection, saveConnection } from "../connection";
import { loadOnboarded } from "../prefs";
import { navigation } from "../shell";
import { Raw, health, present, renderAt, stubGateway } from "../test/gateway";
import { cleanDeviceName } from "./deviceActions";

const LAN = "https://192.168.1.4:8443";
const PIN = "ab12cd34ef560718293a4b5c6d7e8f90ab12cd34ef560718293a4b5c6d7e8f90";
const SHELL = {
  version: "1.1.0",
  updates: "on",
  autoCheck: false,
  dataDir: "C:\\Users\\me\\veyltrace\\data",
  configDir: "C:\\Users\\me\\veyltrace\\config",
  logsDir: "C:\\Users\\me\\veyltrace\\logs",
  lan: false,
};

function device(overrides: Partial<DeviceInfo>): DeviceInfo {
  return {
    device_id: "0a1b2c3d4e5f6071",
    name: "Pixel 8",
    scope: "device",
    created_at: "2026-12-04T09:00:00Z",
    last_seen_at: "2026-12-04T10:30:00Z",
    legacy: false,
    current: false,
    ...overrides,
  };
}

const devices: DeviceList = {
  items: [
    device({}),
    device({ device_id: "1a2b3c4d5e6f7081", name: "Work PC", scope: "admin", current: true }),
    device({ device_id: "2a3b4c5d6e7f8091", name: "Token paired before v1.1", legacy: true }),
  ],
  pairing_url: LAN,
  fingerprint: PIN,
};

function answer(status: number, body: unknown): Raw {
  return new Raw(
    () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
}

const card = (name: string) =>
  within(present(screen.getByRole("heading", { level: 3, name }).closest("section"), name));

let go: MockInstance<(href: string) => void>;

beforeEach(() => {
  go = vi.spyOn(navigation, "go").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "__VEYLTRACE_SHELL__");
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  setConnection({ origin: "", token: "", pin: "" });
});

describe("Settings in a browser", () => {
  it("has connection, appearance, alerts, devices, the guide, privacy and about, but no updates", async () => {
    stubGateway({ "/devices": devices });
    renderAt("/settings");
    expect(await screen.findByRole("heading", { level: 2, name: "Settings" })).toBeTruthy();
    const main = within(screen.getByRole("main"));
    const headings = main.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings).toEqual([
      "Connection",
      "Appearance",
      "Alerts",
      "Devices",
      "First-run guide",
      "Privacy",
      "About",
    ]);
    // The header no longer links the Connection screen: Settings does.
    expect(card("Connection").getByRole("link", { name: "Change the connection" }).getAttribute("href")).toBe(
      "/connection",
    );
    expect(card("Appearance").getByRole("radio", { name: "Dark" })).toBeTruthy();
    expect(card("Alerts").getByRole("link", { name: "Live" }).getAttribute("href")).toBe("/live");
    const list = within(await screen.findByRole("list", { name: "Paired devices" }));
    expect(list.getAllByRole("listitem")).toHaveLength(3);
    expect(card("Devices").getByRole("link", { name: "Open Devices" }).getAttribute("href")).toBe("/devices");
    expect(card("Privacy").getByText(/Nothing is sent anywhere except to the Veyltrace server/)).toBeTruthy();
    expect(card("Privacy").queryByRole("button", { name: /Open folder/ })).toBeNull();
    // Nothing saved in this browser (it uses the page's own server): nothing to forget.
    expect(card("Privacy").queryByRole("button", { name: "Forget this connection…" })).toBeNull();
    expect(await card("About").findByText(`Veyltrace ${health.version}`)).toBeTruthy();
    expect(card("About").getByText("Apache License 2.0")).toBeTruthy();
    const docs = card("About").getByRole("link", { name: /^Documentation/ });
    expect(docs.getAttribute("target")).toBe("_blank");
    expect(docs.getAttribute("rel")).toBe("noreferrer");
  });

  it("says who may manage devices when the server answers 403", async () => {
    stubGateway({ "/devices": answer(403, { error: { code: "admin_required", message: "admin only" } }) });
    renderAt("/settings");
    expect(
      await card("Devices").findByText(
        "Only the computer that runs Veyltrace, or an admin device, can manage devices.",
      ),
    ).toBeTruthy();
  });

  it("opens the setup guide again", async () => {
    stubGateway({ "/devices": devices });
    renderAt("/settings");
    expect(loadOnboarded()).toBe(true);
    fireEvent.click(await screen.findByRole("button", { name: "Open the setup guide again" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Welcome to Veyltrace" })).toBeTruthy();
    expect(loadOnboarded()).toBe(false);
  });
});

describe("Settings in the desktop app", () => {
  it("shows the version, checks for updates through the shell and opens its folders", () => {
    Reflect.set(window, "__VEYLTRACE_SHELL__", SHELL);
    stubGateway({ "/devices": devices });
    renderAt("/settings");
    const updates = card("Updates");
    expect(updates.getByText("1.1.0")).toBeTruthy();
    expect(updates.getByText("Off: the app checks only when you ask")).toBeTruthy();
    fireEvent.click(updates.getByRole("button", { name: "Check for updates…" }));
    // The Updates window follows the theme on screen (no choice saved, no dark system setting here).
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/updates?theme=light");
    const privacy = card("Privacy");
    expect(privacy.getByText(SHELL.logsDir)).toBeTruthy();
    fireEvent.click(privacy.getByRole("button", { name: "Open folder: Logs" }));
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/open-logs");
    fireEvent.click(privacy.getByRole("button", { name: /^Open folder: Data/ }));
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/open-data");
    fireEvent.click(privacy.getByRole("button", { name: "Open folder: Settings files" }));
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/open-config");
    expect(privacy.getByText(/looks for updates only when you click Check for updates/)).toBeTruthy();
    expect(privacy.queryByRole("button", { name: "Forget this connection…" })).toBeNull();
    // The desktop app keeps no device token or pinned certificate of its own.
    expect(privacy.getByText(/the engine's address, and a token only if you entered one/)).toBeTruthy();
    expect(privacy.queryByText(/certificate it pinned/)).toBeNull();
    expect(card("About").getByText("Veyltrace 1.1.0")).toBeTruthy();
  });

  it("says when updates are off in this build, with no button", () => {
    Reflect.set(window, "__VEYLTRACE_SHELL__", { ...SHELL, updates: "off" });
    stubGateway({ "/devices": devices });
    renderAt("/settings");
    const updates = card("Updates");
    expect(updates.getByText("Updates are off in this build.")).toBeTruthy();
    expect(updates.queryByRole("button")).toBeNull();
    expect(updates.queryByText(/Automatic check/)).toBeNull();
    expect(card("Privacy").getByText(/This build never looks for updates\./)).toBeTruthy();
  });

  it("shows the automatic check as the shell last said, after its event or a return to the window", () => {
    // Before: Settings read the shell's facts once, so turning the automatic check on in the
    // Updates window left "Off" on screen until the page was reloaded.
    Reflect.set(window, "__VEYLTRACE_SHELL__", SHELL);
    stubGateway({ "/devices": devices });
    renderAt("/settings");
    expect(card("Updates").getByText("Off: the app checks only when you ask")).toBeTruthy();
    // The shell's refresh script (pages.rs bridge_refresh_script): new facts, then its event.
    Reflect.set(window, "__VEYLTRACE_SHELL__", Object.freeze({ ...SHELL, autoCheck: true }));
    act(() => {
      window.dispatchEvent(new Event("veyltrace-shell"));
    });
    expect(card("Updates").getByText("On: the app checks once at each start")).toBeTruthy();
    // A change the page heard no event for shows when the window gets the focus back.
    Reflect.set(window, "__VEYLTRACE_SHELL__", Object.freeze({ ...SHELL, autoCheck: false }));
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(card("Updates").getByText("Off: the app checks only when you ask")).toBeTruthy();
  });
});

describe("Settings in the phone app", () => {
  const watch = {
    enabled: false,
    background: false,
    state: "off",
    notifications: "prompt",
    background_supported: true,
    last_alert: null,
  };

  it("shows the phone alerts, and forgets the connection only after a confirmation", async () => {
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    const saved = { origin: LAN, token: "dev-token", pin: PIN };
    saveConnection(saved);
    setConnection(saved);
    stubGateway({
      "/__veyltrace/watch": watch,
      "/devices": answer(403, { error: { code: "admin_required", message: "admin only" } }),
    });
    renderAt("/settings");
    expect(await screen.findByRole("heading", { level: 3, name: "Phone alerts" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 3, name: "Updates" })).toBeNull();
    const privacy = card("Privacy");
    expect(privacy.getByText(/in the app's private storage on this phone/)).toBeTruthy();
    fireEvent.click(privacy.getByRole("button", { name: "Forget this connection…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Forget this connection?" }));
    expect(dialog.getByText(new RegExp(LAN.replace(/\./g, "\\.")))).toBeTruthy();
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(loadConnection()).toEqual(saved);

    fireEvent.click(privacy.getByRole("button", { name: "Forget this connection…" }));
    const again = within(await screen.findByRole("dialog", { name: "Forget this connection?" }));
    fireEvent.click(again.getByRole("button", { name: "Forget connection" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Connection" })).toBeTruthy();
    expect(loadConnection()).toEqual({ origin: "", token: "", pin: "" });
  });

  it("asks an unpaired phone to pair before listing devices, without asking any server", () => {
    Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform: "android" });
    const calls = stubGateway({ "/__veyltrace/watch": watch });
    renderAt("/settings");
    expect(card("Devices").getByRole("link", { name: "Connection" }).getAttribute("href")).toBe(
      "/connection",
    );
    expect(calls.some((c) => c.url.pathname === "/api/v1/devices")).toBe(false);
  });
});

describe("renaming a device", () => {
  it("cleans a name as the gateway does", () => {
    expect(cleanDeviceName("  Kitchen\n\ttablet\u0000 ")).toBe("Kitchen tablet");
    expect(cleanDeviceName(" \t ")).toBe("");
    expect(Array.from(cleanDeviceName("é".repeat(100)))).toHaveLength(64);
  });

  it("renames from the Devices page after a dialog that names the device", async () => {
    let listed = devices;
    const calls = stubGateway({
      "/devices": () => listed,
      "/devices/0a1b2c3d4e5f6071/rename": () => {
        listed = { ...devices, items: [device({ name: "Kitchen tablet" }), ...devices.items.slice(1)] };
        return listed.items[0];
      },
    });
    renderAt("/devices");
    const table = within(await screen.findByRole("table", { name: "Paired devices" }));
    // The v1.0 token has no name of its own.
    expect(table.queryByRole("button", { name: "Rename Token paired before v1.1" })).toBeNull();
    const opener = table.getByRole("button", { name: "Rename Pixel 8" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = within(await screen.findByRole("dialog", { name: "Rename Pixel 8" }));
    const field = dialog.getByRole("textbox", { name: "New name" });
    expect(field).toHaveProperty("value", "Pixel 8");
    expect(field.getAttribute("maxLength")).toBe("64");
    const save = dialog.getByRole("button", { name: "Save name" });
    expect(save).toHaveProperty("disabled", true); // unchanged
    fireEvent.change(field, { target: { value: "   " } });
    expect(save).toHaveProperty("disabled", true);
    expect(dialog.getByText("Type a name with at least one letter or digit.")).toBeTruthy();
    fireEvent.change(field, { target: { value: "Work  PC" } });
    expect(dialog.getByText(/Another device is already called Work PC/)).toBeTruthy();
    fireEvent.change(field, { target: { value: " Kitchen   tablet " } });
    fireEvent.click(save);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    const post = present(calls.find((c) => c.method === "POST"));
    expect(post.url.pathname).toBe("/api/v1/devices/0a1b2c3d4e5f6071/rename");
    expect(JSON.parse(present(post.body))).toEqual({ name: "Kitchen tablet" });
    expect(await table.findByRole("rowheader", { name: /^Kitchen tablet/ })).toBeTruthy();
    // Focus goes back to the button that opened the dialog.
    expect(document.activeElement).toBe(opener);
  });

  it("keeps the dialog open with the reason when the rename fails", async () => {
    stubGateway({
      "/devices": devices,
      "/devices/0a1b2c3d4e5f6071/rename": answer(500, {
        error: { code: "rename_failed", message: "the device keeps its old name" },
      }),
    });
    renderAt("/devices");
    fireEvent.click(await screen.findByRole("button", { name: "Rename Pixel 8" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Rename Pixel 8" }));
    fireEvent.change(dialog.getByRole("textbox", { name: "New name" }), { target: { value: "Tablet" } });
    fireEvent.click(dialog.getByRole("button", { name: "Save name" }));
    expect(
      await dialog.findByText("Could not rename the device: the device keeps its old name."),
    ).toBeTruthy();
  });

  it("renames from Settings too, and revokes from there", async () => {
    const calls = stubGateway({
      "/devices": devices,
      "/devices/0a1b2c3d4e5f6071/rename": device({ name: "Tablet" }),
      "/devices/0a1b2c3d4e5f6071/revoke": device({}),
    });
    renderAt("/settings");
    const list = within(await screen.findByRole("list", { name: "Paired devices" }));
    fireEvent.click(list.getByRole("button", { name: "Rename Pixel 8" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Rename Pixel 8" }));
    fireEvent.change(dialog.getByRole("textbox", { name: "New name" }), { target: { value: "Tablet" } });
    fireEvent.click(dialog.getByRole("button", { name: "Save name" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    fireEvent.click(list.getByRole("button", { name: "Revoke Pixel 8" }));
    const revoke = within(await screen.findByRole("dialog", { name: "Revoke Pixel 8?" }));
    fireEvent.click(revoke.getByRole("button", { name: "Revoke Pixel 8" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(calls.filter((c) => c.method === "POST").map((c) => c.url.pathname)).toEqual([
      "/api/v1/devices/0a1b2c3d4e5f6071/rename",
      "/api/v1/devices/0a1b2c3d4e5f6071/revoke",
    ]);
  });
});
