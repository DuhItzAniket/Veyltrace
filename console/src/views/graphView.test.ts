// Zoom and pan of the propagation graph (docs/06 §5.2 e, graphView.ts): the viewport arithmetic, the
// keys, and the wheel and touch handling on a stand-in viewport, since jsdom has no canvas for
// Cytoscape. The v1.0 Android audit found a 46-node graph unreadable with zoom and pan turned off.
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  type GraphControls,
  PAN_STEP,
  type Point,
  type Viewport,
  attachGestures,
  clampZoom,
  focusView,
  keyControl,
  pinch,
  wheelFactor,
  zoomAbout,
} from "./graphView";

const LIMITS = { min: 0.25, max: 3 };

/** The drawing's point under a canvas point. */
function modelAt(view: Viewport, at: Point): Point {
  return { x: (at.x - view.pan.x) / view.zoom, y: (at.y - view.pan.y) / view.zoom };
}

describe("viewport arithmetic", () => {
  it("zooms about a point, which stays where it is, within the limits", () => {
    const view = { zoom: 0.5, pan: { x: 10, y: -20 } };
    const at = { x: 120, y: 80 };
    const next = zoomAbout(view, 2, at, LIMITS);
    expect(next.zoom).toBe(1);
    expect(modelAt(next, at)).toEqual(modelAt(view, at));
    expect(zoomAbout(view, 100, at, LIMITS).zoom).toBe(3);
    expect(clampZoom(0.01, LIMITS)).toBe(0.25);
  });

  it("follows two fingers: their spread zooms, their movement pans", () => {
    const start = { zoom: 1, pan: { x: 0, y: 0 } };
    const from = [
      { x: 100, y: 100 },
      { x: 200, y: 100 },
    ] as const;
    // Spread to twice the distance about the same middle: twice the zoom, the middle stays put.
    const spread = pinch(
      start,
      from,
      [
        { x: 50, y: 100 },
        { x: 250, y: 100 },
      ],
      LIMITS,
    );
    expect(spread.zoom).toBe(2);
    expect(modelAt(spread, { x: 150, y: 100 })).toEqual({ x: 150, y: 100 });
    // Both fingers 30 px down and 20 px left: the drawing moves with them, at the same zoom.
    const moved = pinch(
      start,
      from,
      [
        { x: 80, y: 130 },
        { x: 180, y: 130 },
      ],
      LIMITS,
    );
    expect(moved).toEqual({ zoom: 1, pan: { x: -20, y: 30 } });
    // Pinching in from fingers close together zooms out (Cytoscape read it as a context tap).
    const close = [
      { x: 140, y: 100 },
      { x: 180, y: 100 },
    ] as const;
    expect(
      pinch(
        start,
        close,
        [
          { x: 150, y: 100 },
          { x: 170, y: 100 },
        ],
        LIMITS,
      ).zoom,
    ).toBe(0.5);
  });

  it("turns a wheel turn into a bounded zoom factor: up zooms in", () => {
    expect(wheelFactor(-100, 0)).toBeGreaterThan(1);
    expect(wheelFactor(100, 0)).toBeLessThan(1);
    expect(wheelFactor(-3, 1)).toBeCloseTo(wheelFactor(-48, 0));
    expect(wheelFactor(-100_000, 0)).toBe(2);
    expect(wheelFactor(100_000, 0)).toBe(0.5);
  });
});

describe("the opening view of a graph too large to read whole", () => {
  // A phone's canvas (330 x 360 px, 24 px kept free) and the readable zoom range of GraphCanvas.
  const canvas = { w: 330, h: 360 };
  const PAD = 24;
  const READABLE = { min: 0.6, max: 1 };
  const centre = (view: Viewport) => modelAt(view, { x: canvas.w / 2, y: canvas.h / 2 });

  it("shows the whole focus as large as it fits, centred on it", () => {
    // A card path of four levels: 282 / 200 and 312 / 400 px of room, so zoom 0.78.
    const focus = { x1: 1000, y1: 0, w: 200, h: 400 };
    const view = focusView(canvas, PAD, focus, { x1: 1000, y1: 0, w: 40, h: 40 }, READABLE);
    expect(view.zoom).toBeCloseTo(312 / 400);
    expect(centre(view).x).toBeCloseTo(1100);
    expect(centre(view).y).toBeCloseTo(200);
  });

  it("never zooms a small focus past its labels' drawn size", () => {
    const one = { x1: 50, y1: 60, w: 40, h: 40 };
    const view = focusView(canvas, PAD, one, one, READABLE);
    expect(view.zoom).toBe(1);
    expect(centre(view).x).toBeCloseTo(70);
    expect(centre(view).y).toBeCloseTo(80);
  });

  it("keeps a readable zoom with the candidate in view when even the focus is too wide", () => {
    // The 46-node graph fitted whole at zoom 0.09: its focus would need 0.094 here. The view stays
    // on the focus, moved the least that brings the candidate in: it sits at the right edge, and the
    // rest of the path runs from it towards the middle of the focus.
    const focus = { x1: 0, y1: 0, w: 3000, h: 400 };
    const anchor = { x1: 2500, y1: 300, w: 60, h: 50 };
    const view = focusView(canvas, PAD, focus, anchor, READABLE);
    expect(view.zoom).toBe(0.6);
    const left = anchor.x1 * view.zoom + view.pan.x;
    const right = (anchor.x1 + anchor.w) * view.zoom + view.pan.x;
    expect(right).toBeCloseTo(canvas.w - PAD);
    expect(left).toBeGreaterThan(PAD);
    // Vertically the focus fits (400 x 0.6 = 240 of 312 px): it stays centred.
    expect(centre(view).y).toBeCloseTo(200);
    // A candidate already in view is not moved to: the view stays centred on the focus.
    const centred = focusView(canvas, PAD, focus, { x1: 1450, y1: 150, w: 60, h: 50 }, READABLE);
    expect(centre(centred).x).toBeCloseTo(1500);
    expect(centre(centred).y).toBeCloseTo(200);
  });
});

