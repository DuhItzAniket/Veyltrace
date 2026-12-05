// Settings (#685 Phase 3; audits W-04, W-18, AND-12, AND-19): one page for what this device can
// change and what it keeps. Connection (the server this device uses; the header no longer links
// the Connection screen, so this section and the health panel do), appearance (the theme; the header switch may go, this one stays), alerts
// (the phone app's watcher; elsewhere where alerts show), the paired devices with Rename and Revoke
// (shared with the Devices page), the first-run guide again, updates (desktop app only: what the
// shell says through `window.__VEYLTRACE_SHELL__`, and its Updates window through a shell action),
// privacy (what is stored where, what is sent where, the desktop app's folders, forgetting the
// connection) and about (version, licence, links).
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import {
  api,
  connection,
  gatewayOrigin,
  pageHasNoGateway,
  phoneLink,
  resolvedOrigin,
  switchConnection,
} from "../api";
import { clearOnboarded } from "../prefs";
import { useDocumentTitle } from "../title";
import { type ShellAction, type ShellInfo, shellAction, shellInfo } from "../shell";
import { ADMIN_ONLY, DeviceButtons, When, isAdminRequired, useDeviceActions } from "./deviceActions";
import { PhoneAlerts } from "./PhoneAlerts";
import { ThemeSwitch } from "./ThemeSwitch";
import { Drawer, Failure, Skeleton, shownError } from "./ui";
import { WELCOME_PATH } from "./Welcome";

import "./Settings.css";

const REPO = "https://github.com/DuhItzAniket/Veyltrace";
const LINKS: readonly { href: string; text: string }[] = [
  { href: `${REPO}#readme`, text: "Read me: what Veyltrace is and how to start" },
  { href: `${REPO}/tree/main/docs`, text: "Documentation" },
  { href: `${REPO}/blob/main/docs/guide/connect-devices.md`, text: "Connect phones and other computers" },
  { href: `${REPO}/blob/main/LICENSE`, text: "Licence: Apache License 2.0" },
];

/** True in the phone app before it is paired: no server to ask yet (its own origin has none). */
function noServerYet(): boolean {
  if (phoneLink() !== null) return connection().origin === "";
  return gatewayOrigin() === "" && pageHasNoGateway();
}

function ConnectionSection({ shell }: { shell: ShellInfo | null }) {
  const unset = noServerYet();
  const server = resolvedOrigin();
  return (
    <section className="card" aria-labelledby="settings-connection">
      <h3 id="settings-connection">Connection</h3>
      {unset ? (
        <p>This device is not connected to a Veyltrace server yet.</p>
      ) : (
        <p>
          {shell !== null ? "This app uses the Veyltrace engine " : "This device uses the Veyltrace server "}
          {server === "" ? "that serves this page" : <code>{server}</code>}.
        </p>
      )}
      <p>
        <Link className="btn" to="/connection">
          {unset ? "Connect to a server" : shell !== null ? "Engine and connection" : "Change the connection"}
        </Link>
      </p>
    </section>
  );
}

function AppearanceSection() {
  return (
    <section className="card" aria-labelledby="settings-appearance">
      <h3 id="settings-appearance">Appearance</h3>
      <p className="muted small">
        Saved on this device. System follows the operating system&apos;s light or dark setting.
      </p>
      <ThemeSwitch name="theme-page" large />
    </section>
  );
}

function AlertsSection() {
  if (phoneLink() !== null) return <PhoneAlerts />;
  return (
    <section className="card" aria-labelledby="settings-alerts">
      <h3 id="settings-alerts">Alerts</h3>
      <p>
        Alerts arrive on your phone: pair it on the <Link to="/devices">Devices</Link> page, then turn on
        Phone alerts in its Veyltrace app. On this computer the <Link to="/live">Live</Link> page shows each
        alert while it is open.
      </p>
    </section>
  );
}

