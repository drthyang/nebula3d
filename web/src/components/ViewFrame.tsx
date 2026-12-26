// The interactive frame around one slice view: one zoom model on every slice
// view, the same as the NeXus Viewer's.  Hovering reads values: the pointer's
// point goes to onCursor, and the crosshair follows it in every linked view.
// A plain left click or drag does nothing, unless the one-shot box-zoom tool is
// armed (state/workspaceStore.ts): then a drag zooms into the box and puts the
// tool away (Esc on the view cancels it).  A page may take the plain click
// (`onClick`, off by default: the Bragg page's peak card); with the box zoom
// armed the press is the box's and no click is reported (viewClick.ts).
// Zoom and pan need no mode, as on an embedded map ("cooperative" gestures):
//   wheel    — when the page around the view can scroll, a plain wheel (or a
//              two-finger scroll) scrolls the page and a hint says "Use Ctrl +
//              scroll to zoom" (⌘ on macOS); Ctrl/⌘ + wheel zooms about the
//              pointer, and so does a trackpad pinch (ctrl+wheel in Chromium and
//              Firefox, GestureEvents in Safari).  When the page cannot scroll
//              (the view fills it) a plain wheel zooms.  A sideways scroll is
//              the page's.
//   drag     — a middle-button or Shift drag pans, and a two-finger touch drag
//              pans and pinches (one finger scrolls the page vertically, and
//              a tap or a sideways drag reads values, as a hover does) (iPad Safari's GestureEvents for that pinch are
//              ignored, so it zooms once); the view's centre stays on the data
//              (`bounds`), so it cannot be dragged off screen
//   double-click — returns to `fit` (the full view), as do a double-tap on a
//              touch screen, the header's Reset zoom and the 0 key
//   keys     — on the focused view, + / − zoom about the centre, the arrows
//              pan, 0 resets; the view's + / − buttons zoom too.
// The frame fills its view: the viewport's `half` spans the shorter side and a wide
// or tall view shows more of the slice.  The overlay draws axis ticks in the
// slice's units (on an oblique section, where each coordinate's line meets the
// bottom or left edge, so a tick reads what the cursor reads there), the
// crosshair shared by linked views, the zoom box and a field-of-view chip.  The
// view's pixel size reaches the canvas through ViewSizeContext.

import { useEffect, useRef, useState, type ReactNode } from "react";

import { useWorkspaceStore } from "../state/workspaceStore";
import { Kbd } from "./Kbd";
import { viewSizeText } from "./lengthUnit";
import { CLICK_PX, isViewClick } from "./viewClick";
import { IS_MAC } from "./usePlatform";
import { ViewSizeContext, type ViewSize } from "./viewSize";
import {
  axisTicks,
  boxViewport,
  clampToBounds,
  displayToPixel,
  panBy,
  pixelToDisplay,
  viewportBounds,
  wheelZoomFactor,
  zoomAbout,
  type Bounds,
  type Viewport,
} from "./viewport";

/** The hint a plain wheel shows over a view on a page that scrolls (its key drawn as a key cap). */
function ZoomHint() {
  return (
    <span className="vf-hint-text">
      Use {IS_MAC ? <Kbd name="Command">⌘</Kbd> : <Kbd>Ctrl</Kbd>} + scroll to zoom
    </span>
  );
}
const HINT_MS = 1500;
// Two taps this close in time and place are a double-tap (a reset), as a
// double-click is; browsers do not reliably send dblclick for one.
const DOUBLE_TAP_MS = 320;
const DOUBLE_TAP_PX = 30;

/**
 * Whether the page around `el` can scroll vertically: an ancestor that scrolls
 * (overflow auto or scroll, with more to show), or the document itself. Then a
 * plain wheel over a view is the page's, as over an embedded map.
 */
