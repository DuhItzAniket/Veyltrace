// Client-side search over the bundled help topics (#685, Phase 3, decision 4): titles, keywords,
// summaries and body text, all in memory. Every word of the query must appear somewhere in a topic;
// a match in the title counts most, then a keyword, the summary and the body. Display only: it
// decides nothing about runs.
import { type HelpTopic, TOPICS, topicPieces } from "./topics";

// Weights of where a query word matched (a priori: a title hit should outrank many body hits).
const WEIGHT = { title: 8, keyword: 5, summary: 3, body: 1 } as const;
const SNIPPET_BEFORE = 40; // characters of context shown before the first match (a priori)
const SNIPPET_LENGTH = 150; // characters of a snippet (a priori: two lines in the sidebar)

export interface HelpResult {
  readonly topic: HelpTopic;
  readonly score: number;
  /** A short piece of the topic's text around the first match, with "…" where it was cut. */
  readonly snippet: string;
}

/** The query's words, lower-case, without repeats. */
export function queryTerms(query: string): string[] {
  const terms = query
    .toLowerCase()
    .split(/\s+/)
    .filter((t) => t !== "");
  return [...new Set(terms)];
}

function fold(text: string): string {
  return text.toLowerCase();
}

/** Cut `piece` to about SNIPPET_LENGTH characters around the first of `terms`, on word boundaries. */
function snippetOf(piece: string, terms: readonly string[]): string {
  if (piece.length <= SNIPPET_LENGTH) return piece;
  const lower = fold(piece);
  const hits = terms.map((t) => lower.indexOf(t)).filter((i) => i >= 0);
  const first = hits.length === 0 ? 0 : Math.min(...hits);
  let start = Math.max(0, first - SNIPPET_BEFORE);
  if (start > 0) {
    const space = piece.indexOf(" ", start);
    start = space === -1 || space >= first ? start : space + 1;
  }
  let end = Math.min(piece.length, start + SNIPPET_LENGTH);
  if (end < piece.length) {
    const space = piece.lastIndexOf(" ", end);
    if (space > first) end = space;
  }
  return `${start > 0 ? "…" : ""}${piece.slice(start, end)}${end < piece.length ? "…" : ""}`;
}

/** The topics that hold every word of `query`, best first (the topic order breaks ties). */
export function searchTopics(query: string, topics: readonly HelpTopic[] = TOPICS): HelpResult[] {
  const terms = queryTerms(query);
  if (terms.length === 0) return [];
  const results: HelpResult[] = [];
  topics.forEach((topic, order) => {
    const title = fold(topic.title);
    const keywords = topic.keywords.map(fold);
    const summary = fold(topic.summary);
    const pieces = topicPieces(topic);
    const body = pieces.map(fold);
    let score = 0;
    for (const term of terms) {
      let s = 0;
      if (title.includes(term)) s += WEIGHT.title;
      if (keywords.some((k) => k.includes(term))) s += WEIGHT.keyword;
      if (summary.includes(term)) s += WEIGHT.summary;
      if (body.some((piece) => piece.includes(term))) s += WEIGHT.body;
      if (s === 0) return; // every word must match somewhere
      score += s;
    }
    // The body piece that holds the most query words, else the summary.
    let best = -1;
    let bestCount = 0;
    body.forEach((piece, i) => {
      const count = terms.filter((t) => piece.includes(t)).length;
      if (count > bestCount) {
        best = i;
        bestCount = count;
      }
    });
    const summaryCount = terms.filter((t) => summary.includes(t)).length;
    const piece = best === -1 || summaryCount >= bestCount ? topic.summary : (pieces[best] ?? topic.summary);
    // Keep the topic order as a fraction, so equal scores list in the sidebar's order.
    results.push({ topic, score: score - order / 1000, snippet: snippetOf(piece, terms) });
  });
  return results.sort((a, b) => b.score - a.score);
}

/** `text` split into pieces, each marked when it is one of `terms` (case-insensitive). */
export function highlight(text: string, terms: readonly string[]): { text: string; hit: boolean }[] {
  const words = [...terms].filter((t) => t !== "").sort((a, b) => b.length - a.length);
  if (words.length === 0) return [{ text, hit: false }];
  const pattern = new RegExp(
    `(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`,
    "gi",
  );
  return text
    .split(pattern)
    .filter((part) => part !== "")
    .map((part) => ({ text: part, hit: words.includes(part.toLowerCase()) }));
}

/** Levenshtein distance, cut off above `max` (enough to suggest a near spelling). */
function distance(a: string, b: string, max: number): number {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const row = [i];
    let low = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      const value = Math.min((prev[j] ?? 0) + 1, (row[j - 1] ?? 0) + 1, (prev[j - 1] ?? 0) + cost);
      row.push(value);
      low = Math.min(low, value);
    }
    if (low > max) return max + 1;
    prev = row;
  }
  return prev[b.length] ?? max + 1;
}

/** The words of titles, keywords and summaries, which a suggestion may offer. */
function vocabulary(topics: readonly HelpTopic[]): string[] {
  const words = new Set<string>();
  for (const t of topics)
    for (const text of [t.title, t.summary, ...t.keywords])
      for (const w of fold(text).split(/[^a-z0-9_-]+/)) if (w.length >= 3) words.add(w);
  return [...words].sort();
}

/**
 * A query close to `query` that finds something, for the "no results" message: each word that
 * matches nothing is replaced by the nearest known word (a typo such as "certifcate"). Null when
 * there is none.
 */
export function suggestQuery(query: string, topics: readonly HelpTopic[] = TOPICS): string | null {
  const terms = queryTerms(query);
  if (terms.length === 0) return null;
  const words = vocabulary(topics);
  const fixed = terms.map((term) => {
    if (searchTopics(term, topics).length > 0) return term;
    const max = term.length >= 7 ? 2 : 1; // a priori: longer words allow two typos
    let best: string | null = null;
    let bestDistance = max + 1;
    for (const word of words) {
      const d = distance(term, word, max);
      if (d < bestDistance) {
        best = word;
        bestDistance = d;
      }
    }
    return best ?? term;
  });
  if (fixed.every((word, i) => word === terms[i])) return null;
  const suggestion = fixed.join(" ");
  return searchTopics(suggestion, topics).length > 0 ? suggestion : null;
}
