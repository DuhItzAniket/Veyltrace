// Run view section h (docs/06 §5.2 h): the incident card as Causivra wrote it (card.json): title,
// summary sentences with cite chips, the card's evidence numbers (each linked to its atom, §5.3
// rule 2), timeline, why-not, asks, next steps with playbook ids and the narrator line, plus card.md:
// a download where files can be saved; in the phone apps the share sheet, or a sheet with the
// Markdown and a Copy button (`?card=md`, pushed, so Back closes it). Text is shown as written; the
// console adds nothing to it.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation, useSearchParams } from "react-router";

import type { Card } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { canSaveFiles, canShare, copyText, saveFile, shareText } from "../share";
import { iso } from "./timelineModel";
import {
  AtomLink,
  AtomTextLink,
  Chip,
  Drawer,
  Failure,
  SHEET,
  Skeleton,
  num,
  shownError,
  useCloseSheet,
} from "./ui";

function Cites({ ids }: { ids: readonly string[] }) {
  if (ids.length === 0) return null;
  return (
    <span className="cites" aria-label="Cites">
      {ids.map((id) => (
        <AtomLink key={id} id={id} label={`Cited atom ${id}`} />
      ))}
    </span>
  );
}

/** "template" or "LLM, checked" (10 §2.2), with what the narrator tried. */
export function narratorText(n: Card["narrator"]): string {
  if (n.path === "llm") {
    const model = n.model === null ? "" : ` by ${n.model}`;
    return `LLM, checked${model} (${String(n.attempts)} attempt${n.attempts === 1 ? "" : "s"}, ${String(n.checker_failures)} checker failure${n.checker_failures === 1 ? "" : "s"})`;
  }
  if (n.attempts === 0) return "template (no LLM call)";
  return `template, after ${String(n.attempts)} LLM attempt${n.attempts === 1 ? "" : "s"} (${String(n.checker_failures)} checker failure${n.checker_failures === 1 ? "" : "s"})`;
}

const MARKDOWN = "text/markdown";

/** What happened before the Markdown sheet opened, carried in its history entry's state. */
export type SheetOutcome = "copied" | "copy-failed" | "share-failed";

export function sheetOutcome(state: unknown): SheetOutcome | null {
  if (typeof state !== "object" || state === null || !("outcome" in state)) return null;
  const { outcome } = state;
  return outcome === "copied" || outcome === "copy-failed" || outcome === "share-failed" ? outcome : null;
}

/** card.md as text: fetched with the token (api.ts), cached, since a finished run never changes. */
export function markdownQuery(runId: string) {
  return {
    queryKey: ["card-md", runId],
    queryFn: () => api.cardMarkdown(runId),
    staleTime: Infinity,
  } as const;
}

/**
 * The card.md button. Where files can be saved: "Download card.md", as always. In the phone apps,
 * which cannot save a file: "Share card.md" opens the system share sheet when the webview has one,
 * else "Copy card.md" copies the Markdown; either way the sheet with the text opens when the share
 * sheet or the copy fails, so the person is never left with nothing.
 */
function CardMarkdownButton({ runId }: { runId: string }) {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [error, setError] = useState<Error | null>(null);
  const saves = canSaveFiles();
  const shares = !saves && canShare();
  // Fetched with the card where files cannot be saved, so a tap shares or copies at once: the share
  // sheet and the clipboard want the tap's own user activation, which a slow fetch could outlast.
  const prefetched = useQuery({ ...markdownQuery(runId), enabled: !saves });
  const name = `card-${runId}.md`;
  const openSheet = (outcome: SheetOutcome) => {
    const next = new URLSearchParams(params);
    next.set("card", "md");
    next.delete("atom");
    setParams(next, { state: { ...SHEET, outcome } });
  };
  const run = async () => {
    setError(null);
    let text: string;
    try {
      // No retries for a tap: one that finds no gateway says so at once, and a share sheet still
      // gets the tap's user activation (the client's default would wait 1 s, then 2 s, first).
      text = prefetched.data ?? (await client.query({ ...markdownQuery(runId), retry: false }));
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
      return;
    }
    if (saves) {
      saveFile(name, text, MARKDOWN);
    } else if (shares) {
      // Closing the share sheet is a choice, not a failure: nothing more happens then.
      if ((await shareText(name, text, MARKDOWN)) === "failed") openSheet("share-failed");
    } else {
      openSheet((await copyText(text)) ? "copied" : "copy-failed");
    }
  };
  const label = saves ? "Download card.md" : shares ? "Share card.md" : "Copy card.md";
  const action = saves ? "download card.md" : shares ? "share card.md" : "copy card.md";
  return (
    <>
      <button
        type="button"
        className="btn btn-small"
        onClick={() => {
          void run();
        }}
      >
        {label}
      </button>
      {error !== null && <Failure error={error} action={action} />}
    </>
  );
}

export const OUTCOME_TEXT: Record<SheetOutcome, string> = {
  copied: "Copied to the clipboard. Paste it into a message, a ticket or a file.",
  "copy-failed": "Could not copy it by itself. Tap Copy, or select the text and copy it.",
  "share-failed": "The share sheet did not open. Copy the Markdown instead, or try Share again.",
};

/**
 * card.md as text in a sheet (`?card=md`) with Copy and, where the webview has one, Share: the phone
 * apps' way to get the card out, since they cannot save a file. The sheet is a pushed history entry,
 * so the Back button closes it.
 */
