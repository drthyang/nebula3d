- **Faster: the in-browser console writes its working files with LZF instead of
  gzip.** Between the stages, a run in the browser spent a large part of its
  time compressing the stage outputs and the 3D-ΔPDF with gzip. They are now
  stored with h5py's LZF filter and the byte shuffle, which writes several times
  faster, so a run on a large volume finishes noticeably sooner.
  - The results are the same, value for value: every dataset, attribute and side
    file of a run equals what the gzip files held. Only how the files are stored
    in the tab's memory changes.
  - The files are a little larger, so the tab holds a little more memory during
    and after a run (on the demo, 175 MB of files against 126 MB). The size gate
    admits the same volumes. The phone and tablet budget's margin for a Mantid
    input is now slightly smaller than that input adds (`docs/web.md`).
  - Outputs larger than the cap kept in memory are not set aside before a fix in
    auto mode; LZF files reach that cap at a somewhat smaller volume, and such a
    fix runs the pipeline again, as it always did above the cap.
  - **Download ΔPDF** (Consistency page) still gives a gzip file, which Mantid
    and every HDF5 reader open: LZF is h5py's own filter and stays inside the
    browser.
  - Native runs are unchanged: their working files carry no filter, as before.
