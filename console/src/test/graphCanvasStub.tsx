// Stand-in for the Cytoscape chunk (views/GraphCanvas.tsx) under jsdom, which has no canvas: it shows
// what it was given and answers the zoom controls with a viewport of its own, so the graph section's
// buttons and keys can be tested. The gestures themselves are tested in graphView.test.ts, the
// opening view's arithmetic there too (focusView).
import { useEffect, useState } from "react";

import type { GraphModel } from "../views/graphModel";
import { type GraphControls, type GraphOpening, ZOOM_STEP } from "../views/graphView";

const FITTED = { zoom: 1, x: 0, y: 0 };
/** Stand-in for "fits whole only below a readable zoom", which needs a canvas to measure. */
const FOCUS_OVER = 20; // nodes

export default function GraphCanvasStub(props: {
  model: GraphModel;
  onControls: (controls: GraphControls | null) => void;
  onOpening: (opening: GraphOpening) => void;
}) {
  const { model, onControls, onOpening } = props;
  const [view, setView] = useState(FITTED);
  useEffect(() => {
    onOpening(model.nodes.length > FOCUS_OVER ? "focus" : "whole");
  }, [model, onOpening]);
  useEffect(() => {
    onControls({
      zoomIn: () => {
        setView((v) => ({ ...v, zoom: v.zoom * ZOOM_STEP }));
      },
      zoomOut: () => {
        setView((v) => ({ ...v, zoom: v.zoom / ZOOM_STEP }));
      },
      fit: () => {
        setView(FITTED);
        onOpening("whole");
      },
      panBy: (dx, dy) => {
        setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
      },
    });
    return () => {
      onControls(null);
    };
  }, [onControls, onOpening]);
  return (
    <div
      data-testid="graph-canvas"
      data-roots={model.roots.join(",")}
      data-zoom={String(view.zoom)}
      data-pan={`${String(view.x)},${String(view.y)}`}
    >
      {model.nodes.length} nodes drawn
    </div>
  );
}
