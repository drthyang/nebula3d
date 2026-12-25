- **Fix: the Laue comparison no longer reads the raw file a second time when
  the UB check's read ends just as it asks.** The comparison looked for the
  volume in the server's memory, then for a read under way. A read that ended
  between the two was missed, so the comparison read the file again and the two
  checks ran one after the other instead of side by side. It now looks in memory
  once more. The results are the same either way.
