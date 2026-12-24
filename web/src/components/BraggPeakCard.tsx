import type { Extents } from "./braggFloor";
// The card a click on a recorded Bragg peak in a slice opens (braggHit.ts):
// the peak's hkl and class, the one sentence on where its widths stand, its
// centre and facts, and its widths per axis.  The record holds no fit-quality
// number, so the card has no such row: class, significance (σ) and measured ÷
// trend are shown under those names.  A field the record does not hold keeps
// its row (braggPeakFacts.ts), so the card has one shape.
//
// It takes plain peaks and a place in the window, nothing of the page that
// opens it, so another slice page can show the same card.
//
// When the click cannot tell peaks apart (centres within a few px), the card
// first lists them, each with its exact centre and |Q| (two peaks at one node
// round to the same hkl), and the user picks one.  Esc, the ×, or a press
// outside closes it; Esc and × hand focus back to where it was (the slice), and
// "Show this peak" leaves it to the page (the Bragg page: its peak panel).  Focus is in the card while it is open, also after a pick
// from the list or a step back to it.  It sits in the window (a portal),
// clear of the click wherever the window allows (braggHit.ts cardPlace).

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { BraggPeakWidth } from "../api/types";
import { cardPlace } from "./braggHit";
import { FactCells, WidthTable, type PeakAxis } from "./BraggPeakDetails";
import { centreText, peakFacts, peakReading, widthRows } from "./braggPeakFacts";
import { CLASS_LABEL, hklStr, type PeakStanding } from "./braggPopulation";

export interface CardPeak {
  at: number; // the page's handle for this peak (onShow gets it back)
  peak: BraggPeakWidth;
  standing: PeakStanding;
  floors?: readonly (number | null)[] | null; // the half-voxel floors of this peak's widths (braggFloor.ts)
  floorsExact?: boolean; // from the volume's grid (the default); false: an estimate
  extents?: Extents; // recorded reciprocal extents or legacy grid figures
  footprint?: string | null; // the run's punch footprint, as the record names it (what the punch row says of the H guard)
}

/** The card's body for one peak (no frame): exported for the tests. */
export function PeakCardBody({ item, axes, factor }: { item: CardPeak; axes: readonly PeakAxis[]; factor: number }) {
  const { peak, standing } = item;
  const facts = peakFacts(peak);
  const rows = widthRows(peak, standing, axes, item.floors, item.footprint);
  return (
    <>
      <p className={`bragg-reading${standing.cls === "broad" ? " bragg-reading--broad" : ""}`}>{peakReading(peak, standing, axes, factor, item.floors, item.floorsExact ?? true)}</p>
      <FactCells
        facts={[
          { key: "Centre (H K L)", value: centreText(peak.center_hkl) },
          ...facts.shown,
          ...facts.more,
        ]}
      />
      <WidthTable rows={[...rows.shown, rows.more[0]]} axes={axes} label="Widths of this peak, Å⁻¹" extents={item.extents} />
    </>
  );
}