function pageCanScroll(el: Element): boolean {
  for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
    if (p.scrollHeight <= p.clientHeight + 1) continue;
    const oy = getComputedStyle(p).overflowY;
    if (oy === "auto" || oy === "scroll" || oy === "overlay") return true;
  }
  const doc = document.scrollingElement ?? document.documentElement;
  const hidden = (e: Element) => getComputedStyle(e).overflowY === "hidden";
  return doc.scrollHeight > doc.clientHeight + 1 && !hidden(document.documentElement) && !hidden(document.body);
}

// Safari's pinch (GestureEvent is WebKit-only, so not in the DOM types).
type GestureLike = Event & { scale?: number; clientX?: number; clientY?: number };

export interface AxisSpec {
  sx: number; // tick unit → display unit along X (2π/a for r.l.u., 1 for Å)
  sy: number;
  // Degrees between the displayed axes (a real-space section's axes_angle); 90 when left out.
  angle?: number;
  xLabel: string;
  yLabel: string;
  unit: string; // tick unit, e.g. "r.l.u." or "Å"
  fovUnit: string; // display unit for the field-of-view chip, e.g. "Å⁻¹"
  fovUnitY?: string; // the vertical axis's, where it is another one (a file without a cell: a, b, c)
}

interface Props {
  viewport: Viewport;
  onViewport: (v: Viewport) => void;
  fit: Viewport;
  // The data's display extent: the view's centre stays inside it (default: `fit`'s square).
  bounds?: Bounds;
  limit: (half: number) => number;
  // Returns to the full view (double-click, 0); default: onViewport(fit). Linked
  // views whose shared state is more than this view's viewport reset it whole.
  onReset?: () => void;
  axes: AxisSpec;
  cursor: [number, number] | null; // display point under the pointer in any linked view
  onCursor?: (p: [number, number] | null, size?: ViewSize) => void; // `size`: the view's, with a point from this view
  // A plain click or tap (no drag, no pan button, the box zoom not armed): the
  // view pixel, the pointer's place in the window and its kind.  Not sent for
  // the second tap of a double-tap, which resets the view.
  onClick?: (hit: ViewClick) => void;
  // Enter on the focused view.
  onActivate?: (view: { rect: DOMRect; el: HTMLElement }) => void;
  // The pointer is over something a click acts on: a hand, not the crosshair.
  clickable?: boolean;
  children: ReactNode;
}

export interface ViewClick {
  px: [number, number]; // in the view (CSS px)
  client: [number, number]; // in the window
  w: number; // the view's size
  h: number;
  pointerType: string;
}

type Drag = { x0: number; y0: number; v0: Viewport; moved: boolean; pan: boolean };
type Pinch = { d0: number; mid0: [number, number]; v0: Viewport };

