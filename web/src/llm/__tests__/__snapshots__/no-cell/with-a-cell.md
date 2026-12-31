# What the user and the model read about a ΔPDF with a unit cell

## describe_dataset {}

line: synthetic_a: raw, ringremoved, braggpunched, backfilled, flattened, delta_pdf
view: –
measured on: null

```json
{"dataset":"synthetic_a","id":"synthetic_a","stages":["raw","ringremoved","braggpunched","backfilled","flattened","delta_pdf"],"reciprocal":{"grid":[97,97,97],"H":[-3,3],"K":[-3,3],"L":[-3,3],"planes":["hk0","h0l","0kl"]},"cell":{"a":4,"b":4,"c":4,"alpha":90,"beta":90,"gamma":90},"sigma":"measured","delta_pdf":{"grid":[49,49,49],"x":[-12,12],"y":[-12,12],"z":[-12,12],"q_max":8.162,"planes":["xy","xz","yz"]},"other_datasets":[{"id":"synthetic_b","label":"synthetic_b"}]}
```

## current_view {}

line: on reciprocal, H–K plane at L = 0
view: –
measured on: null

```json
{"page":"reciprocal","dataset":"synthetic_a","reciprocal_cut":{"plane":"hk0","value":0,"label":"H–K plane at L = 0"},"dpdf_cuts_A":{"x":0,"y":0,"z":4}}
```

## dpdf_peaks {}

line: 6 extrema above 5σ; strongest + at (2, 1, 0) r.l.u., 8.94 Å, 63.4σ
view: ΔPDF x–y section at z = 0 Å
measured on: null

```json
{"grouped_by":"sign, length and size (no operations are declared)","features":[{"length_A":8.944,"size_sigma":63.4,"n_vectors":1,"vectors_rlu":[[2,1,0]],"vectors_A":[[8,4,0]]},{"length_A":4,"size_sigma":-40.2,"n_vectors":1,"vectors_rlu":[[1,0,0]],"vectors_A":[[4,0,0]]},{"length_A":8,"size_sigma":21.1,"n_vectors":1,"vectors_rlu":[[0,0,2]],"vectors_A":[[0,0,8]]}],"robust_sigma":0.71,"threshold_sigma":5,"origin_disk_A":1.8,"extrema_above_threshold":6}
```

## measure_dpdf_cut {"plane":"xy","value":8}

line: ΔPDF x–y section at z = 8 Å: SNR 1.37, anisotropy –
view: ΔPDF x–y section at z = 8 Å
measured on: null

```json
{"cut":"ΔPDF x–y section at z = 8 Å","delta_pdf":{"origin_excluded_radius":0.6,"background_sigma":0.444,"feature_snr":1.37,"strong_feature_fraction":0,"positive_fraction":null,"anisotropy_ratio":null,"anisotropy_angle_deg":null,"radial_trend":[0.32,0.3,0.298]},"sigma_of":"this section outside the origin's disk, robust","fields":"All in this section's robust σ outside the origin's disk. feature_snr: the strongest feature over background σ (≳ 5 is clear signal); strong_feature_fraction: voxels beyond 5σ; positive_fraction: 0.5 is balanced ±; anisotropy_ratio: 1 isotropic, above ~1.5 rods or sheets, along anisotropy_angle_deg in the plane; radial_trend: mean |ΔPDF| in the inner, middle and outer shells."}
```

## symmetry_check {}

line: every operation tested holds
view: ΔPDF x–y section at z = 0 Å
measured on: null

```json
{"sections":"xy at z = 0 Å, xz at y = 0, yz at x = 0","operations":"declared (mmm): 7 besides the identity","ops":[{"op":"two-fold ∥ c / mirror ⊥ c","rms_difference":0,"pairs":4608,"tested_on":"xz; yz"},{"op":"two-fold ∥ a / mirror ⊥ a","rms_difference":0,"pairs":4608,"tested_on":"xy; xz"},{"op":"two-fold ∥ b / mirror ⊥ b","rms_difference":0,"pairs":4608,"tested_on":"xy; yz"},{"op":"inversion","rms_difference":0,"pairs":7200,"tested_on":"xy; xz; yz"}],"holds":["two-fold ∥ c / mirror ⊥ c","two-fold ∥ a / mirror ⊥ a","two-fold ∥ b / mirror ⊥ b","inversion"],"symmetry_declared":true,"verdict":"kept: every operation tested holds to 0.001 or better"}
```

