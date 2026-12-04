// Run view section e (docs/06 §5.2 e): the propagation graph from GET /runs/{id}/graph, drawn with
// Cytoscape.js in a lazily loaded chunk, with a table view of the same rows (§5.4) and the card's
// propagation path as text. The view choice (`graph=table`) lives in the URL and replaces the history
// entry, so Back leaves the run instead of flipping the view. The drawing zooms and pans (Ctrl+wheel,
// a pinch, a drag), with Fit and zoom buttons, and from the keyboard while it has the focus; a graph
// too large to read whole opens on the card path at a readable size (GraphCanvas.tsx).
import { useQuery } from "@tanstack/react-query";
import { Suspense, lazy, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";

import type { Card, Verdict } from "../../../contracts/generated/ts/api";
import { api } from "../api";
import { useTokens } from "../tokens";
import { anomalousText, buildGraph, type GraphModel } from "./graphModel";
import { type GraphControls, type GraphOpening, keyControl } from "./graphView";
import { Failure, Skeleton, num, shownError, useSearchWith } from "./ui";

const GraphCanvas = lazy(() => import("./GraphCanvas"));

function yesNo(value: boolean): string {
  return value ? "yes" : "no";
}

function GraphTables({ model }: { model: GraphModel }) {
  return (
    <div className="stack">
      <div className="table-wrap">
        <table>
          <caption>Nodes</caption>
          <thead>
            <tr>
              <th scope="col">Node</th>
              <th scope="col">Kind</th>
              <th scope="col">Entry</th>
              <th scope="col">Candidate set</th>
              <th scope="col">Card path</th>
              <th scope="col">Provenance</th>
            </tr>
          </thead>
          <tbody>
            {model.nodes.map((n) => (
              <tr key={n.id}>
                <th scope="row">{n.id}</th>
                <td>{n.kind}</td>
                <td>{yesNo(n.isEntry)}</td>
                <td>{yesNo(n.inSet)}</td>
                <td>{yesNo(n.onPath)}</td>
                <td>{n.provenance.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="table-wrap">
        <table>
          <caption>Edges (caller → callee)</caption>
          <thead>
            <tr>
              <th scope="col">Caller</th>
              <th scope="col">Callee</th>
              <th scope="col">Anomalous</th>
              <th scope="col">Card path</th>
              <th scope="col">Calls (incident)</th>
              <th scope="col">Weight</th>
              <th scope="col">Provenance</th>
            </tr>
          </thead>
          <tbody>
            {model.edges.map((e) => (
              <tr key={e.id}>
                <th scope="row">{e.src}</th>
                <td>{e.dst}</td>
                <td>{anomalousText(e.anomalous)}</td>
                <td>{yesNo(e.onPath)}</td>
                <td className="num">{e.callsIncident === null ? "n/a" : String(e.callsIncident)}</td>
                <td className="num" title={String(e.weight)}>
                  {num(e.weight)}
                </td>
                <td>{e.provenance.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function GraphLegend() {
  return (
    <ul className="legend graph-legend" aria-label="Graph legend">
      <li>
        <span className="key key-member" aria-hidden="true" /> double outline: candidate-set member
      </li>
      <li>
        <span className="key key-path" aria-hidden="true" /> filled: on the card path
      </li>
      <li>
        <span className="key key-entry" aria-hidden="true" /> rounded box: entry service
      </li>
      <li>
        <span className="key key-edge-anomalous" aria-hidden="true" /> dashed, thick: anomalous edge
      </li>
      <li>
        <span className="key key-edge-unknown" aria-hidden="true" /> dotted: anomaly unknown
      </li>
      <li>arrow: caller → callee</li>
    </ul>
  );
}

/** What a graph too large to read whole opened on: the first focus of graphModel.ts that it has. */
function focusName(model: GraphModel): string {
  if (model.nodes.some((n) => n.onPath)) return "the card path";
  if (model.nodes.some((n) => n.inSet)) return "the candidate set";
  return model.roots.length === 1 ? "the entry service" : "the entry services";
}

/** Fit and zoom buttons, and how to zoom and pan by hand (a touch screen gets its own words). */
function ZoomTools({ controls }: { controls: GraphControls | null }) {
  const off = controls === null; // until the drawing's chunk has loaded
  return (
    <div className="graph-tools">
      <div className="segmented" role="group" aria-label="Zoom">
        <button
          type="button"
          className="btn btn-small btn-square"
          aria-label="Zoom out"
          disabled={off}
          onClick={() => {
            controls?.zoomOut();
          }}
        >
          <span aria-hidden="true">−</span>
        </button>
        <button
          type="button"
          className="btn btn-small btn-square"
          aria-label="Zoom in"
          disabled={off}
          onClick={() => {
            controls?.zoomIn();
          }}
        >
          <span aria-hidden="true">+</span>
        </button>
        <button
          type="button"
          className="btn btn-small"
          disabled={off}
          onClick={() => {
            controls?.fit();
          }}
        >
          Fit
        </button>
      </div>
      <p className="muted small graph-hint">
        <span className="hint-pointer">
          Ctrl + wheel zooms, drag pans; with the graph focused, arrow keys, + − and 0.
        </span>
        <span className="hint-touch">Pinch to zoom, two fingers to pan.</span>
      </p>
    </div>
  );
}

export function PropagationGraph(props: { runId: string; verdict: Verdict; card: Card | undefined }) {
  const { runId, verdict, card } = props;
  const searchWith = useSearchWith();
  const [params] = useSearchParams();
  const tokens = useTokens();
  const [controls, setControls] = useState<GraphControls | null>(null);
  const [opening, setOpening] = useState<GraphOpening>("whole");
  const graph = useQuery({
    queryKey: ["graph", runId],
    queryFn: () => api.graph(runId),
    staleTime: Infinity,
  });
  const path = useMemo(() => card?.path ?? [], [card]);
  const model = useMemo(
    () =>
      graph.data === undefined
        ? undefined
        : buildGraph(
            graph.data,
            verdict.candidate_set.map((m) => m.service),
            path,
          ),
    [graph.data, verdict.candidate_set, path],
  );
  const view = params.get("graph") === "table" ? "table" : "graph";
  const graphError = shownError(graph);
  const anomalous = model?.edges.filter((e) => e.anomalous === true).length ?? 0;
  return (
    <section aria-label="Propagation graph" className="card">
      <div className="card-head">
        <h3>Propagation graph</h3>
        <div className="segmented" role="group" aria-label="Graph view">
          <Link
            to={{ search: searchWith({ graph: null }) }}
            replace
            aria-current={view === "graph" ? "true" : undefined}
            className="btn btn-small"
          >
            Graph
          </Link>
          <Link
            to={{ search: searchWith({ graph: "table" }) }}
            replace
            aria-current={view === "table" ? "true" : undefined}
            className="btn btn-small"
          >
            Table
          </Link>
        </div>
      </div>
      <div aria-label="Card path" role="group">
        {path.length === 0 ? (
          <p className="muted">No propagation path in the card.</p>
        ) : (
          <>
            {/* Only a CONFIRMED path starts at a confirmed root (06 §5.3 rule 1). */}
            {card?.status !== "CONFIRMED" && (
              <p className="muted">From the leading candidate, not confirmed</p>
            )}
            <ol className="path" aria-label="Card path nodes">
              {path.map((node) => (
                <li key={node}>{node}</li>
              ))}
            </ol>
          </>
        )}
      </div>
      {graphError !== null && <Failure error={graphError} />}
      {model === undefined && graphError === null && (
        <Skeleton label="Loading the graph…" block className="skeleton-graph" />
      )}
      {model?.nodes.length === 0 && <p className="empty">The graph has no nodes.</p>}
      {model !== undefined && model.nodes.length > 0 && (
        <>
          <p className="muted graph-summary">
            {model.nodes.length} nodes, {model.edges.length} edges, {anomalous} anomalous; laid out from{" "}
            {model.roots.join(", ")}.
          </p>
          {view === "graph" ? (
            <>
              <ZoomTools controls={controls} />
              {opening === "focus" && (
                <p className="small graph-opened">
                  Opened on {focusName(model)} at a size you can read. Fit shows all {model.nodes.length}{" "}
                  nodes.
                </p>
              )}
              {/* An application: screen readers pass it the arrow keys (an img would keep them).
                  aria-keyshortcuts names "=" for zoom in, since "+" joins keys in that attribute. */}
              <div
                className="graph-frame"
                role="application"
                aria-roledescription="graph"
                tabIndex={0}
                aria-label={`Dependency graph with ${String(model.nodes.length)} nodes and ${String(model.edges.length)} edges; the table view lists them. Arrow keys move it, plus or equals and minus zoom, 0 fits it.`}
                aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown = - 0"
                onKeyDown={(e) => {
                  if (controls === null || e.altKey || e.ctrlKey || e.metaKey) return;
                  const act = keyControl(controls, e.key, e.shiftKey);
                  if (act === null) return;
                  e.preventDefault(); // an arrow key moves the graph, not the page
                  act();
                }}
                onMouseDown={(e) => {
                  // Cytoscape takes the focus away on a press; a click on the graph gives it the
                  // focus back, so its keys work after a click too (no ring: it is not keyboard focus).
                  e.currentTarget.focus({ preventScroll: true });
                }}
              >
                <Suspense fallback={<Skeleton label="Loading the graph…" block className="skeleton-graph" />}>
                  <GraphCanvas
                    model={model}
                    tokens={tokens}
                    onControls={setControls}
                    onOpening={setOpening}
                  />
                </Suspense>
              </div>
              <GraphLegend />
            </>
          ) : (
            <GraphTables model={model} />
          )}
        </>
      )}
    </section>
  );
}
