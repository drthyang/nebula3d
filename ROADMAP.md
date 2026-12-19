# Roadmap

## Pipeline

```text
[ Mantid / symmetrised HKL volume ]
        |
        v
  0. Symmetry average               implemented (optional, default OFF)
  1. Powder-ring subtraction        implemented, real-data QA active
  2. Bragg/satellite punch          implemented, real-data QA active
  3. Bragg-hole backfill            implemented, real-data QA active
  4. Radial-background flatten      implemented (background removal, default ON)
  5. 3D-ΔPDF Fourier transform      implemented, centring bug fixed
  6. Back-FFT consistency check     implemented (inverse-FFT round trip vs data)
```

Stage 6 inverse-transforms the ΔPDF back to reciprocal space
(`nebula3d.analysis.invert_delta_pdf`) and compares it to the diffuse data the ΔPDF
was built from, writing a metric (Pearson r + normalised RMS residual) and a
`data | back-FFT | residual` figure. A gross mismatch would flag a transform bug or an over-aggressive
`crop_hkl` / apodization.  Default ON (`pdf_check_enabled`).

Background removal is an explicit step (4 — the radial flatten), not a hidden
blur inside the FFT; the transform's own Gaussian `SUBTRACT_BG` defaults off and
is only the alternative remover. The current development goal is to enter the
final 3D-ΔPDF stage with a well-organized cleanup stack and clear defaults.

## Phase 1 — Foundation  Complete

| Task | Status |
|------|--------|
| `HKLVolume` data model | done |
| Mantid NeXus / HDF5 / legacy HKL I/O | done |
| Visualization primitives | done |
| Test suite | done |

## Phase 2 — Powder-Ring Subtraction  Implemented

Current production path:

- `examples/remove_rings_3d.py`
- Two selectable models (`RingParams.ring_model`): `PatchedRadialRingModel`
  (`"patched"`, **default**) and `ParametricRingModel` (`"parametric"`, separable
  pseudo-Voigt × per-ring Fourier texture; rolling / peaks radial modes).
- Per-H-plane fit over the full 3D volume.
- Cross-H shell confirmation and amplitude ceilings in the 3D driver.

Current decisions:

- Ring removal is subtractive only.
- **Patched is the default model.** A/B with `examples/compare_ring_models.py`
  showed that patched and parametric rolling are close but fail oppositely
  (patched over-subtracts at the ring centres, parametric under-subtracts on
  H=1/3); patched hugs the diffuse baseline better overall.
- Use the Mantid-background-subtracted `*_cc_sub_bkg.nxs` input when available
  (but see Open validation — the un-subtracted `*_cc.nxs` is under evaluation).
- `RING_PRESET=cc_on` is preferred for the cleaner background-subtracted data.
- Keep `q_step=0.02` as the stable default. Finer `0.015` can reduce ring
  leftovers but has not been adopted because it can remove broad diffuse signal.
- `profile_method="median"` and low/zero texture-Q pooling remain the preferred
  levers for ring residuals.

Resolved issues:

- Ring off-centering was rechecked and is not a blocker on testable data.
- Mask-and-replace ring cleanup was removed because radial excess is not a valid
  separator between ring and diffuse signal.
- Integer-H phantom ring troughs are suppressed by cross-H ring confirmation and
  amplitude ceilings.

Open validation:

- Inspect residual weak ring arcs after Bragg cleanup.
- Decide whether the `cc_on` preset should become the default script preset for
  all available real data.
- **Texture-contrast compression (both models).** The fitted azimuthal texture
  `T(φ)` is flattened well below the data's contrast at bright shells
  (e.g. the Al 111 ring at H=0) → bright arcs under-subtracted, dim arcs over-subtracted.
  Lever is contrast (lower `texture_ridge`, higher `n_fourier`), not a background
  term. The mean removal-% metric is blind to it; judge on the texture overlay
  (`examples/tune_parametric_ring.py`) and the diverging / per-φ residual figures
  (`examples/compare_ring_models.py`).
- **Input under evaluation:** raw `*_cc.nxs` (no Mantid empty-background
  subtraction) vs `*_cc_sub_bkg.nxs`, since the subtracted file may add artifacts.

## Phase 3 — Bragg Punch And Backfill  Implemented

