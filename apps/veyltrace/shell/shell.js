// Desktop shell pages. Rust passes data in `window.__VT__` through an initialization script and
// receives button presses as navigations to http://shell-action.invalid/<name>, which it cancels.
// Pages whose state changes while they are open (splash, updates) also get calls through `eval`.
// The desktop app registers no commands and grants no IPC permissions, to these pages or to the
// console (the phone app's mobile-only capability covers its QR scanner alone, #685).
"use strict";

const ACTION_ORIGIN = "http://shell-action.invalid/";
const data = window.__VT__ || {};

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value == null ? "" : String(value);
}

// Called by Rust through `eval` while the engine starts.
window.vtStatus = function (status) {
  setText("step", status.step);
  setText("detail", status.detail);
};

function renderError() {
  setText("title", data.title);
  setText("message", data.message);
  setText("log-path", data.logPath);
  setText("version", data.appVersion);
  setText("commit", data.commit);
  const log = document.getElementById("log");
  log.textContent = data.logTail || "(the engine wrote nothing)";
  log.scrollTop = log.scrollHeight;
}

function renderPair() {
  // No token or pairing code ever reaches this page (#685): pairing happens in the console's
  // Devices page once the network listener is on.
  if (data.lanPort) setText("port-note", " (HTTPS on port " + String(data.lanPort) + ")");
  document.getElementById("firewall").hidden = !data.windows;
}

function show(id, visible) {
  const el = document.getElementById(id);
  if (el) el.hidden = !visible;
}

function megabytes(bytes) {
  return (bytes / 1e6).toFixed(1);
}

// The Updates window (#685). Rust sends the whole view each time (window.__VT_UPDATE__ through
// `eval`); every field is rendered as text.
function renderUpdates(view) {
  const state = view.state || { phase: "idle" };
  const phase = state.phase;
  setText("version", view.version);
  setText("commit", view.commit);
  show("off", !view.enabled);
  show("on", !!view.enabled);
  const busy = phase === "checking" || phase === "downloading" || phase === "installing";
  const check = document.getElementById("check");
  check.hidden = !view.enabled;
  check.disabled = busy;
  const auto = document.getElementById("auto-check");
  auto.checked = !!view.autoCheck;
  auto.disabled = busy;
  if (!view.enabled) {
    show("install", false);
    return;
  }

  const words = {
    idle: "Veyltrace has not checked for updates since it started.",
    checking: "Checking GitHub for a newer version…",
    upToDate: "Veyltrace " + view.version + " is the latest version.",
    available: "Version " + state.version + " is available.",
    downloading: "Downloading version " + state.version + "…",
    installing: "Installing version " + state.version + ". Veyltrace stops its engine and starts again.",
    failed: "",
  };
  setText("status-text", words[phase] ?? "");
  show("status-text", phase !== "failed");

  show("progress-box", phase === "downloading");
  if (phase === "downloading") {
    const progress = document.getElementById("progress");
    const received = Number(state.received) || 0;
    const total = Number(state.total) || 0;
    if (total > 0) {
      progress.value = Math.min(100, Math.floor((received * 100) / total));
      setText("progress-text", megabytes(received) + " of " + megabytes(total) + " MB");
    } else {
      progress.removeAttribute("value"); // indeterminate
      setText("progress-text", megabytes(received) + " MB");
    }
  }

  show("failed", phase === "failed");
  if (phase === "failed") setText("failed-text", state.message);

  const found = phase === "available";
  show("found", found);
  if (found) {
    setText("found-title", "Version " + state.version);
    setText("found-date", state.date ? "published " + state.date : "");
    setText("notes", state.notes || "This release has no notes.");
    setText("confirm-title", "Install version " + state.version + " now?");
    const note = {
      windows: "The Windows installer shows its progress, then Veyltrace opens again.",
      linux: "Linux may ask for your password to replace the installed package.",
      macos: "",
    };
    setText("confirm-platform", note[view.platform] ?? "");
  } else {
    show("confirm", false);
  }
  show("install", found && document.getElementById("confirm").hidden);
}

function errorDetails() {
  return [
    data.title,
    data.message,
    "Engine log: " + data.logPath,
    "App version: " + data.appVersion,
    "Engine build: " + data.commit,
    "",
    data.logTail || "",
  ].join("\n");
}

document.addEventListener("DOMContentLoaded", () => {
  const page = document.body.dataset.page;
  if (page === "error") renderError();
  if (page === "pair") renderPair();
  if (page === "updates") {
    window.__VT_UPDATE__ = renderUpdates;
    renderUpdates(data);
    // The switch saves at once; Rust answers with the new view.
    document.getElementById("auto-check").addEventListener("change", (event) => {
      window.location.href = ACTION_ORIGIN + (event.target.checked ? "auto-check-on" : "auto-check-off");
    });
    // Install asks first, on the page (no dialog permission needed).
    document.getElementById("install").addEventListener("click", () => {
      show("confirm", true);
      show("install", false);
      document.querySelector("#confirm button.primary").focus();
    });
    document.getElementById("confirm-cancel").addEventListener("click", () => {
      show("confirm", false);
      show("install", true);
      document.getElementById("install").focus();
    });
  }
  for (const button of document.querySelectorAll("button[data-action]")) {
    button.addEventListener("click", () => {
      window.location.href = ACTION_ORIGIN + encodeURIComponent(button.dataset.action);
    });
  }
  for (const button of document.querySelectorAll("button[data-copy]")) {
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(errorDetails());
        button.textContent = "Copied";
      } catch {
        button.textContent = "Copy failed";
      }
    });
  }
  // Without preventScroll, focus scrolls a page taller than its window down to the button, and the
  // window opens with its title cut off.
  const primary = Array.from(document.querySelectorAll("button.primary")).find((b) => b.offsetParent !== null);
  if (primary) primary.focus({ preventScroll: true });
});
