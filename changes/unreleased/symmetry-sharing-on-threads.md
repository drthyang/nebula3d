- **Faster symmetry sharing: its blocks of H planes on threads, the same
  bits.** With a declared or averaged symmetry, the stages make their
  decisions and values the same on every symmetry-equivalent voxel
  (`GridSymmetry.orbit_any` and `orbit_mean`). Their blocks of H planes now
  run on threads natively, up to `NEBULA3D_THREADS` (default
  `min(8, cores)`): `orbit_any`'s for every group, `orbit_mean`'s for every
  group whose operations map L to ±L alone (hexagonal, tetragonal,
  orthorhombic, monoclinic). A block reads its inputs and writes nothing;
  the loop writes each block's outputs, `orbit_mean`'s after the last
  block, since an orbit spans blocks, so every output is the serial run's,
  to the last bit, at any thread count. `orbit_mean` on the other groups
  (cubic, rhombohedral axes), whose chunks read what earlier chunks wrote,
  and in low-memory mode, which writes each block's means to their orbits
  at once, runs in turn as before. `NEBULA3D_THREADS=1` and low-memory mode
  (the browser's path) run the serial loop, with no block copy and no more
  memory than before.
  - On the demo (161³) averaged over mmm, on 8 threads: a full run takes
    4.65 s instead of 5.13 s, and the sharing (three means, four unions)
    0.25 s instead of 0.69 s. Peak resident memory of the run: 974 MiB
    instead of 934 MiB (medians of 3, taken while other work ran on the
    machine). A block of `orbit_mean` holds about 51 planes' worth of
    temporaries (`orbit_any`'s about 8, or 60 on a cubic group), so the
    threads add up to (threads − 1) of those: on the demo at 321³ the two
    routines alone peak 287 MiB higher on 8 threads, 429 MiB higher on 12.
    One thread and low-memory mode: the same time, and no more memory.
  - The same-bits gate gains a leg, the second settings in low-memory mode,
    so the sharing is gated in lean memory on every pull request. The
    same-bits test runs the demo averaged over mmm at 1, 2, 4, 8 and 12
    threads, as far as the cores go; in Pyodide, which has no threads, the
    thread-count tests keep their 1-thread case and skip the others.
