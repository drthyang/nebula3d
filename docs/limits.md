# Known limits

## Choosing steps in a script or the API

Run every enabled step from the earliest one you changed or switched on.
The **Run** button and NEBULA Pilot’s pipeline command include every enabled step.

- If you leave a gap between selected steps, the first step after the gap
  can read an old output from the last enabled step you skipped.
- If you switch the punch back on but start after backfill, the run can still
  use a backfill made with the punch off.
- With no 3D-ΔPDF on disk, the consistency check alone can keep an old result
  or compute a 3D-ΔPDF in memory without saving it. Run the transform and
  check together.
- Keep the standard output names. When backfill reads a renamed punch file,
  it misses the record of which voxels were punched.

## Input files and units

- Missing planes or uneven spacing can give wrong distances in the 3D-ΔPDF.
  Keep each axis complete and evenly spaced, marking unmeasured voxels in the mask.
- Text export rounds h, k and l to four decimal places, which can merge planes
  on reload. Use HDF5 for finer grids.
- The pipeline samples the start, middle and end of a large raw file and can
  miss a same-size edit elsewhere. Use **Force** after editing the file in place.
- A finite intensity with a NaN uncertainty still counts as measured and can
  give filled voxels NaN uncertainties. Supply finite uncertainties or mask those voxels.
- Without a unit cell, |Q| is the length of (h, k, l) in reciprocal lattice
  units even where the label says Å⁻¹. Supply the cell before setting cutoffs in Å⁻¹.

## UB check and regridding

- Bragg peaks confined to one layer may leave part of the unit cell undetermined.
  Declare the known symmetry and skip UB refinement if the cell is still uncertain.
- A gap through the peaks, a second grain or an error in |Q| can bias the fitted
  cell. Check peak coverage, grain overlap and the |Q| calibration before regridding.
- With coverage mostly on one side, a shifted HKL origin can cause the regrid
  to write a false turn of 0.05° to 0.1°. Check the origin first.
- Coarse bins along even one axis can give a wrong turn. Rebin more finely
  along that axis and repeat the check.
- Even without a grid warning, peaks narrower than a voxel can give a wrong
  turn, so rebin more finely to resolve the peaks and repeat the check.

## Fill and background

- After a symmetry average, a weak peak near an axis or a mirror can look up
  to about three times as significant as it is on fine grids, hardly at all on
  coarse ones; raise Min σ if diffuse maxima there are punched.
- In Python, flattening puts measurements outside `q_range` into the first or
  last shell and subtracts the background across the volume. Leave `q_range`
  unset and use `fit_q_range` to select shells for the model fit.
- Python’s `q_shell` backfill uses whole-shell medians and can assign the first
  or last shell’s median to voxels outside the measured |Q| range. Use the
  default `laplace` fill when local structure matters.
- On an even grid, subtracting a smooth background (`subtract_smooth_bg`) can
  break mirror symmetry in the 3D-ΔPDF by about 0.2% (relative RMS difference).
  Repeat with the option off or crop to an odd grid centred on zero.
- A ring of too low intensity beside the direct beam's hole can leave a large
  error in the 3D-ΔPDF on any grid: it stays in the data as measured and can
  bias the central fill. Look at the beam's edge in the raw slices and mask the
  ring in the input. A wider `direct_beam_q_gap` does not cure it.

## Correlation length

- The fit reports one upper limit (`ceiling`) for all directions, even when
  resolution varies by direction. Treat lengths at or above it as unresolved.
- With almost noiseless data the fit can stop short of the best solution.
  Check the fitted decay against the measured feature sizes.
- If you supply three resolution widths, unequal widths on symmetry-equivalent
  axes can bias the lengths. Check the widths against the declared symmetry.

## Laue comparison

With only two or three blocks of Friedel pairs, the bootstrap can underestimate
the standard error, leading the comparison to reject the correct class.
Check the block count and seek more coverage before ruling out a class.

## Runs, tabs and files on disk

- Two simultaneous runs of one dataset can overwrite each other’s outputs.
  Wait for one to finish before starting the next.
- Tabs on the same native server share the data folder, so switching folders
  in one changes it for both. Work in one folder at a time.
- If a run omits a side file such as ring diagnostics, a locked old copy can
  remain beside the new volume. Unlock it and rerun the step with **Force**.

## NEBULA Pilot

On a grid without a plane at 0, the stage assessment, the symmetry check
and the report’s figures measure the plane nearest 0 and call it 0.

Pilot’s answer check recognises a limited set of phrases and can miss a
contradiction. Read the measurement’s own verdict before acting on the reply.
