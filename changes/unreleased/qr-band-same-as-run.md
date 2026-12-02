- **Fix: at one |Q| band the Q–R page and the pipeline make the same ΔPDF.**
  The page masked the voxels outside the band before the transform. With *Taper
  to the measured coverage* on (the default) they then left the support: the
  mean was taken over the band only and the window was fitted to the band,
  which the run does neither of, so *Save ΔPDF* and *Use in pipeline* gave two
  maps for one band. The page now calls the pipeline's own transform with the
  band, natively and in the browser. Its ΔPDF, r and RMS at the run's band are
  the run's (to rounding where the run's FFT was the GPU's; a run's H, K, L
  crop is still not applied on the page). This also lets the page show a band
  that starts past the nearest box face, which it refused with "No measured
  region around Q = 0", and, with a smooth background subtracted, blurs it
  before the band is cut, as the run does. Save ΔPDF records the band's |Q|
  max, not the box corner's. No pipeline result changes. The page's ΔPDF
  changes wherever a band is applied and its mean or window differed; without a
  band it is bit-identical.
