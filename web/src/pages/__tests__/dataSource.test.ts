// The Data card's words in the native console, and what one load does
// (pages/dataSource.ts).

import { describe, expect, it, vi } from "vitest";

import type { DataRoot, LoadedVolume, RenameReason } from "../../api/types";
import { demoText, folderText, loadedText, rootText, runLoad, type LoadState } from "../dataSource";

const OUT = "/data/processed";
const linked = (raw_name: string, loaded_from: string | null, renamed_because: RenameReason | null = null): LoadedVolume => ({
  dataset_id: "x", raw_name, loaded_from, processed_dir: OUT, renamed_because,
});
const folder = (over: Partial<DataRoot> = {}): DataRoot => ({
  data_root: "/data", raw_exists: true, processed_exists: false, n_datasets: 0, processed_dir: OUT, loose_volumes: 0, ...over,
});

describe("what a load says", () => {
  it("names the file, that it stays where it is, and where the outputs go", () => {
    expect(loadedText(linked("crystal.nxs", "/elsewhere/crystal.h5"))).toBe(
      "Loaded crystal.h5. The file stays where it is. Its outputs are written to /data/processed.",
    );
    expect(loadedText(linked("crystal.nxs", "D:\\scans\\crystal.nxs"))).toContain("Loaded crystal.nxs. ");
  });

  it("says under which name, and why the server gave it", () => {
    expect(loadedText(linked("volume_2.nxs", "/scans/45K/volume.nxs", "taken"))).toContain(
      "Loaded volume.nxs as volume_2, because this folder has a dataset of that name already. ",
    );
    expect(loadedText(linked("crystal_2.nxs", "/scans/crystal.nxs", "outputs"))).toContain(
      "as crystal_2, because this folder has outputs under that name already. ",
    );
    expect(loadedText(linked("crystal_2.nxs", "/scans/crystal.nxs", "listing"))).toContain(
      "as crystal_2, because that name would change how this folder lists another dataset. ",
    );
  });

  it("never names a file the folder does not have", () => {
    // ###.nxs is linked as volume_###: no other ### is there.
    const text = loadedText(linked("volume_###.nxs", "/scans/###.nxs", "no_id"));
    expect(text).toContain("Loaded ###.nxs as volume_###, because its name has no letter or digit");
    expect(text).not.toContain("another");
    // A server that gives no reason: the new name alone.
    expect(loadedText(linked("crystal_2.nxs", "/scans/crystal.nxs"))).toContain("Loaded crystal.nxs as crystal_2. The file");
  });

  it("does not call a file that is in raw/ itself a link", () => {
    expect(loadedText(linked("own.nxs", null))).toBe("Loaded own.nxs. Its outputs are written to /data/processed.");
  });

  it("says that the demo is simulated, and that it is in the data folder", () => {
    const text = demoText(linked("synthetic_rocksalt.nxs", null));
    expect(text).toContain("simulated, not measured data");
    expect(text).toContain("raw/synthetic_rocksalt.nxs in the data folder");
    expect(text).toContain(OUT);
  });
});

describe("what a data folder says", () => {
  it("is its datasets, when they are where they should be", () => {
    expect(folderText(folder({ n_datasets: 2 }))).toBe("2 datasets");
    expect(rootText(folder({ n_datasets: 1 }))).toBe("raw · no processed · 1 dataset");
    expect(folderText({ data_root: "/data", raw_exists: false, processed_exists: false, n_datasets: 0 })).toBe("0 datasets"); // a server that does not say
  });

  it("is more than 0 datasets when its volumes are not in raw/", () => {
    const text = folderText(folder({ loose_volumes: 3 }));
    expect(text).toContain("0 datasets: 3 volumes are directly in this folder, and none in its raw/ folder");
    expect(text).toContain("Load volume…");
    expect(text).toContain("move them into raw/");
    expect(folderText(folder({ loose_volumes: 1 }))).toContain("1 volume is directly in this folder");
    expect(rootText(folder({ raw_exists: false, loose_volumes: 3 }))).toContain("3 volumes are directly");
  });

  it("points above a raw/ folder that was entered itself", () => {
    expect(folderText(folder({ data_root: "/data/raw", loose_volumes: 2 }))).toContain("enter the folder above it");
  });
});

describe("one load", () => {
  const run = async (ask: () => Promise<LoadedVolume>, note: string | null = "what it said before") => {
    const shown: LoadState[] = [];
    const use = vi.fn(async () => undefined);
    await runLoad(ask, { waiting: "waiting", done: (v) => `done ${v.raw_name}` }, note, (s) => shown.push(s), use);
    return { shown, use };
  };

  it("uses the dataset, then says so", async () => {
    const { shown, use } = await run(async () => linked("a.nxs", null));
    expect(use).toHaveBeenCalledWith("x");
    expect(shown).toEqual([{ busy: true, note: "waiting", error: null }, { busy: false, note: "done a.nxs", error: null }]);
  });

  it("changes nothing when the window is cancelled, and shows no error", async () => {
    const { shown, use } = await run(async () => ({ dataset_id: null, raw_name: null, loaded_from: null, processed_dir: null }));
    expect(use).not.toHaveBeenCalled();
    expect(shown[shown.length - 1]).toEqual({ busy: false, note: "what it said before", error: null });
  });

  it("shows why it could not, and lets the user try again", async () => {
    const { shown, use } = await run(() => Promise.reject(new Error("No file window can open here: x.")));
    expect(use).not.toHaveBeenCalled();
    expect(shown[shown.length - 1]).toMatchObject({ busy: false, error: "No file window can open here: x." });
  });
});