export function CardMarkdownSheet({ runId }: { runId: string }) {
  const [params] = useSearchParams();
  return params.get("card") === "md" ? <MarkdownSheet runId={runId} /> : null;
}

/** The open sheet; mounted per opening, so a message from an earlier opening never shows. */
function MarkdownSheet({ runId }: { runId: string }) {
  const location = useLocation();
  const close = useCloseSheet(["card"]);
  const md = useQuery(markdownQuery(runId));
  // The result of the last Copy or Share tap in the sheet; until then, what happened before it opened.
  const [said, setSaid] = useState<string | null>(null);
  const text = md.data;
  const error = shownError(md);
  const outcome = sheetOutcome(location.state);
  const status = said ?? (outcome === null ? "" : OUTCOME_TEXT[outcome]);
  const name = `card-${runId}.md`;
  const copy = () => {
    if (text === undefined) return;
    void copyText(text).then((ok) => {
      setSaid(ok ? OUTCOME_TEXT.copied : "Could not copy. Select the text and copy it.");
    });
  };
  const share = () => {
    if (text === undefined) return;
    void shareText(name, text, MARKDOWN).then((result) => {
      if (result === "shared") setSaid("Shared.");
      if (result === "failed") setSaid(OUTCOME_TEXT["share-failed"]);
    });
  };
  return (
    <Drawer label="card.md" title={<>card.md</>} onClose={close}>
      <p className="muted">
        {canSaveFiles()
          ? "The incident card as Markdown."
          : "This app cannot save files, so here is the incident card as Markdown."}
      </p>
      <div className="actions">
        <button type="button" className="btn btn-primary" disabled={text === undefined} onClick={copy}>
          Copy
        </button>
        {canShare() && (
          <button type="button" className="btn" disabled={text === undefined} onClick={share}>
            Share…
          </button>
        )}
      </div>
      <p role="status" className="sheet-status">
        {status}
      </p>
      {error !== null && <Failure error={error} />}
      {text === undefined && error === null && <Skeleton label="Loading card.md…" lines={8} />}
      {text !== undefined && (
        <textarea className="markdown-text" readOnly value={text} rows={18} aria-label={name} />
      )}
    </Drawer>
  );
}

export function IncidentCard({ runId, card }: { runId: string; card: Card }) {
  return (
    <section aria-label="Incident card" className="card">
      <div className="card-head">
        <div>
          <h3>Incident card</h3>
          <p className="card-title">{card.title}</p>
        </div>
        <CardMarkdownButton runId={runId} />
      </div>
      <p className="narrator">
        <span className="muted">Narrator:</span>{" "}
        <Chip tone={card.narrator.path === "llm" ? "info" : "neutral"}>{narratorText(card.narrator)}</Chip>
      </p>
      <div className="stack">
        <div>
          <h4 className="kicker">Summary</h4>
          {card.summary.length === 0 ? (
            <p className="muted">No summary sentences.</p>
          ) : (
            <ul className="summary">
              {card.summary.map((s, i) => (
                <li key={i}>
                  {s.text} <Cites ids={s.cites} />
                </li>
              ))}
            </ul>
          )}
        </div>
        {card.evidence_table.length > 0 && (
          <div className="table-wrap">
            <table>
              <caption>Card evidence</caption>
              <thead>
                <tr>
                  <th scope="col">Evidence</th>
                  <th scope="col">Value</th>
                </tr>
              </thead>
              <tbody>
                {card.evidence_table.map((row) => (
                  <tr key={row.atom_id}>
                    <th scope="row">{row.label}</th>
                    <td className="num mono">
                      <AtomTextLink id={row.atom_id} label={`${row.label}: atom ${row.atom_id}`}>
                        {row.value === null ? "n/a" : num(row.value)}
                        {row.unit === null ? "" : ` ${row.unit}`}
                      </AtomTextLink>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="grid-2 card-lists">
          <div>
            <h4 className="kicker">Card timeline</h4>
            {card.timeline.length === 0 ? (
              <p className="muted">No timeline events.</p>
            ) : (
              <ul className="timeline" aria-label="Card timeline">
                {card.timeline.map((event) => (
                  <li key={`${String(event.t_ns)}-${event.label}`}>
                    <time>{iso(event.t_ns)}</time> {event.label} <Cites ids={event.cites} />
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h4 className="kicker">Why not the others</h4>
            {card.why_not.length === 0 ? (
              <p className="muted">No why-not entries.</p>
            ) : (
              <ul className="plain why-not">
                {card.why_not.map((w) => (
                  <li key={w.service}>
                    <strong>{w.service}</strong>: {w.text} <Cites ids={w.cites} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        <div className="grid-2 card-lists">
          <div>
            <h4 className="kicker">Asks</h4>
            {card.asks.length === 0 ? (
              <p className="muted">No asks.</p>
            ) : (
              <ul className="plain">
                {card.asks.map((a) => (
                  <li key={a.text}>{a.text}</li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h4 className="kicker">Next steps</h4>
            {card.next_steps.length === 0 ? (
              <p className="muted">No next steps.</p>
            ) : (
              <ol className="next-steps">
                {card.next_steps.map((n, i) => (
                  <li key={i}>
                    {n.text} <Chip tone="neutral">{n.playbook_id}</Chip>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
