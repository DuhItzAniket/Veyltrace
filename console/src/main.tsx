import "@fontsource-variable/inter";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import "./styles.css";
import { applyTheme, loadTheme } from "./theme";
import { startVault } from "./vault";

// Apply the saved theme before the first render, so a chosen dark theme does not flash light.
applyTheme(loadTheme(), false);

const root = document.getElementById("root");
if (root === null) {
  throw new Error("index.html has no #root element");
}
const render = (into: HTMLElement) => {
  createRoot(into).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
};
// The Android app loads its token from the vault first (at most a few seconds; it never rejects), so
// the first request already carries it. Elsewhere this settles at once.
void startVault().finally(() => {
  render(root);
});
