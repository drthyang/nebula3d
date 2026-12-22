// The words of the Configure page's Data card in the native console: what a
// load did, where its outputs go, and a data folder whose volumes are not where
// the console looks (server/loaded.py). The in-browser build has its own.

import type { DataRoot, LoadedVolume, RenameReason } from "../api/types";
import { datasetCount } from "./configSections";

const fileName = (path: string): string => path.split(/[\\/]/).filter(Boolean).pop() ?? path;

/** Under the buttons before anything is loaded. */
export const LOAD_HINT =
  "Load volume… opens a .nxs, .h5 or .hdf5 file from anywhere on this computer. The file is not copied: the data folder gets a link to it in raw/, and its outputs in processed/. Use demo writes a simulated volume to that raw/ (about 45 MB).";

/** While the file window is open. The page cannot see it, and it can open behind the browser. */
export const WINDOW_OPEN = "Choose a volume in the file window. If you do not see it, look behind this one.";

/** Why a load took another name than the file's, as the server says it. */
const RENAMED_BECAUSE: Record<RenameReason, string> = {
  taken: "this folder has a dataset of that name already",
  outputs: "this folder has outputs under that name already",
  listing: "that name would change how this folder lists another dataset",
  no_id: "a dataset's id takes only the letters A–Z and a–z and the digits 0–9, and its name has none",
};

/** What Load volume… did. */
export function loadedText(v: LoadedVolume): string {
  const outputs = `Its outputs are written to ${v.processed_dir}.`;
  if (!v.loaded_from) return `Loaded ${v.raw_name}. ${outputs}`;
  const stem = (name: string) => name.replace(/\.[^.]*$/, "");
  const renamed = v.raw_name && stem(v.raw_name) !== stem(fileName(v.loaded_from));
  let why = v.renamed_because ? `, because ${RENAMED_BECAUSE[v.renamed_because]}` : "";
  // "no_id" is why volume_ goes before the name; a number after it means that
  // name, the first one tried (server/loaded.py _names), was not free.
  const first = `volume_${stem(fileName(v.loaded_from))}`;
  if (v.renamed_because === "no_id" && v.raw_name && stem(v.raw_name) !== first) {
    why += `, and ${first} is not free in this folder`;
  }
  const as = renamed ? ` as ${stem(v.raw_name!)}${why}` : "";
  return `Loaded ${fileName(v.loaded_from)}${as}. The file stays where it is. ${outputs}`;
}

/** What Use demo did. */
export const demoText = (v: LoadedVolume): string =>
  `Loaded the synthetic demo volume (simulated, not measured data). It is raw/${v.raw_name} in the data folder. Its outputs are written to ${v.processed_dir}.`;

/** A data folder after it was chosen: its datasets, and when its volumes are not in raw/, that. */
export function folderText(root: DataRoot): string {
  const n = root.loose_volumes ?? 0;
  if (!n) return datasetCount(root.n_datasets);
  const [volumes, are, them] = n === 1 ? ["1 volume", "is", "it"] : [`${n} volumes`, "are", "them"];
  const where = `${volumes} ${are} directly in this folder, and none in its raw/ folder, where the console looks.`;
  const fix =
    fileName(root.data_root) === "raw"
      ? "If this is a data folder's raw/, enter the folder above it."
      : `Open one with Load volume…, or move ${them} into raw/.`;
  return `${datasetCount(root.n_datasets)}: ${where} ${fix}`;
}

/** The data folder's state as the page opens. */
export const rootText = (root: DataRoot): string =>
  `${root.raw_exists ? "raw" : "no raw"} · ${root.processed_exists ? "processed" : "no processed"} · ${folderText(root)}`;

/** What the volume field shows of a load. */
export interface LoadState {
  busy: boolean;
  note: string | null;
  error: string | null;
}

/**
 * One load: *ask* the server, then *select* the dataset it gave. What the
 * field shows goes to *show*; a window the user cancels leaves *note*, what it
 * showed before, and no error.
 */
export async function runLoad(
  ask: () => Promise<LoadedVolume>,
  words: { waiting: string; done: (v: LoadedVolume) => string },
  note: string | null,
  show: (s: LoadState) => void,
  select: (datasetId: string) => Promise<void>,
): Promise<void> {
  show({ busy: true, note: words.waiting, error: null });
  try {
    const got = await ask();
    if (got.dataset_id) await select(got.dataset_id);
    show({ busy: false, note: got.dataset_id ? words.done(got) : note, error: null });
  } catch (e) {
    show({ busy: false, note, error: (e as Error).message });
  }
}
