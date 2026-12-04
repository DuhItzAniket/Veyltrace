// Small shared pieces: error lines, loading skeleton, pager, chips, the drawer, and the links every
// number needs (docs/06 §5.3 rule 2: atoms link to their row, verdict fields to their definition).
// Status is always a word plus a shape; the colour only repeats it (rule 6).
import { type ReactNode, useEffect, useRef } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import type { RunStatus, Verdict } from "../../../contracts/generated/ts/api";
import { ApiError, GatewayUnreachable, isPinMismatch, isUnreachable } from "../api";
import { useGatewayAway } from "./away";

/** The technical side of an error, for the Details disclosure: never the first thing a person reads. */
export function errorDetail(error: Error): string {
  if (error instanceof GatewayUnreachable) return `No answer from ${error.origin} (${error.detail}).`;
  if (error instanceof ApiError) return `HTTP ${String(error.status)}, error code ${error.code}.`;
  return `${error.name}: ${error.message}`;
}

/** A disclosure with the developer detail of an error; closed by default. */
export function ErrorDetails(props: { error: Error; className?: string; children?: ReactNode }) {
  const { error, className = "error-details", children } = props;
  return (
    <details className={className}>
      <summary>Details</summary>
      <p className="small">
        <code>{errorDetail(error)}</code>
      </p>
      {children}
    </details>
  );
}

/**
 * An error in plain words, with the error code, HTTP status or the browser's own message behind
 * "Details". `action` says what failed: "load this" for a section, "start the run" for a button.
 */
export function Failure({ error, action = "load this" }: { error: Error; action?: string }) {
  const text = isUnreachable(error)
    ? `Could not ${action}: can't reach your Veyltrace server. Check that it is running, then try again.`
    : isPinMismatch(error)
      ? `Could not ${action}: the server's certificate is not the one this device paired with. Pair this device again on the Connection screen.`
      : error instanceof ApiError
        ? `Could not ${action}: ${error.message.replace(/\.$/, "")}.`
        : `Could not ${action}: something unexpected went wrong.`;
  return (
    <div role="alert" className="notice notice-bad">
      <span className="shape" aria-hidden="true">
        ✖
      </span>
      <div className="notice-body">
        <p>{text}</p>
        <ErrorDetails error={error} />
      </div>
    </div>
  );
}

/**
 * The error to show in place of a query's content. None while there is data: a failed refetch keeps
 * the last data on screen (`refreshError` says so). None when the server is only unreachable: the
 * offline banner says so once for the page, and the content loads by itself when the server answers.
 */
export function shownError(query: { data: unknown; error: Error | null }): Error | null {
  if (query.data !== undefined || query.error === null || isUnreachable(query.error)) return null;
  return query.error;
}

/**
 * The error of a refresh that failed while the last data stays on screen, when the gateway itself
 * answered (a 5xx, a 4xx). The offline banner speaks only for "no answer", so without this the old
 * data (a run's progress, the live tiles) would stay with no sign that it stopped updating.
 */
export function refreshError(query: { data: unknown; error: Error | null }): Error | null {
  if (query.data === undefined || query.error === null || isUnreachable(query.error)) return null;
  return query.error;
}

/** One small line over data that a refresh could not update: the reason, the code under Details. */
export function RefreshFailure({ error }: { error: Error }) {
  const reason =
    error instanceof ApiError ? error.message.replace(/\.$/, "") : "something unexpected went wrong";
  return (
    <div role="status" className="refresh-failed">
      <span className="shape" aria-hidden="true">
        ▲
      </span>
      <div className="notice-body">
        <p>Could not refresh: {reason}. This is the last data that loaded.</p>
        <ErrorDetails error={error} />
      </div>
    </div>
  );
}

/** In place of a loading skeleton while the gateway is away: the part has no data and waits. */
export function WaitingForServer({ className }: { className?: string | undefined }) {
  return (
    <p className={["skeleton-waiting", "muted", className ?? ""].filter((c) => c !== "").join(" ")}>
      Waiting for your Veyltrace server: this part loads when it answers.
    </p>
  );
}

