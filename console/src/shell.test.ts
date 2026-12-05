// The desktop shell bridge (shell.ts): actions go to the shell's host, and the Updates window gets
// the theme on screen so it does not open white over a dark console.
import { type MockInstance, afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { navigation, shellAction } from "./shell";
import { applyTheme } from "./theme";

const SHELL = {
  version: "1.1.0",
  updates: "on",
  autoCheck: false,
  dataDir: "C:/data",
  configDir: "C:/config",
  logsDir: "C:/logs",
  lan: false,
};

/** A stand-in for the operating system's light or dark setting. */
function systemDark(dark: boolean): void {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: dark && query === "(prefers-color-scheme: dark)",
    media: query,
  }));
}

describe("shellAction", () => {
  let go: MockInstance<(href: string) => void>;
  beforeEach(() => {
    go = vi.spyOn(navigation, "go").mockImplementation(() => undefined);
  });
  afterEach(() => {
    go.mockRestore();
    Reflect.deleteProperty(window, "__VEYLTRACE_SHELL__");
    vi.unstubAllGlobals();
    applyTheme("system", false);
    window.localStorage.clear();
  });

  it("does nothing and says so without a desktop shell", () => {
    expect(shellAction("updates")).toBe(false);
    expect(go).not.toHaveBeenCalled();
  });

  it("sends the theme on screen with the updates action only", () => {
    Reflect.set(window, "__VEYLTRACE_SHELL__", SHELL);
    applyTheme("dark", false);
    expect(shellAction("updates")).toBe(true);
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/updates?theme=dark");
    applyTheme("light", false);
    shellAction("updates");
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/updates?theme=light");
    shellAction("open-logs");
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/open-logs");
  });

  it("resolves the system choice to the operating system's setting", () => {
    Reflect.set(window, "__VEYLTRACE_SHELL__", SHELL);
    applyTheme("system", false);
    systemDark(true);
    shellAction("updates");
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/updates?theme=dark");
    systemDark(false);
    shellAction("updates");
    expect(go).toHaveBeenLastCalledWith("http://shell-action.invalid/updates?theme=light");
  });
});
