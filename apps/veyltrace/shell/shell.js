// Desktop shell pages. Rust passes data in `window.__VT__` through an initialization script and
// receives button presses as navigations to http://shell-action.invalid/<name>, which it cancels.
// The app registers no commands and grants no IPC permissions, to these pages or to the console.
"use strict";

const ACTION_ORIGIN = "http://shell-action.invalid/";
const data = window.__VT__ || {};

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value == null ? "" : String(value);
}

// An address is copied by hand, so it may wrap only after ':' or '/', never inside the host or port.
function setUrl(id, value) {
  const el = document.getElementById(id);
  if (!el) return;
  el.replaceChildren();
  for (const part of String(value == null ? "" : value).split(/(?<=[:/])/)) {
    el.append(document.createTextNode(part), document.createElement("wbr"));
  }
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
  if (data.confirm) {
    // Nothing is minted until the person presses Create token (a new token un-pairs every phone).
    document.getElementById("confirm").hidden = false;
    document.getElementById("done").hidden = true;
    document.getElementById("confirm-restart").hidden = !data.lan;
    document.getElementById("confirm-lan").hidden = !data.enableLan;
    const create = document.getElementById("confirm-create");
    create.dataset.action = data.enableLan ? "new-token-lan" : "new-token";
    if (data.enableLan) create.textContent = "Create token and listen on the network";
    return;
  }
  if (!data.ok) {
    document.getElementById("failed").hidden = false;
    setText("failed-message", data.message);
    const output = document.getElementById("output");
    output.textContent = data.output || "";
    output.hidden = !data.output;
    return;
  }
  document.getElementById("paired").hidden = false;
  document.getElementById("lan-off").hidden = Boolean(data.lan);
  document.getElementById("lan-on").hidden = !data.lan;
  setUrl("url", data.url);
  setText("token", data.token);
  // The SVG comes from Rust's QR encoder; as an <img> it cannot run script either way.
  document.getElementById("qr").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(data.qrSvg || "");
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
