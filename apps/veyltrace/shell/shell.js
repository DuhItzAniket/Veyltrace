// Desktop shell pages. Rust passes data in `window.__VT__` through an initialization script and
// receives button presses as navigations to http://shell-action.invalid/<name>, which it cancels.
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