export function ViewFrame({
  viewport,
  onViewport,
  fit,
  bounds,
  limit,
  onReset,
  axes,
  cursor,
  onCursor,
  onClick,
  onActivate,
  clickable = false,
  children,
}: Props) {
  const mode = useWorkspaceStore((s) => s.clickMode);
  const setMode = useWorkspaceStore((s) => s.setClickMode);
  const ref = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState<ViewSize>({ w: 0, h: 0 });
  const [box, setBox] = useState<[number, number, number, number] | null>(null);
  const drag = useRef<Drag | null>(null);
  const pinch = useRef<Pinch | null>(null);
  const pointers = useRef(new Map<number, [number, number]>());
  const pending = useRef<Viewport | null>(null);
  const frame = useRef(0);
  const gesture = useRef<{ v0: Viewport; at: [number, number] } | null>(null);
  const [hint, setHint] = useState(false);
  const hintTimer = useRef(0);
  const lastTap = useRef<{ t: number; x: number; y: number } | null>(null);
  const tapReset = useRef(-Infinity); // when a double-tap last reset (a dblclick after it is the same gesture)
  // Latest props for the native listeners and the animation-frame flush.
  const live = useRef({ viewport, limit, onViewport, fit, bounds });
  live.current = { viewport, limit, onViewport, fit, bounds };
  // Every pan and zoom keeps the view's centre on the data.
  const settle = (v: Viewport) => clampToBounds(v, live.current.bounds ?? viewportBounds(live.current.fit));

  // One viewport update per animation frame while dragging or pinching.
  const emit = (v: Viewport) => {
    pending.current = settle(v);
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      if (pending.current) live.current.onViewport(pending.current);
      pending.current = null;
    });
  };
  useEffect(
    () => () => {
      cancelAnimationFrame(frame.current);
      clearTimeout(hintTimer.current);
    },
    [],
  );

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      setDims((d) => (d.w === r.width && d.h === r.height ? d : { w: r.width, h: r.height }));
    };
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    // Cooperative wheel, as on an embedded map: Ctrl/⌘ + wheel (a pinch is
    // ctrl+wheel) zooms about the pointer; a plain wheel zooms only when the
    // page cannot scroll, else it scrolls the page and the hint says how to zoom.
    // A sideways scroll is left to the page.
    const onWheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY) || e.deltaY === 0) return;
      const modifier = e.ctrlKey || e.metaKey;
      if (gesture.current) {
        if (modifier) e.preventDefault(); // Safari's pinch zooms through its GestureEvents
        return;
      }
      if (!modifier && pageCanScroll(el)) {
        setHint(true);
        clearTimeout(hintTimer.current);
        hintTimer.current = window.setTimeout(() => setHint(false), HINT_MS);
        return;
      }
      e.preventDefault();
      setHint(false);
      const b = el.getBoundingClientRect();
      const { viewport: v, limit: lim } = live.current;
      const [X, Y] = pixelToDisplay(v, e.clientX - b.left, e.clientY - b.top, b.width, b.height);
      live.current.onViewport(settle(zoomAbout(v, X, Y, wheelZoomFactor(e.deltaY, e.deltaMode, b.height), lim)));
    };
    // Safari's trackpad pinch: GestureEvents, scale relative to the gesture's start.
    // A touch pinch on iPad sends GestureEvents too, besides its two pointers,
    // which the pointer handlers already zoom by: while a pointer is down the
    // GestureEvents are ignored, so the view zooms once.
    const onGestureStart = (e: Event) => {
      e.preventDefault();
      if (pointers.current.size > 0) {
        gesture.current = null;
        return;
      }
      const g = e as GestureLike;
      const b = el.getBoundingClientRect();
      const v = live.current.viewport;
      const at = pixelToDisplay(v, (g.clientX ?? b.left + b.width / 2) - b.left, (g.clientY ?? b.top + b.height / 2) - b.top, b.width, b.height);
      gesture.current = { v0: v, at };
    };
    const onGestureChange = (e: Event) => {
      e.preventDefault();
      const g = gesture.current;
      const scale = (e as GestureLike).scale;
      if (!g || !scale || pointers.current.size > 0) return;
      emit(zoomAbout(g.v0, g.at[0], g.at[1], 1 / scale, live.current.limit));
    };
    const onGestureEnd = (e: Event) => {
      e.preventDefault();
      gesture.current = null;
    };
    // On a touch screen one finger scrolls the page over a view (index.css,
    // touch-action: pan-y) while two pinch and move the view: their touchmove
    // is kept from the browser, so it starts no scroll and the pointers stay ours.
    const onTouchMove = (e: TouchEvent) => {
      if (e.touches.length > 1 && e.cancelable) e.preventDefault();
    };
    el.addEventListener("touchmove", onTouchMove, { passive: false });
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("gesturestart", onGestureStart);
    el.addEventListener("gesturechange", onGestureChange);
    el.addEventListener("gestureend", onGestureEnd);
    return () => {
      ro.disconnect();
      el.removeEventListener("touchmove", onTouchMove);
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("gesturestart", onGestureStart);
      el.removeEventListener("gesturechange", onGestureChange);
      el.removeEventListener("gestureend", onGestureEnd);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the listeners read the latest props through `live`
  }, []);

  const rect = () => {
    const b = ref.current!.getBoundingClientRect();
    return { left: b.left, top: b.top, w: b.width || 1, h: b.height || 1 };
  };
  const local = (e: { clientX: number; clientY: number }): [number, number] => {
    const r = rect();
    return [e.clientX - r.left, e.clientY - r.top];
  };

  const onPointerDown = (e: React.PointerEvent) => {
    // The left button draws a box when the box zoom is armed; the middle one (or Shift) pans.
    if (e.pointerType === "mouse" && e.button !== 0 && e.button !== 1) return;
    if (e.button === 1) e.preventDefault(); // no autoscroll
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    ref.current!.setPointerCapture(e.pointerId);
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const mid: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      pinch.current = { d0: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, mid0: mid, v0: viewport };
      drag.current = null;
      setBox(null);
    } else {
      drag.current = { x0: p[0], y0: p[1], v0: viewport, moved: false, pan: e.button === 1 || e.shiftKey };
      // A touch has no hover: the tap itself reads the values under it.
      if (e.pointerType !== "mouse") {
        const { w, h } = rect();
        onCursor?.(pixelToDisplay(viewport, p[0], p[1], w, h), { w, h });
      }
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const p = local(e);
    const { w, h } = rect();
    if (pointers.current.has(e.pointerId)) pointers.current.set(e.pointerId, p);
    if (pinch.current && pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]) || 1;
      const mid: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      const { v0, d0, mid0 } = pinch.current;
      const [X, Y] = pixelToDisplay(v0, mid0[0], mid0[1], w, h);
      // pinch: zoom factor d₀/d (the fingers' distance at the start over now; < 1 zooms in)
      // about the display point under the first midpoint, then a pan by the midpoint's travel
      const zoomed = zoomAbout(v0, X, Y, d0 / d, limit);
      emit(panBy(zoomed, mid[0] - mid0[0], mid[1] - mid0[1], w, h));
      return;
    }
    const pt = pixelToDisplay(viewport, p[0], p[1], w, h);
    onCursor?.(pt, { w, h });
    const dr = drag.current;
    if (!dr) return;
    dr.moved ||= Math.hypot(p[0] - dr.x0, p[1] - dr.y0) > CLICK_PX;
    if (!dr.moved) return;
    if (dr.pan) emit(panBy(dr.v0, p[0] - dr.x0, p[1] - dr.y0, w, h));
    else if (mode === "box") setBox([dr.x0, dr.y0, p[0], p[1]]);
  };

  const onPointerUp = (e: React.PointerEvent) => {
    pointers.current.delete(e.pointerId);
    if (pinch.current) {
      if (pointers.current.size < 2) pinch.current = null;
      drag.current = null;
      return;
    }
    const dr = drag.current;
    drag.current = null;
    if (!dr) return;
    const p = local(e);
    const { w, h } = rect();
    const pt = pixelToDisplay(viewport, p[0], p[1], w, h);
    if (dr.pan) {
      // panned (or a click with the pan button): nothing more
    } else if (mode === "box") {
      // One box zooms, then the tool is put away; a click without a drag
      // leaves it armed.
      if (dr.moved && box) {
        const a = pixelToDisplay(dr.v0, dr.x0, dr.y0, w, h);
        onViewport(settle(boxViewport(a, pt, limit, w, h)));
        setMode("none");
      }
    }
    setBox(null);
    // A second tap close to the first, in time and place: back to the full view.
    let doubleTap = false;
    if (e.pointerType === "touch" && !dr.moved) {
      const now = performance.now();
      const prev = lastTap.current;
      if (prev && now - prev.t < DOUBLE_TAP_MS && Math.hypot(p[0] - prev.x, p[1] - prev.y) < DOUBLE_TAP_PX) {
        lastTap.current = null;
        tapReset.current = now;
        doubleTap = true;
        reset();
      } else {
        lastTap.current = { t: now, x: p[0], y: p[1] };
      }
    }
    if (onClick && !doubleTap && (e.pointerType !== "mouse" || e.button === 0) && isViewClick(dr, mode)) {
      onClick({ px: p, client: [e.clientX, e.clientY], w, h, pointerType: e.pointerType });
    }
  };

  const reset = () => (onReset ? onReset() : onViewport(fit));
  // Double-click: back to the full view, the box zoom armed or not (the NeXus Viewer's meaning);
  // not again for the dblclick a browser may send after a double-tap.
  const onDoubleClick = () => {
    if (performance.now() - tapReset.current < 600) return;
    reset();
  };

  const zoomCentre = (k: number) => onViewport(settle(zoomAbout(viewport, viewport.cx, viewport.cy, k, limit)));

  // Keys on the focused view: + / − zoom about the centre, the arrows pan a tenth
  // of it, 0 resets, Esc puts an armed box zoom away.
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return; // the browser's own shortcuts (Ctrl + is the page zoom)
    if (e.key === "Escape" && mode === "box") {
      setMode("none");
      setBox(null);
      drag.current = null;
      e.preventDefault();
      e.stopPropagation(); // not also the single layout's Esc
      return;
    }
    const { w, h } = rect();
    const step = Math.min(w, h) / 10;
    const pan: Record<string, [number, number]> = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (e.key === "+" || e.key === "=") zoomCentre(0.5);
    else if (e.key === "-" || e.key === "_") zoomCentre(2);
    else if (e.key === "0") reset();
    else if (e.key === "Enter" && onActivate && e.target === e.currentTarget) onActivate({ rect: ref.current!.getBoundingClientRect(), el: ref.current! });
    else if (pan[e.key]) onViewport(settle(panBy(viewport, pan[e.key][0], pan[e.key][1], w, h)));
    else return;
    e.preventDefault();
  };

  const onPointerCancel = (e: React.PointerEvent) => {
    pointers.current.delete(e.pointerId);
    drag.current = null;
    pinch.current = null;
    setBox(null);
  };

  return (
    <div
      ref={ref}
      className={`vf${mode === "box" ? " vf--box" : clickable ? " vf--hit" : ""}`}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onPointerLeave={(e) => {
        // a lifted finger leaves too: the reading it tapped stays up
        if (e.pointerType === "touch") return;
        if (!drag.current && !pinch.current) onCursor?.(null);
      }}
      onDoubleClick={onDoubleClick}
    >
      {dims.w > 0 && (
        <ViewSizeContext.Provider value={dims}>
          {children}
          <Overlay viewport={viewport} w={dims.w} h={dims.h} axes={axes} cursor={cursor} box={box} />
        </ViewSizeContext.Provider>
      )}
      <span className="vf-fov">{viewSizeText(viewport.half, axes.fovUnit, axes.fovUnitY)}</span>
      {Math.min(dims.w, dims.h) >= 160 && (
        <div className="vf-zoom" onPointerDown={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}>
          <button type="button" className="vf-zoom-in" title="Zoom in (+)" aria-label="Zoom in" onClick={() => zoomCentre(0.5)}>
            +
          </button>
          <button type="button" className="vf-zoom-out" title="Zoom out (−)" aria-label="Zoom out" onClick={() => zoomCentre(2)}>
            −
          </button>
        </div>
      )}
      {hint && (
        <div className="vf-hint" role="status">
          <ZoomHint />
        </div>
      )}
    </div>
  );
}

