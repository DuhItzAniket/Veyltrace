// Stand-in for the Cytoscape chunk (views/GraphCanvas.tsx) under jsdom, which has no canvas: it shows
// what it was given and answers the zoom controls with a viewport of its own, so the graph section's
// buttons and keys can be tested. The gestures themselves are tested in graphView.test.ts.
import { useEffect, useState } from "react";

import type { GraphModel } from "../views/graphModel";
import { type GraphControls, ZOOM_STEP } from "../views/graphView";

const FITTED = { zoom: 1, x: 0, y: 0 };

export default function GraphCanvasStub(props: {
  model: GraphModel;
  onControls: (controls: GraphControls | null) => void;
}) {
  const { model, onControls } = props;
  const [view, setView] = useState(FITTED);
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
      },
      panBy: (dx, dy) => {
        setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
      },
    });
    return () => {
      onControls(null);
    };
  }, [onControls]);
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
