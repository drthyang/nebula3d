- **Correlation lengths from the 3D-ΔPDF**
  (`nebula3d.analysis.correlation_lengths`, and a *Correlation lengths…*
  panel on the 3D-ΔPDF page; no pipeline stage or NEBULA Pilot tool calls it
  yet). A correlation that
  repeats from cell to cell puts a feature at every lattice translation of
  its vector, and short-range order makes them fade with distance. The
  function reads the ΔPDF at those vectors and fits the envelope
  `A·exp(−ρ)·ρ^(−p) + b`, `ρ² = rᵀ·M·r`: the correlation length along a unit
  vector ê is `1/√(êᵀ·M·ê)`, so the result is the lengths along three
  principal directions and along a, b, c, each with a bootstrap interval.
  - Values are read between voxels by a Lanczos kernel. A feature one voxel
    wide that falls half a voxel off the grid on every axis is read to 3 %;
    its nearest voxels hold 69 % of it.
  - r and −r are one value. With the declared symmetry, a vector's images
    are one value and the tensor is held invariant: one free component for
    cubic, two for hexagonal and tetragonal, three for orthorhombic, six
    with none.
  - Every vector is fitted, those in the noise too (a folded-normal
    likelihood), so the tail does not lengthen ξ.
  - `plateau` (b) is the size that does not decay inside the volume:
    long-range order, or Bragg intensity the punch left. A constant feature
    of 3σ or 6σ planted at every lattice vector comes back as the plateau,
    with the lengths under it to 10 %.
  - `modulation` is the correlation's propagation vector k: the sizes are
    fitted with the sign pattern `|cos 2π k·u|`, and `pattern_agreement` is
    the share of the features with the pattern's sign. A period-3 pattern
    left out read the long length 23 % short on a constructed volume, and
    to 1 % with k given. Only vectors where the pattern is at least 0.4 are
    fitted: where one wave is weak, the map holds what it leaves out.
  - `scatter` (0 to 1) is the share of the envelope that is spread from
    feature to feature; the envelope is the features' RMS size, so its
    height means the same thing whatever the scatter.
  - `resolution_fwhm` (one width, or three along a*, b*, c*) is corrected
    for: a Gaussian resolution damps the ΔPDF by `exp(−σ_Q²·r²/2)`. On
    constructed volumes an uncorrected 12 Å length read 6 %, 22 % and 52 %
    short for a FWHM of 0.05, 0.1 and 0.2 Å⁻¹, and to 3 % corrected. Vectors
    damped below 1/e are left out of the fit.
  - `ceiling` is the length at or above which ξ is not measured: the range
    of the vectors, 1 / the punch radius, or the resolution's `√2/σ_Q`,
    whichever is shortest of those given. The punch is reported, not
    corrected for.
  - `power` 1 is the Ornstein–Zernike form `exp(−r/ξ)/r`; `differences`
    takes several pair differences that share one envelope (a centred
    lattice's translations).
  - Checked on constructed volumes: planted lengths of 12, 6 and 3 Å on an
    orthorhombic cell, a hexagonal cell with 6/mmm, and a long axis along
    [1 1 0], each to 3–4 %; and lengths of 1.5, 1.0 and 0.7 cells planted in
    reciprocal space and taken through `compute_delta_pdf`, to 3 %. On the
    demo, where the planted order is not one exponential, the lengths after
    the default pipeline are 2.6–2.9 Å against 3.28–3.30 Å for the noise-free
    short-range order alone: 12 to 20 % shorter (10 to 18 % against the
    3.21 Å with the rods added). On measured data it has been run,
    not checked: there is no known length there.
  - **The panel.** *Correlation lengths…* on the 3D-ΔPDF page fits as its
    fields are committed: the vectors (a centring's translations), the
    symmetry (the dataset's declared one, or a Laue class chosen), k, the
    resolution's FWHM, the cell lengths, the decay's form and range. It shows
    ξ along a, b, c with the bootstrap's limits, the ceiling and what sets
    it, the plateau, the scatter and the share of the features with k's
    signs, says what to keep in mind (a length at its ceiling, a plateau of
    3σ or more, signs that are not k's), and plots the decay against the
    fitted envelope. `POST /api/deltapdf/{id}/correlation-lengths` serves it,
    and the in-browser build's `dpdf_correlation_lengths_json` gives the same
    answer. The fields stay in the browser and go when the volume is closed.
  - The model, how to read the result and the checks:
    `docs/algorithms/correlation_length.md`; the panel: `docs/web.md`.