Current production path:

- `examples/punch_bragg_3d.py`
- `examples/backfill_bragg_3d.py`
- `examples/explore_slice.py` for interactive all-H QA.

Current recommended QA settings:

```bash
MODE=both
MIN_I=0.8
MIN_PROM=0.8
INTEGER_FIT_POSITION=1
INTEGER_FIT_SHAPE=1
INTEGER_H_GUARD=0.12
MIN_SIGNIFICANCE=5
PUNCH_FOOTPRINT=profile
PROFILE_N_SIGMA=0.5
SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667
SEARCH_EXCLUDE_H_WIDTH=0.08
BACKFILL_METHOD=laplace
```

Current decisions:

- Every detection, integer node or search summit, must be significant against
  its own error: an integrated excess over half the resolution ellipsoid of at
  least 5σ (`min_significance`). Without it, the search punched single-voxel
  noise at the high-|Q| coverage edge: about half the search peaks on measured
  data, merged into two large holes. See `docs/algorithms/bragg_cleanup.md`.
- Each peak is punched as far as its own tail is measurable
  (`punch_footprint="profile"`, 0.5σ). The tail shape is the dataset's stacked
  Bragg profile, learned per run from its brightest peaks, not a scaled
  ellipsoid. On measured data that clearly reduces the brightest peaks'
  leaking tails.

- The direct beam is punched separately as an origin ellipsoid
  `INCIDENT_ELLIPSOID_R_HKL=0.15,0.50,1.00`.
- `MODE=both` is visually preferred over integer-only, but unrestricted search
  can damage fractional-H diffuse planes. Search exclusions protect those planes.
- Integer-node Bragg holes are guarded in H so they do not bleed from integer-H
  planes into fractional-H diffuse planes such as `H=±1/3` or `H=±2/3`.
- Ordinary Bragg holes are filled from the diffuse around each hole by the
  harmonic (Laplace) fill (`method="laplace"`, default since 2026-10-06;
  `method="local"` = the shell median, flat). On the moved-hole test
  (`bragg_qa.refill_test`) both fills leave ΔPDF errors of a few per cent of
  the real signal at the lattice vectors. Laplace has the smaller per-voxel bias and no
  step at the rim. The former `q_shell` default (|Q|-shell level) is biased at
  every lattice node and leaves spurious ΔPDF features at the lattice vectors.
- Direct-beam backfill remains a special just-outside-`|Q|` fill.

QA tools (2026-10-05):
- `examples/qa_punch_fill.py` (real data: detection significance, merged
  holes, tails leaking past each hole, fill step);
- `examples/benchmark_punch_fill.py` (ground truth on the demo volume:
  Bragg left, diffuse removed, fill bias, ΔPDF error at the lattice vectors).

Open validation:

- Confirm guarded `MODE=both` leaves no important small Bragg peaks.
- Punch shape: done 2026-10-06. The profile-matched punch follows each peak's
  measured tail (the mosaic tail along θ̂); see
  `docs/algorithms/bragg_cleanup.md`. Open:
  - its larger, more merged holes;
  - the H guard leaves the brightest Bragg tails in the fractional-H
    satellite planes it protects. Subtracting the predicted tail there,
    instead of punching, would follow from the learned profile.
- Fill (2026-10-06): the moved-hole test shows the fill of ordinary diffuse is
  a minor error source on the measured data tested, and Laplace is now the
  default. A fill that continues the rise toward each node is not used: that
  rise is mostly the residual Bragg tail the profile punch leaves at 0.5σ,
  and the thermal diffuse under the nodes was weak in the data tested.
  Revisit for samples with strong thermal diffuse: on the demo volume both
  fills under-fill it by ~70–75 %.
- `detect_window_q` (Å⁻¹ detection window) adds many integer nodes on
  measured data; validate before making it the default.
- Measure the `q_shell` → `local`/`laplace` change on measured ΔPDFs at the
  lattice vectors.
- Decide whether search exclusions should be derived from known magnetic diffuse
  planes rather than passed manually.

## Phase 3b — Radial-Background Flatten  Implemented (default ON, step 4)

Isotropic complement to the per-plane ring removal: sweeps spherical `|Q|`
shells, measures each shell's background **floor** (p25), fits the isotropic
pedestal `const + c·F(Q)²` to those floors and subtracts the fitted curve.

