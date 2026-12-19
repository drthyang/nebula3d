- **Tidy-up: one module for the hole a Bragg peak gets.** How large a
  peak's hole is and which voxels it holds was written in several places:
  in `BraggRemover` (23 methods), again in the tail sweep (its own window,
  capsule and integer-H guard), and reached from the punch's record
  through five closures over the remover's private members. It is one
  module now, `nebula3d.analysis.footprint`: a binding of a grid and the
  punch settings (`Footprints`), `size` for a peak's footprint (the node
  ellipsoid, or by its own width, the learned profile or the fitted
  covariance), `cut` for the voxels it takes at a place, and `carve` for
  a batch of them. The punch, the tail sweep and the record all read a
  hole through it; the detection measures and no longer sizes. A peak
  record carries one `footprint` in place of `shape_hkl`, `profile_shape`
  and `footprint_kind`; `PunchResult` carries the punch's `footprints` in
  place of `profile_inputs`; the default resolution radii,
  (0.097, 0.072, 0.115) Å⁻¹, typed at nine places, have one home
  (`footprint.RESOLUTION_RADII_Q`). A new `GLOSSARY.md` defines the
  punch's words (footprint, node ellipsoid, reach, cap, margin, H guard,
  hole). Nothing computed, written, recorded or logged changes: the
  same-bits gate is identical after each step.