## line_profile {"stage":"delta_pdf","along":"x","at":{"y":4,"z":8}}

line: delta_pdf along x at y=4, z=8: max 0.5824 at -6.5
view: ΔPDF x–y section at z = 8 Å
measured on: null

```json
{"stage":"delta_pdf","along":"x","through":{"y":4,"z":8},"units":"Å","points":[[-12,-0.2517],[-11.5,-0.3904],[-11,-0.5291],[-10.5,0.5323],[-10,0.3937],[-9.5,0.2552],[-9,0.1168],[-8.5,-0.02146],[-8,-0.1597],[-7.5,0.08759],[-7,0.3349],[-6.5,0.5824],[-6,-0.37],[-5.5,-0.1223],[-5,0.1254],[-4.5,0.3732],[-4,-0.579],[-3.5,-0.3953],[-3,-0.2116],[-2.5,-0.02796],[-2,0.1557],[-1.5,0.3392],[-1,0.5224],[-0.5,-0.4948],[0,-0.3125],[0.5,-0.4948],[1,0.5224],[1.5,0.3392],[2,0.1557],[2.5,-0.02796],[3,-0.2116],[3.5,-0.3953],[4,-0.579],[4.5,0.3732],[5,0.1254],[5.5,-0.1223],[6,-0.37],[6.5,0.5824],[7,0.3349],[7.5,0.08759],[8,-0.1597],[8.5,-0.02146],[9,0.1168],[9.5,0.2552],[10,0.3937],[10.5,0.5323],[11,-0.5291],[11.5,-0.3904],[12,-0.2517]],"max":{"at":-6.5,"value":0.5824},"min":{"at":-4,"value":-0.579},"median":-0.02146,"masked_fraction":0}
```

## line_profile {"stage":"delta_pdf","along":"z","at":{"x":4,"y":0}}

line: delta_pdf along z at x=4, y=0: max 14.88 at -4
view: ΔPDF x–z section at y = 0 Å
measured on: null

```json
{"stage":"delta_pdf","along":"z","through":{"x":4,"y":0},"units":"Å","points":[[-12,-0.4232],[-11.5,-0.5613],[-11,0.501],[-10.5,0.3635],[-10,0.2265],[-9.5,0.09007],[-9,-0.04556],[-8.5,-0.18],[-8,-0.3125],[-7.5,-0.4418],[-7,0.6352],[-6.5,0.5262],[-6,0.455],[-5.5,0.5123],[-5,1.156],[-4.5,5.213],[-4,14.88],[-3.5,5.385],[-3,1.495],[-2.5,1.005],[-2,-0.154],[-1.5,-0.1932],[-1,-1.175],[-0.5,-7.844],[0,-23.87],[0.5,-7.844],[1,-1.175],[1.5,-0.1932],[2,-0.154],[2.5,1.005],[3,1.495],[3.5,5.385],[4,14.88],[4.5,5.213],[5,1.156],[5.5,0.5123],[6,0.455],[6.5,0.5262],[7,0.6352],[7.5,-0.4418],[8,-0.3125],[8.5,-0.18],[9,-0.04556],[9.5,0.09007],[10,0.2265],[10.5,0.3635],[11,0.501],[11.5,-0.5613],[12,-0.4232]],"max":{"at":-4,"value":14.88},"min":{"at":0,"value":-23.87},"median":0.2265,"masked_fraction":0}
```

## compare_datasets {"kind":"dpdf","plane":"xz","value":4}

line: ΔPDF x–z section at y = 4 Å on 2 datasets
view: –
measured on: null

```json
{"cut":"ΔPDF x–z section at y = 4 Å","sigma_of":"this section outside the origin's disk, each dataset's own, robust","rows":[{"dataset":"synthetic_a","feature_snr":31.2,"strong_feature_fraction":0.0167,"positive_fraction":0.9,"anisotropy_ratio":1,"anisotropy_angle_deg":0,"radial_trend":[1.17,0.385,0.299],"back_fft_r":0.9971},{"dataset":"synthetic_b","feature_snr":31.2,"strong_feature_fraction":0.0167,"positive_fraction":0.9,"anisotropy_ratio":1,"anisotropy_angle_deg":0,"radial_trend":[1.17,0.385,0.299],"back_fft_r":0.9971}]}
```

