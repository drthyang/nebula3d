import { useEffect, useState } from "react";

/** A text field that commits on Enter or blur; Esc brings back the value. */
export function CommitInput({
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
