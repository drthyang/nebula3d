# Development

Installing from source, the checks to run before pushing, the package layout,
and what CI runs. The console's own development workflow (dev servers, the
in-browser build) is in [web.md](web.md#development).

## Install

Requires Python 3.10 or newer.

```bash
git clone https://github.com/drthyang/nebula3d
cd nebula3d
pip install -e ".[dev]"
```

For local scripts run from the repository root, set:

```bash
export PYTHONPATH=src
export MPLCONFIGDIR=/tmp/mpl
```

`MPLCONFIGDIR` keeps Matplotlib cache files out of the repository.

## Checks before pushing

Before pushing, run the same checks as CI (tests, lint, type check):

```bash
bash scripts/check.sh
```

It runs `pytest`, `ruff check src/ tests/`, and `mypy src/nebula3d`. Set
`PY=/path/to/python` to choose the interpreter. Unlike CI, it does not set
`NEBULA_HOLDOUT_TESTS`, so the held-out test split stays out (see
[Tests and CI](#tests-and-ci)). To run it automatically on every
push, install it as a git hook in your clone:

```bash
ln -s ../../scripts/check.sh .git/hooks/pre-push
```

## Package layout

```text
src/nebula3d/
├── core.py              HKLVolume: 3D array, HKL axes, mask, sigma, UB matrix
├── pipeline.py          the stage driver: rings → punch → backfill → flatten → 3D-ΔPDF → check
├── stages.py            the stage table: each stage's order, switch, files and record
├── run_policy.py        how a run trades memory, sampling, file size and cores
├── io/                  Mantid NeXus (read/write), legacy HDF5, ΔPDF files, ASCII HKL
├── preprocessing/       powder-ring models and their 3D confirmation, background, sampling
├── analysis/            Bragg punch/fill, 3D-ΔPDF, |Q| coverage, UB refinement
├── demo.py              the synthetic demo volume (simulated, with known physics)
├── faults.py            known faults to inject, for the held-out evals
├── symmetry.py          declared symmetry ops: index maps and orbit means
├── inpainting/          symmetry, TV, RBF, and biharmonic fallbacks
├── server/              FastAPI backend for the console (native mode)
├── webbridge.py         the same API for the in-browser (Pyodide) build
└── visualization/       slices, profiles, overview plots, interactive viewers

web/                     the React console; NEBULA Pilot lives in web/src/llm
```

The project's own words (footprint, node ellipsoid, reach, cap, margin, H guard,
hole) are defined in [`GLOSSARY.md`](../GLOSSARY.md). The Bragg punch's geometry,
the hole a peak gets and the voxels it holds, is one module,
`analysis/footprint.py`: the punch, its tail sweep and its record all read a
hole through it, and the detection only measures.

## How a run uses memory and cores

One `RunPolicy` (`nebula3d.run_policy`) says how a run trades memory,
sampling, precision, file size and cores. `run_pipeline(..., policy=)` holds
one for the whole run; the stages and helpers read the one in effect,
`current_policy()`, and never the environment. Two adapters make one:

- `RunPolicy.from_environment()`, natively (the command line, the server,
  scripts), is the one place these settings are read:

  | variable | default | what it does |
  |---|---|---|
  | `NEBULA3D_THREADS` | `min(8, cores)` | the threads of the routines it covers (below), the UB check's worker processes, and a cap on the ring stage's worker processes; `1` runs those routines serially; a value that is not a whole number of at least 1 stops the run |
  | `NEBULA3D_RING_THREADS`, `NEBULA3D_RING_WORKERS` | unset | old names of `NEBULA3D_THREADS`, read when it is unset (the smaller one when both are), with their old values: `NEBULA3D_RING_WORKERS` at 0 or below is the serial run, as 1; a value of either that is no count is ignored, with a warning saying what is used instead |
  | `NEBULA3D_LOW_MEMORY` | `0` | `1`: lean memory and the thinner sample, the browser's path |

  The routines it covers: the ring test's slab threads and its sort's
  threads (`ring_isotropy`), the ring survey's profile threads
  (`ring_survey`), the ring stage's planes in both of its passes
  (`pooled_rings`), the symmetry sharing's blocks of H planes
  (`symmetry`: `orbit_any`, and `orbit_mean` for a group that maps L to
  ±L alone), the backfill's Laplace batches (`bragg_fill`), the symmetry
  average's slabs of H planes (`symmetry.symmetry_average`: the pipeline's
  stage, and the regrid that symmetrises, `analysis/ub_regrid`), the Laue
  comparison's slabs (`laue_compare`: the class sums and the |Q|-shell
  passes, within a memory budget, below), the UB check's worker processes
  (`ub_refine.node_workers`, below), the Bragg punch's node test and its
  record's peak cores (`bragg_batch`: units of boxes, below), and the ring
  stage's worker processes (`pipeline`; the per-plane ring models). It
  does not cover the 3D FFTs (`scipy.fft` with `workers=-1`) or BLAS: they
  use every core whatever it says, so `NEBULA3D_THREADS=1` is not a
  single-core run.

  Unset, `NEBULA3D_THREADS` leaves each routine at its own count: the ring
  test's slab threads, the ring survey's profile threads, the ring stage's
  planes, the symmetry sharing's blocks, the backfill's batches, the
  symmetry average's slabs, the punch's units of boxes and the Laue
  comparison's slabs up to 8
  and the cores, the UB check's worker processes up to 4, the ring
  stage's worker processes by their own rule
  (Linux, large volumes, within 8 GB). A routine with fewer units uses
  fewer, and the Laue comparison's slabs no more than its memory budget
  holds.

  **The old names now mean `NEBULA3D_THREADS`, for every routine it
  covers.** Before it, `NEBULA3D_RING_THREADS` set only the ring test's slab
  threads and `NEBULA3D_RING_WORKERS` only the ring stage's processes. Now
  either sets them all, so it can raise a routine above its old count
  (`NEBULA3D_RING_THREADS=16` gives the survey up to 16 threads where it
  had 8; `NEBULA3D_RING_WORKERS=12` gives the slabs and the survey up to
  12) and lowers them all (`NEBULA3D_RING_WORKERS=0` or `1` runs every
  covered routine serially). It also caps an explicit
  `remove_rings(max_workers=)`. And `NEBULA3D_RING_WORKERS` was an explicit
  process count that started a spawn pool on macOS and went past the 8 GB
  budget; it now only caps the count the ring stage chooses
  (`remove_rings(max_workers=)` still asks for an explicit count). The
  outputs are the same at any count. There is no control for these in the
  console.
- `RunPolicy.browser()`, the browser build's, which `nebula3d.webbridge`
  hands to every call: lean memory, the thinner sample, float32, no figure,
  one thread, no processes, and the working files stored with LZF + shuffle
  where they live in memory (the file it hands out stays gzip). A test runs it natively by passing it
  (`with use_policy(RunPolicy.browser()): ...`), with no process-wide switch.

Two of its parts are easy to confuse. **Lean memory** gives the same values
with less memory: a cache dropped and recomputed, an output written over its
input, the sort whose scratch is smaller, smaller slabs, one thread. **The
thinner sample** is the one choice that reads other voxels: the ring test's
slabs of one plane and its cap of an eighth of the voxels, so a ring near
the test's threshold can be judged otherwise (docs/web.md, "Native and
browser parity"). New code that trades memory for speed does it only without
lean memory, and gives the same bits either way.

A thread or a worker process does not inherit the policy in effect: hand a
unit of work to a thread as `with_policy(unit)`, and send the policy to a
worker process with its work (the ring stage's workers get it in their init
arguments; the server's job process gets the server's; a `worker_pool`
worker runs a numpy-only kernel that reads no policy, below). Read the policy in
the routine, not at import, so a policy handed to a call is the one used.

A routine whose units go on threads keeps its serial loop and runs it
through `units_in_order(unit, items, threads)` (`run_policy`), with
`threads` from `current_policy().threads_for(len(items))`, as the ring
stage's planes do:

```python
with units_in_order(plane, range(n_planes), threads) as done:
    for i, (part, out) in done:   # in the items' order, on this thread
        total += part             # sums, counts, progress: in that order
        rows[i] = out             # each unit's outputs written here
```

The rules that keep the outputs the serial run's, bit for bit, at any
thread count:

- A unit runs the serial loop's code for its item on its own inputs and
  writes nothing: no array, dict, list, cache, module global, context
  variable or helper object that another unit or the loop reads (a helper
  that remembers its last call, such as `laue_compare._Gather`, is made per
  unit; the ring test's `DirectionCells` is filled by the slab threads of one
  call at a time and not by any unit). It returns its outputs and its share
  of what crosses units.
