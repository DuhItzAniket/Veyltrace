// Help content and search (#685, Phase 3, decision 4): topic ids, related links and the console
// routes topics link to are all valid; search matches titles, keywords and body text, ranks the
// title first, cuts snippets around the match, marks matches and suggests a near spelling.
import { describe, expect, it } from "vitest";

import appSource from "../App.tsx?raw";
import { highlight, queryTerms, searchTopics, suggestQuery } from "./search";
import { TOPICS, findTopic, routeLinks, topicPieces } from "./topics";

describe("help topics", () => {
  it("have unique ids, a title, a summary and text", () => {
    const ids = TOPICS.map((t) => t.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const t of TOPICS) {
      expect(t.title).not.toBe("");
      expect(t.summary).not.toBe("");
      expect(topicPieces(t).length).toBeGreaterThan(0);
    }
  });

  it("link only to topics that exist, never to themselves", () => {
    for (const t of TOPICS) {
      expect(t.related.length).toBeGreaterThan(0);
      for (const id of t.related) {
        expect(findTopic(id), `${t.id} → ${id}`).toBeDefined();
        expect(id).not.toBe(t.id);
      }
    }
  });

  it("link only to console pages that App.tsx routes", () => {
    const patterns = [...appSource.matchAll(/<Route path="([^"]+)"/g)]
      .map((m) => m[1] ?? "")
      .filter((path) => path !== "*")
      .map((path) => new RegExp(`^${path.replace(/:[^/]+/g, "[^/]+")}$`));
    expect(patterns.length).toBeGreaterThan(5);
    const links = routeLinks();
    expect(links).toContain("/welcome");
    for (const link of links) {
      const path = link.split(/[?#]/)[0] ?? "";
      expect(
        patterns.some((p) => p.test(path)),
        `${link} is not a route of App.tsx`,
      ).toBe(true);
    }
  });

  it("cover every topic the brief names", () => {
    expect(TOPICS.map((t) => t.id)).toEqual([
      "getting-started",
      "cases",
      "run",
      "live",
      "devices",
      "connection",
      "import",
      "search",
      "settings",
      "verdict",
      "evidence",
      "receipt",
      "ai-modes",
      "pairing",
      "live-mode",
      "reports",
      "shortcuts",
      "privacy",
      "troubleshooting",
      "glossary",
    ]);
  });

  it("never state a confidence as a percentage of certainty or a benchmark score", () => {
    for (const t of TOPICS) {
      const text = topicPieces(t).join(" ");
      expect(text, t.id).not.toMatch(/AC@|Avg@|MRR|accuracy of/i);
    }
  });
});

describe("help search", () => {
  it("splits a query into lower-case words without repeats", () => {
    expect(queryTerms("  QR  code qr ")).toEqual(["qr", "code"]);
    expect(queryTerms("   ")).toEqual([]);
  });

  it("finds nothing for an empty query", () => {
    expect(searchTopics("")).toEqual([]);
  });

  it("finds a topic by a keyword its text does not use", () => {
    const ids = searchTopics("hotkeys").map((r) => r.topic.id);
    expect(ids).toEqual(["shortcuts"]);
  });

  it("finds a topic by its body text and cuts the snippet around the match", () => {
    const results = searchTopics("six-service");
    expect(results.map((r) => r.topic.id)).toEqual(["getting-started"]);
    const snippet = results[0]?.snippet ?? "";
    expect(snippet.toLowerCase()).toContain("six-service");
    expect(snippet.length).toBeLessThanOrEqual(152); // 150 characters and the two "…"
  });

  it("ranks a title match first", () => {
    expect(searchTopics("glossary")[0]?.topic.id).toBe("glossary");
    expect(searchTopics("receipt")[0]?.topic.id).toBe("receipt");
  });

  it("needs every word of the query", () => {
    const both = searchTopics("certificate changed").map((r) => r.topic.id);
    expect(both).toContain("troubleshooting");
    for (const id of both) {
      const t = findTopic(id);
      if (t === undefined) throw new Error(`${id} is not a topic`);
      const text = [t.title, ...t.keywords, t.summary, ...topicPieces(t)].join(" ").toLowerCase();
      expect(text).toContain("certificate");
      expect(text).toContain("changed");
    }
  });

  it("marks every match, whatever its case", () => {
    expect(highlight("Pair a phone, then pair again", ["pair"])).toEqual([
      { text: "Pair", hit: true },
      { text: " a phone, then ", hit: false },
      { text: "pair", hit: true },
      { text: " again", hit: false },
    ]);
    expect(highlight("a+b (c)", ["+b", "(c)"])).toEqual([
      { text: "a", hit: false },
      { text: "+b", hit: true },
      { text: " ", hit: false },
      { text: "(c)", hit: true },
    ]);
    expect(highlight("text", [])).toEqual([{ text: "text", hit: false }]);
  });

  it("suggests a near spelling that finds something, and nothing when no word is near", () => {
    expect(suggestQuery("certifcate")).toBe("certificate");
    expect(searchTopics("certificate").length).toBeGreaterThan(0);
    expect(suggestQuery("zzqqxx")).toBeNull();
    expect(suggestQuery("pairing")).toBeNull(); // it finds something already
  });
});
