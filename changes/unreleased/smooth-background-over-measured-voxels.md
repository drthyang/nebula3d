- **Fix: the ΔPDF's smooth background no longer averages unmeasured voxels in
  as zeros (results change when `subtract_smooth_bg` is on and some voxels
  hold no data).** The option, off by default, subtracts a Gaussian-blurred
  background before the transform. Voxels with no data go into that blur as
  0, so near the edge of the coverage the background came out too low and
  `I − background` carried a positive shelf there, which was transformed. The
  background is now the blur normalised over the voxels that hold data,
  `G*(I·S) / G*S` (S: the support's voxels, or the finite ones when no
  support is given), and 0 where none is held, so what goes into the
  transform there is what goes in without the option. A volume where every
  voxel holds data is blurred as before, to the last bit, and so is every
  run with the option off.
  - On a synthetic flat intensity of 50 on a ball of radius 2.5 r.l.u. in a
    ±3 box (121³), with a blur of 0.5 r.l.u., the shelf at the coverage edge
    went from 29.1 to 0 (rounding) and the largest |ΔPDF| from 1.4 × 10⁵ to
    2 × 10⁻¹⁰; with 1.5 r.l.u., 37.0 → 0 and 1.2 × 10⁵ → 2 × 10⁻¹⁰. On the
    demo's diffuse scattering inside |Q| ≤ 5 Å⁻¹, the option at 1.5 r.l.u.
    changed the ΔPDF by 26.7 % RMS from the one without it; now by 3.6 %.
  - Near the edge the normalised blur is one-sided, so a background that
    slopes or curves there still leaves a bias, smaller than the old shelf:
    on 50 + 8·h, at most 3.7 (was 42.3) with 0.5 r.l.u. and 11.8 (was 54.8)
    with 1.5.
  - The background kept with the ΔPDF is 0 where nothing was measured, so
    the inverse transform returns 0 there (it returned the old blurred
    background).
  - Where some voxels hold no data a second blur runs, of the same size. On
    a 301³ volume with a 1.5 r.l.u. blur (75 voxels), the ΔPDF took 19.5 s
    instead of 10.5 (the blurs are most of it); its peak memory did not rise
    (1.63 GiB in float32, 2.18 GiB in float64).
  - A run with the option on ends its `transform_config` stamp with
    `smooth_bg=normalised`, so a ΔPDF made with the old blur reads as stale
    and is made again.
