- **Fix: after a regrid, σ is each voxel's propagated σ (σ changes in
  regridded files; the data do not).** A regrid onto a refined UB
  (`regrid_dataset`, the app's and NEBULA Pilot's regrid)
  interpolates the data trilinearly, I′ = Σ w·I over eight measured
  neighbours, and it interpolated σ the same way, Σ w·σ. With independent
  errors the σ of that sum is √(Σ w²σ²), so σ was too large wherever a new
  voxel falls between the old ones, by up to √8 at the centre of a cell. σ is
  now √(Σ w²σ²), over exactly the neighbours and weights the data use; at a
  node it is the old voxel's σ, and the data, the mask and the UB are the
  same to the last bit.
  - On synthetic volumes turned by 0.2° and 0.5° (a cubic one of 121³
    voxels, a hexagonal one of 101³), the old σ was 1.23 to 1.71 times the
    new at the median, up to 2.7 times. Over 600 draws of independent noise,
    the scatter of every regridded voxel matches the new σ (on a cubic and a
    hexagonal cell, turns of 0.05°, 0.2° and 0.5°).
  - It is a σ per voxel. Neighbouring new voxels share old ones, so their
    errors are correlated: a sum over a region of them varies more than
    their σ added in quadrature says (4.3 to 4.7 times the variance over a
    9³-voxel cube at 0.2° and 0.5°), about as if each voxel had the old σ.
    The punch's significance adds σ² over its aperture, so on a regridded
    volume it reads higher than before (on the same peaks, 1.1 to 1.3 times
    at the median for a 0.2° turn, 1.4 to 1.7 times for 0.5°, up to 2.6
    times), and the own-width punch, which stops where a peak's tail meets
    the local σ, takes 3 to 11 % more voxels. The backfill, the flatten and the ΔPDF follow from those holes
    (the ΔPDF moved by 0.4 to 3.8 % RMS).
  - The Laue comparison's noise floor is now right on a regridded volume:
    x_noise of −1 reads 1.00, not 0.60 to 0.82, and χ²/dof 1.00, not 0.38
    to 0.67. Its readings over all voxels now also show the regrid's own
    interpolation error at the Bragg peaks, which the larger σ had hidden:
    on volumes of known Laue class turned by 0.5°, it suggested a lower
    class than before in two of three.
  - Only regridded files change, and only when regridded again: a file
    regridded before keeps its σ, and nothing marks it. Volumes without a
    regrid are computed as before, to the last bit. σ that was only
    estimated (√|I|) is not written, as before, and the loader estimates it
    again from the regridded data.
  - The validation cases' misoriented volumes are regridded noise, so their
    σ changes too.
