- **Faster ring removal and flatten, the same bits.** The pooled ring stage
  now bins each plane's |Q| once and sorts its values once for both of its
  profiles (a stable radix sort that returns numpy's own order); natively, it
  lays out the lanes its weighted median sorts contiguously, and keeps every
  voxel's direction cell across the passes that judge the shells. The flatten
  sorts its shell index as 16-bit integers, which numpy sorts by radix. Every
  output, record and file is the same to the last bit, checked by the
  same-bits gate; the weighted median's sort is the same call on the same
  values in the same order. On the demo (161³) a full run takes 4.95 s instead
  of 6.41 s with the app's defaults (ring stage 4.49 → 3.21 s, flatten
  0.29 → 0.10 s), and 5.79 s instead of 6.64 s in low-memory mode, the
  browser's path, with no more memory in either.
