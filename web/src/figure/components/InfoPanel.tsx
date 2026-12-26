// The Info tab: what is drawn and how, in words. Nothing here changes the figure.

import { fmtLevel } from "../../components/colorScale";
import { latticeLabel } from "../../components/oblique";
import { useFigureStore } from "../../state/figureStore";
import { AXIS_NAME } from "../geometry";
import { cutText, stageLabel, type FigureModel } from "../useFigure";
import { Section } from "./controls";

export function InfoPanel({ fig }: { fig: FigureModel }) {
  const style = useFigureStore((s) => s.style);
  const names = AXIS_NAME[fig.kind], { units, plane } = fig;
  const rows: [string, string][] = [];
  if (fig.dataset) rows.push(["Source", fig.dataset.raw_name]);
  if (fig.stage) rows.push(["Volume", stageLabel(fig.stage)]);
  if (fig.shape) rows.push(["Voxels", fig.shape.join(" × ")]);
  if (fig.ranges) fig.ranges.forEach(([lo, hi], i) => rows.push([names[i], `${cutText(lo)} to ${cutText(hi)} ${units[i]}`]));
  if (fig.lattice) rows.push(["Lattice", latticeLabel(fig.lattice)]);
  if (fig.axis) rows.push(["Plane", `${fig.plane.label}, ${names[fig.plane.cut]} = ${cutText(fig.value)} ${units[plane.cut]}`]);
  rows.push(["Angle between the axes", `${Number(fig.trueAngle.toFixed(3))}°${fig.geom.angle !== fig.trueAngle && Math.abs(fig.trueAngle - 90) > 0.005 ? ", drawn at 90°" : ""}`]);
  if (fig.layout) {
    rows.push(["Scale", `${Number(((2.54 / 72) * fig.layout.scale).toPrecision(4))} cm per ${fig.kind === "hkl" ? "Å⁻¹" : fig.noCell ? `${units[plane.h]}, ${units[plane.v]}` : "Å"}`]);
    rows.push(["Colour range", `${fmtLevel(fig.lv.levels.lo)} to ${fmtLevel(fig.lv.levels.hi)}${fig.lv.isAuto ? " (Auto)" : ""}, ${fig.scale}`]);
    rows.push(["Saturation", `${Math.round(style.saturation * 100)} %`]);
  }
  return (
    <Section title="Figure" hint="What the figure shows. Nothing here changes it. The saved SVG and PDF carry the same in their description.">
      <table className="fig-table">
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <td>{k}</td>
              <td>{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}
