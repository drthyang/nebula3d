- **Fix: the ΔPDF of a file without a unit cell uses the whole box.** A file
  that records no UB matrix is given the identity, which the window took for a
  cubic lattice. On a box that reaches unequally far along H, K and L, the
  window was then cut at the shortest reach along all three, and a note
  blamed the lattice. Now only r ≡ −r is taken: `"auto"` reaches the whole box,
  `"ellipsoid"` touches all six faces, and no such note is written.
  - On a constructed volume (±4, ±2 and ±5 r.l.u., step 0.2, a peak planted at
    a + b + c) the peak's full widths along a, b and c go from 0.52, 0.53 and
    0.51 to 0.28, 0.53 and 0.21 cell edges; with `"ellipsoid"` from 0.56, 0.57
    and 0.55 to 0.29, 0.56 and 0.23.
  - With a unit cell nothing changes, to the last bit. Nor does it without one
    on a box that reaches equally far along H, K and L, but for the last digits
    of some ellipsoids.
  - Without a cell but with symmetry operations declared, by the file or in the
    run's settings, that map one axis onto another or mix two (4/mmm, 6/mmm),
    the window is as before. Such a ΔPDF now records them (`window_symmetry`).
    Operations that only turn axes round (−1, 2/m, mmm) leave the whole box.
  - *Who is affected.* Anyone who read peak widths or heights off the ΔPDF of a
    file without a UB matrix on an unequal box. *How to recognise it.* The
    ΔPDF's log says "The window reaches zero at the shortest reach of the axes
    the lattice … maps onto each other" though the file has no cell. *What to
    do.* Run the pipeline again: it makes the ΔPDF anew by itself, once (the
    ΔPDF's calculation number is now 4). With operations declared that map one
    axis onto another or mix two there is nothing to do: a new run gives the
    same ΔPDF and the same line in its log.
