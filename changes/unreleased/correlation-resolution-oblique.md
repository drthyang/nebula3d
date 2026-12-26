- **Fix, a known error since 0.6.0: a correlation length corrected for one
  resolution width was wrong on cells that are not right-angled.** One width
  means the resolution is the same in every direction and damps the ΔPDF by
  `exp(−σ_Q²·r²/2)`. On hexagonal, trigonal, monoclinic and triclinic cells
  the fit made that damping too strong in some directions and too weak in
  others, and it kept or left out the wrong vectors at the limit of the
  resolution. The lengths came out too long or too short, by an amount that
  depends on the direction.
  - *Who is affected.* Lengths from the *Correlation lengths…* panel of the
    3D-ΔPDF page, or from `correlation_lengths`, in 0.6.0 and 0.7.0, when one
    *Resolution FWHM* (or three equal ones) was typed in and an angle of the
    cell is not 90°. Three widths that are not all equal are another case: see
    the end. Lengths without a width, and all lengths on cubic, tetragonal and
    orthorhombic cells, are the same to the last bit.
  - *How to recognise it.* The panel lists one resolution FWHM, or three equal
    ones, which count as one width, and α, β or γ is not 90°. The result alone
    may look normal. With a length for each direction, lengths that differ where
    the sample's do not are the typical sign. A fit with one length for every
    direction shows no sign at all and is wrong too: on the hexagonal volume
    below it gave 10.3 Å, and now gives 12.0 Å.
  - *What to do.* With one width, or three equal ones, compute the length
    again. Nothing is saved with the volume and no pipeline stage uses it, so
    no run has to be repeated.
  - Constructed volumes with 12 Å planted in every direction, a FWHM of
    0.15 Å⁻¹ given, and the cell's symmetry declared. The three principal
    lengths (Å), before and after:

    | cell | before | now |
    |---|---|---|
    | hexagonal | 11.8, 11.8, 10.6 | 12.0, 12.0, 12.0 |
    | trigonal | 13.3, 13.3, 11.5 | 12.0, 12.0, 12.0 |
    | rhombohedral (72°) | 12.7, 12.7, 9.9 | 11.9, 11.9, 11.9 |
    | monoclinic (β = 115°) | 13.7, 11.7, 10.1 | 12.0, 12.0, 12.0 |
    | triclinic | 12.9, 12.3, 10.7 | 12.1, 12.0, 11.9 |

  - *Not changed, and still open:* three widths along a\*, b\*, c\* that are
    **not all equal** (0.15, 0.15, 0.10 as well as three different ones), on a
    cell that is not right-angled, are computed as before. What they should
    mean where the axes are not at right angles is still to be decided. Until
    then the result jumps there between three equal widths, which are now one
    width, and three nearly equal ones. Do not rely on a length found with
    three widths that are not all equal on such a cell until this is settled:
    computing it again gives the same number, which does not confirm it.
