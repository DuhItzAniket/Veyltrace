// Keyboard shortcuts and their on-screen list (#685, ADR decision 7; docs/06 §5.4): `?` lists them,
// `/` goes to search, `g` then a letter opens a page, `j` and `k` step through the parts of a run,
// and Escape closes dialogs (the dialogs themselves handle it, ui.tsx Drawer). A shortcut never
// fires while the person types in a field, with Ctrl, Alt or ⌘ held, or while a dialog is open (it
// would act on the page behind it). The list is a modal dialog: it takes the focus, keeps Tab
// inside, and gives the focus back on close. Other parts of the console open it with
// `openShortcuts()` (a `veyltrace:shortcuts` event on `window`), e.g. a link in Help.
import "./Shortcuts.css";

import { useEffect, useRef, useState } from "react";
import { type NavigateFunction, useNavigate } from "react-router";

import { HEADER_SEARCH_COLLAPSED, SEARCH_FIELD } from "./Search";
import { Drawer } from "./ui";

/** Dispatched on `window` to open the list of shortcuts. */
export const SHORTCUTS_EVENT = "veyltrace:shortcuts";

/** Open the list of keyboard shortcuts (a Help link or button, say). */
export function openShortcuts(): void {
  window.dispatchEvent(new Event(SHORTCUTS_EVENT));
}

/** The second key after `g`, the page it opens and its name. */
export const GO_TO: readonly { key: string; path: string; page: string }[] = [
  { key: "c", path: "/", page: "Cases" },
  { key: "l", path: "/live", page: "Live" },
  { key: "d", path: "/devices", page: "Devices" },
  { key: "i", path: "/import", page: "Import" },
  { key: "h", path: "/help", page: "Help" },
  { key: "s", path: "/settings", page: "Settings" },
];

/** How long `g` waits for its second key (a priori: a deliberate two-key press, as in mail apps). */
const SEQUENCE_MS = 1500;

/**
 * Input types that take typed text (the browser reads an unknown type as "text"). A radio, checkbox,
 * button, range, colour or file input takes no text, so the shortcuts still work on it.
 */
const TEXT_INPUTS = new Set([
  "text",
  "search",
  "email",
  "url",
  "tel",
  "password",
  "number",
  "date",
  "datetime-local",
  "month",
  "week",
  "time",
]);

/** True when a key press belongs to a field: a text input, a text area, a select or editable text. */
export function typingIn(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || target.closest("[contenteditable]:not([contenteditable='false'])") !== null)
    return true;
  const field = target.closest("input, textarea, select");
  if (field instanceof HTMLInputElement) return TEXT_INPUTS.has(field.type);
  return field !== null;
}

/**
 * `/`: the search page's own field when it is open, else the header's field, except where the
 * header shows only an icon (a narrow window or a phone, Search.css), so the search page opens.
 */
function focusSearch(navigate: NavigateFunction): void {
  const page = document.querySelector<HTMLInputElement>(`.search-page ${SEARCH_FIELD}`);
  const narrow =
    typeof window.matchMedia === "function" && window.matchMedia(HEADER_SEARCH_COLLAPSED).matches;
  const header = narrow ? null : document.querySelector<HTMLInputElement>(SEARCH_FIELD);
  // The printable report hides the header (App.tsx): its field cannot take the focus there.
  const field = page ?? (header?.closest("[hidden]") === null ? header : null);
  if (field === null) {
    void navigate("/search");
    return;
  }
  field.focus();
  field.select();
}

/** `j` and `k`: the next or previous link of the run view's section bar (SectionNav.tsx), clicked,
 * so the jump scrolls and moves the focus as a click does. False when there is no section bar. */
function stepSection(step: 1 | -1): boolean {
  const links = Array.from(document.querySelectorAll<HTMLAnchorElement>(".section-nav a"));
  if (links.length === 0) return false;
  const at = links.findIndex((a) => a.getAttribute("aria-current") === "location");
  const next = links[Math.min(links.length - 1, Math.max(0, at + step))];
  if (next === undefined || next.getAttribute("aria-current") === "location") return true;
  next.click();
  return true;
}

function Keys({ keys }: { keys: readonly string[] }) {
  return (
    <span className="shortcut-keys">
      {keys.map((k, i) => (
        <span key={k}>
          {i > 0 && <span className="muted"> then </span>}
          <kbd>{k}</kbd>
        </span>
      ))}
    </span>
  );
}

const LIST: readonly { keys: readonly string[]; action: string }[] = [
  { keys: ["?"], action: "Show this list" },
  { keys: ["/"], action: "Search cases and runs" },
  ...GO_TO.map((g) => ({ keys: ["g", g.key], action: `Go to ${g.page}` })),
  { keys: ["j"], action: "Next part of a run (on a run page)" },
  { keys: ["k"], action: "Previous part of a run (on a run page)" },
  { keys: ["Esc"], action: "Close a dialog or a panel" },
];

function ShortcutList() {
  return (
    <>
      <p className="muted">
        Shortcuts do nothing while you type in a field, or while Ctrl, Alt or ⌘ is held down.
      </p>
      <table className="shortcut-table">
        <caption className="visually-hidden">Keyboard shortcuts</caption>
        <thead>
          <tr>
            <th scope="col">Keys</th>
            <th scope="col">What they do</th>
          </tr>
        </thead>
        <tbody>
          {LIST.map((s) => (
            <tr key={s.keys.join(" ")}>
              <td>
                <Keys keys={s.keys} />
              </td>
              <td>{s.action}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** Listens for the console's keyboard shortcuts and shows their list on `?` or `openShortcuts()`. */
export function Shortcuts() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  // True for SEQUENCE_MS after `g`, waiting for the page's letter.
  const going = useRef(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stopGoing = () => {
      clearTimeout(timer);
      going.current = false;
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.isComposing) return;
      if (typingIn(e.target)) return;
      // A dialog is open: its own keys (Escape, Tab) are the only ones that act.
      if (document.querySelector('[aria-modal="true"]') !== null) return;
      if (going.current) {
        stopGoing();
        const to = GO_TO.find((g) => g.key === e.key);
        if (to !== undefined) {
          e.preventDefault();
          void navigate(to.path);
        }
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setOpen(true);
      } else if (e.key === "/") {
        e.preventDefault(); // the browser's quick find
        focusSearch(navigate);
      } else if (e.key === "g") {
        going.current = true;
        timer = setTimeout(stopGoing, SEQUENCE_MS);
      } else if ((e.key === "j" || e.key === "k") && stepSection(e.key === "j" ? 1 : -1)) {
        e.preventDefault();
      }
    };
    const onOpen = () => {
      setOpen(true);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener(SHORTCUTS_EVENT, onOpen);
    return () => {
      stopGoing();
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(SHORTCUTS_EVENT, onOpen);
    };
  }, [navigate]);
  if (!open) return null;
  return (
    <Drawer
      label="Keyboard shortcuts"
      title="Keyboard shortcuts"
      onClose={() => {
        setOpen(false);
      }}
    >
      <ShortcutList />
    </Drawer>
  );
}
