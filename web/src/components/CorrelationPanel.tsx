// The correlation-length panel of the 3D-ΔPDF page: how far the correlations
// reach, from how fast the ΔPDF's features at lattice translations fade
// (nebula3d.analysis.correlation_length; docs/algorithms/correlation_length.md).
// Its fields are the sample's (state/correlationStore.ts); the fit runs on the
// server or in the in-browser engine each time a field is committed, and the
// panel shows the lengths, what to keep in mind reading them, and the decay.

import { useEffect, useMemo, useState } from "react";

import { useBraggProfile, useCorrelationLengths } from "../api/hooks";
import type { CorrelationFit, Lattice } from "../api/types";
import {
  alongAxes,
  ceilingWhy,
  correlationRequest,
  DECAY_FORMS,
  decadeTicks,
  decayPoints,
  decayScales,
  envelopeAt,
  fitNotes,
  fmtLength,
  FORM_WORDS,
  rangeText,
  typedCell,
  typedFor,
  uvwText,
  type DecayPoint,
  type TypedCell,
} from "../correlation/fit";
import { useCorrelationStore } from "../state/correlationStore";
import { LAUE_PRESETS } from "../state/laue";
import { CENTERINGS, type Centering } from "../structure/symops";
import { NO_CELL_CORRELATION } from "./lengthUnit";
import { Switch } from "./ui";

const CENTERING_WORDS: Record<Centering, string> = {
  P: "P · lattice vectors",
  A: "A · and (0 ½ ½)",
  B: "B · and (½ 0 ½)",
  C: "C · and (½ ½ 0)",
  I: "I · and (½ ½ ½)",
  F: "F · and the three face centres",
  R: "R · and (⅔ ⅓ ⅓), (⅓ ⅔ ⅔)",
};

/** A text field that commits on Enter or blur; Esc brings back the value. */
function CommitInput({
  value,
  onCommit,
  label,
  placeholder,
  error,
  width = "14ch",
}: {
  value: string;
  onCommit: (v: string) => void;
  label: string;
  placeholder?: string;
  error?: string;
  width?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => setDraft(null), [value]);
  const commit = () => {
    if (draft !== null && draft.trim() !== value) onCommit(draft.trim());
    else setDraft(null);
  };
  return (
    <input
      type="text"
      className={`corr-input${error ? " invalid" : ""}`}
      style={{ width }}
      aria-label={label}
      aria-invalid={error ? true : undefined}
      title={error}
      placeholder={placeholder}
      spellCheck={false}
      value={draft ?? value}
      onChange={(e) => setDraft(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
        else if (e.key === "Escape") setDraft(null);
      }}
      onBlur={commit}
    />
  );
}

const fmtCell = (v: number) => Number(v.toFixed(4)).toString();