- `nebula3d.preprocessing.flatten_radial_background` (`src/nebula3d/preprocessing/radial_flatten.py`);
  form factors in `src/nebula3d/preprocessing/form_factor.py`
- `examples/flatten_background_3d.py`; the explicit background-removal step 4 in
  `run_pipeline.py`, default ON (disable with `FLATTEN=0`). The ΔPDF's own
  Gaussian `SUBTRACT_BG` blur defaults off — it is the alternative remover, never
  combined with the flatten.
- Default estimator `model`, fitted over 0.8–10 Å⁻¹; the default `ion=None`
  fits a constant only, and naming the sample's magnetic ion adds `c·F(Q)²`
  with the dipole form factor `⟨j0⟩ + (2/g − 1)⟨j2⟩`. `floor` and `snip`
  (free-form curves) remain for comparison.

**Why the model (2026-10-06).** Both model terms are self (single-site)
scattering — nuclear incoherent and single-ion paramagnetic
`∝ F(Q)²` — so they reach the ΔPDF only at r ≈ 0. The previous default, the
p25 floor smoothed at 0.1 Å⁻¹, also followed the isotropic `sin(Qr)/(Qr)`
terms of real pair correlations and subtracted them: on measured data it
carved spherical shells into the short-range ΔPDF, and on
the demo ground truth its ΔPDF error at 2–5 Å was 42 % against 13 % with no
flatten. Published 3D-ΔPDF practice has no percentile floor; the closest
precedent subtracts only the uncorrelated paramagnetic scattering (Roth et al.,
IUCrJ 5, 410, 2018). Limits: for Ising-like moments the self term is
`F²(1 − (Q̂·ê)²)` and only its shell average is removed; a smooth non-F²
background stays in.

Use the flatten instead of a K-L `SUBTRACT_BG` blur, not with it. The blur can
attenuate on-axis real-space signal at the same length scale as the smooth
background, while the isotropic flatten preserves anisotropic contrast by
subtracting only a function of `|Q|`. Judge the result on representative planes
and by the round-trip consistency check.

Robustness should be checked with `examples/validate_flatten.py`, a
**non-circular** QA (the per-shell-median check is nearly tautological). The
2026-09 diagnostics, measured for the `floor` estimator:

- **Background is isotropic** — octant-floor spread / |bg| well below the 0.3
  threshold, so subtracting one level per |Q| shell is valid; we are not mislabeling
  anisotropic structure as background.
- **Features preserved** — strong anisotropic (Bragg/satellite) contrast 100%
  retained; the subtraction is a function of |Q| alone, so it cannot distort
  anisotropy (only shifts the radial mean).
- **No over-subtraction** — negative fraction stable at the p25 expectation
  (~25%), deep negatives (< −3σ) rare. `median`/`mode` centred
  the shell (~50% negative) and were removed.

Open validation:

- Caveat (bounded): only a small fraction of voxels sit beyond the reliably-sampled
  |Q| ≈ 10 Å⁻¹; the model is fitted below that and evaluated analytically there.
- The model omits the Debye–Waller fall-off of the incoherent constant and
  absorption; compare against the measured-background (`cc_sub_bkg`) inputs.
- For a 3D-PDF (Bragg-kept) input the flatten also passes, but the un-punched
  direct beam dominates the innermost shells (a background span far larger
  than after backfill); treat the direct beam before flattening if the
  flatten is used in the PDF path.
- Optional future work: an H-aware residual-cross reduction that lowers the
  leftover L=0 cross without harming sharp on-axis peaks.

## Phase 4 — 3D-ΔPDF  Implemented

Implemented API and drivers:

- `nebula3d.analysis.compute_delta_pdf` (algorithm: `docs/algorithms/delta_pdf.md`)
- apodization: `hann`, `gaussian`, `none`; optional mean subtraction; symmetric
  zero padding; real-space axes from the UB matrix