## assess_stage {"stage":"pdf"}

line: 3D-ΔPDF: meets its goal · r 0.99714 (even part 1) · RMS 0.07132 · SNR 252 · unmeasured 2.4e-4 · symmetry off ≤ 0
view: the back-FFT check
measured on: ["ΔPDF x–y section at z = 0 Å","ΔPDF x–z section at y = 0 Å","ΔPDF y–z section at x = 0 Å"]

```json
{"pdf":{"verdict":"meets its goal","criterion":"The back-FFT reproduces what the transform keeps, the data's even part under Q → −Q, to an r of 0.999 or more (a check recorded without that comparison: r against the data, judged only on data the file declares symmetrised, where the two are the same); at most 1e-3 of the window's weight on unmeasured space; and the declared symmetry kept.","headline":"r 0.99714 (even part 1) · RMS 0.07132 · SNR 252 · unmeasured 2.4e-4 · symmetry off ≤ 0","back_fft_pearson_r":0.99714,"back_fft_normalized_rms":0.07132,"back_fft_pearson_r_even":1,"back_fft_odd_share":0.00421,"back_fft_per_plane_r":{"+0.000":0.99691},"mean_feature_snr":252,"window_weight_on_unmeasured":0.00024,"window_shape":"ellipsoid","max_symmetry_break":0,"worst_symmetry_op":"two-fold ∥ a / mirror ⊥ a","symmetry_declared":true,"per_plane":{"xy":{"feature_snr":252,"strong_feature_fraction":0.0634,"positive_fraction":0.763,"anisotropy_ratio":1},"xz":{"feature_snr":252,"strong_feature_fraction":0.0634,"positive_fraction":0.763,"anisotropy_ratio":1},"yz":{"feature_snr":252,"strong_feature_fraction":0.0634,"positive_fraction":0.763,"anisotropy_ratio":1}},"sigma_of":"each section outside the origin's disk, its own, robust","goal":"The ΔPDF must show features above noise (feature_snr) with the transform's reach inside the measured coverage: window_weight_on_unmeasured, the share of the window's weight on unmeasured reciprocal space, must stay at or below 1e-3, where the backend's own window keeps it (a trial past it is not a candidate). A window that reaches further raises feature_snr with the backfill's guesses and the box's empty corners, which is worse, not better. max_symmetry_break is the x–y section's largest RMS difference from its image under the declared group's operations that map it onto itself (none declared: the cell's in-plane operations; worst_symmetry_op names it): a trial that raises it far above your settings' value broke a symmetry your settings kept, as a separable window does on a hexagonal cell. back_fft_pearson_r_even, the round trip against the data's even part under Q → −Q (what the real transform keeps), must stay near 1; back_fft_pearson_r against the data is lower by the odd part (back_fft_odd_share, counting noise on unsymmetrised data). Without a band or crop the round trip is the identity, so neither can rank trials: back_fft_pearson_r_even below ~0.999 only flags a transform problem. Apodization trades real-space resolution against truncation ripples; prefer the default unless another is clearly better on feature_snr without the reach leaving the coverage."},"measured_on":["ΔPDF x–y section at z = 0 Å","ΔPDF x–z section at y = 0 Å","ΔPDF y–z section at x = 0 Å"]}
```

## dpdf_contrast {}

line: ± 127 (252σ, 1 of the strongest feature) · 1.7 % coloured
view: ΔPDF x–y section at z = 0 Å
measured on: null

```json
{"applied":{"limit":127,"limit_sigma":252,"share_of_strongest":1,"coloured_fraction":0.017,"from":"optimised: the 99.9th percentile of |ΔPDF|"},"robust_sigma":0.502,"sigma_of":"the three sections together, outside the origin's disk, robust","strongest_feature_sigma":252,"not_applied":{"99.5th percentile":{"limit":45.2,"limit_sigma":90.2,"share_of_strongest":0.36,"coloured_fraction":0.04,"effect":"a lower limit: brighter, weaker correlations and more of the ripple coloured"},"99.97th percentile":{"limit":127,"limit_sigma":252,"share_of_strongest":1,"coloured_fraction":0.017,"effect":"a higher limit: dimmer, only the strongest features coloured"}},"sections":"xy, xz and yz through the origin, the origin's disk left out"}
```

