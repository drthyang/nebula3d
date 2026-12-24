- **Fix: the native console lists a ΔPDF with its own dataset only.** A ΔPDF
  under an old short name (`foo_delta_pdf.h5`, as the early example scripts
  wrote it) was listed with every dataset whose name begins with `foo` and
  has no ΔPDF of its own: with `foo.nxs` and `foo_2.nxs` in `raw/`, the 3D-ΔPDF
  page of `foo_2` showed, and analysed, the ΔPDF of `foo`. Such a file now
  belongs to the dataset of exactly that name, or else to the only dataset
  whose name it begins. A short name that begins several datasets' names and
  is none of them exactly is listed with none: rename it to the dataset's
  name to show it. A ΔPDF under the pipeline's full name is read as before,
  and no file is changed.
  - **Use demo** is no longer refused when a short-named ΔPDF that begins the
    demo's name has another dataset's exact name. When the short name only
    begins other datasets' names, the demo is still refused, as before.
