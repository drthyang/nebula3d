# Correlation Lengths from the 3D-ΔPDF

How far a correlation reaches, read from how fast its features in the ΔPDF
fade with distance. Module: `nebula3d.analysis.correlation_length`
(`correlation_lengths`). The console's 3D-ΔPDF page runs it from its
*Correlation lengths…* panel ([web.md](../web.md#correlation-lengths)), through
`POST /api/deltapdf/{id}/correlation-lengths`. No pipeline stage runs it, and
NEBULA Pilot does not call it yet.

## The idea

A pair correlation that repeats from cell to cell puts a feature in the ΔPDF
at an interatomic vector **d** and at every lattice translation of it,
**d** + **n**. With long-range order all of them would be equal; short-range
order makes them weaker with distance. The correlation length ξ is the length
over which they fade, and it can differ with direction.

The same number is the inverse width of the diffuse maximum in reciprocal
space. The two routes see different ranges. A long ξ is a narrow reciprocal
peak, which the Bragg punch removes if it sits on a node, so the ΔPDF cannot
show it. A short ξ is a broad peak that is hard to separate from background
on a line cut, but it is a handful of clear features in the ΔPDF.

## The model

```text
|ΔPDF(r)| = E(r) · [ A · exp(−ρ) · ρ^(−p) · |c(r)| + b ] ,        ρ² = rᵀ · M · r
```

- **r** is the vector in Å, in an orthonormal frame (â along x, b̂ in the xy
  plane).
- **M** (Å⁻²) is a symmetric positive tensor. Along a unit vector ê the
  features fall as `exp(−t / ξ_ê)` with `ξ_ê = 1 / √(êᵀ·M·ê)`. M's
  eigenvectors are the principal directions, and its eigenvalues are `1/ξ²`
  along them.
- **p** is 0 by default, a plain exponential. `(d − 1)/2` is the
  Ornstein–Zernike form of a correlation in d dimensions: `p = 1` gives
  `exp(−r/ξ)/r`, the transform of a Lorentzian peak of half-width `1/ξ` in
  three dimensions.
- **b** is a plateau: the size that does not decay inside the volume (below).
- **c** is the correlation's sign pattern and **E** the damping by the
  instrument's resolution. Both are 1 unless given.

### The sign pattern

The fit is to the size of each value. A correlation with a propagation
vector k changes sign and size from vector to vector as
`c(r) = cos 2π k·u`, u the vector in fractions of the cell: with
k = (⅓ 0 0) the features along a go −½, −½, +1. Give k as `modulation`
(r.l.u.) and the sizes are fitted with |c|. With the declared symmetry c is
the mean over the images of k, the pattern a symmetrised volume holds. The
plateau is not modulated.

Only the vectors where |c| is at least 0.4 are fitted. Where one wave's
pattern is weak, a feature's size and sign are set by what that wave leaves
out, such as a second component of the correlation, and the envelope has
nothing to say about it. On a measured map those features made the lengths
jump between neighbouring k; without them the same fits agreed within their
intervals.

Without `modulation` the pattern is left to the scatter, which costs
accuracy: on a constructed volume with that period-3 pattern the long length
read 23 % short, and to 1 % with k given.

`pattern_agreement` is the share of the features whose sign is c's: near 1
when k is right, near 0 when the whole pattern is inverted, near ½ when it
is not the pattern (0.42 and 0.56 for two wrong vectors on the same volume).

### The resolution

A resolution function that is a Gaussian in Q, of standard deviation σ_Q,
multiplies the whole ΔPDF by `E(r) = exp(−σ_Q²·r²/2)`. The features fade
faster than the correlation does, so an uncorrected ξ is too short: on
constructed volumes with ξ = 12 Å, by 6 %, 22 % and 52 % for a FWHM of 0.05,
0.1 and 0.2 Å⁻¹ (`√2/σ_Q` of 67, 33 and 17 Å).

Give `resolution_fwhm` (Å⁻¹) and the fit carries E; the three cases above
then come back to 3 %. Use the measured width of a sharp Bragg peak in the
same volume, which holds the voxel's width too. A resolution that changes
with |Q| has no single E; use the width where the diffuse scattering is.

One value is the width in every direction. Three values are the widths of the
peak on straight cuts through its centre along a*, b* and c*. The peak is then
the Gaussian `exp(−½·qᵀ·A·q)` with `ê*ᵢ·A·ê*ⱼ = (ê*ᵢ·ê*ⱼ)/(σᵢ·σⱼ)`, ê* the unit
vectors along a*, b*, c*, and the damping is `E(r) = exp(−½·rᵀ·A⁻¹·r)`. Three
equal values are one width.

The panel warns beside the widths even when the fit is refused. In Python,
`width_warning(widths, symmetry_ops, lengths, cell_angles)` returns the same
warning or `None`. It checks the three widths against the operations the fit
can apply to that cell.

Give equal widths along axes that the declared symmetry makes equivalent: a* and
b* on trigonal, hexagonal and tetragonal cells, all three on cubic cells and
rhombohedral axes. If the widths you measured there differ only by the scatter
of the measurement, type their mean. A peak that is really wider along one of
them does not have the declared symmetry, and no single number corrects for it.
Different widths are taken as typed, and the error can grow as
they differ more: the images of a vector are averaged as one value, but it is
corrected with the damping of one image. On hexagonal volumes with
ξ = 12 Å and widths of 0.16, 0.08, 0.11 Å⁻¹ the lengths read too short or too
long, between about 8 and 17 Å in our examples, depending on the range fitted,
the noise and which axis is the wide one, often with a large false plateau. The
panel's "Check the punch" can then point to the wrong cause. Under operations
typed by hand, equal widths along equivalent axes are needed but not always
enough.

Three widths fix the peak's shape only when the peak has the symmetry of an
orthorhombic, tetragonal, hexagonal or cubic cell, or of a trigonal one on
hexagonal axes. Otherwise other Gaussians have the same three cuts, and the
formula above is an assumption. It gives a peak that keeps the symmetry of the
widths and the cell, and that becomes round as the three widths become equal.

- Rhombohedral axes: symmetry makes the three cuts equal, so three widths say
  no more than one, and the peak is taken as round. One that is longer or
  shorter along [111] has three equal cuts too.
- Monoclinic and triclinic cells: the widths leave the peak's tilt open.
- Any other cell, when the peak itself breaks the cell's symmetry (a tilted
  peak in a volume that was not symmetrised): its tilt is open too.

The error can be large when the peak is far from the assumed one. On
constructed volumes with ξ = 12 Å in every direction, the cell's symmetry
declared and the peak's three cuts given exactly:

| Cell | The peak | Principal ξ (Å) |
|---|---|---|
| rhombohedral, α = 72° | FWHM 0.16 Å⁻¹ across [111], 0.08 along it | 15.5, 10.7, 10.7 |
| monoclinic, β = 115° | FWHM 0.08, 0.12, 0.16 Å⁻¹ along a*, b* and their normal, its principal axes | 11.8, 11.5, 10.0 |

It can be checked on cuts of a sharp peak along other directions: [111] on
rhombohedral axes; on a monoclinic cell a* + c* with b as the unique axis,
b* + c* with a, a* + b* with c; on a triclinic cell all three of these. The
formula gives the width there as `2·√(2·ln 2)/√(ûᵀ·A·û)`, û the unit vector
along the cut.

Vectors where E is below 1/e are left out. There the features are mostly
noise, and the fit would be of noise divided by a small number: on measured
maps, fitting them made the lengths swing with the width given.

## What is read

- **The vectors.** Every lattice translation of the pair differences given
  (`differences`, fractions of the cell) that lies in the volume, outside the
  origin's disk. The default, zero, is the lattice vectors themselves. All
  the differences share one envelope, so they should be one kind of pair: on
  a centred lattice, zero and the centring translations.
- **The value at each**, between voxels by a Lanczos kernel (3 voxels each
  way). With the default window a ΔPDF feature is about one voxel wide. The
  nearest voxel, or a linear read, loses up to 31 % of a feature half a voxel
  off the grid on every axis, and the loss drifts with distance as the
  lattice and the grid slip against each other. That would be read as decay.
- **Independent values.** r and −r are one value. With the point group the
  data were symmetrised with (`symmetry_ops`), the images of a vector are one
  value, their mean, and M is held invariant under the group: one free
  component for cubic, two for tetragonal and hexagonal, three for
  orthorhombic, six with no symmetry.

## The fit

Every vector is fitted, including those with no visible feature. Keeping only
the visible ones would select the upward fluctuations in the tail and
lengthen ξ. The size of a value μ with Gaussian noise follows a folded normal
distribution, and the fit maximises its likelihood, with mean `R·cos φ` and
variance `s₀² + (R·sin φ)²` (R the envelope, φ the scatter's angle, below),
in units of σ: the ΔPDF's robust spread outside the origin's disk, the same σ
the feature list and the pair-vector markers use. The fit is started with
the scatter small and large, and the likelier result is kept.

| Result | Meaning |
|---|---|
| `xi`, `directions`, `directions_uvw` | The principal lengths (Å, longest first) and their directions. Two equal lengths leave their two directions free in their plane. |
| `xi_axes` | The lengths along a, b, c. |
| `xi_low`, `xi_high` (and `xi_axes_…`) | The 16th and 84th percentiles over bootstrap resamples of the independent values. |
| `amplitude` | A, in σ: the envelope is the features' root-mean-square size. The ΔPDF has no absolute scale, so only the decay is physical. |
| `plateau` | b, in σ. |
| `scatter` | 0 to 1: the share of the envelope that is spread from feature to feature (below). |
| `noise` | s₀, the noise of one value in σ. Below 1 is normal: a value is a mean over images, and reading between voxels averages them. |
| `n_values`, `n_features` | The independent values fitted, and how many reach `min_sigma` (4σ). |
| `ceiling`, `ceiling_from` | The length at or above which ξ is not measured (below). |
| `pattern_agreement` | With `modulation`: the share of the features with the pattern's sign. |
| `r`, `rho`, `values`, `envelope()` | The values and the fitted curve, for a plot. |
| `pattern`, `damping` | c and E at each value: `values / (pattern · damping)` is what the envelope describes. |

With fewer features than the tensor's free components plus two, the function
raises `NoDecayMeasured` and fits nothing.

## Reading the result

- **The plateau.** A feature of constant size at every vector is a
  correlation that does not decay inside the volume: long-range order, or
  Bragg intensity the punch left, which is the same thing to a ΔPDF. Without
  the term the fit would take it for a long ξ. A plateau of a few σ or more
  means the lengths were measured on top of one; check the punch before
  reading them.
- **The scatter.** The envelope is the features' root-mean-square size R.
  An angle φ splits it into a mean `R·cos φ`, the part every feature has,
  and a spread `R·sin φ` from feature to feature; `scatter` is `sin φ`.
  At 0 every feature sits on the envelope. Near 1 the sizes are spread about
  zero, as they are when the correlations change sign and size from shell
  to shell, and what is fitted is the decay of that spread. If the
  correlation has a propagation vector, give it: a scatter near 1 without
  one often means an unmodelled pattern.
- **The ceiling.** A ξ at or above it is not distinguished from no decay.
  - `range`: the vectors fitted reach no further.
  - `punch`: 1 / the punch radius. A longer correlation is a reciprocal peak
    narrower than the punch, removed with the Bragg peak. Reported when
    `punch_radius` (Å⁻¹) is given.
  - `resolution`: the damping is down to 1/e at `√2/σ_Q`. With three widths
    σ_Q is the peak's in the direction where it is widest, which can lie
    between the axes and be wider than all three; in the other directions
    vectors past this length can be fitted. Considered when `resolution_fwhm`
    is given; the ceiling is the shortest of the limits, so it can be lower.
    One exception: when the resolution ended the range and the range is the
    shortest limit, the resolution's length is given.

  The fit corrects for the resolution, not for the punch.
- **The uncertainty** covers the scatter about the envelope. It does not
  cover a wrong model (a correlation that is not one exponential), the
  ceiling, or what the cleanup stages did to the diffuse scattering.
- **A short ξ**, near the shortest vector read (`r_nearest`), rests on the
  first one or two shells.

## Checks

Run on constructed volumes, where the answer is planted
(`tests/test_correlation_length.py`):

- Three planted lengths on an orthorhombic cell (12, 6 and 3 Å) come back to
  3 %, with no symmetry declared and with mmm; a hexagonal cell's in-plane
  and c lengths with 6/mmm to 3 %; a long axis along [1 1 0] of a cubic
  cell to 4 %, with its direction.
- Planted in reciprocal space as `I(h) = c + Σ α_n·cos 2π h·n` with
  `α_n = ±exp(−ρ_n)`, noise added, and taken through `compute_delta_pdf`
  with its default window (lattice vectors between grid points): lengths of
  1.5, 1.0 and 0.7 cells come back to 3 %.
- A constant feature of 3σ or 6σ at every lattice vector is returned as the
  plateau, and the lengths under it to 10 %.
- The period-3 sign pattern and a resolution of three different widths,
  each alone and together: lengths to 3 % with them given. The same through
  `compute_delta_pdf` (FWHM 0.08 Å⁻¹): the long length reads 17 % short with
  neither given, 8 % short with the pattern alone, and to 3 % with both.
- Noise alone, or features only at other vectors, raises `NoDecayMeasured`.
- The server's route and the in-browser bridge return the function's own
  result for the ΔPDF file, under the symmetry the dataset declares or the
  one the request names (`tests/test_correlation_length_api.py`).

On the demo volume the planted short-range order is not one exponential, so
there is no exact length to recover; the comparison is the same fit before
and after the cleanup (161³, face-centring translations, 4/mmm, p = 0):

| ΔPDF of | ξ along a, b, c (Å) |
|---|---|
| the short-range order alone, no noise | 3.28, 3.28, 3.30 |
| short-range order and rods, no noise | 3.21, 3.21, 3.21 |
| the whole demo after the default pipeline | 2.90, 2.90, 2.63 |

The pipeline's lengths are 12 to 20 % shorter than the short-range order's
alone, and 10 to 18 % shorter than with the rods added. They are about one
nearest-neighbour distance (2.97 Å), the short end of what the vectors
resolve.

## Not done

- The propagation vector and the resolution's width are given, not fitted.
- One Gaussian resolution for the whole volume; no correction for the punch.
- One envelope for all vectors given: pairs of different kinds are fitted
  one call each.
- The cell lengths must be where the features repeat: a cell 1 % off moves
  the far vectors off their features. They are not refined here.
- On measured data the fit has been run, not checked: there is no known
  length there to check it against.
