// Devices page (ADR 20261204-ak-connections-and-security, docs/06 §3.6): the devices paired with this
// gateway, each with its own token that Revoke cuts off on its next request, and a panel that makes a
// one-time pairing code with its QR code. Only an admin may do either: the computer that runs
// Veyltrace (loopback) or a device paired as admin; others get 403 `admin_required`. A code lives in
// this page's memory only, never in a URL, storage or a log, and only after a click: the desktop app's
// Engine > Pair a phone… opens `/devices?pair=1`, which counts as one, makes a code at once and then
// drops `pair` from the URL. The code leaves the screen (and memory) once a new device shows up in
// the list, polled every few seconds while it is shown, or when its countdown runs out.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import type { DeviceInfo, PairingCode } from "../../../contracts/generated/ts/api";
import { ApiError, api, connection, switchConnection } from "../api";
import { formatFingerprint } from "../connection";
import { Drawer, Failure, Skeleton, shownError } from "./ui";

const ADMIN_ONLY = "Only the computer that runs Veyltrace, or an admin device, can manage devices.";
const NOT_REACHABLE =
  "Other devices can't reach this gateway yet. In the desktop app turn on Engine > Listen on the local network; from a checkout, start it with --allow-lan --lan-port 8443.";
const POLL_MS = 5_000; // a priori: a phone that just paired shows up within a few seconds

function isAdminRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && error.code === "admin_required";
}

/** An ISO time as this device shows dates, in a <time> element that keeps the exact value. */
function When({ iso }: { iso: string }) {
  const date = new Date(iso);
  return <time dateTime={iso}>{Number.isNaN(date.getTime()) ? iso : date.toLocaleString()}</time>;
}

/** `text` (UTF-8) in base64, for a data: URL. */
function base64(text: string): string {
  let binary = "";
  for (const byte of new TextEncoder().encode(text)) binary += String.fromCharCode(byte);
  return btoa(binary);
}

/** Seconds as "4:05". */
function clock(seconds: number): string {
  const s = Math.max(0, seconds);
  return `${String(Math.floor(s / 60))}:${String(s % 60).padStart(2, "0")}`;
}

/**
 * What the pairing panel shows. The code (and so its QR code) lives only in the `shown` stage, in this
 * component's state: leaving that stage, because a device claimed it or it ran out, drops it.
 * `before` holds the device ids listed after the code was made but before it was shown, so no device
 * in it can have used the code. It is null when that list could not be read: the devices the gateway
 * says it paired at or before the second it made the code then count as listed before (`pairedSince`).
 */
type Stage =
  | { kind: "idle" }
  | { kind: "shown"; code: PairingCode; shownAt: number; before: ReadonlySet<string> | null }
  /** `deviceId` names the claimant in the list's terms, with its id suffix when names repeat. */
  | { kind: "claimed"; deviceId: string; name: string }
  | { kind: "expired" };

function idsOf(devices: readonly DeviceInfo[]): ReadonlySet<string> {
  return new Set(devices.map((d) => d.device_id));
}

/** An ISO time in whole seconds since the epoch (NaN if it does not parse). */
function epochSeconds(iso: string): number {
  return Date.parse(iso) / 1000;
}

/**
 * The devices in `devices` that the gateway paired after it made `code`, for when the list read right
 * after the code was made failed (#691 review: the first poll's list stood in for it, so a device that
 * had already claimed the code by then was never named). Both times come from the gateway's clock, so
 * the browser's clock does not matter: the code was made at its expiry less its lifetime. That is in
 * whole seconds and can be up to a second late (`expires_in_s` is rounded down), so a device paired in
 * that second counts as paired before: never one paired elsewhere just before the code (the stale-cache
 * bug), at worst a claim within a second or two of the code being made, which a person scanning or
 * typing it cannot do. A device without a usable pairing time (paired before v1.1) counts as before.
 */
function pairedSince(code: PairingCode, devices: readonly DeviceInfo[]): DeviceInfo[] {
  const madeAt = epochSeconds(code.expires_at) - code.expires_in_s;
  // NaN compares false, so an unreadable time leaves the device out (the code then runs out as usual).
  return devices.filter((d) => !d.legacy && epochSeconds(d.created_at) > madeAt);
}

