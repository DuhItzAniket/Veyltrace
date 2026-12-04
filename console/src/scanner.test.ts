// The scanner module picks the platform's plugin: Android's own "veyltrace-scanner" through Tauri's
// core IPC, iOS's barcode plugin; and it never reads an unknown answer as a camera grant.
import { afterEach, describe, expect, it, vi } from "vitest";

import { cancelScan, requestCameraPermission, scanQr } from "./scanner";

const core = vi.hoisted(() => ({
  requestPermissions: vi.fn<(plugin: string) => Promise<unknown>>(),
  invoke: vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>(),
}));
vi.mock("@tauri-apps/api/core", () => ({ requestPermissions: core.requestPermissions, invoke: core.invoke }));
const barcode = vi.hoisted(() => ({
  requestPermissions: vi.fn<() => Promise<string>>(),
  scan: vi.fn<(options: unknown) => Promise<{ content: string }>>(),
  cancel: vi.fn<() => Promise<void>>(),
}));
vi.mock("@tauri-apps/plugin-barcode-scanner", () => ({ Format: { QRCode: "QR_CODE" }, ...barcode }));

function setPlatform(platform: "android" | "ios"): void {
  Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform });
}

afterEach(() => {
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  for (const f of [core.requestPermissions, core.invoke, ...Object.values(barcode)]) f.mockReset();
});

describe("scanner on Android", () => {
  it("asks the veyltrace-scanner plugin for the camera and reads its camera field", async () => {
    setPlatform("android");
    core.requestPermissions.mockResolvedValue({ camera: "granted" });
    expect(await requestCameraPermission()).toBe("granted");
    expect(core.requestPermissions).toHaveBeenCalledWith("veyltrace-scanner");
    core.requestPermissions.mockResolvedValue({ camera: "prompt-with-rationale" });
    expect(await requestCameraPermission()).toBe("prompt-with-rationale");
    core.requestPermissions.mockResolvedValue({ camera: "yes please" });
    expect(await requestCameraPermission()).toBe("denied");
    core.requestPermissions.mockResolvedValue("granted"); // not the documented shape
    expect(await requestCameraPermission()).toBe("denied");
    expect(barcode.requestPermissions).not.toHaveBeenCalled();
  });

  it("scans and cancels through the plugin's commands", async () => {
    setPlatform("android");
    core.invoke.mockResolvedValue({ content: "qr text" });
    expect(await scanQr()).toBe("qr text");
    expect(core.invoke).toHaveBeenLastCalledWith("plugin:veyltrace-scanner|scan", { windowed: true });
    core.invoke.mockResolvedValue(undefined);
    await cancelScan();
    expect(core.invoke).toHaveBeenLastCalledWith("plugin:veyltrace-scanner|cancel");
    expect(barcode.scan).not.toHaveBeenCalled();
    expect(barcode.cancel).not.toHaveBeenCalled();
  });

  it("rejects a scan answer without text, and passes a cancellation on", async () => {
    setPlatform("android");
    core.invoke.mockResolvedValue({});
    await expect(scanQr()).rejects.toThrow("The scanner returned no text.");
    core.invoke.mockRejectedValue("Scan cancelled");
    await expect(scanQr()).rejects.toBe("Scan cancelled");
  });
});

describe("scanner on iOS", () => {
  it("keeps the barcode plugin, scanning only QR codes in windowed mode", async () => {
    setPlatform("ios");
    barcode.requestPermissions.mockResolvedValue("granted");
    barcode.scan.mockResolvedValue({ content: "qr text" });
    barcode.cancel.mockResolvedValue(undefined);
    expect(await requestCameraPermission()).toBe("granted");
    expect(await scanQr()).toBe("qr text");
    expect(barcode.scan).toHaveBeenCalledWith({ formats: ["QR_CODE"], windowed: true });
    await cancelScan();
    expect(barcode.cancel).toHaveBeenCalledOnce();
    expect(core.invoke).not.toHaveBeenCalled();
    expect(core.requestPermissions).not.toHaveBeenCalled();
  });
});
