- **Tidy-up: one run policy, and one thread setting, `NEBULA3D_THREADS`.**
  How a run trades memory, sampling, precision, file size and cores was
  decided at about twenty places: the `NEBULA3D_LOW_MEMORY` switch, read
  process-wide at fifteen; platform checks for the working files'
  compression and the ring stage's processes; three worker rules under two
  settings; and the browser's precision and "no figure" patched by hand at
  each bridge entry. One `RunPolicy` (`nebula3d.run_policy`) holds it now,
  made by two adapters: `RunPolicy.from_environment()` natively, the one
  place the environment is read, and `RunPolicy.browser()`, which the
  browser bridge hands to every call. `run_pipeline(policy=)` holds one for
  the whole run, and the stages read it, naming which part: lean memory
  (the same values with less memory) or the ring test's thinner sample (the
  one choice that reads other voxels). A thread or worker process a routine
  starts runs under the run's policy. A test runs the browser's policy
  natively by passing it, with no process-wide switch.
  - `NEBULA3D_THREADS` sets the threads of the routines it covers (the ring
    test's slab and sort threads, the ring survey's profile threads;
    default `min(8, cores)`) and caps the ring stage's worker processes;
    `NEBULA3D_THREADS=1` runs these serially. The 3D FFTs and BLAS are not
    covered: they use every core. Unset, every routine runs on the count it
    ran on before. Environment only: the console has no control. A value
    that is not a whole number of at least 1 stops the run with a message.
  - `NEBULA3D_RING_THREADS` and `NEBULA3D_RING_WORKERS` are read as
    `NEBULA3D_THREADS` when it is unset, with their old values:
    `NEBULA3D_RING_WORKERS` at 0 or below is the serial run, as 1, and a
    value of either that is no count is ignored, as `NEBULA3D_RING_THREADS`
    ignored one, now with a warning saying what is used instead (a
    `NEBULA3D_RING_WORKERS` that is no integer used to stop a per-plane ring
    run). **Changed meanings:** each old name now means `NEBULA3D_THREADS`
    for every routine it covers, where it set one routine before, so it can
    raise a routine above its old count (`NEBULA3D_RING_THREADS=16` gives the
    ring survey up to 16 threads where it had 8) and it caps an explicit
    `remove_rings(max_workers=)`. `NEBULA3D_RING_WORKERS` was an explicit
    count of ring worker processes, which started a spawn pool on macOS and
    Windows and went past the 8 GB budget; it now only caps the count the
    ring stage chooses. The outputs are the same at any count;
    `remove_rings(max_workers=)` still asks for an explicit count.
  - The two memory tests that hold the browser's memory bound
    (`test_open_region_test_keeps_the_browser_memory_bound`,
    `test_the_comparison_holds_no_volume_sized_temporary_beyond_its_masks`)
    measure it under the browser's policy, as the browser runs; their bounds
    and assertions are as before.
  - Nothing computed, written, recorded or logged changes: the same-bits gate
    is identical after each step, in every mode.
