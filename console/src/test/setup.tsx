// Vitest setup (docs/06 §5.5): jsdom has no canvas, so the two canvas chunks (Cytoscape graph,
// ECharts timeline) are replaced by stand-ins that show what they were given. Their inputs are
// tested directly (graphModel, timelineModel, timelineOption); the table views are the same data.
// Every test starts with empty storage: the console remembers the dataset and the last page there
// (prefs.ts), which would otherwise leak from one test into the next.
import { afterEach, vi } from "vitest";

import type { GraphModel } from "../views/graphModel";
import type { TimelineOption } from "../views/timelineOption";

afterEach(() => {
  window.localStorage.clear();
});

// jsdom does no layout, so it has no scrollIntoView; a field link calls it to show a definition.
Element.prototype.scrollIntoView = function scrollIntoView() {
  // nothing to scroll in jsdom
};

vi.mock("../views/GraphCanvas", () => ({
  default: ({ model }: { model: GraphModel }) => (
    <div data-testid="graph-canvas" data-roots={model.roots.join(",")}>
      {model.nodes.length} nodes drawn
    </div>
  ),
}));

vi.mock("../views/TimelineChart", () => ({
  default: ({ option }: { option: TimelineOption }) => (
    <div data-testid="timeline-chart">
      {/* The data-less "windows" series only carries the window names above the lines. */}
      {Array.isArray(option.series) ? option.series.filter((x) => x.name !== "windows").length : 0} lines
      drawn
    </div>
  ),
}));

vi.mock("../views/LiveChart", () => ({
  default: ({ label }: { label: string }) => <div data-testid="live-chart">{label}</div>,
}));
