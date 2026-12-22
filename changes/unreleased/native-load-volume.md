- **The native console has the website's *Load volume…* and *Use demo*
  buttons.** Until now it listed only the `.nxs` files in a data folder's
  `raw/`, and a folder with its volumes anywhere else gave *0 datasets* and no
  reason.
  - **Load volume…** opens the computer's own file window. A `.nxs`, `.h5` or
    `.hdf5` file picked there becomes the selected dataset, ready for the preview
    and a run. The file is not copied, changed or moved: the data folder gets a
    link to it in `raw/`, and its outputs in `processed/`. The page shows both
    places. Two files with the same name keep separate outputs: the second is
    listed with a number after its name (`volume_2`), and keeps the temperature
    its own name gives.
  - **Use demo** writes the simulated volume to the data folder
    (`raw/synthetic_rocksalt.nxs`, about 45 MB), and says so. When `raw/` holds
    another file of that name (a volume loaded or copied there), it is not taken
    for the demo: the page says so. Nor is it written when the data folder has
    outputs it would be listed with: the page names them.
  - A data folder with volumes directly in it and none in `raw/` now says that,
    beside *0 datasets*.
  - Where no file window can open (a server without a desktop, one started over
    SSH, or a page open on another computer), the page says why. *Use demo* is
    refused to a page open on another computer too. The folder field works as
    before, and existing data folders, sessions and outputs are unchanged.
