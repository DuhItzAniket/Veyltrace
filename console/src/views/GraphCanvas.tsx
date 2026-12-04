// The Cytoscape.js drawing of the propagation graph (docs/06 §5.2 e), in its own lazily loaded
// chunk. Layout: breadthfirst from the entry services, directed, sorted by id at each depth and
// not animated, so the same graph always lands in the same place (console/AGENTS.md rule 4).
// Meaning never rides on colour alone: candidate-set members have a thick double outline, card-path
// nodes a filled body, anomalous edges are dashed and thicker, unknown edges dotted; node kinds
// have their own shapes. The table view next to it lists the same rows. It opens fitted to its
// width, unless that leaves the labels unreadable (a 46-node graph on a phone): then it opens on the
// card path at a readable size, and Fit shows the whole graph. Ctrl+wheel, a pinch, the Fit and zoom
// buttons and the arrow keys zoom and pan it (graphView.ts), while a plain wheel and one finger still
// scroll the page.
import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";

import type { Tokens } from "../tokens";
import { arcSameLevelEdges } from "./graphArc";
import { type GraphModel, type NodeView, layoutShape } from "./graphModel";
import {
  type Box,
  type GraphControls,
  type GraphOpening,
  type ViewportTarget,
  type ZoomLimits,
  ZOOM_STEP,
  attachGestures,
  focusView,
  zoomAbout,
} from "./graphView";

const LEVEL_H = 90; // px between layout levels at zoom 1 (a priori: a label and an arrow fit)
const SLOT_W = 170; // px per node on the widest level at zoom 1 (a priori: a long service id fits)

const PAD = 24; // px around the drawing
const MIN_H = 200; // canvas height bounds (a priori: a deep graph is shrunk, the page scrolls)
const MAX_H = 560;
// A graph fitted below this zoom has labels under 8 px (13 px at zoom 1): it opens on its focus at
// this zoom or more instead, in a canvas at least ROOM_H tall (a priori: about half a phone screen).
const READABLE = 0.6;
const ROOM_H = 360;
const FIT_MAX = 1.15; // a small graph is enlarged a little when fitted, not past a readable size
// The focus of a graph too large to read whole opens at most at zoom 1, its labels' drawn 13 px: a
// closer view would leave out the neighbours that give it context (a priori).
const FOCUS_MAX = 1;
const ZOOM_MAX = 3; // zooming in stops here: 13 px labels at 39 px (a priori)
const ZOOM_OUT = 0.5; // zooming out stops at half the fitted zoom (a priori: the whole graph and room)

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
    // Nothing on the drawing is pressed or selected: a drag only pans, without a grey press mark.
    // (Cytoscape's typings list every core property as required; this block sets one of them.)
    { selector: "core", style: { "active-bg-opacity": 0 } as cytoscape.Css.Core },
    { selector: ":active", style: { "overlay-opacity": 0 } },
  ];
}

function extent(eles: cytoscape.Collection): Box {
  const b = eles.boundingBox();
  return { x1: b.x1, y1: b.y1, w: b.w, h: b.h };
}

function elements(model: GraphModel): cytoscape.ElementDefinition[] {
  const nodes = model.nodes.map((n) => ({
    data: { id: n.id, kind: n.kind },
    classes: [n.isEntry ? "entry" : "", n.onPath ? "path" : "", n.inSet ? "member" : ""].join(" ").trim(),
    pannable: true, // a drag that starts on a node pans too
  }));
  const edges = model.edges.map((e) => ({
    data: { id: e.id, source: e.src, target: e.dst },
    classes: [e.anomalous === null ? "unknown" : e.anomalous ? "anomalous" : "", e.onPath ? "path" : ""]
      .join(" ")
      .trim(),
  }));
  return [...nodes, ...edges];
}