- window shape: separable, or an ellipsoid invariant under the lattice's point
  group (`window_shape="auto"` picks it for hexagonal cells); `support=` (the
  input's mask) makes masked voxels ΔI = 0 and fits the ellipsoid to the
  measured coverage
- `examples/delta_pdf.py` — full 3D transform; slice/line-cut/radial PNGs and a
  `_delta_pdf.h5` cache
- `examples/delta_pdf_plane.py` — single reciprocal H-plane 2D-ΔPDF
- `examples/explore_delta_pdf_ortho.py` — interactive viewer, all three
  orthoslice planes at once (recommended); `examples/explore_delta_pdf.py` —
  single y_K–z_L plane with an x_H slider
- `examples/run_pipeline.py` — one-command end-to-end ΔPDF runner (resume-aware)

Correct transform recipe `fftshift(fftn(ifftshift(·)))` with symmetric padding;
the real part is valid for centrosymmetric (Laue-symmetrised) data.

Resolved issues:

- **Fourier-centring bug fixed (2026-06-05).** The transform lacked `ifftshift`
  on the centre-origin input and used one-sided padding, flipping real-space
  peak signs by pixel parity (mixed +/- lobes per feature; scrambled `x_H=0`).
  Guarded by `test_delta_pdf_centring_positive_peak`.
- DC handling: subtract the mean *after* windowing so `Σ I = 0` and the `r=0`
  self-correlation spike is suppressed.

Next work / open validation:

- Reduce the near-origin artifact (residual Bragg leakage, backfill
  discontinuities, direct-beam punch); consider tapered punch boundaries.
- Decide whether the principal-axis cross artifact needs masking.
- Compare apodization choices for peak sharpness vs termination ripple.
- Interpret the correlation lattice against the average structure and any
  satellite modulation.

## Phase 4b — 3D-PDF And Satellite Diagnostic  Implemented

Two siblings to the ΔPDF path, added 2026-06-08:

- **3D-PDF (total scattering, Bragg kept).** `examples/run_pipeline_pdf.py` +
  `examples/pdf_3d.py` skip the punch/backfill and transform the total
  scattering, giving a Patterson-like 3D-PDF (average structure plus diffuse).
  Reuses `compute_delta_pdf` and the shared `*_ringremoved.h5`; `SUBTRACT_BG` is
  off (it is a ΔPDF-only axis-cross fix). Output `*_3dpdf.h5` carries a `kind`
  attr so the ortho viewer labels 3D-PDF vs 3D-ΔPDF.
- **Bragg/diffuse separation diagnostic.** `examples/investigate_bragg_diffuse.py`
  + `nebula3d.analysis.peak_profile`, for diffuse scattering co-located with
  sharp Bragg or satellite features. Calibrates resolution σ(|Q|) on sharp
  Bragg peaks, fits a sharp core + broad diffuse per axis, and reports ξ and the
  diffuse fraction.

Open: decide "Phase B" — subtract the sharp core but keep the broad diffuse at
the satellites, rather than punching them.

## Phase 6 — Q-Space Bragg Punch  Complete (Q is the default since Phase 4)

Migrate the Bragg punch ([`src/nebula3d/analysis/bragg.py`](src/nebula3d/analysis/bragg.py))
from HKL-axis radii to a **Q-space resolution-ellipsoid** described by one
quadratic form `δhklᵀ A δhkl ≤ 1`. Motivation: the peak profile is a function of
**Q** (instrument resolution + size/strain/mosaic), not of the lattice constants;
HKL radii bake in the `b*` scaling and rotate the wrong way off-axis.

Key implementation point: the reciprocal metric `g = UBᵀUB` maps fractional HKL
radii into physical Q-space units. Large apparent anisotropy in HKL can become
near-isotropic in Q when lattice constants and grid sampling are accounted for.
The practical gain from Q-space punching is correct off-axis peak orientation,
support for oblique crystals, and lattice-/condition-portable parameters in
Å⁻¹.

Design — one kernel, multiple shape specs:

| Shape spec | `A` |
|------------|-----|
| legacy HKL radii `(rh,rk,rl)` | `diag(1/rh², 1/rk², 1/rl²)` |
| Q isotropic radius `ρ` (Å⁻¹) | `g / ρ²` |
| Q resolution ellipsoid `M` (radial/tangential) | `UBᵀ M UB`; φ-tail = rank-1 mod of `M` |

| Phase | Scope | Status |
|-------|-------|--------|
| 0 | Characterization + spec tests (golden masters, equivalence invariants) | **done** |
| 1 | Internal quadratic-form kernel routed through `A=diag(1/r²)`; prove equivalence | **done** |
| 2 | Opt-in Q-space spec (`punch_frame`, `punch_q_radius`, `punch_q_radii`); default = legacy | **done** |
| 3 | Unify φ-tail + shape-fit into `M` (fitter returns a 3×3 covariance) | **done** |
| 4 | Validate HKL vs Q on real data, make Q-mode adaptive, then flip the default | **done** |

Phase 0 (done): [`tests/test_bragg_qspace_phase0.py`](tests/test_bragg_qspace_phase0.py)
— 9 tests. Golden masters freeze the current default `punch_bragg` keep-mask
(sha256 + per-mechanism punch counts) on a synthetic volume built on a
representative UB; specification tests pin the HKL ↔ Q-axis equivalence the
future kernel must satisfy. No production code changed.

Phase 1 (done): the single shape kernel `_ellipsoid_inside(δ, radii | shape_matrix)`
in [`src/nebula3d/analysis/bragg.py`](src/nebula3d/analysis/bragg.py). Both `_punch_one`
and `_punch_origin_ellipsoid` now go through it. (Since the footprint module, the kernel
is `ellipsoid_inside` in [`src/nebula3d/analysis/footprint.py`](src/nebula3d/analysis/footprint.py),
and every hole is cut by `Footprints.cut`; the names in these phase notes are the ones
of their time.) The `radii=` fast path keeps the
exact `(d/r)²` arithmetic, so the Phase 0 golden masters pass **bit-identical** —
production is unchanged. The `shape_matrix=` path is the general `δᵀ A δ ≤ 1` the
Q-space work will drive (φ-tail + shape-fit stay as-is until Phase 3).
[`tests/test_bragg_qspace_phase1.py`](tests/test_bragg_qspace_phase1.py) — 5 tests:
the diagonal-matrix path matches the radii path (continuous values; masks differ
only at boundary ties), `A = g/ρ²` reproduces the metric sphere, and an
off-diagonal `A` tilts the ellipsoid.

Phase 2 (done): opt-in Q-space punch. `BraggRemover` gains `punch_frame`
(`"hkl"` default / `"q"`), `punch_q_radius` (isotropic Å⁻¹ → `A = g/ρ²`), and
`punch_q_radii` (per a*,b*,c* Å⁻¹ → `A = Pᵀ diag(1/r²) P`); `_punch_one` punches
via `shape_matrix` in Q-mode (φ-tail + per-peak HKL fit stay legacy-only until
Phase 3). Threaded through `PunchParams` → `punch_bragg`, the server
`StageParamsIn`/`build_params`, and the web Run-pipeline **Frame** selector
(HKL ↔ Q-space, Å⁻¹ radius). Default behaviour unchanged.
[`tests/test_bragg_qspace_phase2.py`](tests/test_bragg_qspace_phase2.py) — 7 tests
(metric-sphere punch, diagonal-metric equivalence to the converted HKL punch,
per-axis anisotropy) plus a server `build_params` Q-override test.

Phase 3 (done): the per-peak integer-node fit can return a full 3×3 HKL
covariance (a *tilted* resolution ellipsoid following the peak's real
orientation) instead of three axis-aligned radii, and the φ-tail is folded in as
a rank-1 tangential inflation of that matrix — replacing the union-of-two-
ellipsoids. Opt-in via `integer_fit_covariance` (default off → diagonal-radii fit
+ union φ-tail bit-identical). The covariance fit reduces *exactly* to the
diagonal radii for an axis-aligned peak. Threaded through `PunchParams`, the
server `punch_fit_covariance`, and a web punch-card toggle.
[`tests/test_bragg_qspace_phase3.py`](tests/test_bragg_qspace_phase3.py) — 8 tests
(diagonal reduction, tilted orientation, φ-tail tangent-only inflation, fit
integration, Q-mode adaptivity) plus a server `build_params` test.
**Revised 2026-10-02:** that fit took its eigenvectors in HKL (skewed by the
unequal reciprocal axis lengths), floored them at an HKL bounding box,
measured the core in a ±0.2 r.l.u. window (±1 voxel along c* on the measured
grid), and used the 35 % core's width (0.61σ). On measured data almost half
the peaks were floored on all three axes, and the default pipeline ran the
diagonal fit anyway. The covariance fit is now in Q,
cut-corrected, windowed in Å⁻¹, floored at the resolution ellipsoid by
containment, and the only shape fit (the diagonal fit and the
`integer_fit_covariance` switch were removed); see
`docs/algorithms/bragg_cleanup.md`.

Phase 4 (validating): HKL-vs-Q comparison via `examples/compare_punch_frames.py`
(since removed, with the HKL frame). The
validation path compares matched Q radii against the legacy HKL footprint and
checks whether an isotropic Q radius is justified for a given volume. Two fixes landed:
(a) Q-mode was silently ignoring `margin` — now applied; (b) Q-mode was
*fixed-shape* (bypassing the per-peak fit + φ-tail), which would under-punch
substantially vs the intended punch — Q-mode is now **adaptive** (`_fit_base_radii` floors
the per-peak fit to the Q resolution, in Å⁻¹; the diagonal fit then punches via
the same radii path as HKL). The final gate is a **ΔPDF-level A/B** through
the full pipeline ([`examples/compare_delta_pdf_frames.py`](examples/compare_delta_pdf_frames.py)),
followed by slice-level checks with `examples/plot_punch_slices.py` (since
removed).

**The default became Q** (`punch_q_radii=(0.097, 0.072, 0.115)` Å⁻¹): the punch
footprint is a lattice-/temperature-portable reciprocal-Å⁻¹ resolution floor,
still modulated by the per-peak fit + φ-tail. The Phase 0 golden master was
regenerated to freeze the new default. It is now the spherical frame
(`PunchParams.punch_frame="spherical"`, `punch_spherical_radii` the same radii
radial, polar and azimuthal); `"q"` keeps the fixed a*/b*/c* radii, and the
fractional-HKL frame has been removed.

Two findings now encoded as tests / constraints:

- **"Bit-identical" has a caveat.** A measured UB is only approximately
  orthogonal, so HKL- and Q-axis punches differ at a few boundary voxels on
  real data;
  bit-identical masks hold only for an *exactly* diagonal metric.
- **Phase-1 design constraint:** kernel-equivalence checks must compare
  **continuous quadratic values with a tolerance**, not thresholded boolean
  masks — boundary ties (`quad == 1`) flip a couple of voxels purely from
  floating-point path differences, even under an exact rotation.

Backward compatibility (a hard requirement): `punch_radii` keeps working forever
(converts to a diagonal `A`), preserving the existing bragg tests, saved
pipelines, and the web Run-pipeline ring/punch controls. Defaults move only in
Phase 4.

## Phase 7 — Performance  Planned

Running the pipeline at **full ΔPDF resolution** (no downsampling of the HKL
volume) has made the end-to-end computation heavy. The goal of this phase is to
**find and remove wasted work without changing any numerical output** — i.e. a
quality-preserving optimization pass, not an accuracy/speed trade-off.

Approach (audit first, optimize second):

- **Map the hot path.** Profile `examples/run_pipeline.py` at full resolution
  (e.g. `cProfile` / `py-spy`) to rank the real cost centres before touching
  code; record wall-time + peak memory per stage (ring removal, punch, backfill,
  flatten, ΔPDF FFT, back-FFT consistency check).
- **Hunt duplicated computation.** Suspected redundancy to confirm:
  - the back-FFT consistency check (stage 6) re-deriving quantities the forward
    ΔPDF (stage 5) already computed (window, padded grid, UB-derived axes);
  - per-H-plane ring fits recomputing shared `|Q|`/shell geometry every slice;
  - Bragg masks / `|Q|` grids / metric `g = UBᵀUB` rebuilt in multiple stages
    instead of computed once and threaded through;
  - the resume cache (`*_ringremoved.h5`, `*_delta_pdf.h5`) reloading or
    recomputing intermediates that are already on disk.
- **Cheap structural wins to evaluate:** real-input FFTs (`rfftn`/`irfftn`)
  where the data is real and centrosymmetric; in-place / dtype-aware array ops to
  cut peak memory; vectorizing per-slice Python loops; caching the apodization
  window and real-space axes.

Hard constraint: **byte-for-byte (or within-tolerance) identical results.** Each
optimization must be guarded by an equivalence test against the current output
(reuse the Phase 0 golden-master pattern and the `pdf_check` round-trip metric)
before it is accepted. No change to defaults, masks, or transform recipe.

## Phase 5 — Release Hygiene  In Progress

Before treating the pipeline as a stable release candidate:

- Keep README, QUICKSTART, ROADMAP, and algorithm docs aligned with current
  defaults.
- Keep generated data and preview images out of commits unless they are explicit
  reference artifacts.
- Add a lightweight CLI or config-file runner if env-var scripts become hard to
  reproduce.
- Done: `scripts/check.sh` mirrors GitHub CI (`.github/workflows/ci.yml`) —
  pytest + `ruff check src/ tests/` + `mypy src/nebula3d` — and can be installed as
  a `pre-push` hook.
- Done for `v0.2.0`: the recommended workflow now has a documented endpoint
  (`pdf_check` / consistency viewer), and package/web/API version metadata is
  aligned.
- Done for `v0.3.0` (beta): in-browser AI Assistant that grades the reduction
  from client-side metrics; sidebar UI refresh (global dataset switcher,
  persistent chat); in-browser low-memory mode; ~22–31 % pipeline speed-up. The
  frontend Vitest suite now runs in CI alongside lint/type-check/build.
- Done for `v0.4.0`: NEBULA Pilot, the console's agent (the AI Assistant
  renamed), with tools, skills, guardrails and evals
  ([docs/pilot.md](docs/pilot.md), [docs/evals.md](docs/evals.md)); the
  optional symmetry average (stage 0) and the Laue comparison; the UB check,
  refinement and regrid; the background correction named so in the console.
  The full list is in [CHANGELOG.md](CHANGELOG.md).
