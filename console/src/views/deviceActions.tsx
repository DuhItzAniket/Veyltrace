// What the Devices page and Settings share about paired devices (ADR 20261204-ak-connections-and-security,
// #685 Phase 3): the names a list shows, the dates, and the two changes an admin makes to a device,
// Revoke and Rename, each behind a dialog that names the device. Revoking this console's own device
// signs it out and opens the Connection screen; a rename keeps the token, so nothing else changes.
import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, type SyntheticEvent, useState } from "react";
import { useNavigate } from "react-router";

import type { DeviceInfo } from "../../../contracts/generated/ts/api";
import { ApiError, DEVICE_NAME_MAX, api, connection, switchConnection } from "../api";
import { Drawer, Failure } from "./ui";

import "./deviceActions.css";

export const ADMIN_ONLY = "Only the computer that runs Veyltrace, or an admin device, can manage devices.";

export function isAdminRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && error.code === "admin_required";
}

/** An ISO time as this device shows dates, in a <time> element that keeps the exact value. */
export function When({ iso }: { iso: string }) {
  const date = new Date(iso);
  return <time dateTime={iso}>{Number.isNaN(date.getTime()) ? iso : date.toLocaleString()}</time>;
}

/**
 * The name each device is listed under: its own, plus the first hex digits of its id when another
 * listed device has the same name ("Moto g35 · b7e4"), so Revoke cannot be pressed on the wrong one.
 * Four digits, or more when two devices with that name share those four. Names may repeat (pairing
 * and rename both allow it): this suffix is what tells them apart.
 */
export function listedNames(devices: readonly DeviceInfo[]): ReadonlyMap<string, string> {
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

/**
 * A name as the gateway keeps it (devices.clean_name): control characters become spaces, runs of
 * spaces become one, at most DEVICE_NAME_MAX characters. Used to say beforehand what will be saved
 * and whether another device already has that name.
 */
export function cleanDeviceName(raw: string): string {
  const printable = Array.from(raw, (ch) => (/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(ch) ? " " : ch)).join("");
  const collapsed = printable
    .split(/\s+/u)
    .filter((part) => part !== "")
    .join(" ");
  return Array.from(collapsed).slice(0, DEVICE_NAME_MAX).join("").trim();
}

function toError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error));
}

function RevokeDialog({
  device,
  name,
  onClose,
}: {
  device: DeviceInfo;
  /** The device's name as the list shows it. */
  name: string;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const onRevoke = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.revokeDevice(device.device_id);
      onClose();
      if (device.current) {
        // This console's own token is gone: keep the address and pin, drop the token, pair again.
        void switchConnection({ ...connection(), token: "" });
        client.clear();
        void navigate("/connection", { replace: true });
        return;
      }
      await client.invalidateQueries({ queryKey: ["devices"] });
    } catch (e) {
      setError(toError(e));
      setBusy(false);
    }
  };
  return (
    <Drawer label={`Revoke ${name}?`} title={`Revoke ${name}?`} onClose={onClose}>
      <p>
        {name} can no longer reach this server: its token stops working on its next request, and it must pair
        again to come back.
      </p>
      {device.current && (
        <p>
          <strong>This is the device you are using.</strong> This console is signed out and opens the
          Connection screen.
        </p>
      )}
      {error !== null && <Failure error={error} action="revoke the device" />}
      <div className="actions">
        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void onRevoke()}>
          {busy ? "Revoking…" : `Revoke ${name}`}
        </button>
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
      </div>
    </Drawer>
  );
}

function RenameDialog({
  device,
  name,
  others,
  onClose,
}: {
  device: DeviceInfo;
  name: string;
  /** The other devices in the list, to say when the new name is already taken. */
  others: readonly DeviceInfo[];
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [value, setValue] = useState(device.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const cleaned = cleanDeviceName(value);
  const taken = cleaned !== "" && others.some((d) => d.name === cleaned);
  const unchanged = cleaned === device.name;
  const onSave = async (e: SyntheticEvent) => {
    e.preventDefault();
    if (cleaned === "" || unchanged) return;
    setBusy(true);
    setError(null);
    try {
      await api.renameDevice(device.device_id, cleaned);
      await client.invalidateQueries({ queryKey: ["devices"] });
      onClose();
    } catch (err) {
      setError(toError(err));
      setBusy(false);
    }
  };
  const fieldId = `rename-${device.device_id}`;
  return (
    <Drawer label={`Rename ${name}`} title={`Rename ${name}`} onClose={onClose}>
      <form className="rename-form" onSubmit={(e) => void onSave(e)}>
        <div className="field">
          <label htmlFor={fieldId}>New name</label>
          <input
            id={fieldId}
            type="text"
            value={value}
            maxLength={DEVICE_NAME_MAX}
            autoComplete="off"
            spellCheck={false}
            aria-describedby={`${fieldId}-help`}
            aria-invalid={cleaned === ""}
            onChange={(ev) => {
              setValue(ev.target.value);
            }}
          />
          <small id={`${fieldId}-help`} aria-live="polite">
            {cleaned === ""
              ? "Type a name with at least one letter or digit."
              : taken
                ? `Another device is already called ${cleaned}: the list then adds the first characters of each one's id to tell them apart.`
                : `Up to ${String(DEVICE_NAME_MAX)} characters. Only the name changes: the device stays paired.`}
          </small>
        </div>
        {error !== null && <Failure error={error} action="rename the device" />}
        <div className="actions">
          <button type="submit" className="btn btn-primary" disabled={busy || cleaned === "" || unchanged}>
            {busy ? "Saving…" : "Save name"}
          </button>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </Drawer>
  );
}

type Open = { kind: "revoke" | "rename"; device: DeviceInfo } | null;

/**
 * Revoke and Rename for a list of devices: `open` shows the dialog for one device, and `dialog` is
 * the element to render (null while none is open). `nameOf` is the name the list shows.
 */
export function useDeviceActions(items: readonly DeviceInfo[]): {
  open: (kind: "revoke" | "rename", device: DeviceInfo) => void;
  nameOf: (device: DeviceInfo) => string;
  dialog: ReactNode;
} {
  const [opened, setOpened] = useState<Open>(null);
  const names = listedNames(items);
  const nameOf = (d: DeviceInfo) => names.get(d.device_id) ?? d.name;
  const close = () => {
    setOpened(null);
  };
  let dialog: ReactNode = null;
  if (opened?.kind === "revoke")
    dialog = <RevokeDialog device={opened.device} name={nameOf(opened.device)} onClose={close} />;
  else if (opened?.kind === "rename")
    dialog = (
      <RenameDialog
        device={opened.device}
        name={nameOf(opened.device)}
        others={items.filter((d) => d.device_id !== opened.device.device_id)}
        onClose={close}
      />
    );
  return {
    open: (kind, device) => {
      setOpened({ kind, device });
    },
    nameOf,
    dialog,
  };
}

/** The Rename and Revoke buttons of one device row; the v1.0 token has no name to change. */
export function DeviceButtons({
  device,
  name,
  open,
}: {
  device: DeviceInfo;
  name: string;
  open: (kind: "revoke" | "rename", device: DeviceInfo) => void;
}) {
  return (
    <span className="device-buttons">
      {!device.legacy && (
        <button
          type="button"
          className="btn btn-small"
          aria-label={`Rename ${name}`}
          onClick={() => {
            open("rename", device);
          }}
        >
          Rename
        </button>
      )}
      <button
        type="button"
        className="btn btn-small"
        aria-label={`Revoke ${name}`}
        onClick={() => {
          open("revoke", device);
        }}
      >
        Revoke
      </button>
    </span>
  );
}
