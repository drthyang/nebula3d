- **Fix: decimal temperatures in file names keep their full label.** A file
  named `sample_0.3K.nxs` was labelled `3K`; it is now labelled `0.3K`,
  including when loading it creates a renamed link. Decimal temperatures
  also sort in numerical order in the comparison view. Names with
  whole-number temperatures are labelled as before, unless a digit and a dot
  stand right before the number: `run2.300K` was `300K` and now reads
  `2.300K`.
