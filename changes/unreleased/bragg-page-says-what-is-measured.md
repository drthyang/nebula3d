- **Bragg profile page: says what is measured.** Page text and the peak the
  page opens on; no recorded number changes, and NEBULA Pilot reads the same
  record in the same words as before.
  - A width under the half-voxel floor is no longer printed as a number
    (*0.000 Å⁻¹*, *0.00×* the trend). It reads *under 0.038* (the floor), and
    its ratio to the trend reads —. For a record on the spherical frame the
    floor is half a voxel along each axis, from the volume's grid as the punch
    tests it, checked against the record's own flags; otherwise it is the
    estimate as before, labelled an estimate.
  - A peak with no width reads *too sharp or too weak to measure*, not *not
    measured*: no width is recorded when the peak's core is under 3 voxels or
    does not rise above the background.
  - The page opens on the most significant peak with three real widths that is
    whole inside the volume, where the record has one; before, it opened on the
    most significant peak with any width, which on the demo is a peak on the
    volume's face with two widths at the floor.
  - *Measured* is labelled: a half-width at 2.5 σ of the peak's core (the
    punch's default multiple).
  - The plot is titled *Peak width against |Q|* (it was *Resolution function*).
    Its θ and φ panels say which direction each is, its legend lists only what
    is drawn and names the ticks and the bars, and the slices' legend does the
    same. Each slice is headed by its fixed index and names its two axes with
    their unit, at every size.
  - Amber now means the ρ axis only: the resolution-limited class is a grey
    ring. The classes have one plain line; the detail is behind **?**.
