# Tool results and goals with the skills off (validation arm C)

Arm C's text where it differs from arm B's: the stages' goals, the results that carry inference (a goal, a criterion, a verdict's or a reading's words: inference.ts, 6-inference.md), the calls arm B's skill gate refuses, read_skill called by name, and the tuning prompt for the flatten. Each tool is called through `runToolCall` with the skills' switch off (`skills: false` in its context) and the tools `toolsWithSkills(CHAT_TOOLS, false)` gives; every other sampled result reads as in 4-tool-results.md.

Update from web/: `npx vitest run src/llm/__tests__/modelVisible.test.ts -u`, then read the diff.

## The stages' goals with the skills off

`STAGE_GOALS_WITHOUT_SKILLS` (tune/prompts.ts; `WORDS.goalWithoutSkills`, verdicts/rules.ts): in assess_stage's single-stage result and the tuning prompts.

### rings

```text
Remove powder/Al rings: mean_ring_energy_ratio as low as the trials reach on every plane (its floor is set by the diffuse, not 0; near 0.4–0.5 can be ring-free), while over_subtraction_fraction and after_negative_fraction stay small (a few percent from noise), and each raw ring ends level with the diffuse beside it: max_ring_dent (how far the deepest ring sits below its flanks, a share of the diffuse there) and max_ring_left (a ring left over) both 0: they count only residuals beyond 3 × their plane's noise_fraction, so any value above 0 is a real dent or leftover (worst_ring_dent and worst_ring_left say on which plane and at which |Q|). A bump counts only if it is a powder ring, rising in nearly every direction over the sphere (shells_judged); the others are the crystal's own scattering, which the removal must leave and subtracts nothing from (per_plane marks them ring: false, out of its worst_ring_dent and worst_ring_left). Lower ring energy bought by over-subtracting (negatives or ring dents rising) is worse, not better.
```

### punch

```text
Remove every sharp peak that should go while punching as little as possible (punched_fraction small): every punched voxel is diffuse signal thrown away and later backfilled. Missed lattice peaks (leftover_at_nodes) and Bragg tails (leftover_bragg_tails: maxima beside a punched Bragg peak's hole, or within 0.25 Å⁻¹ of it, holding 3 % or more of its height) must reach 0 on every plane; leftover_beside_holes counts every maximum at a hole's rim, the faint ones under 3 % included. Off-lattice sharp peaks the search punches unless their positions are protected: leftover_on_protected_planes_sharp of them sit on protected planes and stay by design (whether they are real is the user's call), while the rest of leftover_off_lattice_sharp are peaks the search left, so fewer of those is better where they are spurious; leftover_off_lattice_broad (FWHM ≥ 5 voxels along a slice axis) stay. left_after_backfill: the peaks at nodes and Bragg tails on the backfilled planes, reported. Fewer leftovers win only if the punched fraction does not grow substantially; lowering the significance or the search floor punches noise and diffuse maxima, raising them leaves weak peaks.
```

### backfill

```text
Fill punched holes seamlessly: median_seam_sigma ≲ 1, bright_fill_fraction small, checkerboard_fraction near 0.5.
```

### flatten

```text
Bring the per-|Q|-shell floor to about 0 and level across |Q| (floor_after near 0 in all thirds) without over-subtracting (floors well below 0), and leave no pedestal: floor_trend (|rank correlation| of the floors with |Q|, over the outer half of the shells the counts reach) well below 1 and floor_span_fraction well below 1 (pedestal_left false). after_floor_max_sigma is the floors in the cut's own σ, which the diffuse sets: it reads above 1 on sound flattens and is no goal by itself.
```

### pdf

```text
The ΔPDF must show features above noise (feature_snr) with the transform's reach inside the measured coverage: window_weight_on_unmeasured, the share of the window's weight on unmeasured reciprocal space, must stay at or below 1e-3, where the backend's own window keeps it (a trial past it is not a candidate). max_symmetry_break is the x–y section's largest RMS difference from its image under the declared group's operations that map it onto itself (none declared: the cell's in-plane operations; worst_symmetry_op names it). back_fft_pearson_r_even, the round trip against the data's even part under Q → −Q (what the real transform keeps), must stay near 1; back_fft_pearson_r against the data is lower by the odd part (back_fft_odd_share, counting noise on unsymmetrised data). Without a band or crop the round trip is the identity, so neither can rank trials. Apodization trades real-space resolution against truncation ripples; prefer the default unless another is clearly better on feature_snr without the reach leaving the coverage.
```

