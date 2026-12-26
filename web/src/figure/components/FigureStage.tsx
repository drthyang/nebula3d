// The figure on the page, after MOTIF's: a line of tools, the SVG itself in a
// frame with rulers along it, and the ways to handle it listed underneath.
// Handling it changes the region shown: drag moves it, Ctrl/⌘ + scroll or a
// pinch zooms, Box zooms to a dragged rectangle, a double-click fits.

import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

import { fmtLevel } from "../../components/colorScale";
import { Kbd } from "../../components/Kbd";
import { IS_MAC, useTouchOnly } from "../../components/usePlatform";
import { displayToSlice, sampleIndex, wheelZoomFactor } from "../../components/viewport";
import { useFigureStore } from "../../state/figureStore";
import { AXIS_NAME, boxRegion, panRegion, PLANES, zoomFactor, zoomRegion, type Point, type Region } from "../geometry";
import { insidePanel, toDisplayPoint } from "../layout";
import { sizeLabel, type RulerUnit } from "../ruler";
import { PT_PER, PT_PER_PX } from "../style";
import { cutIndex, cutText, type FigureModel } from "../useFigure";
import { Rulers } from "./Rulers";

type Hand =
  | { kind: "move"; from: Point; region: Region }
  | { kind: "box"; from: Point }
  | { kind: "pinch"; d: number; mid: Point; region: Region };

const minus = (s: string) => s.replace(/^-/, "−");

/** A drag smaller than this on screen (px) is a click. */
const CLICK = 4;

const CONTROLS: Record<"mouse" | "touch", { key: string; does: string; more: string }[]> = {
  mouse: [
    { key: "Drag", does: "move", more: "Drag the slice; so do the arrow keys." },
    { key: IS_MAC ? "⌘ scroll" : "Ctrl scroll", does: "zoom", more: "Zooms at the pointer; so do a pinch and the + and − keys. Box, then a drag, zooms to a rectangle." },
    { key: "Double-click", does: "fit", more: "Fits the whole slice again; so does the 0 key." },
    { key: "[ ]", does: "cut", more: "The plane before and the plane after." },
  ],
  touch: [
    { key: "1 finger", does: "move", more: "Drag the slice." },
    { key: "Pinch", does: "zoom", more: "Zooms about the middle of your fingers; two fingers move it too. Box, then a drag, zooms to a rectangle." },
    { key: "Double-tap", does: "fit", more: "Fits the whole slice again." },
  ],
};

/** The zoom as a percentage that can be typed, as MOTIF's: Enter or leaving applies it, Escape puts it back. */
function ZoomField({ factor, onSet }: { factor: number; onSet: (factor: number) => void }) {
  const shown = `${Math.round(factor * 100)}%`;
  const [text, setText] = useState<string | null>(null);
  const apply = () => {
    const v = text === null ? NaN : Number(text.replace("%", "").trim());
    if (Number.isFinite(v) && v > 0) onSet(v / 100);
    setText(null);
  };
  return (
    <input
      type="text"
      className="fig-zoom-value"
      inputMode="decimal"
      aria-label="Zoom percent"
      title="Magnification relative to the fitted figure: type a percentage and press Enter"
      value={text ?? shown}
      onFocus={(e) => {
        setText(shown);
        e.currentTarget.select();
      }}
      onChange={(e) => setText(e.target.value)}
      onBlur={apply}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Enter") e.currentTarget.blur();
        else if (e.key === "Escape") setText(null);
      }}
    />
  );
}

