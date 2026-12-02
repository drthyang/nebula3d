- **Tests: the version's copies are held to its source.**
  `tests/test_version_in_step.py` fails unless `web/package.json` and the
  project's two fields in `web/package-lock.json` are the version in
  `src/nebula3d/_version.py`, `0.5.0.dev0` and `0.5.0-dev.0` counting as the
  same. `CITATION.cff`, the README and the manual name the last release and are
  not held to it.
