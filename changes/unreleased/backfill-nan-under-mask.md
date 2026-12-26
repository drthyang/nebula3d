- **Fix: the backfill now also fills masked voxels that are stored as NaN or
  infinity** (results change only for such volumes). A dead pocket inside the
  data is filled from the measured voxels around it. If the file held NaN or
  infinity there instead of zero, the backfill skipped the pocket, left the
  value in place and still marked it as measured. The ΔPDF then took the pocket
  as zero, a dent in the background. What is stored under the mask no longer
  matters: with zero, NaN or infinity there, every measured and filled voxel
  and the ΔPDF are the same, bit for bit.
  - On a made-up volume of 25³ voxels with a background near 1 and two such
    pockets, 47 voxels together, all 47 stayed NaN and "measured"; they are now
    filled, with the values the same volume gets with zeros stored there. The
    ΔPDF had been off by up to 0.14, with a largest value of 2.14.
  - Who is affected: volumes with NaN or infinity under the mask, enclosed by
    measured data, in every version so far. They come from HDF5 files in
    NEBULA3D's own layouts or from volumes made in Python. Files written by
    Mantid are not affected: their masked voxels are set to zero when they are
    read. Also affected: NaN or infinity that the file calls measured, where it
    lies inside a punched Bragg hole. It stayed there and is now filled.
  - How to recognise it: the file `…_backfilled.h5` holds NaN or infinity at
    voxels its mask calls measured. A resumed run now sees this and makes the
    backfill and the stages after it again. A saved backfill without such values
    is kept. One where the original file itself calls them measured is made
    again once too, although nothing changes there outside the punched holes. If
    the backfill's file was deleted, the later files are not checked.
  - Not covered: NaN or infinity at voxels the file itself calls measured, or
    in an HDF5 file without a mask. Outside the punched holes and the direct
    beam's shadow, and without symmetry averaging, it is left as it is, and the
    ΔPDF takes it as zero. Inside a punched hole it is filled as a voxel
    without data, not with the smooth solution the rest of the hole gets.
  - With the punch switched off, the `laplace` fill replaces the band of
    measured voxels around such a pocket too, as it always did around a pocket
    of zeros. The band is `laplace_gap` voxels wide, one by default.
  - Volumes in which no voxel masked when the backfill starts holds NaN or
    infinity are computed as before, to the last bit.
- **Fix: a run of later stages alone no longer builds on a saved output whose
  own input has been made again since.** After a run of the backfill alone, for
  example, a run of the ΔPDF alone read the flattened volume of the earlier
  backfill and called the ΔPDF current. Such a run now stops and names the stage
  to run from. A tuning trial does the same when the output chosen in its tuning
  run was made from a file in the processed folder that is out of date or has
  been made again. Whole runs made these outputs again before too.
  - After an update, a saved backfill without measured NaN or infinity is kept.
    If you make it again by itself, a run of the later stages alone then asks
    for the flatten, although no number changed. Running from the flatten, or
    the whole run, settles it.
  - Not covered: a run of chosen stages that leaves out one in between. With the
    flatten switched on, a run of the backfill and the ΔPDF can still read or
    keep what the old flatten gave without saying so. (An affected old backfill
    is refused even there, unless its file was deleted.) Include every stage in
    between, or do a whole run.