export default function GraphCanvas(props: {
  model: GraphModel;
  tokens: Tokens;
  /** Receives the zoom and pan controls once the graph is drawn, and null when it is gone. */
  onControls: (controls: GraphControls | null) => void;
  /** Told how the drawing opened, and "whole" again after Fit. */
  onOpening: (opening: GraphOpening) => void;
}) {
  const { model, tokens, onControls, onOpening } = props;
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
      // Cytoscape's own wheel and touch zoom would take the page's scrolling: graphView.ts zooms
      // instead. A mouse drag pans (Cytoscape's panning); touches never reach Cytoscape.
      maxZoom: FIT_MAX,
      userZoomingEnabled: false,
      userPanningEnabled: true,
      boxSelectionEnabled: false,
      autoungrabify: true,
      autounselectify: true,
    });
    arcSameLevelEdges(cy);
    let limits: ZoomLimits = { min: ZOOM_OUT, max: ZOOM_MAX };
    const target: ViewportTarget = {
      viewport: () => ({ zoom: cy.zoom(), pan: { ...cy.pan() } }),
      setViewport: (view) => {
        cy.viewport({ zoom: view.zoom, pan: view.pan });
      },
      limits: () => limits,
    };
    // How the view was set last: as it opened, fitted whole by Fit, or moved by the person. A resize
    // sets it again in the first two cases.
    let shown: "open" | "fit" | "moved" = "open";
    /** The whole graph, as large as fits up to FIT_MAX; the zoom limits follow it. */
    const fit = (): number => {
      cy.maxZoom(FIT_MAX);
      cy.minZoom(1e-3);
      cy.fit(undefined, PAD);
      const fitted = cy.zoom();
      limits = { min: Math.min(fitted, 1) * ZOOM_OUT, max: Math.max(ZOOM_MAX, fitted) };
      cy.maxZoom(limits.max);
      cy.minZoom(limits.min);
      return fitted;
    };
    /** The whole graph when its labels can be read so; else its focus at a readable zoom. */
    const open = () => {
      const ids = new Set(model.focus);
      const focus = cy.nodes().filter((n) => ids.has(n.id()));
      const anchor = cy.getElementById(model.focus[0] ?? "");
      if (fit() >= READABLE || focus.empty() || anchor.empty()) {
        onOpening("whole");
        return;
      }
      const canvas = { w: cy.width(), h: cy.height() };
      target.setViewport(
        focusView(canvas, PAD, extent(focus), extent(anchor), { min: READABLE, max: FOCUS_MAX }),
      );
      onOpening("focus");
    };
    // The frame takes the drawing's height at the zoom that fits its width, so there is no band of
    // empty canvas above and below a small graph, and a narrow phone frame gets a shorter canvas;
    // a graph that would shrink past readable labels gets ROOM_H, for its focus at a readable zoom.
    const bounds = cy.elements().boundingBox();
    const size = () => {
      const zoom = Math.min(FIT_MAX, (container.clientWidth - 2 * PAD) / Math.max(1, bounds.w));
      const least = zoom < READABLE ? ROOM_H : MIN_H;
      container.style.height = `${String(Math.round(Math.min(MAX_H, Math.max(least, bounds.h * zoom + 2 * PAD))))}px`;
      cy.resize();
      if (shown === "open") open();
      else if (shown === "fit") fit();
    };
    size();
    const observer = new ResizeObserver(() => {
      size();
    });
    observer.observe(container);
    const onMove = () => {
      shown = "moved";
    };
    const detach = attachGestures(container, target, onMove);
    cy.on("dragpan", onMove);
    const zoomBy = (factor: number) => {
      const centre = { x: cy.width() / 2, y: cy.height() / 2 };
      target.setViewport(zoomAbout(target.viewport(), factor, centre, limits));
      shown = "moved";
    };
    onControls({
      zoomIn: () => {
        zoomBy(ZOOM_STEP);
      },
      zoomOut: () => {
        zoomBy(1 / ZOOM_STEP);
      },
      fit: () => {
        shown = "fit";
        fit();
        onOpening("whole");
      },
      panBy: (dx, dy) => {
        cy.panBy({ x: dx, y: dy });
        shown = "moved";
      },
    });
    return () => {
      onControls(null);
      detach();
      observer.disconnect();
      cy.destroy();
    };
  }, [model, tokens, onControls, onOpening]);
  return <div ref={box} className="graph-canvas" />;
}
