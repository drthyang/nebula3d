# Web UI

`nebula3d` ships **one** browser console — a React + TypeScript SPA (Vite)
that unifies the cleanup, 3D-ΔPDF, and consistency views, adds an AI assistant (NEBULA Pilot),
and drives the whole reduction pipeline. It has two interchangeable run modes
that share the same UI and the same `nebula3d` reduction code:

| Mode | `VITE_DATA_MODE` | Backend | Use it for |
| --- | --- | --- | --- |
| **In-browser** | `pyodide` | none — `nebula3d` runs in the browser via Pyodide | Fully static GitHub Pages app, no install; the complete pipeline at full resolution, volumes stored in float32 (up to ~80 M voxels on a desktop, ~5 M on a phone or tablet) |
| **Native** | unset (default) | FastAPI (`nebula3d-web`) over `/api` | Local work with no size limit |

Both modes run the same `nebula3d` reduction code and expose the same views —
the static in-browser build has **full feature parity** with the native backend.

The standalone matplotlib viewers in `examples/explore_*.py` remain as a
CLI fallback (see [commands.md](commands.md)).

## Native run (`nebula3d-web`)

```bash
pip install -e ".[web]"
nebula3d-web                       # serves http://127.0.0.1:8000 and opens a browser
```

By default it reads `./data` (the `raw/` + `processed/` layout). Override:

```bash
nebula3d-web --data-root /path/to/data --port 8000
nebula3d-web --no-browser          # headless (e.g. remote)
```

### A volume from anywhere: *Load volume…*

A dataset is a `.nxs` file in the data folder's `raw/`; its name names its
outputs in `processed/`. **Load volume…** (Configure → Data) adds one from
anywhere on the computer: the server opens the computer's own file window
(`server/picker.py`), and the `.nxs`, `.h5` or `.hdf5` file picked there gets a
symbolic link in `raw/` (`server/loaded.py`). The file is not copied, changed or
moved. The page then shows where the volume is (*Loaded from …*) and where its
outputs go (*Outputs in …*).

- **The path comes from that window, never from the page.** The server has no
  login, so it takes no file path from a request.
- **What the request's header does, and does not.** The page's request carries
  a header (`X-Nebula3d-Local`), without which the server opens no window and
  writes no demo (*Load volume…*, *Use demo* and the folder button). A page of
  another site that calls the server by its address (`127.0.0.1`,
  `localhost`) cannot add that header: the browser asks the server first
  (CORS), and the server allows it only to pages served from port 5173 of
  this computer, the development server's (whatever program serves them).
  The header does not stop a page that reaches the server under a name of its
  own pointed at this computer (DNS rebinding): the server does not check the
  `Host` header, for these requests or any other. Such a page could open the
  file window (only a file the user then picks is loaded) or write the demo,
  as it can make the server's other requests.
- **The link's name** is the file's own, `raw/<name>.nxs`. When the folder has a
  dataset or outputs of that name already, a number goes after it
  (`FeGe_300K_2.nxs`), so that two files of one name keep separate outputs and
  nothing the folder has changes; the page says which of these it was. Nothing
  goes before the name: a dataset's temperature is read from its name, and the
  link keeps the one the file's own name gives (or none). Where an older ΔPDF
  of a shorter name would be taken for every numbered name (a
  `processed/<start of the name>_delta_pdf.h5` from the old scripts), the link
  is `loaded_<name>.nxs`. Twenty names at most are tried; when none is free the
  load is refused, saying so. The same file loaded again is the same dataset.
- **To take a loaded volume off the list**, delete its link in `raw/` (and its
  outputs in `processed/`, by which it stays listed). When the volume itself is
  moved, its outputs can still be seen, but a run says that it is not there any
  more.
- **Where links cannot be made** (Windows without the right to make symbolic
  ones), a hard link is made instead, which needs the volume on the same disk;
  failing that the page says so. A volume is never copied.
- **Where no window can open**, the page says why: a server without a desktop,
  one started over SSH, or a page open on another computer than the server. Put
  the volume in a data folder's `raw/` there, and enter that folder. *Use demo*
  is refused to a page open on another computer too, since it writes about
  45 MB into the server's data folder.

When a data folder has volumes directly in it and none in its `raw/`, the line
under the folder's path says so.

