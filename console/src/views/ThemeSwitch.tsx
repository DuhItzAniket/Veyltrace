// The theme switch (docs/06 §5.4, §5.6): light, dark or the system's choice, saved per device.
import type { ReactNode } from "react";

import { THEME_CHOICES, type ThemeChoice, applyTheme, useThemeChoice } from "../theme";

const THEME_ICON: Record<ThemeChoice, ReactNode> = {
  light: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <circle cx="8" cy="8" r="3.2" fill="currentColor" />
      <g stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
        <path d="M8 1.2v1.6M8 13.2v1.6M1.2 8h1.6M13.2 8h1.6M3.2 3.2l1.1 1.1M11.7 11.7l1.1 1.1M3.2 12.8l1.1-1.1M11.7 4.3l1.1-1.1" />
      </g>
    </svg>
  ),
  dark: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M13.5 10.2A6 6 0 0 1 5.8 2.5a6 6 0 1 0 7.7 7.7Z" fill="currentColor" />
    </svg>
  ),
  system: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <rect
        x="1.5"
        y="2.5"
        width="13"
        height="9"
        rx="1.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
      />
      <path d="M5.5 14h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  ),
};
const THEME_LABEL: Record<ThemeChoice, string> = { light: "Light", dark: "Dark", system: "System" };

/**
 * Light, dark or system. `name` keeps two switches on one page (the header and the Connection
 * screen) apart as radio groups; both show the same choice.
 */
export function ThemeSwitch({ name = "theme", large = false }: { name?: string; large?: boolean }) {
  const choice = useThemeChoice();
  return (
    <fieldset className={large ? "theme-switch theme-switch-large" : "theme-switch"}>
      <legend>Theme</legend>
      {THEME_CHOICES.map((c) => (
        <label key={c} title={`${THEME_LABEL[c]} theme`}>
          <input
            type="radio"
            name={name}
            value={c}
            checked={choice === c}
            onChange={() => {
              applyTheme(c);
            }}
          />
          {THEME_ICON[c]}
          <span className="label-text">{THEME_LABEL[c]}</span>
        </label>
      ))}
    </fieldset>
  );
}
