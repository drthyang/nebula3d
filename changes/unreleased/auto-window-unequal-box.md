- **Fix: the automatic ΔPDF window has the lattice's symmetry on an unequally
  cropped tetragonal or cubic box (ΔPDFs change there).** With
  `window_shape="auto"` (the default), a box whose axes the lattice maps onto
  each other kept the product of one window per axis. That window has the
  lattice's symmetry only when those axes reach equally far from Q = 0. On a
  tetragonal or cubic box cropped unequally (4/mmm with
  `crop_hkl=(4, 8, 8)`, say) the ΔPDF was not symmetric: equivalent vectors
  differed by 0.13 to 0.15 % of the strongest correlation at (4, 8, 8),
  and by 20 % at (4, 6, 8), on a synthetic volume symmetric to round-off. `"auto"`
  now takes the ellipsoid there, as it does on hexagonal cells, and the
  ΔPDF is symmetric to round-off.
  - The ΔPDF's record says why, in a new `window_note` log, and that
    `window_shape="separable"` keeps the separable window.
  - Two reaches are equal when they differ by at most 0.001 of a step, the
    tolerance the transform takes for Q = 0 on its centre bin. Equal boxes,
    tetragonal boxes whose short axis is c, orthorhombic, monoclinic,
    triclinic and hexagonal cells, an explicit `"separable"` or
    `"ellipsoid"`, and `apodization="none"` are computed as before, to the
    last bit.
  - What it costs: the ellipsoid fits inside the shortest reach, and the
    data beyond it get no weight. With `crop_hkl=(4, 8, 8)` on 4/mmm the
    window's weight is 0.45 of the separable window's and the resolution
    along b coarsens from 0.51 to 1.11 Å (along a, 1.02 to 1.11 Å); on m-3m
    the weight is 0.23, and b and c both coarsen.
  - The ΔPDF's calculation number is now 2. A ΔPDF made before is made once
    more, with the reason in the stage track, only where this changes it:
    made with `"auto"` and a window, the separable window taken, and its
    box's swapped axes unequal (read from its input file's axes and the
    recorded crop). A ΔPDF whose input cannot be read so is made again too.
    Every other ΔPDF stays valid.
