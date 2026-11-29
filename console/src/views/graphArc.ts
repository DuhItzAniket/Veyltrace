// Same-level edges of the propagation graph drawing (GraphCanvas): kept out of the lazily loaded
// canvas module so it can be tested with a headless Cytoscape core.
import type cytoscape from "cytoscape";

// An edge between two nodes of one level would run straight through the nodes between them and
// read as edges that do not exist, so it arcs above the level instead: the control point sits
// BEND_BASE px plus BEND_PER_PX of the span above the line, at most BEND_MAX (a priori: the arc
// clears a 30 px node at every slot of a 4-slot span and stays below the labels of the level above).
const BEND_BASE = 40;
const BEND_PER_PX = 0.12;
const BEND_MAX = 80;
const SAME_LEVEL_PX = 1; // positions closer than this in y are one level

/** Mark every edge whose ends share a level so it arcs above the level (see BEND_BASE). The
 * normal Cytoscape bends along is (-dy, dx) of the edge's own direction, which points down for a
 * left-to-right edge, so the distance is negative then. */
export function arcSameLevelEdges(cy: cytoscape.Core): void {
  cy.edges().forEach((edge) => {
    const s = edge.source().position();
    const t = edge.target().position();
    const dx = t.x - s.x;
    if (edge.source().same(edge.target()) || Math.abs(t.y - s.y) >= SAME_LEVEL_PX || dx === 0) return;
    const bend = Math.min(BEND_MAX, BEND_BASE + BEND_PER_PX * Math.abs(dx));
    edge.data("bend", -Math.sign(dx) * bend);
    edge.addClass("level");
  });
}
