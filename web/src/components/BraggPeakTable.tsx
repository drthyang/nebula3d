// The Bragg-profile page's peak table: the peaks the page's filters leave, a
// row each, in the order of the column clicked.  Only the rows in view are in
// the DOM (a profile holds thousands of peaks).  With the list focused, ↑ ↓,
// Page Up / Down, Home and End step through the peaks; the find box narrows
// the list to the hkl typed (braggPopulation.matchesHkl).

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import type { BraggPeakWidth } from "../api/types";
import { useGlow } from "../llm/highlight";
import { widthText } from "./braggFloor";
import { MEASURED_NOTE } from "./braggPeakFacts";
import { CLASS_LABEL, firstDir, hklStr, measuredQ, resLimited, shownWorst, type PeakStanding, type Sort, type SortKey } from "./braggPopulation";
import type { WidthAxis } from "./BraggResolution";

const OVERSCAN = 6; // rows kept above and below the ones in view

interface Column {
  key: SortKey | null;
  cls: string;
  label: ReactNode;
  title?: string;
  color?: string;
}

interface Props {
  peaks: BraggPeakWidth[];
  axes: WidthAxis[];
  standings: PeakStanding[];
  floors?: (number | null)[][]; // per peak, per axis: the half-voxel floor (braggFloor.ts)
  order: number[]; // the listed peaks (indices into peaks), in the table's order
  selected: number; // index into peaks, −1 for none
  onSelect: (i: number) => void;
  sort: Sort;
  onSort: (s: Sort) => void;
  query: string;
  onQuery: (q: string) => void;
}

