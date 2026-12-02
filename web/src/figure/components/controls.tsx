// The small controls of the Figure page's side column, after MOTIF's: a section
// that folds and explains itself, a labelled row, and fields that apply what is
// typed as soon as it is a value.

import { useState, type ReactNode } from "react";

/** A group of controls that can be folded away; its "?" opens the longer explanation in place (by click, so by touch too). */
export function Section({ title, hint, closed = false, children }: { title: string; hint?: string; closed?: boolean; children: ReactNode }) {
  const [explain, setExplain] = useState(false);
  return (
    <details className="fig-section" open={!closed}>
      <summary>
        <span>{title}</span>
        {hint && (
          <button
            type="button"
            className={`fig-info${explain ? " on" : ""}`}
            aria-label={`About ${title}`}
            aria-expanded={explain}
            onClick={(e) => {
              e.preventDefault(); // do not fold the section
              setExplain((x) => !x);
            }}
          >
            ?
          </button>
        )}
      </summary>
      <div className="fig-section-body">
        {hint && explain && <p className="fig-explain">{hint}</p>}
        {children}
      </div>
    </details>
  );
}

/** One line: a name, its controls, and a unit or a note after them. */
export function Row({ label, title, children }: { label?: ReactNode; title?: string; children: ReactNode }) {
  return (
    <div className="fig-row" title={title}>
      {label !== undefined && <span className="fig-lab">{label}</span>}
      {children}
    </div>
  );
}

export function Check({ label, title, checked, disabled = false, onChange }: { label: ReactNode; title?: string; checked: boolean; disabled?: boolean; onChange: (b: boolean) => void }) {
  return (
    <label className="fig-check" title={title}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

// What is typed stays in the field only while it has the focus, so a value changed from elsewhere (another
// plane or dataset, a drag on the figure) always shows.
const draftOf = (e: { target: HTMLInputElement }): string | null => (document.activeElement === e.target ? e.target.value : null);

/** A number, applied while it is typed whenever it is one the setting accepts; anything else is put back on leaving. */
export function NumField({
  value, label, min, max, step = 1, digits = 4, disabled = false, onChange,
}: {
  value: number;
  label: string;
  min?: number;
  max?: number;
  step?: number;
  digits?: number; // decimals shown while it is not typed in
  disabled?: boolean;
  onChange: (v: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const ok = (text: string) => {
    const v = Number(text);
    return text.trim() !== "" && Number.isFinite(v) && (min === undefined || v >= min) && (max === undefined || v <= max) ? v : null;
  };
  return (
    <input
      type="number"
      className={`fig-num${draft !== null && ok(draft) === null ? " fig-num--bad" : ""}`}
      aria-label={label}
      title={label}
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      value={draft ?? String(Number(value.toFixed(digits)))}
      onChange={(e) => {
        setDraft(draftOf(e));
        const v = ok(e.target.value);
        if (v !== null) onChange(v);
      }}
      onBlur={() => setDraft(null)}
      onKeyDown={(e) => e.key === "Escape" && setDraft(null)}
    />
  );
}

/** A number that may be left empty: then `placeholder` says what is used. */
export function OptionalNum({
  value, label, min, max, step = 1, placeholder = "auto", onChange,
}: {
  value: number | null;
  label: string;
  min?: number;
  max?: number;
  step?: number;
  placeholder?: string;
  onChange: (v: number | null) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type="number"
      className="fig-num"
      aria-label={label}
      title={`${label}; empty: ${placeholder}`}
      min={min}
      max={max}
      step={step}
      placeholder={placeholder}
      value={draft ?? (value === null ? "" : String(Number(value.toFixed(4))))}
      onChange={(e) => {
        setDraft(draftOf(e));
        const v = Number(e.target.value);
        if (e.target.value.trim() === "") onChange(null);
        else if (Number.isFinite(v) && (min === undefined || v >= min) && (max === undefined || v <= max)) onChange(v);
      }}
      onBlur={() => setDraft(null)}
    />
  );
}

/** A slider with its number beside it. */
export function SliderRow({
  label, title, value, min, max, step, readout, disabled = false, onChange,
}: {
  label: string;
  title?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  readout: ReactNode;
  disabled?: boolean;
  onChange: (v: number) => void;
}) {
  const p = max > min ? ((value - min) / (max - min)) * 100 : 0;
  return (
    <div className="fig-row fig-row--slider" title={title}>
      <span className="fig-lab">{label}</span>
      <input
        type="range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        style={{ "--p": `${p}%` } as React.CSSProperties}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <span className="fig-unit">{readout}</span>
    </div>
  );
}

/** A colour that may be left to the page (`auto` says what it then is). */
export function ColourRow({
  label, what, value, shown, auto, onChange,
}: {
  label: string;
  what: string; // whose colour, for the field's name
  value: string | null;
  shown: string;
  auto: string;
  onChange: (c: string | null) => void;
}) {
  return (
    <Row label={label}>
      <input type="color" aria-label={`${what} colour`} value={value ?? shown} onChange={(e) => onChange(e.target.value)} />
      {value === null ? <span className="fig-sub">{auto}</span> : (
        <button type="button" className="fig-plain" title={`Back to ${auto}`} onClick={() => onChange(null)}>
          ↺
        </button>
      )}
    </Row>
  );
}

/** Words on the figure: empty or automatic, the automatic ones shown greyed. */
export function WordsField({ value, auto, label, onChange }: { value: string | null; auto: string; label: string; onChange: (v: string | null) => void }) {
  return (
    <Row label={label}>
      <input type="text" className="fig-text" aria-label={label} placeholder={auto || "none"} value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : e.target.value)} />
    </Row>
  );
}

/** One of a few choices, as joined buttons. */
export function Choice<T extends string>({
  options, value, label, onChange,
}: {
  options: readonly { id: T; label: ReactNode; title?: string }[];
  value: T;
  label: string;
  onChange: (v: T) => void;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.id} type="button" className={o.id === value ? "on" : ""} aria-pressed={o.id === value} title={o.title} onClick={() => onChange(o.id)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
