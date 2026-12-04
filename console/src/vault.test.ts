// The Android app's token vault (vault.ts; audit AND-16): the token goes to the "veyltrace-vault"
// plugin and never to localStorage, an older localStorage token is moved there once, a vault that
// fails or does not answer never keeps the app from starting, and nothing changes elsewhere.
import { afterEach, describe, expect, it, vi } from "vitest";

import { connection, setConnection } from "./api";
import { loadConnection, saveConnection } from "./connection";
import { VAULT_START_TIMEOUT_MS, resetVaultForTests, startVault, vaultActive, vaultIdle } from "./vault";

const core = vi.hoisted(() => ({
  invoke: vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>(),
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: core.invoke }));

const KEY = "veyltrace.connection";
const LAN = "https://192.168.1.4:8443";
const PIN = "ab12cd34ef560718293a4b5c6d7e8f90ab12cd34ef560718293a4b5c6d7e8f90";

function setPlatform(platform: "android" | "ios"): void {
  Reflect.set(window, "__VEYLTRACE_LINK__", { port: 47123, key: "link-key", platform });
}

/** The plugin, as a map from command to answer; `held` holds the token the vault keeps. */
function fakeVault(start: string | null = null) {
  const state = { held: start };
  core.invoke.mockImplementation((cmd, args) => {
    if (cmd === "plugin:veyltrace-vault|load") return Promise.resolve({ token: state.held });
    if (cmd === "plugin:veyltrace-vault|save") {
      const token = (args as { token: string }).token;
      state.held = token;
      return Promise.resolve(null);
    }
    if (cmd === "plugin:veyltrace-vault|clear") {
      state.held = null;
      return Promise.resolve(null);
    }
    return Promise.reject(new Error(`unexpected ${cmd}`));
  });
  return state;
}

function stored(): unknown {
  const raw = window.localStorage.getItem(KEY);
  return raw === null ? null : JSON.parse(raw);
}

afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(window, "__VEYLTRACE_LINK__");
  resetVaultForTests();
  setConnection({ origin: "", token: "", pin: "" });
  core.invoke.mockReset();
});

describe("vault in a browser, the desktop app and iOS", () => {
  it("does nothing and leaves the token in localStorage, as before", async () => {
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, token: "t0k", pin: PIN }));
    await startVault();
    expect(vaultActive()).toBe(false);
    expect(core.invoke).not.toHaveBeenCalled();
    expect(loadConnection()).toEqual({ origin: LAN, token: "t0k", pin: PIN });
    saveConnection({ origin: LAN, token: "new", pin: PIN });
    expect(stored()).toEqual({ origin: LAN, token: "new", pin: PIN });
  });

  it("does nothing in the iOS app (Keychain storage is a follow-up)", async () => {
    setPlatform("ios");
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, token: "t0k", pin: PIN }));
    await startVault();
    expect(vaultActive()).toBe(false);
    expect(core.invoke).not.toHaveBeenCalled();
    expect(loadConnection().token).toBe("t0k");
  });
});

