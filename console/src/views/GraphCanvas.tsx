// The Cytoscape.js drawing of the propagation graph (docs/06 §5.2 e), in its own lazily loaded
// chunk. Layout: breadthfirst from the entry services, directed, sorted by id at each depth and
// not animated, so the same graph always lands in the same place (console/AGENTS.md rule 4).
// Meaning never rides on colour alone: candidate-set members have a thick double outline, card-path
// nodes a filled body, anomalous edges are dashed and thicker, unknown edges dotted; node kinds
// have their own shapes. The table view next to it lists the same rows.
import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";

import type { Tokens } from "../tokens";
import { arcSameLevelEdges } from "./graphArc";
import { type GraphModel, type NodeView, layoutShape } from "./graphModel";

const LEVEL_H = 90; // px between layout levels at zoom 1 (a priori: a label and an arrow fit)
const SLOT_W = 170; // px per node on the widest level at zoom 1 (a priori: a long service id fits)

const PAD = 24; // px around the drawing
const MIN_H = 200; // canvas height bounds (a priori: a deep graph is shrunk, the page scrolls)
const MAX_H = 560;

const SHAPE: Record<NodeView["kind"], cytoscape.Css.NodeShape> = {
  entry: "round-rectangle",
  service: "ellipse",
  db: "barrel",
  cache: "hexagon",
  queue: "rhomboid",
  external: "diamond",
};

function style(t: Tokens): cytoscape.StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        label: "data(id)",
        "font-family": t.font,
        "font-size": 13,
        "font-weight": 600,
        color: t.text,
        "text-valign": "bottom",
        "text-margin-y": 6,
        "text-wrap": "ellipsis",
        "text-max-width": "180px", // room for a long id such as card-gateway.example
        "text-background-color": t.bg,
        "text-background-opacity": 0.85,
        "text-background-padding": "2px",
        width: 30,
        height: 30,
        "background-color": t.surface2,
        "border-width": 1.5,
        "border-color": t.textMuted,
      },
    },
    ...(Object.entries(SHAPE) as [NodeView["kind"], cytoscape.Css.NodeShape][]).map(([kind, shape]) => ({
      selector: `node[kind = "${kind}"]`,
      style: { shape },
    })),
    { selector: "node.entry", style: { width: 44, height: 28 } },
    { selector: "node.path", style: { "background-color": t.brand, "border-color": t.brandStrong } },
    {
      selector: "node.member",
      style: { "border-width": 6, "border-style": "double", "border-color": t.text },
    },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "curve-style": "bezier",
        "line-color": t.textMuted,
        "target-arrow-color": t.textMuted,
        "target-arrow-shape": "triangle",
        "arrow-scale": 0.9,
      },
    },
    {
      selector: "edge.level",
      style: {
        "curve-style": "unbundled-bezier",
        "control-point-distances": "data(bend)",
        "control-point-weights": 0.5,
      },
    },
    { selector: "edge.unknown", style: { "line-style": "dotted" } },
    {
      selector: "edge.anomalous",
      style: {
        width: 3,
        "line-style": "dashed",
        "line-dash-pattern": [7, 4],
        "line-color": t.bad,
        "target-arrow-color": t.bad,
      },
    },
    { selector: "edge.path", style: { width: 4, "z-index": 2 } },
  ];
}

function elements(model: GraphModel): cytoscape.ElementDefinition[] {
  const nodes = model.nodes.map((n) => ({
    data: { id: n.id, kind: n.kind },
    classes: [n.isEntry ? "entry" : "", n.onPath ? "path" : "", n.inSet ? "member" : ""].join(" ").trim(),
  }));
  const edges = model.edges.map((e) => ({
    data: { id: e.id, source: e.src, target: e.dst },
    classes: [e.anomalous === null ? "unknown" : e.anomalous ? "anomalous" : "", e.onPath ? "path" : ""]
      .join(" ")
      .trim(),
  }));
  return [...nodes, ...edges];
}

export default function GraphCanvas({ model, tokens }: { model: GraphModel; tokens: Tokens }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const container = box.current;
    if (container === null) return;
    const shape = layoutShape(model);
    const cy = cytoscape({
      container,
      elements: elements(model),
      style: style(tokens),
      layout: {
        name: "breadthfirst",
        roots: model.roots,
        directed: true,
        // Laid out in a box sized by the graph, not the frame: spread over a wide frame, a small
        // graph would be fitted at a zoom with unreadable labels.
        boundingBox: { x1: 0, y1: 0, w: shape.breadth * SLOT_W, h: shape.depth * LEVEL_H },
        spacingFactor: 1,
        nodeDimensionsIncludeLabels: true,
        padding: 24,
        animate: false,
        depthSort: (a, b) => (a.id() < b.id() ? -1 : a.id() > b.id() ? 1 : 0),
      },
      // Fit, not explore: the page scrolls, the graph does not steal the wheel or touch.
      maxZoom: 1.15, // a small graph is enlarged a little, not past a readable size
      userZoomingEnabled: false,
      userPanningEnabled: false,
      boxSelectionEnabled: false,
      autoungrabify: true,
      autounselectify: true,
    });
    arcSameLevelEdges(cy);
    // The frame takes the drawing's height at the zoom that fits its width, so there is no band of
    // empty canvas above and below a small graph, and a narrow phone frame gets a shorter canvas.
    const bounds = cy.elements().boundingBox();
    const size = () => {
      const zoom = Math.min(1.15, (container.clientWidth - 2 * PAD) / Math.max(1, bounds.w));
      container.style.height = `${String(Math.round(Math.min(MAX_H, Math.max(MIN_H, bounds.h * zoom + 2 * PAD))))}px`;
      cy.resize();
      cy.fit(undefined, PAD);
    };
    size();
    const observer = new ResizeObserver(() => {
      size();
    });
    observer.observe(container);
    return () => {
      observer.disconnect();
      cy.destroy();
    };
  }, [model, tokens]);
  return <div ref={box} className="graph-canvas" />;
}
