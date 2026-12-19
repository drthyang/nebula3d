- **Faster UB check on a large volume: its nodes are measured on worker
  processes, the same record.** The check measures every Bragg node three
  times, each from the volume alone, in a loop that threads do not speed
  up. Natively, on a volume past a size gate, the nodes are now measured on
  worker processes and gathered in the nodes' order: the record is the one
  before, to the last bit, at any number of processes.
  - **The workers read the check's trimmed copy from shared memory**, so
    no further copy of the volume is made, and the UB check and the Laue
    comparison still hold as many copies as before. The memory has no name,
    so nothing can be left behind if the server is stopped or killed.
  - **A worker is a small separate Python** that loads numpy and the
    node's code only: it starts in a few hundredths of a second and holds
    about 30 MiB of its own. As many as `NEBULA3D_THREADS` (default
    `min(8, cores)`), at most 4, and at most 3 where `NEBULA3D_THREADS`
    is set above 8: the cap keeps the server's preflight
    within its memory, and beside the Laue comparison, which takes longer,
    more workers would not end the two any sooner.
  - **Small volumes, the browser, low-memory mode and
    `NEBULA3D_THREADS=1` run as before**, with no process. The gate is
    25 million voxels read by the widest pass, about 1.7 s of the serial
    check at the demo crystal's rate; the demo stays serial at any size
    (0.13 s at 161³).
  - **If a worker fails**, the pool is ended and the nodes are measured by
    the serial loop, with the same result and a warning on the server's
    log. Workers end with the check, and with the server.
