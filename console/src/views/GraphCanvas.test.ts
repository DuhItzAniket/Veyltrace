import cytoscape from "cytoscape";
import { describe, expect, it } from "vitest";

import { arcSameLevelEdges } from "./graphArc";

describe("graph canvas: same-level edges", () => {
  it("arcs an edge between nodes of one level above the level, and leaves the others straight", () => {
    // Final review of #679: recommend -> catalog ran straight through checkout and read as two
    // edges that do not exist (synth case 067c1ba0c360).
    const cy = cytoscape({
      headless: true,
      layout: { name: "preset" },
      elements: [
        { data: { id: "frontend" }, position: { x: 170, y: 0 } },
        { data: { id: "recommend" }, position: { x: 0, y: 90 } },
        { data: { id: "checkout" }, position: { x: 170, y: 90 } },
        { data: { id: "catalog" }, position: { x: 340, y: 90 } },
        { data: { id: "e1", source: "frontend", target: "checkout" } },
        { data: { id: "e2", source: "recommend", target: "catalog" } },
        { data: { id: "e3", source: "catalog", target: "recommend" } },
      ],
    });
    arcSameLevelEdges(cy);
    expect(cy.$id("e1").hasClass("level")).toBe(false);
    expect(cy.$id("e2").hasClass("level")).toBe(true);
    // Cytoscape bends along (-dy, dx) of the edge's own direction: down for left-to-right, so a
    // negative distance arcs up; the reverse edge needs the opposite sign to arc up as well.
    expect(cy.$id("e2").data("bend")).toBeLessThan(0);
    expect(cy.$id("e3").data("bend")).toBeGreaterThan(0);
    expect(Math.abs(cy.$id("e2").data("bend") as number)).toBeLessThanOrEqual(80);
    cy.destroy();
  });
});