# The results that read otherwise

## measure_reciprocal_cut {"plane":"h0l","value":1}

```json
{
  "cut": "H–L plane at K = 1",
  "ring_removal": {
    "before_ring_energy": 0.0866,
    "after_ring_energy": 0.0167,
    "ring_energy_ratio": 0.193,
    "over_subtraction_fraction": 0,
    "after_negative_fraction": 0,
    "ring_residuals": [
      {
        "at": 1.79,
        "fwhm": 0.11,
        "residual_fraction": 0.0718,
        "noise_fraction": 0.00937,
        "significant": true
      },
      {
        "at": 3.18,
        "fwhm": 0.16,
        "residual_fraction": 0.124,
        "noise_fraction": 0.0161,
        "significant": true
      }
    ],
    "worst_ring_dent": null,
    "worst_ring_left": {
      "at": 3.18,
      "fwhm": 0.16,
      "residual_fraction": 0.124,
      "noise_fraction": 0.0161,
      "significant": true
    },
    "suggested_display_vmax": 73.43,
    "n_finite": 5497
  },
  "bragg_punch_leftover": {
    "suspicious_peaks": [
      {
        "xy": [2, 0],
        "intensity": 452,
        "local_background": 21,
        "contrast": 21.5,
        "sigma": 332,
        "fwhm_voxels": [1, 1],
        "broad": false,
        "hkl": [2, 1, 0],
        "at_node": true
      },
      {
        "xy": [1.5, -1.938],
        "intensity": 27.2,
        "local_background": 21.1,
        "contrast": 1.29,
        "sigma": 8.63,
        "fwhm_voxels": [2, 19],
        "broad": true,
        "hkl": [1.5, 1, -1.938],
        "at_node": false,
        "on_protected_plane": false
      }
    ],
    "n_suspicious": 2,
    "n_at_nodes": 1,
    "n_off_nodes": 1,
    "n_on_protected": 0,
    "n_broad_off_nodes": 1,
    "n_bragg_tails": 0,
    "n_beside_holes": 0,
    "n_faint": 0,
    "n_skipped_noisy": 0,
    "scan_sigma_threshold": 8
  },
  "backfill": {
    "n_filled": 180,
    "fill_coverage": 0.0327,
    "median_seam_sigma": 0.227,
    "p95_seam_sigma": 0.495,
    "bright_fill_fraction": 0,
    "checkerboard_fraction": 0.267
  },
  "flatten": {
    "removed_fraction": 0.907,
    "floor_before": [17.3, 20, 20.5],
    "floor_after": [0.334, 1.73, 0.546],
    "after_floor_max_sigma": 2.05,
    "after_negative_fraction": 0.0538,
    "floor_trend": 0.224,
    "floor_span_fraction": 0.125,
    "floor_judged_q": [2.17, 4.22]
  },
  "notes": [],
  "fields": "ring_removal: ring_energy_ratio, after/before share of the radial profile in ring bumps (diffuse keeps it above 0: 0.4–0.5 can be ring-free); over_subtraction_fraction, after_negative_fraction: voxels driven negative (a few percent is noise); ring_residuals per bump of the raw profile: residual_fraction against the diffuse beside it (negative a dip, positive a bump left), significant beyond 3 × noise_fraction; no ring verdict: one cut's bumps include the crystal's own scattering. bragg_punch_leftover: sharp peaks the punch missed on this cut, not what its search found: n_at_nodes, missed Bragg peaks; n_bragg_tails, maxima beside a punched Bragg peak's hole holding 3 % or more of it (n_beside_holes: every maximum beside a hole; n_faint: those under 3 %); n_off_nodes, off the lattice (on_protected_plane: kept by design); n_broad_off_nodes, FWHM ≥ 5 voxels. backfill: median_seam_sigma, |fill − rim| in σ (≲ 1 seamless); checkerboard_fraction, 0.5 random. flatten: floor_before, floor_after: shell floors by third of |Q|; after_negative_fraction ≈ 0.25 by construction; floor_trend, floor_span_fraction over the outer half of the |Q| shells the counts reach (floor_judged_q): both 0.8 or more is a pedestal (the verdict reads the volume's floors); after_floor_max_sigma is reported, not judged."
}
```

## measure_dpdf_cut {"plane":"xz","value":0}