## show_in_viewer {"view":"dpdf","plane":"yz","value":8}

line: Opened ΔPDF y–z section at x = 8 Å
view: ΔPDF y–z section at x = 8 Å
measured on: null

```json
{"opened":"ΔPDF y–z section at x = 8 Å"}
```

## mark_region {"where":"pdf","shape":"ellipsoid","center":[8,4,0],"half_size":[1,1,1],"label":"the strongest + pair","evidence":["dpdf_peaks"]}

line: M1 · the strongest + pair: x–y section at z = 0 Å; x–z section at y = 4 Å; y–z section at x = 8 Å
view: M1 · the strongest + pair
measured on: null

```json
{"marked":"M1","label":"the strongest + pair","where":"pdf","page":"3D-ΔPDF","region":{"shape":"ellipsoid","center":[8,4,0],"half_size":[1,1,1],"unit":"Å"},"drawn_on":[{"view":"ΔPDF x–y section at z = 0 Å"},{"view":"ΔPDF x–z section at y = 4 Å"},{"view":"ΔPDF y–z section at x = 8 Å"}],"zoomed":true,"evidence":["dpdf_peaks (step 1)"]}
```

## mark_region {"where":"pdf","shape":"box","center":[11.6,0,0],"half_size":[1,1,1],"label":"at the edge","evidence":["dpdf_peaks"]}

line: M2 · at the edge: x–y section at z = 0 Å; x–z section at y = 0 Å; y–z section at x = 11.5 Å
view: M2 · at the edge
measured on: null

```json
{"marked":"M2","label":"at the edge","where":"pdf","page":"3D-ΔPDF","region":{"shape":"box","center":[11.43,0,0],"half_size":[0.825,1,1],"unit":"Å"},"clipped":["x 10.6 to 12.6 cut to 10.6 to 12.25 Å"],"drawn_on":[{"view":"ΔPDF x–y section at z = 0 Å"},{"view":"ΔPDF x–z section at y = 0 Å"},{"view":"ΔPDF y–z section at x = 11.5 Å"}],"zoomed":false,"evidence":["dpdf_peaks (step 1)"]}
```

## mark_region {"where":"pdf","shape":"points","points":[[4,0,0],[0,0,8]],"label":"two","evidence":["dpdf_peaks"]}

line: M3 · two: x–y section at z = 0 Å; x–z section at y = 0 Å; y–z section at x = 4 Å
view: M3 · two
measured on: null

```json
{"marked":"M3","label":"two","where":"pdf","page":"3D-ΔPDF","region":{"shape":"points","points":[[4,0,0],[0,0,8]],"unit":"Å"},"drawn_on":[{"view":"ΔPDF x–y section at z = 0 Å","points":1},{"view":"ΔPDF x–z section at y = 0 Å","points":2},{"view":"ΔPDF y–z section at x = 4 Å","points":1}],"zoomed":false,"evidence":["dpdf_peaks (step 1)"]}
```

## Highlights

3 features of 6 extrema above 5σ · strongest + at 8.94 Å, 63.4σ
The listed features at every vector, and the vector opposite (the ΔPDF is centrosymmetric): red + more pairs than the average structure, blue − fewer; the ring grows with |σ|. Drawn on a section within half a voxel of it; the strongest 8 named by length.
The listed features at every vector, and the vector opposite (the mΔPDF is centrosymmetric): red + moments at that separation parallel, blue − antiparallel; the ring grows with |σ|. Drawn on a section within half a voxel of it; the strongest 8 named by length.
{"X":8,"Y":4,"label":"8.94 Å"}
{"X":-8,"Y":-4,"label":"8.94 Å"}
{"X":4,"Y":0,"label":"4 Å"}
{"X":-4,"Y":0,"label":"4 Å"}

## Marks

