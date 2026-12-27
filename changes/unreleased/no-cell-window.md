- **Fix: the ΔPDF of a file without a unit cell uses the whole box.** A file
  that records no UB matrix is given the identity, which the window took for a
  cubic lattice. On a box that reaches unequally far along H, K and L, the
  window was then cut at the shortest reach along all three, and a note
  blamed the lattice. Now only r ≡ −r is taken: `"auto"` reaches the whole box,
  `"ellipsoid"` touches all six faces, and no such note is written.
  - On a constructed volume (±4, ±2 and ±5 r.l.u., step 0.2, a peak planted at
    a + b + c) the peak's full widths along a, b and c go from 0.52, 0.53 and
    0.51 to 0.28, 0.53 and 0.21 cell edges; with `"ellipsoid"` from 0.56, 0.57
    and 0.55 to 0.29, 0.56 and 0.23. They are read by straight lines between
    the ΔPDF's own points, 0.12, 0.24 and 0.09 cell edges apart.
  - With a unit cell nothing changes, to the last bit.
  - **Symmetry operations declared**, by the file or in the run's settings:
    where they map one axis onto another or mix two, the window takes their
    symmetry. 4/mmm cuts H and K to the shorter of the two and leaves L (on
    that volume 0.52, 0.53 and 0.21); 6/mmm gives the ellipsoid (0.56, 0.57 and
    0.23), and that also on a box that reaches equally far along H, K and L.
    Such a ΔPDF records the operations in its run log `window_symmetry`, and
    its note, where there is one, names them. Operations that only change the
    axes' signs (−1, 2/m, mmm) leave the whole box; those of a cubic lattice
    leave the window as it was.
  - *Who is affected.* Anyone who read peak widths or heights off the ΔPDF of a
    file without a UB matrix, made with the window shape `"auto"` (and a taper)
    or `"ellipsoid"`, either on a box that reaches unequally far along H, K and
    L, or on any box with operations declared that mix two axes, as 6/mmm does.
    Not affected: `"separable"`, and an equal box without such operations, but
    for the last digits of some ellipsoids.
  - *How to recognise it.* With `"auto"` on an unequal box the ΔPDF's log says
    "The window reaches zero at the shortest reach of the axes the lattice …
    maps onto each other" though the file has no cell. With `"ellipsoid"`, and
    with 6/mmm on an equal box, the log says nothing: go by the file (no UB
    matrix), the box and the window shape above.
  - *What to do.* Run the pipeline again: it makes such a ΔPDF anew by itself,
    once (the ΔPDF's calculation number is now 4).
  - The Q–R page makes the ΔPDF with the operations the run took. For an older
    ΔPDF whose window has changed it says "… was made by an earlier version,
    with another window: this page shows the ΔPDF a new run makes". It also
    says so when it cannot know the run's operations, or when the ΔPDF's record
    of them is damaged or contradicts the input.
