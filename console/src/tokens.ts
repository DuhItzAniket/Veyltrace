// Design tokens for canvas renderers (docs/06 §5.4): Cytoscape and ECharts take colours as JS
// values, not CSS, so the graph and the chart read the same custom properties styles.css defines
// and re-read them when the theme changes (the `data-theme` switch or the system preference).
import { useEffect, useState } from "react";

export interface Tokens {
  bg: string;
  surface: string;
  surface2: string;
  border: string;
  text: string;
  textMuted: string;
  brand: string;
  brandStrong: string;
  brandWeak: string;
  link: string;
  warn: string;
  bad: string;
  info: string;
  neutral: string;
  font: string;
  mono: string;
}

// Fallbacks are the light theme of styles.css, for a document without computed styles (tests).
const FALLBACK: Tokens = {
  bg: "#ffffff",
  surface: "#f6f8f7",
  surface2: "#edf1ef",
  border: "#dfe4e1",
  text: "#141918",
  textMuted: "#56605c",
  brand: "#00ae42",
  brandStrong: "#00873a",
  brandWeak: "#e5f6eb",
  link: "#007a34",
  warn: "#9a5b00",
  bad: "#c0262d",
  info: "#2f5d8a",
  neutral: "#56605c",
  font: "system-ui, sans-serif",
  mono: "monospace",
};

const NAMES: Record<keyof Tokens, string> = {
  bg: "--bg",
  surface: "--surface",
  surface2: "--surface-2",
  border: "--border",
  text: "--text",
  textMuted: "--text-muted",
  brand: "--brand",
  brandStrong: "--brand-strong",
  brandWeak: "--brand-weak",
  link: "--link",
  warn: "--warn",
  bad: "--bad",
  info: "--info",
  neutral: "--neutral",
  font: "--font",
  mono: "--mono",
};

export function readTokens(): Tokens {
  const style = getComputedStyle(document.documentElement);
  const out = { ...FALLBACK };
  for (const key of Object.keys(NAMES) as (keyof Tokens)[]) {
    const value = style.getPropertyValue(NAMES[key]).trim();
    if (value !== "") out[key] = value;
  }
  return out;
}

function media(query: string): MediaQueryList | null {
  return typeof window.matchMedia === "function" ? window.matchMedia(query) : null;
}

/** The current tokens, refreshed when `data-theme` or the system colour scheme changes. */
export function useTokens(): Tokens {
  const [tokens, setTokens] = useState(readTokens);
  useEffect(() => {
    const refresh = () => {
      setTokens(readTokens());
    };
    const observer = new MutationObserver(refresh);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const scheme = media("(prefers-color-scheme: dark)");
    scheme?.addEventListener("change", refresh);
    return () => {
      observer.disconnect();
      scheme?.removeEventListener("change", refresh);
    };
  }, []);
  return tokens;
}

/** Whether a media query matches, updated when that changes; false where there is no matchMedia. */
export function useMediaQuery(text: string): boolean {
  const [matches, setMatches] = useState(() => media(text)?.matches ?? false);
  useEffect(() => {
    const query = media(text);
    const update = () => {
      setMatches(query?.matches ?? false);
    };
    query?.addEventListener("change", update);
    return () => {
      query?.removeEventListener("change", update);
    };
  }, [text]);
  return matches;
}

/** True when the person asked for reduced motion (06 §5.4): renderers then skip animation. */
export function useReducedMotion(): boolean {
  return useMediaQuery("(prefers-reduced-motion: reduce)");
}

/** The phone layout of styles.css (its `max-width: 760px` rules), for the parts that change in code. */
export const NARROW_SCREEN = "(max-width: 760px)";

/** True on a phone-sized screen (NARROW_SCREEN): the evidence table then starts collapsed. */
export function useNarrowScreen(): boolean {
  return useMediaQuery(NARROW_SCREEN);
}
