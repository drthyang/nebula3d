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
    it once more, because the ΔPDF's calculation number is now 4 (it was 1 in
    0.7.0); a ΔPDF with a cell stays valid. A ΔPDF read and saved again keeps
    its units.
  - *A file made now, opened in 0.7.0 or earlier, shows its numbers as Å*: x = 2
    a reads as 2 Å. Open such files with this version or a later one.
  - The oldest ΔPDF files, which hold the cell lengths as numbers and no UB,
    cannot be told apart and still read in Å: a = b = c = 6.283 is their sign.
  - Marks set by an earlier version on such a file are moved with it: the
    list, the cut and the zoom they open are in units of a, b, c. An old
    highlight's label follows its vector; the line under an old Pilot answer
    keeps the Å it was written with.
  - *Correlation lengths…* says what a typed length 1 % off does on such a file:
    it puts the correlation length along it about 1 % off. In an older ΔPDF, a
    record of the radius band that cannot be converted to numbers no longer
    stops the file from opening; it is left out.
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
  the fit in that cell gave 4.46, 3.73 and 3.55 Å along a, b and c; it now
  gives 16.00 Å along each. Nothing is fitted before all three lengths are
  there (the version in the browser showed a Python traceback), and an error
  there is shown without Python's traceback. (Gaussian features of σ = 0.09
  cells at every lattice vector within ±4 cells, exp(−r/ξ) high; grid step
  0.125 cells, two points past ±4 at each end; noise of σ = 0.0001, seed 1.)
  *Who is affected.* Correlation lengths fitted on a file without a cell since
  0.6.0. *What to do.* Fit again with the real cell
  typed in.
  - A typed cell is no longer saved, with or without a cell in the file. It
    lasts while its file is open, and is gone at another volume or data folder,
    on closing or reloading, and when the file is loaded or its ΔPDF made anew:
    a saved one was used for the next file too. The panel's other fields are
    saved as before.
  - The panel says how the widths read on such a file's pages, which the
    resolution takes in Å⁻¹, are turned into Å⁻¹.
- **Fix: a file without a unit cell is no longer regridded, and its UB check
  says that it was not done.** Both started their fit from a cube of 6.283 Å
  that nobody gave, which can go wrong with symmetry operations declared. On a
  constructed hexagonal crystal (a = 4 Å, c = 12 Å, turned by 0.5°, 6/mmm
  declared) the regridded file had peaks up to 2.70 r.l.u. off their nodes,
  where the raw file had 0.077.
  - The regrid says "This volume records no unit cell: regridding needs one.
    Nothing was written." A regridded or symmetrised file made from such a
    volume is refused too. When that volume is an HDF5 file, this is the reason
    given, before the turn is judged; when it is a text file, the refusal can
    still speak of the turn. The UB check gives no number and no verdict, and
    auto mode and the checks before a run go on.
  - *What is lost.* With no operations declared the regrid put the peaks on
    their nodes (on that crystal the fitted map was within 0.0001 r.l.u., the
    peaks in the written file within about 0.002), and only the cell it recorded
    was false. The check could also find that the origin of the HKL
    grid was shifted. Neither is done now on such a file.
  - *Who is affected.* Anyone who checked the UB of a file without a UB matrix,
    or regridded one. *How to recognise a file regridded earlier.* It records a
    cell nobody gave: often a = b = c = 6.283 Å, but any other can be there, in
    the example above 8.37, 8.37 and 6.28 Å with γ = 120°. It goes on showing
    that cell, and its UB check still judges by it. *What to do.* Use no angle
    or length of such a file, and none at all of one made with operations
    declared: reduce the data again with the UB recorded, and regrid that.
- **Fix: a ΔPDF file whose axes' units are missing or contradict one another is
  not read 2π off.** Without a cell, an axis without a unit takes it from the
  axes that have one; where they do not settle it, the file is refused, and the
  page and NEBULA Pilot say why. A file that has lost both its units and NEBULA3D's own
  record is still read in Å. With a cell such an axis is read in Å, as before; only a file that names
  units of a, b, c beside a recorded cell is refused.
