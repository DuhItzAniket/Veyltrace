// Offline Help (#685, Phase 3, decision 4): the bundled topics of help/topics.ts, a search box that
// filters them as you type (titles, keywords and text, matches highlighted, a snippet per result,
// arrow keys between results), one topic per page at /help/<topic>, related topics and a link to the
// full documentation on GitHub. Nothing here calls the server or the network: Help works when the
// Veyltrace server does not answer. Content is rendered as React elements, never as HTML strings.
import { type KeyboardEvent, type ReactNode, useEffect, useRef } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { type HelpResult, highlight, queryTerms, searchTopics, suggestQuery } from "../help/search";
import {
  type Block,
  DOCS_BASE,
  type HelpTopic,
  type Inline,
  SHORTCUTS_EVENT,
  TOPICS,
  type TopicId,
  findTopic,
} from "../help/topics";
import { useNarrowScreen } from "../tokens";
import { useDocumentTitle } from "../title";
import "./Help.css";

const SEARCH_ID = "help-search";

/** Text with the query's words marked. */
function Marked({ text, terms }: { text: string; terms: readonly string[] }) {
  if (terms.length === 0) return <>{text}</>;
  return (
    <>
      {highlight(text, terms).map((part, i) =>
        part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>,
      )}
    </>
  );
}

function openShortcuts() {
  window.dispatchEvent(new Event(SHORTCUTS_EVENT));
}

/** One run of text: words, code, keys, links to pages, topics or the web, the shortcuts button. */
function Text({ text, terms }: { text: Inline; terms: readonly string[] }) {
  return (
    <>
      {text.map((span, i) => {
        if (typeof span === "string") return <Marked key={i} text={span} terms={terms} />;
        if ("code" in span) return <code key={i}>{span.code}</code>;
        if ("kbd" in span) return <kbd key={i}>{span.kbd}</kbd>;
        if ("strong" in span)
          return (
            <strong key={i}>
              <Marked text={span.strong} terms={terms} />
            </strong>
          );
        if ("to" in span)
          return (
            <Link key={i} to={span.to}>
              {span.text}
            </Link>
          );
        if ("topic" in span)
          return (
            <Link key={i} to={`/help/${span.topic}`}>
              {span.text}
            </Link>
          );
        if ("href" in span)
          return (
            <ExternalLink key={i} href={span.href}>
              {span.text}
            </ExternalLink>
          );
        return (
          <button key={i} type="button" className="btn btn-small" onClick={openShortcuts}>
            {span.text}
          </button>
        );
      })}
    </>
  );
}

function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
      <span className="visually-hidden"> (opens in your browser; needs the internet)</span>
    </a>
  );
}

function BlockView({ block, terms }: { block: Block; terms: readonly string[] }) {
  switch (block.kind) {
    case "p":
      return (
        <p>
          <Text text={block.text} terms={terms} />
        </p>
      );
    case "list": {
      const items = block.items.map((item, i) => (
        <li key={i}>
          <Text text={item} terms={terms} />
        </li>
      ));
      return block.ordered ? <ol>{items}</ol> : <ul>{items}</ul>;
    }
    case "defs":
      return (
        <dl className="help-defs">
          {block.items.map((item) => (
            <div key={item.term}>
              <dt>
                <Marked text={item.term} terms={terms} />
              </dt>
              <dd>
                <Text text={item.text} terms={terms} />
              </dd>
            </div>
          ))}
        </dl>
      );
    case "tip":
      return (
        <div className={`notice ${block.tone === "warn" ? "notice-warn" : "notice-info"}`}>
          <span className="shape" aria-hidden="true">
            {block.tone === "warn" ? "▲" : "i"}
          </span>
          <p>
            <Text text={block.text} terms={terms} />
          </p>
        </div>
      );
  }
}

