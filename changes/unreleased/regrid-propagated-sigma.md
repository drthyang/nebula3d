- **Fix: after a regrid, σ is each voxel's propagated σ, and the punch counts
  the noise neighbouring voxels share (σ changes in regridded files; the data
  do not).** A regrid onto a refined UB (`regrid_dataset`, the app's and
  NEBULA Pilot's regrid) interpolates the data trilinearly, I′ = Σ w·I over
  eight measured neighbours, and it interpolated σ the same way, Σ w·σ. With
  independent errors the σ of that sum is √(Σ w²σ²), so σ was too large
  wherever a new voxel falls between the old ones, by up to √8 at the centre
  of a cell. σ is now √(Σ w²σ²), over exactly the neighbours and weights the
  data use; the data, the mask and the UB are the same to the last bit. The
  new file says so (`regrid_sigma = "propagated"`).
  - On synthetic volumes turned by 0.2° and 0.5°, the old σ was 1.23 to 1.71
    times the new at the median, up to 2.7 times. Over 600 draws of
    independent noise, the scatter of every regridded voxel matches the new σ.
  - Neighbouring new voxels share old ones, so a sum over a region of them
    varies more than their σ in quadrature says. The punch's significance
    and width tests now take each aperture's and shell's variance from the
    regrid's own weights, which follow from the two UBs the file records
    (`regrid_ub_start`, `regrid_ub`): exact for an even σ, for the
    propagated σ, for the interpolated σ of files regridded before and for a
    σ estimated from the data, and over the images of each voxel the average
    used when the data are symmetrised (exact where the volume regridded
    filled its box, the images counted by the regrid's own rule; an image
    lost to a hole inside its coverage is counted all the same, since the
    file does not record the mask before the average, and a measured σ's
    factor is then off either way: 0.87 to 1.36 of the exact variance on an
    11³ volume with 5 % of its voxels unmeasured, 1.07 to 1.16 on larger
    synthetic volumes with 5 % holes or every fourth plane unmeasured).
    On pure noise,
    over 17,856 node tests (cubic and hexagonal, voxels of 0.020 to
    0.039 Å⁻¹, turns of 0.2° to 1°), σ alone would have found 35 false
    peaks; with the punch's allowance, none, as on main. On crystals of
    known truth it found 250 real peaks where main found 210 (no regrid:
    330), more than main in 17 of 18 cases, and none at a forbidden node.
    The punch's log says it, and its stage record keeps which σ it read
    (`regrid`): a punch made before on a regridded dataset is made again,
    with that reason. On a regridded volume the node test runs one node at
    a time, since the test for all nodes at once knows no regrid, and the
    factor's time grows with the number of nodes the test keeps: about
    0.27 s per kept node at 301³ on one thread (24 s for 90 kept nodes;
    8 s for a crystal of 124 nodes at 0.0115 Å⁻¹ voxels, where the stacked
    test without a regrid takes 0.15 s); on any other volume the time and
    every bit are as before.
  - A regridded file is regridded again from the volume it was regridded
    from: its UB refined on it, the data interpolated once. When that volume
    is not beside it, the regrid is refused (`regridded_without_source`).
    A symmetrised file whose unsymmetrised source is itself regridded
    follows the same rule through that source.
  - The Laue comparison's noise floor is right on a regridded volume (x_noise
    of −1 reads 1.00, not 0.60 to 0.82). Its readings show the regrid's own
    interpolation error at the Bragg peaks: over all voxels, and over the
    diffuse voxels too where strong peaks' tails reach beyond the Bragg
    neighbourhood (on a synthetic hexagonal crystal the diffuse reading kept
    the true class with peaks 1,000 times the noise and lost it at 5,000, on
    main as here). On a regridded volume it now says so in a note.
  - σ that was only estimated (√|I|) is not written, as before, and the
    loader estimates it again from the regridded data; the file says so
    (`regrid_sigma = "estimated"`), and the punch's tests allow for that σ,
    which is about the σ before the regrid, not the propagated one. After a
    symmetry average that σ (√|mean|) is one old σ per voxel however many
    images the mean took, so where the coverage had gaps and the average
    used fewer images than the file can tell, the exact form read Bragg
    peaks in pure noise (198 in 12 noise volumes of 81³ averaged over m-3m
    from a quarter of the box); the punch takes a cautious form there (the
    averaged σ's own denominator), which found none and spreads the node
    significance to 0.4 on pure noise, until the mask before the average is
    recorded. A volume regridded in memory (`regrid()`) carries the
    propagated σ of the estimate and is no longer flagged as estimated, so
    the punch's factor takes the propagated form for it.
  - The validation cases' misoriented volumes are regridded noise, so their
    σ changes too.