/**
 * Grey bars where content is still loading, so a slow answer never reads as a missing or failed
 * one. Screen readers get `label`; the bars are decoration. `block` is one tall bar (a chart).
 * While the gateway is away (the offline banner is up) nothing is loading: the part has no data and
 * gets it when the server answers, so it says that instead.
 */
export function Skeleton(props: { label: string; lines?: number; block?: boolean; className?: string }) {
  const { label, lines = 3, block = false, className } = props;
  const away = useGatewayAway();
  // A skeleton with no label stands beside one that has it (a row of tiles): one sentence is enough.
  if (away && label === "") return null;
  if (away) return <WaitingForServer className={className} />;
  const classes = ["skeleton", block ? "skeleton-block" : "", className ?? ""].filter((c) => c !== "");
  return (
    <div className={classes.join(" ")}>
      {label !== "" && <p className="visually-hidden">{label}</p>}
      {Array.from({ length: block ? 1 : lines }, (_, i) => (
        <span key={i} className="skeleton-bar" aria-hidden="true" />
      ))}
    </div>
  );
}

/** History state of an entry this app pushed to open a sheet, so closing the sheet can go back. */
export const SHEET = { sheet: true } as const;

function pushedSheet(state: unknown): boolean {
  return typeof state === "object" && state !== null && "sheet" in state && state.sheet === true;
}

/**
 * Close a sheet that search keys opened (`?trial=`, `?atom=`). When this app opened it, go back, so
 * Close and the Back button leave the same history; when a link opened it, drop the keys in place.
 */
export function useCloseSheet(keys: readonly string[]): () => void {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  return () => {
    if (pushedSheet(location.state)) {
      void navigate(-1);
      return;
    }
    const next = new URLSearchParams(params);
    for (const key of keys) next.delete(key);
    setParams(next, { replace: true });
  };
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
    <Link to={{ search: searchWith({ atom: id }) }} state={SHEET} aria-label={label}>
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
      state={SHEET}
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

/** Scroll to a glossary definition, mark it and give it the focus, leaving the URL as it is. */
function showDefinition(target: HTMLElement): void {
  for (const marked of document.querySelectorAll(".glossary .is-target"))
    marked.classList.remove("is-target");
  target.classList.add("is-target");
  target.scrollIntoView({ block: "center" });
  target.focus({ preventScroll: true });
}

/**
 * A verdict field value linked to its one-line definition in the run view's glossary. Shown at the
 * stored precision: rounding could move a value across a decision threshold (e.g. margin 0.29996
 * rounded to 0.3 would read as meeting c_high). The jump does not touch the URL: in the phone app's
 * hash router a `#def-…` fragment reads as a page that does not exist, and each jump would add a
 * history entry for the Back button to walk through.
 */
export function Field({ name, value }: { name: string; value: number | null }) {
  return (
    <a
      href={`#def-${name}`}
      title={value === null ? "null (+∞)" : undefined}
      onClick={(e) => {
        const target = document.getElementById(`def-${name}`);
        // A modified click (new tab or window) keeps the browser's own behaviour.
        if (target === null || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        showDefinition(target);
      }}
    >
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

/**
 * Previous and Next for a paged list. `limit` is the forward step; `back`, the step of "Previous
 * page", defaults to it. A page that can show more rows than it opens with (the phone evidence
 * table) steps back by the rows it opens with, which is never more than the previous page showed.
 */
export function Pager(props: {
  offset: number;
  limit: number;
  total: number;
  onPage: (offset: number) => void;
  back?: number;
}) {
  const { offset, limit, total, onPage, back = limit } = props;
  if (offset === 0 && limit >= total) return null; // one page: nothing to move to
  return (
    <nav aria-label="Pages" className="pager">
      <span className="pager-buttons">
        <button
          type="button"
          className="btn btn-small"
          disabled={offset === 0}
          onClick={() => {
            onPage(Math.max(0, offset - back));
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
