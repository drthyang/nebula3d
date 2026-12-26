- **Fix, a known error since the first release (0.3.0-beta.1): a file without
  a unit cell had its real-space distances shown in Å, where no Å is known.**
  A volume that records no UB matrix is given the identity. Its ΔPDF then
  counted 2π = 6.283 "Å" for every cell, along a, b and c alike: a pair two
  cells apart along a read x = 12.57 Å, whatever the crystal.
  - Without a cell every axis is now in units of its own cell edge: x = 2 a,
    y = 1 b, z = 0 c. This holds on the 3D-ΔPDF, Q–R and Figure pages, in the
    ΔPDF file, the figures and the example scripts, and in NEBULA Pilot's
    results, marks, highlights and report. A line on the pages says "No unit
    cell in this file: distances are in units of a, b, c, not Å."
  - No distance |r| is given without a cell. The Q–R page's radius band stays
    and is labelled "Radius, taking a = b = c".
  - With a unit cell nothing changes: the ΔPDFs are the same to the last bit
    and the app's and the Pilot's texts to the letter. (Two example scripts
    write a radius more exactly, as `explore_delta_pdf_ortho.py`'s title:
    ±2.25 Å where it said ±2 Å.)
  - *Who is affected.* Anyone who read a distance, a cut's position or a
    vector in Å off a volume whose file has no UB matrix (or one equal to the
    identity).
  - *How to recognise it.* The 3D-ΔPDF page's lattice line read "a=undefined
    b=undefined c=undefined Å", the Reciprocal cleanup page's a = b = c =
    6.28 Å with right angles. A real cubic cell with a = 2π Å and no rotation gives
    the same matrix and cannot be told from it; it is now shown in units of
    a, b, c too, one of which is then 6.28319 Å.
  - *What to do.* Divide such a distance along a, b or c by 6.283 to get the
    number of cells, then multiply by the real cell length. A distance |r|
    between the axes cannot be corrected by one factor: take its x, y and z.
  - An older ΔPDF without a cell is still read: its positions are divided by
    2π on opening, and its values are not touched. The next pipeline run makes
    it once more, because the ΔPDF's calculation number is now 3; a ΔPDF with
    a cell stays valid. A ΔPDF read and saved again keeps its units.
  - *A file made now, opened in 0.7.0 or earlier, shows its numbers as Å*: x = 2
    a reads as 2 Å. Open such files with this version or a later one.
  - The oldest ΔPDF files, which hold the cell lengths as numbers and no UB,
    cannot be told apart and still read in Å: a = b = c = 6.283 is their sign.
  - Marks set by an earlier version on such a file are moved with it: the
    list, the cut and the zoom they open are in units of a, b, c. An old
    highlight's label follows its vector; the line under an old Pilot answer
    keeps the Å it was written with.
  - NEBULA Pilot's list of the strongest ΔPDF features no longer groups them by
    equal length without a cell, which took a = b = c. Declared symmetry
    operations are applied as declared; with none, each ± pair is an entry of
    its own. *Who is affected.* Anyone who read the number of equivalent
    vectors, or a missing one, off that list for such a file.
- **Fix: *Correlation lengths…* on a file without a cell takes the cell you
  type.** The panel forgot each of the three lengths when the next was typed,
  so they could not be given one after another, and the fit took the ΔPDF's
  positions at 6.283 Å to a cell whatever was typed. The lengths typed are now
  kept, the ΔPDF is read in that cell with right angles, and the panel says so.
  On a constructed ΔPDF of a cell of 8, 10 and 12 Å with ξ = 16.00 Å planted,
  the fit in that cell gave 4.46, 3.74 and 3.54 Å along a, b and c; it now
  gives 16.00 Å along each. *Who is affected.* Correlation lengths fitted on a
  file without a cell since 0.6.0. *What to do.* Fit again with the real cell
  typed in.
  - A cell typed belongs to its volume: it is not used for the next one, and a
    file with a cell always shows its own. A cell typed in an earlier version
    is forgotten once, since that version did not record for which volume.
  - The panel says that the widths read on such a file's pages, which the
    resolution takes in Å⁻¹, are in units of a*, b*, c* there.
- **Fix: the UB check and the regrid of a file without a unit cell no longer
  hold it to a cube.** The fit read the identity as a cube of 6.283 Å, and
  with symmetry operations declared it kept that cube's shape. On a
  constructed hexagonal crystal (a = 4 Å, c = 12 Å, turned by 0.5°, 6/mmm
  declared) the regridded file had peaks up to 2.70 r.l.u. off their nodes,
  where the raw file had 0.077. They are now within 0.0001.
  - Without a cell the indices alone are fitted, freely. No angle and no cell
    is reported, the distances are in r.l.u., and the declared operations are
    said not to have been used. The regridded file is again one without a cell.
  - The UB counts as off when the fit moves a peak by 0.087 % of its h, k, l or
    more, which is what a turn of 0.05° does. A pure stretch now counts too.
  - The free fit needs nine peaks, and two or more in each of the three
    directions. With fewer, the check and the regrid say so and stop; with
    operations declared they used to go on.
  - *Who is affected.* Anyone who regridded a file without a UB matrix whose
    raw file, or a symmetrised copy beside it, declares symmetry operations, if
    the crystal is not cubic. *How to recognise it.* The peaks of the
    regridded file are off their nodes. *What to do.* Regrid the raw file
    again. A file regridded without a cell by an earlier version records a cell
    of about 6.283 Å and goes on showing it.