describe("keys on the focused graph", () => {
  function recorder() {
    const calls: string[] = [];
    const controls: GraphControls = {
      zoomIn: () => calls.push("in"),
      zoomOut: () => calls.push("out"),
      fit: () => calls.push("fit"),
      panBy: (dx, dy) => calls.push(`pan ${String(dx)} ${String(dy)}`),
    };
    return { calls, controls };
  }

  it("zooms with + and -, fits with 0, and moves with the arrows, further with Shift", () => {
    const { calls, controls } = recorder();
    for (const key of ["+", "=", "-", "0", "ArrowRight", "ArrowUp"]) keyControl(controls, key, false)?.();
    keyControl(controls, "ArrowLeft", true)?.();
    expect(calls).toEqual([
      "in",
      "in",
      "out",
      "fit",
      `pan ${String(-PAN_STEP)} 0`,
      `pan 0 ${String(PAN_STEP)}`,
      `pan ${String(3 * PAN_STEP)} 0`,
    ]);
    expect(keyControl(controls, "Tab", false)).toBeNull();
    expect(keyControl(controls, "a", false)).toBeNull();
  });
});

describe("wheel and touch on the graph", () => {
  afterEach(() => {
    document.body.replaceChildren();
  });

  /** A stand-in for the Cytoscape core, and the container it would draw in. */
  function setup() {
    const element = document.createElement("div");
    const canvas = document.createElement("canvas");
    element.append(canvas);
    document.body.append(element);
    let view: Viewport = { zoom: 1, pan: { x: 0, y: 0 } };
    const target = {
      viewport: () => view,
      setViewport: (next: Viewport) => {
        view = next;
      },
      limits: () => LIMITS,
    };
    const onMove = vi.fn();
    const detach = attachGestures(element, target, onMove);
    // Cytoscape listens on its container in the bubbling phase; the gestures must keep touches from it.
    const cytoscape = vi.fn();
    element.addEventListener("touchstart", cytoscape);
    return { element, canvas, view: () => view, onMove, detach, cytoscape };
  }

  function touch(type: string, points: Point[]): Event {
    const event = new Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, "touches", {
      value: points.map((p) => ({ clientX: p.x, clientY: p.y })),
    });
    return event;
  }

  it("leaves a plain wheel to the page, and zooms on Ctrl or ⌘ + wheel about the pointer", () => {
    const g = setup();
    const plain = new WheelEvent("wheel", { deltaY: -100, bubbles: true, cancelable: true });
    g.canvas.dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(false);
    expect(g.view().zoom).toBe(1);
    const ctrl = new WheelEvent("wheel", {
      deltaY: -100,
      ctrlKey: true,
      clientX: 50,
      clientY: 40,
      bubbles: true,
      cancelable: true,
    });
    g.canvas.dispatchEvent(ctrl);
    expect(ctrl.defaultPrevented).toBe(true);
    expect(g.view().zoom).toBeGreaterThan(1);
    expect(modelAt(g.view(), { x: 50, y: 40 })).toEqual({ x: 50, y: 40 });
    g.canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: 100, metaKey: true, bubbles: true }));
    expect(g.onMove).toHaveBeenCalledTimes(2);
  });

  it("lets one finger scroll the page, even from the drawing, and keeps every touch from Cytoscape", () => {
    const g = setup();
    g.canvas.dispatchEvent(touch("touchstart", [{ x: 10, y: 10 }]));
    const move = touch("touchmove", [{ x: 10, y: 60 }]);
    g.canvas.dispatchEvent(move);
    expect(move.defaultPrevented).toBe(false);
    expect(g.view()).toEqual({ zoom: 1, pan: { x: 0, y: 0 } });
    expect(g.cytoscape).not.toHaveBeenCalled();
  });

  it("zooms and pans with two fingers, and stops when one lifts", () => {
    const g = setup();
    g.canvas.dispatchEvent(
      touch("touchstart", [
        { x: 100, y: 100 },
        { x: 200, y: 100 },
      ]),
    );
    const move = touch("touchmove", [
      { x: 50, y: 100 },
      { x: 250, y: 100 },
    ]);
    g.canvas.dispatchEvent(move);
    expect(move.defaultPrevented).toBe(true);
    expect(g.view().zoom).toBe(2);
    expect(g.onMove).toHaveBeenCalledTimes(1);
    g.canvas.dispatchEvent(touch("touchend", [{ x: 50, y: 100 }]));
    const after = touch("touchmove", [{ x: 50, y: 160 }]);
    g.canvas.dispatchEvent(after);
    expect(after.defaultPrevented).toBe(false);
    expect(g.view().zoom).toBe(2);
    g.detach();
    g.canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: -100, ctrlKey: true, bubbles: true }));
    expect(g.view().zoom).toBe(2);
  });
});
