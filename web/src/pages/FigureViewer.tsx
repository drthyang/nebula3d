// Figure production: one slice of one volume as a figure for a paper or a
// slide, laid out after MOTIF: the figure with its rulers on the left, a column
// of controls in tabs (Info, Slice, Visual, Layout) on the right, and Save over
// both. The SVG shown is the SVG saved; the PNG is drawn from it, and the PDF
// from the same layout and image, in the PDF's own fonts (web/src/figure/).

import { useCallback, useId, useRef, useState } from "react";

import { EmptyState, IconAlert } from "../components/ui";
import { tabId, tabKeyTarget, tabPanelId } from "../components/tabKeys";
import { FigureStage } from "../figure/components/FigureStage";
import { InfoPanel } from "../figure/components/InfoPanel";
import { LayoutPanel } from "../figure/components/LayoutPanel";
import { NumField } from "../figure/components/controls";
import { SlicePanel } from "../figure/components/SlicePanel";
import { VisualPanel } from "../figure/components/VisualPanel";
import { download } from "../figure/download";
import { NoCellNotice } from "../components/NoCellNotice";
import { AXIS_NAME } from "../figure/geometry";
import { svgToPng } from "../figure/png";
import { canvasOk, LIMITS } from "../figure/style";
import { pngSize } from "../figure/svg";
import { cutText, stageLabel, useFigure } from "../figure/useFigure";
import { useFigureStore, type FigureTab } from "../state/figureStore";

const TABS: { id: FigureTab; label: string }[] = [
  { id: "info", label: "Info" },
  { id: "slice", label: "Slice" },
  { id: "visual", label: "Visual" },
  { id: "layout", label: "Layout" },
];