/**
 * The name each device is listed under: its own, plus the first hex digits of its id when another
 * listed device has the same name ("Moto g35 · b7e4"), so Revoke cannot be pressed on the wrong one.
 * Four digits, or more when two devices with that name share those four.
 */
function listedNames(devices: readonly DeviceInfo[]): ReadonlyMap<string, string> {
  const byName = new Map<string, DeviceInfo[]>();
  for (const d of devices) byName.set(d.name, [...(byName.get(d.name) ?? []), d]);
  const names = new Map<string, string>();
  for (const [name, same] of byName) {
    if (same.length === 1) {
      for (const d of same) names.set(d.device_id, name);
      continue;
    }
    let digits = 4;
    const longest = Math.max(...same.map((d) => d.device_id.length));
    while (digits < longest && new Set(same.map((d) => d.device_id.slice(0, digits))).size < same.length)
      digits += 1;
    for (const d of same) names.set(d.device_id, `${name} · ${d.device_id.slice(0, digits)}`);
  }
  return names;
}

/** Seconds left on the code shown since `shownAt` (ms), ticking once a second while one is shown. */
function useRemaining(code: PairingCode | null, shownAt: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (code === null) return;
    const timer = window.setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, [code]);
  if (code === null) return 0;
  const elapsed = Math.max(0, Math.floor((now - shownAt) / 1000));
  return Math.max(0, code.expires_in_s - elapsed);
}

