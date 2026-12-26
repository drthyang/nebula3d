- **Fix: a text volume (`.hkl`, `.dat`, `.txt`) NEBULA3D saved keeps its
  rejected voxels when it is read again.** The file's sixth column, `valid`,
  says which voxels are measured, and it was not read: every rejected voxel
  with a finite value came back as measured, with that value (a Bragg peak, for
  example). The column is now read as the mask when the comment lines above the
  data hold the words NEBULA3D writes, `h k l I sigma valid`, after one `#`: 1
  is measured, anything else is not. If several comment lines name columns, the
  one nearest the data decides; a remark such as "h k l in r.l.u." names none.
  Without NEBULA3D's line a sixth column is not read as a mask, as before, and
  no message says so: a file from another program, or one whose header was
  removed, comes in with every voxel that has a finite intensity measured.
  - Affected: every version since 0.3.0-beta.1, when a volume with rejected
    voxels was saved as text and read again in Python (`nebula3d.load`,
    `run_pipeline`). The app opens no text files. Volumes saved as `.nxs`,
    `.h5` or `.hdf5` are not affected, nor are text files in which every
    rejected voxel is stored as NaN or infinity.
  - Not on a very fine grid: the file holds h, k and l to four decimals, so
    where they step by less than 0.0001 neighbouring voxels can be read as one,
    as before, and rejected voxels are lost with them.
  - How to recognise it: the text file has zeros in its last column, beside
    finite intensities. The next run of all stages makes results from such a
    file again, once; its log only says that they are stale.
    `nebula3d.pipeline.resume_plan` gives the reason ("v.txt marks rejected
    voxels, and it was made with them taken as measured"). Results are also
    made again when the mask in the text file is changed later, or its rows
    are put in another order.
  - Three cases are not noticed: a run of later stages alone does not look at
    the text file (start from the first stage); when the text file itself is
    gone, old results cannot be checked and are kept; and in a text file above
    about 3 MB an intensity edited in place (to NaN too) can be missed, as
    before: force the run then.
