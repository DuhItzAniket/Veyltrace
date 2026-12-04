// Devices page (ADR 20261204-ak-connections-and-security, docs/06 §3.6): the devices paired with this
// gateway, each with its own token that Revoke cuts off on its next request, and a panel that makes a
// one-time pairing code with its QR code. Only an admin may do either: the computer that runs
// Veyltrace (loopback) or a device paired as admin; others get 403 `admin_required`. A code lives in
// this page's memory only, never in a URL, storage or a log. The desktop app's Engine > Pair a
// phone… opens `/devices?pair=1`, which makes a code at once and then drops `pair` from the URL.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import type { DeviceInfo, PairingCode } from "../../../contracts/generated/ts/api";
import { ApiError, api, connection, setConnection } from "../api";
import { formatFingerprint, saveConnection } from "../connection";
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

/** Seconds left on a code shown since `shownAt` (ms), ticking once a second while one is shown. */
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

function PairingPanel({ onCode }: { onCode: (shown: boolean) => void }) {
  const [params, setParams] = useSearchParams();
  const [code, setCode] = useState<PairingCode | null>(null);
  const [shownAt, setShownAt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const remaining = useRemaining(code, shownAt);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const make = async (scope: "device" | "admin") => {
    setBusy(true);
    setError(null);
    try {
      const made = await api.createPairing(scope);
      if (!mounted.current) return;
      setCode(made);
      setShownAt(Date.now());
      onCode(true);
    } catch (e) {
      if (!mounted.current) return;
      setCode(null);
      onCode(false);
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  // `?pair=1` (the desktop app's Pair a phone…): make a code once, then drop the flag from the URL so
  // a reload or Back does not make another.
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

  const expired = code !== null && remaining === 0;
  return (
    <section className="card pair-panel" aria-labelledby="pair-device-heading">
      <h3 id="pair-device-heading">Pair a device</h3>
      <p className="muted small">
        Makes a one-time code that a phone scans in its Veyltrace app (Connection &gt; Scan QR code), or that
        a browser types in on its Connection screen. The code works once, for a few minutes.
      </p>
      <div className="actions">
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void make("device")}>
          {code === null ? "Make a pairing code" : "New code"}
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => void make("admin")}>
          Pair an admin browser
        </button>
      </div>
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
              {expired ? (
                <span>This code has expired. Make a new one.</span>
              ) : (
                <span role="timer" aria-label="Time left on this code">
                  {clock(remaining)}
                </span>
              )}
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
        saveConnection(next);
        setConnection(next);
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
                          {d.name}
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
                            aria-label={`Revoke ${d.name}`}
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
          <PairingPanel onCode={setPolling} />
        </div>
      )}
      {revoking !== null && (
        <Drawer
          label={`Revoke ${revoking.name}?`}
          title={`Revoke ${revoking.name}?`}
          onClose={() => {
            setRevoking(null);
          }}
        >
          <p>
            {revoking.name} can no longer reach this server: its token stops working on its next request, and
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
              {busy ? "Revoking…" : `Revoke ${revoking.name}`}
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
