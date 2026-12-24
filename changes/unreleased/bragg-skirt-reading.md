- **The Bragg punch's run log now shows a skirt reading.** All three numbers
  are in units of the diffuse scatter. At 0.25 Å⁻¹ from bright peaks,
  “steady” estimates the part that does not grow with |Q| after allowing
  for peak brightness. “All of the halo” includes the growing part.
  Both compare radial and transverse readings and take the weaker group.
  The third number reads what remains at 0.40 Å⁻¹. For example:

  > skirt reading, 0.25 Å⁻¹ from the 100 brightest peaks, × the diffuse scatter: steady 3.2 · all of the halo 4.2 · 0.40 Å⁻¹ out 0.2 (133 of 400 peaks read)

  Nothing switches and nothing is recommended. You pick the footprint.
  The holes and output files are unchanged.

  The split into a steady part is approximate, and comparing the two numbers
  does not show every problem. Part of a strong halo that grows with |Q|, as
  thermal diffuse does, can count as steady; all of the halo is then larger.
  A rod along one crystal axis, or a halo on a few very strong peaks, can
  raise steady while all of the halo stays near zero. A halo missing the
  radial direction reads near zero in both. One missing a transverse
  direction, or lying on one side of the peaks only, raises both, so the
  comparison does not show it. Steady can also read somewhat above
  all of the halo for an even halo.

  A skirt still standing beyond 0.4 Å⁻¹ reads low. The peak's own background
  is taken there at the default reach. Ellipsoid and search-only runs have
  no reading. Wide peaks, coarse grids or nearby nodes can prevent it.
  The Tail-following footprint also reports its learned profile and H guard.
  The Footprint tooltip points to the reading.
