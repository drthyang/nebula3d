- **Fix: decimal temperatures in file names keep their full label.** A file
  named `sample_0.3K.nxs` was labelled `3K`; it is now labelled `0.3K`,
  including when loading it creates a renamed link. Names with
  whole-number temperatures are labelled as before, unless a digit and a dot
  stand right before the number: `run2.300K` was `300K` and now reads
  `2.300K`. A decimal before another unit that starts with k is still taken
  for the temperature, as before: `sample_0.5kOe_300K` was `5K` and now reads
  `0.5K`.
