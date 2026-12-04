// Getting a text file such as card.md off the device (docs/06 §5.2 h). A browser and the desktop app
// save a file. The phone apps' webviews have no download handler, so there a download went nowhere
// without a word (v1.0 Android audit AND-02); the console offers the system share sheet instead when
// the webview has the Web Share API, and otherwise shows the text with a Copy button.
import { pageHasNoGateway } from "./api";

/** Where the console runs: the page's address and the browser's user agent. */
export interface Place {
  protocol: string;
  hostname: string;
  userAgent: string;
}

function here(): Place {
  return {
    protocol: window.location.protocol,
    hostname: window.location.hostname,
    userAgent: window.navigator.userAgent,
  };
}

/** The user agent of an Android WebView (as opposed to Chrome) carries "; wv)". */
const ANDROID_WEBVIEW = /;\s*wv\)/;

/**
 * True where `<a download>` saves a file: a browser, or the desktop app, whose window shows the
 * console from the engine's own address. False in the phone apps, which show the bundled console
 * from the webview's own origin (api.ts pageHasNoGateway), and in any other Android WebView: neither
 * has a download handler.
 */
export function canSaveFiles(place: Place = here()): boolean {
  return !pageHasNoGateway(place) && !ANDROID_WEBVIEW.test(place.userAgent);
}

/** Save `text` as a file named `name` (a browser download), as the console always has. */
export function saveFile(name: string, text: string, type: string): void {
  const href = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.click();
  URL.revokeObjectURL(href);
}

/** The parts of `navigator` used here. Any of them may be missing: Android's WebView has no share. */
export interface DeviceApis {
  share?: (data: ShareData) => Promise<void>;
  canShare?: (data: ShareData) => boolean;
  clipboard?: { writeText?: (text: string) => Promise<void> };
}

function device(): DeviceApis {
  return window.navigator;
}

/** True when the system share sheet can be offered (the Web Share API). */
export function canShare(apis: DeviceApis = device()): boolean {
  return apis.share !== undefined;
}

/** "shared"; "cancelled" when the person closed the share sheet; "failed" when it did not open. */
export type ShareResult = "shared" | "cancelled" | "failed";

function named(error: unknown, name: string): boolean {
  return typeof error === "object" && error !== null && "name" in error && error.name === name;
}

/**
 * Offer `text` to the system share sheet: as a file when the device shares files of this type (iOS
 * does; Chrome on Android shares no Markdown files), else as text.
 */
export async function shareText(
  name: string,
  text: string,
  type: string,
  apis: DeviceApis = device(),
): Promise<ShareResult> {
  if (apis.share === undefined) return "failed";
  const file = new File([text], name, { type });
  const data: ShareData =
    apis.canShare?.({ files: [file] }) === true ? { files: [file], title: name } : { title: name, text };
  try {
    await apis.share(data);
    return "shared";
  } catch (error) {
    return named(error, "AbortError") ? "cancelled" : "failed";
  }
}

/**
 * The copy command on a selected, hidden textarea: deprecated, but the one copy that works in the
 * Android WebViews whose Clipboard API refuses to write. Focus goes back where it was.
 */
function copyWithCommand(text: string): boolean {
  const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "0";
  area.style.opacity = "0";
  document.body.append(area);
  area.focus({ preventScroll: true });
  area.select();
  try {
    // eslint-disable-next-line @typescript-eslint/no-deprecated -- the fallback named above, when the Clipboard API refuses
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    area.remove();
    before?.focus({ preventScroll: true });
  }
}

/** Put `text` on the clipboard: the Clipboard API, else the copy command. True when either worked. */
export async function copyText(text: string, apis: DeviceApis = device()): Promise<boolean> {
  const clipboard = apis.clipboard;
  if (clipboard?.writeText !== undefined) {
    try {
      await clipboard.writeText(text);
      return true;
    } catch {
      // Refused (no permission, or the page lost the focus): try the copy command.
    }
  }
  return copyWithCommand(text);
}