/** The topic page: its heading (which takes the focus when the topic changes), text and links. */
function TopicArticle({ topic, terms }: { topic: HelpTopic; terms: readonly string[] }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [topic.id]);
  return (
    <article className="help-article" aria-labelledby="help-topic-heading">
      <p className="crumbs">
        <Link to="/help">Help</Link> / <span>{topic.title}</span>
      </p>
      <h2 id="help-topic-heading" ref={heading} tabIndex={-1}>
        {topic.title}
      </h2>
      <p className="lede muted">{topic.summary}</p>
      {topic.sections.map((section, i) => (
        <section key={i} className="help-section">
          {section.heading !== undefined && (
            <h3>
              <Marked text={section.heading} terms={terms} />
            </h3>
          )}
          {section.blocks.map((block, j) => (
            <BlockView key={j} block={block} terms={terms} />
          ))}
        </section>
      ))}
      <nav aria-labelledby="help-related-heading" className="help-related">
        <h3 id="help-related-heading">Related topics</h3>
        <ul>
          {topic.related.map((id) => (
            <li key={id}>
              <Link to={`/help/${id}`}>{findTopic(id)?.title ?? id}</Link>
            </li>
          ))}
        </ul>
      </nav>
      {topic.docs !== undefined && (
        <p className="help-docs small">
          <ExternalLink href={`${DOCS_BASE}${topic.docs}`}>Full documentation on GitHub</ExternalLink>
        </p>
      )}
    </article>
  );
}

/** Every topic, the current one marked. `withSummary` for the Help start page. */
function TopicList({ current, withSummary }: { current: string | undefined; withSummary: boolean }) {
  return (
    <ul className={withSummary ? "help-topics help-topics-full" : "help-topics"}>
      {TOPICS.map((t) => (
        <li key={t.id}>
          <Link to={`/help/${t.id}`} aria-current={t.id === current ? "page" : undefined}>
            {t.title}
          </Link>
          {withSummary && <p className="muted small">{t.summary}</p>}
        </li>
      ))}
    </ul>
  );
}

/** Move the focus between result links with the arrow keys, Home and End; Escape goes back to the box. */
function onResultKeys(e: KeyboardEvent<HTMLUListElement>) {
  const links = [...e.currentTarget.querySelectorAll<HTMLAnchorElement>("a")];
  const at = links.indexOf(document.activeElement as HTMLAnchorElement);
  let next: number | null = null;
  if (e.key === "ArrowDown") next = Math.min(at + 1, links.length - 1);
  else if (e.key === "ArrowUp") {
    if (at <= 0) {
      e.preventDefault();
      document.getElementById(SEARCH_ID)?.focus();
      return;
    }
    next = at - 1;
  } else if (e.key === "Home") next = 0;
  else if (e.key === "End") next = links.length - 1;
  else if (e.key === "Escape") {
    e.preventDefault();
    document.getElementById(SEARCH_ID)?.focus();
    return;
  }
  if (next === null) return;
  e.preventDefault();
  links[next]?.focus();
}

