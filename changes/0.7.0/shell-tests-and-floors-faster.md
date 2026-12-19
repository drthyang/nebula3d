- **Faster ring shell tests, ring survey and shell floors, the same bits.**
  The ring stage's 3D shell test sorts its cells' values by key, then by
  value, with two stable radix sorts natively instead of a lexsort (the
  same order; low-memory mode, the browser's path, keeps the lexsort, which
  holds less). The pre-run ring survey reads each plane's shell profile
  from one stable sort of the plane, as the ring stage's first pass does.
  The shell floors behind the flatten check, and natively the `q_shell`
  backfill, sort their |Q| shell index as 16-bit integers, which numpy sorts
  by radix (the `q_shell` backfill keeps numpy's sort in low-memory mode,
  whose scratch is smaller).
  Every output, record and file is the same to the last bit, checked by
  the same-bits gate. On the demo (161³), with the app's defaults, a full
  run takes 4.77 s instead of 4.97 s (ring stage 3.24 → 3.04 s) and 5.78 s
  instead of 5.83 s in low-memory mode; the ring survey takes 1.02 s
  instead of 1.21 s, and 1.45 s instead of 1.71 s in low-memory mode; the
  `q_shell` backfill 0.25 s instead of 0.43 s natively. The whole run's peak
  memory (resident) went from 0.826 to 0.885 GiB natively (the radix sorts'
  scratch) and from 0.732 to 0.724 GiB in low-memory mode; the `q_shell`
  backfill's, on a 241³ float32 volume, rises by 18 MiB natively and stays
  as it was in low-memory mode.
