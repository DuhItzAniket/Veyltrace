// Phone alerts card of the Connection screen, shown only in the phone app (ADR
// 20261204-ak-connections-and-security, "Phone alerts"). The app itself, not the gateway, holds the
// live event stream and posts a local notification when an alert fires; this card turns that watcher
// on and off through the app's link (`/__veyltrace/watch`) for the saved connection, and reads its
// state every few seconds while the screen is open. No push service is involved.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type LinkWatchStatus, connection, linkWatch, linkWatchStatus } from "../api";
import { Failure } from "./ui";

const POLL_MS = 5_000; // a priori: the watcher's state changes on a scale of seconds (connect, retry)
const KEY = ["link-watch"] as const;

const STATE: Record<LinkWatchStatus["state"], string> = {
  off: "Off",
  connecting: "Connecting…",
  connected: "Watching: connected to the server",
  retrying: "Retrying: the server does not answer",
  refused: "Stopped: the server no longer accepts this device. Pair it again",
};

const NOTIFICATIONS: Record<LinkWatchStatus["notifications"], string> = {
  granted: "Allowed",
  denied: "Blocked: allow notifications for Veyltrace in the phone's settings",
  prompt: "Not asked yet: the phone asks when you turn alerts on",
  unknown: "Unknown",
};

export function PhoneAlerts() {
  const client = useQueryClient();
  const saved = connection();
  const status = useQuery({ queryKey: KEY, queryFn: linkWatchStatus, refetchInterval: POLL_MS });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  // Both a server and this device's own token: without the token the watcher would be refused at
  // once (a revoked device keeps the address and pin but not the token).
  const paired = saved.origin !== "" && saved.token !== "";
  const s = status.data;

  const change = async (enabled: boolean, background: boolean) => {
    if (enabled && !paired) return; // never start a watcher that the server would refuse at once
    setBusy(true);
    setError(null);
    try {
      const next = await linkWatch({
        enabled,
        background,
        target: saved.origin,
        pin: saved.pin === "" ? null : saved.pin,
        token: saved.token,
      });
      client.setQueryData(KEY, next);
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card" aria-labelledby="alerts-heading">
      <h3 id="alerts-heading">Phone alerts</h3>
      <p className="muted small">
        Holds one connection open; Android shows a permanent notification while it watches in the background.
        On iPhone, alerts arrive only while the app is open.
      </p>
      {!paired && (
        <p id="alerts-unpaired" className="small">
          Pair this phone first
        </p>
      )}
      {status.error !== null && s === undefined && (
        <Failure error={status.error} action="read the state of phone alerts" />
      )}
      <label className="switch-row">
        <input
          type="checkbox"
          role="switch"
          checked={s?.enabled ?? false}
          disabled={busy || !paired || s === undefined}
          aria-describedby={paired ? undefined : "alerts-unpaired"}
          onChange={(e) => {
            void change(e.target.checked, e.target.checked && (s?.background ?? false));
          }}
        />
        <span>Notify me when an alert fires</span>
      </label>
      {s?.background_supported === true && (
        <label className="switch-row">
          <input
            type="checkbox"
            role="switch"
            checked={s.background}
            disabled={busy || !paired || !s.enabled}
            aria-describedby={paired ? undefined : "alerts-unpaired"}
            onChange={(e) => {
              void change(true, e.target.checked);
            }}
          />
          <span>Keep watching with the screen off</span>
        </label>
      )}
      {s !== undefined && (
        <dl className="rows" aria-live="polite">
          <dt>State</dt>
          <dd>{STATE[s.state]}</dd>
          <dt>Notifications</dt>
          <dd>{NOTIFICATIONS[s.notifications]}</dd>
          <dt>Last alert</dt>
          <dd>{s.last_alert ?? "None yet"}</dd>
        </dl>
      )}
      {error !== null && <Failure error={error} action="change phone alerts" />}
    </section>
  );
}