export function CorrelationPanel({
  volumeId,
  datasetId,
  lattice,
  noCell,
  structureCentering,
  onClose,
}: {
  volumeId: string | undefined;
  datasetId: string | undefined;
  lattice: Lattice | undefined;
  noCell: boolean; // the ΔPDF is in units of a, b, c
  structureCentering: Centering | null; // of the structure drawn on the page, if any
  onClose: () => void;
}) {
  const k = useCorrelationStore((s) => s.k);
  const resolution = useCorrelationStore((s) => s.resolution);
  const rMax = useCorrelationStore((s) => s.rMax);
  const centering = useCorrelationStore((s) => s.centering);
  const symmetry = useCorrelationStore((s) => s.symmetry);
  const lat = useCorrelationStore((s) => s.lat);
  const form = useCorrelationStore((s) => s.form);
  const isotropic = useCorrelationStore((s) => s.isotropic);
  const edit = useCorrelationStore((s) => s.edit);

  const { request, errors } = useMemo(
    () => correlationRequest({ k, resolution, rMax, centering, symmetry, lat, form, isotropic }, structureCentering),
    [k, resolution, rMax, centering, symmetry, lat, form, isotropic, structureCentering],
  );
  const q = useCorrelationLengths(volumeId, request);
  const answer = q.data;
  const fit = answer?.fit ?? null;

  // The run's declared modulation, offered for k while the field is blank.
  const declared = useBraggProfile(datasetId).data?.modulation?.declared?.k;
  const declaredK = useMemo(
    () => (Array.isArray(declared) ? declared.filter((v) => Array.isArray(v) && v.length === 3).map((v) => v.join(" ")) : []),
    [declared],
  );

  const own: (number | null)[] = [lattice?.a ?? null, lattice?.b ?? null, lattice?.c ?? null];
  // Lengths typed for a ΔPDF without a cell, until all three are there.
  const [typed, setTyped] = useState<TypedCell>({ volumeId, cell: [null, null, null] });
  const soFar = typedFor(typed, volumeId);
  const cell = lat ?? (noCell ? [...soFar] : own);
  const clearCell = () => {
    setTyped({ volumeId, cell: [null, null, null] });
    edit({ lat: null });
  };
  const setLength = (i: number, text: string) => {
    const next = typedCell(cell, i, text);
    if (!next) return;
    if (!next.whole) {
      setTyped({ volumeId, cell: next.cell });
      return;
    }
    const same = next.whole.every((c, j) => own[j] !== null && Math.abs(c - own[j]!) < 1e-9);
    setTyped({ volumeId, cell: [null, null, null] });
    edit({ lat: same ? null : next.whole });
  };

  return (
    <section className="struct-panel corr-panel" aria-label="Correlation lengths">
      <div className="struct-head">
        <span className="struct-title">Correlation lengths</span>
        <span className="struct-sub">
          {fit ? (
            <>
              <b>{fit.n_features}</b> of {fit.n_values} values reach {fit.min_sigma}σ · {fit.grouped_by}
            </>
          ) : (
            "How far the correlations reach, from how fast the features at lattice translations fade."
          )}
        </span>
        <span className="ws-spacer" />
        {q.isFetching && <span className="spin" aria-label="Fitting" />}
        <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close correlation lengths">
          Close
        </button>
      </div>

      {q.isError && <div className="struct-note err">{(q.error as Error).message}</div>}
      {answer?.refused && <div className="struct-note warn">{answer.refused}</div>}
      {Object.values(errors).map((e) => (
        <div key={e} className="struct-note err">{e}</div>
      ))}

      <div className="corr-body">
        <div className="corr-inputs">
          <label className="field">
            <span className="field-label">Vectors fitted</span>
            <select
              aria-label="Vectors fitted"
              value={centering ?? structureCentering ?? "P"}
              onChange={(e) => edit({ centering: e.target.value as Centering })}
            >
              {CENTERINGS.map((c) => (
                <option key={c} value={c}>{CENTERING_WORDS[c]}</option>
              ))}
            </select>
          </label>
          <div className="field">
            <span className="field-label">Symmetry</span>
            <select aria-label="Symmetry" value={symmetry ?? ""} onChange={(e) => edit({ symmetry: e.target.value || null })}>
              <option value="">as the dataset declares</option>
              {LAUE_PRESETS.map(([name]) => (
                <option key={name} value={name}>{name === "1" ? "1 · inversion only" : name}</option>
              ))}
            </select>
            <span className="struct-hint">
              The point group the data were symmetrised with: a vector's images are read as one value, and the
              lengths keep the symmetry.
            </span>
          </div>
          <div className="field">
            <span className="field-label">Propagation vector k (r.l.u.)</span>
            <div className="corr-row">
              <CommitInput label="Propagation vector k" width="24ch" value={k} placeholder="none" error={errors.k} onCommit={(v) => edit({ k: v })} />
              {!k &&
                declaredK.map((d) => (
                  <button key={d} type="button" className="btn btn-ghost btn-sm" title="The modulation this run declared" onClick={() => edit({ k: d })}>
                    Use {d}
                  </button>
                ))}
            </div>
            <span className="struct-hint">
              The correlation's sign pattern, cos 2π k·r. Fractions are read (1/3 0 0). Without it the signs are left to the scatter.
            </span>
          </div>
          <div className="field">
            <span className="field-label">Resolution FWHM (Å⁻¹)</span>
            <CommitInput
              label="Resolution FWHM"
              width="24ch"
              value={resolution}
              placeholder="none"
              error={errors.resolution}
              onCommit={(v) => edit({ resolution: v })}
            />
            <span className="struct-hint">
              The width of a sharp Bragg peak in this volume: one value, or three, each the FWHM on a straight cut
              through its centre along a*, b*, c* (not the Bragg page's extents), equal along equivalent axes. Without
              it the lengths read short. On rhombohedral, monoclinic and triclinic cells, or if the peak breaks the
              cell's symmetry, three widths do not fix its shape: the fit assumes one.
            </span>
          </div>
          <div className="field">
            <span className="field-label">Cell a, b, c (Å)</span>
            <div className="corr-row">
              {cell.map((c, i) => (
                <CommitInput
                  key={i}
                  label={`Cell length ${"abc"[i]}`}
                  width="10ch"
                  value={c === null ? "" : fmtCell(c)}
                  onCommit={(v) => setLength(i, v)}
                />
              ))}
              {(lat || (noCell && cell.some((c) => c !== null))) && (
                <button type="button" className="btn btn-ghost btn-sm" onClick={clearCell}>
                  {noCell ? "Clear" : "ΔPDF's cell"}
                </button>
              )}
            </div>
            <span className="struct-hint">
              Where the features repeat. A cell 1 % off moves the far vectors off their features.
            </span>
            {noCell && <span className="struct-hint">{NO_CELL_CORRELATION}</span>}
          </div>
          <div className="corr-row">
            <div className="field">
              <span className="field-label" id="corr-form">Decay</span>
              <div className="segmented" role="group" aria-labelledby="corr-form">
                {DECAY_FORMS.map((f) => (
                  <button
                    key={f}
                    type="button"
                    className={f === form ? "on" : ""}
                    aria-pressed={f === form}
                    title={FORM_WORDS[f].title}
                    onClick={() => edit({ form: f })}
                  >
                    {FORM_WORDS[f].label}
                  </button>
                ))}
              </div>
            </div>
            <div className="field">
              <span className="field-label">Range (Å)</span>
              <CommitInput label="Longest vector fitted" width="9ch" value={rMax} placeholder="all" error={errors.rMax} onCommit={(v) => edit({ rMax: v })} />
            </div>
          </div>
          <Switch
            label="One length for every direction"
            title="Fit an isotropic decay: one ξ"
            checked={isotropic}
            onChange={(b) => edit({ isotropic: b })}
          />
        </div>

        {fit ? (
          <>
            <FitTable fit={fit} lat={answer!.lat} stale={q.isPlaceholderData} />
            <DecayPlot fit={fit} />
          </>
        ) : (
          !q.isError && !answer?.refused && <div className="corr-wait">{request ? "Fitting…" : "Correct the field above to fit."}</div>
        )}
      </div>
    </section>
  );
}

function FitTable({ fit, lat, stale }: { fit: CorrelationFit; lat: number[]; stale: boolean }) {
  const notes = fitNotes(fit);
  const one = fit.free_components === 1;
  const rows = one
    ? [{ name: "every direction", xi: fit.xi[0], low: fit.xi_low[0], high: fit.xi_high[0] }]
    : (["a", "b", "c"] as const).map((name, i) => ({
        name: `along ${name}`,
        xi: fit.xi_axes[i],
        low: fit.xi_axes_low[i],
        high: fit.xi_axes_high[i],
      }));
  return (
    <div className={`corr-result${stale ? " stale" : ""}`}>
      <table className="corr-table">
        <thead>
          <tr>
            <th scope="col">ξ</th>
            <th scope="col" className="num">Å</th>
            <th scope="col" className="num" title={`The 16th to 84th percentile over ${fit.n_boot} bootstrap fits`}>
              16–84 %
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name}>
              <th scope="row">{r.name}</th>
              <td className="num corr-xi">{fmtLength(r.xi)}</td>
              <td className="num">{rangeText(r.low, r.high)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!one && !alongAxes(fit) && (
        <div className="struct-sub">
          Principal lengths:{" "}
          {fit.xi.map((x, i) => `${fmtLength(x)} Å along ${uvwText(fit.directions_uvw[i])}`).join(" · ")}
        </div>
      )}
      {notes.map((n) => (
        <div key={n.text} className={`struct-note${n.tone === "warn" ? " warn" : ""}`}>{n.text}</div>
      ))}
      <dl className="corr-facts">
        <dt title="A ξ at or above this is not distinguished from no decay">Ceiling</dt>
        <dd title={ceilingWhy(fit)}>
          {fmtLength(fit.ceiling)} Å <span className="muted">({fit.ceiling_from})</span>
        </dd>
        <dt title="The share of the envelope that is spread from feature to feature: 0 every feature on the envelope, 1 sizes spread about zero">
          Scatter
        </dt>
        <dd>{fit.scatter.toFixed(2)}</dd>
        <dt title="The size that does not decay inside the volume">Plateau</dt>
        <dd>{fit.plateau.toFixed(2)}σ</dd>
        {fit.pattern_agreement !== null && (
          <>
            <dt title="The share of the features whose sign is the pattern's: near 100 % when k is right, near 50 % when it is not the pattern">
              Signs as k
            </dt>
            <dd>{Math.round(fit.pattern_agreement * 100)} %</dd>
          </>
        )}
        <dt title="The vectors fitted, from the nearest to the farthest">Vectors</dt>
        <dd>
          {fmtLength(fit.r_nearest)} – {fmtLength(fit.r_range)} Å
        </dd>
        <dt title="The cell lengths the vectors were placed at">Cell</dt>
        <dd>{lat.map(fmtCell).join(", ")} Å</dd>
      </dl>
    </div>
  );
}

