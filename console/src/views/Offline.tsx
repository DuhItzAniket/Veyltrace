// The offline banner (docs/06 §5.1, §5.2). When the gateway stops answering, every page keeps the
// data it last loaded and this banner says so in plain words, with a Retry button and the technical
// detail behind "Details". It follows the app's queries and mutations: a failure that means "no
// answer" (api.ts `isUnreachable`) opens it, and any answer closes it. While it is open it asks
// /health again (at once, then with back-off from 2 to 30 s), and at once when the device comes back
// online ('online'), the window gets the focus ('focus') or the app returns to the foreground
// ('visibilitychange'). It asks through the header chip's own health query, so the chip and the
// banner always agree. When the gateway answers, every query that failed or went stale meanwhile
// loads again. A part that has no data yet says it waits for the server meanwhile (away.ts). Each
// try shows "Checking…" for at least a second, then the time of the last try that found no server,
// so a Retry press never looks ignored (v1.0.1 final review: "Checking…" lasted about 100 ms).
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { GatewayUnreachable, api, isUnreachable } from "../api";
import { setGatewayAway } from "./away";
import { errorDetail } from "./ui";

const PROBE_FIRST_MS = 2_000; // a priori: the first new try soon after a failure
const PROBE_MAX_MS = 30_000; // a priori: then at most twice a minute while the gateway is away
const CHECKING_MIN_MS = 1_000; // a priori: long enough to read; a refused connection fails in ms

