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
    and the texts to the letter.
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
    a cell stays valid. The oldest ΔPDF files, which hold the cell lengths as
    numbers and no UB, cannot be told apart and still read in Å: a = b = c =
    6.283 is their sign.
  - Marks set by an earlier version on such a file are moved with it: the
    list, the cut and the zoom they open are in units of a, b, c.
  - NEBULA Pilot's list of the strongest ΔPDF features no longer groups them by
    equal length without a cell, which took a = b = c. Declared symmetry
    operations are applied as declared; with none, each ± pair is an entry of
    its own. *Who is affected.* Anyone who read the number of equivalent
    vectors, or a missing one, off that list for such a file.
- **Fix: *Correlation lengths…* on a file without a cell takes the cell you
  type.** The panel forgot each of the three lengths when the next was typed,
  so they could not be given one after another. The lengths typed are now kept,
  the ΔPDF is read in that cell with right angles, and the panel says so. On a
  constructed volume with 8.00 Å planted, the fit gave 6.17 Å before and
  gives 8.00 Å now. *Who is affected.* Correlation lengths fitted on a file
  without a cell since 0.6.0. *What to do.* Fit again with the real cell
  typed in.