```json
{
  "cut": "ΔPDF x–z section at y = 0 Å",
  "delta_pdf": {
    "origin_excluded_radius": 0.6,
    "background_sigma": 0.502,
    "feature_snr": 252,
    "strong_feature_fraction": 0.0634,
    "positive_fraction": 0.763,
    "anisotropy_ratio": 1,
    "anisotropy_angle_deg": 0,
    "radial_trend": [8.68, 0.781, 0.302]
  },
  "sigma_of": "this section outside the origin's disk, robust",
  "fields": "All in this section's robust σ outside the origin's disk. feature_snr: the strongest feature over background σ; strong_feature_fraction: voxels beyond 5σ; positive_fraction: 0.5 is balanced ±; anisotropy_ratio: 1 isotropic, above ~1.5 rods or sheets, along anisotropy_angle_deg in the plane; radial_trend: mean |ΔPDF| in the inner, middle and outer shells."
}
```

## assess_stage {}

```json
{
  "rings": {
    "verdict": "needs attention",
    "criterion": "No powder ring left above, or dented below, three times its plane's noise. A bump is a powder ring only if it rises in nearly every direction over the sphere (at least 0.15 of its median height in 90 % of directions).",
    "headline": "ring ratio 0.23 · over-sub ≤ 0 · ring dent ≤ 0 · left ≤ 0.125 (0kl, 3.2 Å⁻¹)",
    "stage_shells": "removed 1 at |Q| 3.20 Å⁻¹; left 1: 3.93 isotropy",
    "mean_ring_energy_ratio": 0.23,
    "max_over_subtraction_fraction": 0,
    "max_ring_dent": 0,
    "max_ring_left": 0.125,
    "worst_ring_dent": null,
    "worst_ring_left": {
      "plane": "0kl",
      "at": 3.2,
      "residual_fraction": 0.125
    },
    "shells_judged": [
      {
        "at": 0.911,
        "ring": false,
        "isotropy": 0.04
      },
      {
        "at": 1.43,
        "ring": false,
        "isotropy": 0.04
      },
      {
        "at": 3.2,
        "ring": true,
        "isotropy": 0.86
      },
      {
        "at": 3.93,
        "ring": false,
        "isotropy": 0.04
      }
    ]
  },
  "punch": {
    "verdict": "needs attention",
    "criterion": "No Bragg peak missed at a lattice node or left as a tail beside its hole (3 % or more of its height), and no sharp peak left off the lattice outside the protected planes. Broad maxima stay.",
    "headline": "1 missed at nodes · 0 Bragg tails · 0 sharp off-lattice · 0 broad maxima kept · punched 0.03",
    "leftover_at_nodes": 1,
    "leftover_bragg_tails": 0,
    "leftover_beside_holes": 0,
    "leftover_on_protected_planes_sharp": 0,
    "leftover_off_lattice_broad": 0,
    "leftover_off_lattice_sharp": 0,
    "left_after_backfill": 1,
    "strongest_leftover": {
      "plane": "hk0",
      "sigma": 374,
      "fwhm_voxels": [1, 1],
      "broad": false,
      "hkl": [2, 1, 0],
      "at_node": true
    },
    "mean_punched_fraction": 0.03,
    "fitted_peaks": 14
  },
  "backfill": {
    "verdict": "meets its goal",
    "criterion": "The fills meet their surroundings: a median seam of 1σ or less.",
    "headline": "seam 0.218σ · bright ≤ 0",
    "mean_median_seam_sigma": 0.218,
    "max_bright_fill_fraction": 0
  },
  "flatten": {
    "verdict": "meets its goal",
    "criterion": "No pedestal: the volume's floor trend and span both 0.8 or more over the outer half of the |Q| shells the counts reach. The largest floor in σ is reported, not judged: σ is the cut's own spread, and the floors follow the diffuse level.",
    "headline": "floor ≤ 2.78σ · trend 0.00268 · span 0.207 · no pedestal",
    "max_after_floor_sigma": 2.78,
    "floor_trend": 0.00268,
    "floor_span_fraction": 0.207,
    "pedestal_left": false
  },
  "pdf": {
    "verdict": "meets its goal",
    "criterion": "The back-FFT reproduces what the transform keeps, the data's even part under Q → −Q, to an r of 0.999 or more (a check recorded without that comparison: r against the data, judged only on data the file declares symmetrised, where the two are the same); at most 1e-3 of the window's weight on unmeasured space; and the declared symmetry kept.",
    "headline": "r 0.99714 (even part 1) · RMS 0.07132 · SNR 252 · unmeasured 2.4e-4 · symmetry off ≤ 0",
    "back_fft_pearson_r": 0.99714,
    "back_fft_normalized_rms": 0.07132,
    "back_fft_pearson_r_even": 1,
    "back_fft_odd_share": 0.00421,
    "back_fft_per_plane_r": {
      "+0.000": 0.99691
    },
    "mean_feature_snr": 252,
    "window_weight_on_unmeasured": 0.00024,
    "window_shape": "ellipsoid",
    "max_symmetry_break": 0,
    "worst_symmetry_op": "two-fold ∥ a / mirror ⊥ a",
    "symmetry_declared": true
  },
  "measured_on": ["H–K plane at L = 0", "H–L plane at K = 0", "K–L plane at H = 0"]
}
```

