- **Fix: the backfill now also fills masked voxels that are stored as NaN**
  (results change only for such volumes). A dead pocket inside the data is
  filled from the measured voxels around it. If the file held NaN there
  instead of zero, the backfill skipped the pocket, left the NaN in place and
  still marked it as measured. The ΔPDF then took the pocket as zero, a dent in
  the background. What is stored under the mask no longer matters: zero, NaN
  and infinity give the same volume and the same ΔPDF, bit for bit.
  - On a made-up volume of 25³ voxels with a background near 1 and 47 such
    voxels, all 47 stayed NaN and "measured"; they are now filled, with the
    values the same volume gets with zeros stored there. The ΔPDF had been off
    by up to 0.14, with a largest value of 2.14.
  - Who is affected: volumes with NaN under the mask, enclosed by measured
    data, in every version so far. They come from HDF5 files in NEBULA3D's own
    layouts or from volumes made in Python. Files written by Mantid are not
    affected: their masked voxels are set to zero when they are read. Also
    affected: NaN that the file calls measured, where it lies inside a punched
    Bragg hole. It stayed NaN there and is now filled.
  - How to recognise it: the file `…_backfilled.h5` holds NaN at voxels its
    mask calls measured. A resumed run now sees this and makes the backfill
    and the stages after it again. A saved backfill without such NaN is kept.
    One whose NaN the original file itself calls measured is made again once
    too, although nothing changes there outside the punched holes. If the
    backfill's file was deleted, the later files are not checked.
  - Not covered: NaN at voxels the file itself calls measured, or in an HDF5
    file without a mask. Outside the punched holes it is left as it is, and
    the ΔPDF takes it as zero. Inside a punched hole it is filled as a voxel
    without data, not with the smooth solution the rest of the hole gets.
  - Volumes without NaN or infinity under the mask are computed as before, to
    the last bit.