/* -------------------------------------------------------------- the decay plot */

const W = 380;
const H = 250;
const M = { left: 44, right: 10, top: 10, bottom: 34 };

/** Whole-number ticks from 0 to `max`, about five of them. */
function linearTicks(max: number): number[] {
  const raw = max / 5;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? mag * 10;
  const out: number[] = [];
  for (let v = 0; v <= max + 1e-9; v += step) out.push(Number(v.toPrecision(6)));
  return out;
}

const fmtTick = (v: number) => (v >= 1 ? String(v) : v.toPrecision(1));

function DecayPlot({ fit }: { fit: CorrelationFit }) {
  const points = useMemo(() => decayPoints(fit), [fit]);
  const { rhoMax, top, floor } = useMemo(() => decayScales(fit, points), [fit, points]);
  const [hover, setHover] = useState<DecayPoint | null>(null);
  useEffect(() => setHover(null), [fit]);

  const xMax = rhoMax * 1.03;
  const px = (rho: number) => M.left + (rho / xMax) * (W - M.left - M.right);
  const span = Math.log10(top / floor);
  const py = (size: number) => H - M.bottom - (Math.log10(Math.max(size, floor) / floor) / span) * (H - M.top - M.bottom);

  const curve = useMemo(() => {
    const first = points.reduce((m, p) => Math.min(m, p.rho), Infinity);
    if (!Number.isFinite(first)) return "";
    const n = 80;
    const from = Math.max(first * 0.6, xMax / 400);
    return Array.from({ length: n + 1 }, (_, i) => {
      const rho = from + ((xMax - from) * i) / n;
      return `${i ? "L" : "M"}${px(rho).toFixed(1)},${py(Math.min(envelopeAt(fit, rho), top)).toFixed(1)}`;
    }).join(" ");
    // px and py are fixed by the scales below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fit, points, xMax, top, floor]);

  const corrected = fit.modulation !== null || fit.resolution_fwhm !== null;
  const yLabel = corrected ? "|ΔPDF| / (|c|·E)  (σ)" : "|ΔPDF|  (σ)";
  const nearest = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    const y = ((e.clientY - box.top) / box.height) * H;
    let best: DecayPoint | null = null;
    let d2 = 14 * 14;
    for (const p of points) {
      const d = (px(p.rho) - x) ** 2 + (py(p.size) - y) ** 2;
      // A feature wins over a value below the threshold at the same spot.
      if (d < d2 || (d === d2 && p.feature)) {
        d2 = d;
        best = p;
      }
    }
    setHover(best);
  };

  return (
    <figure className="corr-plot">
      <figcaption className="corr-legend">
        <span className="corr-key"><i className="corr-dot feature" />at or above {fit.min_sigma}σ</span>
        <span className="corr-key"><i className="corr-dot" />below</span>
        <span className="corr-key"><i className="corr-line" />fitted envelope</span>
        {fit.n_points > fit.points.rho.length && (
          <span className="muted" title="Every feature is drawn; the values below the threshold are thinned">
            {fit.points.rho.length} of {fit.n_points} values drawn
          </span>
        )}
      </figcaption>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`The decay of ${fit.n_features} features with distance, and the fitted envelope`}
        onPointerMove={nearest}
        onPointerLeave={() => setHover(null)}
      >
        {decadeTicks(floor, top).map((v) => (
          <g key={v}>
            <line className="corr-grid" x1={M.left} x2={W - M.right} y1={py(v)} y2={py(v)} />
            <text className="corr-tick" x={M.left - 6} y={py(v)} textAnchor="end" dominantBaseline="middle">{fmtTick(v)}</text>
          </g>
        ))}
        {linearTicks(rhoMax).map((v) => (
          <text key={v} className="corr-tick" x={px(v)} y={H - M.bottom + 14} textAnchor="middle">{v}</text>
        ))}
        <line className="corr-axis" x1={M.left} x2={W - M.right} y1={H - M.bottom} y2={H - M.bottom} />
        <text className="corr-label" x={(M.left + W - M.right) / 2} y={H - 4} textAnchor="middle">
          ρ: distance in correlation lengths along its own direction
        </text>
        <text className="corr-label" transform={`translate(11 ${(M.top + H - M.bottom) / 2}) rotate(-90)`} textAnchor="middle">
          {yLabel}
        </text>
        {points.map((p, i) => (
          <circle key={i} className={p.feature ? "corr-pt feature" : "corr-pt"} cx={px(p.rho)} cy={py(p.size)} r={p.feature ? 3 : 1.4} />
        ))}
        <path className="corr-curve" d={curve} />
        {hover && <circle className="corr-hover" cx={px(hover.rho)} cy={py(hover.size)} r={5.5} />}
      </svg>
      <div className="corr-readout" aria-live="polite">
        {hover ? (
          <>
            <b>|r| {fmtLength(hover.r)} Å</b>
            <span>ρ {hover.rho.toFixed(2)}</span>
            <span>ΔPDF {hover.value.toFixed(1)}σ</span>
            {corrected && <span>corrected {hover.size.toFixed(1)}σ</span>}
            <span>envelope {envelopeAt(fit, hover.rho).toFixed(1)}σ</span>
          </>
        ) : (
          <span className="muted">Each point is one independent value: a vector and its symmetry images. Point at one to read it.</span>
        )}
      </div>
    </figure>
  );
}
