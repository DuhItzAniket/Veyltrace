// Zoom and pan of the propagation graph (docs/06 §5.2 e), apart from Cytoscape so it can be tested
// without a canvas. The page keeps its own scrolling: the wheel zooms only with Ctrl or ⌘ (or a
// trackpad pinch, which browsers send as a Ctrl+wheel), one finger scrolls the page even when it
// starts on the graph, and two fingers pinch to zoom and move to pan. A mouse drags to pan
// (Cytoscape's own panning), and the Fit, zoom and arrow-key controls act through `GraphControls`.

export interface Point {
  x: number;
  y: number;
}

/** Cytoscape's viewport: rendered = model × zoom + pan, in px of the canvas. */
export interface Viewport {
  zoom: number;
  pan: Point;
}

export interface ZoomLimits {
  min: number;
  max: number;
}

/** What the controls next to the graph (and its arrow keys) ask the drawing to do. */
export interface GraphControls {
  zoomIn(): void;
  zoomOut(): void;
  /** Back to the whole graph, as first drawn. */
  fit(): void;
  /** Move the drawing by (dx, dy) px on screen. */
  panBy(dx: number, dy: number): void;
}

// Per button press or key (a priori): from the whole 46-node graph fitted to a phone at zoom 0.09,
// five presses reach readable labels (0.09 × 1.5^5 ≈ 0.68 ≥ 0.6); a step of 1.25 needed nine.
export const ZOOM_STEP = 1.5;
export const PAN_STEP = 60; // px per arrow key; Shift moves three times as far (a priori)

export function clampZoom(zoom: number, limits: ZoomLimits): number {
  return Math.min(limits.max, Math.max(limits.min, zoom));
}

/** Zoom by `factor`, keeping the drawing's point under `at` (canvas px) where it is. */
export function zoomAbout(view: Viewport, factor: number, at: Point, limits: ZoomLimits): Viewport {
  const zoom = clampZoom(view.zoom * factor, limits);
  const k = zoom / view.zoom;
  return { zoom, pan: { x: at.x - (at.x - view.pan.x) * k, y: at.y - (at.y - view.pan.y) * k } };
}

/** How the drawing shows the graph: all of it, or its focus (graphModel.ts) at a readable zoom. */
export type GraphOpening = "whole" | "focus";

/** A box in the drawing's own coordinates (Cytoscape's model px). */
export interface Box {
  x1: number;
  y1: number;
  w: number;
  h: number;
}

/** The pan along one axis that moves `[lo, hi]` (canvas px at pan 0) the least into `[min, max]`. */
function nudge(lo: number, hi: number, pan: number, min: number, max: number): number {
  if (lo + pan < min) return min - lo;
  if (hi + pan > max) return max - hi;
  return pan;
}

/**
 * The opening view of a graph that fits whole only below a readable zoom (a 46-node graph on a
 * phone): `focus` (the card path, else the candidate set, else the entry services) as large as it
 * fits in the canvas, within `zoom`, centred on it. When even the focus needs less than `zoom.min`,
 * that zoom, still centred on the focus but moved the least that brings `anchor` (the focus's first
 * node: the candidate the card names) into view, at one side with the rest of the path running from
 * it across the canvas. `pad` px stay free at each side.
 */
export function focusView(
  canvas: { w: number; h: number },
  pad: number,
  focus: Box,
  anchor: Box,
  zoom: ZoomLimits,
): Viewport {
  const fits = Math.min(
    (canvas.w - 2 * pad) / Math.max(1, focus.w),
    (canvas.h - 2 * pad) / Math.max(1, focus.h),
  );
  const level = clampZoom(fits, zoom);
  const mid = { x: focus.x1 + focus.w / 2, y: focus.y1 + focus.h / 2 };
  const pan = { x: canvas.w / 2 - mid.x * level, y: canvas.h / 2 - mid.y * level };
  if (fits >= zoom.min) return { zoom: level, pan };
  return {
    zoom: level,
    pan: {
      x: nudge(anchor.x1 * level, (anchor.x1 + anchor.w) * level, pan.x, pad, canvas.w - pad),
      y: nudge(anchor.y1 * level, (anchor.y1 + anchor.h) * level, pan.y, pad, canvas.h - pad),
    },
  };
}

function distance(a: Point, b: Point): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function middle(a: Point, b: Point): Point {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
}

/**
 * Two fingers moved from `from` to `to` since the gesture began at `start`: the zoom follows the
 * change in their distance, and the drawing's point that was between them stays between them.
 */
export function pinch(
  start: Viewport,
  from: readonly [Point, Point],
  to: readonly [Point, Point],
  limits: ZoomLimits,
): Viewport {
  const before = distance(from[0], from[1]);
  const zoom = clampZoom(start.zoom * (before > 0 ? distance(to[0], to[1]) / before : 1), limits);
  const m0 = middle(from[0], from[1]);
  const m1 = middle(to[0], to[1]);
  const model = { x: (m0.x - start.pan.x) / start.zoom, y: (m0.y - start.pan.y) / start.zoom };
  return { zoom, pan: { x: m1.x - model.x * zoom, y: m1.y - model.y * zoom } };
}

