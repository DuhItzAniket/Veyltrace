// One QR scan in the phone app, around the scanner's windowed mode (src/scanner.ts). In that mode
// the camera shows *behind* the webview, so the page must be see-through: a class on <html> clears the
// backgrounds and hides the app, and the Connection screen draws its own viewfinder and Cancel
// button above it. (The full-screen mode put the camera on top of the webview with no way out:
// Android Back only moved the webview's history underneath.) A history entry is pushed while the
// scan runs, so Android Back pops it and cancels the scan; the class and the entry always go when the
// scan ends, however it ends.

/** On <html> while a scan runs (styles.css makes the page transparent and hides #root). */
export const SCANNING_CLASS = "qr-scanning";

const MARK = "veyltraceScan";
const LEAVE_MS = 500; // a priori: a same-document Back answers well within this; never wait longer

export interface ScanSession {
  /** Ask the plugin to stop scanning; the pending scan then rejects. */
  cancel: () => void;
  /** Restore the page and drop the scan's history entry (if Back has not already). Idempotent. */
  end: () => Promise<void>;
}

function ownsEntry(): boolean {
  const state: unknown = window.history.state;
  return typeof state === "object" && state !== null && MARK in state;
}

/** Go back past the scan's entry and wait until the browser has done so. */
function leaveEntry(): Promise<void> {
  return new Promise((resolve) => {
    const done = () => {
      window.removeEventListener("popstate", done);
      window.clearTimeout(timer);
      resolve();
    };
    const timer = window.setTimeout(done, LEAVE_MS);
    window.addEventListener("popstate", done);
    window.history.back();
  });
}

/** Make the page see-through and wire Back to `cancelScan`, for one scan. */
export function startScanSession(cancelScan: () => Promise<void>): ScanSession {
  document.documentElement.classList.add(SCANNING_CLASS);
  // Keep the router's own state (React Router keeps its index there) and mark the entry as ours.
  const base: unknown = window.history.state;
  window.history.pushState({ ...(typeof base === "object" && base !== null ? base : {}), [MARK]: true }, "");
  let onEntry = true;
  let ended = false;
  const cancel = () => {
    cancelScan().catch(() => undefined); // no scan left to cancel: nothing to do
  };
  const onPop = () => {
    onEntry = false; // Back already left the entry
    cancel();
  };
  window.addEventListener("popstate", onPop);
  return {
    cancel,
    end: async () => {
      if (ended) return;
      ended = true;
      window.removeEventListener("popstate", onPop);
      document.documentElement.classList.remove(SCANNING_CLASS);
      if (onEntry && ownsEntry()) await leaveEntry();
    },
  };
}