/** The peaks a click could not tell apart, to pick from: exported for the tests. */
export function PeakCardList({ items, onPick }: { items: CardPeak[]; onPick: (at: number) => void }) {
  return (
    <ul className="bragg-card-list">
      {items.map((it) => (
        <li key={it.at}>
          <button type="button" onClick={() => onPick(it.at)}>
            <span className="bragg-card-list-head">
              <span className="bragg-sel-hkl">{hklStr(it.peak.center_hkl)}</span>
              <span className="bragg-tag"><i className={`bragg-g bragg-g--${it.standing.cls}`} />{CLASS_LABEL[it.standing.cls]}</span>
            </span>
            <span className="bragg-card-list-sub">
              centre {centreText(it.peak.center_hkl)} · |Q| {Number.isFinite(it.peak.q_abs) ? `${it.peak.q_abs.toFixed(3)} Å⁻¹` : "not recorded"}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function BraggPeakCard({
  items,
  axes,
  factor,
  at,
  selectedAt,
  onShow,
  onClose,
}: {
  items: CardPeak[]; // one peak, or the ones the click could not tell apart
  axes: readonly PeakAxis[];
  factor: number; // the multiple of the trend the page counts as broader
  at: [number, number]; // the click, in the window (client px)
  selectedAt?: number; // the page's own peak: it needs no "Show this peak"
  onShow?: (at: number) => void; // make it the page's peak
  onClose: () => void;
}) {
  const [picked, setPicked] = useState<number | null>(items.length === 1 ? items[0].at : null);
  const item = items.find((it) => it.at === picked) ?? null;
  const card = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top: number; maxHeight?: number } | null>(null);
  // Where focus was when the card opened (the slice): Esc and × hand it back.
  const returnTo = useRef<Element | null>(null);

  useLayoutEffect(() => {
    const el = card.current;
    if (!el) return;
    // its own height, whatever an earlier place cut it to: the content's, with the borders
    const full = el.scrollHeight + (el.offsetHeight - el.clientHeight);
    setPlace(cardPlace(at, [el.offsetWidth, full], [window.innerWidth, window.innerHeight]));
  }, [at, picked]);

  useEffect(() => {
    returnTo.current ??= document.activeElement; // once: a second run of this effect would find the card itself
    // On opening, and again after a pick from the list or a step back to it:
    // the button just pressed is gone, and focus would fall to <body>.
    card.current?.focus({ preventScroll: true });
  }, [picked]);

  const live = useRef(onClose);
  live.current = onClose;
  useEffect(() => {
    const close = (refocus: boolean) => {
      live.current();
      if (refocus && returnTo.current instanceof HTMLElement) returnTo.current.focus({ preventScroll: true });
    };
    // Esc closes the card before a view's or a layout's own Esc.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      close(true);
    };
    // A press outside the card closes it; one on a slice is the slice's to
    // answer (another peak's card, or empty space, which closes this one).
    const onDown = (e: PointerEvent) => {
      const t = e.target instanceof Element ? e.target : null;
      if (t && (card.current?.contains(t) || t.closest(".vf"))) return;
      close(false);
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && card.current?.contains(e.target)) return;
      close(false);
    };
    window.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onDown, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onScroll);
    };
  }, []);

  const closeAndRefocus = () => {
    onClose();
    if (returnTo.current instanceof HTMLElement) returnTo.current.focus({ preventScroll: true });
  };

  return createPortal(
    <div
      ref={card}
      className="bragg-card-pop"
      role="dialog"
      aria-modal="false"
      aria-label={item ? `Peak ${hklStr(item.peak.center_hkl)}` : "Peaks under the click"}
      tabIndex={-1}
      style={place ? { left: place.left, top: place.top, maxHeight: place.maxHeight } : { left: 0, top: 0, opacity: 0, pointerEvents: "none" }}
    >
      <div className="bragg-card-head">
        {item ? (
          <>
            <span className="bragg-eyebrow">Peak</span>
            <span className="bragg-sel-hkl">{hklStr(item.peak.center_hkl)}</span>
            <span className="bragg-tag"><i className={`bragg-g bragg-g--${item.standing.cls}`} />{CLASS_LABEL[item.standing.cls]}</span>
          </>
        ) : (
          <span className="bragg-eyebrow">{items.length} peaks here</span>
        )}
        <button type="button" className="gh-close" aria-label="Close" onClick={closeAndRefocus}>×</button>
      </div>
      {item ? (
        <>
          <PeakCardBody item={item} axes={axes} factor={factor} />
          <div className="bragg-card-foot">
            {items.length > 1 && (
              <button type="button" className="btn btn-ghost" onClick={() => setPicked(null)}>‹ The {items.length} peaks here</button>
            )}
            {onShow && item.at !== selectedAt ? (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => onShow(item.at)} // the card closes; the page says where focus goes (the slice is redrawn for that peak)
              >
                Show this peak
              </button>
            ) : (
              <span className="bragg-card-note">This is the page's peak.</span>
            )}
          </div>
        </>
      ) : (
        <PeakCardList items={items} onPick={setPicked} />
      )}
    </div>,
    document.body,
  );
}
