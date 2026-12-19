- **Faster preflight: one read of the raw volume, the Laue comparison's
  slabs on threads, and the UB check and the Laue comparison side by side,
  the same records.** Nothing either check computes changes: the UB check's
  and the Laue comparison's records are the ones before, to the last bit, at
  any thread count.
  - **One read and one trim.** The UB check trimmed a copy of the server's
    cached raw volume, and the Laue comparison read the file again and
    trimmed that. Natively both now read one trimmed copy of the cached
    volume (`server.volumes.trimmed_volume`), read only, made once while
    both run and kept only until the last of them ends. The comparison takes
    it only where the cached volume is what its own load would read (the
    run's precision, no symmetry sharing the trim); otherwise it reads the
    file as before.
  - **The Laue comparison's slabs on threads.** The class passes and the
    |Q|-shell reference go over the volume a slab of H planes at a time.
    Natively the slabs now run on threads, up to `NEBULA3D_THREADS` (default
    `min(8, cores)`) and no more than hold 7/8 GiB of working memory together
    (a slab of the class passes holds about 0.2 GiB, so they run on up to 4
    threads). A slab reads the volume and the masks, each through a
    gather of its own, and returns its share of the sums; the loop adds the
    shares in the slabs' order.
  - **Side by side in auto mode.** Natively auto mode's preflight starts the
    Laue comparison as its UB check starts, so the server computes both at
    once. The steps, their order and their results are as before: the
    comparison is still asked for, shown and kept in its own step. The two
    compute at once only while both read the one trimmed copy; where a
    check holds a volume of its own (low-memory mode, one thread, another
    edge trim or precision than the cached volume's, a symmetrised volume),
    the server runs them one after the other, as before, so it never holds
    more copies of a volume than it did.
  - On the demo (161³), on 8 threads: the Laue comparison takes 4.5 s
    instead of 6.3 s, and the UB check and the comparison together 4.5 s
    side by side instead of 6.4 s one after the other (the demo's UB check
    is 0.14 s; a class pass has seven slabs there, and a larger volume has
    more and gains more). Peak resident memory of the server process:
    1.22 GiB instead of 0.78 GiB, the slabs' budget (medians of 3, taken
    while other work ran on the machine). One thread: 6.3 s and 0.79 GiB,
    as before; low-memory mode: 6.3 s and 0.77 GiB, as before.
  - `NEBULA3D_THREADS=1` and low-memory mode (the browser's path) run each
    check as before, one slab at a time, with no more memory; the in-browser
    build starts nothing early.