- Done for `v0.5.0`: Figure production, NEBULA Pilot's Apply cards, auto mode,
  highlights and context meter, the Bragg sensing before a run, and the
  corrected geometry on cells that are not orthogonal. The full list is in
  [CHANGELOG.md](CHANGELOG.md).
- Done for `v0.6.0`: correlation lengths from the 3D-ΔPDF, the redesigned
  Bragg profile page, a faster ring stage and flatten with the same bits, and
  the same-bits gate in CI. The full list is in [CHANGELOG.md](CHANGELOG.md).
- Done for `v0.7.0`: a click on a peak on the Bragg profile page, the ring
  removal, symmetry average, symmetry sharing, backfill and preflight on
  threads with the same bits, one thread setting (`NEBULA3D_THREADS`) and run
  policy, the punch record written compact, and one module for a Bragg peak's
  hole. The full list is in [CHANGELOG.md](CHANGELOG.md).
- Still open: add CI coverage that specifically exercises the Bragg
  guard/exclusion behavior, not just import/type checks.

## In-Browser Engine — Parallel + float32 + WebGPU (2026-08)

The 2026-08 pass removed the two limits of the static build (serial ring
removal; the ~50 M-voxel float64 ceiling):

- **Parallel ring removal** — the per-plane ring fits fan out over a pool of
  slim Pyodide ring workers (`web/src/api/ringPool.ts`,
  `web/src/workers/ringWorker.ts`, Python seam `webbridge.run_async` →
  `pipeline.remove_rings_async`).  Bit-identical to serial by construction
  (pure per-plane core in `nebula3d._ringplane`, order-independent apply;
  pinned by `tests/test_ring_parallel.py`), with in-process recompute of any
  worker-failed plane and stage-epoch-tagged messages so a reused pool can
  never apply a stale result.
