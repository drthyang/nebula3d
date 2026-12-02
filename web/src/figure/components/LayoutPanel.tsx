// The Layout tab, after MOTIF's: saved settings, and the canvas with its journal
// templates; then what stands round the panel.

import { useState } from "react";

import { useFigureStore } from "../../state/figureStore";
import { capHeight } from "../fonts";
import { journalSize, journalsOf, journalTextPt, PARTS, partWidth, PUBLISHERS, type PartId } from "../journals";
import { readSettingsFile, setStartName, settingsFileText, startName, storedSettings, storeSettings, type SavedStyle } from "../saved";
import { applyValues, canvasOk, DEFAULT_STYLE, LIMITS, PT_PER_MM, SHAPES, short, SIDE, withCanvas, type FigureStyle, type ShapeId, type SizeUnit } from "../style";
import type { FigureModel } from "../useFigure";
import { download } from "../download";
import { Check, NumField, Row, Section, WordsField } from "./controls";

/** The canvas a journal's template asks for, its text size with it; the shape stays. */
function withJournal(style: FigureStyle, id: string, part: PartId): FigureStyle {
  const size = journalSize(id);
  if (!size) return style;
  const width = partWidth(size.width, part);
  const pt = journalTextPt(size.of, capHeight(style.fontFamily));
  // A free height keeps the figure's shape.
  const height = short((width * style.height) / style.width);
  const sized = withCanvas({ ...style, canvas: "paper", unit: size.unit, journal: size.id, part }, style.shape === "free" ? { width, height } : { width });
  return { ...sized, ptNames: pt, ptTicks: pt, ptBar: pt, ptTitle: pt };
}

function SavedSettings() {
  const style = useFigureStore((s) => s.style);
  const setStyle = useFigureStore((s) => s.setStyle);
  const [list, setList] = useState(storedSettings);
  const [choice, setChoice] = useState("");
  const [start, setStart] = useState(startName);
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const keep = (next: SavedStyle[]) => {
    setList(next);
    if (!storeSettings(next)) setNote("This browser keeps nothing (a private window, or its storage is full): the list lasts for this visit only.");
  };
  const load = (s: SavedStyle) => {
    const { style: next, skipped } = applyValues(style, s.values);
    setStyle(() => next);
    setNote(skipped.length ? `Loaded “${s.name}”, without ${skipped.length} setting${skipped.length > 1 ? "s" : ""} this version does not know or accept: ${skipped.join(", ")}.` : `Loaded “${s.name}”.`);
  };
  const markStart = (n: string) => {
    setStart(n);
    setStartName(n);
  };
  return (
    <Section title="Saved settings" hint="How your figures look and are laid out: everything under Visual and Layout (colours, colour bar, grid, axes, lettering, canvas, dpi). Not the figure itself: the volume, the cut, the region, the colour limits and the words stay with it. Kept in this browser; export to a file to keep them elsewhere or use them on another computer.">
      {list.length > 0 && (
        <Row>
          <select className="fig-grow" aria-label="Saved settings" value={choice} onChange={(e) => setChoice(e.target.value)}>
            <option value="">Saved settings…</option>
            {list.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
                {s.name === start ? " (opens with)" : ""}
              </option>
            ))}
          </select>
          <button type="button" className="fig-btn" disabled={!choice} onClick={() => list.filter((s) => s.name === choice).forEach(load)}>
            Load
          </button>
          <button
            type="button"
            className="fig-btn"
            disabled={!choice}
            title="Remove these settings from this browser"
            aria-label="Remove these settings"
            onClick={() => {
              keep(list.filter((s) => s.name !== choice));
              if (start === choice) markStart("");
              setNote(`Removed “${choice}”.`);
              setChoice("");
            }}
          >
            ×
          </button>
        </Row>
      )}
      {choice && <Check label="Open the page with these settings" checked={start === choice} onChange={(b) => markStart(b ? choice : "")} />}
      <Row>
        <input type="text" className="fig-text" aria-label="Name these settings" placeholder="Name these settings" value={name} onChange={(e) => setName(e.target.value)} />
        <button
          type="button"
          className="fig-btn"
          disabled={name.trim() === ""}
          title="Save the current settings under this name (replacing any of the same name)"
          onClick={() => {
            const n = name.trim().slice(0, 60);
            keep([...list.filter((s) => s.name !== n), { name: n, values: { ...style } }]);
            setChoice(n);
            setName("");
            setNote(`Saved “${n}”.`);
          }}
        >
          Save
        </button>
      </Row>
      <Row>
        <button
          type="button"
          className="fig-btn"
          title="Download the current settings as a small file"
          onClick={() => {
            const n = choice || name.trim() || "Figure settings";
            download(new Blob([settingsFileText({ name: n, values: { ...style } })], { type: "application/json" }), `${n.replace(/[^\w.-]+/g, "_")}.nebula3d-figure.json`);
          }}
        >
          Export file
        </button>
        <label className="fig-btn">
          Import file
          <input
            type="file"
            accept=".json,application/json"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              void file?.text().then((text) => {
                try {
                  const s = readSettingsFile(text);
                  keep([...list.filter((x) => x.name !== s.name), s]);
                  setChoice(s.name);
                  load(s);
                } catch (err) {
                  setNote(err instanceof Error ? err.message : String(err));
                }
              });
            }}
          />
        </label>
        <button type="button" className="fig-btn" title="Every setting back to its default; saved settings stay" onClick={() => { setStyle(() => DEFAULT_STYLE); setNote("Every setting is back to its default."); }}>
          Defaults
        </button>
      </Row>
      {note && <p className="fig-sub" role="status">{note}</p>}
    </Section>
  );
}

