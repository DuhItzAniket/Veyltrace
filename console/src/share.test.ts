// Getting card.md off the device (docs/06 §5.2 h, share.ts): where a download works, and the share
// and copy fallbacks of the phone apps, whose webviews cannot save a file (v1.0 Android audit AND-02).
import { afterEach, describe, expect, it, vi } from "vitest";

import { type DeviceApis, canSaveFiles, canShare, copyText, shareText } from "./share";

const CHROME =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36";
const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 15; moto g35 5G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36";
const ANDROID_WEBVIEW =
  "Mozilla/5.0 (Linux; Android 15; moto g35 5G Build/V1UGS35H; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/141.0.0.0 Mobile Safari/537.36";

afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(document, "execCommand"); // jsdom has none; a test may lend one
});

describe("where a download saves a file", () => {
  it("saves in a browser and in the desktop app, which shows the engine's own address", () => {
    expect(canSaveFiles({ protocol: "http:", hostname: "127.0.0.1", userAgent: CHROME })).toBe(true);
    expect(canSaveFiles({ protocol: "https:", hostname: "rca.example.org", userAgent: ANDROID_CHROME })).toBe(
      true,
    );
  });

  it("does not save in the phone apps nor in any other Android WebView", () => {
    // The Android app's bundled console, the iOS app's, and a console in another app's webview.
    expect(canSaveFiles({ protocol: "http:", hostname: "tauri.localhost", userAgent: ANDROID_WEBVIEW })).toBe(
      false,
    );
    expect(canSaveFiles({ protocol: "tauri:", hostname: "localhost", userAgent: "iPhone" })).toBe(false);
    expect(canSaveFiles({ protocol: "http:", hostname: "192.168.0.108", userAgent: ANDROID_WEBVIEW })).toBe(
      false,
    );
  });
});

describe("the share sheet", () => {
  it("is offered only where the Web Share API is", () => {
    expect(canShare({})).toBe(false);
    expect(canShare({ share: () => Promise.resolve() })).toBe(true);
  });

  it("shares a file where the device shares that type, and the text otherwise", async () => {
    const share = vi.fn<(data: ShareData) => Promise<void>>().mockResolvedValue(undefined);
    expect(await shareText("card-x.md", "# card", "text/markdown", { share, canShare: () => true })).toBe(
      "shared",
    );
    expect(share.mock.calls[0]?.[0].files?.[0]?.name).toBe("card-x.md");
    // Chrome on Android shares no Markdown file: the same card as text.
    expect(await shareText("card-x.md", "# card", "text/markdown", { share, canShare: () => false })).toBe(
      "shared",
    );
    expect(share.mock.calls[1]?.[0]).toEqual({ title: "card-x.md", text: "# card" });
  });

  it("tells a closed share sheet from one that did not open", async () => {
    const refuse = (name: string): DeviceApis => ({
      share: () => Promise.reject(new DOMException("no", name)),
    });
    expect(await shareText("a.md", "a", "text/markdown", refuse("AbortError"))).toBe("cancelled");
    expect(await shareText("a.md", "a", "text/markdown", refuse("NotAllowedError"))).toBe("failed");
    expect(await shareText("a.md", "a", "text/markdown", {})).toBe("failed");
  });
});

describe("copying", () => {
  it("uses the Clipboard API when it writes", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    expect(await copyText("# card", { clipboard: { writeText } })).toBe(true);
    expect(writeText).toHaveBeenCalledWith("# card");
  });

  it("falls back to the copy command when the Clipboard API refuses, and gives the focus back", async () => {
    const button = document.createElement("button");
    document.body.append(button);
    button.focus();
    let selected = "";
    const command = vi.fn(() => {
      selected = document.activeElement instanceof HTMLTextAreaElement ? document.activeElement.value : "";
      return true;
    });
    Object.defineProperty(document, "execCommand", { value: command, configurable: true });
    const refused = {
      clipboard: { writeText: () => Promise.reject(new DOMException("no", "NotAllowedError")) },
    };
    expect(await copyText("# card", refused)).toBe(true);
    expect(command).toHaveBeenCalledWith("copy");
    expect(selected).toBe("# card");
    expect(document.activeElement).toBe(button);
    expect(document.querySelector("textarea")).toBeNull();
    command.mockReturnValue(false);
    expect(await copyText("# card", {})).toBe(false);
    button.remove();
  });
});
