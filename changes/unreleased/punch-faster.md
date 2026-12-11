- **Faster Bragg punch, the same bits.** The punch does the same arithmetic
  fewer times: its shell statistics sort the |Q| shell index as 16-bit
  integers, which numpy sorts by radix (natively; low-memory mode, the
  browser's path, keeps numpy's sort, whose scratch is smaller); the Bragg
  profile record measures each peak's core once instead of twice; the
  spherical frame's cross products are written out and the last frame is
  kept, so the node test computes it once per node instead of up to four
  times; the medians of small windows skip `np.median`'s Python wrappers
  (the same partition and the same mean, so a −0.0 middle still gives
  +0.0); the integer-H guard's symmetry forms are made once per punch
  instead of once per peak; and the windows' H, K, L coordinates are three
  broadcasting axes instead of `np.meshgrid`'s copies. The ring profiles of
  the trimmed-mean, winsorized-mean and Huber estimators (scripts and the
  Python API; the console uses the median) group their shells by a radix
  sort too, in both modes. Every output, record and file is the same to
  the last bit, checked by the same-bits gate after each change. On the
  demo (161³), with the app's defaults, the punch stage takes 0.29 s
  instead of 0.57 s and a full run 4.53 s instead of 4.80 s; with the
  symmetry average and the profile footprint, 0.39 s instead of 0.68 s
  (full run 5.37 s instead of 5.64 s); in low-memory mode 0.47 s instead
  of 0.56 s. Memory (resident): the punch stage alone peaks at 0.381 GiB
  instead of 0.366 GiB natively (the radix sort's scratch) and at the same
  0.366 GiB in low-memory mode, where the punch adds the same 137 MiB to a
  full run as before.
