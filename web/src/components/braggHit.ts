// Clicking a Bragg peak in a slice: which recorded peaks cut the slice's plane
// and which of them a click at a pixel hits.  Pure, and it reads only a
// plane's axes, its cut and a view's viewport, so any r.l.u. slice view can
// use it (the Bragg page's three tiles now; Reciprocal cleanup's later).
//
//   on the plane — a peak whose punch hole cuts it: its centre within its own
//                  punch radius of the cut along the fixed axis, and never
//                  less than half a voxel;
//   hit          — the pointer inside the peak's punch ellipse on the plane,
//                  or within HIT_FLOOR_PX of its centre (a finger: 22 px);
//   overlap      — the nearest centre wins; peaks whose centres lie within
//                  AMBIGUOUS_PX of it are listed with it, for the user to pick.

import type { BraggPeakWidth } from "../api/types";
import { fittedEllipse, type Ellipse, type TileAxes } from "./braggView";
import { displayToPixel, pixelToDisplay, type Viewport } from "./viewport";

/** A peak smaller than this on screen is still hit this far (px) from its centre. */
export const HIT_FLOOR_PX = 10;
/** The same for a finger. */
export const HIT_FLOOR_TOUCH_PX = 22;
/** Centres this close (px) cannot be told apart by a click: the card lists them. */
export const AMBIGUOUS_PX = 6;

export const hitFloor = (pointerType: string): number => (pointerType === "touch" ? HIT_FLOOR_TOUCH_PX : HIT_FLOOR_PX);

/** A recorded peak on a slice's plane. */
export interface PlanePeak {
  at: number; // its place in the list given to peaksOnPlane
  x: number; // its centre on the plane's axes (r.l.u.)
  y: number;
  ellipse: Ellipse; // its punch ellipse on the plane
}

/**
 * The peaks whose punch hole cuts the plane at `cut` along the axis the plane
 * holds fixed; `voxel` is a voxel's size along that axis (r.l.u.).
 */
export function peaksOnPlane(peaks: readonly BraggPeakWidth[], t: TileAxes, cut: number, voxel: number): PlanePeak[] {
  const fixed = 3 - t.xa - t.ya;
  const out: PlanePeak[] = [];
  peaks.forEach((p, at) => {
    const c = p.center_hkl;
    const reach = Math.max(Math.abs(p.width_hkl[fixed]) || 0, voxel / 2);
    if (!(Math.abs(c[fixed] - cut) <= reach)) return;
    out.push({ at, x: c[t.xa], y: c[t.ya], ellipse: fittedEllipse(p, t.xa, t.ya) });
  });
  return out;
}

/**
 * Whether the offset (dx, dy) from an ellipse's centre, in r.l.u. with y up,
 * is inside it.  The ellipse's angle is the drawing's (SVG space, y down).
 */
export function inEllipse(e: Ellipse, dx: number, dy: number): boolean {
  if (!(e.rx > 0 && e.ry > 0)) return false;
  const a = ((e.angle ?? 0) * Math.PI) / 180;
  const X = dx, Y = -dy; // to SVG space
  // along the ellipse's own axes: u = X cos a + Y sin a, v = −X sin a + Y cos a
  const u = X * Math.cos(a) + Y * Math.sin(a);
  const v = -X * Math.sin(a) + Y * Math.cos(a);
  return (u / e.rx) ** 2 + (v / e.ry) ** 2 <= 1;
}

/**
 * The peaks a click at view pixel `at` hits, as their `at`s: none; the
 * nearest one hit; or, when other centres lie within AMBIGUOUS_PX of that
 * one's, it and then those, nearest to the click first.
 */
export function hitTest(peaks: readonly PlanePeak[], at: readonly [number, number], v: Viewport, w: number, h: number, floor: number = HIT_FLOOR_PX): number[] {
  const [X, Y] = pixelToDisplay(v, at[0], at[1], w, h);
  const seen = peaks.map((p) => {
    const [cx, cy] = displayToPixel(v, p.x, p.y, w, h);
    return { p, cx, cy, d: Math.hypot(cx - at[0], cy - at[1]) };
  });
  let best: (typeof seen)[number] | null = null;
  for (const s of seen) {
    if (!(s.d <= floor || inEllipse(s.p.ellipse, X - s.p.x, Y - s.p.y))) continue;
    if (!best || s.d < best.d) best = s;
  }
  if (!best) return [];
  const win = best;
  // The peak that was hit comes first (the hover ring outlines its area); a
  // listed neighbour may have its centre nearer the click without being hit.
  return [win, ...seen.filter((s) => s !== win && Math.hypot(s.cx - win.cx, s.cy - win.cy) <= AMBIGUOUS_PX).sort((a, b) => a.d - b.d)].map((s) => s.p.at);
}

