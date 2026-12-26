- **Fix, a known error since 0.6.0: a correlation length corrected for three
  different resolution widths could be wrong on cells that are not
  right-angled.**
  Three widths are now what one reads off the data: each the FWHM of a sharp
  Bragg peak on a straight cut through its centre along a\*, b\* or c\*. The
  peak the fit built from them had these widths before too, but not the right
  shape between the axes:
  - On hexagonal and trigonal cells it broke the cell's symmetry. With 0.15,
    0.15, 0.08 Å⁻¹ on a hexagonal cell its width along b\*−a\*, equivalent to
    a\*, was 0.106; it is 0.15 now.
  - On every cell that is not right-angled the peak did not become round as the
    three widths became equal. It does now.
  - On monoclinic and triclinic cells the old and the new peak are two shapes
    with the same three widths. The new one is the better assumption, for the
    reason above, not a proven one.
  - *Who is affected.* Lengths from the *Correlation lengths…* panel of the
    3D-ΔPDF page, or from `correlation_lengths`, in 0.6.0 and 0.7.0, when
    three widths that are not all equal were typed in and an angle of the cell
    is not 90°. Two equal widths and a different one count too. Lengths on
    cubic, tetragonal and orthorhombic cells are the same to the last bit.
  - *How to recognise it.* The panel lists three resolution widths that are
    not all equal, and α, β or γ of your cell is not 90° (the panel does not
    show the angles). The result alone may look normal.
  - *What to do.* Compute the length again. Nothing is saved with the volume
    and no pipeline stage uses it, so no run has to be repeated.
  - The ceiling, the length at or above which ξ is not measured, now follows
    from the same peak where the resolution sets it. It can be lower than the widest typed width gives,
    because a tilted peak can be widest between the axes: on a monoclinic
    cell, for widths up to a factor of 3 apart, by up to 1 % at β = 100°, 5 %
    at 115° and 14 % at 130°. The panel's words on it no longer say that no
    vector past it is fitted: with three different widths, vectors past it can
    be fitted in the directions where the peak is narrower.
  - On rhombohedral, monoclinic and triclinic cells, and on any cell when the
    peak breaks the cell's symmetry, three widths do not fix the peak's shape.
    The fit assumes one there; the panel and the documentation say so. If the
    real peak is another one, the lengths are still off: on a rhombohedral cell
    (72°) with a peak of 0.16 Å⁻¹ across [111] and 0.08 along it, 12 Å planted
    gives 15.5, 10.7 and 10.7 Å.
  - Give equal widths along axes that the declared symmetry makes equivalent
    (a\* and b\* on a hexagonal cell). If yours differ there only by the scatter
    of the measurement, type their mean; a peak that is really wider along one
    of them does not have the declared symmetry, and no single number corrects
    for it. Different widths are taken as typed, without a warning, as before,
    and the error can grow as they differ more: with 0.16, 0.08, 0.11 on
    hexagonal volumes, 12 Å planted read between about 8 and 17 Å in our
    examples.
  - Constructed volumes with 12 Å planted in every direction, the widths given
    and the cell's symmetry declared. The three principal lengths (Å), before
    and after. The monoclinic and triclinic volumes hold the peak the fit now
    assumes; with the one it assumed before, the monoclinic row reads 12.0,
    12.0, 12.0 before and 12.8, 11.3, 10.7 now:

    | cell | FWHM along a\*, b\*, c\* (Å⁻¹) | before | now |
    |---|---|---|---|
    | hexagonal | 0.15, 0.15, 0.08 | 11.8, 11.8, 10.6 | 12.0, 12.0, 12.0 |
    | trigonal | 0.15, 0.15, 0.10 | 13.1, 13.1, 11.3 | 12.0, 12.0, 11.9 |
    | monoclinic (β = 115°) | 0.08, 0.12, 0.16 | 12.7, 11.8, 10.7 | 12.0, 12.0, 12.0 |
    | triclinic | 0.16, 0.08, 0.12 | 12.7, 12.1, 11.0 | 12.1, 12.0, 12.0 |
