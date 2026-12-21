- **Fix: the own-width punch now reaches each peak's width in every direction
  on hexagonal and monoclinic cells (punch results change there).** The
  default footprint (`punch_footprint="own"`) sizes a radius along H, K and L
  from each peak's measured width. It cut the hole as an ellipsoid with its
  axes along H, K and L in r.l.u., which is only right where the reciprocal
  axes meet at right angles. On a hexagonal cell (a\* and b\* at 60°), for
  equal widths along a\* and b\*, that hole reached the width along a\* and b\*
  but only 1/√2 of it along a\* − b\* (and √(3/2) times it along a\* + b\*),
  so the wings of strong peaks were left behind. On an oblique cell the hole is now the ellipsoid that reaches each
  radius along its axis in Q, `A_ij = G*_ij / (R_i·R_j)`, the form
  `punch_q_radii` already uses. Cubic, tetragonal and orthorhombic cells are
  computed as before, to the last bit.
  - On a synthetic hexagonal volume (isotropic peaks of σ_Q = 0.08 Å⁻¹, 10⁴
    above a level of 10, unit noise, 177³ voxels), the peak voxels left
    unpunched above 3σ went from 28,216 to 0, the largest from 42.6σ to
    0.26σ; the punch takes 13 % more voxels (402,585 → 455,219), and the
    share of a planted diffuse signal under the holes rose from 8.8 % to
    10.0 %. A monoclinic cell (β = 110°): 9,272 → 0 voxels left, 5 % more
    punched.
  - The pre-run Bragg sensing models the same hole on its oblique sections
    (a hexagonal hk0, a monoclinic h0l); on the hexagonal volume the share
    of peaks it judged to leave a residual with the default fell from 0.33
    to 0. Its recommendation did not change there.
  - The punch record's widths of own-width peaks (the Bragg profile page)
    change on oblique cells with the hole they describe.
  - Saved punch, backfill and ΔPDF outputs of hexagonal or monoclinic data
    are stale: run them again.
- **Fix: `bragg_qa.hole_rings` measures distances in Q on oblique cells.** Its
  rings about each hole took distances as if the axes met at right angles:
  on a hexagonal punch up to 41 % off, and about a quarter of the voxels in
  the wrong ring. On an oblique cell the nearest hole voxel is now found in
  Cartesian Q, as the tail sweep finds it. Only the QA example
  (`examples/qa_punch_fill.py`) calls it.