function DevicesSection() {
  const unset = noServerYet();
  const devices = useQuery({ queryKey: ["devices"], queryFn: () => api.devices(), enabled: !unset });
  const items = devices.data?.items ?? [];
  const { open, nameOf, dialog } = useDeviceActions(items);
  const error = shownError(devices);
  let content;
  if (unset) {
    content = (
      <p>
        Pair this phone first, on the <Link to="/connection">Connection</Link> screen.
      </p>
    );
  } else if (devices.error !== null && isAdminRequired(devices.error)) {
    content = <p>{ADMIN_ONLY}</p>;
  } else if (error !== null) {
    content = <Failure error={error} action="load the devices" />;
  } else if (devices.data === undefined) {
    content = <Skeleton label="Loading devices…" lines={2} />;
  } else if (items.length === 0) {
    content = <p className="muted">No device is paired yet.</p>;
  } else {
    content = (
      <ul className="plain settings-devices" aria-label="Paired devices">
        {items.map((d) => (
          <li key={d.device_id}>
            <div className="settings-device-text">
              <span className="settings-device-name">
                {nameOf(d)}
                {d.current && <span className="chip chip-info device-tag">This device</span>}
              </span>
              <span className="muted small">
                {d.scope === "admin" ? "Admin" : "Device"} · last seen{" "}
                {d.last_seen_at === null ? "not yet" : <When iso={d.last_seen_at} />}
              </span>
            </div>
            <DeviceButtons device={d} name={nameOf(d)} open={open} />
          </li>
        ))}
      </ul>
    );
  }
  return (
    <section className="card" aria-labelledby="settings-devices">
      <h3 id="settings-devices">Devices</h3>
      <p className="muted small">Phones and browsers paired with this Veyltrace server.</p>
      {content}
      {!unset && (
        <p>
          <Link to="/devices">Open Devices</Link> to pair a new device or see when each was paired.
        </p>
      )}
      {dialog}
    </section>
  );
}

function GuideSection() {
  const navigate = useNavigate();
  return (
    <section className="card" aria-labelledby="settings-guide">
      <h3 id="settings-guide">First-run guide</h3>
      <p className="muted small">The short guide shown at the first start: setup, a check, and a sample.</p>
      <div className="actions">
        <button
          type="button"
          className="btn"
          onClick={() => {
            clearOnboarded();
            void navigate(WELCOME_PATH);
          }}
        >
          Open the setup guide again
        </button>
      </div>
    </section>
  );
}

function UpdatesSection({ shell }: { shell: ShellInfo }) {
  return (
    <section className="card" aria-labelledby="settings-updates">
      <h3 id="settings-updates">Updates</h3>
      <dl className="rows">
        <dt>Version</dt>
        <dd>{shell.version}</dd>
        {shell.updates === "on" && (
          <>
            <dt>Automatic check</dt>
            <dd>
              {shell.autoCheck
                ? "On: the app checks once at each start"
                : "Off: the app checks only when you ask"}
            </dd>
          </>
        )}
      </dl>
      {shell.updates === "off" ? (
        <p>Updates are off in this build.</p>
      ) : (
        <>
          <div className="actions">
            <button
              type="button"
              className="btn"
              onClick={() => {
                shellAction("updates");
              }}
            >
              Check for updates…
            </button>
          </div>
          <p className="muted small">The Updates window also turns the automatic check on or off.</p>
        </>
      )}
    </section>
  );
}

const FOLDERS: readonly { action: ShellAction; key: "dataDir" | "configDir" | "logsDir"; label: string }[] = [
  { action: "open-data", key: "dataDir", label: "Data (datasets, runs, paired devices, audit log)" },
  { action: "open-config", key: "configDir", label: "Settings files" },
  { action: "open-logs", key: "logsDir", label: "Logs" },
];

function ForgetConnection() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const saved = connection();
  if (saved.origin === "" && saved.token === "") return null;
  const where = saved.origin === "" ? "this server" : saved.origin;
  const close = () => {
    setAsking(false);
  };
  return (
    <>
      <div className="actions">
        <button
          type="button"
          className="btn"
          onClick={() => {
            setAsking(true);
          }}
        >
          Forget this connection…
        </button>
      </div>
      {asking && (
        <Drawer label="Forget this connection?" title="Forget this connection?" onClose={close}>
          <p>
            This device forgets the address of {where}, its access token and the server&apos;s certificate. To
            use the server again, pair this device again.
          </p>
          <p>
            The server still lists this device until it is revoked there: on the computer, revoke it in
            Devices.
          </p>
          <div className="actions">
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => {
                void switchConnection({ origin: "", token: "", pin: "" });
                client.clear();
                setAsking(false);
                void navigate("/connection", { replace: true });
              }}
            >
              Forget connection
            </button>
            <button type="button" className="btn" onClick={close}>
              Cancel
            </button>
          </div>
        </Drawer>
      )}
    </>
  );
}

