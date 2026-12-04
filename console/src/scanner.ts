// The phone app's QR scanner, behind one small interface (ADR 20261204-ak-connections-and-security).
// Android uses the app's own "veyltrace-scanner" plugin (zxing-cpp on CameraX, so nothing talks to
// Google); iOS keeps the Tauri barcode plugin, which is not in the Android build. Both scan in
// windowed mode: the camera shows behind the webview, under the Connection screen's own overlay.
// Every import is lazy: the web build and the desktop app never load a scanner.
import { phoneLink } from "./api";

/** The camera permission as the platform reports it. */
export type CameraPermission = "granted" | "denied" | "prompt" | "prompt-with-rationale";

const ANDROID_PLUGIN = "veyltrace-scanner";

const PERMISSIONS: readonly CameraPermission[] = ["granted", "denied", "prompt", "prompt-with-rationale"];

interface Backend {
  permission: () => Promise<CameraPermission>;
  scan: () => Promise<string>;
  cancel: () => Promise<void>;
}

function asPermission(value: unknown): CameraPermission {
  // Anything the plugin does not name is treated as a refusal, never as a grant.
  return PERMISSIONS.find((p) => p === value) ?? "denied";
}

async function android(): Promise<Backend> {
  const core = await import("@tauri-apps/api/core");
  return {
    permission: async () => {
      const state: unknown = await core.requestPermissions(ANDROID_PLUGIN);
      return asPermission(
        typeof state === "object" && state !== null && "camera" in state ? state.camera : undefined,
      );
    },
    scan: async () => {
      const result: unknown = await core.invoke(`plugin:${ANDROID_PLUGIN}|scan`, { windowed: true });
      const content =
        typeof result === "object" && result !== null && "content" in result ? result.content : undefined;
      if (typeof content !== "string") throw new Error("The scanner returned no text.");
      return content;
    },
    cancel: () => core.invoke(`plugin:${ANDROID_PLUGIN}|cancel`),
  };
}

async function ios(): Promise<Backend> {
  const plugin = await import("@tauri-apps/plugin-barcode-scanner");
  return {
    permission: async () => asPermission(await plugin.requestPermissions()),
    scan: async () => (await plugin.scan({ formats: [plugin.Format.QRCode], windowed: true })).content,
    cancel: () => plugin.cancel(),
  };
}

// The backend loaded for each platform, kept so that cancelScan reaches the plugin at once (no
// import to wait for) when the screen goes away mid-scan.
const loaded = new Map<"android" | "ios", Backend>();

async function backend(): Promise<Backend> {
  const platform = phoneLink()?.platform === "android" ? "android" : "ios";
  const known = loaded.get(platform);
  if (known !== undefined) return known;
  const made = platform === "android" ? await android() : await ios();
  loaded.set(platform, made);
  return made;
}

/** Ask for the camera (the system prompt shows if the person has not answered yet). */
export async function requestCameraPermission(): Promise<CameraPermission> {
  return (await backend()).permission();
}

/** Scan one QR code and return its text. Rejects with a message containing "cancel" when cancelled. */
export async function scanQr(): Promise<string> {
  return (await backend()).scan();
}

/** Stop the running scan; the pending `scanQr` then rejects. */
export function cancelScan(): Promise<void> {
  const platform = phoneLink()?.platform === "android" ? "android" : "ios";
  const known = loaded.get(platform);
  return known !== undefined ? known.cancel() : backend().then((b) => b.cancel());
}