function PairingPanel({
  devices,
  onShown,
}: {
  /** The paired devices as last listed (polled while a code is shown); undefined until loaded. */
  devices: readonly DeviceInfo[] | undefined;
  /** Told whether a code is on screen, so the page polls the device list only then. */
  onShown: (shown: boolean) => void;
}) {
  const [params, setParams] = useSearchParams();
  const client = useQueryClient();
  const [stage, setStage] = useState<Stage>({ kind: "idle" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const shown = stage.kind === "shown" ? stage : null;
  const remaining = useRemaining(shown?.code ?? null, shown?.shownAt ?? 0);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const showing = shown !== null;
  useEffect(() => {
    onShown(showing);
  }, [showing, onShown]);

  // Leave the `shown` stage (dropping the code) once a device that was not listed when the code was
  // made shows up, or once the countdown reaches zero. Adjusting state while rendering, as React
  // documents, so the code is never painted again after either.
  if (shown !== null && devices !== undefined) {
    const before = shown.before;
    const fresh =
      before === null ? pairedSince(shown.code, devices) : devices.filter((d) => !before.has(d.device_id));
    const claimant = fresh.find((d) => d.scope === shown.code.scope) ?? fresh[0];
    if (claimant !== undefined)
      setStage({ kind: "claimed", deviceId: claimant.device_id, name: claimant.name });
    else if (remaining === 0) setStage({ kind: "expired" });
  } else if (shown !== null && remaining === 0) {
    setStage({ kind: "expired" });
  }

  /**
   * The device ids listed right now, read after the code is made and before it is shown, so none of
   * them can have used it. The cached list is not enough: it is polled only while a code is shown, so
   * a device paired meanwhile elsewhere (CLI `pair`, another admin browser, the last seconds of the
   * previous code) would otherwise look like this code's claimant. Null if the list cannot be read.
   */
  const listedNow = async (): Promise<ReadonlySet<string> | null> => {
    try {
      const list = await api.devices();
      client.setQueryData(["devices"], list);
      return idsOf(list.items);
    } catch {
      return null; // the devices' pairing times then tell which ones came after the code
    }
  };

  const make = async (scope: "device" | "admin") => {
    setBusy(true);
    setError(null);
    try {
      const made = await api.createPairing(scope);
      const before = await listedNow();
      if (!mounted.current) return;
      setStage({ kind: "shown", code: made, shownAt: Date.now(), before });
    } catch (e) {
      if (!mounted.current) return;
      setStage({ kind: "idle" });
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  // `?pair=1` (the desktop app's Pair a phone…) counts as the click: make a code once, then drop the
  // flag from the URL so a reload or Back does not make another.
  const makeLatest = useRef(make);
  useEffect(() => {
    makeLatest.current = make;
  });
  const asked = useRef(false);
  const pair = params.get("pair") === "1";
  useEffect(() => {
    if (!pair || asked.current) return;
    asked.current = true;
    setParams(
      (p) => {
        p.delete("pair");
        return p;
      },
      { replace: true },
    );
    void makeLatest.current("device");
  }, [pair, setParams]);

  const code = shown?.code ?? null;
  return (
    <section className="card pair-panel" aria-labelledby="pair-device-heading">
      <h3 id="pair-device-heading">Pair a device</h3>
      <p className="muted small">
        Makes a one-time code that a phone scans in its Veyltrace app (Connection &gt; Scan QR code), or that
        a browser types in on its Connection screen. The code works once, for a few minutes, and disappears
        from this page within a few seconds of a device using it.
      </p>
      {stage.kind !== "claimed" && (
        <div className="actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void make("device")}
          >
            {code === null ? "Make a pairing code" : "New code"}
          </button>
          <button type="button" className="btn" disabled={busy} onClick={() => void make("admin")}>
            Pair an admin browser
          </button>
        </div>
      )}
      <div aria-live="polite">
        {busy && <p className="muted small">Making a code…</p>}
        {error !== null &&
          (isAdminRequired(error) ? (
            <div className="notice notice-warn">
              <span className="shape" aria-hidden="true">
                ▲
              </span>
              <p>{ADMIN_ONLY}</p>
            </div>
          ) : (
            <Failure error={error} action="make a pairing code" />
          ))}
        {code !== null && !code.reachable_off_machine && (
          <div className="notice notice-warn">
            <span className="shape" aria-hidden="true">
              ▲
            </span>
            <p>{NOT_REACHABLE}</p>
          </div>
        )}
        {stage.kind === "claimed" && (
          <div className="pair-result">
            <div className="notice notice-ok">
              <span className="shape" aria-hidden="true">
                ✔
              </span>
              <p>Paired: {listedNames(devices ?? []).get(stage.deviceId) ?? stage.name}</p>
            </div>
            <div className="actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void make("device")}
              >
                Pair another device
              </button>
              <button type="button" className="btn" disabled={busy} onClick={() => void make("admin")}>
                Pair an admin browser
              </button>
            </div>
          </div>
        )}
        {stage.kind === "expired" && (
          <div className="notice notice-info">
            <span className="shape" aria-hidden="true">
              ●
            </span>
            <p>This code expired; make a new one.</p>
          </div>
        )}
      </div>
      {code !== null && (
        <div className="pair-code">
          <img
            className="pair-qr"
            src={`data:image/svg+xml;base64,${base64(code.qr_svg)}`}
            alt={`QR code to pair a device with ${code.url}`}
          />
          <dl className="rows">
            <dt>Code</dt>
            <dd>
              <span className="code-big">{code.code}</span>
              {code.scope === "admin" && <span className="muted small"> (admin: may pair and revoke)</span>}
            </dd>
            <dt>Server address</dt>
            <dd>
              <code>{code.url}</code>
            </dd>
            <dt>Certificate</dt>
            <dd>
              {code.fingerprint === null ? (
                "none: public certificate"
              ) : (
                <code className="fingerprint">{formatFingerprint(code.fingerprint)}</code>
              )}
            </dd>
            <dt>Expires in</dt>
            <dd>
              <span role="timer" aria-label="Time left on this code">
                {clock(remaining)}
              </span>
            </dd>
          </dl>
        </div>
      )}
    </section>
  );
}

export function Devices() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [polling, setPolling] = useState(false);
  const devices = useQuery({
    queryKey: ["devices"],
    queryFn: () => api.devices(),
    refetchInterval: polling ? POLL_MS : false,
  });
  const [revoking, setRevoking] = useState<DeviceInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [revokeError, setRevokeError] = useState<Error | null>(null);

  const onRevoke = async (device: DeviceInfo) => {
    setBusy(true);
    setRevokeError(null);
    try {
      await api.revokeDevice(device.device_id);
      setRevoking(null);
      if (device.current) {
        // This console's own token is gone: keep the address and pin, drop the token, pair again.
        const next = { ...connection(), token: "" };
        void switchConnection(next);
        client.clear();
        void navigate("/connection", { replace: true });
        return;
      }
      await client.invalidateQueries({ queryKey: ["devices"] });
    } catch (e) {
      setRevokeError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusy(false);
    }
  };

  const error = shownError(devices);
  const items = devices.data?.items ?? [];
  const names = listedNames(items);
  const nameOf = (d: DeviceInfo) => names.get(d.device_id) ?? d.name;
  const revokingName = revoking === null ? "" : nameOf(revoking);
  return (
    <section aria-labelledby="devices-heading">
      <div className="page-head">
        <div>
          <h2 id="devices-heading">Devices</h2>
          <p className="muted">
            Phones and browsers paired with this Veyltrace server. Each has its own access token; revoke one
            to cut it off without touching the others.
          </p>
        </div>
      </div>
      {devices.error !== null && isAdminRequired(devices.error) ? (
        <div role="status" className="notice notice-warn">
          <span className="shape" aria-hidden="true">
            ▲
          </span>
          <p>{ADMIN_ONLY}</p>
        </div>
      ) : (
        <div className="settings">
          <section className="card" aria-labelledby="paired-heading">
            <h3 id="paired-heading">Paired devices</h3>
            {revokeError !== null && <Failure error={revokeError} action="revoke the device" />}
            {error !== null ? (
              <Failure error={error} action="load the devices" />
            ) : devices.data === undefined ? (
              <Skeleton label="Loading devices…" lines={3} />
            ) : items.length === 0 ? (
              <div className="empty">
                <p>No device is paired yet.</p>
              </div>
            ) : (
              <div className="table-wrap">
                <table className="stack-table device-table">
                  <caption className="visually-hidden">Paired devices</caption>
                  <thead>
                    <tr>
                      <th scope="col">Device</th>
                      <th scope="col">Access</th>
                      <th scope="col">Paired</th>
                      <th scope="col">Last seen</th>
                      <th scope="col">
                        <span className="visually-hidden">Revoke</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((d) => (
                      <tr key={d.device_id}>
                        <th scope="row">
                          {nameOf(d)}
                          {d.current && <span className="chip chip-info device-tag">This device</span>}
                          {d.legacy && <span className="chip chip-off device-tag">Paired before v1.1</span>}
                        </th>
                        <td data-label="Access">{d.scope === "admin" ? "Admin" : "Device"}</td>
                        <td data-label="Paired">
                          <When iso={d.created_at} />
                        </td>
                        <td data-label="Last seen">
                          {d.last_seen_at === null ? "Not yet" : <When iso={d.last_seen_at} />}
                        </td>
                        <td className="wide">
                          <button
                            type="button"
                            className="btn btn-small"
                            aria-label={`Revoke ${nameOf(d)}`}
                            onClick={() => {
                              setRevokeError(null);
                              setRevoking(d);
                            }}
                          >
                            Revoke
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <PairingPanel devices={devices.data?.items} onShown={setPolling} />
        </div>
      )}
      {revoking !== null && (
        <Drawer
          label={`Revoke ${revokingName}?`}
          title={`Revoke ${revokingName}?`}
          onClose={() => {
            setRevoking(null);
          }}
        >
          <p>
            {revokingName} can no longer reach this server: its token stops working on its next request, and
            it must pair again to come back.
          </p>
          {revoking.current && (
            <p>
              <strong>This is the device you are using.</strong> This console is signed out and opens the
              Connection screen.
            </p>
          )}
          <div className="actions">
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={() => void onRevoke(revoking)}
            >
              {busy ? "Revoking…" : `Revoke ${revokingName}`}
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setRevoking(null);
              }}
            >
              Cancel
            </button>
          </div>
        </Drawer>
      )}
    </section>
  );
}
