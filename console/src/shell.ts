// What the desktop app's shell tells the console, and how the console asks it for something (#685,
// Phase 3). The desktop app grants web content no IPC (apps/veyltrace AGENTS.md rule 2), so:
// - the shell names a few facts in `window.__VEYLTRACE_SHELL__` through an initialization script of
//   the main window (data only, rendered with textContent, never as HTML);
// - the console asks for a shell action by navigating to `http://shell-action.invalid/<name>`, which
//   the main window's navigation handler runs and cancels (`.invalid` never resolves, RFC 2606), as
//   the shell's own pages do (src-tauri/src/desktop/pages.rs).
// The Updates window takes the console's theme (`?theme=light|dark`, the theme on screen now), so it
// does not open white over a dark console (audit "Visual appeal" 7; pages.rs `console_request_of`).
// In a browser and in the phone apps there is no such shell: `shellInfo()` is null and
// `shellAction()` does nothing and says so.

import { resolvedTheme } from "./theme";

/** What the desktop shell says about itself. */
export interface ShellInfo {
  /** The app's version, e.g. "1.1.0". */
  version: string;
  /**
   * "on" when this build can update itself (it was built with the updater signing key), "off"
   * otherwise: a development build, or a release built without the key.
   */
  updates: "on" | "off";
  /** True when the person allowed a check for updates at every start (off by default: NFR-6). */
  autoCheck: boolean;
  /** Folders on this computer, for Settings and the first-run guide (absolute paths). */
  dataDir: string;
  configDir: string;
  logsDir: string;
  /** True while the engine also listens on the local network (phones). */
  lan: boolean;
}

/** Actions the console may ask the desktop shell for. */
export type ShellAction =
  /** Open the Updates window (check now, install, the automatic-check switch). */
  | "updates"
  /** Listen on the local network and open the Devices page's pairing panel (as Engine > Pair a phone…). */
  | "lan-on-pair"
  /** Open a folder in the file manager. */
  | "open-data"
  | "open-config"
  | "open-logs"
  /** Restart the engine (after a configuration change). */
  | "restart-engine";

export const SHELL_ACTION_HOST = "shell-action.invalid";

/** Actions whose shell window follows the console's theme (pages.rs accepts `theme` on these). */
const THEMED: ReadonlySet<ShellAction> = new Set<ShellAction>(["updates"]);

function str(raw: object, key: string): string | null {
  const value: unknown = Reflect.get(raw, key);
  return typeof value === "string" ? value : null;
}

/** The desktop shell's facts, or null in a browser, in the phone apps and in an older desktop app. */
export function shellInfo(): ShellInfo | null {
  const raw: unknown = Reflect.get(window, "__VEYLTRACE_SHELL__");
  if (typeof raw !== "object" || raw === null) return null;
  const version = str(raw, "version");
  const updates = str(raw, "updates");
  const dataDir = str(raw, "dataDir");
  const configDir = str(raw, "configDir");
  const logsDir = str(raw, "logsDir");
  const autoCheck: unknown = Reflect.get(raw, "autoCheck");
  const lan: unknown = Reflect.get(raw, "lan");
  if (version === null || (updates !== "on" && updates !== "off")) return null;
  if (dataDir === null || configDir === null || logsDir === null) return null;
  return {
    version,
    updates,
    autoCheck: autoCheck === true,
    dataDir,
    configDir,
    logsDir,
    lan: lan === true,
  };
}

/** How the console leaves the page for a shell action; replaced in tests. */
export const navigation = {
  go(href: string): void {
    window.location.assign(href);
  },
};

/**
 * Asks the desktop shell for `action`. Returns false (and does nothing) where there is no desktop
 * shell, so callers can show another way (a command to run, a page in the docs).
 */
export function shellAction(action: ShellAction): boolean {
  if (shellInfo() === null) return false;
  const query = THEMED.has(action) ? `?theme=${resolvedTheme()}` : "";
  navigation.go(`http://${SHELL_ACTION_HOST}/${action}${query}`);
  return true;
}
