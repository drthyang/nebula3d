- **Q–R page: the |Q| min and max contours are the analysis's own.** The page
  opened at the full |Q| range whatever band the run's ΔPDF was made with, so
  its contours were not at the analysis's |Q| min and max, and the r and RMS in
  its header covered voxels the analysis left out. It now reads the run's record first
  (`GET /api/consistency/{id}/settings`, a record read; in the browser
  `consistency_settings_json`) and opens at the band it records, with one
  round trip, not the full range's and then the band's. A run without a band opens at the full
  range as before, with the outer contour and the readout at the data's |Q|
  max instead of that value rounded up. A re-run with another band moves the
  page to it; *Full* and *Apply* work as before. Save ΔPDF still writes what
  the page shows, so on opening that is now the run's band.
