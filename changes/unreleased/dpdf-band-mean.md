- **Fix: a ΔPDF made with a |Q| band no longer carries the band's own shape.**
  With a |Q| band (Configure's ΔPDF |Q| min and max, the Q–R page's band,
  `compute_delta_pdf(q_band=…)`) the voxels outside the band were set to
  `I = 0` and the mean was then taken over the whole volume. The zeros pulled
  the mean down and the input stepped by the band's mean intensity at each
  band edge: a ripple of period ≈ 2π/Q_edge in the map that holds no pair
  correlation. A constant `I(Q)` gave a map. The band is still a hard cut, but
  the voxels it cuts now enter as ΔI = 0, as unmeasured space does: the mean
  is taken over the data inside the band, and everything outside is zeroed
  after it is subtracted. The window is not refitted to the band.
  - On a flat synthetic 31³ volume of 7.0, `max|ΔPDF|` goes from 1,357 to
    4·10⁻¹² (band 0.83–2.43 Å⁻¹) and from 2,333 to 0 (0–2.05 Å⁻¹).
  - On the demo through the whole pipeline, between 1.5 and 15 Å, the map
    changes by up to 7.5 % of its strongest correlation for a |Q| max of
    5 Å⁻¹ (inside the box faces at 6), 23 % for the band 2–6.5 Å⁻¹, 33 % for
    1–4 Å⁻¹, and 0.02 % for a |Q| max of 8 Å⁻¹, which cuts the corners only.
  - A run without a band, or with a band that cuts no voxel, is unchanged bit
    for bit, and so is its record (`transform_config`): its ΔPDF on disk stays
    current.
  - A banded ΔPDF made before this fix reads as stale, on the Configure
    page's stage track and to NEBULA Pilot, and the next run remakes it: a
    banded run's record now ends with `band_mean=in_band`, which the older
    file lacks. The reason shown is the general one, "it was made with other
    ΔPDF settings".
  - The round-trip check could not show the step, since it inverts whatever
    was transformed; its metrics agree to rounding before and after. Its
    reliable region now ends at the band (`invert_delta_pdf`'s `mask`), and
    `DeltaPDF.support` records the support cut to the band.
  - The browser's WebGPU path swaps the FFT core only and takes the same mean.
  - NEBULA Pilot reads the ΔPDF and the check of the run, so for a banded run
    the values it reports change with the map. No tool, key or wording
    changed.

  Details: `docs/reports/2026-12-06_dpdf_band_mean.md`; the recipe in
  `docs/algorithms/delta_pdf.md` (step 2). Tests:
  `tests/test_delta_pdf_band_mean.py`.