describe("vault in the Android app", () => {
  it("loads the token from the vault before the first request, and keeps it out of localStorage", async () => {
    setPlatform("android");
    fakeVault("vault-token");
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, pin: PIN }));
    await startVault();
    expect(vaultActive()).toBe(true);
    expect(core.invoke).toHaveBeenCalledWith("plugin:veyltrace-vault|load", undefined);
    expect(connection()).toEqual({ origin: LAN, token: "vault-token", pin: PIN });
    expect(loadConnection()).toEqual({ origin: LAN, token: "vault-token", pin: PIN });
    expect(stored()).toEqual({ origin: LAN, pin: PIN });
  });

  it("saves a new token in the vault and clears it on Forget, in order, never in localStorage", async () => {
    setPlatform("android");
    const vault = fakeVault();
    await startVault();
    expect(connection().token).toBe("");
    saveConnection({ origin: LAN, token: "paired-token", pin: PIN });
    expect(stored()).toEqual({ origin: LAN, pin: PIN });
    expect(window.localStorage.getItem(KEY)).not.toContain("paired-token");
    expect(loadConnection()).toEqual({ origin: LAN, token: "paired-token", pin: PIN });
    saveConnection({ origin: LAN, token: "paired-token", pin: PIN }); // unchanged: no second save
    saveConnection({ origin: "", token: "", pin: "" });
    await vaultIdle();
    expect(core.invoke.mock.calls.map((c) => c[0])).toEqual([
      "plugin:veyltrace-vault|load",
      "plugin:veyltrace-vault|save",
      "plugin:veyltrace-vault|clear",
    ]);
    expect(core.invoke).toHaveBeenCalledWith("plugin:veyltrace-vault|save", { token: "paired-token" });
    expect(vault.held).toBeNull();
    expect(window.localStorage.getItem(KEY)).toBeNull();
  });

  it("moves a token from localStorage into the vault once, then removes it there", async () => {
    setPlatform("android");
    const vault = fakeVault();
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, token: "old-token", pin: PIN }));
    await startVault();
    expect(vault.held).toBe("old-token");
    expect(stored()).toEqual({ origin: LAN, pin: PIN });
    expect(connection()).toEqual({ origin: LAN, token: "old-token", pin: PIN });

    // The next start finds it in the vault only, and saves nothing.
    resetVaultForTests();
    core.invoke.mockClear();
    await startVault();
    expect(connection()).toEqual({ origin: LAN, token: "old-token", pin: PIN });
    expect(core.invoke.mock.calls.map((c) => c[0])).toEqual(["plugin:veyltrace-vault|load"]);
  });

  it("keeps an older token in localStorage when the vault cannot take it, and tries again later", async () => {
    setPlatform("android");
    core.invoke.mockImplementation((cmd) =>
      cmd.endsWith("|load") ? Promise.resolve({ token: null }) : Promise.reject(new Error("keystore")),
    );
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, token: "old-token", pin: PIN }));
    await startVault();
    expect(connection().token).toBe("old-token"); // still paired this time
    expect(stored()).toEqual({ origin: LAN, token: "old-token", pin: PIN });
  });

  it("starts as not paired when the vault fails, and a pairing still reaches it", async () => {
    setPlatform("android");
    core.invoke.mockRejectedValueOnce(new Error("the key was invalidated"));
    await startVault();
    expect(vaultActive()).toBe(true);
    expect(connection()).toEqual({ origin: "", token: "", pin: "" });
    const vault = fakeVault();
    saveConnection({ origin: LAN, token: "fresh", pin: PIN });
    await vaultIdle();
    expect(vault.held).toBe("fresh");
    expect(stored()).toEqual({ origin: LAN, pin: PIN });
  });

  it("reads an empty or odd answer as no token", async () => {
    setPlatform("android");
    core.invoke.mockResolvedValueOnce({ token: 42 });
    await startVault();
    expect(connection().token).toBe("");
  });

  it("never waits longer than its time limit: the app then starts as not paired", async () => {
    vi.useFakeTimers();
    setPlatform("android");
    core.invoke.mockReturnValue(new Promise<never>(() => undefined)); // the plugin never answers
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, pin: PIN }));
    let started = false;
    const start = startVault().then(() => {
      started = true;
    });
    await vi.advanceTimersByTimeAsync(VAULT_START_TIMEOUT_MS - 1);
    expect(started).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await start;
    expect(started).toBe(true);
    expect(vaultActive()).toBe(true);
    expect(connection()).toEqual({ origin: LAN, token: "", pin: PIN });
  });

  it("a load that answers after the time limit never saves the old token over a newer one", async () => {
    vi.useFakeTimers();
    setPlatform("android");
    window.localStorage.setItem(KEY, JSON.stringify({ origin: LAN, token: "old", pin: PIN }));
    const vault = fakeVault(null);
    let answer: (value: unknown) => void = () => undefined;
    core.invoke.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    const start = startVault();
    await vi.advanceTimersByTimeAsync(VAULT_START_TIMEOUT_MS);
    await start;
    saveConnection({ origin: LAN, token: "new", pin: PIN }); // paired again meanwhile
    await vaultIdle();
    answer({ token: null }); // the late load answers now
    await vi.advanceTimersByTimeAsync(1);
    expect(vault.held).toBe("new");
    expect(core.invoke).not.toHaveBeenCalledWith("plugin:veyltrace-vault|save", { token: "old" });
  });

  it("after a late start, Forget still clears the vault", async () => {
    vi.useFakeTimers();
    setPlatform("android");
    core.invoke.mockReturnValueOnce(new Promise<never>(() => undefined));
    const start = startVault();
    await vi.advanceTimersByTimeAsync(VAULT_START_TIMEOUT_MS);
    await start;
    core.invoke.mockResolvedValue(null);
    saveConnection({ origin: "", token: "", pin: "" }); // the same empty token, but the vault may hold one
    await vaultIdle();
    expect(core.invoke).toHaveBeenLastCalledWith("plugin:veyltrace-vault|clear", undefined);
  });
});
