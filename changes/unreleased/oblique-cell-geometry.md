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
  - Cubic, tetragonal and orthorhombic cells: results are bit-identical. The
    orthogonal form is kept for them (`nebula3d.utils.reciprocal_axes_orthogonal`
    decides, to 1e-9°), and each fix has a before/after check on such cells.
    The one exception is by design: a turned lattice's highlights gain the
    nodes that were missing, on any cell.
  - What NEBULA Pilot reads changes on oblique cells only (`bragg_sense`'s
    tilted share and flagged peaks, `grain_check`'s rotated copy, the punch
    record's tail sweep). No text it reads changed.
  - Not changed, each waiting for a decision on its definition: the q-frame
    punch radii "along a*, b*, c*", the fitted peaks' principal widths in Q,
    the sensing's fallback width `floor_w`, the texture check's sectors, and
    `bragg_peaks`' sort by distance to an HKL point.
