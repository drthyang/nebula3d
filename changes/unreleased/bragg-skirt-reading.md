- **The Bragg punch's run log now shows a skirt reading.** It reports the
  steady halo around bright peaks, all of their halo, and what remains
  farther out, in units of the diffuse scatter. For example:

  > skirt reading, 0.25 Å⁻¹ from the 100 brightest peaks, × the diffuse scatter: steady 3.2 · all of the halo 4.2 · 0.40 Å⁻¹ out 0.2 (133 of 400 peaks read)

  A steady skirt in every direction can suggest the Tail-following footprint:

  > hint: a steady skirt in every direction (3 or more × the diffuse scatter). The Tail-following footprint follows it; this hole leaves it as a rim. Nothing was switched: the choice is yours

  Nothing switches: the holes and output files are unchanged. The hint needs
  the steady part and the medians of all six sides of the peaks to read 3 or
  more, each side from at least 20 of the same bright peaks. It stays silent
  for halos that grow as |Q|² or faster; growth as |Q| can still give it. An
  even halo just above 3 can give no hint. A skirt still standing beyond
  0.4 Å⁻¹ reads low, because the peak's own background is taken there at the
  default reach. If Tail-following would cut the same hole, the log says so
  instead of giving a hint. Wide peaks, coarse grids or nearby nodes can
  leave too few usable directions. The reading does not appear in Ellipsoid
  runs or search-only runs. The Tail-following footprint also reports its
  learned profile and H guard in the log, and the Footprint tooltip points
  to the reading.
