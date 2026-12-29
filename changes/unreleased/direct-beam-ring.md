- **On coarse grids the backfill could stop short and leave a thin negative
  ring around the direct beam.** It now fills the hole and replaces measured
  voxels within 0.05 Å⁻¹ in Q of it and at least the next voxel across each face.
  In synthetic tests without a ring, this removed real signal. Typical ΔPDF
  error with the default fill rose from 0.07 to 0.12 on coarse grids and from
  0.29 to 0.44 on fine grids. Some very small errors tripled (0.020 to 0.060).
  A resumed run remakes every earlier backfill and the stages after it once.