export function FigureViewer() {
  const [frame, setFrame] = useState({ w: 0, h: 0 });
  const onFrame = useCallback((s: { w: number; h: number }) => setFrame((f) => (f.w === s.w && f.h === s.h ? f : s)), []);
  const fig = useFigure(frame);
  const { tab, setTab, style, setStyle } = useFigureStore();
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const ids = useId();
  const tabRefs = useRef(new Map<FigureTab, HTMLButtonElement>());

  // Only a figure that is what the page says: the cut asked for has arrived, and the canvas can be drawn.
  const ready = fig.settled && fig.layout !== null && canvasOk(style);
  const busy = (task: () => Promise<void> | void) => {
    setNotice("");
    setSaving(true);
    void Promise.resolve()
      .then(task)
      .catch((e: unknown) => setNotice(e instanceof Error ? e.message : String(e)))
      .finally(() => setSaving(false));
  };
  const save = (how: (svg: string) => Promise<void> | void) => {
    const svg = fig.svgToSave();
    if (!svg) return setNotice("The figure could not be drawn.");
    busy(() => how(svg));
  };
  const savePdf = () => {
    const made = fig.pdfToSave();
    if (!made) return setNotice("The figure could not be drawn.");
    busy(async () => {
      const pdf = await made;
      download(new Blob([pdf.bytes], { type: "application/pdf" }), `${fig.fileName}.pdf`);
      if (pdf.missing.length) {
        setNotice(`The PDF's fonts have no ${pdf.missing.map((c) => `“${c}”`).join(" or ")}: the PDF has “?” in its place. The SVG and the PNG keep it.`);
      }
    });
  };
  const pdfTitle = `Vector figure for LaTeX or a journal, at its size on paper; the slice in it is one image. Lettering in ${fig.pdfFont}, which every PDF reader has${
    fig.pdfFont === style.fontFamily ? "" : `, for ${style.fontFamily}`
  }`;
  const px = fig.layout ? pngSize(fig.layout, style.dpi) : null;
  const names = AXIS_NAME[fig.kind];

  if (fig.stages.length === 0) {
    return (
      <div className="page-body">
        {fig.loading ? (
          <EmptyState title="Loading datasets…" />
        ) : fig.error ? (
          <EmptyState error icon={<IconAlert />} title="Backend unreachable" hint="Start the API server (nebula3d-web or uvicorn on port 8000) and reload." />
        ) : (
          <EmptyState title="No volume to make a figure from" hint="Load a volume on the Configure page, or run the pipeline to have its stages and the 3D-ΔPDF here too." />
        )}
      </div>
    );
  }

  return (
    <div className="page-body fig-page">
      <div className="fig-actions">
        <label className="fig-check" title="Leave the background of the saved figure transparent">
          <input type="checkbox" checked={style.transparent} onChange={(e) => setStyle({ transparent: e.target.checked })} />
          <span>Transparent</span>
        </label>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={!ready || saving}
          title="Vector figure, to be edited in Illustrator, Inkscape or Keynote; the slice in it is one image"
          onClick={() => save((svg) => download(new Blob([svg], { type: "image/svg+xml" }), `${fig.fileName}.svg`))}
        >
          Save SVG
        </button>
        <button type="button" className="btn btn-ghost btn-sm" disabled={!ready || saving} title={pdfTitle} onClick={savePdf}>
          Save PDF
        </button>
        <span className="fig-joined">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!ready || saving}
            title="Image made from the same SVG, at the size on paper and the dpi given"
            onClick={() => save(async (svg) => download(await svgToPng(svg, px![0], px![1], style.dpi, style.transparent ? undefined : "#ffffff"), `${fig.fileName}.png`))}
          >
            Save PNG
          </button>
          <NumField label="Resolution of the PNG (dots per inch)" value={style.dpi} min={LIMITS.dpi[0]} max={LIMITS.dpi[1]} step={50} onChange={(dpi) => setStyle({ dpi })} />
          <span className="fig-unit">dpi{px && <span className="fig-px"> ({px[0]} × {px[1]} px)</span>}</span>
        </span>
      </div>
      {(notice || fig.error) && (
        <div className="fig-notice" role="alert">
          {notice || fig.error}
          {notice && <button type="button" className="fig-plain" title="Dismiss" aria-label="Dismiss" onClick={() => setNotice("")}>×</button>}
        </div>
      )}
      {fig.noCell && <NoCellNotice />}
      <div className="fig-work">
        <section className="fig-stage" aria-label="The figure">
          <div className="fig-stage-head">
            <b>{fig.dataset?.stem ?? ""}</b>
            <span>
              {fig.stage ? stageLabel(fig.stage) : ""}
              {fig.axis ? ` · ${names[fig.plane.cut]} = ${cutText(fig.value)} ${fig.units[fig.plane.cut]}` : ""}
            </span>
          </div>
          <FigureStage fig={fig} onFrame={onFrame} />
        </section>
        <aside className="fig-side" aria-label="The figure's settings">
          <div className="fig-tabs" role="tablist" aria-label="Settings">
            {TABS.map((t, i) => (
              <button
                key={t.id}
                ref={(el) => {
                  if (el) tabRefs.current.set(t.id, el);
                  else tabRefs.current.delete(t.id);
                }}
                type="button"
                role="tab"
                id={tabId(ids, t.id)}
                aria-selected={tab === t.id}
                aria-controls={tabPanelId(ids)}
                tabIndex={tab === t.id ? 0 : -1}
                className={tab === t.id ? "on" : ""}
                onClick={() => setTab(t.id)}
                onKeyDown={(e) => {
                  const j = tabKeyTarget(e.key, i, TABS.length);
                  if (j === null) return;
                  e.preventDefault();
                  setTab(TABS[j].id);
                  tabRefs.current.get(TABS[j].id)?.focus();
                }}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div className="fig-tab-body" role="tabpanel" id={tabPanelId(ids)} aria-labelledby={tabId(ids, tab)}>
            {tab === "info" && <InfoPanel fig={fig} />}
            {tab === "slice" && <SlicePanel fig={fig} />}
            {tab === "visual" && <VisualPanel fig={fig} />}
            {tab === "layout" && <LayoutPanel fig={fig} />}
          </div>
        </aside>
      </div>
    </div>
  );
}