- The loop writes the outputs and combines what crosses units (a float sum
  is added in the items' order, never per thread), and reports progress,
  with the serial loop's text in its order.
- The loop may write a unit's outputs into an array later units still read
  only where it is proved that no unit reads a voxel another unit's outputs
  go to; else every output waits for the last unit (as `orbit_mean`'s means
  do: an orbit spans its blocks). The backfill's loop writes unknowns, and a
  batch reads measured voxels and its own unknowns. The symmetry average's
  loop writes a slab's orbits while later slabs are read: a slab reads and
  writes its own orbits' members alone, and no two slabs share a voxel when
  the grid's index maps are a group. That is checked exactly, in whole
  numbers, before any slab runs (`symmetry.index_maps_are_a_group`), and
  where it fails the slabs run in turn, on one thread, whatever the
  setting. It can fail: `GridSymmetry.for_volume` rounds each index map on
  its own within its tolerance, so on a grid whose steps differ by a few
  parts in 10,000 along axes an operation mixes, with a thousand points or
  more along them, a rounded translation is a voxel off its products';
  two slabs then reach one voxel, and the serial loop's result depends on
  the slabs' order. Equal steps give a group at any size. The check runs
  at every thread count, and where it fails the stage warns, once a run, in
  a ⚠ line of the log and in its record (`grid_warning`), and a run that
  reuses the average says it again from the output's axes, naming the
  operations (`symmetry.index_maps_not_a_group`; THY-132, the owner's
  "warn and fall back": such a grid is still accepted, and averaged as
  before, to the bit). Without such a proof, checked where the routine
  runs, writing while units run is unsafe.
- The items are read, as a list, before any unit runs: they must not depend
  on what the loop writes (the ring stage's pass 2 lists the planes pass 1
  fitted, after pass 1 has ended).
- One thread is the serial loop itself, with no pool: lean memory (the
  browser) and `NEBULA3D_THREADS=1` get it. On threads, each unit runs in a
  copy of the loop's context taken as the unit is submitted (numpy's
  `errstate` and every other context variable, as the serial loop would see
  them), under the policy in effect where the units are made. Whatever a
  context variable holds is reachable from every unit, so no unit may write
  it.
- Nested threaded routines run serially inside a unit: on a pool's thread
  `threads_for` gives one thread (a unit that calls `orbit_any` runs its
  blocks in turn), so the threads do not multiply. The serial loop is
  unchanged. Only the pools of `units_in_order` mark their units
  (`run_policy._IN_UNIT`): the ring test's and the ring survey's own pools
  (`ring_isotropy`, `ring_survey`) do not. No unit asks for threads today.
- Leaving the loop (an exception, a progress callback that stops the run)
  cancels the units not started and waits for the running ones, at most
  `threads`.
