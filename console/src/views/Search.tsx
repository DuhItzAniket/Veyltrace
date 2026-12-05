// Search across cases and runs (docs/06 §5.2 "/search"; #685, ADR decision 6): one request to the
// gateway's `GET /search`, which matches every word of the query against case and run facts of
// every dataset. The query lives in the URL (`?q=`, replaced while typing, so Back leaves the page
// rather than undoing letters); results come in two groups, Cases and Runs, with the matched parts
// marked. Arrow keys move between the input and the results, Home and End jump to the ends, and
// Escape goes back to the input. The verdict word and the root service are the run's own
// verdict.json values, sent by the gateway; nothing here judges a run.
// `HeaderSearch` is the compact field in the app header (an icon button on a phone).
import "./Search.css";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type KeyboardEvent, type ReactNode, type SyntheticEvent, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import type { SearchCase, SearchRun } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { useDocumentTitle } from "../title";
import { PAGE as CASES_PAGE } from "./CaseList";
import { AiModeChip, Chip, Failure, RunStateChip, Skeleton, StatusChip, shownError } from "./ui";

/** Wait this long after the last key before asking the gateway (a priori: a typing pause). */
const DEBOUNCE_MS = 200;
/** The inputs `/` focuses (Shortcuts.tsx): the header's field, or the search page's own. */
export const SEARCH_FIELD = "input[data-search-field]";
/** Where the header shows an icon button instead of its field (Search.css keeps the same width). */
export const HEADER_SEARCH_COLLAPSED = "(max-width: 1100px)";

/** One piece of a text: `hit` when it is part of a match of some query word. */
export interface Part {
  text: string;
  hit: boolean;
}

/** The words of a query as the gateway reads them: case-folded, split on white space. */
export function queryTerms(query: string): string[] {
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter((t) => t !== "");
}

/**
 * `text` cut into marked and unmarked pieces: every place any of `terms` occurs is marked. Lower
 * case can be longer than the text ("İ" becomes "i" and a combining dot), so each character is
 * lowered alone and every position of the lowered text keeps the span of its original character.
 */
export function matchParts(text: string, terms: readonly string[]): Part[] {
  let lower = "";
  const from: number[] = []; // per code unit of `lower`: where its character starts in `text`
  const to: number[] = []; // ... and where it ends
  let i = 0;
  for (const char of text) {
    const low = char.toLowerCase();
    from.push(...new Array<number>(low.length).fill(i));
    to.push(...new Array<number>(low.length).fill(i + char.length));
    lower += low;
    i += char.length;
  }
  const marked = new Array<boolean>(text.length).fill(false);
  for (const term of terms) {
    if (term === "") continue;
    for (let at = lower.indexOf(term); at !== -1; at = lower.indexOf(term, at + 1)) {
      marked.fill(true, from[at] ?? 0, to[at + term.length - 1] ?? text.length);
    }
  }
  const parts: Part[] = [];
  for (let i = 0; i < text.length; i += 1) {
    const hit = marked[i] === true;
    const last = parts[parts.length - 1];
    if (last?.hit === hit) last.text += text.charAt(i);
    else parts.push({ text: text.charAt(i), hit });
  }
  return parts;
}

/** `text` with its matches in <mark> (the words themselves still read as one text). */
function Marked({ text, terms }: { text: string; terms: readonly string[] }) {
  return <>{matchParts(text, terms).map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : p.text))}</>;
}

/** `value` once it has not changed for `ms`, and a function that takes it at once. */
function useSettled(value: string, ms: number): [string, () => void] {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (value === settled) return;
    const timer = setTimeout(() => {
      setSettled(value);
    }, ms);
    return () => {
      clearTimeout(timer);
    };
  }, [value, settled, ms]);
  return [
    settled,
    () => {
      setSettled(value);
    },
  ];
}

/** The case list page that holds the case: its dataset, at the offset of its page. */
function caseHref(c: SearchCase): string {
  const offset = Math.floor(c.index / CASES_PAGE) * CASES_PAGE;
  const dataset = encodeURIComponent(c.dataset);
  return offset === 0 ? `/?dataset=${dataset}` : `/?dataset=${dataset}&offset=${String(offset)}`;
}

/** "2026-12-05 03:10 UTC" from the gateway's `YYYY-MM-DDThh:mm:ssZ`. */
function shortTime(iso: string): string {
  return `${iso.slice(0, 16).replace("T", " ")} UTC`;
}

function runs_(n: number): string {
  return `${String(n)} ${n === 1 ? "run" : "runs"}`;
}

