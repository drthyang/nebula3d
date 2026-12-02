// The Visual tab: the colours, their range and bar, the grid, the axes and the lettering.

import { DIVERGING_NAMES, SEQUENTIAL_NAMES } from "../../colormaps/luts";
import { AutoButton, BrightnessKnob, LevelsBar, ScaleControl } from "../../components/DisplayBar";
import { ColormapBar } from "../../components/ui";
import { AUTO_TITLES } from "../../components/viewerText";
import { useFigureStore } from "../../state/figureStore";
import { fontInstalled, FONT_GROUPS, FONTS } from "../fonts";
import { AXIS_NAME } from "../geometry";
import { colormapOf, LIMITS, type BarPlace, type Lettering, type FigureStyle, type GridKind, type LineKind, type TickKind } from "../style";
import type { FigureModel } from "../useFigure";
import { Check, Choice, ColourRow, NumField, OptionalNum, Row, Section, SliderRow, WordsField } from "./controls";

const NO_DATA = "#d9d9d9";

/** The kinds of lettering, each with its size (the panel letter takes the title's) and its bold and italic. */
const LETTERING: readonly { kind: Lettering; label: string; size: "ptNames" | "ptTicks" | "ptBar" | "ptTitle" | null }[] = [
  { kind: "Names", label: "axis names", size: "ptNames" },
  { kind: "Ticks", label: "tick numbers", size: "ptTicks" },
  { kind: "Bar", label: "colour bar", size: "ptBar" },
  { kind: "Title", label: "title", size: "ptTitle" },
  { kind: "Letter", label: "panel letter", size: null },
];

/** A B or an I that is on or off, as in a word processor. */
function FaceToggle({ face, label, on, onChange }: { face: "bold" | "italic"; label: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      className={`fig-face fig-face--${face}${on ? " on" : ""}`}
      aria-pressed={on}
      aria-label={`${face === "bold" ? "Bold" : "Italic"} ${label}`}
      title={`${face === "bold" ? "Bold" : "Italic"} ${label}`}
      onClick={() => onChange(!on)}
    >
      {face === "bold" ? "B" : "I"}
    </button>
  );
}