/** A view under this many px on its shorter side is small: fewer ticks, and no axis names from the frame. */
export const SMALL_VIEW = 220;

// The overlay's labels sit on small dark plates, like the field-of-view chip,
// so they read the same over a light colormap (RdBu_r's white) as over a dark
// one; an outline round the glyphs instead turned "−20" into "=20" on white.
const LABEL_CH = 6.1; // px per character of the overlay's 10 px monospace (0.6 em)
const LABEL_H = 14;

/** A tick or axis label on its plate, centred vertically on y. */
function Label({ x, y, text, anchor = "start", className }: { x: number; y: number; text: string; anchor?: "start" | "middle" | "end"; className?: string }) {
  const w = text.length * LABEL_CH + 6;
  const x0 = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w + 3 : x - 3;
  return (
    <g className={className}>
      <rect className="vf-label-bg" x={x0} y={y - LABEL_H / 2} width={w} height={LABEL_H} rx={3} />
      <text x={x} y={y} textAnchor={anchor} dominantBaseline="central">
        {text}
      </text>
    </g>
  );
}

/** A tick mark: white over a thin dark line, so it shows on white and on black. */
function Tick({ x1, y1, x2, y2 }: { x1: number; y1: number; x2: number; y2: number }) {
  return (
    <>
      <line className="vf-tick-under" x1={x1} y1={y1} x2={x2} y2={y2} />
      <line className="vf-tick" x1={x1} y1={y1} x2={x2} y2={y2} />
    </>
  );
}