- Memory: at `T` threads, up to `T` units run at once, each with its own
  temporaries (the serial loop holds one unit's at a time), and up to
  `2 × T` results wait for the loop. So the routine holds up to about
  `T × a unit's peak working memory + 2 × T × a unit's outputs` where the
  serial loop holds one unit's working memory. Each routine's pull request
  states its numbers. The ring stage's planes: a pass-2 unit holds about
  43 float64 planes of temporaries (pass 1: 11 to 14) and returns one
  plane. On the demo at 321³ (0.79 MiB a plane), the stage alone peaks at
  1799 MiB on 8 threads where it peaks at 1715 MiB with its planes in turn
  and the same slab threads (+84 MiB), and at 2041 MiB on 12 threads
  against 2019 MiB (+21 MiB: there the ring test's slab threads set the
  stage's peak). No cap: the counts stay `NEBULA3D_THREADS`'s. The
  symmetry sharing's blocks: an `orbit_mean` unit (8 H planes) holds about
  51 float64 planes of temporaries and returns at most 8 planes, its
  means, which the serial loop keeps until the last block too; an
  `orbit_any` unit (16 H planes) holds about 8 on the row path and about
  60 on the general path (groups whose operations mix L with H and K) and
  returns 16 bool planes (2 float64 planes). On one thread `orbit_any`
  makes each block in its output, with no copy, and `orbit_mean` in lean
  memory frees a block's maps before the next block is made. On the demo
  at 321³, the two alone on mmm peak at 1827 MiB on 8 threads and
  1969 MiB on 12, where they peak at 1540 MiB with their blocks in turn
  (+287 and +429 MiB: about (T − 1) × 51 planes); on one thread at
  1532 MiB and in low-memory mode at 1316 MiB (1336 MiB before). The
  backfill's batches: a unit (a batch of whole blocks, up to 2,000,000
  unknowns) holds about 189 B an unknown of working memory (about
  0.38 GB for a full batch; 214 B before its solve let go of the
  neighbour search's lists, which also lowers the serial loop) and, on
  threads, a neighbour map of its own while it finds its neighbours: 4 B a
  voxel over the span of flat indices they lie in (from its first unknown
  less one H plane to its last plus one), made and freed inside its solve
  (`_span_map`). Blocks are labelled in scan order, so a batch's span is
  about its share of the volume, and the batches' spans together a little
  more than the volume (they overlap where a block reaches past the next
  batch's first one). On one thread the batches take turns with one
  map of the volume, as before. A unit returns 25 B an unknown (its
  unknowns, their fill and σ, whether each was solved). There are as many
  units as batches: the demo's fill (161³, 53,420 unknowns) is one batch,
  so it runs as before, on one thread with no pool; a volume past
  2,000,000 unknowns has several, and holds up to `min(T, batches)` of
  those units where the serial loop holds one. The symmetry average's
  slabs: a unit is a slab of about 1,048,576 voxels, or a quarter of that
  for a group that mixes L with H and K. Where every operation maps L to
  ±L alone, a unit holds about 190 B of working memory for each orbit it
  represents, and about 3 B a slab voxel when it represents none. The
  representatives are the members with the smallest index, so they lie in
  the low-H slabs: under mmm a quarter of such a slab's voxels, about
  48 MiB of working memory (49 B a slab voxel) and 11 MiB returned, and
  none in the high-H half, whose slabs do next to nothing. On the general
  path (m-3m, a group that mixes L with H and K) every slab costs the
  same, with or without representatives: about 52 B a slab voxel (about
  13 MiB a slab), set by the test for representatives, which holds three
  index arrays over the slab for each operation; so there every one of
  the `T` running units holds that much. A unit returns 46 B for each
  orbit it represents (38 B in float32): its representatives, their means
  and σ. The loop's write pass runs beside the units and holds less than
  one unit. On the demo at 321³ (33 slabs, 17 with representatives), the
  average alone on mmm peaks at 1393 MiB on 8 threads and 1470 MiB on 12,
  where it peaks at 953 MiB with its slabs in turn (+440 and +517 MiB);
  on one thread at about 1010 MiB (990 before; three runs of either
  spread over 90 MiB) and in low-memory mode at 941 MiB (954 before). The
  demo at 161³ has 5 slabs, 3 with representatives. The average has two
  callers, and both now run its slabs on threads natively: the pipeline's
  symmetry-average stage and the regrid onto a refined UB when it
  symmetrises its new file (`analysis/ub_regrid._symmetrise`).
  The Laue comparison's slabs: a slab of the class sums holds about 138 + 102 × masks bytes of
  working memory a voxel of the slab where every voxel is its orbit's
  representative (`orbit_terms`: thirteen arrays a mask; 342 B with the
  two masks of a fully covered volume, 546 B with four), which the slab
  size makes about 0.2 GiB at any volume size (the passes take smaller
  slabs for more masks), and a slab of the |Q|-shell passes about 106 B a
  voxel (0.1 GiB). A slab returns a few numbers and two arrays of the
  bootstrap's blocks a mask (at most 16,384 blocks), so the results that
  wait are small. **These threads are capped by memory**, the one routine
  where they are: the slabs of a pass that run at once hold at most
  `laue_compare.SLAB_MEMORY` (7/8 GiB) together, so the class sums run on
  up to 4 threads and the shell passes on up to 8 or 9, whatever
  `NEBULA3D_THREADS` allows above that.
  On the demo at 161³ the comparison alone peaks at 1242 MiB resident on
  8 threads where it peaked at 756 MiB with its slabs in turn (710 MiB on
  one thread now): a small volume pays the whole budget. One thread and
  lean memory run the serial loop, each slab through the masks' one
  `_Gather` as before.
  The Bragg punch's node test and its record's peak cores
  (`analysis/bragg_batch.py`): a unit is a stack of boxes of one size
  about nodes or peaks, at most 2¹⁷ voxels (2¹⁶ in lean memory; one box
  alone where a box is larger; a box's half-widths are clipped to n − 1 along
  an axis of n, so it is at most 2·n − 1 voxels along it and under twice the
  window it stands for), and holds about 54 B a box voxel of working
  memory (about 7 MiB for a full unit); it returns a few numbers a node. At
  `T` threads up to `T` units run at once. They never make a volume-sized
  array: on the demo at 161³, in lean memory, the node test's traced peak
  is 3.8 MiB, where the node-at-a-time function's is 4.2 MiB (its
  volume-sized map of measured voxels). Units of 2¹⁹ voxels were tried
  first: at 8 threads they took a measured volume's job peak close to the
  native memory ceiling, so the unit was cut to 2¹⁷. A regridded volume
  is not stacked: its punch takes each sum's variance from the regrid's
  own weights (`BraggRemover.regrid_noise`, [regrid](regrid.md)), which
  the stacked sums know nothing of, so `bragg_batch.covers` sends its
  whole node test one node at a time.
- The gate: `tests/test_same_bits.py` runs the pipeline at each of
  `THREAD_COUNTS` (1, 2, 4, 8, 12) against the default, but a routine's
  threads are capped at the machine's cores (`threads_for`), so CI's
  runners (4 cores) check up to 4 threads, and CI's same-bits job runs at
  the runner's default. In Pyodide (the wasm32 job) there are no threads:
  every count is the 1-thread run, so the counts above 1 are skipped
  there. The higher counts are checked locally, on a machine with that
  many cores: `NEBULA3D_THREADS=<n> make same-bits BASE=<base>` at 1, 2,
  4, 8 and 12 threads, several runs each, stated in the pull request. The
  routine's own tests hold the counts against the serial loop, bit for
  bit, with its progress lines. The Laue comparison's class sums stop at
  their memory budget (4 threads on the demo at 161³), so the gate's
  higher counts run them at the cap; `tests/test_laue_compare_threads.py`
  holds 2 to 12 threads against the serial loop on slabs small enough for
  the budget to allow them all.

### The server's preflight checks side by side

The UB check and the Laue comparison read the same input: the raw volume
with its coverage edge trimmed. Natively the server makes that once:

- `server.volumes.trimmed_volume` gives the cached raw volume's trimmed copy
  (one edge layer, no symmetry), **read only** (its arrays refuse a write).
  A check that asks while another holds it, or is making it, gets that one.
  Nothing keeps it but the checks reading it: each holds it until it ends,
  so it is freed when the last of them does, and the server holds no more
  after a preflight than before.
- The UB check (`volume_ub_check`) chooses its fit on the cached volume and
  refines on the shared copy; on a symmetrised volume, whose trim is shared
  across the orbits, on a trimmed copy of its own, as before.
- The Laue comparison (`server.laue.comparison_input`) takes the shared copy
  only when the cached volume is what its own load would read, byte for
  byte: the raw volume in the cache (or being read now, which it waits
  for), in the run's precision and the loader's layout, and no symmetry
  sharing the trim. Otherwise it reads the file and trims it, as before:
  another precision, a declared symmetry, a volume not in the cache (it
  loads nothing into the cache for its own sake).
- In lean memory (the browser) both checks read as before: the UB check
  trims a copy of its own, the comparison reads the file.

The endpoints run on the server's thread pool, so the two checks can compute
at once, and neither writes anything the other reads. **They compute side by
side only while both read that one shared copy** (`server.volumes.CheckTurn`,
one for each file): natively, on more than one thread, the comparison with
the cached volume as its input and the UB check's edge trim (one layer). A
check that holds a volume of its own computes alone: any other check of the
file waits for it to end, and it waits for those under way, whichever was
asked first. That is every other case:

- lean memory (`NEBULA3D_LOW_MEMORY=1`, and the browser), where each check
  makes its copy;
- one thread (`NEBULA3D_THREADS=1` is the serial run);
- a comparison that cannot read the shared copy: another edge trim than the
  UB check's, another precision than the cached volume's (a float32 run on a
  float64 file), a symmetry sharing its trim, or a raw volume not in the
  cache when it is asked;
- a UB check on a symmetrised volume, which trims a copy of its own.

So the server never holds more copies of a volume at once than it did when
the checks ran one after the other, and in those cases they still do.

Auto mode's preflight
uses that (`web/src/llm/auto/controller.ts`): as its UB check starts, it also
starts the Laue comparison's request, without waiting for it
(`startLaueComparison`, `web/src/llm/tools/shared/laueRequest.ts`).
The server computes one comparison at a time for a file and its settings
and keeps the result, so the `compare_laue_classes` step, in its turn, waits
for that comparison or finds it done: the steps, their order, their results
and what the model reads are as before. A failure of the early request is
dropped; the step's own request asks again and reports, with the same words
as before. The in-browser engine has one thread, so there nothing starts
early. Two things follow from the early start: where a punched stage
exists, the preflight's `grain_check` step (between the two) runs while the
comparison still computes; and a run stopped during the UB check leaves the
comparison to finish on the server, which keeps its result for the next
request (as a comparison whose request was dropped always did).

### Worker processes for the UB check's nodes

`refine_ub` measures the Bragg nodes three times (out to 1/3, 2/3 and all of
the |Q| range), each node from the volume alone, in a loop of Python calling
numpy on small arrays. Threads do not speed that up (one interpreter lock);
processes do. On a volume past the size gate the nodes are measured on
worker processes, one set for the three passes, and gathered in the nodes'
order, so the refinement is the serial loop's, bit for bit, at any count.

**The parts**

- `analysis/_ub_nodes.py` is the node's own code (`measure_node`, the
  windowed centroid): the serial loop calls it, and a worker runs the same
  file. **It imports numpy and nothing else, the package included** (a test
  holds that), and a pass's shared values (its *frame*) are a plain `dict`.
- `worker_pool.WorkerPool` starts the workers, hands each a run of
  `ub_refine.NODE_RUN` (32) nodes at a time, and returns the results in the
  runs' order. A worker is a fresh Python, `sys.executable -I
  _worker_main.py`: it imports the standard library, numpy and the kernel
  file by its path, takes the host's `sys.path` first (so it finds the
  host's numpy, and the pool does not start if it finds another), and talks
  over its standard input and output. It never imports the package or the
  host's `__main__`, so a script without a main guard is safe, a worker
  starts in a few hundredths of a second and holds about 17 MiB of its own
  before it works (a process that imports the package: 0.35 s and 75 MiB).
  The host's numpy error state goes with each task, and a warning a
  worker's numpy gives is given again in the host, in the nodes' order,
  through the host's filters.
- `shared_block.shared_copy` gives a copy of an array in **shared memory
  that has no name**: `os.memfd_create` on Linux; on macOS a POSIX
  shared-memory object unlinked as soon as it is made (its descriptor is
  the private `SharedMemory._fd`; where a Python has none, there is no
  shared copy and the check runs serially). The workers are handed the
  descriptor as they start. `multiprocessing.shared_memory`, `subprocess`
  and `mmap` are imported inside the functions that use them: Pyodide
  never imports them. **The serial paths import nothing of this**: in lean
  memory, and natively on a volume below the size gate, a UB check loads
  `_ub_nodes` (the loop's body, in its own file) and neither `shared_block`
  nor `worker_pool`, which are imported only where a copy is shared or a
  pool starts (a test runs each in a fresh process and looks).
- `server.volumes.working_copy` makes the checks' trimmed copy
  (`trimmed_volume`, and the copy a UB check trims for itself on a
  symmetrised volume) with its data and mask in that memory wherever a UB
  check of the volume could use workers. **The trimmed copy is the block the
  workers read**: they add no copy of the volume, and the turns of the two
  checks (`CheckTurn`) hold as many copies as before. To the Laue
  comparison it is an ordinary read-only array.

**When a pool starts** (`ub_refine.node_workers`), all of:

- the run policy allows processes and more than one thread
  (`worker_pool.worker_count`): never in the browser, in lean memory, with
  `NEBULA3D_THREADS=1`, or inside a unit running on a pool's thread. The
  count is the thread budget (`NEBULA3D_THREADS`, default `min(8, cores)`),
  **at most 4** (`ub_refine.NODE_WORKERS_MAX`), **at most 3 where the
  thread setting is above 8** (`NODE_WORKERS_MAX_ABOVE_8_THREADS`: the Laue
  comparison then runs on more threads and holds more memory of its own),
  and one for each run of nodes. The cap is for memory, not cores: each
  worker holds memory of its own, and the server's UB check runs beside the Laue comparison's threads,
  inside the memory ceiling of the server's preflight. Beside that
  comparison, which takes longer, more workers do not end the two any
  sooner; a UB check asked for alone would be faster with more. There is no
  setting for the cap. **The cap is per check, not per server**: each UB
  check running at once starts its own workers (checks of several files,
  or several checks of one file asked for together), and the memory
  ceiling was measured for one preflight;
- the volume's data and mask are in shared memory already. Only the
  server's checks hold them so: `refine_ub` on a volume loaded any other
  way (a script, `regrid_dataset`) is the serial loop, as before;
- **the size gate**: the widest pass reads at least
  `ub_refine.WORKERS_MIN_WORK` (25 million) voxels, counted as its nodes
  times the voxels of a node's box (`ub_refine.node_work`). That is about
  1.7 s of the serial check at the demo crystal's rate: it reads 9.6 million
  at 401 × 401 × 301 (0.66 s) and 1.4 million at 161³ (0.13 s). Its node
  count does not grow with the grid, so it stays serial at any size,
  and a small volume never starts a process.

**What can go wrong ends in the serial loop**, with a `RuntimeWarning` on
the server's log and the same record (nothing of it reaches a record or a
tool result):

- the pool cannot start (`PoolUnavailable`): not POSIX, a frozen or
  embedded Python (`sys.frozen`, no `sys.executable`), a worker that fails
  to start within 30 s, or one that finds another numpy;
- a worker is lost, its kernel raises, or it does not answer a task within
  300 s (`PoolFailed`): the pool is killed, and this pass and the later
  ones are measured by the serial loop (an error of the kernel's own is
  then raised by that loop, as before). So a worker that hangs holds the
  check for up to 300 s before the serial loop takes over.

**Nothing is left behind.** A worker ends when its input ends, and only the
host holds the other end: the pool closing, the refinement raising, the
host terminated (`SIGTERM`, which runs none of its clean-up) or killed
(`SIGKILL`) all end the workers. The shared memory never had a name, so
there is none to unlink: the system frees it when the last process mapping
it ends. Workers ignore `SIGINT` (Ctrl-C reaches the whole process group;
the host decides). One limit: a worker notices that its host is gone only
at its next read or write, so a worker that **hangs** inside a task would
outlive a host that was killed (`SIGKILL`). The node's code, numpy on small
arrays, has no way to hang that is known. `tests/test_worker_pool.py` and
`tests/test_ub_workers.py` hold each of these, the bits at 1, 2, 4, 8 and
12 workers, and both checks' records on a shared trimmed copy.

**Memory.** The trimmed copy is the same size wherever it lives. Each worker
adds 25 to 35 MiB of its own while it works (17 MiB before; read on the
synthetic demo at 401 × 401 × 301). macOS counts a shared page in
every process that touched it, so a worker's own memory is its physical
footprint less the dirty size of its shared-memory regions (`vmmap
--summary`), and the preflight's peak with shared pages counted once is the
host's resident peak plus the workers' own.

**A kernel for this pool** is one file that imports numpy (or scipy) only,
with a function `(arrays, payload) -> result` whose result pickles. It gets
no run policy and can start no pool.

## Tests and CI

Run locally in a Python 3.10+ environment with the dev dependencies, or all at
once with `bash scripts/check.sh` (above):

```bash
PYTHONPATH=src python3 -m pytest
python3 -m ruff check src/ tests/
python3 -m mypy src/nebula3d --ignore-missing-imports --python-version 3.12
npm --prefix web test
```

`npm --prefix web test` runs the console's replay tests too, which need Python
([below](#the-replay-tests-the-dev-cases-through-the-pages-path)).

By default pytest leaves out the validation's held-out test split
([evals.md](evals.md#the-cases-and-the-split)): nothing that is tuned may see it,
and pytest prints every test's name, so a builder tuning against the suite would
read the held-out cases' names and verdicts. `NEBULA_HOLDOUT_TESTS=1` runs them
too, each under an opaque name (`test-split-case-0`, `-1`, ...) and with a
failure that names only the failed criteria:

```bash
NEBULA_HOLDOUT_TESTS=1 PYTHONPATH=src python3 -m pytest tests/test_validation.py
```

CI sets it for every job; a value other than `1`, `0` or unset stops the run.
`tests/conftest.py` wires it: a test that takes a `validation_case` argument
gets the dev cases, and the test split's with the opt-in.

Without it the test split cannot load at all. Its definitions are held out in a
module of their own, `src/nebula3d/validation/holdout/heldout_cases.py`: do not
open, print or read it. `cases("test")` imports it only with the opt-in (or the
CLI's `--report`) and raises without it, so the tests that need the test split
skip in a default run. No failure in the validation's tests shows a held-out
case: names are masked, and values compared by count or digest. The web
harness's manifest lists every case, so writing it needs the opt-in too:

```bash
PYTHONPATH=src python3 -m nebula3d.validation manifest --report \
  > web/src/llm/evals/fixtures/validation-cases.json
```

The same opt-in gates the scenario evals' held-out fixture,
`web/src/llm/evals/fixtures/holdout/heldout.json`: do not open, print or read it
either. Its one reader, `web/src/llm/evals/heldoutFixture.ts`, reads it only with
`NEBULA_HOLDOUT_TESTS=1`; without it `npm test` neither collects nor runs the
held-out scenarios' replay (`heldout.test.ts`), and `localTools.test.ts` leaves
their questions out. `heldoutFixture.test.ts` checks that no other module in
`web/src` imports the file, names it or globs its way to it. CI's frontend job
runs them, under the workflow's opt-in.

What the validation reports on the test split is held out too, in
`docs/evals/validation/holdout/` (arm A's `arm-a-test.json` and its table): do
not open, print or read anything in it. `arm-a --split test --report` writes only
there and prints how many cases pass. The held-out scan allows test values in
that folder and nowhere else in the docs, `docs/evals.md` included.

GitHub Actions (`.github/workflows/ci.yml`) runs on every push and pull request,
with `NEBULA_HOLDOUT_TESTS=1`:

- the tests and ruff on Python 3.10, 3.11, 3.12 and 3.13, with coverage
  reported on 3.13 alone, by the last job;
- mypy once, against the pinned numpy stubs in
  `.github/constraints/typecheck.txt` (mypy's verdict depends on them), and on
  the same machine the console's lint, type check and both builds (native and
  Pages);
- the tests again under the numpy, scipy, h5py and matplotlib that Pyodide
  0.27.7 ships, the stack the browser build runs on;
- the [same-bits gate](#same-bits-gate): the pipeline and the preflight
  records on the demo, from the base and from the head, compared bit for bit;
- the tests in real Pyodide 0.27.7 under Node, the browser's own 32-bit build
  (["The 32-bit check"](#the-32-bit-check-the-package-in-real-pyodide)), less
  the tests the environment cannot run (`scripts/wasm32/env-only.txt`). A failing
  test or a module that does not collect fails the job (since 2026-12-23;
  until then the test step could fail without failing it);
- the console's tests; the replay tests among them run on that same stack, on
  Python 3.12, the CPython Pyodide 0.27.7 ships, and a step checks both against
  `.github/constraints/pyodide-0.27.7.txt` first;
- `CI passed`, the last job and the one check to read: green only when every
  other job succeeded and [every test file ran exactly
  once](#how-ci-shares-out-the-tests) in each environment. It appears only when
  the others have ended, so before that a list of green checks is not a pass.

A newer push to a pull request cancels its older run. Runs on `main` are never
cancelled.

A merge does not publish the site. The Pages workflow is started by hand (Actions
→ Pages → Run workflow) and publishes the last commit of `main`, only when CI has
passed on it.

### How CI shares out the tests

A CI machine runs four pytest processes, each with whole test files
(`scripts/ci/shards.py`), and an environment's tests can be split over several
machines: the `machine` line of its job in the workflow. The files go to the
processes by their measured times, the longest first. A new test file needs
nothing: without a time it is planned at 20 seconds and runs like the others.
When the slowest job has drifted, write the times again from a finished run or
two and commit the file:

```bash
python scripts/ci/shards.py refresh <run id> [<run id> ...]   # needs gh
```

Each process writes a report of the tests it ran (`scripts/ci/pytest_report.py`;
the console's tests, `scripts/ci/vitest-report.mjs`), and `CI passed` compares the
reports with the test files in the commit. It fails, and names the file or the
process, when a file ran nowhere, ran twice in one environment, had tests left out
that `scripts/wasm32/env-only.txt` does not list, or when a report is missing,
came twice, or was written by another Python than its name says (for the Pyodide
pins, with other package versions). It counts files, not tests: a test that
vanishes inside a file is not noticed, as before.
To compare two runs test by test, download their `test-report-*` artifacts and
compare what `shards.py list <folder>` prints for each.

The reports and the times are public. They name held-out cases only as pytest
does (`test-split-case-0`), without a time for a single case.

Each process gets one BLAS thread (`OPENBLAS_NUM_THREADS=1`), since four with
one for every processor slow each other down. The package's own threads
([run policy](../src/nebula3d/run_policy.py)) are not limited by it, and the
same-bits gate runs without it.

### The 32-bit check: the package in real Pyodide

CI runs the tests on Pyodide's numpy, but on 64-bit CPython. The browser runs
them on wasm32, where `intp` and numpy's default integer are int32 and the heap
stops at 4 GiB, so some calls fail only there: an int64 or uint32 index array
into `bincount`, `take`, `repeat`, `put`, `choose` or `ufunc.reduceat`
("Cannot cast array data from dtype('int64') to dtype('int32')"), and an
iterator over more than 2³¹ − 1 elements ("iterator is too large"), which a
three-operand `einsum` or a reduction over a `broadcast_to` view can reach
before the heap runs out. `tests/test_wasm32_patterns.py` lists every such call
in the package with the reason it is safe; a new one fails it until it is
checked and listed.

`scripts/wasm32/` runs the package itself in Pyodide 0.27.7 under Node, the
runtime the browser pins. Install once (`npm ci` there; Pyodide fetches its
packages from its CDN on the first run), then from `scripts/wasm32`:

```bash
# The test suite on wasm32: about 8 minutes.
timeout 1800 node --experimental-wasm-jspi run_pytest.mjs ../.. -q -rfE --tb=short

# The bridge on the synthetic demo at a measured volume's size (365³ ≈ 48.6 M
# voxels; 401³ = 64.5 M is what the size gate admits): every stage, then the
# console's analysis calls, each with its time and the heap's high-water mark.
NEB_N=365 timeout 1800 node --experimental-wasm-jspi run_bridge.mjs ../..
```

`NEB_PARAMS` gives `run_bridge.mjs` the stage parameters as the console sends
them (JSON), and `NEB_ENDPOINTS=min` keeps to the cheaper analysis calls. Some
tests cannot pass there for reasons of the environment, not numpy: the native
server's multiprocessing, subprocesses, threads, file times in whole seconds,
and the package's browser-only choices (LZF working files). They are listed,
by reason, in `scripts/wasm32/env-only.txt`, and `run_pytest.mjs
--skip-env-only` (first after the repository root) leaves them out, as CI
does; a new test that cannot run in Pyodide is added there with its reason.
The failures to look for are the two errors above and `MemoryError`.
Synthetic data only.

### Same-bits gate

A change that must not move the numerics (a refactor, a speed-up) is held to
it: the same input, run by the code before and after the change in the same
environment, must give the same outputs, bit for bit.

What is compared (`nebula3d.validation.same_bits`), between two output folders:

- the files and folders themselves: both sides hold the same ones (a dangling
  link counts as a file);
- every HDF5 file (the stage outputs, `*_symmetrized.h5` included, and the
  3D-ΔPDF): the same groups and datasets; every dataset equal in dtype, shape
  and raw bytes, so `-0.0` is not `+0.0` and a NaN with another payload
  counts; every attribute of every group and dataset equal the same way, which
  covers the stage record, and a string's encoding with it; every soft or
  external link equal in its class and its target (it is not followed);
- every JSON side file, as parsed values: the same keys, a float equal only to
  the float with the same 64 bits, and `1` not equal to `1.0`;
- the preflight records, which the server computes before a run (UB check,
  Laue comparison, ring survey, Bragg sensing, shell floors): computed by the
  server's own functions and written as JSON files
  (`same_bits.write_preflight_records`).

A difference is reported with its file, its dataset, attribute or key, how
many elements differ and the largest absolute difference (exact for
integers). The comparison ends in one verdict, and the command in its exit
code:

| verdict | exit code | when |
|---|---|---|
| identical | 0 | at least one file and one HDF5 dataset were compared, and nothing differs: no bit moved but in the clock fields |
| declared | 0 | nothing differs but what the calculation numbers declare (below): a stage whose number was raised, the stages after one that moved, and their records, or a preflight record whose own number was raised. Not identical: the report names the stages, and the gate script says "passed with declared changes" |
| different | 1 | something differs |
| could not compare | 2 | a file or an object could not be read or compared: an unreadable file, variable-length numbers, references, a compound with variable-length fields. Never a pass, never "different" |
| nothing compared | 2 | no file, or no HDF5 dataset, was compared: a gate that compared nothing has not passed |

Not compared are the fields that hold a clock, each named in one list
(`same_bits.SKIPPED`): the root attribute `file_time`, the dataset
`…/instrument_parameter_map/date`, `timing_s` in the ring diagnostics and in
the ring survey's record, and `seconds` in the Bragg sensing's record. A
skipped field must still be present on both sides. Also not compared: the
pixels of a PNG (it must be there), and how a dataset is stored (chunks,
compression). A new field that changes from run to run fails the gate until
it is added to that list, in the open.

The package version every stage file records (the attribute `version` of
`/MDHistoWorkspace/nebula3d`) changes with every release while the numbers do
not, so it is not compared between the sides, and not skipped either. Each
side's runner writes a side record into its folder (`same_bits_side.json`:
the versions of the package, Python, numpy, scipy, h5py and HDF5 it ran
with), and that attribute must hold its own side's package version, on each
side; anything else is a difference. The two side records must agree on
everything but the package version: the two sides ran in one environment.

Run it before pushing such a change, against the commit it started from:

```bash
make same-bits BASE=origin/main          # or: bash scripts/same_bits_gate.sh origin/main
```

It makes a temporary worktree of the base under `/tmp`, runs
`scripts/same_bits_run.py` on each side with `PYTHONPATH` on that side's `src`
(one interpreter, one numpy), compares the two folders, removes its own
worktree and prints each side's seconds. The script gates the checkout it
belongs to, wherever it is called from. The runs are the demo (161³,
simulated data) through the default pipeline, the same in low-memory mode
(`NEBULA3D_LOW_MEMORY=1`, the browser build's path), low-memory mode in
float32 storage precision (the precision the browser computes in), a second
set of settings (symmetry average, pooled rings, the `profile` punch
footprint, the `model` flatten with its Q² term; the stages after the average
share over its orbits), the same in low-memory mode (the sharing in lean
memory), and the preflight records.
All of them read one build of the demo, made by the head (a stage records
the bytes of its input); each side also builds the demo with its own
package, and that build is compared like any output, so a change to the demo
itself is seen. One more run is on an oblique cell (`same_bits_run.py
--oblique`, into the folder `oblique`): the defaults on a synthetic
hexagonal volume (81³, a\* and b\* at 60°), built once beside the demo's.
The demo's cell is cubic, so a change that matters only where the
reciprocal axes are not at right angles (the own-width punch of pull request
241) moves nothing there; on this volume it moves the punch and every stage
after it.

Both sides are run by the head's runner and compared by the head's
`same_bits`, so a base from before the gate works. So that a runner which
wrote nothing, or less, cannot pass, each run states the files it writes,
and after the runs the gate checks each side's folder against them
(`same_bits_run.py ... --check-outputs`: a file missing or one not stated
stops the gate with exit code 2). A pipeline run that wrote no `.h5` file
fails, as does one whose files do not record its precision (float32 for the
browser's run, float64 otherwise), and a preflight run whose shell floors
have no flattened output to read.

A volume of your own is run as well, with the console's settings in a JSON
file, when the environment names it; nothing of it is written into the
repository:

```bash
NEBULA3D_SAME_BITS_INPUT=/path/to/raw.nxs NEBULA3D_SAME_BITS_SETTINGS=/path/to/settings.json \
  make same-bits BASE=origin/main
```

Two folders you already have are compared with

```bash
PYTHONPATH=src python3 -m nebula3d.validation same-bits BEFORE AFTER   # exit code 0, 1 or 2 (above)
```

CI runs the gate on the demo on every pull request (the head against its
merge base) and on every push to `main` (against the commit before the push,
so every commit of it is gated; the first parent for a new branch or a force
push, with a log line). A pull request that changes the numerics on purpose
fails it: that is then the finding to explain, not a test to loosen. The
gate's own code (`same_bits.py`, the `same-bits` command, the runner and
the stage table it reads the files a run writes from (`stages.py`), the gate
script, the demo script it builds with, the `Makefile` and the CI workflow)
comes from the head, so a change to it together with other code
under `src/` gets a warning to read before the gate's result is trusted.
`tests/test_same_bits.py` holds the gate to its own rules (a flipped bit, a
signed zero, a NaN's payload, a changed attribute, a missing dataset, a link,
a changed JSON value and an extra file are each reported; a clock field is
not; nothing compared is not a pass), and the pipeline to itself: run twice,
at 1, 2, 4, 8 and 12 threads against the default thread count (each capped
at the machine's cores: up to 4 on CI's runners), and in low-memory mode
twice.

What it does not promise. "Identical" is before against after in one
environment. Outputs are not the same bits across machines, across numpy,
scipy or BLAS versions, or between the native run and the browser's
(low-memory mode differs from the native run at about 1e-14 on the demo).
Four places are known to tie today's bits to the environment, and are left
exactly as they are:

- the ring stage's weighted median (`pooled_rings._weighted_median`, and in
  the native run its twin `_weighted_median_lanes_last`, which hands the same
  sort the same lanes laid out contiguously) sorts
  with numpy's default `argsort`, which is not stable: where weighted values
  tie, their order, and so the order the float32 weights are summed in, is
  that sort's. A stable sort there, or another numpy sort kernel, can move
  the last bit;
- the backfill's Laplace solver (`bragg_fill._pcg`) takes its dot products
  and norms through the BLAS (`r @ z`, `p @ ap`), whose last bits can depend
  on how the arrays are aligned in memory. Today's runs repeat because the
  large arrays the solver gets are page-aligned in practice; numpy promises
  only 16 bytes. A view with an offset passed to the solver, another
  allocator or another BLAS can move the last bits. On threads each batch
  allocates the arrays it hands the solver itself, as the serial loop does:
  with numpy 2.4 on macOS arm64 (Accelerate) the dot product's bits depend
  on the arrays' address mod 64 from about 900 elements, and the system
  allocator puts arrays of that size on 512-byte boundaries on every
  thread;
- the ring stage's direction cells (`ring_isotropy.DirectionCells`, in the
  native run): each voxel's cell is worked out once over a whole H plane and
  kept, where it was worked out over the voxels of each call's windows. The
  two are the same cells only if `np.arctan2` gives an element the same value
  whatever the length of the array it sits in. Today's kernels do (scalar
  libm on arm64; AVX-512 SVML with masked tails on x86, where CI's same-bits
  job passes); a kernel that took another path for a short tail could move a
  voxel on a sector edge into the next cell;
- the Bragg punch's 3×3 matrix work for many nodes at once
  (`bragg_batch.StackedSizes`: the node ellipsoids, their inverses and
  boxes, the fits' ceilings and the fitted footprints) calls numpy's
  `matmul`, `inv` and `eigh` on stacks, which hand BLAS and LAPACK one
  matrix at a time, as one call per node does; that this gives the same
  bits is numpy's practice, not its promise. So every stacked call checks
  up to 48 of its nodes, spread evenly, against one call per node, and
  when a bit differs that call and the rest of the node test (or of the
  record) go one node at a time: slower, never other bits on the nodes
  checked. A fall-back is said at debug level on the module's logger only
  (`nebula3d.analysis.bragg_batch`), which nothing in the package shows. A BLAS whose stacked and single calls differ on some nodes but
  agree on every node checked would move the punch's last bits; the tests
  hold every stacked result to one call per node on thousands of centres
  (`tests/test_punch_batched.py`), on each machine CI runs.

The punch's many-at-once steps also keep the node-at-a-time functions'
floating-point errors and warnings, not only their bits. Those functions skip
some arithmetic (a window of under 3 measured voxels, a node without an
excess, a core they reject) and take some in Python floats, which never
raise; `bragg_batch` takes the same steps for many rows at once in numpy. So
a node or peak whose window or box holds a finite value of magnitude above
`SAFE_MAX` (10³⁰) or below `SAFE_MIN` (10⁻³⁰, zero aside) is handed back to
those functions before any arithmetic on it: the data, the σ where the
significance or the width test uses it, and every voxel of a fit window. On
such values the punch runs exactly as it did, errors and warnings included.
Within the bounds nothing the many-at-once steps take can overflow or
underflow, in float32 (the windows' medians: sums of two at most 2·10³⁰, a
non-zero difference at least 1.2·10⁻³⁷) or float64 (σ² and noise² within
10⁻⁹² and 10⁶², sums over up to 2⁴⁰ voxels under 10⁷⁵, z at most about
10⁸⁹), so a step one path skips or takes in Python floats cannot raise or
warn in the other. Measured counts and intensities lie far inside the
bounds: nothing is handed back on the demo.


#### The stages' calculation numbers

Each stage of the pipeline has a number for its calculation
(`nebula3d.stages.Stage.calculation`; THY-121). Its outputs record it (the
stage record, the ΔPDF's `calculation` log, the check's JSON), and a resumed
run reuses an output only when it was made by the stage's number of this
version (one recorded before the numbers: 1) and in the run's storage
precision. Before a run starts, every saved output it reads, or keeps as
its result, and does not make again is checked, with the outputs it was made
from (their records' `source_file`, in the same folder or among a tuning
trial's inputs), back to the raw input: if one is out of date, or was made from
an output that has been made again since (the identity in its record is not
that of the file there), the run refuses (`pipeline.StaleInputError`) and names
the earliest such stage to run from, whatever the reason each stage runs
(forced, missing, a run of later stages, a tuning trial). It refuses, too,
where the stage before one it runs is switched on and has no output, and names
that stage. The page and NEBULA Pilot run every enabled stage and let the
resume rule make it again instead. What the user gives as the raw input is
never judged. A stage output that records nothing
(an earlier version's, or one put there by hand) cannot be checked: a full
run makes it again, a run of later stages reads it as it is and says so in
its log. Raise a stage's number by one, by hand, with any change that moves
its results, and say why in `nebula3d.stages.CALCULATION_HISTORY`: an upgrade
then makes that stage again, and the stages after it, and keeps the rest.
Where the raise leaves some earlier outputs as they were, bit for bit (pull
request 241 on right-angled cells), a test on the file's metadata keeps them
(`pipeline._RAISES_THAT_KEPT`), with the pull request's hashes as its proof.
Only the backfill's test reads the values: the fault it looks for, NaN or
infinity marked as measured, is not in the metadata. With the backfill's file deleted, the
stages after it are not checked for it, though the flattened file holds the
same NaN.

The gate holds the numbers to the outputs. A stage's output may move between
the base and the head only when its number was raised, or a stage before it
in the same run moved (it then read a moved input); those moves are listed
as declared, and the verdict is "declared", which passes but is not
"identical" (only a run in which no bit moved is). A stage whose output moved
with neither fails the gate, and the report says to raise its number; a
number that went down fails too. The records themselves may differ in their
numbers and, after a stage that changed, in the digests of their inputs; a
stage record that differs in anything else counts. The ΔPDF's log
`window_symmetry` may be new in the head when it names the operations that
the head's own input file, beside the ΔPDF, declares, on a volume without a
unit cell. One that names others, a changed or a lost one, or anything beside
its one value counts, and so does a new one whose input is not beside it (a
ΔPDF made from the raw input).
On the code before pull request 241, the oblique run moves the punch: with its number raised to 2 the
gate passes with the change declared, with the number left at 1 it fails and
names the punch; the cubic demo passes either way.

**Not caught: a forgotten number behind a stage that moved.** A stage whose
output moved after a stage before it moved is declared with it: whether its
own calculation changed too cannot be told from these runs, so its number is
not checked there. If the rings and the flatten both change and only the
rings' number is raised, the gate passes, and a dataset run with the rings
off keeps its old flatten. The report lists every such stage ("not checked:
… its output moved after a stage before it moved"): read them, and raise
their numbers where their own code changed. Running each stage of the head on
the base's own input would close this; it is not built.

What the gate's runs do not cover stays unguarded: a change that moves
results only on data none of them holds. Not covered: monoclinic and
triclinic cells (the oblique run is hexagonal), the oblique cell in
low-memory mode or in float32, the second settings on an oblique cell, the
preflight records on one, a turned UB (the punch's tail sweep), a declared
modulation, real measured data and its sizes.

**The preflight records have numbers of their own**
(`nebula3d.stages.PREFLIGHT_CALCULATION`: the UB check, the Laue comparison,
the ring survey, the Bragg sensing, the shell floors). The server keeps these
results in memory only, so a new version computes them anew and nothing saved
goes by the number. It is there for the gate: a change meant to move such a
result raises its number by one and says why in `CALCULATION_HISTORY`. The gate
then lists the move as declared, by name and with that reason; a record that
moved without a raise, whose number went down or is no whole number, or whose
raise has no reason, fails it. A raise covers the whole record, so read the
listed differences (every moved field of a record is named): every
one must be the change that was meant. A stage that moved does not declare a preflight record: the shell
floors, which read a run's flattened output, need a raise of their own when it
moves.

### The replay tests: the dev cases through the Pages path

The console's tests are two vitest projects (`web/vitest.config.ts`):

- `unit`: every `*.test.ts` but the replays. No Python is needed; it is the
  fast loop, about three seconds:

  ```bash
  cd web && npx vitest --project unit
  ```

- `replay`: the `*.replay.test.ts` files. They run the in-browser (Pages)
  build's own path, the client, `pyodideEngine.ts`, the stores and NEBULA
  Pilot's tools, with `VITE_DATA_MODE=pyodide`, on the validation's dev cases
  ([evals.md](evals.md#the-cases-and-the-split)) built where the tests run.
  Only the transport under the engine's Worker messages differs: a CPython
  bridge (`web/src/llm/evals/devData/bridge.py`) answers them from
  `nebula3d.webbridge` over stdio instead of Pyodide. Nothing is recorded, so
  the Python and the TypeScript of the checkout always run together.
  `devCase(id)` (`web/src/llm/evals/devData/index.ts`) is their interface: a
  handle on one dev case, from its default run, for running a tool on it or
  replaying a scripted model through the agent loop. Only the dev split is
  built; the held-out test split never is. The tests that read the package's
  own values (`sharedLimits.replay.test.ts`, below) run here too, for its
  Python.

`npm run test` runs both. The replay project needs a Python 3.10 or newer with
the package installed (`pip install -e .` from the repository root). It takes
`NEBULA_PYTHON` when set, else `.venv/bin/python` at the repository root, else
`python3`, and puts the checkout's `src/` first on its `PYTHONPATH`. Without
one that imports this checkout's `nebula3d` with numpy, scipy and h5py, the
project fails at its start, saying how to fix it; it never skips. From `web/`:

```bash
NEBULA_PYTHON=/path/to/python npx vitest --project replay
```

The dev cases are built on an 81³ grid (every Bragg node on a voxel; each
case's default run takes a second or two). `NEBULA_DEV_N=161` builds them on
the validation's own 161³ grid, for a nightly run (about five times as long).
The known-answer tests (`knownAnswers.replay.test.ts`) hold each case's
planted fault to its truth; a fault the tools miss on a grid stays listed in
its `MISSES`, an expected failure with the reason, until the tools find it. A
check the grid is too coarse for gives no verdict, and is held there to "not
judged", with the grid's reason (`TOO_COARSE`): on 81³ the ring check and the
texture check ([pipeline.md](pipeline.md#which-shells-are-rings-and-the-grid-that-takes)).
There the ring removal's notice is held to its count, the planted rings among
the shells it left unconfirmed, in its log, its record and the ring check, and
the verdict on the clean control's run to why it is not judged; on 161³ to the
notice's absence, and the verdict met.
The replays that need every check to judge (THY-18's verdict met on the
clean control) build their case on 161³ whatever the run's grid
(`devCase(id, { n })`).

### The verdicts, before and after a change

`web/src/llm/__tests__/verdictGoldens.test.ts` holds what the verdicts were
when the check-verdict module (`web/src/llm/verdicts/`) took them over: the
verdict on a reply's run (`{{achieved}}`), the claims the answer checks send
back, and the report's cards and goal, over a synthetic grid of each rule on
both sides of its limits (`verdictGrid.ts`) and the dev and eval replay fixtures (the
measured set's as a digest only). `verdictPins.test.ts` pins each named
disagreement between the readers, D1 to D18, with both readings. A change
that moves a verdict shows in the goldens; one that unifies a disagreement
flips its rule's constant (or deletes its matrix cell, as its comment says)
and updates its pin and the goldens it moves, saying which and why.

### An answer's words

One reader reads the words of a NEBULA Pilot answer,
`web/src/llm/answerText/`, for the answer checks (`web/src/llm/answerChecks.ts`,
which send an answer back before the user reads it) and for the validation's
graders (`web/src/llm/evals/`) alike. It reads an answer into plain data and
decides nothing: its sentences and their clauses, the cues each holds
(negation, absence, doubt, condition, plan, modal, sequence, purpose) and the
cue that opens it, whether it asks, and the numbers it writes, each with its
unit and whether it sits in a vector. What a cue does to a verdict or a grade
is each reader's policy.

- **The answer checks** read it with their own options and keep their own
  reading of it, which nothing the model sees may change: a clause splits at
  "; " and at ": " after a long label, not at a dash; a negation alone
  negates, not an absence; a hedge anywhere in a clause makes it no verdict.
  Each difference from the graders is a flag in `answerChecks.ts`, off
  (`W1_GATE_SPLITS_AT_DASHES`, `W2_GATE_NEGATES_ABSENCE`,
  `W9_GATE_READS_CURLY_APOSTROPHE`, their blind spot for "isn’t"), kept until
  after the validation.
- **The graders** read it through a port (`evals/graderReading.ts`) whose
  shared reader is answerText/ with its own options, and decide on that
  (`credits` and `charges` in `evals/validation.ts`, the sentence checks in
  `evals/checks.ts`). Every text check is decided again on the witness's
  reading (`evals/witness.ts`), an independent minimal parse with the same
  rules written apart, which imports nothing: a check the shared reader passes
  and the witness fails is a dispute, recorded on the run.

The tests:

- `web/src/llm/__tests__/answerText.test.ts`: the reader's splits, cues,
  questions and numbers;
- `web/src/llm/__tests__/answerTextPins.test.ts`: each kept difference between
  the two readings, W1 to W8 and the curly apostrophe, with both readings, in
  the manner of the verdict pins: unifying one flips its flag and updates its
  pin;
- `web/src/llm/evals/answerTextGoldens.test.ts`: characterisation goldens over
  the dev corpus (`evals/answerCorpus.ts`: the canned dev answers, the scripted
  replays and the scenario records' 121 answers), every grade on every dev
  case and on its own scenario's checks, and the answer checks' reading by
  digest; booleans and digests only, dev cases only. A diff there is a moved
  grade: update it (`-u` after the file) only in a commit that means it, and
  say which grades moved and why;
- `web/src/llm/evals/witness.test.ts`: the import scans (the graders import
  nothing of the app's verdicts or of the answer checks, and the witness
  nothing at all), the disputes over the dev corpus against a declared list,
  empty, and planted controls that show the witness catching a shared reader
  that misreads.

### What the Pilot's model sees

`web/src/llm/__tests__/modelVisible.test.ts` writes everything NEBULA Pilot's
model reads to Markdown snapshots in
`web/src/llm/__tests__/__snapshots__/model-visible/`: the system prompt and the
opening messages (tools on with and without the skills, as validation arms B
and C get them, and tools off), every tool's definition and the tools a local
model is offered, the stage goals, the verdicts' criteria, the skills' listing,
the stage-review and tuning prompts, a result from each tool as the executor
hands it over, and what the answer checks and the agent loop send back. Arm C,
with the skills' switch off, has files of its own (`*-arm-c.md`), and
`6-inference.md` lists every span of inference arm C does not read
(`web/src/llm/inference.ts`): a text the model reads is written once, its
inference tagged inline, and rendered whole or without it. It runs
on a synthetic crystal behind a mocked API: no model, no backend, no measured
data. A diff in these files is a change to what the model sees, and is reviewed
as one: a reworded prompt, a renamed result field or a new tool shows up there.
After an intended change, update them from `web/` and read the diff before
committing it:

```bash
npx vitest run src/llm/__tests__/modelVisible.test.ts -u
```

Put `-u` after the file: before it, vitest takes the path as `-u`'s value and
updates every snapshot in the suite.

### The Pilot's token budget

`web/src/llm/__tests__/tokenBudget.test.ts` drives the Pilot's worst
realistic turn through the agent loop (the validation task, two skills' cores
and a section of a reference page, every check of the method) and counts each request
with the context guard's estimator. It holds the turn to ceilings, not pins
(`docs/pilot-context-design.md` §5.8):

- each component of arm B's worst local request (system message, tools
  offered, opening messages, skills, results), and every tool's definition as
  the console sends them, has a ceiling: today's size (`MEASURED`) plus the
  room held by name for the queued features (`RESERVED`: THY-59 to THY-62);
- each configuration's largest prompt (the console; a local model before the
  loop's compaction and after it, in three orders) has a ceiling of today's
  size plus every reserve;
- the 32k window-fit checks hold as before, and the run policy's minimum
  (32k since 2026-11-02, 56k before) holds the worst local turn, with the
  reply reserve and no compaction, with `POLICY_SPARE` (3k) free: both
  skills' cores at their cap, and every ceiling filled, included.

A saving passes without an edit; a growth past a ceiling fails, naming the
component. The 20 % headroom target (the worst local turn after compaction,
with the reply reserve, within 26,214 tokens) and the stretch goal (the same
turn within 32,768 without compaction) were tracked with `it.fails` until met,
and are plain tests now (THY-63 R3 to R5): a change that takes the worst turn
past either fails, and the test prints the room left.

**The pre-run exception (THY-43, accepted 2026-11-08).** The pre-run tools
(`ring_survey`, `bragg_sense`: their facts' `preRun`) are offered only on a
dataset before its run, and the skills' parts for before a run
(`### Before a run` in reduction-qc and bragg-node-audit) are read with their
cores there only, so no reply after a run carries them and the worst turn
above is unchanged. A reply that starts before a run does carry them. Each has
its own ceilings (its definition, its result at its longest, its skill part),
and one case drives them together on top of the worst turn: that pre-run turn
is tracked against the 20 % target (printed, over or under, not held) and held
under the 32k window with `POLICY_SPARE` free, both skills' cores at their cap
included. Measured 2026-11-08: 28,014 tokens with the reply reserve, 1,800 over
the target and 4,754 under 32k. A new pre-run addition joins that same case.

The "since the last reply" line (`apply/since.ts`) is never on the worst turn:
only the reply after a decision on a change card carries it. Its own case
drives the worst turn with the line for three decisions all the same: the line
has its own ceiling (`SINCE_CEILING`), and the turn with it must fit 32k with
`POLICY_SPARE` free; its size against the 20 % target is printed, not held.

Auto mode's replies (`web/src/llm/auto/`) are never the worst turn either: each
is asked in place of the question, with no chat history. Two cases drive them
on a local model with their checks seeded and their longest digest: "auto:
worst fix" (the largest of the five stages' fixes, its skill's core read and
one change) and "auto: report" (every final check seeded, `dpdf_peaks` read).
Each has its own ceiling (`AUTO_FIX_CEILING`, `AUTO_REPORT_CEILING`) and must
fit the 20 % target with the reply reserve. Their phase prompts are in the
model-visible snapshot `7-auto-mode.md`.