M1 Ellipsoid at (8, 4, 0) Å, half-widths (1, 1, 1) {"datasetId":"synthetic_a","where":"pdf","region":{"shape":"ellipsoid","center":[8,4,0],"half":[1,1,1]},"label":"the strongest + pair","evidence":["dpdf_peaks"],"created":"…","view":{"page":"dpdf","index":[40,32,24],"frames":{"xy":{"target":{"x0":7,"x1":9,"y0":3,"y1":5},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"xz":{"target":{"x0":7,"x1":9,"y0":-1,"y1":1},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"yz":{"target":{"x0":3,"x1":5,"y0":-1,"y1":1},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50}}},"id":"M1"}
M2 Box at (11.4, 0, 0) Å, half-widths (0.825, 1, 1) {"datasetId":"synthetic_a","where":"pdf","region":{"shape":"box","center":[11.425,0,0],"half":[0.8250000000000002,1,1]},"label":"at the edge","evidence":["dpdf_peaks"],"created":"…","view":{"page":"dpdf","index":[47,24,24],"frames":{"xy":{"target":{"x0":10.600000000000001,"x1":12.25,"y0":-1,"y1":1},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"xz":{"target":{"x0":10.600000000000001,"x1":12.25,"y0":-1,"y1":1},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"yz":{"target":{"x0":-1,"x1":1,"y0":-1,"y1":1},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50}}},"id":"M2"}
M3 2 points: (4, 0, 0) (0, 0, 8) Å {"datasetId":"synthetic_a","where":"pdf","region":{"shape":"points","points":[[4,0,0],[0,0,8]]},"label":"two","evidence":["dpdf_peaks"],"created":"…","view":{"page":"dpdf","index":[32,24,24],"frames":{"xy":{"target":{"x0":4,"x1":4,"y0":0,"y1":0},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"xz":{"target":{"x0":0,"x1":4,"y0":0,"y1":8},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50},"yz":{"target":{"x0":0,"x1":0,"y0":0,"y1":0},"fit":{"cx":0,"cy":0,"half":40},"data":{"x0":-12,"x1":12,"y0":-12,"y1":12},"minHalf":1.5,"maxHalf":50}}},"id":"M3"}

## A mark outside

Error: not marked: the box (x 39 to 41) is outside the volume: the volume spans x -12 to 12 Å, y -12 to 12 Å, z -12 to 12 Å

## Context

```json
{
 "dataset": "synthetic_a",
 "reciprocal_plane": "hk0",
 "cut_value": 0,
 "lattice_A": {
  "a": 4,
  "b": 4,
  "c": 4
 },
 "cell_angles_deg": {
  "alpha": 90,
  "beta": 90,
  "gamma": 90
 },
 "grid": [
  97,
  97,
  97
 ],
 "summary": {
  "hkl_ranges": [
   [
    -3,
    3
   ],
   [
    -3,
    3
   ],
   [
    -3,
    3
   ]
  ],
  "symmetry": "mmm",
  "stages_on_disk": [
   "raw",
   "ringremoved",
   "braggpunched",
   "backfilled",
   "flattened",
   "delta_pdf"
  ]
 },
 "ring_removal": {
  "before_ring_energy": 0.0672,
  "after_ring_energy": 0.0211,
  "ring_energy_ratio": 0.314,
  "over_subtraction_fraction": 0,
  "after_negative_fraction": 0,
  "ring_residuals": [
   {
    "at": 1.43,
    "fwhm": 0.052,
    "residual_fraction": 0.133,
    "noise_fraction": 0.0233,
    "significant": true
   },
   {
    "at": 2.37,
    "fwhm": 0.052,
    "residual_fraction": 0.105,
    "noise_fraction": 0.0398,
    "significant": false
   },
   {
    "at": 3.2,
    "fwhm": 0.16,
    "residual_fraction": 0.111,
    "noise_fraction": 0.0342,
    "significant": true
   },
   {
    "at": 3.93,
    "fwhm": 0.052,
    "residual_fraction": 0.0769,
    "noise_fraction": 0.024,
    "significant": true
   }
  ],
  "worst_ring_dent": null,
  "worst_ring_left": {
   "at": 1.43,
   "fwhm": 0.052,
   "residual_fraction": 0.133,
   "noise_fraction": 0.0233,
   "significant": true
  },
  "suggested_display_vmax": 68.56,
  "n_finite": 6288
 },
 "bragg_punch": {
  "leftover": {
   "suspicious_peaks": [
    {
     "xy": [
      2,
      1
     ],
     "intensity": 452,
     "local_background": 21.3,
     "contrast": 21.2,
     "sigma": 374,
     "fwhm_voxels": [
      1,
      1
     ],
     "broad": false,
     "hkl": [
      2,
      1,
      0
     ],
     "at_node": true
    }
   ],
   "n_suspicious": 1,
   "n_at_nodes": 1,
   "n_off_nodes": 0,
   "n_on_protected": 0,
   "n_broad_off_nodes": 0,
   "n_bragg_tails": 0,
   "n_beside_holes": 0,
   "n_faint": 0,
   "n_skipped_noisy": 0,
   "scan_sigma_threshold": 8
  },
  "peak_profile": {
   "n_peaks": 14,
   "n_at_lattice_nodes": 6,
   "n_search_off_lattice": 8,
   "search_note": "peaks the search punched off the Bragg nodes; grain_check says whether they are a second grain or displaced Bragg peaks",
   "fit_kinds": {
    "covariance": 14
   },
   "resolution_limited_fraction": 0.429,
   "median_measured_width_q": [
    0.157,
    0.141,
    0.188
   ],
   "median_anisotropy": 1.33,
   "width_units": "Å⁻¹"
  }
 },
 "backfill": {
  "n_filled": 183,
  "fill_coverage": 0.0291,
  "median_seam_sigma": 0.197,
  "p95_seam_sigma": 0.757,
  "bright_fill_fraction": 0,
  "checkerboard_fraction": 0.246
 },
 "flatten": {
  "removed_fraction": 0.859,
  "floor_before": [
   17.6,
   19.8,
   21.2
  ],
  "floor_after": [
   1.03,
   1.98,
   1.43
  ],
  "after_floor_max_sigma": 1.79,
  "after_negative_fraction": 0.0124,
  "floor_trend": 0.333,
  "floor_span_fraction": 0.155,
  "floor_judged_q": [
   2.11,
   4.11
  ]
 },
 "delta_pdf": {
  "origin_excluded_radius": 0.6,
  "background_sigma": 0.502,
  "feature_snr": 252,
  "strong_feature_fraction": 0.0634,
  "positive_fraction": 0.763,
  "anisotropy_ratio": 1,
  "anisotropy_angle_deg": 0,
  "radial_trend": [
   8.68,
   0.781,
   0.302
  ],
  "consistency_pearson_r": 0.997,
  "consistency_normalized_rms": 0.0713
 }
}
```

## Report

# NEBULA Pilot report — synthetic_a


> Is it right?

## Quality checks

**Goal: not met: needs attention: Ring removal, Bragg punch; data problems no setting fixes: the counts end at 4.4 Å⁻¹, inside the box.** *Computed from the checks below, not from the model's words.*

| Check | Verdict | Numbers |
| --- | --- | --- |
| Ring removal | needs attention | ring ratio 0.23 · over-sub ≤ 0 · dent ≤ 0 · left ≤ 0.125 (0kl, 3.2 Å⁻¹) |
| Bragg punch | needs attention | 1 missed at nodes · 0 Bragg tails · 0 sharp off-lattice · 0 broad maxima kept · punched 0.03 |
| Second grain | meets its goal | one grain · 0 of 7 orbits beside Bragg nodes · one rotation indexes 0, random 0 |
| Backfill | meets its goal | seam 0.218σ · bright ≤ 0 · no fill bias over 79 holes |
| Background correction | meets its goal | floor ≤ 2.78σ · trend 0.00268 · span 0.207 |
| 3D-ΔPDF | meets its goal | r 0.9971 (even part 1, odd share 0.00421) · RMS 0.07132 · SNR 252 · unmeasured 2.4e-4 · symmetry kept |

## Limitations

- Ring removal: ring ratio 0.23 · over-sub ≤ 0 · dent ≤ 0 · left ≤ 0.125 (0kl, 3.2 Å⁻¹).
- Bragg punch: 1 missed at nodes · 0 Bragg tails · 0 sharp off-lattice · 0 broad maxima kept · punched 0.03.

## The model's summary

*Written by the model; the numbers above are measured.*

The answer.

## Figures

**Raw, H–K plane at L = 0.** Shared asinh colour scale (the raw cut's Auto); grey is masked.

![Raw, H–K plane at L = 0](data:image/png;base64,AAAA)

**Ring-removed, H–K plane at L = 0.** Shared asinh colour scale (the raw cut's Auto); grey is masked.

![Ring-removed, H–K plane at L = 0](data:image/png;base64,AAAA)

**Bragg-punched, H–K plane at L = 0.** Shared asinh colour scale (the raw cut's Auto); grey is masked.

![Bragg-punched, H–K plane at L = 0](data:image/png;base64,AAAA)

**Backfilled, H–K plane at L = 0.** Shared asinh colour scale (the raw cut's Auto); grey is masked.

![Backfilled, H–K plane at L = 0](data:image/png;base64,AAAA)

**Background-corrected, H–K plane at L = 0.** Shared asinh colour scale (the raw cut's Auto); grey is masked.

![Background-corrected, H–K plane at L = 0](data:image/png;base64,AAAA)

**3D-ΔPDF, x–y section at z = 0.** ±127 (the 99.9th percentile of |ΔPDF|, origin left out); ±12 Å, axes at their real angle.

![3D-ΔPDF, x–y section at z = 0](data:image/png;base64,AAAA)

**3D-ΔPDF, x–z section at y = 0.** ±127 (the 99.9th percentile of |ΔPDF|, origin left out); ±12 Å, axes at their real angle.

![3D-ΔPDF, x–z section at y = 0](data:image/png;base64,AAAA)

**3D-ΔPDF, y–z section at x = 0.** ±127 (the 99.9th percentile of |ΔPDF|, origin left out); ±12 Å, axes at their real angle.

![3D-ΔPDF, y–z section at x = 0](data:image/png;base64,AAAA)

## Details and provenance

### The checks in detail

#### Ring removal — needs attention

*Judged by:* No powder ring left above, or dented below, three times its plane's noise. A bump is a powder ring only if it rises in nearly every direction over the sphere (at least 0.15 of its median height in 90 % of directions): the crystal's own scattering at that |Q| rises in some directions only.

| Measure | Value |
| --- | --- |
| Mean ring-energy ratio | 0.23 |
| Largest over-subtraction fraction | 0 |
| Deepest ring dent | 0 |
| Largest ring left | 0.125 (0kl, 3.2 Å⁻¹) |
| Bumps the 3D test judged not rings (kept) | 3 |

#### Bragg punch — needs attention

*Judged by:* No Bragg peak missed at a lattice node or left as a tail beside its hole (3 % or more of its height), and no sharp peak left off the lattice outside the protected planes. Broad maxima are diffuse scattering, and stay.

| Measure | Value |
| --- | --- |
| Missed lattice peaks (at nodes) | 1 |
| Bragg tails beside the holes (3 % or more of the peak) | 0 |
| Maxima beside the holes (faint rims included) | 0 |
| Sharp off-lattice leftovers (outside the protected planes) | 0 |
| Sharp leftovers on protected planes (kept by design) | 0 |
| Broad maxima kept (diffuse, by width) | 0 |
| Missed at nodes or tails on the backfilled planes | 1 |
| Mean punched fraction | 0.03 |
| Fitted Bragg peaks | 14 |

#### Second grain — meets its goal

*Judged by:* One grain, its UB right: no rotation of the Bragg lattice indexes the off-lattice peaks better than random directions do, and fewer than half of the strongest sit beside Bragg nodes, where a UB that is off puts the crystal's own peaks.

| Measure | Value |
| --- | --- |
| Off-lattice peaks the punch's search found | 8 |
| Their symmetry orbits | 7 |
| Strongest orbits tested | 7 |
| Beside a Bragg node (within ¼ of the node spacing) | 0 |
| Indexed by one rotation of the Bragg lattice | 0 |
| The same search at random directions | 0 |
| Farther from any node (strongest, \|Q\| in Å⁻¹) | 2.484, 2.484, 4.005, 4.005, 3.332 |
| Verdict | no second grain of this phase: a rotated copy of the Bragg lattice indexes only 0 of the 7 strongest off-lattice orbits (random directions: 0). 7 lie farther from any node; their origin is open (another phase, multiple scattering, or an artefact) |

#### Backfill — meets its goal

*Judged by:* The fills meet their surroundings: a median seam of 1σ or less, and the fills not biased one way.

| Measure | Value |
| --- | --- |
| Mean median seam | 0.218 σ |
| Largest bright-fill fraction | 0 |
| Systematic fill bias, every hole in 3-D | no, over 79 holes judged |

#### Background correction — meets its goal

*Judged by:* No pedestal: the volume's floor trend and span both 0.8 or more over the outer half of the |Q| shells the counts reach. The largest floor in σ is reported, not judged: σ is the cut's own spread, and the floors follow the diffuse level.

| Measure | Value |
| --- | --- |
| Largest leftover floor (reported, not judged) | 2.78 σ |
| Floor trend with \|Q\| (the whole volume) | 0.00268 |
| Floor span (share of the diffuse, the whole volume) | 0.207 |
| \|Q\| judged (Å⁻¹) | – |

#### 3D-ΔPDF — meets its goal

*Judged by:* The back-FFT reproduces what the transform keeps, the data's even part under Q → −Q, to an r of 0.999 or more (a check recorded without that comparison: r against the data, judged only on data the file declares symmetrised, where the two are the same); at most 1e-3 of the window's weight on unmeasured space; and the declared symmetry kept.

| Measure | Value |
| --- | --- |
| Back-FFT Pearson r | 0.9971 |
| Back-FFT r against the data's even part (what the transform keeps) | 1 |
| Odd share of the data (no real transform keeps it) | 0.00421 |
| Back-FFT normalised RMS | 0.07132 |
| Mean feature SNR | 252 |
| Window weight on unmeasured space | 2.4e-4 |
| Window shape | ellipsoid |
| Coverage | fitted to the coverage: the ΔPDF's ellipsoid window puts 2.4e-4 of its weight on unmeasured reciprocal space, which the backend keeps within 1e-3 when it fits the window to the coverage: its own target, not a check; the raw counts end at 4.4 Å⁻¹, inside the box (its nearest face at 4.712 Å⁻¹), and no \|Q\| band is set, so only the window's taper keeps the transform on the counts: the band they allow is 0.25–4.4 Å⁻¹ (suggested_band), the user's to set |
| Raw counts in \|Q\| | 0.25 … 4.4 Å⁻¹ (box face 4.712 Å⁻¹) |
| \|Q\| band | no \|Q\| band is set: the transform takes every voxel, empty ones included, up to the window's reach; the counts end at 4.4 Å⁻¹, inside the box (face 4.712 Å⁻¹): the band they allow is 0.25–4.4 Å⁻¹ |
| Symmetry | kept: every operation tested holds to 0.001 or better |

### Dataset

|  |  |
| --- | --- |
| Dataset | synthetic_a |
| Raw file | synthetic_a.nxs |
| Temperature | – |
| Reciprocal grid | 97 × 97 × 97 |
| Ranges | H -3 … 3, K -3 … 3, L -3 … 3 r.l.u. |
| Unit cell | a = 4 Å, b = 4 Å, c = 4 Å; α, β, γ = 90°, 90°, 90° |
| 3D-ΔPDF grid | 49 × 49 × 49; x -12 … 12, y -12 … 12, z -12 … 12 Å |
| Stage outputs | raw, ringremoved, braggpunched, backfilled, flattened, delta_pdf |

### Settings used

#### Ring removal

| Setting | Value |
| --- | --- |
| ringModel | pooled |
| ringPooledSectors | 72 |
| ringPooledWindow | 5 |

#### Bragg punch

| Setting | Value |
| --- | --- |
| punchMinSig | 5 |
| punchMode | both |
| punchHGuard | 0.12 |
| punchSearchFloor | 27 |
| punchFootprint | own |
| punchProfileNSigma | 0.5 |
| punchSearchMaxWidth | 0 |
| punchMargin | 0.02 |

#### Backfill

| Setting | Value |
| --- | --- |
| backfillMethod | laplace |

#### Background correction

| Setting | Value |
| --- | --- |
| flattenQ2 | false |
| flattenFitQMax | 10 |
| flattenEstimator | model |

#### 3D-ΔPDF

| Setting | Value |
| --- | --- |
| pdfApod | gaussian |
| pdfWindowShape | auto |
| pdfWindowSupport | true |

#### Sample facts (set by the user)

| Setting | Value |
| --- | --- |
| modulation | default |
| punchSupercellH | 1 |
| punchSupercellK | 1 |
| punchSupercellL | 1 |
| \|Q\| band | full (none set) |
| flattenIon | none |

### Notes

- Sample facts (the punch cell, the modulation, the magnetic ion and the |Q| band) are the user's: the agent changes them only when asked, and the tuning never does.
- The tables and figures are measured by nebula3d's deterministic metrics; the summary is written by the model and may be wrong where it departs from them.

---

*Generated by NEBULA3D's NEBULA Pilot. Tables and figures come from nebula3d's deterministic metrics.*


## The figures' half-widths

3, 3, 3, 3, 3, 12, 12, 12

