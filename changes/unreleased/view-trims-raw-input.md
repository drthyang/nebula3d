- **Fix: with every cleanup stage off, the Q–R page now shows the ΔPDF the run
  made.** The ΔPDF is then made from the raw input, and the run first leaves
  out the voxels at the edge of the measured region, which can be far too
  high. The page kept them. Its ΔPDF, its agreement numbers and the file it
  saved could be far off, and the agreement could look better than the run's.

  - **Who is affected:** ΔPDFs made with ring removal, punch, backfill and
    flatten all off (and no symmetry average), from data whose measured region
    ends inside the box, viewed with 0.4.0 to 0.7.0 while a backfilled or
    flattened file from an earlier run lay in the same folder. Without such a
    file the page did not open the dataset at all. The run's own ΔPDF and its
    saved check were right.
  - **How to recognise it:** on the page, the tooltip of the line at the top
    names your input file, not a file ending in `_flattened` or
    `_backfilled`. In a ΔPDF saved from the page, the run logs name your
    input file as `source_file` and hold no `edge_trim`. One saved now holds
    it if the ΔPDF does. If the ΔPDF records none, `window_note` says so; it
    does not when the input is measured everywhere: nothing is left out there,
    and the numbers are the run's but for rounding (such a ΔPDF is viewed in
    the input file's own precision).
  - **What to do:** open the page again, and save again any such file. If the
    ΔPDF itself is from an earlier version, run it again first. The page uses
    this version's calculation, so any ΔPDF made by an earlier one, from the
    raw input or not, can differ from the page's. The page says so only for
    a file without a unit cell.
  - The page always transforms the full grid. The ΔPDF of a run with a crop
    differs from the page's, as before.
  - The page says so when it cannot tell which edge voxels the run left out
    (the input file may have changed since, the run used a symmetry the page
    cannot identify, or the ΔPDF does not record the trim), and when the input
    file is newer than the ΔPDF. A file saved then says the same in its run
    log `window_note`. An input file or a ΔPDF replaced by another while the
    console runs is read again, also when both have the same size and date;
    an input file only if the ΔPDF records the trim.
  - A run now also notices, without a restart, that the input file was
    replaced by another of the same size and date, where the two differ in
    the parts it samples. Before, it could keep the old outputs.
  - The page now also computes in the run's precision. A run in the browser
    uses single precision, and the page took the input's own, often double:
    the numbers differed by rounding, and the input took twice the memory.
- **Fix: the Q–R page opens for a run without a backfilled or flattened
  volume.** It asked for one of the two, so a run with every cleanup stage off,
  or with the symmetry average, the ring removal or the punch alone, was not
  offered. The volume its ΔPDF was made from is enough.