export function VisualPanel({ fig }: { fig: FigureModel }) {
  const st = useFigureStore();
  const { style } = st;
  const { typed: words, steps } = fig;
  const set = (change: Partial<FigureStyle>) => st.setStyle(change);
  const { kind, plane, lv } = fig;
  const names = AXIS_NAME[kind];
  const map = colormapOf(style, kind);
  const customFont = !FONTS.includes(style.fontFamily);
  return (
    <>
      <Section title="Colours" hint="The colormap; reversed if asked. Saturation changes how vivid its colours are and keeps each one's lightness, so light and dark mean what they did: 0 % is the greyscale of the same map, 200 % twice as vivid where the screen can show it.">
        <Row label="colormap">
          <select className="fig-grow" aria-label="Colormap" value={map} onChange={(e) => set(kind === "hkl" ? { mapHkl: e.target.value } : { mapDpdf: e.target.value })}>
            <optgroup label="Sequential">
              {SEQUENTIAL_NAMES.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </optgroup>
            <optgroup label="Diverging">
              {DIVERGING_NAMES.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </optgroup>
          </select>
        </Row>
        <ColormapBar lut={fig.lut} />
        <SliderRow
          label="saturation"
          title="How vivid the colours are; their lightness stays"
          value={style.saturation * 100}
          min={LIMITS.saturation[0] * 100}
          max={LIMITS.saturation[1] * 100}
          step={5}
          readout={
            <>
              {Math.round(style.saturation * 100)} %
              {style.saturation !== 1 && (
                <button type="button" className="fig-plain" title="Back to 100 %" aria-label="Saturation back to 100 %" onClick={() => set({ saturation: 1 })}>↺</button>
              )}
            </>
          }
          onChange={(v) => set({ saturation: v / 100 })}
        />
        <Check label="Reverse" checked={style.reverse} onChange={(reverse) => set({ reverse })} />
        <Check label="Smooth between samples" title="Off: each sample is a block, as measured" checked={style.smooth} onChange={(smooth) => set({ smooth })} />
        <Row label="no data">
          <Check label="colour" checked={style.noData !== null} onChange={(b) => set({ noData: b ? NO_DATA : null })} />
          {style.noData !== null && <input type="color" aria-label="No-data colour" value={style.noData} onChange={(e) => set({ noData: e.target.value })} />}
        </Row>
      </Section>

      <Section title="Colour range" hint="Where the colours saturate: values past the two ends take the end's colour. Auto is the viewer pages' own (0 to the 97th percentile of the middle slice; a ΔPDF ± the 99.9th, its origin left out). Each volume keeps its own range.">
        <LevelsBar
          lut={fig.lut}
          levels={lv.levels}
          domain={lv.domain}
          hist={lv.hist}
          symmetric={fig.signed}
          scale={fig.scale}
          onChange={fig.setLevels}
        />
        <div className="fig-row">
          {!fig.signed && <ScaleControl value={style.scale} onChange={(scale) => set({ scale })} />}
          <AutoButton active={lv.isAuto} title={fig.signed ? AUTO_TITLES.dpdf : undefined} onClick={() => fig.setLevels(null)} />
        </div>
        <BrightnessKnob autoHi={lv.auto.hi} hi={lv.levels.hi} onChange={(hi) => fig.setLevels(fig.signed ? { lo: -hi, hi } : { lo: Math.min(lv.levels.lo, hi * 0.99), hi })} />
      </Section>

      <Section title="Colour bar">
        <Row label="place">
          <Choice<BarPlace>
            label="Colour bar"
            options={[{ id: "right", label: "Right" }, { id: "bottom", label: "Bottom" }, { id: "none", label: "None" }]}
            value={style.bar}
            onChange={(bar) => set({ bar })}
          />
        </Row>
        {style.bar !== "none" && (
          <>
            <Row label="width">
              <NumField label="Width of the colour bar (pt)" value={style.barWidth} min={LIMITS.barWidth[0]} max={LIMITS.barWidth[1]} step={0.5} onChange={(barWidth) => set({ barWidth })} />
              <span className="fig-unit">pt</span>
            </Row>
            <SliderRow label="length" value={style.barLength} min={LIMITS.barLength[0]} max={LIMITS.barLength[1]} step={0.05} readout={`${Math.round(style.barLength * 100)} %`} onChange={(barLength) => set({ barLength })} />
            <Check label="Numbers" checked={style.barTicks} onChange={(barTicks) => set({ barTicks })} />
            <Check label="Name" checked={style.barName} onChange={(barName) => set({ barName })} />
            {style.barName && <WordsField label="name" value={words.bar} auto={fig.auto.bar} onChange={(bar) => fig.setWords({ bar })} />}
          </>
        )}
      </Section>

      <Section title="Grid" hint="Lines over the slice. Lattice: integer h, k, l on a reciprocal volume, the unit cell's edges on a ΔPDF, every so many of them (empty: as many as have room). Ticks: through the labelled ticks. They follow the axes' true angle.">
        <Row label="lines">
          <Choice<GridKind>
            label="Grid"
            options={[
              { id: "none", label: "None" },
              { id: "lattice", label: "Lattice", title: kind === "hkl" ? "Integer h, k, l" : "The unit cell's edges" },
              { id: "ticks", label: "Ticks", title: "Through the labelled ticks" },
            ]}
            value={style.grid}
            onChange={(grid) => set({ grid })}
          />
        </Row>
        {style.grid !== "none" && (
          <>
            {style.grid === "lattice" && (
              <Row label="every">
                <OptionalNum label={kind === "hkl" ? "Grid step (r.l.u.)" : "Grid step (unit cells)"} value={style.gridEvery} min={LIMITS.gridEvery[0]} max={LIMITS.gridEvery[1]} step={1} onChange={(gridEvery) => set({ gridEvery })} />
                <span className="fig-unit">{kind === "hkl" ? "r.l.u." : "cells"}</span>
              </Row>
            )}
            <Row label="style">
              <select aria-label="Grid line style" value={style.gridLine} onChange={(e) => set({ gridLine: e.target.value as LineKind })}>
                <option value="solid">solid</option>
                <option value="dashed">dashed</option>
                <option value="dotted">dotted</option>
              </select>
              <NumField label="Grid line width (pt)" value={style.gridWidth} min={LIMITS.gridWidth[0]} max={LIMITS.gridWidth[1]} step={0.1} onChange={(gridWidth) => set({ gridWidth })} />
              <span className="fig-unit">pt</span>
            </Row>
            <ColourRow label="colour" what="Grid" value={style.gridColour} shown={fig.gridColour} auto="as stands out" onChange={(gridColour) => set({ gridColour })} />
            <SliderRow label="opacity" value={style.gridOpacity} min={LIMITS.gridOpacity[0]} max={LIMITS.gridOpacity[1]} step={0.05} readout={`${Math.round(style.gridOpacity * 100)} %`} onChange={(gridOpacity) => set({ gridOpacity })} />
          </>
        )}
      </Section>

      <Section title="Axes" hint="The frame, the ticks and the axes' names. On an oblique section a tick stands where its line of constant value meets the edge. A step left empty is chosen by the room there is.">
        <Row label="frame">
          <NumField label="Line width of the frame and the ticks (pt)" value={style.frameWidth} min={LIMITS.frameWidth[0]} max={LIMITS.frameWidth[1]} step={0.25} onChange={(frameWidth) => set({ frameWidth })} />
          <span className="fig-unit">pt{style.frameWidth === 0 ? " (no frame)" : ""}</span>
        </Row>
        <Row label="ticks">
          <Choice<TickKind> label="Ticks" options={[{ id: "out", label: "Out" }, { id: "in", label: "In" }, { id: "none", label: "None" }]} value={style.ticks} onChange={(ticks) => set({ ticks })} />
        </Row>
        {style.ticks !== "none" && (
          <>
            <Row label="length">
              <NumField label="Length of the ticks (pt)" value={style.tickLength} min={LIMITS.tickLength[0]} max={LIMITS.tickLength[1]} step={0.5} onChange={(tickLength) => set({ tickLength })} />
              <span className="fig-unit">pt</span>
            </Row>
            <Row label="step">
              <span className="fig-unit">{names[plane.h]}</span>
              <OptionalNum label={`Step of the ${names[plane.h]} ticks`} value={steps.x} min={1e-4} step={0.5} onChange={(x) => fig.setSteps({ x })} />
              <span className="fig-unit">{names[plane.v]}</span>
              <OptionalNum label={`Step of the ${names[plane.v]} ticks`} value={steps.y} min={1e-4} step={0.5} onChange={(y) => fig.setSteps({ y })} />
            </Row>
            <Row label="also on">
              <Check label="top" checked={style.tickTop} onChange={(tickTop) => set({ tickTop })} />
              <Check label="right" checked={style.tickRight} onChange={(tickRight) => set({ tickRight })} />
            </Row>
            <ColourRow
              label="colour"
              what="Tick"
              value={style.tickColour}
              shown={style.ticks === "in" ? fig.overSlice : "#000000"}
              auto={style.ticks === "in" ? "as stands out" : "black"}
              onChange={(tickColour) => set({ tickColour })}
            />
            <Check label="Small ticks between" checked={style.minorTicks} onChange={(minorTicks) => set({ minorTicks })} />
            <Check label="Numbers" checked={style.tickNumbers} onChange={(tickNumbers) => set({ tickNumbers })} />
          </>
        )}
        <Check label="Names of the axes" checked={style.axisNames} onChange={(axisNames) => set({ axisNames })} />
        {style.axisNames && (
          <>
            <WordsField label="across" value={words.x} auto={fig.auto.x} onChange={(x) => fig.setWords({ x })} />
            <WordsField label="up" value={words.y} auto={fig.auto.y} onChange={(y) => fig.setWords({ y })} />
          </>
        )}
      </Section>

      <Section title="Lettering" hint="A text size in pt is exact in the saved figure: 7 pt is 7 pt on paper. B and I set each kind of lettering bold or italic, whatever the weight above. The font must be one of this computer: the PNG is drawn from the SVG alone, which cannot use a font loaded by the page. Text stays live text in the SVG and the PDF. The PDF sets it in Helvetica, Times or Courier, whichever is nearest the font, with Symbol for the Greek they lack: every PDF reader has these, so the PDF embeds none. In a name, *H* is italic, x_{H} a subscript and Å^{-1} a superscript.">
        <Row label="font">
          <select className="fig-grow" aria-label="Font" value={customFont ? "other" : style.fontFamily} onChange={(e) => set({ fontFamily: e.target.value === "other" ? "Custom font" : e.target.value })}>
            {FONT_GROUPS.map((g) => (
              <optgroup key={g.label} label={g.label}>
                {g.fonts.map((f) => (
                  <option key={f} value={f}>
                    {fontInstalled(f) ? f : `${f} (not installed)`}
                  </option>
                ))}
              </optgroup>
            ))}
            <option value="other">Other…</option>
          </select>
        </Row>
        {customFont && (
          <Row label="">
            <input type="text" className="fig-text" aria-label="Font name" placeholder="Font name" value={style.fontFamily} onChange={(e) => e.target.value && set({ fontFamily: e.target.value.slice(0, 80) })} />
          </Row>
        )}
        {!fontInstalled(style.fontFamily) && (
          <p className="fig-sub">“{style.fontFamily}” is not installed on this computer, so another font is shown here and in the PNG. The SVG keeps the name.</p>
        )}
        <Row label="weight" title="Of all the lettering; B makes one kind bold">
          <select aria-label="Weight" value={style.fontWeight} onChange={(e) => set({ fontWeight: Number(e.target.value) as FigureStyle["fontWeight"] })}>
            <option value={400}>regular</option>
            <option value={500}>medium</option>
            <option value={700}>bold</option>
          </select>
        </Row>
        <div className="fig-lettering" role="group" aria-label="Size, bold and italic of each kind of lettering">
          <span className="fig-sub">lettering</span>
          <span className="fig-sub">size, pt</span>
          <span className="fig-sub" aria-hidden="true" />
          {LETTERING.map(({ kind, label, size }) => (
            <div key={kind} className="fig-lettering-row">
              <span>{label}</span>
              {size ? (
                <NumField label={`Size of the ${label} (pt)`} value={style[size]} min={1} max={400} step={0.5} onChange={(v) => set({ [size]: v })} />
              ) : (
                <span className="fig-sub">as the title</span>
              )}
              <span className="fig-faces">
                <FaceToggle face="bold" label={label} on={style[`bold${kind}`]} onChange={(b) => set({ [`bold${kind}`]: b })} />
                <FaceToggle face="italic" label={label} on={style[`italic${kind}`]} onChange={(b) => set({ [`italic${kind}`]: b })} />
              </span>
            </div>
          ))}
        </div>
      </Section>
    </>
  );
}
