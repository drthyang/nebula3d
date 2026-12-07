- **Docs: the user manual is brought up to 0.5.0 and rebuilt**
  (`docs/nebula3d_manual.pdf`, `docs/nebula3d_manual.docx`, from
  `docs/build_manual.py` and `docs/build_manual.js`). It was last built for
  0.4.0 and described four stages.
  - New: the symmetry average (stage 0) and the Laue-class comparison; the
    pooled ring model; the punch's frames and footprints, with radii along
    a\*, b\*, c\* as the punch's reach on any cell; the background correction
    (the flatten); the ΔPDF's |Q| band, whose mean is taken inside the band,
    and its taper to the measured coverage; the consistency check; a chapter
    on the browser console (Configure, Reciprocal cleanup with the HKL grid,
    3D-ΔPDF, Q–R Band Transform, Figure production) and one on NEBULA Pilot
    (tools, `ring_survey` and `bragg_sense` before a run, Apply cards,
    highlights, auto mode, the context meter, what it will not do).
  - Corrected against the code: the stage list, the default backfill
    (Laplace), the scripts' defaults and variables, the install and test
    commands, the repository URL, the DC step of the transform, the worked
    ΔPDF example (it called attributes `slice_hk0()` does not return), and
    the docx's sections on TV inpainting, which the package no longer has.
  - The PDF script: the contents' page numbers are found by building (the
    estimate was a page off), table headers and code indentation show, and
    Δ, superscripts and ⚠ are set in DejaVu Sans, which matplotlib ships
    (the core fonts printed them as blanks or boxes).
  - Screenshots are the ones in `docs/media/`, of the synthetic demo volume.