The installed wheel bundles the built SPA, so `nebula3d-web` is the only command
needed. From a source checkout that has not been built yet, build the frontend
first (`make ui`, see [Development](#development)) — otherwise only the API is
served.

## In-browser run (GitHub Pages / Pyodide)

The hosted build runs the **real** `nebula3d` pipeline in the user's browser via
[Pyodide](https://pyodide.org) (CPython + numpy/scipy/h5py compiled to
WebAssembly). Users load **their own** data file; nothing is uploaded, nothing is
hosted — the privacy-preserving path to a public, fully-functional app.

- Hosted at **https://drthyang.com/nebula3d/** (`drthyang.github.io/nebula3d/`
  redirects there; published by `.github/workflows/pages.yml`, which is started
  by hand and refuses a commit of `main` whose CI has not passed: a merge does
  not publish, and a push that breaks tests, lint, types or the frontend build
  never reaches the live site).
- The pipeline ships as a data-free `nebula3d` wheel that the page micropip-installs
  at runtime (its content-addressed path `wheels/<sha256>/…` is resolved from
  `wheels/manifest.json`, both written by `scripts/build_web_wheel.py` — CI /
  `make web-wheel`). Pyodide runs in a dedicated Web Worker
  (`web/src/workers/pyodideWorker.ts`) so the UI never blocks; a boot-progress
  panel covers the ~15 MB WASM download (cached after first load). The boot
  loads only numpy, scipy and h5py — no matplotlib: nothing in the browser
  renders a figure.
- **A boot that fails** shows in the same panel on the Configure page: the step
  it stopped at, the reason (the file, and the HTTP status where the browser
  gives one) and **Try again**. When a file did not arrive the panel adds that a
  network or security filter may be blocking it; that is a possibility, not a
  diagnosis. It also points to the native version. Pyodide and micropip
  hide a file that did not arrive: a refused WebAssembly runtime, or one that
  breaks off halfway, leaves the boot waiting for ever, a refused package is
  only logged, and a refused wheel reads *File is not a zip file*. So the worker
  watches the boot's own requests (`web/src/workers/bootDownloads.ts`), and what
  Pyodide reads from their answers, and ends the boot at the first file that
  fails: an HTTP error, no answer, a web page in the file's place, or a body
  that breaks off. The requests and answers are passed on as they are: nothing
  is downloaded or held twice, and the runtime is still compiled as it arrives.
  Only a development build (`npm run dev:pyodide`) suggests `make web-wheel`
  when the wheel's manifest is not there. A failed boot stands: its worker is
  terminated, and the pages' queries get the failure back instead of booting
  again. **Try again**, **Load volume…**, **Use demo** and a run each boot once
  more, in a new worker (`ensureBooted` in `web/src/api/pyodideEngine.ts`). An
  engine that started and died later shows in the panel as *Compute engine
  stopped*. A download that stalls, before any answer or partway through the
  file, is not a failure the browser reports: the panel keeps waiting.
- **Parallel ring removal (legacy ring models).** The default `pooled` ring
  model fits the whole volume and runs serially in the pipeline worker. With the
  per-plane models (`patched`, `parametric`) the ring stage instead fans its
  independent per-plane fits out over a pool of slim Pyodide **ring
  workers** (`web/src/api/ringPool.ts` spawns them; each boots numpy/scipy + the
  wheel, no matplotlib — `nebula3d.visualization` imports lazily).  Plane
  buffers flow pipeline-worker ↔ ring-worker directly over `MessageChannel`
  ports (stage-epoch-tagged messages; no `SharedArrayBuffer`, no COOP/COEP
  needed on Pages).  Every plane runs the exact same
  `nebula3d._ringplane._process_ring_plane` the serial path runs, and result
  application is order-independent, so **parallel output is bit-identical to
  serial** (pinned by `tests/test_ring_parallel.py`); a dead worker's planes are
  recomputed in-process.  Pool size: `min(4, hardwareConcurrency − 2)`,
  overridable via localStorage `nebula3d.ringWorkers` (`"0"` disables).
  **Phones and tablets get no ring workers** (iOS, iPadOS, Android;
  `isMobileDevice` in `web/src/api/device.ts`). There, all of a page's
  workers share one content process, and the OS kills it once it crosses a
  memory limit far below a desktop's; Safari then silently reloads the page
  mid-run. Each ring worker is a whole second Pyodide + numpy/scipy (~0.45 GB
  resident), and WebKit reports `hardwareConcurrency` 4 on an iPhone, so the
  desktop rule added two of them. The ring stage runs serially in the pipeline
  worker instead, with bit-identical output. The localStorage setting still
  overrides.
- **float32 compute mode.** The browser always computes with float32 volume
  storage (`PipelineParams.precision="float32"`; native default stays float64):
  volume arrays and the FFT (float32→complex64) halve, while axes/UB, every
  |Q|-derived bin/band/threshold decision, all 1-D profile fits/solves, and
  every large reduction stay float64.  Validated against the float64 reference
  on three measured 401×401×301 volumes (48.4 M voxels each): ΔPDF
  normalised RMS ≤ 1e-5, consistency-r deltas ≤ 6e-10, at most 2 punch-mask
  voxels flipped out of 48.4 M, identical peak counts — and ~15–25 % faster
  (`tests/test_float32_equivalence.py` gates it; a `"precision"` key in the run
  params JSON pins either mode for A/B validation).
- **Native and browser parity.** `tests/test_native_browser_parity.py` runs a
  synthetic volume (the validation's dev case with powder rings and a shell
  of the crystal's own, 121³) through the native engine (float64, low-memory
  off, the server's parameters and endpoints) and through `nebula3d.webbridge`
  as the Pyodide worker drives it (float32, low-memory on, `run_async`), and
  pins which verdicts must agree. *Equal*: every log line's words, and its
  numbers to the digit printed (the lines are identical: the flatten's
  summary no longer prints a constant fit's zero R² as `-0.000`, as the
  browser did); the ring decision (the shells found, the ones confirmed as
  powder rings and the crystal's kept, the share removed); the punch (the
  same peaks at the same nodes, the same voxels punched); the ΔPDF's grid,
  window, provenance and strongest features; the consistency view's
  settings. *To float32 rounding*: the cleaned volumes (normalised RMS 3e-8),
  the ΔPDF (1.5e-7), the peaks' intensities (1.4e-7), the back-FFT r and RMS
  (4e-10). *Allowed to differ*: the round trip against the data's even part
  (1e-14 natively, about 6e-6 in float32, both sound), and the ring test's
  measurements per direction, which the low-memory mode samples more thinly.

  **Known limit: a ring near the ring test's `min_snr`.** In low-memory mode
  the ring test reads at most an eighth of the volume's voxels for the shells
  (`ring_isotropy.shell_isotropy`), so its medians per direction are noisier
  and a confirmed ring's signal-to-noise drops by up to about 2.6× (on the
  161³ demo 103 → 48 at 3.09 Å⁻¹ and 7.0 → 3.8 at 6.94 Å⁻¹, against the
  rule's 3; their isotropy moved by up to 0.27). A ring near `min_snr` can be
  confirmed natively and left in the browser. The decisions agreed on every
  dev case and the demo at 121³ and 161³; a ring planted just above the
  threshold shows the limit (`test_a_ring_just_above_min_snr_is_confirmed_in_both_runtimes`,
  a strict expected failure that fails the run once a fix lifts it): the
  native engine confirms it at a signal-to-noise of 3.8, while the browser,
  reading about a third of that shell's voxels, measures 2.1 and keeps it,
  counted among the crystal's own shells. float32 plays no part in it: the
  native engine in low-memory mode measures what the browser does. The
  validation is unaffected, since its live runs use the native server.
  Whether the browser should sample more, at a memory cost, is a question for
  the user after v1.
- **WebGPU ΔPDF.** When WebGPU is available, the ΔPDF forward FFT and the
  back-FFT consistency inverse run on the GPU (`web/src/gpu/` — a mixed
  radix-2/3/4/5 Stockham line kernel with CPU-precomputed twiddles; index math
  CI-pinned to numpy fixtures).  The complex intermediates — the largest
  contiguous allocations in the pipeline — then never touch the wasm heap.
  Stage log lines show `[WebGPU]`; the ΔPDF `transform_config` carries an
  `fft=webgpu-f32-p5` token so CPU- and GPU-computed caches never masquerade as
  each other.  Any GPU refusal (no adapter, limits too low, device lost)
  silently falls back to the scipy path — the run never fails because of the
  GPU.
- **Memory ceiling.** Pyodide's 32-bit-WASM heap tops out at 4 GB (Pyodide
  ≥ 0.27; there is no wasm64 Pyodide build), so the whole reduction has to fit
  in that heap. The browser bridge turns on a **low-memory mode**
  (`RunPolicy.browser()`, see `nebula3d.run_policy`) that trades a little
  recompute for a smaller peak (broadcast |Q| grids, per-plane ring
  coordinates, in-place flatten, dropped sigma before the FFTs), plus streaming
  consistency metrics and per-plane deapodization that replaced the old
  whole-volume temporaries at the peak stage. The sidebar's
  [memory bar](#memory-bar) shows the heap's high-water mark against this
  ceiling as a session goes.

  Measured as the WASM heap's high-water mark under Pyodide 0.27.7 (float32,
  low-memory; it includes the runtime and allocator fragmentation), a full run
  peaks at 2.9 GiB on a fully measured 79.5 M-voxel volume, 2.8 GiB on a
  64.5 M-voxel TOPAZ volume that is mostly unmeasured, and 2.1 GiB on a
  measured 48.4 M-voxel volume. The admission gate (`nebula3d.webbridge.inspect_input`,
  metadata-only so it can't OOM) budgets 40 B/voxel against 3.2 GB → volumes
  up to **~80 M voxels** are admitted (e.g. 401×401×401 = 64.5 M voxels ≈
  2.6 GB estimated peak; 501³ = 125.8 M is still refused with a message
  pointing to the native build). Every stage computes |Q| per plane or per
  16-plane slab: a full float64 |Q| grid with its temporaries costs ~25–40
  B/voxel more, which ran that TOPAZ volume out of memory
  (`tests/test_memory_peaks.py` guards the four stages that built one).
  The symmetry average (stage 0, off by default) averages in place, a slab of
  H planes at a time, touching only each slab's orbit representatives and
  their images: it holds the volume and about 50 MB of slab-sized temporaries
  at most (int32 indices under wasm32), far below the later stages' peaks, so
  the gate is unchanged (`tests/test_memory_peaks.py` guards it too).

  **Working files.** A run's stage outputs and its ΔPDF live in Pyodide's
  in-memory filesystem (MEMFS), in the tab's memory but outside the WASM heap
  the gate budgets. The browser's policy (`RunPolicy.browser()`) stores their
  `signal` and `errors_squared` with h5py's LZF filter and the byte shuffle:
  written several times faster than gzip, which took a large part of a run's
  time between the stages, and a little larger. On the demo the five files
  take 42 B/voxel against 30 with gzip and 73 with no filter (written natively,
  sizes only). The values are the same bits whichever filter stores them.
  Only h5py reads LZF, and only the package's h5py reads these files: the one
  file the browser hands out, the Consistency page's **Download ΔPDF**, is
  written with gzip, which Mantid and every HDF5 reader decode. The desktop
  gate counts the heap only, so it admits the same volumes as with gzip files;
  the tab holds the files' extra size besides, of the order of 1 GB at the
  gate's ceiling on the demo's sizes. Noisier data may cost a few B/voxel
  more per file than the demo (not measured on real data).

  **Phones and tablets get a smaller, tab-wide gate: ~5 M voxels** (≈ 171³;
  the 161³ demo is 4.2 M). There every worker shares one content process that
  the OS kills at a memory limit far below 4 GB, and the browser then reloads
  the page, losing the run. So the budget covers the whole tab, not just the
  pipeline's heap: ~0.55 GB of runtime + numpy/scipy/h5py (resident before any
  data) plus 150 B/voxel against 1.3 GB. The 150 B/voxel is the ~125 B/voxel a
  full demo run measured with gzip working files (heap high-water mark, MEMFS
  input and stage outputs, JS slices) plus room for a Mantid input's float64
  signal and errors (~15 B/voxel). The LZF working files add ~12 B/voxel to
  the demo's run (~138 B/voxel, estimated from the files' sizes), which leaves
  ~12 B/voxel of that room: a Mantid input at the ceiling is then estimated at
  about 1% over the 1.3 GB, itself a target with margin rather than a
  device-verified limit. (Files with no filter would add ~45 B/voxel and put
  the demo itself over the 150.) The page
  detects the device (`web/src/api/device.ts`; only the main thread can tell
  iPadOS from a Mac) and passes it in the worker's boot message to
  `webbridge.setup(mobile=…)`. A larger file is refused with a message that
  points to a desktop browser (up to ~80 M voxels) or the native build, and
  the console shows its [run-it-locally card](#run-it-locally-card).

  (The default Bragg backfill, `backfill_bragg` with `method="laplace"`, costs
  ~10 B/voxel more than the connected-component / `ndimage` `local` fill
  (~25 B/voxel transient, vs ~41 for the former `q_shell` default) on a measured
  401×401×301 volume, and its sparse solve runs in
  batches of at most 2 M unknowns (`LAPLACE_MAX_UNKNOWNS`), so it stays
  bounded however much of the
  volume is masked — a single masked region larger than that is an unmeasured
  coverage gap and gets the `local` fill, noted in the run log. The direct-beam
  fill applies the same cap to its region's bounding box: unmeasured coverage
  that reaches the origin is not a beam, and gets the generic fill.)

  The run log counts the measured voxels replaced around the direct-beam
  hole. The band extends 0.05 Å⁻¹ in Q and includes at least the next voxel
  across each face, plus symmetry equivalents on symmetrised data.

Local dev for this build: `cd web && npm run dev:pyodide` (loads `.env.pages`,
base `/`).

### Demo volume

**Use demo** (Configure → Data) loads a synthetic volume built by
`nebula3d.demo.demo_volume` (called from `webbridge.make_demo_input`; in the
native console from `server/loaded.py`, see below). It is
named `synthetic_rocksalt` so it can never pass for measured data. The volume is
a simulated rock-salt-type crystal (cubic, a = 4.2 Å, FCC lattice) on a 161³
grid over ±4 r.l.u. (step 0.05 r.l.u. = 0.075 Å⁻¹, 4.2 M voxels), generated
float32. Its file, like every one NEBULA3D writes, is the Mantid layout, float64
on disk (~7 B/voxel compressed, against ~6 for the former float32 file). The
full chain runs in about 5 s in the browser (Apple-silicon Mac,
WebGPU). Generating it peaks at `data` + `sigma` plus one slab (~76 MB; the
noise is drawn one H plane at a time, in place), below the punch and backfill
stages' ~150 MB, so the demo never sets the WASM heap's high-water mark. Every stage
has something to act on, on the intensity scale of a normalised Mantid volume:

| Component | In reciprocal space | In the 3D-ΔPDF |
| --- | --- | --- |
| Bragg peaks | FCC nodes only (all-even / all-odd, the odd ones at 40 %), \|Q\|-dependent resolution | removed by the punch |
| Chemical short-range order (Krivoglaz–Clapp–Moss, V2/V1 = 0.3) | broad maxima at (1 ½ 0), joined along ⟨100⟩ | alternating shells: negative at ⟨½ ½ 0⟩a, positive at ⟨1 ½ ½⟩a and ⟨2 0 0⟩a |
| Thermal diffuse (nearest-neighbour FCC, Q·D⁻¹·Q) | halos at every node growing as \|Q\|², streaks along ⟨110⟩ | short-range displacement correlations |
| 2-D order in the (001) layers | rods along L at (h+½, k+½) | a checkerboard confined to the z = 0 plane |
| Radial background, incident beam, Al can rings (textured), counting noise | removed by flatten, punch, ring removal | — |

With the default parameters the punch finds only FCC nodes (never the diffuse),
and the ΔPDF reproduces the ground truth of the planted diffuse (the model run
through the same punch and fill) with a correlation of 0.91; the values at the
neighbour vectors agree in sign and to within ~20 % in relative size
(`tests/test_demo.py` pins the signs).
`demo_volume(components=(...), noise=False)` returns any single component, and
the native console's **Use demo** writes the whole volume, in float64, to
`raw/synthetic_rocksalt.nxs` in the data folder (about 45 MB), once: pressed
again it selects the one that is there: the file says it is the demo (a
`nebula3d_demo` attribute). Another file of that name in `raw/`, a volume loaded
or copied there, is never taken for it: *Use demo* then says what the file is
and loads nothing. Nor is it written when `processed/` has outputs it would be
listed with (an earlier run's under its name, or an older short-named ΔPDF
whose name begins its own): *Use demo* names those files and loads nothing,
as *Load volume…* takes no such name. The demo keeps its one name, by which
*Use demo* finds it again. The button's tooltip and the line under it say so. Its outputs go to `processed/` like any dataset's; delete both to be
rid of it.

### Import from the NeXus Viewer

The [NeXus Viewer](https://drthyang.com/neutron-nexus-viewer/) symmetrizes
and masks Mantid volumes, which this pipeline expects as input. Its **Open in
NEBULA3D** button opens this app in a new tab as
`?import=nexus-viewer&id=<uuid>&from=<viewer origin>`, builds the volume as a
Mantid MDHistoWorkspace file the way this app writes one (padded symmetric
about Q = 0, σ in `errors_squared`, and a `nebula3d` group with the exact axes
and UB, its `sigma` provenance and the viewer's attributes: `source_file`,
`symmetry`, `symmetry_ops`, …) and sends it. Its older exports, in the legacy
layout (`/entry/{data, mask, sigma, h_axis, k_axis, l_axis, ub_matrix}`,
attributes on `/entry`), still load. Without σ from the viewer, σ is √|I|: on normalized
values the punch's significance test then depends on the arbitrary intensity
scale, and the console says so where NEBULA Pilot reads it (`describe_dataset`,
the punch's log line and its assessment):

1. this app → viewer: `nebula3d-import-ready`, repeated each second until the file arrives;
2. viewer → this app, while it builds the file: `nebula3d-import-progress` with a stage
   `label` (*Symmetrizing*, *Writing HDF5*) and an overall `fraction` (0–1), shown as a
   bar in the waiting banner. Optional: an older viewer sends none;
3. viewer → this app: `nebula3d-import` with the `File`, schema `nexus-viewer/1` and
   provenance `meta` (source file, symmetry, mask), or `nebula3d-import-cancel`;
4. this app loads it like **Load volume…** (the banner shows the in-browser engine's
   start-up if it is still booting; an engine that failed to start is tried
   once more), selects it as the dataset, clears the
   parameters from the address bar and answers `nebula3d-import-loaded` (or
   `nebula3d-import-error`), which the viewer shows next to its button.

When the viewer has this app's origin (both on `drthyang.com`), it opens
the tab with `noopener` and the messages go over the `BroadcastChannel`
`nebula3d-import:<id>`. Keep it that way: same-site tabs that hold a window
reference to each other share one renderer process and main thread. With the
old link, reloading, closing or crashing the viewer could also end a pipeline
run here. A viewer on another origin (a local dev server) needs the window
reference, so this app also listens on `window.opener` at the `from` origin.
`from` must be this app's origin, the site's (`https://drthyang.com`, or
`https://drthyang.github.io`, which redirects there), or (in
`npm run dev*` only) localhost. The viewer opens this app on its own origin; a
viewer that opened the old address got a tab redirected to `drthyang.com` and
hung until it took replies from there too (the viewer's
`js/nebula3d-link.js`). The engine starts booting as soon as the page
opens, while the viewer is still building the file. `web/src/api/importHandoff.ts` implements the
protocol (tests in `web/src/api/__tests__/importHandoff.test.ts`) and
`web/src/components/ViewerImportBanner.tsx` shows the progress. The native API
build answers with an error: import needs the in-browser engine.

## What it does

A single-page console with a left sidebar. The dataset is switched once from a
picker at the top of the sidebar; every view reads it from there (no per-view
dataset pickers). Most views replace a standalone `examples/explore_*.py` viewer:

| View | Replaces | What |
| --- | --- | --- |
| **Configure / Run pipeline** | `run_pipeline.py` | Pick a dataset, check the input in the preview and tune the key parameters per stage — ring removal (the *Model*, pooled 3D sectors by default; azimuthal patches and Fourier order for the per-plane models), punch (the *Footprint*: own width by default, tail-following, profile-matched or an ellipsoid in the spherical ρ/θ/φ or reciprocal a*/b*/c* frame), backfill, background correction (the `flatten` stage: the radial background subtracted), ΔPDF, consistency — then run all stages with a live stepper and log. The page is three cards: *Data* (*Load volume…* and *Use demo*, natively the folder too, the dataset, the outputs on disk and *Run pipeline*), the **Preview** and the **3D-ΔPDF Workflow**. The preview shows the raw volume (the ring-removed one when there is no raw file) on its three planes, a\*–b\*, a\*–c\* and b\*–c\* — side by side, each with its cut slider under it, when the card is at least 1100 px wide (a 1440 px window or wider with NEBULA Pilot's dock folded; each view is then about 350 px square or more, `components/previewLayout.ts`), and one at a time in tabs on a narrower card (arrow keys move between them; the browser remembers the tab) — with the punch drawn over them: the Bragg footprint's resolution floor, with its margin, at each node of the punch cell, the direct beam at the origin, an example search punch off the lattice, and the ΔPDF's \|Q\| band. It is a slice view of the [viewer workspace](#viewer-workspace), with its header (*Box zoom*, gesture card, *HKL grid* — the integer-h, k, l lines, one setting with the other pages' grid switch —, and in tabs the cut), zoom and pan, display bar and hover readout; each plane keeps its own zoom, in either layout. The workflow card has one section per stage, in the order they run, each with the same head — number, title, one plain line saying what the stage does, the details behind **?**, and *Enable stage* — and the stage's less-used settings folded under *Advanced* (closed at first, remembered by the browser; closed, it counts the settings in it that differ from their defaults). When NEBULA Pilot changes a setting (`update_settings`, or the settings a tuning run keeps), the fold that holds it opens, for the visit only, and the changed field flashes twice; the user's own edits and a restored session never open a fold (`state/agentEdits.ts`). The first section, stage 0, is the optional **symmetry average**, off by default: it averages the raw volume over the sample's Laue class before the ring removal, by the NeXus Viewer's rules, so coverage gaps fill from their symmetry equivalents ([symmetry_average.md](algorithms/symmetry_average.md)). Its *Laue class* lists the viewer's presets (-1 to m-3m, trigonal and hexagonal classes on hexagonal axes) or takes *Custom generators* in the viewer's syntax (`h+k,-h,l; -h,-k,-l`, real-space `x-y,x,z` too), and the line under it says what the run will do, read as the backend reads it (`state/laue.ts`, a port of the viewer's group code): "24 operations, pooled with equal weight. Metric (UB) kept to 0.00%", or why the run will refuse (no class, operations that do not map the grid onto itself, or that change the cell's metric by more than 2 %). A volume that declares a symmetry (a NeXus Viewer export) is symmetrized already, and the line says the stage passes it through (*Average again*, under *Advanced*, averages it once more). *Proceed despite the metric change*, under *Advanced* too, lets the run average over operations that change the metric by more than 2 %: the line turns amber and says so, and the run records the warning in its log (a ⚠ line, and the stage's summary on the Execution page) and in the stage's output. A class declared *for* the volume, by the viewer's symmetrized export beside it or a regrid's record (the volume meta's `declared_for`), is offered with **Use it**; the group's operations are folded under the line. Which class the sample has is the user's to set: NEBULA Pilot reads these settings (`configure_settings`) but `update_settings` refuses them and suggests a class instead. The section has three boxes. **Raw input** holds *Edge trim*, 0 to 3 voxel layers (1 by default), the NeXus Viewer's edge erosion rule for rule: measured voxels within that many voxels of unmeasured space (masked, or NaN) are dropped, the box's faces no edge; it applies to the raw input whether or not the symmetry average is on, so the box stays bright when the stage is off, and the run sends it as `edge_trim` when it is not 1 ([the edge trim](algorithms/inpainting.md)). **Laue class** holds the picker above. **Which class: the evidence** holds **Compare Laue classes**: it compares every Laue class the cell's metric allows by R_int, on every measured voxel and on the diffuse (the punch cell's Bragg nodes masked), with the run's edge trim, punch cell and footprint and the form's custom class ([laue_compare.md](algorithms/laue_compare.md)), with a progress bar (natively the page polls the request's token; in the browser the worker posts the progress). Then a table: *Class*, *Ops*, *R_int all*, *R_int diffuse* (each with its ratio to the noise floor, "1.00× noise", or how far it rose and against which subgroup) and *Orbits* compared; each class is indented by the chain of its candidate subgroups (the tooltip names the maximal ones); the suggested row is green, with *Suggested* and the reason above the table; a diffuse cell carries ⚠ when only the full reading supports the class, under an amber line saying the diffuse supports less than every voxel; a muted row gives whole \|Q\| shells (no symmetry) for reference, and the refused classes follow, greyed, with why (the metric, or the grid). One click on a row (or its class name, from the keyboard) sets the *Laue class*; the user runs it. R_int has one plain line by the button and its definition, the noise floor, the rule and its limits behind **?**. A result read with other settings says so; the last result of each dataset stays for the session (`components/LaueCompare.tsx`, `state/laueCompare.ts`). At 390 px the table fits the card (a scroll box as the fallback). With the stage on, the punch's modulation note takes the stage's group, and the outputs on disk show *Symmetrized* after *Raw*. The ring removal's **?** gives the selected model's formula and what each term is, with the form's values in it. The punch's settings are four boxes: *Detection*, *Sample* (the punch cell and the modulation), *Bragg footprint* and *Direct beam*; the \|Q\| band is set in the 3D-ΔPDF section (`pages/configSections.ts` lists which settings each section shows and folds away). Under the punch's *Advanced*, *Tail sweep* (Auto, the default; Off; On) and *Follow a turned UB* (an option, off by default) act on a UB turned in the reduction; after a run that found a significant turn, a line under them says what the punch read, the evidence behind **?**, and the preview draws the last run's swept voxels in magenta ([turned_ub.md](algorithms/turned_ub.md)). Existing outputs are skipped unless *force* is on. A stage's *Enable stage* switch turns it off: the run sends the switch (`params.rings_enabled`, `punch_enabled`, `backfill_enabled`; the background correction's `flatten_enabled`; the symmetry average's, off by default, only when on: `symmetry_average_enabled` with `symmetry_average_laue`, `symmetry_average_reaverage` and `symmetry_average_allow_metric_change`), the stage is not run, and the stage after it reads what came before it, never an output an earlier run left, whose file stays as it was (see [the complete pipeline](pipeline.md#the-complete-pipeline)). With *force* off, the stages after it keep the outputs that exist. A run from a stage (a NEBULA Pilot rerun, a *Run* card, *Run from ΔPDF*) first makes again any stage before it whose output is missing or stale, as the stage track marks it, with every stage after that one, and reuses it otherwise; with the symmetry average on, that includes the average. The punch's *Modulation k*, *Form*, *Order m* and *± width* declare the sample's modulation, a fact about the sample that the off-lattice search leaves alone; the note under them is the backend's description of what they protect ([modulation.md](modulation.md#the-console-and-nebula-pilot)). The form is remembered per dataset in the browser, with the selected dataset: another temperature of the same sample starts from the form as it stands, another sample from the defaults (`state/configMemory.ts`). **Close volume** unloads the volume and starts fresh (the files on disk stay); it also clears the Pilot's highlights. **Save session** writes the analysis to a file (`*.nebula-session.json`, `state/session.ts`): the dataset and its raw file (name, size, date), the form, the stage outputs present (and when each was written), the last run (its stages, settings and log), the NEBULA Pilot conversation and the regions it marked, the structure overlay and the version. **Restore session…** (it asks first when it would replace a conversation or a run's log) brings it back on its dataset (in another browser too) and lists the outputs that are no longer there or were written again since, with **Recompute them**, which runs those stages with the settings of the last run when it made them (otherwise with the restored form, and says so); it is not offered when the raw file is not the session's (another size), and warns when the file is dated otherwise or the version differs. The pipeline is deterministic, so with the same input and settings they come back the same (bit-identical in the native console on the demo; the browser build computes in float32). The volumes themselves are not in the file. When a run stops because the measured coverage leaves the 3D-ΔPDF's window no room around Q = 0 (the backend's `WindowSupportError`, typically a volume that is not symmetrized), the Execution page's banner offers **Symmetrize here**: it switches the symmetry average on with the class already chosen, else the one declared for the volume, turns *Force* on (every stage after it reads its output) and opens the Configure page on the stage, its *Laue class* flashing; the user picks a class when none was found, and runs. Default landing view. |
| **Reciprocal cleanup** | — | One view per HKLVolume stage (raw / symmetrized, when the symmetry average made one / ring-removed / punched / backfilled / background-corrected) on one H/K/L plane and cut, in the [viewer workspace](#viewer-workspace). All views share **one colour range**, set from a reference stage (the output stage by default, or *Each view* to scale each stage on its own), and one linked zoom and crosshair; hovering reads every stage's value at the same (K, L). The cut readout is an **editable box** — type `0.3333` and it snaps to the nearest plane. Where the ring removal's phase match named the phase of the extra powder rings, one line under the views says it, the result first ("Extra powder rings: likely Bi (5 of 6 rings matched, scale −0.3 %)"), and its **?** the evidence: the lines matched, those hidden under another ring or missing, the rings left unmatched, the other candidates ([algorithms/powder_phases.md](algorithms/powder_phases.md)). |
| **Bragg profile** | — | Width diagnostics of the punch's fitted Bragg peaks. A **summary row** counts the peaks and their classes; picking a class dims the other peaks on the plot and lists only its own in the table. The plot **Peak width against \|Q\|** shows each peak's measured width (a half-width at 2.5 σ of the peak's core; 2.5 is the punch's default multiple, labelled *default* because the record does not hold the run's own; it is a scatter of what was measured, not an instrument's resolution function), one panel per width axis (ρ along Q, θ across Q toward c\*, φ across Q around c\* for the spherical punch; for a punch on the reciprocal axes, the peak's extent along h, k and l: the recorded r.l.u. half-width × the length of a\*, b\* or c\*, for the measured width and the punch ellipsoid alike, headed *extent along* with a **?**, because that record holds no covariance and these are not widths along orthogonal directions on an oblique cell) on a shared \|Q\| axis (each panel 0.4 of the plot's width high, 170–240 px), linear or log, with the widths' histogram in each panel's right margin, the half-voxel floor (half a voxel along each axis from the volume's grid, as the punch tests it, checked against every flag of the record, `components/braggFloor.ts`: per peak along ρ, θ, φ for a spherical record, drawn as its lowest and highest over the peaks where the voxels are not equally long; ½ · step · the axis's reciprocal length for a record on the reciprocal axes, whose own Å⁻¹ figures the page does not read (they are along Cartesian axes, and the measured ones lose the finite widths of a peak that has one width of zero); where the grid is not known or a flag disagrees, an estimate read off the record, midway between the widest width flagged resolution-limited and the narrowest not flagged, and labelled so), the **trend**, and the multiple of the trend (1.5×, 2× or 3×, set on the plot; 2× to start) above which a width counts as broader. The trend is a straight line through the 25th percentile of the measured widths in each bin of \|Q\| (a Theil–Sen line through up to 12 bins of equal count), level beyond the first and last bin: it follows the narrower peaks, so a second, broader population of peaks does not pull it between the two. The plot's legend lists only what is drawn (the trend and its multiple, the floor, the ticks, the bars). The three axis colours (pale green, yellow, olive; each at least 10 ΔE00 from the others and from every other mark on the page under normal vision and simulated protanopia, deuteranopia and tritanopia, `components/__tests__/braggColours.test.ts`) mean the axes alone on this page: a class is a grey or red mark, amber is a warning, blue the selection. Each peak has one class: *no width recorded* (the punch measured none and the record does not say why, so the page states no cause for a peak; the usual ones are behind **?**: a core under 3 voxels, or the punch's noise test, which a weak peak fails and so does a strong, broad one that fills the fit window; a tick on the \|Q\| axis; NEBULA Pilot's `bragg_peaks` tool keeps its own words for the same record); else *broader than trend* (a measured width over the multiple × the trend at its \|Q\|); else *resolution-limited* (a width under the half-voxel floor: a grey ring); else *as the trend*. A width under the floor is never printed as a number: it reads *under 0.038* (the floor, rounded up so the bound holds; `<0.038` in the table; *at the floor* where the floor is not known or is an estimate the width is not under) and its ratio to the trend reads —. One line under the classes says what they compare; the detail is behind **?**. The **peak table** lists every peak (only the rows in view are drawn): click a header to sort, type the start of an hkl in *find h k l*, and with the list focused step with ↑ ↓, Page Up / Down, Home and End. The **peak panel** gives, for the selected peak, one sentence on where its widths stand against the trend, then its \|Q\|, intensity and significance, ‹ › to step in the table's order, and per axis the measured width and measured ÷ trend; **More** (closed at first) holds the background, the footprint, which pass found it, and per axis the *punch ellipsoid* and the trend at its \|Q\|. The punch ellipsoid row is the ellipsoid's half-width along each axis as recorded, which is not the hole as cut; the row's second line, the slices' legend and their tooltips say what it is to the hole, by the peak's fit kind (the *Footprint* fact; `components/braggPeakFacts.ts punchWording`, after `BraggRemover._final_punch`). A learned footprint (*own*, *profile*; the *own* and *profile-matched* footprints of the Configure page) is punched as recorded, so the row reads *before the H guard*: along H, and along H's symmetry images when a symmetry is declared, the hole of a peak on a node is trimmed to ±0.12 r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it). For a run whose record names the Tail-following footprint (*tail*) the row and the legend read *before any H guard*, and their tooltips say instead that the H guard was off unless a modulation was declared; for a peak of such a run that fell back to the ellipsoid they say that its hole was cut from the ellipsoid, and never that the guard trimmed it (`components/braggPeakFacts.ts guardNote`). The *ellipsoid* footprint's fitted peaks (*tilted*) and any peak with no fit of its own (*spherical*, *axis_aligned*) are cut from the recorded ellipsoid enlarged by the intensity scaling, the φ-tail and the margin, as far as the run set them, and then trimmed by the H guard. None of the three can shrink it (the scaling's factor is at least 1, the φ-tail and the margin at least 0) and the record holds none of them, so the row reads *as recorded: the hole is this or larger*; with the default margin (0.02 Å⁻¹) it is larger. A fit kind the page does not know (an older record) reads *as recorded* and claims neither. A field the record does not hold keeps its row and reads *not recorded*; the width rows of a peak whose width could not be measured read *no width recorded* (`components/braggPeakFacts.ts`). The page opens on the most significant peak with three real widths (each measured, above zero and off the floor) that is whole inside the volume (its punch ellipsoid clear of the volume's faces); failing that, the most significant with some width inside the volume, then with three real widths, then with some width, then of all. Peaks at lattice nodes are tried first, by these steps, and a search entry elsewhere only when the record has no node peak; a peak with no significance ranks by its intensity after those that have one (`components/braggPopulation.ts defaultPeak`). A peak stays selected when a filter changes. The panel also shows the peak's intensity in three slices through its centre (a\*·b\*, a\*·c\*, b\*·c\*), each headed by its fixed index (*L = −3*) with its two axes named on it, and with up to three ellipses, of which the legend lists those drawn on the slices in sight (not a failed slice's, nor a hidden one's in the one-view layout): the punch ellipsoid's section (as recorded, so not the hole as cut: the legend reads *punch ellipsoid, before the H guard* or *punch ellipsoid, as recorded: the hole is this or larger* by the peak's fit kind, as the peak panel's row does), the measured widths (where both of the slice's widths are above zero) and the half-voxel floor (half a step along H, K and L, or an estimate from the record's resolution-limited flags where the grid is not known; drawn only for a record on the reciprocal axes: a spherical record's flags are ρ, θ and φ's and give no floor along H, K or L, so its slices draw none and the legend leaves it out) and, in the spherical frame, an arrow along Q. The three tiles are one linked view about the peak, zoomed and panned as in the [viewer workspace](#viewer-workspace): zooming or panning one moves the other two through the same hkl point. They open (and reset, by double-click, 0 or a view's *Reset zoom*) at 8× the peak's widest fitted width (0.25–1.2 r.l.u., so the peak's surroundings are in view) and zoom out to 10× that; the ellipses are drawn with the slices' own pixel mapping, so they stay on the data at any zoom. The page has the workspace header: *HKL grid* draws integer h, k, l, *Integer HKL only* filters the peaks, the layout switch shows the three slices as a grid, one large with two thumbnails, or one alone; the display bar sets their one colour range. A click (or tap) on a recorded peak in one of the three slices opens its **card** beside the click: hkl and class, the sentence on its widths, its centre, \|Q\|, intensity, significance, background, footprint and which pass found it, and per axis the measured width, measured ÷ trend and the punch ellipsoid (worded by the peak's fit kind, as above); the record holds no fit-quality number, so the card has no such row. The peaks that can be clicked are those whose punch hole cuts the slice's plane (the centre within its own punch radius of the cut, at least half a voxel); a click hits inside the peak's punch ellipse and never less than 10 px from its centre (22 px for a finger), the nearest centre wins, and peaks whose centres are within 6 px are listed in the card, each with its exact centre and \|Q\|, to pick from. The card is placed clear of the click wherever the window allows: beside it, else below or above it, else in the taller strip above or below, made shorter and scrolling inside. Over such a peak the pointer is a hand and a thin ring outlines the area that responds, that of the peak a click there would open (its ellipse joined with the 10 px circle). *Show this peak* makes it the page's peak and moves focus to the peak panel. With *Box zoom* armed the press is the box's and no card opens; Shift-drag, middle-drag, the wheel and double-click are as on every view. On a focused slice Enter opens the card of the peak nearest the centre of the view; Esc closes the card and returns focus to the slice, and a click on empty space, a zoom, a pan or a scroll closes it too, for good: resetting the view does not bring it back (`components/braggHit.ts`, `components/BraggPeakCard.tsx`; `ViewFrame`'s click callback is off on the other pages). The gesture card has a *Peak card* row on this page. The plot and the table are on the left and the peak panel on the right, where it stays in view while the left scrolls (one column on a narrow page: plot, peak, table). A *UB turn* line under the summary says what the punch read of a UB turned in the reduction (details behind **?**) when it found a turn; otherwise the line is under **Run details**, the closed line at the page's foot that also holds the median widths, the \|Q\| range, the source, the punch's settings, the floor, the lattice and the grid. The voxels its tail sweep added show in magenta on the three slices ([turned_ub.md](algorithms/turned_ub.md)). |
| **3D-ΔPDF** | `explore_delta_pdf_ortho.py` | Three real-space orthoslices (x_H–y_K, x_H–z_L, y_K–z_L) in the [viewer workspace](#viewer-workspace), each with its own cut slider, one shared ± colour range, a gray dashed unit-cell overlay and an optional [structure overlay](#structure-overlay) of interatomic vectors. Views open at ±40 Å. A file [without a unit cell](#files-without-a-unit-cell) is shown in units of a, b, c. Hovering a view reads the ΔPDF, and the pair vectors under the pointer, with the ΔPDF at each in σ, with the structure on. |
| **Multi-volume** _(hidden since 0.3.0)_ | `explore_delta_pdf_multi.py` | Related ΔPDF files × the three planes as a square grid across the page, under the workspace header, sharing the cuts and one ± colour range (Auto as on 3D-ΔPDF, pooled over the files' centre sections). Each plane has one view shared by every file, zoomed and panned as in the [viewer workspace](#viewer-workspace), so the files are always compared at the same scale; views open at ±40 Å. Component retained; unrouted from the sidebar for now. |
| **Q–R Band Transform** | `delta_pdf_consistency.py` | Back-FFT check: inverse-transforms the ΔPDF to reciprocal space and shows **data, ΔPDF, back-FFT and residual** as four views (focus layout, data large, by default), with agreement metrics (Pearson r, normalised RMS) in the header. Data, back-FFT and residual share one plane, cut, colour range and view; the residual has its own ± range on a diverging map. The ΔPDF plane follows the Q plane (H ↔ x, K ↔ y, L ↔ z) while *Link orientation* is on. **\|Q\|** and real-space **\|R\|** bands, each with its own *Apply* in the view footer, isolate which ranges support a signal; applying a band keeps both cuts. The \|Q\| band is drawn as its true contour on the r.l.u. axes: a circle for an orthogonal cell, a tilted ellipse (centred off the origin where the cut axis is not normal to the plane) for any other. The round trip transforms what the run transformed, as the run did: the volume the run's ΔPDF was made from, with its window, σ, shape and support, padding and subtractions, which the ΔPDF records (`source_file`, `transform_config`), over the full grid (a run's crop is not applied, so a cropped run's ΔPDF differs from the page's) and the band applied here. The page is offered for every dataset whose ΔPDF's input is in the data folder's raw or processed place, or that has a flattened or backfilled volume. A raw input (every cleanup stage off) first loses the voxels at the edge of its measured region, as in the run; the header says so when the page cannot tell which ones the run left out, or when the input is newer than the ΔPDF. Without a unit cell the window uses the run's declared symmetry operations, and the header says if the recorded operations differ or cannot be read. With or without a unit cell, the header asks you to run the 3D-ΔPDF again when the saved file needs a newer transform. The page opens at the \|Q\| band the run's ΔPDF records, so the \|Q\| min and max contours are the analysis's and the round trip and its metrics cover that band; a run without a band opens at the full range, its outer contour at the data's own \|Q\| max. A re-run with another band moves the page to it. Without a record to follow it falls back: to the package defaults when the ΔPDF records no transform (none on disk, or one written before the record), and to the flattened volume, else the backfilled one, when no record names its input or that file is gone. The header says which, and why: "the run's window: hann", or "the default window, gaussian σ 0.4: no ΔPDF on disk for this dataset; the view falls back to …". A band applied here changes this page's round trip only. A row under the header shows the \|Q\| band the pipeline's ΔPDF is made with: **Use in pipeline** sets Configure's ΔPDF \|Q\| band to the one applied here, the ΔPDF turns stale, and **Run from ΔPDF** remakes the one ΔPDF that the 3D-ΔPDF page, this page and the Pilot all read. The change is listed in the Pilot's Changes as yours, with **Undo**. The \|R\| band stays on this page (the pipeline has no step that masks the ΔPDF after the transform); *Save ΔPDF* is unchanged. |
| **Figure production** | — (new) | One slice of one volume (a stage or the 3D-ΔPDF) as a figure for a paper, laid out after [MOTIF](https://github.com/drthyang/motif): its plane and position, colormap, saturation, colour range, colour bar, grid, axes, lettering and size on paper, saved as SVG, PDF or PNG. See [Figure production](#figure-production). |
| **NEBULA Pilot** | — (new) | A column docked beside every page, which the page reflows beside, never over it: drag its edge to resize it, or collapse it to a slim rail (opened from the sidebar or the rail). In a window under 1000 px wide (800 px in landscape) it is a bottom sheet under the page instead. With *Follow* on, the figure it works on stays fully in view beside it. Connect a local (Ollama / LM Studio) or cloud (OpenAI / Gemini / Anthropic) model. One **chat**: free questions, five one-click stage reviews, and two one-click requests (*Assess the run*, *Tune for the best result*), grounded in metrics computed in the browser. With **Tools** on, the model measures any cut, judges each stage on three planes, checks the punch and backfill for texture, the ΔPDF's window against the data coverage (and where the raw counts begin and end in \|Q\|) and the ΔPDF's symmetry, sets the ΔPDF view's contrast, reads the Bragg profile, back-FFT check and run log, compares datasets, opens the viewer beside the chat, and acts: it runs the pipeline (shown live on the Execution page and in the chat), changes settings, and tunes the pipeline one stage at a time, keeping the best settings for each. Optional vision opt-in attaches the rendered slice for image-capable models. Proposed changes come as Apply cards with a Changes list and Undo; *Run auto analysis* runs a fixed check-fix-report plan; each check is drawn on the views as highlights; a context meter shows how full the model's window is ([Using it](pilot.md#using-it)). |

### Figure production

The figure and its rulers are on the left, a column of controls in four tabs on
the right, Save over both, as in MOTIF, by the same author, whose journal
templates, rulers, PNG writer, font list and saved settings this page carries
over (`web/src/figure/`; each file names what it came from). In a narrow window
the controls go under the figure.

- **Slice:** the volume (any stage on disk, or the 3D-ΔPDF; the dataset is the
  sidebar's), the plane, the position (a slider, a typed value, the plane
  before, after and through the origin; a reciprocal volume can also be cut
  *between* two planes, interpolated), *Swap axes*, and the region shown.
- **Visual:** the colormap, its **saturation** (0–200 %: the chroma of each
  colour in OKLab, its lightness kept), *Reverse*, block or smooth samples, the
  no-data colour; the **colour range**, where the colours saturate, with the
  viewer pages' Auto, scales and Brightness; the colour bar; the **grid**
  (integer h, k, l or the unit cell's edges, or through the ticks; its step,
  line, width, colour and opacity); the frame, the ticks (in or out, on which
  sides) and the axes' names; the **lettering** (font, weight, and for each kind of
  lettering, axis names, tick numbers, colour bar, title and panel letter, its
  size in pt and *B* and *I* for bold and italic; the letter is bold at first). In
  a name `*H*` is italic, `x_{H}` a subscript, `Å^{-1}` a superscript.
- **Layout:** saved settings (by name in this browser, or as a file; one can be
  the look the page opens with), the canvas (a journal's template, or a size in
  cm or in and a shape; *fit the slice* takes the height the slice needs), the
  panel's letter, title and margins.
- **Info:** what is drawn, in words.

Drag on the figure moves the slice, Ctrl/⌘ + scroll or a pinch zooms, *Box* and
a drag zooms to a rectangle, a double-click fits, `[` and `]` step the cut.

**Geometry.** A section's axes are drawn at the angle they really make and to
one scale: γ, β or α for a ΔPDF section, and for a reciprocal plane the angle
between the reciprocal axes, from the UB (or the cell) by the metric \|Q\| is
computed with, so a shell of constant \|Q\| is a circle in any cell. The
reciprocal views draw those planes at right angles; *Axes at their true angle*
off does the same here. On an oblique section the frame is the cell's own
parallelogram or an upright rectangle; a tick stands where its line of constant
value meets the edge.

**What is saved.** The SVG shown is the SVG saved: one user unit is a point, it
states its size on paper, text stays live text, and the frame, ticks, grid and
colour bar are vector, in named groups. The slice in it is one image, its
samples as blocks in the slice's own grid, placed by an affine transform, so no
sample is moved or merged on an oblique section. Its description says the
volume, cut, region, colormap and range. The PNG is drawn from that SVG at the
dpi asked for, which it records. Fonts are the computer's own.

The PDF, for LaTeX or a journal, is the same layout and the same image on a
page of the figure's size, one unit a point, written by the page itself
(`web/src/figure/pdf.ts`, no library): the frame, ticks, grid and colour bar
are vector (the bar's colours are the colormap's 256, not a few stops), the
slice is one image placed by the same matrix and clipped by the panel, and the
lettering is text that can be searched and copied. It is set in the PDF's core
fonts, Helvetica, Times or Courier, whichever is nearest the font chosen, with
Symbol for the Greek they lack: every PDF reader has them, so the PDF embeds
none (as matplotlib's `pdf.use14corefonts`), and they are the fonts journals
ask for. A character none of them has (ℏ, say) is written "?", and the page
says so; the SVG keeps the font and the character. The glyph widths are
Adobe's, from the core fonts' AFM files (`web/scripts/core_font_metrics.py`
writes `coreFonts.ts`).

The look and layout are remembered in this browser and stay when the volume is
closed; the volume, cut, region, colour range and words are the figure's, and go
with it. Nothing is asked of the server but slices, so the page is the same in
both run modes.

### Viewer workspace

The slice views (Reciprocal cleanup, Bragg profile, 3D-ΔPDF, Q–R, and the
Configure page's preview) share one workspace, after the [NeXus Viewer](https://drthyang.com/neutron-nexus-viewer/)'s,
so the two apps work the same way; the multi-volume grid has the same header
and zooms and pans by the same rules.

- **Header** (`components/WorkspaceHeader.tsx`), in one order on every page:
  the *Box zoom* tool and a **?** that opens the gesture card, the overlays (*HKL grid* on the r.l.u.
  views, *Unit cell* on the real-space ones; *Structure*), the page's own controls (plane, cut, orientation,
  filters), the layout switch at the right; under them the display bar. Each
  control has the same name and a one-line tooltip on every page. On phones
  (the phone tiers under [Screen sizes](#screen-sizes), held upright or on
  their side) the display bar folds behind a button at the end of the first
  row, closed at first: closed, it shows each bar's colormap swatch and its
  scale (or ± limit); a tap opens it. Open or closed is remembered by the
  browser, for every page. Tablets and desktops show the display bar as
  before.
- **Gesture card** (`components/GestureHint.tsx`): a click or tap on the
  **?** (or Enter / Space on it) opens a card with one row per action — Zoom,
  Move, Reset, Box zoom — each way drawn as key caps and pointer glyphs:
  ⌘ or Ctrl + scroll, pinch or + / − to zoom; Shift + drag, a middle-drag or
  the arrow keys to move; a double-click, 0 or *Reset zoom* to reset; *Box
  zoom* then a drag, Esc to cancel. ⌘ shows on Apple platforms, Ctrl
  elsewhere; a touch-only device (a coarse pointer with no hover) shows the
  touch gestures instead: pinch, a two-finger drag, a double-tap, and a
  note that a tap reads values and one finger scrolls the page. Esc, a
  click outside it or its × closes it, and focus returns to the **?**; it
  does not open on hover, where it would cover the display bar. Until the card has been opened once, the
  **?** carries a small dot (remembered by the browser); nothing opens by
  itself. The rows are the ones the views handle (`components/gestures.ts`,
  `components/ViewFrame.tsx`).

- **Layouts** (icons at the right of the workspace header): *Grid* (every view
  the same size), *Focus* (one large view; the others are thumbnails beside it —
  2 × 2 with four of them, a column otherwise — and a click on one makes it the
  large view) and *Single* (one view; Esc returns). Each view's header has
  *Reset zoom*, *focus* and *maximize*; double-clicking a header maximizes it.
  The layout is remembered per page. Phones show every view, one per row.
- **Hover and Box zoom** (left of the header). Hovering a view reads its
  values: a dashed crosshair follows the pointer, on every linked view (the
  stages of Reciprocal cleanup, the Q–R page's Q views, the Bragg peak tiles),
  and the readout under the views gives the point and the values there. A
  plain click on a view does nothing. A touch screen has no hover: there a
  tap reads the values (the reading stays when the finger lifts), as does a
  sideways drag, and the readout's hint says *Tap*; one finger dragged up or
  down scrolls the page over a view (`touch-action: pan-y`; on a phone the
  views fill the width), while two fingers pinch and move it. The **Box zoom** tool is one toggle:
  press it, drag a box on a view and the view zooms into the box, and the tool
  is put away (press it again, or Esc, to put it away unused). It is never
  remembered: a page opens with it put away. Zoom and pan need no tool; the
  views behave like an embedded map ("cooperative" gestures):
  - **Wheel.** When the page can scroll, a plain wheel or two-finger scroll
    over a view scrolls the page, and the view says *Use [Ctrl] + scroll to
    zoom* (*[⌘]* on Apple platforms, drawn as a key cap) for a moment; **Ctrl/⌘ + wheel** zooms about the
    pointer, and so does a trackpad **pinch** (Chrome, Edge and Firefox send it
    as Ctrl + wheel; Safari's pinch gestures are read too). When the page
    cannot scroll (the views fill the window), a plain wheel zooms. One wheel
    notch is a factor 2 in any browser; a trackpad zooms smoothly. A sideways
    scroll is left to the page.
  - **Drag.** A middle-button drag, a Shift+drag or a two-finger drag on a
    touch screen pans (a Shift+click does nothing; a trackpad's two-finger
    scroll is the wheel above). The view's centre stays on the data, so the
    slice cannot be dragged off screen.
  - **Double-click** returns to the full view, as do a double-tap on a touch
    screen, the header's *Reset zoom* and the **0** key (the NeXus Viewer's
    meaning).
  - **Buttons and keys.** The **+ / −** buttons under the field-of-view chip
    zoom about the view's centre; on a focused view (click it or Tab to it)
    **+ / −** zoom, the **arrow keys** pan a tenth of the view, and **0**
    resets.

  Zooming out stops a little past the whole slice, or at the view a page opens
  with if that is wider. Views fill their cell: the field of view (the chip in
  each view's corner, ± Å⁻¹, ± Å or ± r.l.u.) spans the shorter side, and a
  wide view shows more. No page has a zoom slider: where views are compared
  they zoom together (the stages of Reciprocal cleanup, the three Bragg peak
  tiles, every temperature of one plane on the multi-volume page).
- **HKL grid** / **Unit cell** (a switch beside the Box zoom tool; one setting for every
  page, named *HKL grid* on the r.l.u. views and *Unit cell* on the real-space
  ones): dashed lines, white or near-black against the
  image's background (white on the sequential maps' dark low end, near-black
  on the diverging maps' light centre) — multiples of a, b, c on
  the real-space views, and integer h, k, l on the r.l.u. views (Reciprocal
  cleanup, the Q–R page's Q views, the Bragg peak tiles, the Configure
  preview), drawn at the slice's
  own scale and angle, so they stay on the data while it zooms and pans.
- **Display bar** (`DisplayBar`, the same order on every page): colormap, then
  the colour range — vmin, the colour bar with the reference data's histogram
  behind it and a handle at each limit, vmax — then *asinh / lin / log* (for
  data that is not signed), *Auto* and *Brightness*. *Auto* sets vmin 0 (± for
  signed data), vmax at the 97th percentile and the asinh softening at the
  median of the positive values, from the centre cut, so the scale holds still
  while the cut moves. On the 3D-ΔPDF page Auto takes the 99.9th percentile of
  |ΔPDF| over the three centre sections, the origin's self-correlation disk left
  out (`components/dpdfLevels.ts`): a ΔPDF section is mostly FFT ripple, so the
  97th percentile sits on the ripple and saturates every feature; the
  multi-volume page does the same over every file. On the Bragg profile Auto
  takes the 99th percentile of the three windows about the peak (not the
  view, so the colours hold while zooming), its scale is its own (asinh by
  default), and limits are kept relative to each peak's Auto, so Brightness
  carries from peak to peak. On the Configure preview Auto pools the three
  planes' cuts through the origin, so its planes share one scale, side by
  side or in tabs, that holds still while a cut moves. *Brightness* moves vmax in stops about Auto:
  right is brighter (±3 stops in steps of 0.02, a 150 px slider; 96 px on a page 560 px wide or narrower). Typed or dragged limits hold until *Auto* or a dataset
  change. The colour bar takes the room the header's display row has, from
  180 px to 460 px, and is linear in the value whatever the scale. On the
  Bragg profile page, where one row cannot hold the wider bar and Brightness
  (a window from 1100 px up to 1360 px wide), the colormap and the colour
  range keep the first line and the scale, *Auto* and *Brightness* take the
  second; the other pages wrap only when they must. A page 560 px wide or
  narrower keeps its own sizing: the colour range on a line of its own with a
  bar that gives way down to 64 px, and a 96 px Brightness slider.
- **Shared settings**: the reciprocal plane, cut, colour range, scale and zoom
  are shared by Reciprocal cleanup and Q–R; the ΔPDF colour range, colormap
  and zoom by 3D-ΔPDF and Q–R; the grid switch (*HKL grid*, *Unit cell* in real space) by every page. The Configure
  preview takes the reciprocal pages' colormap and scale, and keeps its own
  colour limits and zoom: the raw volume it shows spans other values than the
  cleaned stage the cleanup page scales from.
- **Marked regions** (`components/RegionMarks.tsx`, `state/markStore.ts`): the
  regions NEBULA Pilot marks for you to look at (`mark_region`,
  [pilot.md](pilot.md#tools)) are drawn on Reciprocal cleanup, 3D-ΔPDF and
  the Q–R page:
  each mark's section by a view's cut (a one-voxel slab), a rectangle, an
  ellipse or a ring per point, in a saturated colour the view's colormap
  lacks (green on inferno, magenta on viridis, lime on RdBu_r; never the
  grid lines' white or near-black) over a dark halo, with a chip naming
  it. It follows the view's zoom and pan, oblique ΔPDF sections
  included, and is clipped to the slice's voxels. On the cleanup page a mark
  is outlined, with its label, on the stage it was found in and drawn thin
  and dashed, with its id, on the other stages, at the same place. On the
  Q–R page a reciprocal mark is drawn on Data, Back-FFT and Residual, outlined
  on Data when the round trip reads the stage it was found in (dashed
  otherwise), and a ΔPDF mark on the round trip's ΔPDF view. The Pilot
  panel lists the dataset's marks above the chat: a click moves the console
  to one (its page, cuts and zoom, framed against the view as it is then, its
  stage brought forward in the focus and single layouts); each can be hidden
  or removed, and *Hide all* / *Clear* act on all of them; the chat's *Clear*
  clears every mark with the conversation. Marks survive a reload
  (sessionStorage) and are saved in a session file.

### Files without a unit cell

A volume whose file records no UB matrix has no cell lengths, so its real-space
distances have no length in Å. The pages then give each axis in units of its own
cell edge: "x = 2 a, y = 1 b, z = 0 c", axes "x (a)", "y (b)", "z (c)", views
that open at ±6.4 of them. A line under the header says so: "No unit cell in
this file: distances are in units of a, b, c, not Å." The three directions are
drawn at right angles and a, b and c equally long, since nothing else is known,
and no distance |r| is given. The one exception is the Q–R page's radius band,
labelled "Radius, taking a = b = c". |Q| is as it was: read from the UB, the
identity, so it is √(h² + k² + l²), with h, k and l in reciprocal lattice
units. Widths of straight cuts along H, K or L are in reciprocal lattice units; if a, b and c are at right angles, multiply
by 2π/a, 2π/b or 2π/c for Å⁻¹. NEBULA Pilot's results, its
marks and highlights and the report use the same units. The UB check says that
it was not done, and the [regrid](regrid.md) is refused: both need the cell.

A ΔPDF file that NEBULA3D wrote without a cell and whose axes' units contradict
one another, or are all missing, is refused with the reason: read wrongly it
would be off by 2π. An axis without a unit takes it from the axes that have
one. A file that has lost both its units and NEBULA3D's own record is read in Å, since
nothing in it says otherwise.

A UB equal to the identity, to the last bit, is read as "no cell". A real cubic
cell with a = 2π Å and no rotation gives the same matrix and cannot be told from
it: one unit is then 6.28319 Å.

### Structure overlay

A 3D-ΔPDF is a map of interatomic vectors u = r_j − r_i + R, not of atoms, so
the overlay marks those vectors. *Add structure…* on the 3D-ΔPDF page opens a
panel: load a CIF (cell, sites and the `_space_group_symop_operation_xyz` /
`_symmetry_equiv_pos_as_xyz` list), or enter sites by hand with symmetry
operations as x,y,z triplets plus a lattice centring. The operations are closed
into the full group, so generators are enough. The CIF's cell is checked against
the ΔPDF's (3 %, 1°); a CIF in another axis setting can be mapped onto the
data's a, b, c, and a structure whose cell does not match is not drawn. Vectors
are placed on the ΔPDF's own cell. A ΔPDF [without a
cell](#files-without-a-unit-cell) has none to check against: the vectors are
placed in units of a, b, c, the choice of axes stays, and no length is shown.

Each element pair has its own glyph: the colour names one element, the shape
the other, and a chip per pair in the workspace header hides or shows it.
*Vectors from* keeps only the vectors that start on one site, i.e. the
structure seen from that atom. A vector is marked on a slice when it lies
within ± *depth* of the cut (default: half a voxel) and fades with its distance
from the plane. Element pairs that share a vector are drawn as one nested
marker, the outer glyph first, and read as one line.

Each marker also shows what the ΔPDF says at its vector. The value is the
volume read at the marker's own position in 3-D (linearly between the eight
voxels around it), in units of the volume's robust σ: 1.4826 × the median
absolute deviation outside the origin's disk, the same σ as the ΔPDF's
features. A marker off the cut, inside *depth*, therefore reads the volume at
its own vector, not the plane under it. At or above *Fill above* (2–6σ,
default 3σ) the marker is filled, in the active colour map's positive colour
where the ΔPDF is positive and in its negative colour where it is negative; a
white ring keeps the fill apart from the glyph's own colour. A plus or a cross cannot hold a fill, so a filled one is
drawn over a filled disc. Below the threshold the marker stays hollow, and
with *Fade pairs without signal* on (the default) it is drawn smaller and
fainter, so the vectors that carry signal stand out at ±40 Å. This fade
multiplies the depth fade. A vector inside the origin's disk, or outside the
volume, has no value and is drawn as no signal.

What a sign means depends on the kind of map, which the app cannot tell, so
*ΔPDF type* says it. *Atomic* (the default): positive is a pair more common
than in the average structure, negative a rarer one. *Magnetic* (a 3D-mΔPDF):
positive is moments parallel at that separation, negative antiparallel. The
setting changes the words only, in the legend, the count line and the hover
line ("mΔPDF +6.2σ: moments at this separation are parallel"); the values and
the fills are the same. The magnetic words are about the separation vector,
not the two atoms of a pair, because the app does not know which species
carry a moment.

The legend names the three states and counts the vectors at or above the
threshold in the whole volume, not only on the cuts shown ("Above 3σ: 12 of
340 vectors (7 more common, 5 rarer)"), over the pairs and the *Vectors from*
site that are shown. Hovering a marker reads its pairs and how many per cell,
|u|, u in lattice units, its offset from the cut and the value ("ΔPDF +6.2σ:
more common than in the average structure", "ΔPDF +1.1σ: nothing above 3σ",
or why there is none). The values are read once per structure and volume
(`POST /api/deltapdf/{id}/pair-signal`) and kept, so moving a cut, the
threshold or the fade asks for nothing. A structure with more than 250 000
pair differences, or more than 8 million vectors inside the volume, is drawn
without values and the legend says so.

The Q–R page's ΔPDF view shows the same overlay, with nesting but without the
fill: that view can show the ΔPDF through a |Q| or r band, which the values
would not match. The structure stays in this browser (localStorage) and is
never written to a dataset. For the values, the pair differences (fractions
of the cell) and the cell lengths, with no element or site names, go to the
app's own server; the in-browser build reads them in the page.

### Correlation lengths

*Correlation lengths…* on the 3D-ΔPDF page opens a panel that fits how far the
correlations reach: the decay of the ΔPDF's features at lattice translations
with distance ([algorithms/correlation_length.md](algorithms/correlation_length.md)
has the model and its checks). The fit runs again each time a field is
committed (Enter, or leaving the field), in about a second on the server for a
401³ volume, and the fit before stays on screen, dimmed, until the next one
arrives.

The fields describe the sample and the measurement:

- *Vectors fitted*: the lattice vectors, with a centring's translations (the
  centring of the structure drawn on the page until another is chosen).
- *Symmetry*: the point group the data were symmetrised with. A vector's
  images are read as one value and the lengths keep the symmetry. By default
  it is the one the dataset declares; a Laue class chosen here is used instead,
  whether or not the file declares one. One that is not the cell's is not
  applied, and the panel's first line says so.
- *Propagation vector k* (r.l.u., fractions read): the correlation's sign
  pattern. A run's declared modulation is offered while the field is blank.
- *Resolution FWHM* (Å⁻¹): the width of a sharp Bragg peak in the volume, one
  value, or three: each the FWHM on a straight cut through its centre along
  a*, b*, c*. Give equal widths along axes the symmetry makes equivalent (a* and
  b* on a hexagonal cell). If yours differ there only by the scatter of the
  measurement, type their mean; a peak that is really wider along one of them
  does not have the declared symmetry, and no single number corrects for it.
  Different widths are taken as typed, with no warning, and the error can grow as
  they differ more. The Bragg profile page's extents along a*, b*, c* are not these
  widths: they are half-widths of 2.5 σ by default, so twice one is 2.12 times the
  FWHM of the peak's projection on the axis. For a tilted peak the straight cut
  can be much narrower than that projection. The fit corrects for the resolution;
  without it the lengths read short. On rhombohedral, monoclinic and triclinic
  cells, or if the peak breaks the cell's symmetry, three widths do not fix its
  shape and the fit assumes one; if the real peak is far from it, the lengths
  can be off by 20 % or more ([how, with examples](algorithms/correlation_length.md#the-resolution)).
- *Cell a, b, c* (Å): where the features repeat. The ΔPDF's own cell by
  default; a cell 1 % off moves the far vectors off their features. The
  angles are the file's. A file [without a cell](#files-without-a-unit-cell)
  has none: type the three lengths (nothing is fitted before), and the angles are taken as 90°. A typed cell
  is not saved: it lasts while its file is open, and is gone at another volume
  or data folder, on closing or reloading, and when the file is loaded or its
  ΔPDF made anew.
- *Decay*: `exp(−r/ξ)`, or the Ornstein–Zernike `exp(−r/ξ)/r`. *Range*: the
  longest vector fitted. *One length for every direction*: an isotropic fit.

The panel shows ξ along a, b and c with the bootstrap's 16th to 84th
percentile (200 fits), and the principal lengths with their directions when
those are not the axes. Under them: the ceiling (the length at or above which
ξ is not measured, and what sets it; with three resolution widths, the
resolution's limit is that of the direction where the peak is widest), the scatter, the plateau, the share of
the features with k's signs, the range of the vectors fitted and the cell
used. A note is added when a length along a, b or c (not a principal one) is at
its ceiling or its upper limit reaches it, when the plateau is 3σ or more, when fewer than 75 % of the
features have k's signs, when the scatter is 0.9 or more with no k given, and
when the shortest length is no longer than the nearest vector fitted. Too few
features to fit is said in place of a result.

The plot is the decay itself: one point per independent value (a vector and
its symmetry images), its size divided by the pattern and the damping, on a
logarithmic scale against ρ, the distance in correlation lengths along the
vector's own direction, with the fitted envelope. Features at or above 4σ are
drawn large; of the values below, at most 4000 points are drawn in all.
Pointing at one reads its |r|, ρ, value and the envelope there.

The fields stay in this browser (localStorage) and are cleared when the
volume is closed. NEBULA Pilot does not call the fit yet.

### Screen sizes

The layout is tuned for these screens (CSS viewport in Apple points). The tiers
live at the end of `web/src/index.css`, under "Device layouts".

| Screen | Viewport | Layout |
| --- | --- | --- |
| iPhone 18 Pro / Pro Max, portrait | 402 × 874 / 440 × 956 | The sidebar becomes a top bar: brand and dataset picker, then the views as a row of pills that scrolls sideways. Viewer panels stack one per row. Form text is 16 px, so Safari does not zoom in when a field gets focus. The API status, memory bar and version move to the end of each page. |
| iPhone 18 Pro / Pro Max, landscape | 874 × 402 / 956 × 440 | The top bar is a single row. Panels go three to a row. NEBULA Pilot docks beside the page rather than taking a sheet under 200 px tall. Padding clears the Dynamic Island and the home indicator (`viewport-fit=cover`). |
| iPad Pro 11″ / 13″, portrait | 834 × 1210 / 1032 × 1376 | Top bar with the full row of views. Panels go three to a row, or two to a row when there are 2 or 4. Configure's punch boxes go two to a row. |
| iPad Pro 11″ / 13″, landscape | 1210 × 834 / 1376 × 1032 | Sidebar, narrowed to 208 px. |
| MacBook Pro 14″ / 16″ | 1512 × 982 / 1728 × 1117 | The baseline desktop layout. On short windows (≤ 920 px tall, e.g. the 14″) there is less vertical padding, so viewer panels start higher. |
| 4K at 200 % (1920 × 1080) | ≥ 1800 wide | Wider sidebar and gutters. The Bragg scatter plot, peak table and run log get taller. |
| 4K at 150 % (2560 × 1440) | ≥ 2400 wide | Configure shows the preview and the stage settings side by side, with the preview pinned while you scroll. |
| 4K at 100 % (3840 × 2160) | ≥ 3200 wide | The whole console is scaled up 1.25–1.5× (CSS `zoom`), so it looks like the 150 % layout rather than tiny text. Browser zoom turns this off. |

Narrower portrait tablets (600–799 px, e.g. iPad mini or Split View) show two
panels to a row. On any touch screen (`pointer: coarse`) every control's hit
area is at least 44 × 44 CSS px, Apple's guideline: buttons, switches, tabs,
selects and fields grow to 44 px tall, sliders are 44 px tall inputs whose
6 px track and 24 px thumb are drawn inside the room they had, and where the
visual must stay small (the help and gesture **?**, the colour-limit handles,
the view header's icons, the views' + / −, the Pilot sheet's handle) a
transparent `::before` widens the hit area. These rules are the last block of
`web/src/index.css`, so no base rule declared later overrides them. A title
tooltip never shows on a touch-only screen, so there a press held on a
control for half a second opens its title as a small card beside it instead
of acting, and a field's title opens when it takes focus; a tap elsewhere, a
scroll or the field's blur closes it (`components/TouchTitles.tsx`).
`scripts/responsive_audit.mjs` checks the layouts: every page on the phone,
iPad and desktop sizes, with NEBULA Pilot's drawer open and closed, for a
document taller or wider than the window, `.main`'s sideways overflow,
elements wider than their card, clipped text, controls off-screen, title-only
information and tap targets under 44 px (`PW=<playwright-core> node
scripts/responsive_audit.mjs <url> <out-dir>`). The Configure stage sections use
container queries, so their columns follow the width they actually get,
including the narrower column in the 4K side-by-side layout: the punch's boxes
go one, two or four to a row, backfill, background correction and 3D-ΔPDF sit
side by side on a wide card, and on a narrow one a stage's one-line summary
moves under its title. The Configure preview answers to its card's width too:
its three planes side by side from 1100 px, tabs below.

The NEBULA Pilot panel is one screen and never scrolls as a whole: its title
row, the connection row, then one room shared by the marked regions, the
Changes list, the Auto panel and the transcript, and the dock (the chips, the
context meter, the composer) pinned at its foot, whole at every height. In
that room the lists give up their height first (down to their head and a
row, their rows scrolling), then the Auto panel's plan and activity log,
while the transcript keeps a floor of 120 px (96 px beside an auto run). In
the bottom sheet the chips share one row that scrolls sideways, over the
composer; a short sheet gives the connection row's line to the conversation
while connected, an auto run's panel takes a short sheet's room, and the
lowest sheet is the title row and the dock.
`scripts/pilot_layout_check.mjs` walks the panel through its busy states on
the synthetic demo with the scripted model (idle, marked regions, a reply
with Apply cards and 10 changes, the context meter's details, an auto run
running, paused, done and stopped) at 1440 × 900, 1280 × 800 and on a
390 × 844 touch screen at the lowest, default and highest sheet, and checks
by measurement that the dock is whole and on screen, that nothing covers the
composer or the transcript, and that the boxes above the transcript do not
overlap (`PW=<playwright-core> node scripts/pilot_layout_check.mjs <url>
<out-dir> --model=<scripted model URL> [--engines=chromium,webkit] [--demo]`).
`scripts/pilot_memory_check.mjs` runs a whole scripted auto run (the "fix"
scenario, Follow on) on a running console and samples the tab every 5 s: the
JS, Blink (Oilpan) and ArrayBuffer heaps, the renderer's and GPU process's
memory, DOM nodes (collected or not, and those in the document), layout
objects, live canvases and ImageData, DOM changes and the CSS animations
running. Once the run is done it leaves the page idle (2 minutes by default)
and fails when, between a forced garbage collection at each end of that
window, the renderer's memory or the DOM nodes grow, the page keeps changing
its DOM or burning CPU, or any passes its bound
(`PW=<playwright-core> node scripts/pilot_memory_check.mjs <url> <out-dir>
--model=<scripted model URL>`; its header lists the limits). Use it on a
synthetic volume of a realistic size, such as 401 × 401 × 301
(`PYTHONPATH=src python scripts/demo/synthetic_volume.py <data-root>` writes one).

### Memory bar

Under the API status at the foot of the sidebar (at the end of each page in
the top-bar layout): memory used against a ceiling, the share in percent,
amber from 75 % and red from 90 %. Its tooltip says what is measured, and
the **?** beside its title opens the same explanation as a card, for touch
screens (where a tooltip never shows) and the keyboard: a tap, a click, or
Enter or Space on the **?** opens it; Esc, a press outside it, its ×, or a
scroll closes it. It works as the viewer's gesture card does and looks like
it, and it opens above the **?** when there is room. It shows nothing until
there is a measurement (`web/src/components/MemoryBar.tsx`, `memoryView.ts`).

- **In-browser build: the pipeline worker's WASM heap against Pyodide's
  4 GiB ceiling**, the heap a run fails in. Pyodide grows the heap as Python
  allocates and never shrinks it, so the bar shows the heap's **high-water
  mark**, not what Python holds now: memory freed during a run is reused but
  stays counted. On a desktop, 75 % of 4 GiB is about where the size gate's
  3.2 GB budget for a run's peak ends. Each ring worker has a heap of its own,
  listed in the tooltip, not added to the bar. Every worker reports its own
  heap whenever it changed (`web/src/workers/heapReport.ts`): on a 2 s timer,
  with each progress event of a run (a synchronous stage blocks the timer),
  after each call to the worker and after each ring plane. Nothing polls the
  worker, so no request waits behind a long stage. The size is read off the
  Emscripten module (`pyodide._module`: its `wasmMemory`, else a heap view's
  buffer).
- **On a phone or tablet: every worker's heap against the tab-wide budget**
  of the size gate (1.3 GB, `webbridge.memory_budget_json`, read once at
  boot). The OS stops the whole tab, and the tab holds more than its heaps
  (the runtime's compiled code, the loaded and written files, the page), which
  the page cannot measure. So the share there is a lower bound and reads
  `≥ n %`, marked "heaps only". After a run on the 161³ demo the heap is
  about 0.3 GiB, while the whole tab measured about 1.1 GB for that run (the
  phone budget notes in `nebula3d.webbridge`).
- **Native server: nebula3d's processes against the machine's RAM**
  ([`GET /api/memory`](#endpoints-native-api)): the server and each running
  pipeline process (jobs run in a process of their own), as resident memory
  (RSS) on Linux or the physical footprint on macOS (Activity Monitor's
  *Memory*, which counts compressed pages that RSS leaves out). The ring
  stage's helper processes are not counted. The ceiling is the RAM, or the
  container's memory limit when that is lower. It is not a hard limit: past it
  the system swaps. Asked every 15 s, every 3 s while a run goes and after
  each stage it finishes. Other platforms (Windows) measure nothing and show
  no bar. psutil is not a dependency: this reads `/proc` and libproc's
  `proc_pid_rusage` directly.

The bar only reports, apart from one soft hint: in the browser build, a red
bar during a run shows **Near the browser's limit · run it locally ›** under
it, which opens the [run-it-locally card](#run-it-locally-card) on the
Execution page while the run goes on (nothing is stopped or asked). A
pre-run warning from the bar would have to compare the run's estimated peak
with the heap's free room, and the free room inside a high-water heap cannot
be measured from JavaScript; the size gate's estimate does that job instead
(below).

### Run-it-locally card

The in-browser build's limits are Pyodide's: a 4 GiB 32-bit heap, numpy
indexing in 32 bits, and on a phone or tablet a tab the OS stops far sooner.
The native build (`nebula3d-web`) has none of them. When one of them stops
the work, the console says so where it happens, with a card
(`web/src/components/LocalHandoff.tsx`; its words and which one a page shows:
`handoffView.ts`):

- **one plain line on why, with the numbers**: the volume's grid and the
  size gate's estimate against the 4 GiB ceiling (about 3 GiB of it for a
  run), the phone's tab budget, the allocation that failed, or the 32-bit
  limit;
- **QUICKSTART's native route** as terminal commands with a **Copy** button
  (from a clone, since nebula3d is not on PyPI, with a data folder
  `~/nebula3d-data`), where to put the volume (a regridded one's source, as
  the regridded copy lives only in the browser) and a link to QUICKSTART;
- "Your data stays on your computer either way.";
- the original error behind **Details**.

It appears on a load the size gate refused (Configure, beside the load's
status), on a run that failed of the limit (in place of the Execution page's
failure banner, and on Configure for the selected dataset), and **before a
run** when the selected dataset's estimate is over the budget (the gate's
report for a dataset already loaded, `webbridge.inspect_dataset_json`: a
regridded volume never passed the gate at load). Configure shows one card at
most, the newest. The card's × dismisses it, remembered per dataset (per file
for a refused load) in the browser's localStorage, when there is one
(`state/handoffStore.ts`); a dismissed failure keeps a one-line link that
opens it again. Nothing about it interrupts a run. The native build never
shows it.

What counts as the limit is one classifier (`web/src/api/browserLimit.ts`,
tested message by message): Python's `MemoryError` and numpy's "Unable to
allocate", WebAssembly and the JS engine running out of memory ("Out of
memory", "Array buffer allocation failed", "memory access out of bounds",
Emscripten's OOM abort), numpy's 32-bit traps ("iterator is too large",
"Cannot cast array data from dtype('int64') to dtype('int32')", …), the
pipeline worker dying mid-run, and the size gate's refusal. The engine marks
the last two on the error, leaving its words unchanged: a run's error text
reaches NEBULA Pilot as before.

**Data errors** are the other class: known Python errors that say what about
the data or the settings stopped the run and what to change
(`WindowSupportError` and `FFTOriginError` from `analysis/delta_pdf.py`,
`SymmetryAverageError` from the symmetry average; `web/src/api/dataError.ts`).
The Execution page's banner shows the exception's own message as plain text,
with the traceback behind **Details**, and no card: the native build would
stop the same way. Any other error shows as it came.

**The desktop app** (a separate build, to come) gets a link on the card
through one hook, `desktopAppLink()` in `handoffView.ts`, which returns null
until the app exists.

## NEBULA Pilot (AI assistant)

The console's AI agent has its own page, [pilot.md](pilot.md): its tools, its
guardrails (answers checked against the tools, skills read first, tuning that
cannot touch your results), its evals, and how it works.

## Architecture

```
Native:    Browser (React/TS SPA)  ──HTTP/SSE──►  FastAPI (uvicorn)  ──►  nebula3d library
In-browser: Browser (React/TS SPA) ──RPC──►  Web Worker → Pyodide  ──►  nebula3d (same code)
```

- **Slices** are extracted with the same `nebula3d.visualization.extract_slice` the
  matplotlib viewers use, returned as a compact binary envelope
  (`[uint32 header_len][JSON header][float32 data]`), and colour-mapped in the
  browser — so the colour range, scale and colormap change instantly with no refetch.
- **Native** runs `nebula3d.pipeline.run_pipeline` in a separate process
  (`multiprocessing` spawn), streaming progress over Server-Sent Events; cancel
  terminates the worker. Loaded volumes are kept in an LRU cache sized to hold
  every cleanup stage of a dataset at once, so the shared cut slider scrubs
  without re-reading the ~100 MB volumes.
- **In-browser** runs the selected stages through one `webbridge.run_async`
  call (progress streams per stage through a JS callback).  The async seam is
  what lets the ring stage fan out over the worker pool and the ΔPDF stages
  await the WebGPU backend while the rest of the pipeline stays the unchanged
  synchronous `run_pipeline`.  The Python side is a thin in-process driver,
  **`nebula3d.webbridge`**, that reuses the FastAPI-free server helpers
  (`volumes`, `deltapdf`, `consistency`, `datasets`, `params`) against a
  virtual `/work` FS — slicing/discovery/consistency are *not* reimplemented in
  JS. `client.ts` branches on `PYODIDE_MODE` for every endpoint.
- **In-browser, what a Pilot check reads.** The worker keeps two volumes and
  one ΔPDF in memory (a tab's memory is tight), so a check asks for its slices
  volume by volume: `webbridge.volume_slices` / `dpdf_slices` give several
  cuts of one volume in one call, each the envelope the one-slice call gives,
  and the volume is read once (`api/sliceBatch.ts`). Metadata and a slice's
  labels are read from the file's header. A slice a check fetched is kept in
  the page (`api/sliceStore.ts`, 64 slices or 48 MB at most, none on a phone
  or tablet) under the version the worker read it at, and used again only
  while the worker, asked at every read (`slice_version_json`), gives the same
  version: the worker itself, its count of the calls that may have changed a
  file of its workspace, and the file's path, size, date and inode. Every
  public call of the bridge is either marked as one that may write
  (`webbridge._writes`) or listed read-only in
  `tests/test_webbridge_read_once.py`. The viewers' one-slice calls, and the
  native build's requests, are as they were.

### Endpoints (native API)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/datasets` | discovered datasets with per-stage output status (tuning runs' chains included) and when each output was written (`mtime`, POSIX seconds; none for the raw input), and for the ΔPDF the output it was made from (`source`, from the input name its file records: `flattened`, `backfilled`, …, `raw`; none when not known): Configure marks an output older than one upstream of it, or made from a stale one, **stale**; and the raw input's `raw_file` `{size, mtime}` (bytes, POSIX seconds; none when it is not on disk; `mtime` null in the browser build), which a restored session checks its input against |
| GET | `/api/datasets/{id}` | one dataset, or a tuning view: `<id>~tune~<run>` (the run's chain) or `<id>~tune~<run>~<stage>-<n>` (one trial) |
| POST | `/api/datasets/{id}/regrid` | `{cell, q_max, symmetrise}` → the dataset's raw volume regridded onto the UB the UB check refines, written as a new dataset beside it (`<stem>_regridded.nxs`) and never over a file: `{written, dataset_id, file, ub_start, ub, turn_deg, symmetrised, voxels_outside, voxels_outside_share, …}`. A refusal (the file exists, a turn under 0.05°, a symmetrised volume without its source, no unit cell) is a 200 with `written: false` and `refusal: {code, reason}`. The bridge's `dataset_regrid_json` returns the same fields. See [regrid.md](regrid.md) |
| GET | `/api/volumes/{id}/meta` | HKLVolume shape, axis ranges, lattice, UB, the symmetry the file declares (`symmetry`, `symmetry_ops`; a stage output declares the one its data carry when the run applied one), the class declared *for* a file that declares none (`declared_for`: `{symmetry, symmetry_ops, from}`, by a symmetrized export beside it naming it as its source, or a regrid's record), and the settings the flatten that wrote it recorded (`flatten_settings`: its `fit_q_range`, `floor_percentile`, …; `null` for a stage the flatten did not write, or wrote before it recorded them) |
| GET | `/api/volumes/{id}/slice?plane=&value=&interp=` | binary 2D slice |
| GET | `/api/volumes/{id}/coverage` | where the counts begin and end in \|Q\|: the share of each shell's voxels holding counts, the edges where it crosses ½, where the shells stop being fully measured (the ΔPDF window's support), the shells' width, and the box's nearest face |
| GET | `/api/volumes/{id}/ub?cell=&q_max=` | whether the UB puts the Bragg peaks on their nodes, and the refined UB. Without a cell only `{no_cell: true, reason}`: nothing is checked |
| POST | `/api/volumes/{id}/laue-compare` | every candidate Laue class compared by R_int (`{params, extra, token}`: the run's `StageParamsIn`, whose edge trim, punch cell and footprint it reads; custom generators to compare beside the presets; a token to poll the progress under): the candidates with their readings and verdicts, the refused classes, whole \|Q\| shells for reference, the Bragg mask, the rule, the suggestion and the flag ([laue_compare.md](algorithms/laue_compare.md)); a volume symmetrized already is a 422. Cached by file, mtime and settings. The browser bridge's `volume_laue_compare_json` gives the same |
| GET | `/api/volumes/{id}/laue-compare/progress?token=` | how far the comparison under that token has come: `{fraction, message, running}` |
| GET | `/api/volumes/{id}/rings?q=&fwhm=` | which shells are powder rings: each rises in nearly every direction |
| GET | `/api/volumes/{id}/shell-floors?q_step=&percentile=&min_count=` | the flatten's floor of every \|Q\| shell over the whole volume (`centres`, `floors`, `counts`, `totals`, `medians`); for the flattened stage also of its input, the backfilled stage (`floors_before`, …), and the diffuse `level` the pedestal's span is a share of. Unset settings are those the flatten recorded in the file (returned as `flatten`, its fit range included), else its 0.05 Å⁻¹ shells, 25th percentile and 20 voxels. The bridge's `volume_shell_floors_json` returns the same fields. See [the floors and the pedestal](pipeline.md#the-floors-and-the-pedestal) |
| GET | `/api/volumes/{id}/texture?limit=&min_sigma=&one_way=&min_holes=&floor=` | for a backfilled stage, whether the fills sit systematically off the diffuse around their holes: the Pilot's `texture_check` rule on every punch hole of the dataset's punched stage (`punched_id`; the holes from the punch's record), each with its 3-D rim (`systematic_fill_bias`, `median_fill_bias_sigma`, `median_fill_bias_level`, `above_fraction`, `below_fraction`, the shares beyond the floor, and the `limit` holes farthest outside their range). Unset limits are the Pilot's: 0.5σ, three quarters of the holes, 5 holes, a fifth of the level. 400 for another stage, 404 without the punched stage. The bridge's `volume_texture_json` returns the same fields. See [the fills' texture](pipeline.md#the-fills-texture) |
| GET | `/api/deltapdf/{id}/meta` | ΔPDF shape, ranges, lattice, `length_unit` (`"Å"`, or `"a, b, c"`, one per axis, without a cell; the lattice's six numbers are then null), \|Q\|max |
| GET | `/api/deltapdf/{id}/slice?plane=xy\|xz\|yz&value=` | binary ΔPDF orthoslice |
| GET | `/api/deltapdf/{id}/features?min_sigma=&limit=` | the strongest extrema outside the origin's disk, grouped by the point group the raw file declares, else by sign, length and size (`grouped_by`). Without a cell the vectors are in units of a, b, c, `length` and `origin_radius` are null, the declared operations are applied unchecked, and with none each ± pair is a group of its own |
| POST | `/api/deltapdf/{id}/pair-signal` | the ΔPDF at a structure's pair vectors, in robust σ, for the [structure overlay](#structure-overlay). Body: `{"diffs": [[d0, d1, d2], …], "lat": [a, b, c]}`, the pair differences as fractions of the cell along the ΔPDF's a, b, c and the lengths (Å) the vectors are drawn at (1, 1, 1 without a cell). Answer: a uint32 header length, a JSON header (`sigma`, `origin_radius`, `n_vectors`, `n_values`, `max_values`, `skipped`), an int32 table with six numbers per difference (the first lattice translation inside the volume and the count along each axis) and the float32 values, NaN inside the origin's disk. `skipped` is `"too_many"`, with no values, above `max_values` vectors. Carries an ETag of the volume file and the body; `If-None-Match` gives 304. The bridge's `dpdf_pair_signal` returns the same bytes |
| POST | `/api/deltapdf/{id}/correlation-lengths` | the [correlation lengths](#correlation-lengths) fitted to the ΔPDF's features at lattice translations. Body, every field optional: `lat` (cell lengths, Å; needed for a ΔPDF without a cell), `differences` (pair differences as fractions of the cell, at most 64), `symmetry` (a Laue class's name or generators; the declared one by default), `modulation` (k, r.l.u.), `resolution_fwhm` (Å⁻¹, one value or three), `power`, `r_max` (Å), `isotropic`, `punch_radius` (Å⁻¹), `min_sigma`, `n_boot` (0–1000). Answer: `lat`, and `fit` (the lengths with their bootstrap limits, `ceiling`, `plateau`, `scatter`, `pattern_agreement`, `grouped_by`, and `points` for a plot, at most 4000) or `refused` (why nothing was fitted). 400 for a malformed request. The bridge's `dpdf_correlation_lengths_json` returns the same JSON |
| GET | `/api/consistency/{dataset_id}/meta?q_min=&q_max=&r_min=&r_max=` | back-FFT metadata and metrics, and `settings`: the volume and transform the round trip ran and where they came from (`source` `"run"`, from the ΔPDF's record, or `"defaults"`; `input` the volume, the record's `made_from` when `same_input`; a `note` for every fallback; `defaulted` names what a partial record lacked) |
| GET | `/api/consistency/{dataset_id}/settings` | those `settings` alone, with the run's own crop and \|Q\| band (`run_crop_hkl`, `run_q_band`): no volume read, no FFT; a `note` about a raw input's trimmed edge, or about the window's declared operations, is in `meta` only |
| GET | `/api/consistency/{dataset_id}/check` | the pipeline's saved back-FFT check metrics (no FFT) |
| GET | `/api/consistency/{dataset_id}/slice?panel=data\|recon\|residual\|dpdf&...` | binary consistency slice |
| POST | `/api/consistency/{dataset_id}/save` | save the band-limited back-FFT result |
| GET | `/api/bragg/{dataset_id}/profile` | the fitted Bragg profile the punch recorded. It carries an `ETag` (the record file's path, mtime, size and inode, and the package version) and `Cache-Control: no-cache`; asked again with that tag in `If-None-Match`, it answers 304 with no body while the file stands. The console keeps the record it parsed and asks with its tag each time, so a large record (tens of MB) is downloaded and parsed once per version of the file |
| GET | `/api/rings/{dataset_id}/diagnostics` | what the ring stage recorded in its diagnostics: their `status`, and `unconfirmed_at_grid`, the ring candidates (powder rings or the crystal's own scattering) the pooled model detected and could not confirm on its grid, which it did not subtract (`count`, `needs`, the `notice` its run log ends on, `q_centers`), else null. Diagnostics older than the ring-removed volume give none (`has_diagnostics` false). The bridge's `ring_diagnostics_json` returns the same fields. See [which shells are rings](pipeline.md#which-shells-are-rings-and-the-grid-that-takes) |
| GET, PUT | `/api/data-root` | the data root the server reads (with `processed_dir`, and `loose_volumes`, the volumes directly in it while `raw/` has none), and changing it |
| POST | `/api/data-root/browse` | pick the data root in a native folder dialog |
| POST | `/api/load/browse` | [*Load volume…*](#a-volume-from-anywhere-load-volume): open a native file dialog on the server's computer and link the volume picked there into `raw/`; `{dataset_id, raw_name, loaded_from, processed_dir, renamed_because}`, all null when the user cancels; `renamed_because` says why `raw_name` is not the file's own (`taken`, `outputs`, `listing`, `no_id`). No path is taken from the request. 422 for a file that is no volume, a folder that cannot be written, or no free name, 501 where no dialog can open |
| POST | `/api/load/demo` | *Use demo*: write the [demo volume](#demo-volume) to `raw/` unless it is there; the same answer. 422 when `raw/synthetic_rocksalt.nxs` is another file, or when outputs in `processed/` would be listed with the demo (the answer names them), 403 for a page open on another computer |
| GET | `/api/health` | liveness |
| GET | `/api/memory` | the [memory bar](#memory-bar)'s measurement: `{measured, kind, used_bytes, ceiling_bytes, ceiling_source, processes: [{role, pid, bytes, peak_bytes}]}`, the server and each running pipeline process (`role` `"server"` / `"run"`) against the RAM (`ceiling_source` `"ram"`, or `"container"` for a lower cgroup v2 limit). `kind` is `"rss"` on Linux, `"footprint"` on macOS; elsewhere `measured` is false (`nebula3d.server.memory`, standard library only) |
| POST | `/api/pipeline/run` | start a job; returns `{id, status, ...}`. `stages` are the stages to run: one left out is a partial re-run, the stages after it reading its output on disk; where the stage right before one of them is switched on and has no output, the job fails before computing and names it. `params.rings_enabled`, `punch_enabled` or `backfill_enabled` false (the flatten's: `flatten_enabled`) switches a stage off: it is not run, and its input passes through to the next stage. The symmetry average (stage `symmetry_average`, first) runs only with `params.symmetry_average_enabled` true and a Laue class in `symmetry_average_laue` (a preset name or generators; one the viewer would not read is a 400), refuses operations that change the cell's metric by more than 2 % unless `symmetry_average_allow_metric_change` (the run then records a warning), and passes an input that declares a symmetry through unless `symmetry_average_reaverage`. With `tuning: {run_id, trial}` the job is one tuning trial: it runs only that stage, into the trial's folder |
| POST | `/api/tuning/runs` | `{dataset_id, first_stage}` → a tuning-run folder, `{run_id, dataset_id}` |
| POST | `/api/tuning/runs/{run_id}/promote` | `{trial}` → copy the trial into the run's chain, drop the stage's trials |
| GET | `/api/pipeline/jobs/{id}` | a job's status |
| GET | `/api/pipeline/jobs/{id}/events` | SSE progress stream |
| POST | `/api/pipeline/jobs/{id}/cancel` | terminate a running job |

Volume ids are `"<dataset_id>.<stage>"` (e.g. `sample.backfilled`, `sample.delta_pdf`).

## Development

Run the backend and the Vite dev server (hot reload) separately:

```bash
# terminal 1 — API on :8000
nebula3d-web --no-browser --reload

# terminal 2 — Vite dev server on :5173 (proxies /api to :8000)
cd web && npm install && npm run dev      # http://localhost:5173
```

Frontend layout:

| Path | What |
| --- | --- |
| `web/src/App.tsx` | sidebar shell + view routing |
| `web/src/pages/` | one component per view (config, execution, reciprocal, Bragg profile, ΔPDF, consistency; the multi-volume page is kept but unrouted) |
| `web/src/components/` | shared panels (`SliceCanvas`, `Workspace`, `ViewFrame`, `UnitCellGrid`, `StructureOverlay`, `PilotDock`) + UI primitives (`ui.tsx`) |
| `web/src/api/` | typed fetch client (`client.ts`), the Pyodide engine (`pyodideEngine.ts`), React Query hooks, response types |
| `web/src/workers/` | ES-module workers: `pyodideWorker.ts` (the pipeline) and `ringWorker.ts` (the ring pool) |
| `web/src/state/` | zustand stores for cleanup + ΔPDF view state |
| `web/src/colormaps/` | client-side colormap LUTs |

The React app is built into **two** gitignored targets (rerun the matching one
after editing `web/src`):

```bash
make ui            # → src/nebula3d/server/static   (served by native nebula3d-web; bundled in the wheel)
make ui-pages      # → web/dist                  (GitHub Pages / Pyodide build)
```

> **Heads-up — the native bundle can go stale.** `src/nebula3d/server/static/` is a
> gitignored build artifact that only changes when you run `make ui`. If you edit
> `web/src` (or pull) and don't rebuild, `nebula3d-web` keeps serving the **old** UI
> (it prints a `[warn]` at startup when the bundle is older than `web/src`). After
> rebuilding, hard-refresh (Cmd/Ctrl-Shift-R). The two targets are independent.

Frontend checks (run in CI; `build` type-checks first):

```bash
cd web && npm run lint && npm test && npm run build && npm run build:pages
```

## Packaging & the data-free wheel

The native SPA in `src/nebula3d/server/static/` is a build artifact (git-ignored);
`package-data` bundles `static/**/*` so the published wheel serves the UI with no
Node toolchain on the user's side. A release build is `cd web && npm ci &&
npm run build`, then build the wheel.

The **Pages** build instead micropip-installs an `nebula3d` wheel at runtime, so it
must be built **data-free** — a careless build can bundle experimental data via
the packaged `static/`. Three guards, in depth:

1. `pyproject.toml` `exclude-package-data` drops `static/data/*` and
   `static/wheels/*` from every wheel (the latter is the Pyodide wheel that
   `vite build` used to copy into `static/`, which made each wheel nest the
   previous one; the native build no longer copies `web/public` at all).
2. `scripts/build_web_wheel.py` — what `make web-wheel` and the Pages workflow
   run — inspects the built wheel and refuses any data suffix, anything under
   `static/data/` or `static/wheels/`, or a nested `.whl`.
3. It then publishes the wheel **content-addressed** at
   `web/public/wheels/<sha256[:12]>/…` and writes `manifest.json`, so a redeploy
   can never serve a Pages-cached stale wheel under a version-only name.

```bash
make web-wheel          # = python scripts/build_web_wheel.py
```

A clean wheel is ~330 KB (more if `server/static` holds a built SPA).
`tests/test_build_web_wheel.py` covers the guards.

## In-browser design notes

- **Why Pyodide (with targeted WebGPU), not a JS/WGSL rewrite or pre-baked
  data.** `nebula3d` is pure Python and its compute deps (numpy/scipy/h5py) are
  official Pyodide packages, so the existing, regression-gated pipeline runs in
  the browser essentially unchanged.  The two places parallel/GPU compute
  actually pays are handled surgically without giving that property up: the
  ring stage, with the per-plane ring models, parallelises across Pyodide ring
  workers running the *identical* per-plane Python (bit-identical results), and the
  memory-dominant ΔPDF FFT block runs on WebGPU behind the shared
  prepare/core/finish seam in `nebula3d.analysis.delta_pdf` (only the
  `fftshift(fftn(ifftshift(pad(·))))` core is replaced; windowing, mean, and
  deapodization stay single-source Python, and the GPU result is
  tolerance-gated against the scipy core).  An earlier idea of rewriting the
  whole pipeline in WGSL stays rejected — the robust fits are a poor GPU fit.
  Pre-baked static volumes were rejected because they would require *hosting
  the data*.
- **Pyodide gotchas.** The wheel declares matplotlib as a dependency but the
  browser never imports it (`nebula3d.visualization` is lazy and the bridge
  skips the native `pdf_check` PNG), so the boot loads only numpy/scipy/h5py
  and installs the wheel with `deps=False`. Pipeline entry points: `nebula3d.load`,
  `nebula3d.core.HKLVolume.from_arrays`, `nebula3d.pipeline.run_pipeline`,
  `nebula3d.analysis.compute_delta_pdf`.
- **Privacy.** The public app ships **no data**; users supply their own at
  runtime. `web/public/data/` and `web/public/wheels/` are gitignored, and the CI
  wheel build is data-free.
