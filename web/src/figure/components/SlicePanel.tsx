// The Slice tab: which volume, which cut of it, and the region the figure shows.

import { datasetName } from "../../api/datasetName";
import { openingHalf, viewSizeText } from "../../components/lengthUnit";
import { useFigureStore } from "../../state/figureStore";
import { AXIS_NAME, isOblique, PLANES, type FrameKind, type Region } from "../geometry";
import { cutIndex, stageLabel, type FigureModel } from "../useFigure";
import { Check, Choice, NumField, Row, Section } from "./controls";

export function SlicePanel({ fig }: { fig: FigureModel }) {
  const st = useFigureStore();
  const { kind, plane, axis, value, region, geom, style } = { ...fig, style: st.style };
  const names = AXIS_NAME[kind];
  const [unitH, unitV, unitCut] = [plane.h, plane.v, plane.cut].map((a) => fig.units[a]);
  const interp = kind === "hkl" && st.interp;
  const idx = axis ? cutIndex(axis, value) : 0;
  const setCut = (v: number) => st.setCut(fig.cutKey, v);
  const setSide = (side: keyof Region, v: number) => {
    if (!region) return;
    const next = { ...region, [side]: v };
    if (next.x1 > next.x0 && next.y1 > next.y0) st.setRegion(fig.regionKey, next);
  };
  const spanX = region ? region.x1 - region.x0 : 1, spanY = region ? region.y1 - region.y0 : 1;
  return (
    <>
      <Section title="Volume" hint="The volume the figure is made from: a stage of the dataset open in the sidebar, or its 3D-ΔPDF. Switching the dataset or the volume keeps the look; each keeps its own cut, region and colour range.">
        <Row label="dataset">
          <span className="fig-value">{fig.dataset ? datasetName(fig.dataset) : "—"}</span>
        </Row>
        <Row label="volume">
          <select className="fig-grow" aria-label="Volume" value={fig.stage?.name ?? ""} onChange={(e) => st.setStage(e.target.value)}>
            {fig.stages.map((s) => (
              <option key={s.name} value={s.name}>
                {stageLabel(s)}
              </option>
            ))}
          </select>
        </Row>
        {fig.shape && (
          <p className="fig-sub">
            {fig.shape.join(" × ")} voxels, {kind === "hkl" ? "reciprocal space" : "real space"}
          </p>
        )}
      </Section>

      <Section title="Slice" hint="The plane drawn and where it cuts the third axis. The position goes to the nearest plane of the grid; a reciprocal volume can also be cut between two of its planes, interpolated (a masked voxel takes the other plane's value). Swap axes exchanges the horizontal and the vertical one.">
        <Row label="plane">
          <Choice
            label="Plane"
            options={PLANES[kind].map((p) => ({ id: p.id, label: p.label, title: `The ${p.label} plane, cut along ${names[p.cut]}` }))}
            value={st.plane[kind]}
            onChange={(p) => st.setPlane(kind, p)}
          />
        </Row>
        <Row label={`${names[plane.cut]} =`}>
          <NumField
            label={`Position along ${names[plane.cut]} (${unitCut})`}
            value={value}
            min={axis?.min}
            max={axis?.max}
            step={axis?.step ? Number(axis.step.toPrecision(4)) : 1}
            disabled={!axis}
            onChange={setCut}
          />
          <span className="fig-unit">{unitCut}</span>
          <span className="fig-steps">
            <button type="button" className="fig-btn" disabled={!axis || idx <= 0} title="The plane before ( [ )" aria-label="The plane before" onClick={() => axis && setCut(axis.min + (idx - 1) * axis.step)}>‹</button>
            <button type="button" className="fig-btn" disabled={!axis || axis.min > 0 || axis.max < 0} title="The plane through the origin" aria-label="The plane through the origin" onClick={() => setCut(0)}>0</button>
            <button type="button" className="fig-btn" disabled={!axis || idx >= (axis?.n ?? 1) - 1} title="The plane after ( ] )" aria-label="The plane after" onClick={() => axis && setCut(axis.min + (idx + 1) * axis.step)}>›</button>
          </span>
        </Row>
        <div className="fig-row fig-row--slider">
          <input
            type="range"
            aria-label={`Position along ${names[plane.cut]}`}
            min={0}
            max={axis ? axis.n - 1 : 0}
            value={idx}
            disabled={!axis}
            style={{ "--p": `${axis && axis.n > 1 ? (idx / (axis.n - 1)) * 100 : 0}%` } as React.CSSProperties}
            onChange={(e) => axis && setCut(axis.min + Number(e.target.value) * axis.step)}
          />
          <span className="fig-unit">
            {axis ? `${idx + 1} of ${axis.n}` : "—"}
          </span>
        </div>
        {kind === "hkl" && <Check label="Interpolate between planes" title="Cut exactly where the position says (L = 0.3333, say), between the two grid planes beside it" checked={interp} onChange={st.setInterp} />}
        <Check label="Swap axes" title="Exchange the horizontal and the vertical axis" checked={st.swap} onChange={st.setSwap} />
      </Section>

      <Section title="Region shown" hint="What the figure shows, along the two axes; drag, zoom or box on the figure to set it by hand. On an oblique cell the frame is either the cell's own parallelogram, with ticks along both axes, or an upright rectangle, whose width is read along the middle of its height.">
        <Row label={names[plane.h]}>
          <NumField label={`${names[plane.h]} from (${unitH})`} value={region?.x0 ?? 0} digits={3} step={Number((spanX / 20).toPrecision(1))} disabled={!region} onChange={(v) => setSide("x0", v)} />
          <span className="fig-unit">to</span>
          <NumField label={`${names[plane.h]} to (${unitH})`} value={region?.x1 ?? 0} digits={3} step={Number((spanX / 20).toPrecision(1))} disabled={!region} onChange={(v) => setSide("x1", v)} />
          <span className="fig-unit">{unitH}</span>
        </Row>
        <Row label={names[plane.v]}>
          <NumField label={`${names[plane.v]} from (${unitV})`} value={region?.y0 ?? 0} digits={3} step={Number((spanY / 20).toPrecision(1))} disabled={!region} onChange={(v) => setSide("y0", v)} />
          <span className="fig-unit">to</span>
          <NumField label={`${names[plane.v]} to (${unitV})`} value={region?.y1 ?? 0} digits={3} step={Number((spanY / 20).toPrecision(1))} disabled={!region} onChange={(v) => setSide("y1", v)} />
          <span className="fig-unit">{unitV}</span>
        </Row>
        <Row label="">
          <button type="button" className="fig-btn" disabled={!st.regions[fig.regionKey]} onClick={() => fig.setRegion(null)}>
            Fit
          </button>
          {kind === "delta_pdf" && fig.slice && (
            <button
              type="button"
              className="fig-btn"
              title={`The whole section, past the ${fig.noCell ? viewSizeText(openingHalf(true), unitH, unitV) : "±40 Å"} the views open at`}
              onClick={() => {
                const { x_axis, y_axis } = fig.slice!.header;
                fig.setRegion({ x0: x_axis[0], x1: x_axis[x_axis.length - 1], y0: y_axis[0], y1: y_axis[y_axis.length - 1] });
              }}
            >
              Whole section
            </button>
          )}
        </Row>
        {Math.abs(fig.trueAngle - 90) > 0.005 && (
          <Check
            label={`Axes at their true angle (${Number(fig.trueAngle.toFixed(2))}°)`}
            title="Off: drawn at a right angle, as the reciprocal views draw them"
            checked={style.trueAngle}
            onChange={(trueAngle) => st.setStyle({ trueAngle })}
          />
        )}
        {isOblique(geom) && (
          <Row label="frame">
            <Choice<FrameKind>
              label="Frame"
              options={[
                { id: "cell", label: "Cell axes", title: "A parallelogram along the two axes" },
                { id: "rect", label: "Rectangle", title: "An upright rectangle" },
              ]}
              value={style.frame}
              onChange={(frame) => st.setStyle({ frame })}
            />
          </Row>
        )}
      </Section>
    </>
  );
}
