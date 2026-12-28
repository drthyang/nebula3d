# Regridding a dataset onto its refined UB

How the UB is refined from where the Bragg peaks sit, and how a volume is
regridded onto it, is in [UB refinement](algorithms/ub_refinement.md). This page
is the action the app and the Pilot run on a dataset: it writes the regridded
volume as a new dataset and never over a file.

`nebula3d.analysis.ub_regrid.regrid_dataset` makes the correction an action the
app can offer. It refines the UB of a dataset's raw volume as the UB check does,
regrids the volume onto it, and writes the result as a **new** file beside the
raw one, in the NeXus Viewer's layout. The server
(`POST /api/datasets/{id}/regrid`) and the browser bridge
(`webbridge.dataset_regrid_json`) call it through one helper, so they return the
same fields. In the console, the Pilot's `regrid_refined_ub` runs it on the
selected dataset when the user's latest message asks for a regrid
([NEBULA Pilot](pilot.md)).

| Raw volume | New file |
| --- | --- |
| `<stem>.nxs` | `<stem>_regridded.nxs`, or `<stem>_regridded_sym.nxs` when symmetrised |

The new file is a dataset of its own in `raw/`. Its pipeline outputs are named
after its own stem, so they never touch the original dataset's.

**The fit is the UB check's.** `check_ub` is the one refinement both use: the
same operations, the fit `auto_fit` picks, the one-layer edge trim and the
passes. The turn the regrid acts on is therefore the one `ub_check` reports.

**Without a unit cell.** A volume that records no UB matrix has no cell to
refine: the UB check says that it was not done, and the regrid is refused
(`no_cell`). Reduce the data again with the UB recorded.

### Never overwriting

- **The raw volume is only read.** The tests hash it before and after.
- **The new file stays inside the data root and off the raw file.** Its path is
  normalised first (`..` resolved), and a target outside the data root or equal
  to the raw file raises `ValueError` before anything is read.
- **An existing target is refused.** That holds for a file, and for a link,
  even one pointing nowhere. The file gets its name only when it is whole and only if the name is free, so
  one that appears while the regrid runs is refused too (in the browser and on
  FAT or exFAT drives by a look right before the move). A write that fails
  removes its own partial file.
- **The server refuses a dataset id already in use.** Another file whose name
  differs only in punctuation would share the id. Pipeline outputs left from a
  regridded dataset whose file was removed would be inherited by the new one.

The action refuses rather than picking a fresh name, which keeps it idempotent.
A second request, from a retry, a double click or a model calling its tool
twice, names the dataset the first one made. It does not fill the data root
with copies the size of the raw volume.

### When it refuses

Nothing is written, and the reason comes back as data (`code`, `reason`):

| `code` | When |
| --- | --- |
| `turn_below_noise` | The fit turns the UB by less than 0.05° (`UB_TURN`). That is the rule the UB check's reading applies (the app's `UB_TURN`): within the fit's own noise, a regrid would only resample. On synthetic crystals with the UB right, the fit reads 0.0002° to 0.0007°. |
| `origin_in_doubt` | The same peaks fitted with a shifted HKL origin beside the UB give another UB, further away than a turn by 0.1° is: they do not tell a turn from a shifted origin. Both answers are in the reason (this comes before `turn_below_noise`); check the origin in the data reduction. |
| `symmetrised_without_source` | The volume is symmetrised under its operations, so only the symmetric fit applies, and it cannot turn the UB (see "Symmetrised volumes"). The unsymmetrised volume it was made from is not beside it, or is symmetrised too. |
| `cannot_symmetrise` | Symmetrising was asked for without operations, or with operations that do not map the grid onto itself. |
| `regridded_without_source` | The volume is itself regridded, and the volume it was regridded from (its `source_file`) is not beside it (see "σ after a regrid"). |
| `target_exists` | The new file's name, or its dataset id, is in use. |
| `no_cell` | The volume, or the one it was made from, records no unit cell. |

Too few peaks to fit is an error (HTTP 422), as it is for the UB check.

### Symmetrised datasets

A symmetrised dataset keeps its operations. The file its `source_file`
attribute names, the unsymmetrised volume the NeXus Viewer made it from, is
refined (the rotation and the cell, the cell constrained by the operations) and
regridded. The result is then symmetrised under the operations, so the copies of
each peak stack on its node instead of forming a ring.

Symmetrising an unsymmetrised dataset is optional and off by default.
Symmetrising changes the data; regridding only resamples them. It is the
pipeline's symmetry average, by the same function and the NeXus Viewer's rules
([symmetry_average.md](algorithms/symmetry_average.md)): each voxel gets the
equal-weight mean of the measured voxels among its equivalents, and σ that
mean's, √(Σσ²)/n over the n measured members whose σ is known.

### What the new file records

The `/entry` attributes record what was done:

- `source_file`: the file whose data were regridded;
- `regrid_dataset_file`: the dataset that was asked for;
- `regrid_ub_start` and `regrid_ub`: the UB before and after (`ub_matrix` holds
  the latter);
- `regrid_fit`, `regrid_turn_deg` and `regrid_turn_axis_uvw`: the turn the fit
  found, a positive angle about a real-space direction [u v w] whose sign gives
  the sense (right-handed). It is measured from the UB of the file the peaks
  were refined on. After a second regrid that can be the first one's result,
  and then it is not the turn from `regrid_ub_start` to `regrid_ub`. Files written by 0.7.0 or earlier may hold the opposite
  direction; for a file regridded once, the turn from `regrid_ub_start` to
  `regrid_ub` is the right one;