`scripts/measure_pilot_context.sh` counts the same turn by the same estimator,
by component and in more detail (every prompt section, tool definition, skill
and result); its totals equal the test's.

**Every model-visible change** (one that shows in the model-visible snapshots
above) follows this rule:

1. **It states its cost.** Run `scripts/measure_pilot_context.sh` on main and
   on the branch, and put the difference by component in the PR body, for
   example "+180 est. tokens: compare_laue_classes result +120, description
   +60".
2. **It fits the ceilings.** A change that needs more than the room left
   cuts as much elsewhere, or spends its own `RESERVED` line by name (moving
   the tokens into `MEASURED` and saying so in the PR), or has the user's yes
   to raise the ceiling. A change that saves tokens may lower `MEASURED`; it
   need not.
3. **A new tool is scoped to topics.** It declares `offeredFor` in its facts
   (left out, it is offered for every question); "always" needs a reason in
   its PR. Its description is at most 500 characters: what it answers, when
   to call it, and what it returns, with the method and the meaning of each
   field in a skill, read on demand (`toolContracts.test.ts` holds the cap).

### The Pilot's tools

The tools NEBULA Pilot's model calls live in `web/src/llm/tools/`, one module
per job. The rest of the app imports them from the barrel, `tools/index.ts`,
and the two leaf modules, `facts.ts` and `openView.ts`, directly:

```text
web/src/llm/tools/
├── index.ts             the barrel: the tools' interface to the app
├── types.ts             AgentTool and ChatTool, ToolContext, ToolIO, ToolOutcome, ToolArgError
├── defs/<tool_name>.ts  one tool each: its facts, description, parameters and run
├── shared/              what several tools use: argument checks (args.ts), rounding
│                        (figures.ts), cuts and the figure each is drawn in (cuts.ts),
│                        the guard on the tools that act on the pipeline (pipeline.ts),
│                        descriptions tagged for the skills' switch (describe.ts)
├── registry.ts          CHAT_TOOLS in the order the model reads them; factsOf,
│                        toolsWhere, toolsWithSkills, toolSpecs, unreadSkillRefusal
├── call.ts              one call: runToolCall (as the model wrote it), callTool (by name)
├── round.ts             the executor's round: a model turn's calls over the reply's history
├── facts.ts             what a tool declares beside what the model reads
├── contracts.ts         the shape of each tool's result, which the tests hold it to
└── openView.ts          moves the console to the figure a step looked at
```

The agent loop (`web/src/llm/agent.ts`) sends the requests and hands each
model turn's calls to the executor's round, `runRound(calls, history)`. The
round runs them one at a time over the reply's history (the tools the reply
offers, its own copy of the tool context, the calls that ran since the state
last changed): a repeated call is pointed at its earlier step, a call of a
tool that acts empties that record, and after `BARREN_ROUNDS` rounds that
brought nothing new the round is stuck, and the loop asks the model to
answer. The round hands back a new history and never changes the one it was
given. The loop keeps the retries, the context window, compaction (it calls
`forget` for each result it shortens, by the call's key), the local offer, the
figures it follows and the answer checks. The app's own callers and the tests
run one tool by its name with `callTool(ctx, name, args)`.

To add a tool:

1. Write `web/src/llm/tools/defs/<tool_name>.ts`, exporting the tool as
   `<tool_name>` (a `ChatTool`) and nothing else, with its facts (below). A
   description that holds inference is written with `description("<tool_name>")`
   (`shared/describe.ts`) and the spans of `web/src/llm/inference.ts`, so that
   validation arm C reads it without them. The description is a contract of
   at most 500 characters (what the tool answers, its inputs, what it returns,
   when to call it), each parameter's at most 80, and both arms are held to
   it (`toolContracts.test.ts`); the method goes in a skill or an algorithm
   page, and a threshold an answer may quote in the tool's result (its verdict
   or criterion). update_settings alone adds a second paragraph, its catalogue
   of settings. `docs/pilot-tools.md` keeps the method text the descriptions
   held before. A tool that judges a check imports
   `judge` and `WORDS` from `verdicts/rules.ts`, never from the verdicts
   barrel: its readers import the registry back.
