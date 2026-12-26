- **Fix, a known error since 0.6.0: a correlation length corrected for three
  different resolution widths was wrong on cells that are not right-angled.**
  Three widths are now what one reads off the data: the widths of a sharp
  Bragg peak on straight cuts along a\*, b\* and c\*. The fit had built the
  damping from them in a way that no longer gave these widths back on
  hexagonal, trigonal, rhombohedral, monoclinic and triclinic cells.
  - *Who is affected.* Lengths from the *Correlation lengths…* panel of the
    3D-ΔPDF page, or from `correlation_lengths`, in 0.6.0 and 0.7.0, when
    three widths that are not all equal were typed in and an angle of the cell
    is not 90°. Two equal widths and a different one count too. Lengths on
    cubic, tetragonal and orthorhombic cells are the same to the last bit.
  - *How to recognise it.* The panel lists three resolution widths that are
    not all equal, and α, β or γ is not 90°. The result alone may look normal.
  - *What to do.* Compute the length again. Nothing is saved with the volume
    and no pipeline stage uses it, so no run has to be repeated.
  - The ceiling, the length at or above which ξ is not measured, now follows
    from the same peak. It can be a little lower than the widest typed width
    gives, because a tilted peak can be widest between the axes.
  - On monoclinic and triclinic cells three widths do not fix how the peak is
    tilted. The fit assumes a tilt there; the panel and the documentation say
    so.
  - Constructed volumes with 12 Å planted in every direction, the widths given
    and the cell's symmetry declared. The three principal lengths (Å), before
    and after:

    | cell | FWHM along a\*, b\*, c\* (Å⁻¹) | before | now |
    |---|---|---|---|
    | hexagonal | 0.15, 0.15, 0.08 | 11.8, 11.8, 10.6 | 12.0, 12.0, 12.0 |
    | trigonal | 0.15, 0.15, 0.10 | 13.1, 13.1, 11.3 | 12.0, 12.0, 11.9 |
    | monoclinic (β = 115°) | 0.08, 0.12, 0.16 | 12.7, 11.8, 10.7 | 12.0, 12.0, 12.0 |
    | triclinic | 0.16, 0.08, 0.12 | 12.7, 12.1, 11.0 | 12.1, 12.0, 12.0 |