function CaseHit({ c, terms }: { c: SearchCase; terms: readonly string[] }) {
  return (
    <Link to={caseHref(c)} className="search-hit">
      <span className="search-hit-main">
        <code>
          <Marked text={c.case_id} terms={terms} />
        </code>{" "}
        <span>
          <Marked text={c.dataset} terms={terms} />
        </span>
      </span>{" "}
      <span className="search-hit-facts">
        {c.system === null ? (
          <span className="muted">system unknown</span>
        ) : (
          <Chip tone="neutral">
            <Marked text={c.system} terms={terms} />
          </Chip>
        )}{" "}
        <span className="muted">{c.runs === 0 ? "no runs yet" : runs_(c.runs)}</span>
      </span>
    </Link>
  );
}

/** The run's root as its verdict names it: a root cause, or the leading candidate of INCONCLUSIVE. */
function RootText({ run, terms }: { run: SearchRun; terms: readonly string[] }) {
  if (run.root_service === null) return null;
  const label = run.status === "INCONCLUSIVE" ? "leading candidate" : "root";
  return (
    <span>
      {label} <Marked text={run.root_service} terms={terms} />
    </span>
  );
}

function RunHit({ run, terms }: { run: SearchRun; terms: readonly string[] }) {
  return (
    <Link to={`/runs/${run.run_id}`} className="search-hit">
      <span className="search-hit-main">
        <code>
          <Marked text={run.run_id} terms={terms} />
        </code>{" "}
        <RunStateChip state={run.state} /> <AiModeChip mode={run.ai_mode} />
        {run.status !== null && (
          <>
            {" "}
            <StatusChip status={run.status} />
          </>
        )}{" "}
        <RootText run={run} terms={terms} />
      </span>{" "}
      <span className="search-hit-facts muted">
        case{" "}
        <code>
          <Marked text={run.case_id} terms={terms} />
        </code>{" "}
        · <Marked text={run.dataset} terms={terms} />
        {run.finished_at !== null && (
          <>
            {" "}
            · finished <time dateTime={run.finished_at}>{shortTime(run.finished_at)}</time>
          </>
        )}
      </span>
    </Link>
  );
}

function More({ shown, total, what }: { shown: number; total: number; what: string }) {
  if (total <= shown) return null;
  return (
    <p className="muted search-more">
      Showing the first {shown} of {total} {what}. Add a word to narrow the search.
    </p>
  );
}

/** "1 case and 2 runs match “pay”." for the status line. */
function summary(cases: number, runs: number, query: string): string {
  const c = `${String(cases)} ${cases === 1 ? "case" : "cases"}`;
  const r = runs_(runs);
  return `${c} and ${r} match “${query.trim()}”.`;
}

/** Move the focus between the input and the results with the arrow keys, Home, End and Escape. */
function onResultsKey(e: KeyboardEvent<HTMLElement>, input: HTMLInputElement | null): void {
  const container = e.currentTarget;
  const hits = Array.from(container.querySelectorAll<HTMLAnchorElement>("a.search-hit"));
  const active = document.activeElement;
  const at = hits.findIndex((h) => h === active);
  const onInput = active === input;
  if (!onInput && at === -1) return;
  let next: HTMLElement | null | undefined;
  if (e.key === "ArrowDown") next = onInput ? hits[0] : hits[at + 1];
  else if (e.key === "ArrowUp" && !onInput) next = at === 0 ? input : hits[at - 1];
  else if (e.key === "Home" && !onInput) next = hits[0];
  else if (e.key === "End" && !onInput) next = hits[hits.length - 1];
  else if (e.key === "Escape" && !onInput) next = input;
  else return;
  e.preventDefault(); // the arrows would also scroll the page
  next?.focus();
}

