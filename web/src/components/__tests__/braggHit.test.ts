// Clicking a Bragg peak in a slice (components/braggHit.ts): which recorded
// peaks cut a slice's plane, which of them a click at a pixel hits, and when a
// pointer's press and release count as a click (components/viewClick.ts).

import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { AMBIGUOUS_PX, cardPlace, cardReducer, HIT_FLOOR_PX, HIT_FLOOR_TOUCH_PX, hitFloor, hitTest, inEllipse, nearestInView, peaksOnPlane, type PlanePeak } from "../braggHit";
import { CLICK_PX, isViewClick } from "../viewClick";
import { displayToPixel, type Viewport } from "../viewport";

const peak = (index: number, hkl: [number, number, number], r = 0.1): BraggPeakWidth => ({
  index,
  source_node_hkl: hkl,
  center_hkl: hkl,
  q_abs: 1,
  intensity: 1,
  local_background: 0,
  width_hkl: [r, r, r],
  width_q: [r, r, r],
  principal_directions_hkl: [],
  fit_kind: "own",
});

// A 400 px square view of ±2 r.l.u. about (2, 2): 100 px per r.l.u.
const V: Viewport = { cx: 2, cy: 2, half: 2 };
const W = 400;
const px = (x: number, y: number) => displayToPixel(V, x, y, W, W);
const HK = { xa: 0, ya: 1 } as const; // the a*·b* tile: L is fixed

describe("the peaks on a slice's plane", () => {
  const peaks = [peak(0, [2, 2, 2]), peak(1, [1, 1, 2.08]), peak(2, [3, 3, 2.2]), peak(3, [0, 2, 0]), peak(4, [3, 1, 2.03], 0.01)];

  it("are those whose punch hole cuts it: the centre within its own punch radius of the cut", () => {
    const on = peaksOnPlane(peaks, HK, 2, 0.04);
    expect(on.map((p) => p.at)).toEqual([0, 1]); // 0.08 < 0.1 is on; 0.2 and 2 are off
    expect(on[1]).toMatchObject({ x: 1, y: 1 });
  });

  it("never asks for less than half a voxel", () => {
    // punch radius 0.01 along L, the centre 0.03 off the cut: on the plane of a 0.08 voxel, off that of a 0.04 one
    expect(peaksOnPlane(peaks, HK, 2, 0.08).map((p) => p.at)).toContain(4);
    expect(peaksOnPlane(peaks, HK, 2, 0.04).map((p) => p.at)).not.toContain(4);
  });

  it("reads the other planes' axes", () => {
    const on = peaksOnPlane(peaks, { xa: 0, ya: 2 }, 2, 0.04); // a*·c*: K is fixed
    expect(on.map((p) => p.at)).toEqual([0, 3]);
    expect(on[1]).toMatchObject({ x: 0, y: 0 });
  });
});

describe("a point in a punch ellipse", () => {
  it("is inside along the long axis and outside along the short one", () => {
    const e = { rx: 0.3, ry: 0.1 };
    expect(inEllipse(e, 0.25, 0)).toBe(true);
    expect(inEllipse(e, 0, 0.25)).toBe(false);
    expect(inEllipse(e, 0, 0.09)).toBe(true);
  });

  it("follows a tilted ellipse (the angle is the drawing's: y down)", () => {
    // rx along 45° in SVG space is down-right on screen: (+x, −y) in r.l.u.
    const e = { rx: 0.3, ry: 0.05, angle: 45 };
    expect(inEllipse(e, 0.18, -0.18)).toBe(true);
    expect(inEllipse(e, 0.18, 0.18)).toBe(false);
  });
});

