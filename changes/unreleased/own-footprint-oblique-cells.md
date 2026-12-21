- **Fix: on hexagonal and monoclinic cells the own-width punch now reaches each
  peak's measured width along every reciprocal axis in Q (punch results change
  there).** The default footprint (`punch_footprint="own"`) sizes a radius
  along H, K and L from each peak's measured width. It cut the hole as an
  ellipsoid with its axes along H, K and L in r.l.u., which matches Q only
  where the reciprocal axes meet at right angles. On a hexagonal cell (a\* and
  b\* at 60°), for equal widths along a\* and b\*, that hole reached the width
  along a\* and b\* but only 1/√2 of it along a\* − b\* (and √(3/2) times it
  along a\* + b\*). On an oblique cell the hole is now the ellipsoid that
  reaches each radius along its axis in Q, `A_ij = G*_ij / (R_i·R_j)`, the
  form `punch_q_radii` already uses. It follows a peak that is round in Q,
  or stretched along a cell axis, much more closely between the axes; it does
  not guarantee that nothing is left. Cubic, tetragonal and orthorhombic cells
  are computed as before, to the last bit.
  - On a synthetic hexagonal volume (round peaks of σ_Q = 0.08 Å⁻¹, 10⁴
    above a level of 10, unit noise, 177³ voxels), the peak voxels left
    unpunched above 3σ went from 28,216 to 0, the largest from 42.6σ to
    0.26σ; the punch takes 13 % more voxels (402,585 → 455,219), and the
    share of a planted diffuse signal under the holes rose from 8.8 % to
    10.0 %. A monoclinic cell (β = 110°): 9,272 → 0 voxels left, 5 % more
    punched.
  - **Peaks stretched between the axes can lose cover**, because the old hole
    overshot there. The widths are measured along the axes only, so neither
    hole follows such a peak. With 1000σ peaks stretched 2.5:1, the default
    punch left more along a\* + b\* on a hexagonal cell (14,339 → 22,624
    voxels above 3σ) and along a\* + c\* on a monoclinic one (10,636 →
    12,583), and much less along a\* − b\* (14,769 → 1,162) and a\* − c\*
    (2,111 → 0). The pre-run sensing still recommends `own` for all of them.
  - The pre-run Bragg sensing models the same hole on its oblique sections
    (a hexagonal hk0, a monoclinic h0l). On the round-peak hexagonal volume
    the share of peaks it judged to leave a residual with the default fell
    from 0.33 to 0, and its recommendation stayed `own`; on other oblique
    data its numbers, and so its recommendation, can change.
  - The punch record's widths of own-width peaks (the Bragg profile page)
    change on oblique cells with the hole they describe. `width_hkl` is the
    hole's half-extent along H, K and L (its bounding box), which on an
    oblique cell is now larger than the radius along the axis: 0.264 r.l.u.
    where the radius is 0.228 on the hexagonal volume above.
  - Saved punch, backfill and ΔPDF outputs of hexagonal or monoclinic data
    are stale: run them again.
- **Fix: `bragg_qa.hole_rings` measures distances in Q on oblique cells.** Its
  rings about each hole took distances as if the axes met at right angles:
  on a hexagonal punch up to 41 % off, and about a quarter of the voxels in
  the wrong ring. On an oblique cell the nearest hole voxel is now found in
  Cartesian Q, as the tail sweep finds it, also on an unevenly spaced grid.
  Only the QA example (`examples/qa_punch_fill.py`) calls it.
