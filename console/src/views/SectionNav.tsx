// The run view's section bar (docs/06 §5.2): a sticky row of links to the parts of a finished run, so
// a phone does not scroll ten screens to reach the card or the receipt (v1.0 Android audit AND-05).
// A link scrolls to its part and gives it the focus without touching the URL: in the phone app's
// hash router a `#…` fragment reads as a page that does not exist, and each jump would add a history
// entry for the Back button to walk through. The part on screen is marked as the current one; while
// a jump scrolls, the part it jumps to stays marked, so the mark does not run through every part the
// smooth scroll passes (each change would reach a screen reader).
import { type MouseEvent, useEffect, useRef, useState } from "react";

import { useReducedMotion } from "../tokens";

/** The parts of a finished run, in page order; RunView puts each id on its part. */
export const RUN_SECTIONS = [
  { id: "run-verdict", label: "Verdict" },
  { id: "run-candidates", label: "Candidates" },
  { id: "run-graph", label: "Graph" },
  { id: "run-timeline", label: "Timeline" },
  { id: "run-card", label: "Card" },
  { id: "run-evidence", label: "Evidence" },
  { id: "run-receipt", label: "Receipt" },
] as const;

type SectionId = (typeof RUN_SECTIONS)[number]["id"];

/** A part counts as on screen once its top passes this share of the view below the sticky bars. */
const READING_LINE = 0.3; // a priori: the upper third, where the eye starts reading
/** A jump's scroll has stopped once no scroll event came for this long (a smooth scroll sends one
 * per frame). A priori; `scrollend`, where the browser has it, ends the wait sooner. */
const SETTLE_MS = 150;

/** The part being read: the last one whose top has passed the reading line under the sticky bars. */
function partOnScreen(barBottom: number): SectionId {
  const line = barBottom + (window.innerHeight - barBottom) * READING_LINE;
  let found: SectionId = RUN_SECTIONS[0].id;
  for (const { id } of RUN_SECTIONS) {
    const part = document.getElementById(id);
    if (part !== null && part.getBoundingClientRect().top <= line) found = id;
  }
  return found;
}

/** Scroll the bar sideways (on a phone it is wider than the screen) so `link` is in view. */
function revealInBar(bar: HTMLElement, link: HTMLElement, smooth: boolean): void {
  const left = link.offsetLeft;
  const right = left + link.offsetWidth;
  if (left >= bar.scrollLeft && right <= bar.scrollLeft + bar.clientWidth) return;
  bar.scrollTo({ left: Math.max(0, left - 16), behavior: smooth ? "smooth" : "auto" });
}

export function SectionNav() {
  const bar = useRef<HTMLElement>(null);
  const reduced = useReducedMotion();
  const [current, setCurrent] = useState<SectionId>(RUN_SECTIONS[0].id);
  // Set by a jump: the scroll that follows is the jump's own, not the person reading on.
  const hold = useRef<() => void>(() => undefined);
  useEffect(() => {
    let frame = 0;
    let jumping = false;
    let settle: ReturnType<typeof setTimeout> | undefined;
    const update = () => {
      frame = 0;
      if (!jumping) setCurrent(partOnScreen(bar.current?.getBoundingClientRect().bottom ?? 0));
    };
    const schedule = () => {
      if (frame === 0) frame = window.requestAnimationFrame(update);
    };
    const release = () => {
      clearTimeout(settle);
      jumping = false;
    };
    // Wait for the jump's scroll to stop; each scroll event of it starts the wait again.
    const wait = () => {
      clearTimeout(settle);
      settle = setTimeout(release, SETTLE_MS);
    };
    hold.current = () => {
      jumping = true;
      wait(); // a jump to where the page already is scrolls nothing
    };
    const onScroll = () => {
      if (jumping) wait();
      else schedule();
    };
    schedule();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("scrollend", release);
    window.addEventListener("resize", schedule);
    return () => {
      window.cancelAnimationFrame(frame);
      clearTimeout(settle);
      hold.current = () => undefined;
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("scrollend", release);
      window.removeEventListener("resize", schedule);
    };
  }, []);
  useEffect(() => {
    const link = bar.current?.querySelector<HTMLElement>(`a[href="#${current}"]`);
    if (bar.current !== null && link !== null && link !== undefined) revealInBar(bar.current, link, !reduced);
  }, [current, reduced]);
  const jump = (e: MouseEvent<HTMLAnchorElement>, id: SectionId) => {
    // A modified click (new tab or window) keeps the browser's own behaviour.
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const part = document.getElementById(id);
    if (part === null) return;
    e.preventDefault();
    hold.current();
    part.scrollIntoView({ block: "start", behavior: reduced ? "auto" : "smooth" });
    // The focus moves with the view, as for an in-page link: to the part's region, so Tab goes on
    // from there and a screen reader reads its name.
    const region = part.querySelector<HTMLElement>("section") ?? part;
    if (!region.hasAttribute("tabindex")) region.setAttribute("tabindex", "-1");
    region.focus({ preventScroll: true });
    setCurrent(id);
  };
  return (
    <nav aria-label="Run sections" className="section-nav" ref={bar}>
      <ul>
        {RUN_SECTIONS.map(({ id, label }) => (
          <li key={id}>
            <a
              href={`#${id}`}
              aria-current={current === id ? "location" : undefined}
              onClick={(e) => {
                jump(e, id);
              }}
            >
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
