- **Tests: a same-bits gate.** A change that must not move the numerics is
  now held to it: the pipeline and the preflight records (UB check, Laue
  comparison, ring survey, Bragg sensing, shell floors) are run on the demo by
  the code before and after the change, in one environment, and the two
  output folders compared bit for bit: every dataset's raw bytes, every HDF5
  attribute, every JSON side file. Only the fields that hold a clock are left
  out, each named in one list. CI runs it on every pull request and every
  push to `main`; locally it is `make same-bits BASE=<commit>`, and
  `python -m nebula3d.validation same-bits A B` compares two folders.
  `scripts/hash_stage_outputs.py`, which nothing ran, is removed. No result
  changes.