const WHEEL_RATE = 0.002; // zoom e-fold per px of wheel delta (a priori: one mouse notch ≈ 20 %)

/** The zoom factor of one Ctrl+wheel event (px, lines or pages), at most halving or doubling. */
export function wheelFactor(deltaY: number, deltaMode: number): number {
  const px = deltaMode === 1 ? deltaY * 16 : deltaMode === 2 ? deltaY * 400 : deltaY;
  return Math.min(2, Math.max(0.5, Math.exp(-px * WHEEL_RATE)));
}

/** A key pressed while the graph frame has the focus, as a control call; null for other keys. */
export function keyControl(controls: GraphControls, key: string, shift: boolean): (() => void) | null {
  const step = shift ? 3 * PAN_STEP : PAN_STEP;
  switch (key) {
    case "+":
    case "=":
      return () => {
        controls.zoomIn();
      };
    case "-":
    case "_":
      return () => {
        controls.zoomOut();
      };
    case "0":
      return () => {
        controls.fit();
      };
    // An arrow shows more of that side, as on a map: the drawing moves the other way.
    case "ArrowLeft":
      return () => {
        controls.panBy(step, 0);
      };
    case "ArrowRight":
      return () => {
        controls.panBy(-step, 0);
      };
    case "ArrowUp":
      return () => {
        controls.panBy(0, step);
      };
    case "ArrowDown":
      return () => {
        controls.panBy(0, -step);
      };
    default:
      return null;
  }
}

/** The viewport a gesture reads and sets (a Cytoscape core, or a stand-in in tests). */
export interface ViewportTarget {
  viewport(): Viewport;
  setViewport(view: Viewport): void;
  limits(): ZoomLimits;
}

function fingers(e: TouchEvent, box: DOMRect): [Point, Point] | null {
  const a = e.touches[0];
  const b = e.touches[1];
  if (a === undefined || b === undefined) return null;
  return [
    { x: a.clientX - box.left, y: a.clientY - box.top },
    { x: b.clientX - box.left, y: b.clientY - box.top },
  ];
}

/**
 * Wheel and touch zoom on `element`, the Cytoscape container. Every touch is kept from Cytoscape,
 * whose own touch handling pans on one finger (taking the page's scrolling) and starts a context tap
 * when two fingers land close together (so pinching in did not zoom out). `onMove` is told when the
 * person moved the view. Returns the function that removes the listeners.
 */
export function attachGestures(element: HTMLElement, target: ViewportTarget, onMove: () => void): () => void {
  const onWheel = (e: WheelEvent) => {
    if (!e.ctrlKey && !e.metaKey) return; // a plain wheel scrolls the page
    e.preventDefault(); // neither the page scrolls nor the browser zooms it
    const box = element.getBoundingClientRect();
    const at = { x: e.clientX - box.left, y: e.clientY - box.top };
    target.setViewport(zoomAbout(target.viewport(), wheelFactor(e.deltaY, e.deltaMode), at, target.limits()));
    onMove();
  };
  let gesture: { start: Viewport; from: [Point, Point] } | null = null;
  const begin = (e: TouchEvent) => {
    const pair = fingers(e, element.getBoundingClientRect());
    gesture = pair === null ? null : { start: target.viewport(), from: pair };
  };
  const onStart = (e: TouchEvent) => {
    e.stopImmediatePropagation();
    begin(e);
  };
  const onTouchMove = (e: TouchEvent) => {
    e.stopImmediatePropagation();
    // One finger, or a scroll the browser already started: the page scrolls.
    if (gesture === null || !e.cancelable) return;
    const pair = fingers(e, element.getBoundingClientRect());
    if (pair === null) return;
    e.preventDefault();
    target.setViewport(pinch(gesture.start, gesture.from, pair, target.limits()));
    onMove();
  };
  // A finger lifted or added: go on from the fingers still down (fewer than two: no gesture).
  const onEnd = (e: TouchEvent) => {
    e.stopImmediatePropagation();
    begin(e);
  };
  const capture = { capture: true } as const;
  element.addEventListener("wheel", onWheel, { passive: false });
  element.addEventListener("touchstart", onStart, { capture: true, passive: true });
  element.addEventListener("touchmove", onTouchMove, { capture: true, passive: false });
  element.addEventListener("touchend", onEnd, capture);
  element.addEventListener("touchcancel", onEnd, capture);
  return () => {
    element.removeEventListener("wheel", onWheel);
    element.removeEventListener("touchstart", onStart, capture);
    element.removeEventListener("touchmove", onTouchMove, capture);
    element.removeEventListener("touchend", onEnd, capture);
    element.removeEventListener("touchcancel", onEnd, capture);
  };
}