const signif = (v: number | null | undefined): string =>
  v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(Math.abs(v) < 10 ? 1 : 0)}σ`;

export function BraggPeakTable({ peaks, axes, standings, floors, order, selected, onSelect, sort, onSort, query, onQuery }: Props) {
  const body = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(320);
  const [rowH, setRowH] = useState(30);
  const glow = useGlow("bragg", "punch");

  const hasSig = peaks.some((p) => p.significance != null);
  const hasFound = peaks.some((p) => p.found_by != null);
  const columns: Column[] = [
    { key: null, cls: "c-g", label: "" },
    { key: "hkl", cls: "c-hkl", label: "hkl", title: "Sort by h, then k, then l" },
    { key: "q", cls: "c-q", label: "|Q|", title: "|Q| (Å⁻¹)" },
    { key: "intensity", cls: "c-i", label: "I", title: "Peak intensity" },
    ...(hasSig ? [{ key: "significance" as const, cls: "c-sig", label: "signif.", title: "Integrated excess over the background, in standard errors" }] : []),
    ...axes.map((ax): Column => ({ key: `w${ax.i}`, cls: "c-w", label: ax.label, title: `Measured width along ${ax.label} (${MEASURED_NOTE}, Å⁻¹); "<" a figure: under the half-voxel floor`, color: ax.color })),
    { key: "ratio", cls: "c-r", label: "÷ trend", title: "The peak's largest measured width ÷ the trend at its |Q|, over the widths above the half-voxel floor" },
    ...(hasFound ? [{ key: "found" as const, cls: "c-f", label: "found by", title: "The punch pass that found the peak" }] : []),
  ];

  // The list's height and a row's (taller on a touch screen), as the CSS has them.
  const hasRows = order.length > 0;
  useLayoutEffect(() => {
    const el = body.current;
    if (!el) return;
    const read = () => {
      setViewH(el.clientHeight || 320);
      const row = el.querySelector<HTMLElement>(".bragg-trow");
      if (row && row.offsetHeight > 0) setRowH(row.offsetHeight);
    };
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasRows]);

  // Keep the selected peak's row in view when the selection or the order changes.
  const at = order.indexOf(selected);
  useEffect(() => {
    const el = body.current;
    if (!el || at < 0) return;
    const top = at * rowH;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + rowH > el.scrollTop + el.clientHeight) el.scrollTop = top + rowH - el.clientHeight;
  }, [at, rowH, order]);

  const step = (to: number) => {
    if (!order.length) return;
    onSelect(order[Math.max(0, Math.min(order.length - 1, to))]);
  };
  const onKey = (e: KeyboardEvent) => {
    const page = Math.max(1, Math.floor(viewH / rowH) - 1);
    const from = at < 0 ? -1 : at;
    const to =
      e.key === "ArrowDown" ? from + 1
      : e.key === "ArrowUp" ? Math.max(0, from - 1)
      : e.key === "PageDown" ? from + page
      : e.key === "PageUp" ? Math.max(0, from - page)
      : e.key === "Home" ? 0
      : e.key === "End" ? order.length - 1
      : null;
    if (to == null) return;
    e.preventDefault();
    step(to);
  };

  const first = Math.max(0, Math.floor(scrollTop / rowH) - OVERSCAN);
  const last = Math.min(order.length, Math.ceil((scrollTop + viewH) / rowH) + OVERSCAN);

  return (
    <div className={`bragg-panel bragg-table${hasSig ? " bragg-table--sig" : ""}${hasFound ? " bragg-table--found" : ""}${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">
          Peaks · {order.length === peaks.length ? peaks.length : `${order.length} of ${peaks.length}`}
        </span>
        <input
          type="text"
          className="bragg-find"
          placeholder="find h k l"
          aria-label="Find a peak by h k l"
          title="Type the start of an hkl, as 2 0 or -1 6 4. Enter selects the first peak listed."
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && order.length) onSelect(order[0]);
          }}
        />
      </div>
      <div className="bragg-thead">
        {columns.map((c, i) =>
          c.key ? (
            <button
              key={i}
              type="button"
              className={`bragg-th ${c.cls}${sort.key === c.key ? " on" : ""}`}
              style={c.color ? { color: c.color } : undefined}
              title={c.title}
              aria-pressed={sort.key === c.key}
              onClick={() => onSort({ key: c.key as SortKey, dir: sort.key === c.key ? (sort.dir > 0 ? -1 : 1) : firstDir(c.key as SortKey) })}
            >
              {c.label}
              {sort.key === c.key && <span className="bragg-th-dir" title={sort.dir > 0 ? "ascending" : "descending"}>{sort.dir > 0 ? "↑" : "↓"}</span>}
            </button>
          ) : (
            <span key={i} className={c.cls} />
          ),
        )}
      </div>
      <div
        ref={body}
        className="bragg-tbody"
        role="listbox"
        aria-label="Bragg peaks. Arrow keys step through them."
        tabIndex={0}
        onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
        onKeyDown={onKey}
      >
        {order.length === 0 ? (
          <div className="bragg-trow-more">No peak matches.</div>
        ) : (
          <div role="presentation" style={{ height: order.length * rowH }}>
            <div role="presentation" style={{ transform: `translateY(${first * rowH}px)` }}>
              {order.slice(first, last).map((pi) => {
                const p = peaks[pi];
                const s = standings[pi];
                const worst = shownWorst(p, s);
                return (
                  <button
                    key={pi}
                    type="button"
                    role="option"
                    tabIndex={-1}
                    aria-selected={pi === selected}
                    className={`bragg-trow${pi === selected ? " sel" : ""}`}
                    onClick={() => onSelect(pi)}
                  >
                    <span className="c-g"><i className={`bragg-g bragg-g--${s.cls}`} title={CLASS_LABEL[s.cls]} /></span>
                    <span className="c-hkl">{hklStr(p.center_hkl)}</span>
                    <span className="c-q">{p.q_abs.toFixed(2)}</span>
                    <span className="c-i">{p.intensity != null ? Math.round(p.intensity).toLocaleString() : "—"}</span>
                    {hasSig && <span className="c-sig">{signif(p.significance)}</span>}
                    {axes.map((ax) => {
                      const w = measuredQ(p, ax.i);
                      const atFloor = w != null && resLimited(p, ax.i);
                      return (
                        <span
                          key={ax.i}
                          className={`c-w${w == null ? " is-none" : atFloor ? " is-res" : s.broad[ax.i] ? " is-broad" : ""}`}
                          title={atFloor ? `${widthText(w, true, floors?.[pi]?.[ax.i])}: the half-voxel floor, which the grid sets` : undefined}
                        >
                          {widthText(w, resLimited(p, ax.i), floors?.[pi]?.[ax.i], true)}
                        </span>
                      );
                    })}
                    <span className={`c-r${s.cls === "broad" ? " is-broad" : ""}`}>{worst != null ? `${worst.toFixed(1)}×` : "—"}</span>
                    {hasFound && <span className="c-f">{p.found_by ?? "—"}</span>}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
