- **Fix: the automatic ΔPDF window has the lattice's symmetry on an unequally
  cropped tetragonal or cubic box (ΔPDFs change there).** With
  `window_shape="auto"` (the default), a box whose axes the lattice maps onto
  each other kept the product of one window per axis, each over its own
  axis. That window has the lattice's symmetry only when those axes reach
  equally far from Q = 0. On a tetragonal or cubic box cropped unequally
  (4/mmm with `crop_hkl=(4, 8, 8)`, say), the ΔPDF was not symmetric. On a
  synthetic volume symmetric to round-off, equivalent vectors differed by
  0.13 to 0.15 % of the strongest correlation at (4, 8, 8), 21 % at
  (6, 8, 8) and 51 % at (2, 4, 8). Now, along every axis the lattice maps
  onto a shorter one, the window reaches zero at that shorter reach, exactly
  as along it, and the ΔPDF is symmetric to round-off.
  - The data beyond that reach get no weight. With `crop_hkl=(4, 8, 8)` on
    4/mmm the window keeps 0.50 of its weight and the resolution along b
    goes from 0.51 to 1.02 Å, as along a; one voxel short, 0.98; on m-3m
    at (4, 8, 8), 0.25. (The ellipsoid, the first form of this fix, kept
    0.45, 0.88 and 0.23, at 1.11 Å.)
  - The ΔPDF's record says why, in a new `window_note` log, and the run's
    log says it too; `window_shape="separable"` keeps the window over the
    whole box.
  - Two reaches are equal when they differ by at most 0.001 of a step, the
    tolerance the transform takes for Q = 0 on its centre bin. The
    lattice's symmetry is read from the UB to 5 % of its metric, so a
    nearly tetragonal cell (b/a within about 2.5 % of 1) is cut as a
    tetragonal one.
  - Boxes whose swapped axes reach equally far (an equal box, a tetragonal
    box whose short axis is c), cells whose symmetry swaps no two axes
    (orthorhombic, and monoclinic or triclinic ones without two equal axes;
    a monoclinic cell with a = c swaps H and L), hexagonal cells, an
    explicit `"separable"` or `"ellipsoid"`, and `apodization="none"` are
    computed as before, to the last bit.
  - Along every axis of a swapped set, the shortest included, the taper is
    the same function of h about Q = 0, so an even axis keeps the symmetry
    too; where the axes' steps differ their grids hold different h, and
    0.12 % is left between the profiles along a and b on a 0.3 against 0.25
    step, which no window removes.
  - The ΔPDF's calculation number is now 2. A ΔPDF made before is made once
    more, with the reason in the stage track, only where this changes it:
    made with `"auto"` and a window, on a box whose swapped axes are
    unequal, whichever window it took (where the coverage ends inside the
    box, the build before could take the ellipsoid and this one the cut
    separable window). That is read from its input file's axes
    (either layout) and the recorded crop. A ΔPDF whose input cannot be
    read so is made again too. Every other ΔPDF stays valid.
