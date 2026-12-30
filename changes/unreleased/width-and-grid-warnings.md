- The correlation length panel warns when equivalent axes have unequal
  resolution widths, even if the fit then finds no decay. The more the
  widths differ, the larger the error in the lengths can be.
- The UB check warns that the turn can be wrong when 1.5 times the longest
  voxel edge exceeds the search radius. A pass becomes “attention”. The
  regrid carries the warning whether it writes a file or refuses after the
  check. The numbers and the rules for writing a file stay the same.
