- **Fix: with every cleanup stage off, the Q–R page now shows the ΔPDF the run
  made.** The ΔPDF is then made from the raw input, and the run first leaves
  out the voxels at the edge of the measured region, which can be far too
  high. The page kept them. Its ΔPDF, its agreement numbers and the file it
  saved could be far off, and the agreement could look better than the run's.

  - **Who is affected:** ΔPDFs made with ring removal, punch, backfill and
    flatten all off (and no symmetry average), from data whose measured region
    ends inside the box, viewed with 0.4.0 to 0.7.0. The run's own ΔPDF and
    its saved check were right.
  - **How to recognise it:** on the page, the tooltip of the line at the top
    names your input file, not a file ending in `_flattened` or
    `_backfilled`. In a ΔPDF saved from the page, the run logs name your
    input file as `source_file` and hold no `edge_trim`; one saved now does.
  - **What to do:** open the page again, and save again any such file.
  - The page says so when it cannot tell which edge voxels the run left out:
    the input file has changed since, the run used a symmetry the page
    cannot identify, or the ΔPDF does not record the trim. A file saved then
    says the same in its run log `window_note`.
  - The page now also computes in the run's precision. A run in the browser
    uses single precision, and the page took the input's own, often double:
    the numbers differed by rounding, and the input took twice the memory.
