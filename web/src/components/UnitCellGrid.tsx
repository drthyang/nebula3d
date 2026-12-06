// Unit-cell gridline overlay (SVG) for the slice views.  Draws dashed lattice
// lines, in a colour the view's colormap lacks (gridColor.ts), at integer multiples of a spacing along each displayed axis:
// the direct-lattice spacings on a ΔPDF section (Å), or one r.l.u. on a
// reciprocal-space slice (HklGrid: the lines of integer h, k, l).  For a
// section whose axes meet at a non-right angle (e.g. a hexagonal ab-plane,
// 120°) the lines follow that angle, matching SliceCanvas's oblique drawing —
// see oblique.ts.  Inside a ViewFrame the lines follow its viewport while it
// is zoomed and panned (only those that cross the view are drawn); without
// one they cover a square [-half, +half] window.  Renders into a normalized
// viewBox with a non-scaling stroke, so it fills its parent responsively.

import { gridColor } from "./gridColor";
import { gridSegments, hklGridStep } from "./oblique";
import { useViewSize } from "./viewSize";
import { visibleBounds, type SliceGeom, type Viewport } from "./viewport";

interface Props {
  half: number; // half-window in Å (box spans [-half, +half] on both axes)
  viewport?: Viewport; // a panned / zoomed view instead of [-half, half]²
  latX: number | null;
  latY: number | null;
  angle?: number; // angle between the displayed axes (deg); the slice header's axes_angle
  lut: Uint8ClampedArray; // the view's colormap: the lines take a colour it lacks
  dash?: string; // SVG dash pattern (px): DASH_CELL on real-space sections, DASH_HKL on r.l.u. views
}

/** Dashes on the real-space (ΔPDF) sections: the cell edges, a few Å apart. */
export const DASH_CELL = "4 2";
/** Dashes on the r.l.u. views: much tighter gaps, so the integer h, k, l lines read as lines at their scale. */
export const DASH_HKL = "4 0.75";

const VB = 1000; // normalized viewBox side; stroke stays 1px (non-scaling)

export function UnitCellGrid({ half, viewport, latX, latY, angle = 90, lut, dash = DASH_CELL }: Props) {
  const size = useViewSize();
  // A viewport in a wide or tall view spans more along its longer side.
  const b = viewport ? visibleBounds(viewport, size.w, size.h) : { x0: -half, x1: half, y0: -half, y1: half };
  // display → the 1000-unit viewBox:
  // x′ = 1000·(X − x₀)/(x₁ − x₀),  y′ = 1000·(1 − (Y − y₀)/(y₁ − y₀))
  const toX = (x: number) => ((x - b.x0) / (b.x1 - b.x0)) * VB;
  // canvas y is flipped (smallest y at the bottom), so mirror here too.
  const toY = (y: number) => VB - ((y - b.y0) / (b.y1 - b.y0)) * VB;

  // The lines that cross the view, each spanning it; the svg clips the slanted ones.
  const segments = gridSegments(b, latX, latY, angle);

  return (
    <svg
      viewBox={`0 0 ${VB} ${VB}`}
      preserveAspectRatio="none"
      width="100%"
      height="100%"
      style={{
        position: "absolute",
        left: 0,
        top: 0,
        pointerEvents: "none",
        overflow: "hidden", // slanted lines run past the window corners
      }}
    >
      <g
        stroke={gridColor(lut)}
        strokeWidth={1}
        strokeDasharray={dash}
        shapeRendering={angle === 90 ? "crispEdges" : "geometricPrecision"}
      >
        {segments.map(([x1, y1, x2, y2], i) => (
          <line
            key={i}
            x1={toX(x1)}
            y1={toY(y1)}
            x2={toX(x2)}
            y2={toY(y2)}
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </g>
    </svg>
  );
}

/**
 * Dashed lines at integer h, k, l on an r.l.u. slice view (the "HKL grid"
 * switch on the reciprocal-space views), in the view's display units and at
 * its axes angle — the geometry its canvas and ticks use.  The step follows
 * the zoom, per axis: every 1, 2, 5 or 10 r.l.u., the smallest whose lines
 * stay at least HKL_GRID_MIN_PX apart (hklGridStep).
 */
export function HklGrid({ viewport, geom, lut }: { viewport: Viewport; geom: SliceGeom; lut: Uint8ClampedArray }) {
  const size = useViewSize();
  const b = visibleBounds(viewport, size.w, size.h);
  const pxPerUnit = size.w / (b.x1 - b.x0 || 1);
  const stepX = hklGridStep(geom.sx, pxPerUnit, geom.angle);
  const stepY = hklGridStep(geom.sy, pxPerUnit, geom.angle);
  return (
    <UnitCellGrid
      half={viewport.half}
      viewport={viewport}
      latX={geom.sx * stepX}
      latY={geom.sy * stepY}
      angle={geom.angle}
      lut={lut}
      dash={DASH_HKL}
    />
  );
}
