- **Faster symmetry average: its slabs on threads, the same bits.** The
  symmetry average takes its orbits a slab of H planes at a time (about
  1,048,576 voxels a slab). The slabs now run on threads natively, up to
  `NEBULA3D_THREADS` (default `min(8, cores)`). A slab reads the volume at
  its own orbits' members and returns their means and σ and its share of
  R_int's sums; the average adds the sums and writes each slab's means in
  the slabs' order, so every output and the stage record are the serial
  run's, to the last bit, at any thread count. `NEBULA3D_THREADS=1`,
  low-memory mode (the browser's path) and a volume of one slab run the
  serial loop, as before.
  - The means are written while later slabs are read. That is safe because
    no two slabs touch one voxel, which holds when the grid's index maps
    are a group; the average checks this exactly before it starts
    (`symmetry.index_maps_are_a_group`) and runs its slabs in turn where
    it does not hold (a grid whose steps differ slightly along axes an
    operation mixes, a thousand points or more long). A grid of equal
    steps always passes.
  - Memory: on threads each running slab holds its own working memory,
    about 190 B for each orbit it represents (about 48 MiB for a slab
    under mmm; about 13 MiB for every slab of a group that mixes L with H
    and K), where the serial loop holds one slab's. On the demo at
    321³ the average alone peaks 440 MiB higher on 8 threads; on one
    thread and in low-memory mode it is not higher.
  - The regrid onto a refined UB symmetrises its new file with the same
    function, so its average runs on threads too, with the same bits.
  - The demo at 161³ has 5 slabs, so the same-bits gate on the demo runs
    them on threads. The same-bits test runs the demo (at 81³, one slab at
    the default size) with its average in 21 slabs at 1, 2, 4, 8 and 12
    threads, as far as the cores go, against the default thread count; the
    average's own tests hold 2 to 12 threads against the serial loop. In
    Pyodide, which has no threads, the thread-count tests keep their
    1-thread case and skip the others.
  - `tests/test_memory_peaks.py`'s bound on the average's memory (the
    browser's heap) is now measured in low-memory mode, as its neighbours
    are; the bound is unchanged. A new test holds the threaded path to the
    rule of `docs/development.md`.
