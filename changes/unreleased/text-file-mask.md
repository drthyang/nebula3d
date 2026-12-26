- **Fix: a text volume (`.hkl`, `.dat`, `.txt`) NEBULA3D saved keeps its
  rejected voxels when it is read again.** The file's sixth column, `valid`,
  says which voxels are measured, and it was not read: every rejected voxel
  came back as measured, with the value it had been rejected for (a Bragg
  peak, for example). The column is now read as the mask when the file has the
  header line NEBULA3D writes, `# h k l I sigma valid`: 1 is measured,
  anything else is not. Without
  that line a sixth column is not read as a mask, as before, and no message
  says so: a file from another program, or one whose header was removed, comes
  in with every voxel that has a finite intensity measured.
  - Affected: every version since 0.3.0-beta.1, when a volume with rejected
    voxels was saved as text and read again in Python (`nebula3d.load`,
    `run_pipeline`). The app opens no text files. Volumes saved as `.nxs` or
    `.h5` are not affected.
  - Not on a very fine grid: the file holds h, k and l to four decimals, so
    where they step by less than 0.0001 neighbouring voxels are read as one, as
    before, and rejected voxels are lost with them.
  - How to recognise it: the text file has zeros in its last column. The next
    run of all stages makes results from such a file again and says why
    ("v.txt marks rejected voxels, and it was made with them taken as
    measured"). A run of later stages alone does not look at the text file:
    start from the first stage.
