- **Faster ring removal: its planes on threads, the same bits.** The ring
  stage's two passes over the stack (each plane's profiles and sampling
  mask, then each plane's pooled ring subtracted) run their planes on
  threads natively, up to `NEBULA3D_THREADS` (default `min(8, cores)`). A
  plane reads the volume and writes nothing; the stage writes each plane's
  outputs and adds the two sums that cross planes (Σ|I| and the removed
  intensity, for the removed fraction) in plane order, so every output,
  record and progress line is the serial run's, to the last bit, at any
  thread count. `NEBULA3D_THREADS=1` and low-memory mode (the browser's
  path) run the serial loop, as before. A run stopped during the stage
  stops its planes at once. The same-bits gate holds the pipeline at 1, 2,
  4, 8 and 12 threads against the default.
  - On the demo (161³), with the app's defaults, on 8 threads: the ring
    stage takes 2.5 s instead of 3.9 s, and a full run 4.4 s instead of
    5.7 s (medians of 3, taken while other work ran on the machine). Peak
    resident memory of the run: 992 MiB instead of 947 MiB (the planes in
    flight, at most twice the thread count). Low-memory mode: the same time
    (7.3 s) and the same memory within run-to-run scatter.
  - `run_policy.units_in_order` is the pattern for the routines that go on
    threads next (`docs/development.md`, "How a run uses memory and cores").