function Results(props: {
  results: HelpResult[];
  terms: readonly string[];
  current: string | undefined;
  /** The search stays in the URL of a result on a wide screen, where the list stays beside the topic. */
  keepQuery: string | null;
  onSuggest: (query: string) => void;
  query: string;
}) {
  const { results, terms, current, keepQuery, onSuggest, query } = props;
  if (results.length === 0) {
    const suggestion = suggestQuery(query);
    return (
      <div className="help-none">
        <p>No help topic matches “{query}”.</p>
        {suggestion !== null ? (
          <p>
            Did you mean{" "}
            <button
              type="button"
              className="btn btn-small"
              onClick={() => {
                onSuggest(suggestion);
              }}
            >
              {suggestion}
            </button>
            ?
          </p>
        ) : (
          <p className="muted">Try fewer or other words, or clear the search to see every topic.</p>
        )}
      </div>
    );
  }
  const search = keepQuery === null ? "" : `?${new URLSearchParams({ q: keepQuery }).toString()}`;
  return (
    <ul className="help-results" aria-label="Search results" onKeyDown={onResultKeys}>
      {results.map(({ topic, snippet }) => (
        <li key={topic.id}>
          <Link to={`/help/${topic.id}${search}`} aria-current={topic.id === current ? "page" : undefined}>
            <span className="help-result-title">
              <Marked text={topic.title} terms={terms} />
            </span>
            <span className="help-result-snippet">
              <Marked text={snippet} terms={terms} />
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function NotFound({ id }: { id: string }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [id]);
  return (
    <div className="help-article">
      <p className="crumbs">
        <Link to="/help">Help</Link>
      </p>
      <h2 ref={heading} tabIndex={-1}>
        No help topic here
      </h2>
      <p>There is no help topic called “{id}”. It may have moved: search above, or choose one of these.</p>
      <TopicList current={undefined} withSummary />
    </div>
  );
}

export function Help() {
  const { topic: id } = useParams();
  const [params, setParams] = useSearchParams();
  const narrow = useNarrowScreen();
  const query = params.get("q") ?? "";
  const terms = queryTerms(query);
  const results = searchTopics(query);
  const topic = findTopic(id);
  const searching = terms.length > 0;
  useDocumentTitle(topic === undefined ? "Help" : `${topic.title} · Help`);

  const setQuery = (q: string) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (q === "") next.delete("q");
        else next.set("q", q);
        return next;
      },
      // Typing is not a page of its own: Back leaves Help, or goes to the page before the search.
      { replace: true },
    );
  };

  const onSearchKeys = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      const first = document.querySelector<HTMLAnchorElement>(".help-results a");
      if (first !== null) {
        e.preventDefault();
        first.focus();
      }
    } else if (e.key === "Escape" && query !== "") {
      e.preventDefault();
      setQuery("");
    } else if (e.key === "Enter") {
      const first = document.querySelector<HTMLAnchorElement>(".help-results a");
      if (first !== null) {
        e.preventDefault();
        first.click();
      }
    }
  };

  const searchBox = (
    <div className="help-search" role="search">
      <label htmlFor={SEARCH_ID} className="visually-hidden">
        Search help
      </label>
      <input
        id={SEARCH_ID}
        type="search"
        className="help-search-input"
        placeholder="Search help"
        autoComplete="off"
        spellCheck={false}
        value={query}
        aria-describedby="help-search-count"
        onChange={(e) => {
          setQuery(e.target.value);
        }}
        onKeyDown={onSearchKeys}
      />
      <p id="help-search-count" role="status" className="visually-hidden">
        {searching ? `${String(results.length)} ${results.length === 1 ? "topic" : "topics"} found` : ""}
      </p>
    </div>
  );

  const resultList = (
    <Results
      results={results}
      terms={terms}
      current={id}
      keepQuery={narrow ? null : query}
      onSuggest={setQuery}
      query={query}
    />
  );

  // The start page: the search box and every topic with its summary (or the results).
  if (id === undefined)
    return (
      <section aria-labelledby="help-heading" className="help">
        <div className="page-head">
          <div>
            <h2 id="help-heading">Help</h2>
            <p className="muted">
              How Veyltrace works and how to use it. These pages are part of the app, so they work offline.
            </p>
          </div>
        </div>
        {searchBox}
        {searching ? resultList : <TopicList current={undefined} withSummary />}
        <p className="help-docs small">
          <ExternalLink href={`${DOCS_BASE}docs/README.md`}>Full documentation on GitHub</ExternalLink>
          {" · "}
          <button type="button" className="btn btn-small" onClick={openShortcuts}>
            Keyboard shortcuts
          </button>
        </p>
      </section>
    );

  // A topic page: on a wide screen the topics (or results) beside it; on a phone, folded above it.
  const list = searching ? resultList : <TopicList current={topic?.id} withSummary={false} />;
  return (
    <div className="help help-layout">
      <nav aria-label="Help topics" className="help-side">
        {searchBox}
        {narrow && !searching ? (
          <details className="help-fold">
            <summary>All help topics ({TOPICS.length})</summary>
            {list}
          </details>
        ) : (
          list
        )}
      </nav>
      {topic === undefined ? <NotFound id={id} /> : <TopicArticle topic={topic} terms={terms} />}
    </div>
  );
}

/**
 * A small "?" link to a help topic, for other views to put beside a heading or a field, e.g.
 * `<HelpLink topic="verdict" />` (its accessible name is "Help: What a verdict means").
 */
export function HelpLink({ topic }: { topic: TopicId }) {
  const name = `Help: ${findTopic(topic)?.title ?? "Help"}`;
  return (
    <Link to={`/help/${topic}`} className="help-link" aria-label={name} title={name}>
      <span aria-hidden="true">?</span>
    </Link>
  );
}
