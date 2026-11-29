// Theme preference (docs/06 §5.4): light, dark or the system's choice (the default). Saved per device
// in localStorage; applied as `data-theme` on <html>, which the tokens in styles.css key off.

export type ThemeChoice = "light" | "dark" | "system";
export const THEME_CHOICES: readonly ThemeChoice[] = ["light", "dark", "system"];

const KEY = "veyltrace.theme";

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
  if (!persist) return;
  try {
    if (choice === "system") window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, choice);
  } catch {
    // Storage blocked: the choice holds for this page load only.
  }
}