- **float32 compute mode** — browser runs always use float32 volume storage
  (`PipelineParams.precision`; native default stays float64 and remains
  bit-identical to the historical pipeline).  Mixed-precision rules: axes/UB,
  |Q|-derived decisions (`nebula3d.core.q_bin_indices`), 1-D fits/solves, and
  large reductions stay float64.  Real-data validation (three measured
  48.4 M-voxel volumes): ΔPDF nrms ≤ 1e-5, |Δr| ≤ 6e-10, ≤ 2 punch-mask flips
  per volume, identical peak counts, ~15–25 % faster.  Gate: 40 B/voxel measured →
  **~80 M-voxel ceiling** (401³ = 64.5 M admitted).
- **WebGPU ΔPDF core** — forward + inverse centred FFTs run on the GPU when
  available (`web/src/gpu/`, mixed-radix Stockham, CPU-precomputed twiddles,
  numpy-pinned index math), keeping the complex FFT intermediates off the wasm
  heap entirely; scipy fallback at every rung, `fft=webgpu-f32-p5`
  transform-config token keeps CPU/GPU caches distinct.

Remaining follow-ups: a dedicated GPU-vs-CPU validation harness page
(`?gpu=validate` in-app mode), Safari/Firefox E2E pass of the worker pool, and
a Phase-A-style memory pass over the (now binding) backfill stage.

