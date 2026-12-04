// The phone token's vault in the Android app (ADR 20261205-ak-first-run-help-import-updates, decision
// 2; audit AND-16). The app's own Kotlin plugin "veyltrace-vault" (VaultPlugin.kt) encrypts the token
// with an AES-256-GCM key that the Android Keystore generated and never lets out, and keeps only the
// ciphertext, in the app's private storage. So in the Android app:
//
// - the token is never written to localStorage; the origin and the pin still are (connection.ts);
// - `startVault` loads the token before the first render (main.tsx), with a short time limit, so a
//   plugin that does not answer can never keep the app from starting: it then starts as not paired;
// - a token still in localStorage from an older app is moved into the vault once, then removed there;
// - every later `saveConnection` saves or clears the token in the vault, in order.
//
// In a browser, the desktop app and the iOS app nothing changes: the token stays in localStorage
// (iOS Keychain storage is a follow-up). The in-memory Connection keeps the same shape everywhere.
// The import of Tauri's IPC is lazy, so the web build and the desktop app never load it.
import { phoneLink, setConnection } from "./api";
import {
  loadConnection,
  readStoredConnection,
  setTokenStore,
  writeStoredConnectionWithoutToken,
} from "./connection";

const PLUGIN = "veyltrace-vault";

/** How long the app waits for the vault at start before it starts as not paired (a priori). */
export const VAULT_START_TIMEOUT_MS = 3000;

type Invoke = (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;

let active = false;
// The vault's commands run one after another, in the order the connection changed.
let queue: Promise<void> = Promise.resolve();

async function ipc(): Promise<Invoke> {
  const core = await import("@tauri-apps/api/core");
  return (cmd, args) => core.invoke(`plugin:${PLUGIN}|${cmd}`, args);
}

/** The token in the plugin's `load` answer (`{token: string | null}`), "" for none. */
function tokenOf(answer: unknown): string {
  if (typeof answer !== "object" || answer === null || !("token" in answer)) return "";
  return typeof answer.token === "string" ? answer.token : "";
}

/** True once the Android app keeps the token in its vault (after `startVault`). */
export function vaultActive(): boolean {
  return active;
}

/** Settles when every vault command asked for so far has finished (for tests and shutdown). */
export function vaultIdle(): Promise<void> {
  return queue;
}

/**
 * In the Android app: load the token from the vault (moving one still in localStorage there first),
 * make the vault the token's store, and give the API client the connection with that token. Never
 * rejects and never takes longer than `timeoutMs`: on a failure or a timeout the app starts with the
 * token localStorage still holds, which is none once it has been moved, so it asks to pair again.
 * Elsewhere it does nothing.
 */
export async function startVault(timeoutMs: number = VAULT_START_TIMEOUT_MS): Promise<void> {
  if (phoneLink()?.platform !== "android" || active) return;
  const stored = readStoredConnection();
  let call: Invoke | null = null;
  let expired = false;
  const settle = async (): Promise<{ token: string; moved: boolean }> => {
    call = await ipc();
    const kept = tokenOf(await call("load"));
    // Past the time limit the app has started without this answer: a save now could land after a
    // newer token the person saved meanwhile, so the old token stays in localStorage instead
    // (#685 Phase 3 review).
    if (stored.token === "" || expired) return { token: kept, moved: false };
    // A token from before the vault: it is the one in use, so it replaces whatever the vault holds.
    await call("save", { token: stored.token });
    return { token: stored.token, moved: true };
  };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      expired = true;
      resolve(null);
    }, timeoutMs);
  });
  // A failed or late start keeps what localStorage holds (no token once one has been moved).
  const fallback = { token: stored.token, moved: false, synced: false };
  let outcome: { token: string; moved: boolean; synced: boolean };
  try {
    const settled = await Promise.race([settle(), late]);
    outcome = settled === null ? fallback : { ...settled, synced: true };
  } catch {
    outcome = fallback;
  } finally {
    clearTimeout(timer);
  }
  if (outcome.moved) writeStoredConnectionWithoutToken(stored);
  let token = outcome.token;
  // Whether the vault is known to hold `token`. Not after a failed or late start: the first change
  // then always reaches the vault, even one that keeps the same token (it may hold another or none).
  let synced = outcome.synced;
  active = true;
  setTokenStore({
    token: () => token,
    keep: (next) => {
      if (next === token && synced) return;
      token = next;
      synced = true;
      queue = queue.then(async () => {
        try {
          call ??= await ipc();
          await (next === "" ? call("clear") : call("save", { token: next }));
        } catch {
          // The vault refused: the token lasts until the app closes, then the app asks to pair again.
        }
      });
    },
  });
  setConnection(loadConnection());
}

/** Back to the state before `startVault` (tests only). */
export function resetVaultForTests(): void {
  active = false;
  queue = Promise.resolve();
  setTokenStore(null);
}
