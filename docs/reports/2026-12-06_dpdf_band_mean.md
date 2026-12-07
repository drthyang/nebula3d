# The ΔPDF's mean under a |Q| band, fixed 2026-12-06

Scope: `compute_delta_pdf(q_band=…)` took its mean over the whole volume after
setting the voxels outside the band to zero, which put a step at each band
edge. The band's cut stays; where the mean is taken changed. Synthetic data
only. The algorithm as it stands is in `docs/algorithms/delta_pdf.md`
("Correct transform recipe", step 2).

## What was wrong, and what the band does now

`compute_delta_pdf(q_band=(q_min, q_max))` (pipeline `DeltaPdfParams.q_band`;
the console's ΔPDF |Q| min and max, and the Q–R page's |Q| band) keeps a
spherical shell of `|Q|` and transforms nothing outside it. The cut is hard
and deliberate: no taper is added at the band's edges.

Until this fix the voxels outside the band were set to `I = 0` and the mean
was then taken over the whole support. That is the support's artifact again.
With `f = Σ_band w / Σ w` the share of the window's weight inside the band and
`c` the weighted mean over the band, the mean removed was `f·c`, so the input
was the right one plus

```
c · w · (1_band − f)
```

`+c(1 − f)` inside the band and `−f·c` outside it: a step of `c` at each band
edge. Its transform is the band's own shape seen through the window, a ripple
of period ≈ 2π/Q_edge, scaled by the band's mean intensity. It sums to zero,
so `r = 0` shows nothing, and it holds no pair correlation: a constant `I(Q)`
gave a map.

Now the band is treated as the support is (`_prepare_forward`):

- **ΔI = 0 outside the band.** The mean is weighted over the support inside
  the band, and the voxels outside are zeroed after it is subtracted. The
  input still sums to zero.
- **The window does not move.** It is fitted to the box and to the support
  alone. A band given as a support would shrink the window to the band; a
  `q_band` does not, so a band changes which data are transformed and nothing
  else.
- **The inverse knows the band.** `DeltaPDF.support` records the support cut
  to the band, so `invert_delta_pdf` puts `c` back only where data were
  transformed and leaves the rest out of its reliable `mask`.
- A run without a band, or with a band that cuts no voxel, is unchanged bit
  for bit. The browser's WebGPU path swaps the FFT core only, so it takes the
  same mean.

## Size of the change

A flat 31³ volume of 7.0 (box faces at
3 Å⁻¹): `max|ΔPDF|` 1,357 → 4·10⁻¹² for the band 0.83–2.43 Å⁻¹ and 2,333 → 0
for 0–2.05 Å⁻¹. A smooth volume at the same bands: 1,246 → 261 and
2,335 → 355, so the artifact was several times the map. The demo volume
(161³, faces at 6 Å⁻¹, corners at 10.4) through the whole pipeline, change
between 1.5 and 15 Å:

| band (Å⁻¹) | largest change, of the strongest correlation | RMS change, of the map's RMS |
|---|---|---|
| none | 0 (bit-identical) | 0 |
| 0–8 (cuts the corners only) | 0.02 % | 0.04 % |
| 0–5 (inside the faces) | 7.5 % | 6.9 % |
| 2–6.5 | 23 % | 26 % |
| 1–4 | 33 % | 29 % |

The change grows with the band's mean intensity `c` and with the window's
weight at the band edge. With `subtract_smooth_bg = 1.5` the band's mean is
small, and the last three bands change by 1.6 %, 1.4 % and 9.7 % at most
(RMS 1.4 %, 1.5 % and 8.6 %).

## The round trip could not see it

`pdf_consistency_check` inverts whatever
was transformed, step included: on the demo run its metrics agree to rounding
before and after the fix. Only a round trip that is not exact reads
differently, the Q–R page's with an |R| band applied, whose ΔPDF no longer
holds the ripple.

## Tests

`tests/test_delta_pdf_band_mean.py`. A constant in a band transforms
to nothing, and a constant added under a band changes nothing; the mean and
the windowed input against a direct sum; the band against the same cut given
as a support under one window; the window's scale and open weight with and
without a band; the inverse and its mask; the run, the Q–R round trip and its
check; the WebGPU glue with a band; the `transform_config` stamp.

## What reads a band

| consumer | what it does with the band | after the fix |
|---|---|---|
| the run's ΔPDF stage (`pipeline.delta_pdf`) | passes `DeltaPdfParams.q_band` to `compute_delta_pdf` | the fixed map |
| the Q–R page (`consistency_reconstruction`) | the same call, the band given apart | the same map as the run, bit for bit |
| `invert_delta_pdf`, `_finish_inverse` | read the ΔPDF's `support` and `subtracted_mean` | `c` goes back inside the band only; the mask ends at the band |
| the round-trip check (`pdf_consistency_check`, `_even_part_metrics`) | compare inside `recon.mask` and the band | metrics agree to rounding |
| the browser (`webbridge`, `web/src/gpu`) | Python prepares and finishes; the GPU runs the FFT core only | the same mean; no TypeScript holds a band, a mean or a window |
| `transform_config`, the ΔPDF file's logs | record `q_band` | a banded run's stamp ends with `band_mean=in_band`; a banded ΔPDF from before the fix lacks it, reads as stale ("it was made with other ΔPDF settings") and the next run remakes it. A stamp without a band is unchanged |
| the validation's scorer (`validation/score.py`) | remakes the truth's ΔPDF with the run's recorded settings | consistent for runs made after the fix; its baselines have no band |
| NEBULA Pilot | reads the run's ΔPDF and its check | the values of a banded run change with the map; no tool, key or wording changed |

## The windowed inverse

`invert_delta_pdf(deapodize=False)` puts the mean back as `c·w` without
dividing the window out. It used to add `c·w` to every voxel. With the band's
voxels entering as 0 instead of `−c·w`, that would leave `c·w` outside the
band where it gave 0 before, and it already left `c·w` on the voxels off a
support. It now adds `c·w` only where data were transformed (the support
inside the band), so the result is `w·I` there and 0 elsewhere, as the forward
input has it. Without a support or a band nothing changes. No caller in the
package uses the windowed inverse; the deapodized one always zeroed those
voxels.

## Not changed

- `subtract_smooth_bg` still blurs the uncut volume and the band is cut after
  it.
