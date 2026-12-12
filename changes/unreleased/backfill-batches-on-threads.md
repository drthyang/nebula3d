- **Faster backfill on large volumes: its Laplace batches on threads, the
  same bits.** The Laplace fill solves its holes in batches of whole holes,
  up to 2,000,000 unknowns a batch. A volume with more unknowns than that
  has several batches, and they now run on threads natively, up to
  `NEBULA3D_THREADS` (default `min(8, cores)`). A batch reads its own
  unknowns and the measured voxels next to them, which no batch writes,
  finds its neighbours through a map of its own, and returns its fill; the
  fill writes each batch's values in the batches' order, so every output is
  the serial run's, to the last bit, at any thread count. Every array a
  batch hands the Laplace solver is its own, as before (the solver's dot
  products depend on alignment). A fill of one batch (the demo's: 53,420
  unknowns at 161³), `NEBULA3D_THREADS=1` and low-memory mode (the
  browser's path) run the serial loop, as before.
  - Memory: a batch now lets go of its neighbour search's lists and map
    before it solves, so it holds about 189 B an unknown of working memory
    where it held 214 (about 0.38 GB for a full batch), on one thread too.
    On threads each running batch holds its own working memory, and,
    while it finds its neighbours, a map of its own of 4 B a voxel over the
    span of the volume its neighbours lie in (about its share of the
    volume); at most `min(threads, batches)` run at once.
  - The demo's fill is one batch, so the same-bits gate on the demo runs it
    as before. The same-bits test runs the demo (at 81³) with its fill
    split into 17 batches (at most 1,000 unknowns each) at 1, 2, 4, 8 and
    12 threads, as far as the cores go, against the default thread count;
    the fill's own tests hold 2 to 12 threads against the serial loop with
    50 to 64 batches. In Pyodide, which has no threads, the thread-count
    tests keep their 1-thread case and skip the others.