2. Import it in `registry.ts` and put it in `CHAT_TOOLS` where the model should
   read it, and add its name to the list in
   `web/src/llm/__tests__/registry.test.ts`, which holds the order.
3. Sample its result in `modelVisible.test.ts` and `skillLint.test.ts`, call it
   in `armC.test.ts`'s session if arm C is offered it, then update the
   model-visible snapshots (above) and read the diff. `tokenBudget.test.ts`
   shows what its definition adds to every request; the PR states that cost
   and the tool's topics ("The Pilot's token budget", above).
4. Write its result's contract (below) and call it in
   `contracts.replay.test.ts`.

`registry.test.ts` holds the files under `defs/` to `CHAT_TOOLS` one to one,
each exporting its tool under its file's name, and `imports.test.ts` holds the
modules under `web/src/llm/` to no import cycle at run time.

### A Pilot tool's facts

Each of the Pilot's tools declares, in its own module under
`web/src/llm/tools/defs/`, the facts the code around the model reads
(`web/src/llm/tools/facts.ts`): whether it only reads or acts, and on what,
the verdicts it settles, the questions a local model is offered it for, its
line in the transcript, the cards it lights, whether a reply that ran it gets
a report, and the skill it waits for. A new tool declares them there and
nowhere else. `web/src/llm/__tests__/facts.test.ts` holds what every
declaration keeps: a tool that acts says what it changes, one that changes a
stage's settings or tunes it waits for the stage's skill, and every verdict
topic and every kind of question has a tool.