export function FigureStage({ fig, onFrame }: { fig: FigureModel; onFrame: (size: { w: number; h: number }) => void }) {
  const { style, help, setHelp, setCut, setPlane, swap, setSwap } = useFigureStore();
  const { layout, region, fit, geom, slice, kind, plane } = fig;
  const touch = useTouchOnly();
  const wrap = useRef<HTMLDivElement>(null);
  const figure = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ w: 0, h: 0 });
  const [boxMode, setBoxMode] = useState(false);
  const [box, setBox] = useState<{ from: Point; to: Point } | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const [rulerUnit, setRulerUnit] = useState<RulerUnit | null>(null);
  const hand = useRef<Hand | null>(null);
  const pointers = useRef(new Map<number, Point>());
  const lastTap = useRef<{ t: number; at: Point } | null>(null);

  // The frame's size sets how large the figure is shown, and the canvas itself when it takes the frame.
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const measure = () => {
      const w = el.clientWidth, h = el.clientHeight;
      setRoom((r) => (r.w === w && r.h === h ? r : { w, h }));
      onFrame({ w, h });
    };
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    return () => ro.disconnect();
  }, [onFrame]);

  const shown = layout && room.w > 0 ? Math.min(room.w / layout.width, room.h / layout.height) : 0; // CSS px per pt
  const drawn = layout
    ? { left: (room.w - layout.width * shown) / 2, top: (room.h - layout.height * shown) / 2, width: layout.width * shown, height: layout.height * shown }
    : { left: 0, top: 0, width: 0, height: 0 };

  // Screen → figure (pt) → display units → the slice's own.
  const toPt = (clientX: number, clientY: number): Point => {
    const b = figure.current!.getBoundingClientRect();
    return [((clientX - b.left) / b.width) * layout!.width, ((clientY - b.top) / b.height) * layout!.height];
  };
  const toNative = (pt: Point): Point => {
    const [X, Y] = toDisplayPoint(layout!, pt[0], pt[1]);
    return displayToSlice(X, Y, geom);
  };

  // At most one change of region per animation frame.
  const next = useRef<Region | null>(null);
  const frameId = useRef(0);
  const apply = useRef(fig.setRegion);
  apply.current = fig.setRegion;
  const emit = (r: Region) => {
    next.current = r;
    if (frameId.current) return;
    frameId.current = requestAnimationFrame(() => {
      frameId.current = 0;
      if (next.current) apply.current(next.current);
      next.current = null;
    });
  };
  useEffect(() => () => cancelAnimationFrame(frameId.current), []);

  const now = (): Region | null => next.current ?? region;
  const zoomAt = (pt: Point, k: number) => {
    const r = now();
    if (!layout || !r) return;
    const [x, y] = toNative(pt);
    emit(zoomRegion(r, x, y, k));
  };
  const zoomMiddle = (k: number) => {
    const r = now();
    if (r) emit(zoomRegion(r, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, k));
  };
  const reset = () => {
    next.current = null; // a move still to be drawn (a double-click's first) must not follow it
    fig.setRegion(null);
  };
  const pan = (dx: number, dy: number, from: Region) => {
    if (layout) emit(panRegion(from, dx / layout.scale, -dy / layout.scale, geom));
  };

  // The wheel needs a listener that may prevent the page's own zoom and scroll.
  const wheel = useRef<(e: WheelEvent) => void>(() => undefined);
  wheel.current = (e) => {
    if (!e.ctrlKey && !e.metaKey) return; // a plain wheel scrolls the page
    e.preventDefault();
    if (layout) zoomAt(toPt(e.clientX, e.clientY), wheelZoomFactor(e.deltaY, e.deltaMode, drawn.height));
  };
  const hasFigure = Boolean(layout);
  useEffect(() => {
    const el = figure.current;
    if (!el) return;
    const on = (e: WheelEvent) => wheel.current(e);
    el.addEventListener("wheel", on, { passive: false });
    return () => el.removeEventListener("wheel", on);
  }, [hasFigure]);

  const mid = (): { d: number; mid: Point } => {
    const [a, b] = [...pointers.current.values()];
    return { d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
  };
  const read = (pt: Point) => {
    if (!layout || !slice || !insidePanel(layout, pt[0], pt[1])) return setReading(null);
    const [X, Y] = toDisplayPoint(layout, pt[0], pt[1]);
    const [x, y] = displayToSlice(X, Y, geom);
    const ij = sampleIndex(slice.header, X, Y, geom);
    const v = ij ? slice.data[ij[1] * slice.header.nx + ij[0]] : NaN;
    const names = AXIS_NAME[kind];
    setReading(`${names[plane.h]} ${minus(x.toFixed(3))} · ${names[plane.v]} ${minus(y.toFixed(3))} · ${Number.isFinite(v) ? minus(fmtLevel(v)) : ij ? "no data" : "off the slice"}`);
  };
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (!layout || !region || (e.pointerType === "mouse" && e.button > 1)) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, [e.clientX, e.clientY]);
    const pt = toPt(e.clientX, e.clientY);
    read(pt); // a tap reads the slice, as a hover does
    if (pointers.current.size === 2) {
      setBox(null);
      hand.current = { kind: "pinch", ...mid(), region };
    } else if (boxMode) {
      hand.current = { kind: "box", from: pt };
      setBox({ from: pt, to: pt });
    } else {
      hand.current = { kind: "move", from: pt, region };
    }
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!layout) return;
    const pt = toPt(e.clientX, e.clientY);
    read(pt);
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.set(e.pointerId, [e.clientX, e.clientY]);
    const h = hand.current;
    if (!h) return;
    if (h.kind === "box") setBox({ from: h.from, to: pt });
    else if (h.kind === "move") pan(pt[0] - h.from[0], pt[1] - h.from[1], h.region);
    else if (pointers.current.size === 2) {
      const m = mid();
      const a = toPt(h.mid[0], h.mid[1]), b = toPt(m.mid[0], m.mid[1]);
      const moved = panRegion(h.region, (b[0] - a[0]) / layout.scale, -(b[1] - a[1]) / layout.scale, geom);
      const [x, y] = toNative(b);
      emit(zoomRegion(moved, x, y, h.d / m.d));
    }
  };
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    const h = hand.current;
    pointers.current.delete(e.pointerId);
    if (pointers.current.size > 0) {
      hand.current = null; // the finger left over does not start to move it
      return;
    }
    hand.current = null;
    if (!layout) return;
    const pt = toPt(e.clientX, e.clientY);
    if (h?.kind === "box") {
      setBox(null);
      setBoxMode(false);
      if (Math.min(Math.abs(pt[0] - h.from[0]), Math.abs(pt[1] - h.from[1])) * shown > CLICK) {
        fig.setRegion(boxRegion(toDisplayPoint(layout, ...h.from), toDisplayPoint(layout, ...pt), geom, style.frame));
      }
      return;
    }
    // A double-tap fits; browsers do not reliably send dblclick for one.
    if (e.pointerType === "touch" && h?.kind === "move" && Math.hypot(pt[0] - h.from[0], pt[1] - h.from[1]) * shown < CLICK * 2) {
      const t = performance.now();
      const last = lastTap.current;
      lastTap.current = { t, at: pt };
      if (last && t - last.t < 320 && Math.hypot(pt[0] - last.at[0], pt[1] - last.at[1]) * shown < 30) reset();
    }
  };
  const onPointerCancel = (e: PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    hand.current = null;
    setBox(null);
  };
  const step = (d: 1 | -1) => {
    if (fig.axis) setCut(fig.cutKey, fig.axis.min + Math.max(0, Math.min(fig.axis.n - 1, cutIndex(fig.axis, fig.value) + d)) * fig.axis.step);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const r = now();
    const by = layout ? Math.min(layout.width, layout.height) / 12 : 0;
    if (e.key === "+" || e.key === "=") zoomMiddle(1 / 1.25);
    else if (e.key === "-" || e.key === "_") zoomMiddle(1.25);
    else if (e.key === "0") reset();
    else if (e.key === "ArrowLeft" && r) pan(by, 0, r);
    else if (e.key === "ArrowRight" && r) pan(-by, 0, r);
    else if (e.key === "ArrowUp" && r) pan(0, by, r);
    else if (e.key === "ArrowDown" && r) pan(0, -by, r);
    else if (e.key === "[") step(-1);
    else if (e.key === "]") step(1);
    else if (e.key === "Escape" && (boxMode || box)) {
      setBoxMode(false);
      setBox(null);
      hand.current = null;
    } else return;
    e.preventDefault();
  };

  const paper = style.canvas === "paper";
  const unit: RulerUnit = paper ? rulerUnit ?? style.unit : "px";
  const per = unit === "px" ? PT_PER_PX : PT_PER[unit];
  const size = layout ? { width: layout.width / per, height: layout.height / per } : { width: 1, height: 1 };
  const factor = region && fit ? zoomFactor(region, fit) : 1;
  const names = AXIS_NAME[kind];
  const viewLine = region
    ? `${plane.label} · ${names[plane.cut]} = ${cutText(fig.value)} ${fig.units[plane.cut]} · ${names[plane.h]} ${cutText(region.x0)} to ${cutText(region.x1)} · ${names[plane.v]} ${cutText(region.y0)} to ${cutText(region.y1)}`
    : "";

  return (
    <>
      <div className="fig-toolbar">
        <div className="fig-tools" role="group" aria-label="Look along an axis: the plane across it">
          <span className="fig-tool-label">along</span>
          {PLANES[kind].map((p) => (
            <button key={p.id} type="button" className={p.cut === plane.cut ? "on" : ""} aria-pressed={p.cut === plane.cut} title={`The ${p.label} plane, cut along ${names[p.cut]}`} onClick={() => setPlane(kind, p.id)}>
              {names[p.cut]}
            </button>
          ))}
        </div>
        <div className="fig-tools" role="group" aria-label="The view">
          <button type="button" className={swap ? "on" : ""} aria-pressed={swap} title="Exchange the horizontal and the vertical axis" onClick={() => setSwap(!swap)}>Swap axes</button>
        </div>
        <div className="fig-zoom-bar" role="group" aria-label="Zoom">
          <button type="button" title="Zoom out (−)" aria-label="Zoom out" onClick={() => zoomMiddle(1.25)}>−</button>
          <ZoomField factor={factor} onSet={(f) => zoomMiddle(factor / f)} />
          <button type="button" title="Zoom in (+)" aria-label="Zoom in" onClick={() => zoomMiddle(1 / 1.25)}>+</button>
          <button type="button" className={boxMode ? "on" : ""} aria-pressed={boxMode} title="Then drag a rectangle on the figure to zoom to it (Esc cancels)" onClick={() => setBoxMode((b) => !b)}>Box</button>
          <button type="button" title="Back to the fitted slice (0, or double-click)" onClick={reset}>Fit</button>
        </div>
        <button type="button" className={`fig-help${help ? " on" : ""}`} aria-pressed={help} aria-label="Controls under the figure" title={help ? "Hide the controls under the figure" : "Show the controls under the figure"} onClick={() => setHelp(!help)}>
          ?
        </button>
      </div>
      <div className={`fig-wrap${style.rulers ? " fig-wrap--ruled" : ""}`} ref={wrap}>
        {layout && style.rulers && (
          <Rulers box={drawn} width={size.width} height={size.height} unit={unit} {...(paper ? { onUnit: () => setRulerUnit(unit === "cm" ? "in" : "cm") } : {})} />
        )}
        {layout && (
          <div
            ref={figure}
            className={`fig-figure${style.transparent ? "" : " fig-figure--white"}${boxMode ? " fig-figure--boxing" : ""}`}
            style={{ left: drawn.left, top: drawn.top, width: drawn.width, height: drawn.height }}
            tabIndex={0}
            role="application"
            aria-label="The figure. Drag to move the slice; Control or Command and the wheel to zoom; 0 fits it."
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerCancel}
            onPointerLeave={(e) => e.pointerType === "mouse" && setReading(null)}
            onDoubleClick={reset}
            onKeyDown={onKeyDown}
          >
            {fig.svg && <div className="fig-svg" dangerouslySetInnerHTML={{ __html: fig.svg }} />}
            {box && (
              <div
                className="fig-zoom-box"
                style={{
                  left: Math.min(box.from[0], box.to[0]) * shown,
                  top: Math.min(box.from[1], box.to[1]) * shown,
                  width: Math.abs(box.to[0] - box.from[0]) * shown,
                  height: Math.abs(box.to[1] - box.from[1]) * shown,
                }}
              />
            )}
            {fig.fetching && <span className="spin fig-spin" />}
          </div>
        )}
      </div>
      <div className="fig-foot">
        <p className="fig-view-line">
          <span>{viewLine}</span>
          <button type="button" className="fig-plain" title="Copy this line" aria-label="Copy this line" onClick={() => void navigator.clipboard?.writeText(viewLine)}>⧉</button>
          {layout && <span className="fig-size">· figure {sizeLabel(size.width, size.height, unit)}</span>}
        </p>
        <p className="fig-reading" aria-live="off">{reading ?? `${touch ? "Tap" : "Hover over"} the slice to read it.`}</p>
        {help && (
          <ul className="fig-controls" aria-label="How to handle the figure">
            {CONTROLS[touch ? "touch" : "mouse"].map((c) => (
              <li key={c.key} title={c.more}>
                <Kbd>{c.key}</Kbd> {c.does}
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