const SIDES = ["left", "right", "top", "bottom"] as const;

export function LayoutPanel({ fig }: { fig: FigureModel }) {
  const { style, setStyle } = useFigureStore();
  const { typed: words, setWords } = fig;
  const set = (change: Partial<FigureStyle>) => setStyle(change);
  const paper = style.canvas === "paper";
  const chosen = journalSize(style.journal);
  const current = chosen && paper && style.unit === chosen.unit && style.width === partWidth(chosen.width, style.part) ? chosen : undefined;
  const [lo, hi] = SIDE[style.unit];
  const shownMm = fig.layout ? [fig.layout.width / PT_PER_MM, fig.layout.height / PT_PER_MM] : null;
  const custom = style.shape !== "fit";
  return (
    <>
      <SavedSettings />
      <Section title="Canvas" hint="Size on paper: the width you give, in cm or in, and the height the shape asks for (Fit the slice: the height that leaves no empty space). The SVG states that size and the PDF's page is that size, so a drawing program or LaTeX places them at exactly that size, and the PNG is that size at the dpi given under Save. Fit the frame: the figure is as large as the frame on this page, its text at its size on screen. A journal template sets the width a journal asks for and the text size, from the journal's own author pages.">
        <Row label="publisher">
          <select
            className="fig-grow"
            aria-label="Publisher"
            value={chosen ? chosen.of.publisher : ""}
            title="Choose the publisher, then the journal and the column width it asks for"
            onChange={(e) => {
              const first = journalsOf(e.target.value)[0];
              if (first) setStyle((s) => withJournal(s, first.sizes[0].id, s.part));
            }}
          >
            {!chosen && <option value="">Journal template…</option>}
            {PUBLISHERS.map((p) => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>
        </Row>
        {chosen && (
          <>
            <Row label="journal">
              <select
                className="fig-grow"
                aria-label="Journal"
                value={chosen.of.name}
                disabled={journalsOf(chosen.of.publisher).length < 2}
                onChange={(e) => {
                  const j = journalsOf(chosen.of.publisher).find((x) => x.name === e.target.value);
                  if (j) setStyle((s) => withJournal(s, j.sizes[0].id, s.part));
                }}
              >
                {journalsOf(chosen.of.publisher).map((j) => (
                  <option key={j.name} value={j.name}>{j.name}</option>
                ))}
              </select>
            </Row>
            <Row label="column">
              <select className="fig-grow" aria-label="Column" value={current ? current.id : ""} onChange={(e) => setStyle((s) => withJournal(s, e.target.value, s.part))}>
                {!current && <option value="">changed by hand…</option>}
                {chosen.of.sizes.map((x) => (
                  <option key={x.id} value={x.id}>{x.label}</option>
                ))}
              </select>
            </Row>
            <Row label="width" title="The whole column width, or a half, a third or a quarter of it (one panel in a row of two, three or four). The text size stays the journal's.">
              <select aria-label="Share of the column" value={style.part} onChange={(e) => setStyle((s) => withJournal(s, chosen.id, e.target.value as PartId))}>
                {PARTS.map((p) => (
                  <option key={p.id} value={p.id}>{p.label}</option>
                ))}
              </select>
              {current && style.part !== "1" && (
                <span className="fig-sub">
                  {style.part} of {current.width} {current.unit} = {partWidth(current.width, style.part)} {current.unit}
                </span>
              )}
            </Row>
            {current && (
              <p className="fig-sub">
                {current.of.note} Text set to {journalTextPt(current.of, capHeight(style.fontFamily))} pt
                {"capitalsMm" in current.of.text ? ` (capitals ${current.of.text.capitalsMm} mm in ${style.fontFamily})` : ""}.
              </p>
            )}
          </>
        )}
        <Row label="size">
          <select aria-label="Canvas size" value={style.canvas} onChange={(e) => set({ canvas: e.target.value as FigureStyle["canvas"] })}>
            <option value="paper">size on paper</option>
            <option value="frame">fit the frame</option>
          </select>
        </Row>
        <Check label="Rulers beside the figure" title="Along the top and left of the figure on this page; never saved with it" checked={style.rulers} onChange={(rulers) => set({ rulers })} />
        {paper && (
          <>
            <Row label="shape" title="Width : height of the figure. Fit the slice: the height the slice needs at this width.">
              <select className="fig-grow" aria-label="Shape" value={style.shape} onChange={(e) => setStyle((s) => withCanvas(s, { shape: e.target.value as ShapeId }))}>
                {SHAPES.map((a) => (
                  <option key={a.id} value={a.id}>{a.label}</option>
                ))}
              </select>
              {custom && (
                <button type="button" className={`fig-btn${style.portrait ? " on" : ""}`} aria-pressed={style.portrait} title="Landscape or portrait: swap width and height" onClick={() => setStyle((s) => withCanvas(s, { portrait: !s.portrait }))}>
                  ⇄ {style.portrait ? "portrait" : "landscape"}
                </button>
              )}
            </Row>
            <Row>
              <NumField label="Width of the figure" value={style.width} min={lo} max={hi} step={0.1} onChange={(width) => setStyle((s) => withCanvas(s, { width }))} />
              <span className="fig-unit">×</span>
              {custom ? (
                <NumField label="Height of the figure" value={style.height} min={lo} max={hi} step={0.1} onChange={(height) => setStyle((s) => withCanvas(s, { height }))} />
              ) : (
                <span className="fig-value">{shownMm ? Number((shownMm[1] / (style.unit === "cm" ? 10 : 25.4)).toFixed(2)) : "—"}</span>
              )}
              <select aria-label="Unit" title="Changing the unit converts the numbers" value={style.unit} onChange={(e) => setStyle((s) => withCanvas(s, { unit: e.target.value as SizeUnit }))}>
                <option value="cm">cm</option>
                <option value="in">in</option>
              </select>
            </Row>
            {!canvasOk(style) && (
              <p className="fig-error">
                Each side must be between {lo} and {hi} {style.unit}, and the height between 0.2 and 5 times the width.
              </p>
            )}
          </>
        )}
        {fig.layout?.cramped && <p className="fig-error">The lettering and the margins leave no room for the slice at this size.</p>}
      </Section>

      <Section title="Panel" hint="What stands over the panel, and the space round it. Automatic margins are what the lettering needs; fixed ones keep the panels of several figures in line.">
        <Row label="letter">
          <input type="text" className="fig-num" aria-label="Panel letter" placeholder="(a)" value={words.panel} onChange={(e) => setWords({ panel: e.target.value.slice(0, 20) })} />
        </Row>
        <Check label="Title: the cut" checked={style.cutTitle} onChange={(cutTitle) => set({ cutTitle })} />
        <WordsField label="title" value={words.title} auto={fig.auto.title} onChange={(title) => setWords({ title })} />
        <Check
          label="Fixed margins"
          checked={style.margins !== null}
          onChange={(b) => {
            if (!b || !fig.layout) return set({ margins: null });
            // From what they are now, to 0.1 mm.
            const { corners, width, height } = fig.layout;
            const xs = corners.map((c) => c[0]), ys = corners.map((c) => c[1]);
            const mm = (v: number) => Math.max(0, Math.round((v / PT_PER_MM) * 10) / 10);
            set({ margins: [mm(Math.min(...xs)), mm(width - Math.max(...xs)), mm(Math.min(...ys)), mm(height - Math.max(...ys))] });
          }}
        />
        {style.margins && (
          <p className="fig-sub fig-group">Margins in mm</p>
        )}
        {style.margins && (
          <div className="fig-four">
            {SIDES.map((side, i) => (
              <label key={side}>
                <span className="fig-sub">{side}</span>
                <NumField
                  label={`${side} margin (mm)`}
                  value={style.margins![i]}
                  min={LIMITS.margin[0]}
                  max={LIMITS.margin[1]}
                  step={0.5}
                  onChange={(v) => set({ margins: style.margins!.map((m, j) => (j === i ? v : m)) as FigureStyle["margins"] })}
                />
              </label>
            ))}
          </div>
        )}
      </Section>
    </>
  );
}