### Previous state (superseded): float64-only ceiling

The earlier resolution reduced **full-resolution float64 volumes up to
~50 M voxels** — a real 301×401×401 file (48.4 M voxels) fits — with no precision
or resolution reduction. Two things made it possible:

- **Pyodide ≥ 0.27** raised the WASM heap ceiling from 2 GB to 4 GB
  (`MAXIMUM_MEMORY=4GB`); the worker pins 0.27.7. There is no wasm64/Memory64
  Pyodide distribution, so this 4 GB 32-bit heap is the hard ceiling — the whole
  reduction must fit inside it.
- **A low-memory mode** (`NEBULA3D_LOW_MEMORY`, `nebula3d.core.low_memory`,
  always on in the browser bridge) that trades a little recompute for a smaller
  peak, **verified byte-for-byte identical to the exact path on real data** (a
  401×501×151 = 30.3 M-voxel neutron dataset: identical backfilled / flattened /
  ΔPDF volumes and identical consistency metrics; the whole reduction peaks at
  ~2.3 GB).

What low-memory mode changes (all bit-identical on the default Bragg pipeline):

- `q_magnitude` and the ring-stage plane projections accumulate from broadcast
  1-D axes — no `(nh,nk,nl)` meshgrids, no `(...,3)` stacks; and the ring stage
  drops the full-3-D |Q|/φ caches, recomputing each plane's 2-D coordinates
  instead (saves ~250 MB / two volume-sized arrays on the 30.3 M dataset).
