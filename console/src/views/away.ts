// Whether the gateway is away: the offline banner (Offline.tsx) is up because a request got no
// answer. A part with no data yet then says it waits for the server (ui.tsx `Skeleton`) instead of
// showing loading bars that never end (v1.0.1 final review). A tiny store, not React state, because
// the banner and the parts sit in different branches of the page.
import { useSyncExternalStore } from "react";

let away = false;
const listeners = new Set<() => void>();

/** Set by the offline banner only. */
export function setGatewayAway(value: boolean): void {
  if (away === value) return;
  away = value;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** True while the offline banner says the gateway gives no answer. */
export function useGatewayAway(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => away,
    () => false,
  );
}
