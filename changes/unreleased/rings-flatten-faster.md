- **Faster ring removal and flatten, the same bits.** The pooled ring stage
  now bins each plane's |Q| once and sorts its values once for both of its
  profiles (a stable radix sort that returns numpy's own order); natively, it
  lays out the lanes its weighted median sorts contiguously, and keeps every
  voxel's direction cell across the passes that judge the shells. The flatten
  sorts its shell index as 16-bit integers, which numpy sorts by radix. Every
  output, record and file is the same to the last bit, checked by the
  same-bits gate; the weighted median's sort is the same call on the same
  values in the same order. On the demo (161³), with the app's defaults, a full
  run takes 4.97 s instead of 6.38 s (ring stage 4.47 → 3.23 s, flatten
  0.29 → 0.10 s), and 5.78 s instead of 6.59 s in low-memory mode, the
  browser's path. The whole run's peak memory (resident) was measured too: it
  went from 0.887 to 0.815 GiB natively and from 0.735 to 0.728 GiB in
  low-memory mode.