## assess_stage {"stage":"flatten"}

```json
{
  "flatten": {
    "verdict": "meets its goal",
    "criterion": "No pedestal: the volume's floor trend and span both 0.8 or more over the outer half of the |Q| shells the counts reach. The largest floor in σ is reported, not judged: σ is the cut's own spread, and the floors follow the diffuse level.",
    "headline": "floor ≤ 2.78σ · trend 0.00268 · span 0.207 · no pedestal",
    "max_after_floor_sigma": 2.78,
    "floor_trend": 0.00268,
    "floor_span_fraction": 0.207,
    "floor_judged_q": [2.2, 4.35],
    "pedestal_left": false,
    "per_plane": {
      "hk0": {
        "removed_fraction": 0.859,
        "floor_before": [17.6, 19.8, 21.2],
        "floor_after": [1.03, 1.98, 1.43],
        "after_floor_max_sigma": 1.79,
        "after_negative_fraction": 0.0124,
        "floor_trend": 0.333,
        "floor_span_fraction": 0.155,
        "floor_judged_q": [2.11, 4.11]
      },
      "h0l": {
        "removed_fraction": 0.9,
        "floor_before": [17, 19.2, 20.5],
        "floor_after": [0.44, 1.32, 0.721],
        "after_floor_max_sigma": 2.74,
        "after_negative_fraction": 0.056,
        "floor_trend": 0.103,
        "floor_span_fraction": 0.167,
        "floor_judged_q": [2.11, 4.11]
      },
      "0kl": {
        "removed_fraction": 0.9,
        "floor_before": [17, 19.1, 20.5],
        "floor_after": [0.427, 1.33, 0.717],
        "after_floor_max_sigma": 2.78,
        "after_negative_fraction": 0.0544,
        "floor_trend": 0.224,
        "floor_span_fraction": 0.17,
        "floor_judged_q": [2.11, 4.11]
      }
    },
    "goal": "Bring the per-|Q|-shell floor to about 0 and level across |Q| (floor_after near 0 in all thirds) without over-subtracting (floors well below 0), and leave no pedestal: floor_trend (|rank correlation| of the floors with |Q|, over the outer half of the shells the counts reach) well below 1 and floor_span_fraction well below 1 (pedestal_left false). after_floor_max_sigma is the floors in the cut's own σ, which the diffuse sets: it reads above 1 on sound flattens and is no goal by itself."
  },
  "measured_on": ["H–K plane at L = 0", "H–L plane at K = 0", "K–L plane at H = 0"]
}
```

## assess_stage {"stage":"punch"} (a run whose punch record says its sharp peaks off the lattice bunch at H ≡ ±1/3 (mod 1))