/** A tick value, with a true minus sign. */
const tickText = (t: number, step: number) => (Math.abs(t) < step * 1e-6 ? "0" : String(Number(t.toPrecision(4))).replace(/^-/, "−"));

function Overlay({
  viewport: v,
  w,
  h,
  axes,
  cursor,
  box,
}: {
  viewport: Viewport;
  w: number;
  h: number;
  axes: AxisSpec;
  cursor: [number, number] | null;
  box: [number, number, number, number] | null;
}) {
  const small = Math.min(w, h) < SMALL_VIEW;
  const geom = { sx: axes.sx, sy: axes.sy, angle: axes.angle ?? 90 };
  const ticks: ReactNode[] = [];
  for (const axis of ["x", "y"] as const) {
    const len = axis === "x" ? w : h;
    // each tick where the line of its coordinate meets the edge (viewport.ts axisTicks)
    for (const { value: t, step, px } of axisTicks(axis, v, w, h, geom, Math.max(3, Math.round(len / (small ? 70 : 90))))) {
      const label = tickText(t, step);
      if (axis === "x") {
        const X = px;
        if (X < 14 || X > w - 14) continue;
        ticks.push(
          <g key={`x${t}`}>
            <Tick x1={X} y1={h} x2={X} y2={h - 5} />
            <Label x={X} y={h - 13} text={label} anchor="middle" />
          </g>,
        );
      } else {
        const Y = px;
        // clear of the x labels' row along the bottom and the axis name at the top
        if (Y < (small ? 12 : 26) || Y > h - 28) continue;
        ticks.push(
          <g key={`y${t}`}>
            <Tick x1={0} y1={Y} x2={5} y2={Y} />
            <Label x={9} y={Y} text={label} />
          </g>,
        );
      }
    }
  }
  let cross: ReactNode = null;
  if (cursor) {
    const [X, Y] = displayToPixel(v, cursor[0], cursor[1], w, h);
    if (X >= 0 && X <= w && Y >= 0 && Y <= h) {
      cross = (
        <g className="vf-cross">
          <line x1={X} x2={X} y1={0} y2={h} />
          <line x1={0} x2={w} y1={Y} y2={Y} />
        </g>
      );
    }
  }
  return (
    <svg className="vf-overlay" viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <g className="vf-ticks">{ticks}</g>
      {!small && (
        <>
          <Label className="vf-axis" x={w - 6} y={h - 30} text={`${axes.xLabel} (${axes.unit})`} anchor="end" />
          <Label className="vf-axis" x={9} y={11} text={axes.yLabel} />
        </>
      )}
      {cross}
      {box && (
        <rect
          className="vf-box"
          x={Math.min(box[0], box[2])}
          y={Math.min(box[1], box[3])}
          width={Math.abs(box[2] - box[0])}
          height={Math.abs(box[3] - box[1])}
        />
      )}
    </svg>
  );
}
