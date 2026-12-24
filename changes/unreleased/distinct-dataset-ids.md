- **Fix: two raw files whose names differ only in spaces or punctuation are
  now two datasets.** With `demo 10K.nxs` and `demo_10K.nxs` in `raw/`, both
  had the id `demo-10K`, so choosing the second opened and ran the first.
  Each file whose name clashes now has an id of its own, with a short fixed
  tag made from its name. Every other dataset keeps the id it had, labels stay
  the same, and no file is renamed or changed.
  - While two files clash, a link, session or tuning run saved under the id they
    shared no longer reopens the dataset. A saved tuning run is listed only
    with the raw file it was made from.
  - Settings remembered under the shared id are not taken over by the new
    ids. The form may still carry its current settings to another dataset of
    the same sample, as before.
  - A file whose name has no letter or digit the id can hold, such as
    `!!!.nxs`, now has an id too, and can be opened.
  - Restarting the in-browser engine keeps these ids. The exception is a file
    that clashes with a regridded one: the restart loses the regridded file,
    and the other must be loaded again.
  - Set-aside works with these ids, and an old tuning run cannot run on a
    different raw file.
