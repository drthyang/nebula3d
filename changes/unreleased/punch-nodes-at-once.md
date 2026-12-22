- **Faster Bragg punch: the node test and the peak records for many nodes
  at once, the same bits.** The punch's node test (the significance test at
  each integer node: window, background shell, significance, width test and
  the kept node's fit) and its record of the punched peaks read a small
  window per node or peak. They now do each step as one numpy call over the
  windows of many nodes (`analysis/bragg_batch.py`), in units that run on
  threads natively, up to `NEBULA3D_THREADS`. Every output, record and file
  is the same to the last bit:
  - in native, low-memory and float32 runs;
  - at 1, 2, 4, 8 and 12 threads;
  - checked by the same-bits gate and by tests on simulated volumes made to
    break it (cut boxes, oblique cells, NaN, infinities, ties, zeros of both
    signs, single precision).

  Where a zero of either sign could be a window's maximum or median, and at
  a node without a frame, the node goes to the node-at-a-time code, which
  stays as the reference. The stacked 3×3 matrix routines check a sample of
  their nodes against one call per node every time, and go one node at a
  time if a bit differs.

  On the demo (161³), app defaults, medians of 3 alternating runs, measured
  with the first unit size of 2¹⁹ voxels (the shipped 2¹⁷ holds a quarter
  of the memory and takes a little longer on large grids):
  - the node test takes 0.038 s instead of 0.091 s;
  - the punch stage 0.31 s instead of 0.35 s;
  - the whole run 3.30 s against 3.27 s, within the runs' spread.

  In low-memory mode (the browser's path, whose unit size did not change):
  - the node test takes 0.030 s instead of 0.088 s;
  - the punch stage 0.47 s instead of 0.53 s;
  - the whole run 5.45 s instead of 5.50 s.

  The gain grows with the number of nodes and peaks: the demo has 728
  nodes, and a grid over ±20 r.l.u. has about 69,000.

  Memory: a unit holds at most 2¹⁷ voxels of boxes (2¹⁶ in low-memory
  mode), about 54 B a voxel, and no unit makes a volume-sized array. The
  run's resident peak on the demo is 916 MiB against 914 MiB natively (with
  the 2¹⁹ units), and 729 MiB against 730 MiB in low-memory mode.
