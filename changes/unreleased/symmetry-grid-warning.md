- **The symmetry average warns on a grid its operations do not carry exactly
  (THY-132).** Each operation becomes an index map on the grid, rounded
  within a tolerance. On a grid whose steps differ by a few parts in 10,000
  along axes an operation mixes, with a few thousand voxels along them, the
  rounded maps can be accepted and still not fit together: some voxels are
  then reached by two orbits and some by none (2,365 on a synthetic grid of
  2,366 × 2,369 voxels whose steps differ by 0.042 %), which stay
  unaveraged. Such a grid is still averaged, exactly as before (the owner's
  decision of 2026-12-12: warn, and keep accepting it). The run now says so
  once, in a ⚠ line of the log and in the symmetry average's record
  (`grid_warning`): which operations do not fit, the steps where they
  differ, and that re-binning with equal steps and a voxel centred at
  Q = 0 on each of those axes averages it exactly. A run that reuses the
  average says it again, read from the output's axes, so also for an
  average made before; so does a run given an input averaged already (a
  NeXus Viewer export), from the operations it declares. The check
  runs at every thread count, the browser's one included; it takes a few
  milliseconds. No result changes.
