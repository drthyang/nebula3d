- **Tests: known answers through the symmetry average, the backfill and the
  flatten.** Each of the three stage functions is now called as the pipeline
  calls it, on an input built so that its right output follows from how it
  was built, and its output checked value by value: the symmetry average
  against a naive orbit mean written in the test (m-3m, 6/mmm on hexagonal
  axes and 2/m, with coverage gaps), the backfill against fields its Laplace
  fill must give back exactly (holes on the box edge and under unmeasured
  coverage, and with a symmetry), the flatten against its floor rule on a
  planted background, feature and noise (the default and the Q² mode). Every
  tolerance is derived beside it, and each check has a negative control
  that shows it can fail. No result changes.
