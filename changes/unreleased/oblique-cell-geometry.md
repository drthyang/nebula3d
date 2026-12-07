- **Fix: distances on hexagonal and monoclinic cells.** Six places took the
  lattice's axes as orthogonal, which is exact for a cubic, tetragonal or
  orthorhombic cell only. They now use the metric: |Q|² = hᵀ·G*·h with
  G* = UBᵀ·UB, |r|² = uᵀ·G·u with the direct metric. Sizes are on a hexagonal
  cell (γ = 120°), from the tests.
  - **Moved-hole test** (`bragg_qa.refill_test`): the ΔPDF error's |r| bands
    were binned by √(x² + y² + z²) of the coordinates along a, b, c. |r| was
    off by up to 41 % (median 12 %), and 150 of 999 lattice vectors were in the
    wrong band.
  - **Tail sweep** (round 2 of the punch): the level a tail is judged against
    is the diffuse at each distance from the node's hole, and its rings mixed
    true distances from 0.71 to 1.22 times the nominal one. Diffuse at one
    |ΔQ| from a node, which is no tail, read as 42 to 206 voxels at 5σ beside
    the hole; now none.
  - **Bragg sensing**: a peak's tilt is its long axis's angle to the nearer of
    the section's two reciprocal axes. Peaks along the second axis of an a*–b*
    section read 30° off and were all counted tilted; peaks 30° off it, at 90°
    to the first, read 0°.
  - **Grain check**: the search for a rotated copy of the lattice reaches
    every lattice vector within its |Q|. On a cell with a 20 Å axis it left
    out the highest orders (128 of 14,816 vectors, all above 7.2 Å⁻¹), and a
    second grain whose strongest reflections are those was not found.
  - **Highlights**: every node of a turned lattice on the slice is drawn. The
    turned lattice is oblique in H K L on any cell but a cubic one: on a slice
    over ±6 r.l.u., 144 of 146 nodes were drawn for a hexagonal lattice turned
    30°, and 88 of 142 for an orthorhombic one (b = 4a) turned 45°.
  - **Slice views**: on an oblique real-space section (3D-ΔPDF, multi-volume,
    consistency) a tick stands where the line of its coordinate meets the
    edge, so it reads what the cursor reads there and meets the unit-cell
    lines, as in Figure production. At 120°, on a view ±20 Å about the origin,
    the a ticks stood 11.5 Å off and the b tick "10" stood at b = 11.5 Å.
  - Cubic, tetragonal and orthorhombic cells: the six above are bit-identical.
    The orthogonal form is kept for them (`nebula3d.utils.reciprocal_axes_orthogonal`
    decides, to 1e-9°), and each fix has a before/after check on such cells.
    The one exception is by design: a turned lattice's highlights gain the
    nodes that were missing, on any cell.
- **Fix: five definitions that held on a cubic cell only, or on orthogonal
  ones.** Decided by the user, 2026-12-06.
  - **Punch radii along a\*, b\*, c\*** (`punch_q_radii`, and the direct
    beam's `incident_beam_q_radii`): the metric form,
    `A_ij = G*_ij / (rᵢ·rⱼ)` with `G* = UBᵀ·UB`. Each radius is how far the
    punch reaches along its axis, and equal radii are the sphere |δQ| ≤ r,
    as `punch_q_radius` punches, on any cell. They were added as projections
    on the unit axes as if those were orthogonal: on a hexagonal cell the
    punch stopped at 0.77 to 0.96 of the radii, and equal radii reached 0.89 r
    along a\* and b\*, 0.82 r along a\* + b\* and 1.41 r along a\* − b\*.
    The Configure preview draws the same. **Saved settings keep their
    numbers; punch masks change on oblique cells:** the q-frame punch at every
    node, and the direct beam's punch in every run, the default spherical
    frame included. A cell a fraction of a degree off right angles is oblique
    here and changes in proportion (2 rim voxels of the direct beam on a test
    UB 0.7° off). Cells at right angles: bit-identical.
  - **Principal widths in Q** (`principal_width_q` of the punch's record):
    the ellipsoid's semi-axes in Q, from `UB⁻ᵀ·A·UB⁻¹`. They were the lengths
    in Q of the principal axes taken in H K L components, off by up to 13 % on
    a hexagonal cell and 27 % on an orthorhombic one (anisotropy 1.60 read as
    low as 1.39). The H K L widths and directions are unchanged, as the views
    draw them. Cubic cells: bit-identical. `bragg_peaks`' anisotropy changes
    on every other cell.
  - **Bragg sensing's fallback width** (`floor_w`, for a peak whose line width
    cannot be measured): the resolution section's half-extent in each r.l.u.
    coordinate of the section, up to 26 % short before on a section whose axes
    meet at 60°. Right-angled sections: bit-identical.
  - **Texture check's sectors**: the 24 sectors around a |Q| shell are equal
    in the true azimuth of Q on the cut. From `atan2(k, h)` they spanned 8.8°
    to 24.9° on a hexagonal a\*–b\* cut and 10.5° to 21.2° on an orthorhombic
    one with b/a = 1.44. Cubic cells and tetragonal a\*–b\* cuts: unchanged;
    `azimuthal_ratio` changes on every other cut.
  - **`bragg_peaks` near an HKL point**: sorted by |ΔQ| in Å⁻¹, not by the
    distance in r.l.u. On a hexagonal cell, from (1, 1, 0), (2, 0, 0) is
    |a\*| away and (2, 2, 0) √3·|a\*|; both were √2 r.l.u. Cubic cells, and
    peaks within a tetragonal a\*–b\* plane: the same order, ties included.
- What NEBULA Pilot reads, from both entries: no text changed. Numbers change
  on oblique cells (`bragg_sense`'s tilted share, flagged peaks and own
  footprint, `grain_check`'s rotated copy, the punch record's tail sweep, and
  whatever follows from the punch mask), and on every cell but a cubic one
  for `bragg_peaks`' anisotropy and `near_hkl` order and `texture_check`'s
  `azimuthal_ratio`. The commits that change them are marked for THY-52.
