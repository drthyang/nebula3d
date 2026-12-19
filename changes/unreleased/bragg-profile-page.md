- **Bragg profile page: slices that show the peak, taller width panels, less
  text in sight, and a card on a clicked peak.** No reported number changes,
  and NEBULA Pilot's tools and text are as they were.
  - **Colour.** The peak slices open on *asinh* (was *lin*, where Auto's vmax,
    well under the peak, left a saturated dot on black); *lin* and *log* are
    one click away. On every page the colour bar takes the room its header row
    has, from 180 px to 460 px (was 180 px), and stays linear in the value;
    *Brightness* is a 150 px slider in steps of 0.02 stops (was 96 px, 0.05)
    and reads to two decimals. On the Bragg profile page, in a window from
    1100 px up to 1360 px wide, the colormap and the colour range keep the
    first line and the scale, *Auto* and *Brightness* take the second; the
    other pages wrap only when they must, as before. A page 560 px wide or
    narrower (a phone) is sized as before.
  - **Width panels.** Each of the three stacked panels is 0.4 of the plot's
    width high, 170–240 px (was a fifth, 112–150 px): 207 px in a 1440 × 900
    window and 179 px at 1280 × 800.
  - **Information.** The selected peak's panel gives the sentence on its
    widths first, then \|Q\|, intensity and significance, the slices, and the
    measured width and measured ÷ trend per axis. Background, footprint, which
    pass found it, the punch ellipsoid and the trend are behind **More**. The
    median widths, the \|Q\| range, the source, the punch's settings, the
    floor, the lattice and the grid are one closed line at the foot, **Run
    details**; the *UB turn* line stays under the summary when the punch found
    a turn and is under *Run details* otherwise. The plot's legend keeps the
    trend, its multiple and the floor (the class marks are the summary's
    chips). A field the record does not hold keeps its row: *not recorded*,
    or *not measured* for the widths of a peak that could not be measured.
  - **Said as it is.** The row that read *Punch radius* is now *Punch
    ellipsoid*, with a second line that says what the recorded ellipsoid is
    to the hole as cut, by the peak's fit kind; the slices' legend names the
    drawn ellipse the same way. For a learned footprint (*own*, *profile*)
    it reads *before the H guard*: along H (and H's symmetry images when a
    symmetry is declared) the hole of a peak on a node is trimmed afterwards
    to ±0.12 r.l.u. about the node (the integer-H guard's default). For the
    *ellipsoid* footprint's fitted peaks and for peaks with no fit of their
    own it reads *as recorded: the hole is this or larger*: the hole is that
    ellipsoid enlarged by the intensity scaling, the φ-tail and the margin,
    as far as the run set them (none can shrink it, and the record holds
    none of them), and then trimmed by the guard. The row
    was never the hole as cut. The plot's *floor* is labelled an estimate:
    it is read off the record's resolution-limited flags, and the record
    does not hold the pad each width was tested against; *Run details* gives
    it per axis, with "—" for an axis that has none. On the slices the floor
    ellipse is drawn only for a record on the reciprocal axes: a spherical
    record's flags are ρ, θ and φ's, and pairing them with widths along H, K
    and L, as the page did, gave an ellipse that meant nothing (the demo drew
    none either way).
  - **Fix: a punch ellipse drawn turned by 90°.** For an ellipsoid along H, K
    and L, rounding could exchange the two half-widths of the ellipse drawn
    on a slice. On the demo that was 28 of 414 drawn sections, by at most
    4.8 % of the half-width, under one pixel.
  - **Click a peak.** A click or tap on a recorded peak in one of the three
    slices opens its card beside the click: hkl and class, the sentence, its
    centre, facts and widths. The record holds no fit-quality number, so the
    card shows class, significance (σ) and measured ÷ trend under those names.
    The pointer becomes a hand over a peak that can be clicked, and a thin
    ring outlines the area that responds: the peak's punch ellipse, and never
    less than 10 px about its centre (22 px for a finger). Peaks too close to
    tell apart are listed, each with its centre and \|Q\|, to pick from. The
    card stays clear of the clicked peak wherever the window allows, and a
    zoom or a pan closes it for good. *Show this peak* makes it the page's
    peak. Enter on a focused slice opens the card of the peak nearest the
    centre of the view; Esc closes it. With *Box zoom* armed no card opens.
    The other pages' slices are unchanged.
