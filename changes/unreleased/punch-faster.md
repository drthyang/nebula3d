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
  of 0.56 s. Memory, resident, the punch stage run alone in a fresh
  process (medians of 3 to 5 runs), as the rise of the peak above the
  loaded volume: on the ring-removed demo volume, the punch's input in a
  run, 179 MiB instead of 172 MiB natively (the radix sort's scratch) and
  the same 172 MiB in low-memory mode; on the raw demo volume, 157 MiB
  instead of 135 MiB natively and the same 135 MiB in low-memory mode. In
  a full run in low-memory mode the punch adds the same 137 MiB as before.
