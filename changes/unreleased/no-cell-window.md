- **Fix: the ΔPDF of a file without a unit cell uses the whole box.** A file
  that records no UB matrix is given the identity, which the window took for a
  cubic lattice, so it could be cut at the shortest reach along H, K and L.
  Now only r ≡ −r is taken: `"auto"` reaches the whole box, `"ellipsoid"`
  touches all six faces, and no note speaks of a lattice.
  - **Symmetry operations declared**, by the file or in the run's settings:
    where they map one axis onto another or mix two, the window takes their
    symmetry. 4/mmm cuts H and K to the shorter of the two and leaves L; 6/mmm
    gives the ellipsoid, also on a box that reaches equally far along H, K and
    L. Such a ΔPDF records the operations in its run log `window_symmetry`,
    and its note, where there is one, names them. Operations that only change
    the axes' signs (−1, and 2/m and mmm set along H, K and L) leave the whole
    box. Operations with a coefficient above 10,000 are too large to shape the
    window: they are ignored for it, and the run and the Q–R page say so.
  - On a constructed volume (±4, ±2 and ±5 r.l.u., step 0.2, a peak planted at
    a + b + c) the peak's full widths along a, b and c, in cell edges, read by
    straight lines between the ΔPDF's own points (0.12, 0.24 and 0.09 apart):

    | Window | Declared | 0.7.0 | Website before this | Now |
    |---|---|---|---|---|
    | `"auto"` | none, mmm | 0.27, 0.53, 0.21 | 0.52, 0.53, 0.51 | 0.27, 0.53, 0.21 |
    | `"auto"` | 4/mmm | 0.27, 0.53, 0.21 | 0.52, 0.53, 0.51 | 0.52, 0.53, 0.21 |
    | `"auto"` | 6/mmm | 0.27, 0.53, 0.21 | 0.52, 0.53, 0.51 | 0.56, 0.57, 0.23 |
    | `"ellipsoid"` | none, mmm | 0.56, 0.57, 0.55 | 0.56, 0.57, 0.55 | 0.29, 0.56, 0.23 |
    | `"ellipsoid"` | 4/mmm, 6/mmm | 0.56, 0.57, 0.55 | 0.56, 0.57, 0.55 | 0.56, 0.57, 0.23 |
  - *Who is affected.* Files without a UB matrix, or with the identity as one,
    only; with a unit cell nothing changes, to the last bit. Values can change
    - for users of 0.7.0 or earlier, on a box that reaches unequally far along
      H, K and L, where the window was an ellipsoid: with `"ellipsoid"`, and
      with `"auto"` where the measured region ends inside the box. Where it
      fills the box, `"auto"` already reached the whole box;
    - for them too, with declared operations that mix two axes (6/mmm), or that
      map two axes onto each other whose reaches differ (4/mmm on ±4, ±2);
    - for users of the website and of the development version, in all of those,
      and with `"auto"` on any box that reaches unequally far.
    `"separable"` does not change. On a box that reaches equally far, an
    `"ellipsoid"` can differ in its last digits.
  - *How to recognise it.* The ΔPDF's log `window_shape` says `ellipsoid`, on
    such a box and a file without a cell; or, made on the website, its log says
    "The window reaches zero at the shortest reach of the axes the lattice …
    maps onto each other". Where operations are declared neither need be there:
    go by the operations and the box.
  - *What to do.* Run the pipeline again. It makes every ΔPDF of a file without
    a cell that an earlier version made anew, once, whether its values change
    or not (the ΔPDF's calculation number is now 4). It also does when the
    operations its input declares are no longer those the ΔPDF records.
  - For such an older ΔPDF the Q–R page says "This page uses a newer transform
    than the one that made …, so run the 3D-ΔPDF again."
    "The symmetry operations … records differ from those this page uses"
    means that the file or the record has changed since.
  - Whether declared operations make a group is now decided in exact integers,
    with a cell too. Coefficients near 2⁶³ could overflow and pass for a
    symmetry; such operations are refused with the reason. Every other group
    is taken as before, but for huge coefficients (2⁵⁰ on a small grid), which
    can be refused although the grid would still map exactly.
