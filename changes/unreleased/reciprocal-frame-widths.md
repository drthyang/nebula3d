- **Reciprocal-frame Bragg widths now follow a*, b* and c*.** A finite
  measured width could read as zero beside an axis too sharp for the grid.
  Tilt was lost, and the Å⁻¹ figures followed Cartesian directions.
  The record and Bragg page now give the full extent along each reciprocal
  direction, with the half-voxel floor along that direction.
  Only the reciprocal punch frame changes. The spherical frame, holes,
  masks and ΔPDF stay the same.

  Records already written keep their old numbers until the punch is run
  again. The page keeps its old reading for those records. New records
  carry `width_q_kind: "extent"`.

  On a cell whose axes are not at right angles, an axis too sharp for the
  grid can still read a width above zero. Its extent includes part of the
  other axes. The mark "limited by the grid" follows the extent, so it can
  differ from before: an axis too sharp to measure may no longer have it.
