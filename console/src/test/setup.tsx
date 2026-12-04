// Vitest setup (docs/06 §5.5): jsdom has no canvas, so the two canvas chunks (Cytoscape graph,
// ECharts timeline) are replaced by stand-ins that show what they were given. Their inputs are
// tested directly (graphModel, graphView, timelineModel, timelineOption); the table views are the
// same data. Every test starts with empty storage: the console remembers the dataset and the last
// page there (prefs.ts), which would otherwise leak from one test into the next.
import { afterEach, beforeEach, vi } from "vitest";

import type { TimelineOption } from "../views/timelineOption";

// Every test starts as a device that finished the first-run guide, so pages open where the test
// renders them; Welcome.test.tsx removes the key to test the guide's gate.
beforeEach(() => {
  window.localStorage.setItem("veyltrace.onboarded", "1");
});

afterEach(() => {
  window.localStorage.clear();
});

// jsdom does no layout, so it has no scrollIntoView; a field link calls it to show a definition.
Element.prototype.scrollIntoView = function scrollIntoView() {
  // nothing to scroll in jsdom
};

vi.mock("../views/GraphCanvas", () => import("./graphCanvasStub"));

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