- the cell before and after, the peaks' RMS distance from their nodes before
  and after, the peaks used, the node spacing and the edge trim;
- `regrid_symmetrised`.

Only a symmetrised file declares `symmetry_ops` (and `symmetry`): the pipeline
takes a file that declares them for symmetrised (`symmetry: auto`). The
operations that constrained the cell are in `regrid_operations`. σ is written
only when it came with the data; otherwise the loader estimates it again (√|I|)
and says so.

### σ after a regrid

Each new voxel's data are a trilinear sum of eight measured old voxels,
Σ w·I, and its σ is that sum's: √(Σ w²σ²) over the same voxels and weights,
assuming their errors are independent. It equals the old voxel's σ at a node
and falls between nodes (to 1/√8 of eight equal σ at the centre of a cell),
because interpolating averages the noise. The new file says so
(`regrid_sigma = "propagated"`). A file regridded by an earlier version has
no such attribute and holds Σ w·σ, which is too large for a voxel by up to
√8. When no σ came with the data, the new file holds none either and says so
(`regrid_sigma = "estimated"`): the loader estimates √|I| from the regridded
data, which for counts is about the σ before the regrid, like Σ w·σ.

It is a σ per voxel. Neighbouring new voxels share old ones, so their errors
are correlated: the scatter of a sum or a mean over a region of them is larger
than their σ added in quadrature, by about the old factor for a region many
voxels across. The punch allows for it. Its significance and width tests
take the variance of each aperture's and shell's sum from the regrid's own
weights, which follow from the two UBs the file records (`regrid_ub_start`,
`regrid_ub`), for any of the three σ, and over the images of each voxel the
average used when the data are symmetrised; its log says so, and its record
keeps which σ it read (`regrid`). The images the average used are known from
the file where the volume regridded filled its box (the turn loses the box's
corners, and those images are left out, by the regrid's own rule for a
sample on the box's face); an image lost to a hole inside the coverage is
counted all the same, since the file does not record the mask before the
average. Where that happens, a measured σ's factor is off either way: 0.87
to 1.36 of the exact variance on an 11³ volume with 5 % of its voxels
unmeasured (a reviewer's measurement), 1.07 to 1.16 on larger synthetic
volumes with 5 % holes or every fourth plane unmeasured. For a σ estimated
from the averaged data (√|mean|, about one old σ per voxel however many
images the mean took), the same miscount would put the variance under the
exact one by the images' ratio and read Bragg peaks in pure noise, so that
σ takes a cautious form after an average, the averaged σ's own denominator:
its predicted variance is mostly several times the exact one (the node
significance spreads 0.3 to 0.5 on pure noise, so the punch is conservative
there), but not always above it: rarely under it where the coverage has gaps
(down to 0.61 of the exact variance on an 11³ volume with 20 % holes, on a
symmetry axis, and 0.91 with an octant's coverage, a reviewer's
measurement; no false peak followed on the volumes tested), until the mask
before the average is recorded. The Laue comparison says what a regrid does to its readings (a
note on a regridded volume).

**A second regrid.** Regridding a regridded file would interpolate its data
twice, and neither σ nor the punch could then follow the noise. Its UB is
refined on it, as always, and the volume it was regridded from (its
`source_file`, followed back to a volume that records no regrid) is
regridded onto that UB, once. The new file records both
(`source_file`, `regrid_refined_on`). When that volume is not beside it,
the regrid is refused (`regridded_without_source`). A symmetrised file is
regridded from its unsymmetrised source; when that source is itself
regridded, the same rule applies to it.

### What a regrid costs

After the turn, some voxels' Q falls outside the old grid. Nothing was measured
there, so they become unmeasured (`outside_grid`). The result counts those that
were measured before (after the edge trim) and gives their share. A turn moves
the box's far corners the most, by the angle times their |Q|.

On a fully measured synthetic box of 61³ voxels turned by 0.3°, about half of
the outermost layer goes: 4.9 % of the voxels. Measured data seldom fill the
box's faces, so there the share is usually far smaller. A voxel beside the old
coverage's edge can become unmeasured too, since every voxel it is
interpolated from must be measured. `measured_before` and `measured_after` give
the whole change.

When the pipeline loads the new file it trims the coverage edge again
(`edge_trim`), so the new dataset loses one layer more than the raw one does.

### Known answer

The test crystal is hexagonal (a = 4 Å, c = 5 Å) on 61³ voxels of 0.1 r.l.u.,
with Gaussian peaks of σ = 0.15 Å⁻¹. Its true UB is turned by 0.3° about five
different axes, with a different noise seed each time.

- The regrid recovers the turn to within 0.0015° (0.2987° to 0.3004°).
- The peaks' RMS distance from their nodes falls from 0.014–0.020 Å⁻¹ to
  0.0002 Å⁻¹.
- The median distance, measured again on the regridded volume, falls from
  0.013–0.018 Å⁻¹ to 0.0015–0.0028 Å⁻¹. It stays above the fit's RMS because
  trilinear interpolation reshapes a peak a voxel wide.

`tests/test_ub_regrid.py` holds one of these runs, about the Cartesian axis
(1, 2, 3) in Q, to the turn within 0.005° and the median distance under
0.004 Å⁻¹. It also checks
that the UB check on the new dataset finds the UB right.