- The ΔPDF pads to `scipy.fft.next_fast_len` (5-smooth) rather than the next
  power of two, takes the real part before the shift, and frees each FFT
  intermediate before the next allocates; the consistency check consumes the
  ΔPDF during the inverse FFT.
- The flatten stage subtracts its background **in place** over the disposable
  input, and the unused per-voxel `sigma` is freed before the ΔPDF / back-FFT
  stages (which read only data + mask).

Measured per-stage peak RSS on the 30.3 M dataset (low-memory): back-FFT
consistency check ~75 B/voxel (the binding stage, ~2.3 GB), radial flatten
~62, backfill (`q_shell`) ~59, ring removal ~60, forward ΔPDF ~45. The default
Bragg backfill is now `method="local"` (~25 B/voxel transient on a 25 M
synthetic vs ~41 for `q_shell`; `laplace` ~35) — connected-component /
`ndimage`-based, no KD-tree.

Separately, the older ring-workflow fill `backfill_ring_shells` (used by
`nebula3d.preprocessing`, not the default Bragg pipeline) *does* build a KD-tree
over every valid voxel (~90–120 B per valid voxel). Its low-memory path builds a
*local* tree per **H-slab** (band + halo) instead, bounding peak memory to one
band; the interpolation is unchanged (same |Q|-radial weighting, same neighbour
distances) — only exactly-equidistant tie resolution can differ, confined to the
fabricated estimates at punched voxels and **< 1e-5 relative in the ΔPDF**
(verified: `tests/test_backfill_blocked.py`). Normal-size volumes take the
single-tree, byte-for-byte-identical path. (`backfill_ring_shells` and its
test were since removed with the fill methods that had no physical basis.)

(The early float32 / parallel-worker prototypes on the since-deleted
`feat/in-browser-parallel-float32` branch were superseded first by this float64
resolution, and then properly landed in the 2026-08 pass above — with
bit-identity tests for the worker pool and tolerance gates for float32 that
the prototypes lacked.)  Volumes beyond the ~80 M-voxel gate still go through
the native build (`pip install -e ".[web]" && nebula3d-web` from a clone), which has no
size limit.
