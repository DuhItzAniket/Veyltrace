// Run view section h (docs/06 §5.2 h): the incident card as Causivra wrote it (card.json): title,
// summary sentences with cite chips, the card's evidence numbers (each linked to its atom, §5.3
// rule 2), timeline, why-not, asks, next steps with playbook ids and the narrator line, plus a
// card.md download. Text is shown as written; the console adds nothing to it.
import { useState } from "react";

import type { Card } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { iso } from "./timelineModel";
import { AtomLink, AtomTextLink, Chip, Failure, num } from "./ui";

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

function DownloadMarkdown({ runId }: { runId: string }) {
  const [error, setError] = useState<Error | null>(null);
  const download = () => {
    setError(null);
    api
      .cardMarkdown(runId)
      .then((text) => {
        const href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
        const a = document.createElement("a");
        a.href = href;
        a.download = `card-${runId}.md`;
        a.click();
        URL.revokeObjectURL(href);
      })
      .catch((e: unknown) => {
        setError(e instanceof Error ? e : new Error(String(e)));
      });
  };
  return (
    <>
      <button type="button" className="btn btn-small" onClick={download}>
        Download card.md
      </button>
      {error !== null && <Failure error={error} action="download card.md" />}
    </>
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
        <DownloadMarkdown runId={runId} />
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