describe("a click on a slice", () => {
  const on = (list: [number, number, number][]): PlanePeak[] => list.map(([x, y, r], at) => ({ at, x, y, ellipse: { rx: r, ry: r } }));

  it("hits a peak inside its punch ellipse, and misses outside it", () => {
    const peaks = on([[2, 2, 0.3]]); // a 30 px circle
    const [cx, cy] = px(2, 2);
    expect(hitTest(peaks, [cx + 25, cy], V, W, W)).toEqual([0]);
    expect(hitTest(peaks, [cx, cy - 29], V, W, W)).toEqual([0]);
    expect(hitTest(peaks, [cx + 31, cy], V, W, W)).toEqual([]);
  });

  it("gives a small peak 10 px about its centre, 22 px for a finger", () => {
    const peaks = on([[2, 2, 0.02]]); // a 2 px circle
    const [cx, cy] = px(2, 2);
    expect(HIT_FLOOR_PX).toBe(10);
    expect(HIT_FLOOR_TOUCH_PX).toBe(22);
    expect(hitFloor("mouse")).toBe(10);
    expect(hitFloor("pen")).toBe(10);
    expect(hitFloor("touch")).toBe(22);
    expect(hitTest(peaks, [cx + 10, cy], V, W, W)).toEqual([0]);
    expect(hitTest(peaks, [cx + 11, cy], V, W, W)).toEqual([]);
    expect(hitTest(peaks, [cx + 21, cy], V, W, W, hitFloor("touch"))).toEqual([0]);
    expect(hitTest(peaks, [cx + 23, cy], V, W, W, hitFloor("touch"))).toEqual([]);
  });

  it("takes the nearest centre where two ellipses overlap", () => {
    const peaks = on([[2, 2, 0.3], [2.4, 2, 0.3]]); // centres 40 px apart, 30 px circles
    const [cx, cy] = px(2, 2);
    expect(hitTest(peaks, [cx + 15, cy], V, W, W)).toEqual([0]);
    expect(hitTest(peaks, [cx + 25, cy], V, W, W)).toEqual([1]);
  });

  it("lists the peaks whose centres are within 6 px of the nearest, nearest first", () => {
    expect(AMBIGUOUS_PX).toBe(6);
    const peaks = on([[2, 2, 0.1], [2.05, 2, 0.1], [2.5, 2, 0.1]]); // 5 px apart, and one 50 px away
    const [cx, cy] = px(2, 2);
    expect(hitTest(peaks, [cx + 4, cy], V, W, W)).toEqual([1, 0]);
    expect(hitTest(peaks, [cx - 3, cy], V, W, W)).toEqual([0, 1]);
    const apart = on([[2, 2, 0.1], [2.07, 2, 0.1]]); // 7 px apart
    expect(hitTest(apart, [cx + 1, cy], V, W, W)).toEqual([0]);
  });

  it("puts the peak that was hit first, also when a listed neighbour's centre is nearer the click", () => {
    // A: a 30 px circle.  B: 5 px to its right, a 1 px circle.  A click 17 px right of A is inside A
    // only (12 px from B, outside B's 10 px reach), yet nearer B's centre.
    const peaks: PlanePeak[] = [
      { at: 0, x: 2, y: 2, ellipse: { rx: 0.3, ry: 0.3 } },
      { at: 1, x: 2.05, y: 2, ellipse: { rx: 0.01, ry: 0.01 } },
    ];
    const [cx, cy] = px(2, 2);
    expect(hitTest(peaks, [cx + 17, cy], V, W, W)).toEqual([0, 1]);
    // and the reverse: a click B takes (it is the nearer of two hits) lists B first
    expect(hitTest(peaks, [cx + 6, cy], V, W, W)).toEqual([1, 0]);
  });

  it("follows the zoom: the same peak is larger in pixels zoomed in", () => {
    const peaks = on([[2, 2, 0.3]]);
    const zoomed: Viewport = { cx: 2, cy: 2, half: 1 }; // 200 px per r.l.u.: a 60 px circle
    const [cx, cy] = displayToPixel(zoomed, 2, 2, W, W);
    expect(hitTest(peaks, [cx + 50, cy], zoomed, W, W)).toEqual([0]);
    expect(hitTest(peaks, [cx + 50, cy], V, W, W)).toEqual([]);
  });

  it("finds, for Enter, the peak nearest the centre of the view, among those in view", () => {
    const peaks = on([[0.5, 0.5, 0.1], [2.3, 2.1, 0.1], [9, 9, 0.1]]);
    expect(nearestInView(peaks, V, W, W)).toBe(1);
    expect(nearestInView(on([[9, 9, 0.1]]), V, W, W)).toBe(-1);
    expect(nearestInView([], V, W, W)).toBe(-1);
  });
});