```json
{
  "punch": {
    "verdict": "needs attention",
    "criterion": "No Bragg peak missed at a lattice node or left as a tail beside its hole (3 % or more of its height), and no sharp peak left off the lattice outside the protected planes. Broad maxima stay.",
    "headline": "1 missed at nodes · 0 Bragg tails · 0 sharp off-lattice · 0 broad maxima kept · punched 0.03",
    "leftover_at_nodes": 1,
    "leftover_bragg_tails": 0,
    "leftover_beside_holes": 0,
    "leftover_on_protected_planes_sharp": 0,
    "leftover_off_lattice_broad": 0,
    "leftover_off_lattice_sharp": 0,
    "left_after_backfill": 1,
    "strongest_leftover": {
      "plane": "hk0",
      "sigma": 374,
      "fwhm_voxels": [1, 1],
      "broad": false,
      "hkl": [2, 1, 0],
      "at_node": true
    },
    "mean_punched_fraction": 0.03,
    "fitted_peaks": 14,
    "off_lattice_bunching": {
      "facts": "14 of the 17 sharp peaks the search punched off the lattice (each symmetry orbit once) lie within 0.05 r.l.u. of H ≡ ±1/3 (mod 1), where chance puts 1.9 (binomial tail 2.1e-11, under 0.00135 over 24 tests). No modulation is declared there, so the search punched them.",
      "ask_user": "14 of the 17 sharp peaks off the lattice sit at H = n ± 1/3, where about 2 would by chance. Does the sample have a modulation with k = (1/3, 0, 0)?"
    },
    "per_plane": {
      "hk0": {
        "leftover_peaks": 1,
        "at_nodes": 1,
        "bragg_tails": 0,
        "beside_holes": 0,
        "off_lattice": 0,
        "on_protected_planes": 0,
        "off_lattice_broad": 0,
        "left_after_backfill": 1,
        "strongest_leftover": {
          "xy": [2, 1],
          "intensity": 452,
          "local_background": 21.3,
          "contrast": 21.2,
          "sigma": 374,
          "fwhm_voxels": [1, 1],
          "broad": false,
          "hkl": [2, 1, 0],
          "at_node": true
        },
        "punched_fraction": 0.0291
      },
      "h0l": {
        "leftover_peaks": 0,
        "at_nodes": 0,
        "bragg_tails": 0,
        "beside_holes": 0,
        "off_lattice": 0,
        "on_protected_planes": 0,
        "off_lattice_broad": 0,
        "left_after_backfill": 0,
        "strongest_leftover": null,
        "punched_fraction": 0.0305
      },
      "0kl": {
        "leftover_peaks": 0,
        "at_nodes": 0,
        "bragg_tails": 0,
        "beside_holes": 0,
        "off_lattice": 0,
        "on_protected_planes": 0,
        "off_lattice_broad": 0,
        "left_after_backfill": 0,
        "strongest_leftover": null,
        "punched_fraction": 0.0305
      }
    },
    "goal": "Remove every sharp peak that should go while punching as little as possible (punched_fraction small): every punched voxel is diffuse signal thrown away and later backfilled. Missed lattice peaks (leftover_at_nodes) and Bragg tails (leftover_bragg_tails: maxima beside a punched Bragg peak's hole, or within 0.25 Å⁻¹ of it, holding 3 % or more of its height) must reach 0 on every plane; leftover_beside_holes counts every maximum at a hole's rim, the faint ones under 3 % included. Off-lattice sharp peaks the search punches unless their positions are protected: leftover_on_protected_planes_sharp of them sit on protected planes and stay by design (whether they are real is the user's call), while the rest of leftover_off_lattice_sharp are peaks the search left, so fewer of those is better where they are spurious; leftover_off_lattice_broad (FWHM ≥ 5 voxels along a slice axis) stay. left_after_backfill: the peaks at nodes and Bragg tails on the backfilled planes, reported. Fewer leftovers win only if the punched fraction does not grow substantially; lowering the significance or the search floor punches noise and diffuse maxima, raising them leaves weak peaks."
  },
  "measured_on": ["H–K plane at L = 0", "H–L plane at K = 0", "K–L plane at H = 0"]
}
```

## grain_check {}

```json
{
  "off_lattice_orbits": 7,
  "judged": 7,
  "near_bragg_nodes": 0,
  "near_offset_angle_deg": null,
  "far": [
    {
      "hkl": [1.5, 0.5, 0],
      "q": 2.484,
      "offset_q": 1.111
    },
    {
      "hkl": [0.5, 1.5, 0],
      "q": 2.484,
      "offset_q": 1.111
    },
    {
      "hkl": [2.5, 0.5, 0],
      "q": 4.005,
      "offset_q": 1.111
    },
    {
      "hkl": [0.5, 2.5, 0],
      "q": 4.005,
      "offset_q": 1.111
    },
    {
      "hkl": [1.5, 1.5, 0],
      "q": 3.332,
      "offset_q": 1.111
    },
    {
      "hkl": [0.5, 0.5, 1],
      "q": 1.924,
      "offset_q": 1.111
    },
    {
      "hkl": [1.5, 0.5, 1],
      "q": 2.939,
      "offset_q": 1.111
    }
  ],
  "rotated_copy": {
    "indexed": 0,
    "misorientation_deg": null
  },
  "random_control": 0,
  "verdict": "no second grain of this phase: a rotated copy of the Bragg lattice indexes only 0 of the 7 strongest off-lattice orbits (random directions: 0). 7 lie farther from any node",
  "off_lattice_peaks": 8,
  "declared_symmetry": "mmm",
  "punch_cell": [1, 1, 1]
}
```

