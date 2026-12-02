- **Fix: Compare Laue classes on data that hold their class exactly (THY-86).**
  On a volume symmetrised already but declaring no symmetry, or a noise-free
  one, equivalent voxels agree to the last bits, and R_int is the storage's
  rounding residue, not counting noise. The rule compared those residues: the
  Bragg sensing's symmetrised orthorhombic volume, exactly mmm, got 2/m (c
  unique), and bit-identical data (float32 in the browser, or the symmetry
  average's own output) got "no meaningful preference" with broken classes
  present. Now:
  - A class holds exactly when, over the measured voxels, its R_int is at
    most 1e-6, its R_int over the noise floor at most 1e-2, and it compares at
    least 32 orbits with intensity. A measured R_int that low would need some
    10¹² counts a voxel; the residues seen are below 1e-14 in float64 and
    1e-7 in float32. With σ supplied, the ratio keeps a pedestal or saturated
    peaks, which shrink R_int, from passing for agreement (with σ estimated
    they still can: THY-112); the 32 orbits keep counts that
    agree by chance on a few orbits from it. The same floor holds in every
    reading, and a rise against a class at exactly 0 reads ∞.
  - The suggestion is the largest class that holds exactly, with the reason
    and a flag: the data are already symmetrised over it or noise-free, and if
    they were averaged, R_int cannot show the sample's own class. Those above
    it are not judged. The rule is not applied.
  - On the sweep of known classes (−1, 2/m (b), 2/m (c), mmm, 4/m, 4/mmm, 6/m,
    6/mmm; noise-free, averaged and symmetry-averaged; float64 and float32;
    three seeds each) every suggestion is now right: before, 52 of 168 were.
  - Raw data with independent counting noise do not reach the floor: on the
    sweep's noisy volumes every answer and number is unchanged.
  - The payload adds `exact` (the class, the floor, its R_int, the flag) and a
    verdict's `exact`; NEBULA Pilot's result adds `exact_flag` and the verdict
    "holds exactly", and the reduction-qc skill says how to read it.
  - Data averaged over only part of their class (Friedel-averaged, say) are
    not judged correctly yet: THY-111.