function PrivacySection({ shell }: { shell: ShellInfo | null }) {
  const phone = phoneLink() !== null;
  const where =
    shell !== null
      ? "in the app's storage on this computer"
      : phone
        ? "in the app's private storage on this phone"
        : "in this browser's storage for this address";
  const server = resolvedOrigin();
  return (
    <section className="card" aria-labelledby="settings-privacy">
      <h3 id="settings-privacy">Privacy</h3>
      <p>This device keeps, {where}:</p>
      <ul className="settings-kept">
        {shell !== null ? (
          // The desktop app talks to the engine it started on this computer: no token, no pinned
          // certificate, unless someone pointed it at another server on the Connection screen.
          <li>the connection: the engine&apos;s address, and a token only if you entered one</li>
        ) : (
          <li>
            the connection: the server&apos;s address, this device&apos;s access token and the certificate it
            pinned
          </li>
        )}
        <li>the theme</li>
        <li>the last page and dataset, so the app reopens where you were</li>
        <li>whether you finished the setup guide</li>
      </ul>
      <p>
        Nothing is sent anywhere except to the Veyltrace server this device uses
        {server === "" ? (
          ""
        ) : (
          <>
            {" "}
            (<code>{server}</code>)
          </>
        )}
        .{" "}
        {shell === null
          ? ""
          : shell.updates === "on"
            ? "The app looks for updates only when you click Check for updates, or at each start if you turned the automatic check on."
            : "This build never looks for updates."}
      </p>
      {shell !== null && (
        <dl className="settings-folders">
          {FOLDERS.map((f) => (
            <div key={f.action} className="settings-folder">
              <dt>{f.label}</dt>
              <dd>
                <code>{shell[f.key]}</code>
                <button
                  type="button"
                  className="btn btn-small"
                  aria-label={`Open folder: ${f.label}`}
                  onClick={() => {
                    shellAction(f.action);
                  }}
                >
                  Open folder
                </button>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {shell === null && <ForgetConnection />}
    </section>
  );
}

function AboutSection({ shell }: { shell: ShellInfo | null }) {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api.health(),
    staleTime: 30_000,
    enabled: !noServerYet(),
  });
  return (
    <section className="card" aria-labelledby="settings-about">
      <h3 id="settings-about">About</h3>
      <dl className="rows">
        {shell !== null && (
          <>
            <dt>This app</dt>
            <dd>Veyltrace {shell.version}</dd>
          </>
        )}
        <dt>Server</dt>
        <dd>{health.data === undefined ? "Not connected" : `Veyltrace ${health.data.version}`}</dd>
        <dt>Licence</dt>
        <dd>Apache License 2.0</dd>
      </dl>
      <ul className="plain settings-links">
        {LINKS.map((l) => (
          <li key={l.href}>
            <a href={l.href} target="_blank" rel="noreferrer">
              {l.text}
              <span className="visually-hidden"> (opens outside the app)</span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The event the desktop shell sends after it refreshed `window.__VEYLTRACE_SHELL__` in an open page
 * (apps/veyltrace/src-tauri/src/desktop/pages.rs BRIDGE_EVENT). */
const SHELL_EVENT = "veyltrace-shell";

/**
 * The desktop shell's facts, read again whenever the shell says they changed (its Updates window
 * turned the automatic check on or off) and when the window gets the focus back, so Settings never
 * shows a value the shell has since replaced. Null in a browser and in the phone apps.
 */
export function useShellInfo(): ShellInfo | null {
  const [shell, setShell] = useState(shellInfo);
  useEffect(() => {
    const read = () => {
      setShell(shellInfo());
    };
    // Facts that changed between the first render and this effect are not missed either.
    read();
    window.addEventListener(SHELL_EVENT, read);
    window.addEventListener("focus", read);
    return () => {
      window.removeEventListener(SHELL_EVENT, read);
      window.removeEventListener("focus", read);
    };
  }, []);
  return shell;
}

export function Settings() {
  useDocumentTitle("Settings");
  const shell = useShellInfo();
  return (
    <section aria-labelledby="settings-heading">
      <div className="page-head">
        <div>
          <h2 id="settings-heading">Settings</h2>
          <p className="muted">
            The server this device uses, how it looks, the paired devices, and what is kept where.
          </p>
        </div>
      </div>
      <div className="settings-grid">
        <ConnectionSection shell={shell} />
        <AppearanceSection />
        <AlertsSection />
        <DevicesSection />
        <GuideSection />
        {shell !== null && <UpdatesSection shell={shell} />}
        <PrivacySection shell={shell} />
        <AboutSection shell={shell} />
      </div>
    </section>
  );
}
