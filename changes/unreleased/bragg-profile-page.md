- **Bragg profile page: the population by axis, classes, a searchable table,
  and the peak beside them** (console only; the punch, its record and the
  API are unchanged).
  - **Resolution function.** The measured widths against |Q| are drawn one
    panel per width axis (ρ, θ, φ or a\*, b\*, c\*) on a shared |Q| axis,
    linear or log, in place of one cloud of three colours. Each panel has the
    widths' histogram in its right margin (the separate histogram panel and
    its Gaussian fit are gone), the half-voxel floor, and a **trend**. The
    dots are drawn on a canvas, every peak of the profile.
  - **The trend** is a straight line through the lower quartile of the
    measured widths in bins of |Q| (Theil–Sen through up to 12 bins of equal
    count; widths at the floor and unmeasured peaks left out), level beyond
    the first and last bin. It is the lower quartile, not the median, because
    a profile can hold a second, broader population of peaks: where that
    population is near half of a bin, the bin's median falls on neither. On
    constructed peaks the line returns a level population's lower quartile
    exactly, a known slope exactly, and is not moved by a broad population
    sharing every bin or by two of twelve bins holding only broad peaks
    (`braggPopulation.test.ts`).
  - **Classes.** Each peak has one: not measured; else broader than trend (a
    measured width over 1.5×, 2× or 3× the trend at its |Q|, chosen on the
    plot, 2× to start); else resolution-limited (a width at the half-voxel
    floor); else as the trend. The summary row counts them, and a class
    filters the plot and the table. A peak at the floor on one axis and
    broader on another is now counted as broader, so the resolution-limited
    count can be lower than the old stat's. NEBULA Pilot's own classes
    (`bragg_peaks`, the Highlights) are unchanged: it still calls every
    measured peak that is not resolution-limited "broadened".
  - **Peak table.** Every peak (the 400-row limit is gone; only the rows in
    view are in the page), sorted by any column's header, narrowed by a find
    box that takes the start of an hkl, stepped with ↑ ↓, Page Up / Down, Home
    and End. New columns: significance, the largest measured ÷ trend, and the
    pass that found the peak where the record has it. The old *width* sort
    ordered by the second axis only.
  - **Peak panel.** Stays in view beside the plot and the table. It names the
    peak's class and says in one sentence where its widths stand; lists |Q|,
    intensity, background, significance and footprint; steps with ‹ › in the
    table's order; and gives per axis the punch radius, the measured width,
    the trend at the peak's |Q| and their ratio. The slice titles no longer
    reuse the three axis colours, and in the spherical frame an arrow on each
    slice shows the direction of Q (the ρ axis).
  - The page opens on the most significant peak whose width was measured (it
    opened on the first peak in the record), and a peak stays selected when
    *Integer HKL only*, a class or the find box changes what is listed.
  - The summary's median widths are of the measured widths only; before, a
    peak with no measured width entered with its punch radius.