/** "14:32:05": the clock time of the last try, with seconds so two tries a minute apart differ. */
export function tryTime(ms: number): string {
  return new Date(ms).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/** When the newest data on screen arrived (ms since the epoch), or null when nothing has loaded. */
export function lastDataAt(client: QueryClient): number | null {
  const times = client
    .getQueryCache()
    .getAll()
    .map((q) => q.state.dataUpdatedAt)
    .filter((t) => t > 0);
  return times.length === 0 ? null : Math.max(...times);
}

/** "14:32" today, "3 Dec, 14:32" on another day: a local clock time for the banner. */
export function dataTime(ms: number, now: number = Date.now()): string {
  const at = new Date(ms);
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  if (at.toDateString() === new Date(now).toDateString()) return time;
  return `${at.toLocaleDateString(undefined, { day: "numeric", month: "short" })}, ${time}`;
}

/** Load again everything on screen that failed, or went stale, while the gateway was away. */
function reload(client: QueryClient): void {
  void client.refetchQueries({
    type: "active",
    predicate: (query) => query.state.status === "error" || query.isStale(),
  });
}

export function OfflineBanner() {
  const client = useQueryClient();
  const [error, setError] = useState<Error | null>(null);
  const [checking, setChecking] = useState(false);
  // When the last try found no server (ms since the epoch), while the banner is up.
  const [failedAt, setFailedAt] = useState<number | null>(null);
  const retry = useRef<() => void>(() => undefined);
  const details = useRef<HTMLDetailsElement>(null);

  // Open Details hangs over the page on a phone: a tap elsewhere or Escape closes it, as it does the
  // health panel.
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      const box = details.current;
      if (box?.open === true && e.target instanceof Node && !box.contains(e.target)) box.open = false;
    };
    const onKey = (e: KeyboardEvent) => {
      const box = details.current;
      if (e.key !== "Escape" || box?.open !== true) return;
      box.open = false;
      box.querySelector("summary")?.focus();
    };
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  useEffect(() => {
    let down = false;
    let stopped = false;
    // A call, so the checks after an await read the flag again (closed while the request was out).
    const closed = () => stopped;
    let probing = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let wait = PROBE_FIRST_MS;
    let tries = 0; // so only the newest try ends "Checking…"

    const schedule = () => {
      clearTimeout(timer);
      timer = setTimeout(() => void probe(), wait);
      wait = Math.min(wait * 2, PROBE_MAX_MS);
    };
    const up = () => {
      if (!down) return;
      down = false;
      clearTimeout(timer);
      setError(null);
      setFailedAt(null);
      setGatewayAway(false);
      // Outside the cache's own notification, which reported this answer.
      setTimeout(() => {
        if (!closed()) reload(client);
      }, 0);
    };
    const fail = (failure: Error) => {
      setError(failure);
      setGatewayAway(true);
      if (down) return; // already asking again
      down = true;
      wait = PROBE_FIRST_MS;
      clearTimeout(timer);
      // Ask /health at once (outside this notification), so the header chip says it too.
      timer = setTimeout(() => void probe(), 0);
    };
    const seen = (failure: unknown) => {
      if (failure === null) up();
      else if (failure instanceof Error && isUnreachable(failure)) fail(failure);
    };
    async function probe(): Promise<void> {
      if (closed() || !down || probing) return;
      probing = true;
      setChecking(true);
      const started = Date.now();
      const mine = ++tries;
      try {
        // Through the header chip's health query: its answer or failure shows there too.
        await client.query({
          queryKey: ["health"],
          queryFn: () => api.health(),
          retry: false,
          staleTime: 0,
        });
        up();
      } catch (failure) {
        if (closed()) return;
        // Any answer, even an error, means the gateway is back: the pages say what went wrong.
        if (isUnreachable(failure)) {
          setFailedAt(Date.now());
          schedule();
        } else up();
      } finally {
        probing = false;
        const rest = CHECKING_MIN_MS - (Date.now() - started);
        const done = () => {
          if (!closed() && mine === tries) setChecking(false);
        };
        if (rest > 0) setTimeout(done, rest);
        else done();
      }
    }
    const now = () => {
      if (!down) return;
      clearTimeout(timer);
      wait = PROBE_FIRST_MS;
      void probe();
    };
    retry.current = now;

    const offQueries = client.getQueryCache().subscribe((event) => {
      if (event.type !== "updated") return;
      if (event.action.type === "success") seen(null);
      else if (event.action.type === "error") seen(event.action.error);
    });
    const offMutations = client.getMutationCache().subscribe((event) => {
      if (event.type !== "updated") return;
      if (event.action.type === "success") seen(null);
      else if (event.action.type === "error") seen(event.action.error);
    });
    const onVisible = () => {
      if (document.visibilityState === "visible") now();
    };
    window.addEventListener("online", now);
    window.addEventListener("focus", now);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      clearTimeout(timer);
      setGatewayAway(false);
      offQueries();
      offMutations();
      window.removeEventListener("online", now);
      window.removeEventListener("focus", now);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [client]);

  const last = error === null ? null : lastDataAt(client);
  return (
    // Always present, so a screen reader announces the banner when it appears.
    <div className="offline-slot" aria-live="polite">
      {error !== null && (
        <div className="offline">
          <div className="offline-inner">
            <span className="shape" aria-hidden="true">
              ▲
            </span>
            <p className="offline-text">
              <strong>Can&apos;t reach your Veyltrace server.</strong>{" "}
              {last === null ? "" : `Showing the last data from ${dataTime(last)}. `}Retrying…
            </p>
            {/* On a phone the body drops down over the page (styles.css), so the sticky header
                does not grow to cover the screen. */}
            <details className="error-details offline-details" ref={details}>
              <summary>Details</summary>
              <div className="offline-details-body">
                <p className="small">
                  <code>{errorDetail(error)}</code>
                </p>
                <p className="small">
                  If Veyltrace runs on this computer, check that the app or the gateway is still running. If
                  it runs on another computer, check that it is on and that this device can reach it (the same
                  Wi-Fi, or Tailscale). To change the address or the token, open{" "}
                  <Link to="/connection">Connection</Link>.
                </p>
                {/* Only a request that got no answer at all: a proxy's 502 to 504 is an answer. */}
                {error instanceof GatewayUnreachable && (
                  <p className="small muted">
                    A browser reports a stopped server, a wrong address, no network and a request that its
                    cross-origin (CORS) rules block all with this same error.
                  </p>
                )}
              </div>
            </details>
            <div className="offline-actions">
              {/* Visual only: the live region does not repeat "Checking…" on every try. */}
              <span className="offline-checking" aria-hidden="true">
                {checking
                  ? "Checking…"
                  : failedAt === null
                    ? ""
                    : `Still can't reach it (${tryTime(failedAt)})`}
              </span>
              <button
                type="button"
                className="btn btn-small"
                onClick={() => {
                  retry.current();
                }}
              >
                Retry
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
