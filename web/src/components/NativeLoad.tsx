// Load volume… and Use demo in the native console (the Configure page's Data
// card). The server opens the file window: a page cannot tell it where a file
// is (server/picker.py).

import type { DataRoot, Dataset } from "../api/types";
import { LOAD_HINT } from "../pages/dataSource";
import { Field } from "./ui";

export function NativeLoad({ busy, note, error, onLoad, onDemo }: {
  busy: boolean;
  note: string | null;
  error: string | null;
  onLoad: () => void;
  onDemo: () => void;
}) {
  return (
    <Field label="Volume file" grow>
      <div className="data-root-row">
        <button type="button" className="btn btn-primary" disabled={busy} onClick={onLoad}>
          {busy && <span className="spin" />}
          Load volume…
        </button>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={busy}
          title="Load a simulated volume (synthetic_rocksalt) — not measured data. It is written to the data folder: raw/synthetic_rocksalt.nxs, about 45 MB."
          onClick={onDemo}
        >
          Use demo
        </button>
      </div>
      <span className={`data-root-status${error ? " error" : ""}`} role={error ? "alert" : undefined}>
        {error ?? note ?? LOAD_HINT}
      </span>
    </Field>
  );
}

/** Where the selected dataset's volume is, when it was loaded from elsewhere, and where its outputs are written. */
export function DatasetPlaces({ dataset, root }: { dataset: Dataset | undefined; root: DataRoot | undefined }) {
  if (!dataset) return null;
  return (
    <>
      {dataset.loaded_from && <span className="dataset-meta-line">Loaded from {dataset.loaded_from}</span>}
      {root?.processed_dir && <span className="dataset-meta-line">Outputs in {root.processed_dir}</span>}
    </>
  );
}