describe("a press and release on a view", () => {
  it("is a click when the pointer stayed within 4 px", () => {
    expect(CLICK_PX).toBe(4);
    expect(isViewClick({ moved: false, pan: false }, "none")).toBe(true);
    expect(isViewClick({ moved: true, pan: false }, "none")).toBe(false);
  });

  it("is not one with Box zoom armed: the press is the box's", () => {
    expect(isViewClick({ moved: false, pan: false }, "box")).toBe(false);
  });

  it("is not one for the pan button or Shift", () => {
    expect(isViewClick({ moved: false, pan: true }, "none")).toBe(false);
  });
});

describe("the card a click opened", () => {
  const open = { type: "open", ats: [3], at: [100, 120], view: "A" } as const;

  it("opens on a hit and not on empty space", () => {
    expect(cardReducer(null, open)).toEqual({ ats: [3], at: [100, 120], view: "A" });
    expect(cardReducer(cardReducer(null, open), { ...open, ats: [] })).toBeNull();
  });

  it("stays while the view holds still", () => {
    const card = cardReducer(null, open);
    expect(cardReducer(card, { type: "view", view: "A" })).toBe(card);
  });

  it("is gone for good once the view zooms or pans: a reset back to the same view does not bring it back", () => {
    let card = cardReducer(null, open);
    card = cardReducer(card, { type: "view", view: "B" }); // Ctrl + wheel, a Shift-drag, another peak
    expect(card).toBeNull();
    card = cardReducer(card, { type: "view", view: "A" }); // Reset zoom, 0, a double-tap
    expect(card).toBeNull();
  });

  it("closes", () => {
    expect(cardReducer(cardReducer(null, open), { type: "close" })).toBeNull();
  });
});

describe("where the card goes", () => {
  const covers = (p: { left: number; top: number; maxHeight?: number }, size: readonly [number, number], at: readonly [number, number]) =>
    at[0] >= p.left && at[0] <= p.left + size[0] && at[1] >= p.top && at[1] <= p.top + (p.maxHeight ?? size[1]);

  it("stays clear of the clicked peak in a 600 px window: below or above it when neither side has room", () => {
    const win = [600, 700] as const, size = [340, 300] as const;
    for (const at of [[300, 200], [300, 400], [300, 600], [60, 350], [560, 350]] as const) {
      const p = cardPlace(at, size, win);
      expect(covers(p, size, at), `click at ${at.join(", ")}`).toBe(false);
      expect(p.left).toBeGreaterThanOrEqual(8);
      expect(p.left + 340).toBeLessThanOrEqual(600 - 8);
    }
  });

  it("gets shorter and scrolls inside, sooner than cover the peak, when it fits neither below nor above", () => {
    const win = [600, 700] as const, size = [340, 450] as const;
    const at = [300, 400] as const; // 378 px above, 278 px below
    const p = cardPlace(at, size, win);
    expect(covers(p, size, at)).toBe(false);
    expect(p).toEqual({ left: 252, top: 8, maxHeight: 378 });
  });

  it("stays clear in a 320 px phone window wherever a 200 px strip is free", () => {
    const win = [320, 568] as const, size = [304, 450] as const;
    for (const y of [60, 150, 284, 400, 520]) {
      const at = [160, y] as const;
      const p = cardPlace(at, size, win);
      expect(covers(p, size, at), `click at y = ${y}`).toBe(false);
      expect(p.maxHeight ?? 450).toBeGreaterThanOrEqual(200);
    }
  });


  const WIN = [1280, 800] as const;
  const SIZE = [340, 420] as const;

  it("opens below and to the right of the click", () => {
    expect(cardPlace([400, 200], SIZE, WIN)).toEqual({ left: 414, top: 214 });
  });

  it("flips to the other side near the right and bottom edges, and stays inside the window", () => {
    const p = cardPlace([1200, 700], SIZE, WIN);
    expect(p).toEqual({ left: 1200 - 14 - 340, top: 700 - 14 - 420 });
    const corner = cardPlace([100, 100], [340, 780], WIN); // taller than the room either way
    expect(corner.top).toBeGreaterThanOrEqual(8);
    expect(corner.top + 780).toBeLessThanOrEqual(800 - 8);
  });
});
