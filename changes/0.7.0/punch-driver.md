- **Tidy-up: one driver for the Bragg punch.** The punch's steps (detect
  the peaks, punch their centres, punch the direct beam, share over the
  symmetry, sweep the tails) were written twice: in the pipeline's punch
  stage, which drove the remover through fourteen of its private members,
  and in `BraggRemover.build_mask`, which the example scripts and
  `bragg_mask` use. They are written once now, in `BraggRemover.punch`,
  which returns the keep-mask with what it found (`PunchResult`: the
  detection's peaks and reports, the voxels the symmetry sharing added,
  the tail sweep's record, and what the record of the peaks takes from the
  remover); `build_mask` returns its keep-mask, and `BraggRemover.detect`
  is the first step alone. The stage reads that result and writes its log
  lines as each step ends, through a `PunchLog`. `run_pipeline` takes the
  punch's output from `punch_bragg_output` and hands the punch record to
  the backfill itself, instead of attributes left on the volume
  (`punch_bragg` still attaches them, for its callers). Nothing computed,
  written, recorded or logged changes: the same-bits gate is identical
  after each step, and the log lines are the same, in the same order, at
  the same moments.
