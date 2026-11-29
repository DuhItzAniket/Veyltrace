// Small shared pieces: error line, pager, chips, the drawer, and the links every number needs
// (docs/06 §5.3 rule 2: atoms link to their row, verdict fields to their definition). Status is
// always a word plus a shape; the colour only repeats it (rule 6).
import { type ReactNode, useEffect, useRef } from "react";
import { Link, useSearchParams } from "react-router";

import type { RunStatus, Verdict } from "../../../contracts/generated/ts/api";
import { ApiError } from "../api";

export function Failure({ error }: { error: Error }) {
  const code = error instanceof ApiError ? ` (${error.code})` : "";
  return (
    <div role="alert" className="notice notice-bad">
      <span className="shape" aria-hidden="true">
        ✖
      </span>
      <p>
        Could not load{code}: {error.message}
      </p>
    </div>
  );
}

/** Display only: 4 significant digits; the full artifact value stays in the title. */
export function num(x: number): string {
  return Number(x.toPrecision(4)).toString();
}

/** URL search with one key set (or removed), so selection survives in a shared link. */
export function useSearchWith(): (changes: Record<string, string | null>) => string {
  const [params] = useSearchParams();
  return (changes) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) next.delete(key);
      else next.set(key, value);
    }
    return `?${next.toString()}`;
  };
}

export function AtomLink({ id, label }: { id: string; label?: string }) {
  const searchWith = useSearchWith();
  return (
    <Link to={{ search: searchWith({ atom: id }) }} aria-label={label}>
      <code>{id}</code>
    </Link>
  );
}

/** Any content that opens an atom's drawer, e.g. a number or a matrix cell (06 §5.3 rule 2). */
export function AtomTextLink(props: { id: string; label?: string; className?: string; children: ReactNode }) {
  const searchWith = useSearchWith();
  return (
    <Link
      to={{ search: searchWith({ atom: props.id }) }}
      aria-label={props.label}
      className={props.className}
      title={props.id}
    >
      {props.children}
    </Link>
  );
}

/** A full SHA-256 (or other hash) in monospace, wrapping on narrow screens; "none" for null. */
export function HashText({ value }: { value: string | null | undefined }) {
  if (value === null || value === undefined) return <span className="muted">none</span>;
  return <code className="hash-full">{value}</code>;
}

/**
 * A verdict field value linked to its one-line definition in the run view's glossary. Shown at the
 * stored precision: rounding could move a value across a decision threshold (e.g. margin 0.29996
 * rounded to 0.3 would read as meeting c_high).
 */
export function Field({ name, value }: { name: string; value: number | null }) {
  return (
    <a href={`#def-${name}`} title={value === null ? "null (+∞)" : undefined}>
      {value === null ? "∞" : String(value)}
    </a>
  );
}

export type Tone = "ok" | "warn" | "bad" | "info" | "neutral" | "off" | "present";

/** A pill with a shape and a word; `shape` is decorative because the word says the same. */
export function Chip({ tone, shape, children }: { tone: Tone; shape?: string; children: ReactNode }) {
  return (
    <span className={`chip chip-${tone}`}>
      {shape !== undefined && (
        <span className="shape" aria-hidden="true">
          {shape}
        </span>
      )}
      {children}
    </span>
  );
}

type Status = Verdict["status"];
export const STATUS_SHAPE: Record<Status, string> = {
  CONFIRMED: "✔",
  LIKELY: "◐",
  INCONCLUSIVE: "?",
  NO_FAULT: "∅",
};
const STATUS_TONE: Record<Status, Tone> = {
  CONFIRMED: "ok",
  LIKELY: "info",
  INCONCLUSIVE: "warn",
  NO_FAULT: "neutral",
};

export function StatusChip({ status }: { status: Status }) {
  return (
    <Chip tone={STATUS_TONE[status]} shape={STATUS_SHAPE[status]}>
      {status}
    </Chip>
  );
}

const STATE_SHAPE: Record<RunStatus["state"], [Tone, string]> = {
  queued: ["neutral", "○"],
  running: ["info", "◔"],
  done: ["ok", "●"],
  failed: ["bad", "✖"],
};

export function RunStateChip({ state }: { state: RunStatus["state"] }) {
  const [tone, shape] = STATE_SHAPE[state];
  return (
    <Chip tone={tone} shape={shape}>
      {state}
    </Chip>
  );
}

/** AI mode as text: "off" is dashed (no model ran); record and replay name what the model did. */
export function AiModeChip({ mode }: { mode: RunStatus["ai_mode"] }) {
  return <Chip tone={mode === "off" ? "off" : "info"}>AI {mode}</Chip>;
}

/**
 * A side sheet (full screen on a phone) for the trial and atom details: a modal dialog. Focus moves
 * to its heading when it opens, Tab and Shift+Tab stay inside it, and on close focus returns to the
 * control that opened it. Escape, the close button or the scrim close it. Sheets can stack (an atom
 * opened from a trial); the newest is on top, and Escape and the focus trap act only on that one.
 */
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Drawer(props: { label: string; title: ReactNode; onClose: () => void; children: ReactNode }) {
  const { label, title, onClose, children } = props;
  const heading = useRef<HTMLHeadingElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  // The opener, captured before focus moves into the sheet, gets focus back when the sheet closes.
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => {
      if (opener?.isConnected === true) opener.focus();
    };
  }, []);
  useEffect(() => {
    heading.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      const drawers = document.querySelectorAll(".drawer");
      const sheet = heading.current?.closest(".drawer");
      if (sheet == null || drawers[drawers.length - 1] !== sheet) return;
      if (e.key === "Escape") {
        close.current();
        return;
      }
      if (e.key !== "Tab") return;
      const focusable = Array.from(sheet.querySelectorAll<HTMLElement>(FOCUSABLE));
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (first === undefined || last === undefined) return;
      const active = document.activeElement;
      if (e.shiftKey && (active === first || active === heading.current || !sheet.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !sheet.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [label]);
  return (
    <>
      {/* Pointer shortcut only; keyboard users have Escape and the Close button. */}
      <div className="scrim" aria-hidden="true" onClick={onClose} />
      <section role="dialog" aria-modal="true" aria-label={label} className="drawer">
        <div className="drawer-head">
          <h3 ref={heading} tabIndex={-1}>
            {title}
          </h3>
          <button type="button" className="btn btn-ghost btn-small" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="drawer-body">{children}</div>
      </section>
    </>
  );
}

export function Pager(props: {
  offset: number;
  limit: number;
  total: number;
  onPage: (offset: number) => void;
}) {
  const { offset, limit, total, onPage } = props;
  if (offset === 0 && limit >= total) return null; // one page: nothing to move to
  return (
    <nav aria-label="Pages" className="pager">
      <span className="pager-buttons">
        <button
          type="button"
          className="btn btn-small"
          disabled={offset === 0}
          onClick={() => {
            onPage(Math.max(0, offset - limit));
          }}
        >
          Previous page
        </button>
        <button
          type="button"
          className="btn btn-small"
          disabled={offset + limit >= total}
          onClick={() => {
            onPage(offset + limit);
          }}
        >
          Next page
        </button>
      </span>
    </nav>
  );
}