/** The `at` of the peak nearest the centre of the view among those in view, or −1 (Enter on a focused view). */
export function nearestInView(peaks: readonly PlanePeak[], v: Viewport, w: number, h: number): number {
  let best = -1;
  let dBest = Infinity;
  for (const p of peaks) {
    const [x, y] = displayToPixel(v, p.x, p.y, w, h);
    if (x < 0 || x > w || y < 0 || y > h) continue;
    const d = Math.hypot(x - w / 2, y - h / 2);
    if (d < dBest) {
      dBest = d;
      best = p.at;
    }
  }
  return best;
}

// ---------------------------------------------------------------------------
// The card a hit opens (BraggPeakCard.tsx)
// ---------------------------------------------------------------------------

/** An open card: the peaks hit, the click's place in the window, and the view it was opened on. */
export interface SliceCard {
  ats: number[];
  at: [number, number];
  view: string; // a key of the slices' view (the peak they centre on, their pan and zoom)
}
export type CardAction =
  | { type: "open"; ats: readonly number[]; at: readonly [number, number]; view: string } // a click: no peak hit closes
  | { type: "view"; view: string } // the slices now show this view
  | { type: "close" };

/**
 * The card belongs to the view it was opened on.  Once the view is another
 * (a zoom, a pan, another selected peak) the card is gone, and coming back to
 * the first view (Reset zoom, 0, a double-tap) does not bring it back.
 */
export function cardReducer(card: SliceCard | null, action: CardAction): SliceCard | null {
  switch (action.type) {
    case "open":
      return action.ats.length ? { ats: [...action.ats], at: [action.at[0], action.at[1]], view: action.view } : null;
    case "view":
      return card && card.view === action.view ? card : null;
    case "close":
      return null;
  }
}

const GAP = 14; // px from the click to the card
const EDGE = 8; // px kept from the window's edges
const MIN_CARD = 200; // px: a card shorter than this is not worth scrolling in

/**
 * Where the card goes, clear of the click wherever the window allows: beside
 * it (right, else left) when a side has room for the card's width; else below
 * or above it; else in the taller strip above or below, made shorter to fit
 * (`maxHeight`: it scrolls inside).  Only when no such strip is MIN_CARD
 * tall does it lie over the click, pulled inside the window.
 */
export function cardPlace(at: readonly [number, number], size: readonly [number, number], win: readonly [number, number]): { left: number; top: number; maxHeight?: number } {
  const [x, y] = at, [w, h] = size, [vw, vh] = win;
  const clampX = (v: number) => Math.max(EDGE, Math.min(v, vw - w - EDGE));
  const clampY = (v: number) => Math.max(EDGE, Math.min(v, vh - h - EDGE));
  const right = x + GAP + w <= vw - EDGE, left = x - GAP - w >= EDGE;
  const below = y + GAP + h <= vh - EDGE, above = y - GAP - h >= EDGE;
  if (right || left) return { left: right ? x + GAP : x - GAP - w, top: below ? y + GAP : above ? y - GAP - h : clampY(y + GAP) };
  if (below || above) return { left: clampX(x + GAP), top: below ? y + GAP : y - GAP - h };
  const roomBelow = vh - EDGE - (y + GAP), roomAbove = y - GAP - EDGE;
  if (Math.max(roomBelow, roomAbove) >= MIN_CARD) {
    return roomAbove > roomBelow
      ? { left: clampX(x + GAP), top: EDGE, maxHeight: roomAbove }
      : { left: clampX(x + GAP), top: y + GAP, maxHeight: roomBelow };
  }
  return { left: clampX(x + GAP), top: clampY(y + GAP) };
}