### A Pilot tool's result contract

`web/src/llm/tools/contracts.ts` writes the shape of every tool's result as
the model reads it (JSON): its fields, their types, which may be left out,
and, as a union, the other shapes a tool returns on its other paths (a note
alone, a stage whose output is missing). read_skill returns text and has
none. Three tests hold the results to them: `modelVisible.test.ts` (every
sampled result, arms B and C), `contracts.test.ts` (the paths the samples do
not reach, each run by the tool on the synthetic crystal) and
`contracts.replay.test.ts` (every tool live on the dev control, and the ring
and texture checks again on 161³). A failure names the call and the field.

When a tool's result changes on purpose (a field added, renamed, retyped, or
left out on a new path), change its contract in the same commit: the
contract follows the tool. When the result changed by accident, fix the tool.

A result follows the compact formats of `docs/pilot-context-design.md` §5.5:

- **Bulk lists are column tables**, `{"cols": [...], "rows": [[...], ...]}`
  (`web/src/llm/tools/shared/table.ts`, the contracts' `table` shape):
  radial_profile's shells, bragg_peaks' peaks, run_log's lines. A reference
  reads a row by its index and a value by its column's name
  (`{{radial_profile.shells.3.flattened}}`, `references.ts`), and the context
  guard counts a table's rows at 1.2 characters a token
  (`TABLE_CHARS_PER_TOKEN`, `provider/tokens.ts`), as dense as local
  tokenizers read them. A list an answer cites entry by entry stays a list of
  objects: `contracts.test.ts` lists each with why, and a new list of objects
  fails there until it is a table or listed.
- **A number carries its sign**: dpdf_peaks' `size_sigma` is −1520, not
  `"sign": "−"` beside 1520, so an answer's signed number traces to it.
- **A verdict carries its rule**: the outcome with the numbers and the limit
  it was judged by (ub_check: "the UB is right: turned 0.003°, under the
  0.05° that counts as turned"). assess_stage sends a stage's whole criterion
  once in a reply and the terse one (`TERSE_CRITERION`, at most 160
  characters, its limits only) on its later results there.
- **A field left out repeats nothing**: dpdf_peaks leaves out
  `mean_size_sigma` and `multiplicity` where they equal `size_sigma` and
  `n_vectors`.

### The limits both languages hold

`web/src/llm/__tests__/sharedLimits.replay.test.ts` pins each limit or
constant the Python and the TypeScript both hold (the window's 1e-3, the fill
texture's limits, the ring rule's shares, the UB turn, a blank setting's
default, ...), reading the Python by importing this checkout's package with
the replay project's interpreter. When a pin fails, change the other side
with it; when the two are meant to differ, move the pin to its `INDEPENDENT`
table with the reason. The scorer's tolerances
(`src/nebula3d/validation/score.py`) and the grader's own UB rule are listed
there, never pinned.

### The skills against the code

`web/src/llm/__tests__/skillLint.test.ts` reads each skill
(`.claude/skills/<name>/SKILL.md`) against the code it describes, and changes
no skill. It checks that every tool a skill names is in the registry; that
every field or parameter a step names in backticks is in the result of the
tools that step names, as each tool returns it on the synthetic crystal
(`CLAIMS` adds the quantities a step says its tools give, such as "the symmetry
the file declares"); that every setting it names exists; and that every number
it writes is either a gate, bound to the constant in the code it must equal
(`GATES`), stated once in the skill's `## Gates`, or listed as no gate
(`NOT_GATES`). `GATED` lists the limits a tool judges by, which the skill
states on a gate line naming that tool. It also holds each skill to its form
(below). A failure names the skill, its step, and what disagrees: a field the
tool does not give (and where it is instead), a gate whose number differs from
its constant, a limit the gates leave out. A failure of the tables themselves (a phrase the
skill no longer holds, a number nobody classified) means the skill's words
changed: update the table with them. Today's disagreements are on the
allow-list, `ALLOWED`, each with why. It is the user's skill-review queue
(agent plan 5.2), not a list to fix here: the lint fails on a disagreement
that is not on it, and on an entry that no longer fails, so the list shrinks
as the skills are corrected.

### A skill's form, and its gates through compaction

Each skill is written in four parts (THY-63 R4, `docs/pilot-context-design.md`
C5): a head (the title and one paragraph on what the skill is for);
`## Gates`, its thresholds and the pass/fail rules bound to them, each number
once; `## Steps`, numbered and short; and `## Details`, the explanations, the
firm rules, the acceptance checklist and the failure modes. `## References`
comes last. `read_skill` returns the core (the head, the gates and the steps)
and names what it leaves for later; `section` reads Details, or one part of it
by its heading, and a reference page longer than 4,000 characters
(`REFERENCE_MAX_CHARS`, `web/src/llm/skills.ts`) is read from an index of its
headings, a section at a time, a long section part by part. Only a core read
opens a stage's gate.

When the agent loop compacts an older `read_skill` result in a long reply
(`web/src/llm/readings/compact.ts`, THY-63 R5), a skill's core keeps its name,
its head and everything from `## Gates` to the end of `## Steps`: the method
stays in view, and only the list of what is left for later goes. The kept part
is capped at `SKILL_CORE_MAX`, 4,000 characters (past it, it is cut at a line
boundary and a marker says how many lines were left out), and a shortened skill
is at most `SKILL_STUB_MAX` characters. A section read on request (Details, a
part of it, a reference page or its section) shortens to the one line that
names it; read it again for the text. A text that is no skill's and no JSON
(an error) keeps its first 400 characters. `skillLint.test.ts` holds each
skill to the form: the sections in order, the gates within `GATES_MAX`
(1,000 characters, the cap the `## Gates` text is written to), the name, title
and head within compaction's 400 characters (so the head is kept whole), and
the core within `REFERENCE_MAX_CHARS` and `SKILL_CORE_MAX`.
`web/src/llm/__tests__/readings.test.ts` checks that each skill shortens to its
name, its core whole and the note. Which
gates a skill states, and their words, are the user's.