export function Search() {
  useDocumentTitle("Search");
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const [asked, askNow] = useSettled(query, DEBOUNCE_MS);
  const terms = queryTerms(asked);
  const input = useRef<HTMLInputElement>(null);
  const results = useQuery({
    queryKey: ["search", asked.trim()],
    queryFn: () => api.search(asked.trim()),
    enabled: terms.length > 0,
    placeholderData: keepPreviousData,
  });
  useEffect(() => {
    // The page is where search happens: the field has the focus when it opens.
    input.current?.focus();
  }, []);
  const setQuery = (next: string) => {
    setParams(next === "" ? {} : { q: next }, { replace: true });
  };
  const submit = (e: SyntheticEvent) => {
    e.preventDefault();
    // Enter asks at once, without waiting for the typing pause.
    askNow();
  };
  const error = shownError(results);
  const data = terms.length > 0 ? results.data : undefined;
  return (
    <section aria-labelledby="search-heading" className="search-page">
      <div className="page-head">
        <div>
          <h2 id="search-heading">Search</h2>
          <p className="muted">Cases and runs of every dataset on your Veyltrace server.</p>
        </div>
      </div>
      {/* The arrow keys move from the field into the results, so both share one key handler. */}
      <div
        onKeyDown={(e) => {
          onResultsKey(e, input.current);
        }}
      >
        <form role="search" aria-label="Cases and runs" className="search-form" onSubmit={submit}>
          <label className="field">
            Search cases and runs
            <input
              ref={input}
              type="search"
              name="q"
              value={query}
              autoComplete="off"
              spellCheck={false}
              aria-describedby="search-hint"
              aria-keyshortcuts="/"
              data-search-field=""
              onChange={(e) => {
                setQuery(e.target.value);
              }}
            />
            <small id="search-hint">
              A case or run id, a dataset, a system, a verdict word (CONFIRMED, INCONCLUSIVE…), a service or
              an AI mode. Every word must match. The down arrow moves to the results.
            </small>
          </label>
        </form>
        {terms.length === 0 ? (
          <p className="empty">Type a word to search every case and run.</p>
        ) : (
          <>
            {error !== null && <Failure error={error} action="search" />}
            {data === undefined && error === null && <Skeleton label="Searching…" lines={4} />}
            <p role="status" className="search-status">
              {data === undefined ? "" : summary(data.cases_total, data.runs_total, data.query)}
            </p>
            {data !== undefined &&
              (data.cases_total === 0 && data.runs_total === 0 ? (
                <p className="empty">
                  Nothing matches “{data.query.trim()}”. Try part of an id, a dataset, a service or a verdict
                  word.
                </p>
              ) : (
                <div className="search-groups">
                  <SearchGroup
                    id="search-cases"
                    title="Cases"
                    total={data.cases_total}
                    more={<More shown={data.cases.length} total={data.cases_total} what="cases" />}
                  >
                    {data.cases.map((c) => (
                      <li key={`${c.dataset}/${c.case_id}`}>
                        <CaseHit c={c} terms={terms} />
                      </li>
                    ))}
                  </SearchGroup>
                  <SearchGroup
                    id="search-runs"
                    title="Runs"
                    total={data.runs_total}
                    more={<More shown={data.runs.length} total={data.runs_total} what="runs" />}
                  >
                    {data.runs.map((r) => (
                      <li key={r.run_id}>
                        <RunHit run={r} terms={terms} />
                      </li>
                    ))}
                  </SearchGroup>
                </div>
              ))}
          </>
        )}
      </div>
    </section>
  );
}

/** One group of results: a heading with its count, then the list, or "none" when it is empty. */
function SearchGroup(props: {
  id: string;
  title: string;
  total: number;
  more: ReactNode;
  children: ReactNode;
}) {
  const { id, title, total, more, children } = props;
  return (
    <section aria-labelledby={id} className="search-group">
      <h3 id={id}>
        {title} <span className="muted">({total})</span>
      </h3>
      {total === 0 ? (
        <p className="muted">No {title.toLowerCase()} match.</p>
      ) : (
        <ul className="plain search-hits">{children}</ul>
      )}
      {more}
    </section>
  );
}

const SEARCH_ICON = (
  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
    <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" strokeWidth="1.6" />
    <path d="M10.4 10.4 14 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);

/**
 * The header's search: a field that opens `/search?q=` on Enter; on a phone (Search.css) an icon
 * button to the search page instead. Not shown on the search page, which has its own field.
 */
export function HeaderSearch() {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [text, setText] = useState("");
  if (pathname === "/search") return null;
  return (
    <div className="header-search">
      <form
        role="search"
        aria-label="Cases and runs"
        className="header-search-form"
        onSubmit={(e) => {
          e.preventDefault();
          const q = text.trim();
          setText("");
          void navigate(q === "" ? "/search" : `/search?q=${encodeURIComponent(q)}`);
        }}
      >
        <span className="header-search-icon" aria-hidden="true">
          {SEARCH_ICON}
        </span>
        <input
          type="search"
          name="q"
          value={text}
          placeholder="Search"
          aria-label="Search cases and runs"
          aria-keyshortcuts="/"
          autoComplete="off"
          spellCheck={false}
          data-search-field=""
          onChange={(e) => {
            setText(e.target.value);
          }}
        />
      </form>
      <Link to="/search" className="btn btn-ghost header-search-button" aria-label="Search" title="Search">
        {SEARCH_ICON}
      </Link>
    </div>
  );
}