# The calls arm B's gate refuses, and read_skill

## update_settings {"changes":{"flattenQ2":true}}

No skill read: arm B's gate refuses it until reduction-qc is read (4-tool-results.md); arm C has none.

```json
{
  "changed": [
    {
      "setting": "flattenQ2",
      "from": false,
      "to": true
    }
  ],
  "rerun_from": "flatten"
}
```

## tune_pipeline {"stages":["punch"],"trials_per_stage":2} (a stubbed tuning run of 5.2 min, no skill read)

No skill read: it runs, and passes the switch on to the tuning prompts.

```json
{
  "minutes": 5.2,
  "stages": [
    {
      "stage": "punch",
      "status": "done",
      "tuned": true,
      "chosen_trial": 2,
      "of": 2,
      "changes": {
        "punchMinSig": 4
      },
      "result": "0 missed at nodes · 0 sharp off-lattice · 2 broad maxima kept · punched 0.033",
      "trials": [
        {
          "n": 1,
          "changes": {},
          "result": "1 missed at nodes · 0 sharp off-lattice · 2 broad maxima kept · punched 0.031"
        },
        {
          "n": 2,
          "changes": {
            "punchMinSig": 4
          },
          "result": "0 missed at nodes · 0 sharp off-lattice · 2 broad maxima kept · punched 0.033"
        }
      ],
      "why": "Trial 2 punched the missed node (1 → 0 at nodes) for 0.002 more punched fraction."
    }
  ],
  "note": "Done. The punch's settings changed; run the pipeline from the punch to write them.",
  "write_outputs_with": {
    "tool": "run_pipeline",
    "from_stage": "punch"
  }
}
```

## read_skill {"name":"reduction-qc"} (called by name: it is not offered)

```text
Error: no tool named read_skill. Available: describe_dataset, ring_survey, bragg_sense, current_view, measure_reciprocal_cut, measure_dpdf_cut, assess_stage, texture_check, qmax_coverage, symmetry_check, dpdf_contrast, dpdf_peaks, grain_check, ub_check, compare_laue_classes, radial_profile, line_profile, bragg_peaks, consistency_details, run_log, compare_datasets, run_verdict, configure_settings, update_settings, run_pipeline, tune_pipeline, regrid_refined_ub, show_in_viewer, mark_region
```

## The tuning prompt for the flatten, what to try

`buildProposeMessages({ stage: "flatten", …, skills: false })` with a synthetic trial: the goal and the settings' help with the skills off. The system message is TUNE_SYSTEM (3-tuning-prompts.md).

```text
Stage: Flatten.
Goal: Bring the per-|Q|-shell floor to about 0 and level across |Q| (floor_after near 0 in all thirds) without over-subtracting (floors well below 0), and leave no pedestal: floor_trend (|rank correlation| of the floors with |Q|, over the outer half of the shells the counts reach) well below 1 and floor_span_fraction well below 1 (pedestal_left false). after_floor_max_sigma is the floors in the cut's own σ, which the diffuse sets: it reads above 1 on sound flattens and is no goal by itself.

Settings you may change (use these names exactly):
- flattenQ2 (true | false; default false): model only: also fit b·Q², the smooth rise of an inelastic background (thermal diffuse; with X-rays also Compton); it varies too slowly to follow pair correlations.
- flattenFitQMax (number in [3, 25]; default 10): model only: end (Å⁻¹) of the |Q| range the model is fitted to (from 0.8).
- flattenEstimator (one of model | floor | snip; default model): Pedestal estimator. model (default): a fitted const (+ c·F(Q)² when a magnetic ion is set) on the per-shell low floors. floor: the floors themselves. snip: a SNIP background.

Current settings: {"flattenQ2":false,"flattenFitQMax":10,"flattenEstimator":"model"}
Settings already chosen for earlier stages: {}
Trials so far (trial 1 = the current settings): [{"trial":1,"settings":{"flattenQ2":false,"flattenFitQMax":10,"flattenEstimator":"model"},"metrics":{"floor_trend":0.97,"floor_span_fraction":1.2,"pedestal_left":true}}]

Propose up to 2 new settings to try, each different from every trial so far and
each changing as few settings as possible, with a one-sentence reason tied to the metrics.
Reply as {"candidates": [{"changes": {"<setting>": <value>}, "why": "<reason>"}]}.
If the current settings already meet the goal, reply {"candidates": []}.
```
