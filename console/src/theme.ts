// Theme preference (docs/06 §5.4): light, dark or the system's choice (the default). Saved per device
// in localStorage; applied as `data-theme` on <html>, which the tokens in styles.css key off. The
// header switch and the Connection screen's Appearance choice show the same value (`useThemeChoice`).
import { useSyncExternalStore } from "react";

export type ThemeChoice = "light" | "dark" | "system";
export const THEME_CHOICES: readonly ThemeChoice[] = ["light", "dark", "system"];

const KEY = "veyltrace.theme";
const CHANGED = "veyltrace:theme";

let current: ThemeChoice | null = null;

function subscribe(onChange: () => void): () => void {
  window.addEventListener(CHANGED, onChange);
  return () => {
    window.removeEventListener(CHANGED, onChange);
  };
}

/** The theme choice in effect, re-rendering every switch when any of them changes it. */
export function useThemeChoice(): ThemeChoice {
  return useSyncExternalStore(subscribe, () => current ?? loadTheme());
}

export function loadTheme(): ThemeChoice {
  try {
    const raw = window.localStorage.getItem(KEY);
    return THEME_CHOICES.find((c) => c === raw) ?? "system";
  } catch {
    return "system";
  }
}

/** Apply the choice to the document and remember it; "system" removes the override. */
export function applyTheme(choice: ThemeChoice, persist = true): void {
  const root = document.documentElement;
  if (choice === "system") delete root.dataset.theme;
  else root.dataset.theme = choice;
  current = choice;
  window.dispatchEvent(new Event(CHANGED));
  if (!persist) return;
  try {
    if (choice === "system") window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, choice);
  } catch {
    // Storage blocked: the choice holds for this page load only.
  }
}

/** The theme on screen now: the choice, or for "system" what the operating system asks for. */
export function resolvedTheme(): "light" | "dark" {
  const choice = current ?? loadTheme();
  if (choice !== "system") return choice;
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}
