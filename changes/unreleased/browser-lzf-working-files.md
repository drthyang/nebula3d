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
    admits the same volumes. Phones and tablets keep their budget of 150 B/voxel
    and their ceiling of about 5 M voxels; the room it leaves for a Mantid input
    is now slightly smaller than that input adds, so such an input at the very
    largest phone volumes is estimated about 1% over the tab's budget
    (`docs/web.md`).
  - The memory auto mode may use to keep a run's outputs before a fix, so that
    a fix that made things worse is put back without a second run, rises from
    512 MB to 710 MB on a desktop, in step with the larger files: outputs are
    kept up to about the same volume as before (about 17 M voxels on the demo's
    sizes). Above it, such a fix runs the pipeline again, as before.
  - **Download ΔPDF** (Consistency page) still gives a gzip file, which Mantid
    and every HDF5 reader open: LZF is h5py's own filter and stays inside the
    browser.
  - Native runs are unchanged: their working files carry no filter, as before.
