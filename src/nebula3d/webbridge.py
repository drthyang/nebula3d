# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""In-browser (Pyodide) bridge: drive the real pipeline + viewers, no server.

This is the backend-less twin of :mod:`nebula3d.server` for the GitHub Pages build.
When the SPA runs under Pyodide there is no FastAPI process, so the React data
layer calls these functions directly instead of ``fetch("/api/...")``.  Each one
mirrors the corresponding API endpoint and returns the *same* payload — a JSON
string for metadata/dataset listings, or the binary slice envelope
(``[uint32 header_len][JSON header][float32 data]``) the viewers already decode —
so the front-end is unchanged apart from where the bytes come from.

The heavy lifting (slicing, ΔPDF, consistency, dataset discovery) is **not**
reimplemented here: it reuses the FastAPI-free helper modules under
:mod:`nebula3d.server` (``volumes``, ``deltapdf``, ``consistency``, ``datasets``,
``params``).  Those import only numpy/scipy/h5py/nebula3d — all available in Pyodide
— which is why :mod:`nebula3d.server` imports ``create_app`` lazily.

Workflow (one dataset per browser session):

    setup()                       → create the virtual workspace
    load_input(name, tmp_path)    → register the user's uploaded volume
    select_input(dataset_id)      → choose which loaded volume the next run reduces
    run(stages, params_json, …)   → run_pipeline (streams per-stage progress)
    datasets_json()               → dataset + per-stage status (for the viewers)
    volume_slice / dpdf_slice / consistency_slice → binary envelopes
    volume_slices / dpdf_slices   → several of one volume's envelopes in one call
                                    (a Pilot check's: the volume is read once)
    slice_version_json(volume_id) → which file, as it is now, a volume's slices
                                    are read from (what the page keeps a slice by)
    dataset_regrid_json(id, …)    → regrid a raw volume onto its refined UB, as a
                                    new dataset beside it (registered like a load)

All file I/O happens in Pyodide's in-memory filesystem; nothing is uploaded.
"""

from __future__ import annotations

import dataclasses
import functools
import inspect
import json
import math
import os
import shutil
import struct
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, TypeVar, cast

import numpy as np

import nebula3d
from nebula3d._ringplane import RingWorkerContext, _PlaneResult
from nebula3d.analysis.delta_pdf import FFTOriginError
from nebula3d.core import HKLVolume
from nebula3d.io.whole_file import whole_file
from nebula3d.pipeline import (
    STAGES,
    PipelineParams,
    ProgressFn,
    delta_pdf_transform_config,
    finish_ring_stage,
    pdf_consistency_check,
    refuse_out_of_date_inputs,
    remove_rings_async,
    resolve_symmetry_average,
    resume_plan,
    run_pipeline,
)
from nebula3d.pipeline import load_input as _load_run_input
from nebula3d.run_policy import RunPolicy, current_policy, use_policy
from nebula3d.server import consistency as _cons
from nebula3d.server import datasets as _ds
from nebula3d.server import deltapdf as _dpdf
from nebula3d.server import laue as _laue
from nebula3d.server import modulation as _mod
from nebula3d.server import regrid as _regrid
from nebula3d.server import rings as _rings
from nebula3d.server import setaside as _aside
from nebula3d.server import tuning as _tune
from nebula3d.server import volumes as _vol
from nebula3d.server.config import ServerConfig
from nebula3d.server.params import build_params

if TYPE_CHECKING:
    from nebula3d.server.schemas import PipelineRunRequest

__all__ = [
    "setup",
    "memory_budget_json",
    "inspect_input",
    "inspect_dataset_json",
    "load_input",
    "select_input",
    "make_demo_input",
    "run",
    "run_async",
    "datasets_json",
    "set_aside_json",
    "set_aside_restore_json",
    "set_aside_discard_json",
    "volume_meta_json",
    "volume_slice",
    "volume_coverage_json",
    "volume_ub_check_json",
    "volume_laue_compare_json",
    "dataset_regrid_json",
    "volume_ring_isotropy_json",
    "volume_ring_survey_json",
    "volume_bragg_sense_json",
    "volume_shell_floors_json",
    "volume_texture_json",
    "dpdf_meta_json",
    "dpdf_slice",
    "dpdf_features_json",
    "dpdf_pair_signal",
    "dpdf_correlation_lengths_json",
    "consistency_meta_json",
    "consistency_settings_json",
    "consistency_check_json",
    "consistency_slice",
    "bragg_profile_json",
    "modulation_check_json",
    "modulation_labels_slice",
    "ring_diagnostics_json",
    "save_dpdf",
]

# In-browser memory budget.  Pyodide runs in a 32-bit-WASM heap whose hard
# ceiling is 4 GB (Pyodide ≥ 0.27; MAXIMUM_MEMORY=4GB, and there is no wasm64
# Pyodide build), so the whole float64 reduction must fit inside it (see the
# memory-ceiling notes in docs/web.md, "In-browser run").
#
# Lean memory (``RunPolicy.lean_memory``, always on here; see
# ``nebula3d.run_policy``) trades a little recompute for a smaller peak,
# every part of it verified byte-for-byte identical to the exact path on real
# data: the ring stage drops the full-3-D |Q|/φ caches (per-plane 2-D
# recompute), the flatten stage subtracts in place, and the unused per-voxel
# ``sigma`` is freed before the ΔPDF / back-FFT stages (which read only data +
# mask).  On a real 401×501×151 volume (30.3 M voxels) the whole reduction then
# peaks at ~2.3 GB; the binding stage is the back-FFT consistency check at
# ~75 B/voxel, with the radial flatten / ring removal close behind.
#
# The browser always computes in float32 storage precision
# (``PipelineParams.precision="float32"``): volume arrays halve, the FFT runs
# float32→complex64, while axes/UB, every |Q|-derived decision, all 1-D
# profile fits/solves, and every large reduction stay float64 (see the
# mixed-precision rules in ``nebula3d.pipeline.PipelineParams.precision`` and
# ``tests/test_float32_equivalence.py``, which tolerance-gates the results
# against the float64 reference).  Native runs keep float64 by default.
#
# 40 B/voxel against the 3.2 GB budget below is checked against the WASM
# heap's high-water mark of full runs under Pyodide 0.27.7 (Node, float32,
# low-memory; it includes the ~0.1 GiB runtime and allocator fragmentation):
# 2.87 GiB for a fully measured 79.5 M-voxel volume (binding stage: the punch),
# 2.79 GiB for a 64.5 M-voxel volume that is mostly unmeasured, 2.07 GiB
# for a real 48.4 M-voxel volume — 39–46 B/voxel all in, so a
# volume at the 80 M ceiling stays under ~3.5 GiB of the 4 GiB heap.  That
# holds only while no stage builds a full float64 |Q| grid: one costs ~25–40
# B/voxel more, and four did (ring confirmation, punch thresholds, flatten,
# direct-beam fill) until a 64.5 M-voxel volume ran out of memory;
# tests/test_memory_peaks.py guards them.  float arrays halve vs float64;
# the bool mask and int32 shell indices do not.  Volumes whose estimated peak
# exceeds the budget are refused at load with a clear message rather than
# allowed to crash mid-pipeline with a numpy ``MemoryError``.  Native
# ``nebula3d-web`` has no such limit; this gate lives only here.
_PIPELINE_PEAK_BYTES_PER_VOXEL = 40
# 4 GB WASM ceiling minus the Pyodide runtime + packages (~0.5 GB) and headroom
# for growth fragmentation (wasm memory never shrinks) → 80 M voxels pass the
# gate in float32 (e.g. a 401×401×401 volume = 64.5 M voxels ≈ 2.6 GB
# estimated peak; 501³ = 125.8 M is still refused).
_BROWSER_PEAK_BUDGET_BYTES = 3_200_000_000
# Phones and tablets (iOS, iPadOS, Android — the JS side detects them and tells
# ``setup``).  There every worker of the page shares one content process, which
# the OS kills once it crosses a memory limit far below the 4 GB WASM ceiling,
# and the browser then silently reloads the page, losing the run (WebKit bug
# 221530).  So a phone budgets the whole tab, not just the heap.  Measured (Node)
# under Pyodide 0.27.7 on the 161³ demo (4.2 M voxels): the runtime + numpy/scipy/
# h5py + nebula3d are ~0.55 GB resident before any data, and a full run adds
# ~125 B/voxel on top (the WASM heap's high-water mark, the MEMFS input and
# stage outputs, JS-side slices), measured with gzip working files.  The
# working files are now LZF (RunPolicy.browser): the demo's stage outputs and
# ΔPDF are 42 B/voxel against 30 with gzip (written natively; MEMFS grows
# each buffer a little past its file), so a demo run is ~138 B/voxel.
# 150 B/voxel then leaves ~12 B/voxel for a Mantid input, which stores
# float64 signal + errors (~15 B/voxel more than the float32 demo): a little
# less than it adds, so such an input at the ceiling is estimated ~1% over
# the 1.3 GB target.  A 1.3 GB tab admits 5 M voxels (≈ 171³; the demo is
# 4.2 M).  (With no filter the files are 73 B/voxel: the demo itself would
# be over 150.)
# The limit itself is not published: an iPhone 18 Pro Max killed the pre-fix
# demo run (~2.2 GB with its two ring workers), and the fixed run measures
# ~1.1 GB, so 1.3 GB is a target with margin, not a device-verified bound.
_PHONE_TAB_BUDGET_BYTES = 1_300_000_000
_PHONE_RUNTIME_BYTES = 550_000_000
_PHONE_BYTES_PER_VOXEL = 150
# Outputs set aside before a run that may be put back (server.setaside).  The
# workspace's files are in memory, outside the WASM heap the budgets above
# plan (Emscripten's MEMFS keeps them as JS arrays), so a set-aside takes the
# files' size again from the tab for as long as it is held.  On a desktop it
# is taken only up to this cap; larger outputs are not set aside, and the
# caller runs the pipeline again as before.  The synthetic demo (161³) sets
# aside 175 MB from the ring removal on (five LZF files of 18–40 MB and the
# side files; 126 MB when the working files were gzip, five files of 16–29 MB).
# With the gzip files, in Chromium the tab's renderer peaked 0.1–0.2 GB higher
# during the fix's run than without it (3.2–3.3 GB against 3.1 GB), the WASM
# heap unchanged.  The cap was 512 MB with gzip files, four times the demo's:
# about 17 M voxels from the ring removal on, at the demo's 30 B/voxel.  With
# LZF files it is that cap times the demo's LZF / gzip set-aside ratio (175 /
# 126 MB, 1.387): 710 MB, so outputs are set aside up to the same ~17 M voxels
# (at the demo's 42 B/voxel).  A bound on what the tab is asked for, not a
# measured limit of any browser; noisier data than the demo reach it a little
# sooner.
# On a phone or tablet nothing is set aside: there the whole tab is budgeted
# (_PHONE_TAB_BUDGET_BYTES), and the outputs twice over do not fit in it.
_SET_ASIDE_MAX_BYTES = 710_000_000
#: Storage precision every browser run uses: the browser policy's
#: (overridable per-run via a ``"precision"`` key in ``params_json``, a
#: debugging/validation lever).
_BROWSER_PRECISION: str = RunPolicy.browser().precision or "float32"


# ---------------------------------------------------------------------------
# Session state (one workspace / one loaded dataset per browser tab)
# ---------------------------------------------------------------------------
class _State:
    cfg: ServerConfig | None = None
    input: Path | None = None
    dataset_id: str | None = None
    input_names: tuple[str, ...] = ()
    mobile: bool = False  # phone / tablet: the tab-wide memory budget applies
    # How many times a call that may change the workspace's files started or
    # ended (see :func:`_writes`): the files stand as they were while it stands.
    writes: int = 0


_S = _State()

#: This worker, told from any other: a restarted worker counts its writes from
#: zero again, over a workspace that starts empty.
_BOOT = f"{time.time_ns():x}.{os.urandom(8).hex()}"

_F = TypeVar("_F", bound=Callable[..., Any])


def _writes(fn: _F) -> _F:
    """Mark a bridge call that may write, replace, move or remove a file of the
    workspace (a run, a load, a restore, a promote, a regrid, ...).

    Every file here lives in this worker's own filesystem, and only the
    bridge's calls change it, one call at a time.  So counting the calls that
    may (when one starts, and when it ends, however it ends) gives a number
    that stands exactly while no file can have changed: the page keeps a slice
    it fetched only under a version that holds this number
    (:func:`_file_version`), and asks for the version again, from here, at
    every check.  A public function of this module is either marked, or listed
    read-only in ``tests/test_webbridge_read_once.py``, which fails on one that
    is neither and on a read-only one that changes a file.
    """
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def marked_async(*args: object, **kwargs: object) -> object:
            _S.writes += 1
            try:
                return await fn(*args, **kwargs)
            finally:
                _S.writes += 1

        marked: Callable[..., Any] = marked_async
    else:
        @functools.wraps(fn)
        def marked_sync(*args: object, **kwargs: object) -> object:
            _S.writes += 1
            try:
                return fn(*args, **kwargs)
            finally:
                _S.writes += 1

        marked = marked_sync
    marked.writes_files = True  # type: ignore[attr-defined]
    return cast(_F, marked)


def _file_version(path: Path) -> str:
    """What tells a file of the workspace, as it is now, from the same path at
    any other time: this worker, the count of the calls that may have changed
    a file (:func:`_writes`), and the file's own path, size, modification time
    (ns) and inode.  Two equal versions name the same bytes: no call that can
    write came between them.  It reads the file's directory entry, never its
    data."""
    st = path.stat()
    return f"{_BOOT}:{_S.writes}:{path}:{st.st_size}:{st.st_mtime_ns}:{st.st_ino}"


def _require_cfg() -> ServerConfig:
    if _S.cfg is None:
        setup()
    assert _S.cfg is not None
    return _S.cfg


@_writes
def setup(workdir: str = "/work", mobile: bool = False) -> str:
    """Create the virtual workspace (``raw/`` + ``processed/``); return its root.

    *mobile* is the JS side's phone / tablet detection (only the main thread
    can tell iPadOS from a Mac); it selects the smaller, tab-wide size gate in
    :func:`inspect_input`.

    Idempotent: re-calling keeps any already-loaded input but ensures the dirs
    exist and resets the config.  Also shrinks the server-side slice caches:
    natively they keep whole float64 volumes warm for snappy sliders, but in
    the 4 GB WASM heap that residency would stack on top of the pipeline's own
    peak (a full dataset's cache alone can exceed the heap at full resolution).
    """
    # Low-memory mode: the pipeline drops volume-sized caches that only trade
    # memory for a little recompute (the full-3D ring-coordinate grids and the
    # unused sigma under the ΔPDF/back-FFT transforms).  In the 4 GB WASM heap
    # the peak, not the CPU, is what caps the volume size — so this is always on
    # in the browser bridge.  See nebula3d.run_policy and nebula3d.pipeline._drop_sigma.
    os.environ["NEBULA3D_LOW_MEMORY"] = "1"

    _S.mobile = bool(mobile)
    root = Path(workdir)
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / "processed").mkdir(parents=True, exist_ok=True)
    _S.cfg = ServerConfig(data_root=root)
    _S.input_names = ()
    _vol.set_cache_max(2)
    _dpdf.set_cache_max(1)
    _cons.set_cache_max(1)
    return str(root)


def _clear_caches() -> None:
    # Every caller is about to change the files, or just did: none of the
    # versions given so far stands (see _writes), whoever forgot the mark.
    _S.writes += 1
    _vol.clear_cache()
    _dpdf.clear_cache()
    _cons.clear_cache()


def read_counts_json() -> str:
    """How often this worker read a whole volume or ΔPDF from its file since it
    started, and what its caches hold now: JSON ``{volume_reads, dpdf_reads,
    volumes_cached, dpdfs_cached}``.  A count, for measuring and the tests;
    nothing is loaded or released."""
    return _json({
        "volume_reads": _vol.read_count(), "dpdf_reads": _dpdf.read_count(),
        "volumes_cached": _vol.cached_count(), "dpdfs_cached": _dpdf.cached_count(),
    })


def _release_other_caches(keep: str) -> None:
    """Free the slice/volume caches for views other than *keep* (they're now
    off-screen).

    The three viewers — cleanup slices (``vol``), ΔPDF (``dpdf``), and the
    back-FFT consistency check (``cons``) — are mutually exclusive on screen, so
    when the UI enters one the others' volume-sized caches (up to four volumes
    for a cached reconstruction) are dead weight.  Releasing them here keeps the
    WASM heap's high-water mark to the active view's working set instead of the
    accumulated caches — the headroom the heavy back-FFT round trip needs on a
    large volume.  The cost is a reload of a view's data when the user switches
    back to it, which happens behind that view transition's existing loading
    state (never during slider scrubbing of the active view, whose cache is
    kept).  Called only from the per-view *metadata* entry points (once on view
    entry), never from the per-slice ones.

    What is released is the memory: the volumes and the ΔPDF.  The small
    records computed from a volume (the ring verdicts, the shell floors, the
    holes' texture) stay; no file changes here, and they stand by their file's
    path and date until a call that writes clears them (:func:`_clear_caches`).
    A Pilot check asks for both views' metadata, so dropping them made every
    check compute them again, each a whole-volume read or two.
    """
    if keep != "vol":
        _vol.release_volumes()
    if keep != "dpdf":
        _dpdf.release_data()
    if keep != "cons":
        _cons.clear_cache()


def _safe_stem(name: str) -> str:
    """Filename → a clean stem for the raw ``.nxs`` (drops the extension)."""
    stem = Path(name).name
    # Strip a known volume extension; keep the rest verbatim so condition labels
    # survive for dataset grouping / display.
    for ext in (".nxs", ".hdf5", ".h5", ".txt", ".dat", ".hkl"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    stem = stem.strip() or "volume"
    return stem


def _peek_voxel_count(path: Path) -> tuple[tuple[int, ...], int]:
    """Signal-grid shape + voxel count from HDF5 *metadata* only (no array read).

    Handles both supported layouts — Mantid ``MDHistoWorkspace/data/signal`` (raw
    Mantid files and everything NEBULA3D writes) and the legacy nebula3d
    ``entry/data`` (the NeXus Viewer's hand-off).  Reading ``Dataset.shape``
    never loads the data, so this is safe to call on a volume too large to fit
    in memory.  Returns ``((), 0)`` for an unrecognised file (callers then skip
    the size gate).
    """
    import h5py

    with h5py.File(path, "r") as f:
        if "MDHistoWorkspace" in f:
            shape = tuple(f["MDHistoWorkspace/data/signal"].shape)
        elif "entry" in f and "data" in f["entry"]:
            shape = tuple(f["entry/data"].shape)
        else:
            return (), 0
    n = 1
    for s in shape:
        n *= int(s)
    return shape, n


def _size_gate(n_voxels: int) -> tuple[int, int]:
    """(estimated bytes, ceiling in voxels) for this session's device class."""
    if _S.mobile:
        est = _PHONE_RUNTIME_BYTES + n_voxels * _PHONE_BYTES_PER_VOXEL
        ceiling = (_PHONE_TAB_BUDGET_BYTES - _PHONE_RUNTIME_BYTES) // _PHONE_BYTES_PER_VOXEL
    else:
        est = n_voxels * _PIPELINE_PEAK_BYTES_PER_VOXEL
        ceiling = _BROWSER_PEAK_BUDGET_BYTES // _PIPELINE_PEAK_BYTES_PER_VOXEL
    return est, ceiling


def memory_budget_json() -> str:
    """The budgets the size gate plans with, for the console's memory bar.

    JSON ``{device, heap_budget_bytes, tab_budget_bytes}``.  On a desktop the
    bar shows the pipeline worker's WASM heap against Pyodide's 4 GB ceiling,
    and ``heap_budget_bytes`` is what the gate budgets a run's peak at.  On a
    phone / tablet it shows every worker's heap against ``tab_budget_bytes``,
    the tab-wide budget of :func:`inspect_input` (a target with margin, not the
    OS's limit, which is not published); ``null`` on a desktop.  The pipeline
    worker reads it once at boot (no RPC); nothing here is measured.
    """
    return _json({
        "device": "mobile" if _S.mobile else "desktop",
        "heap_budget_bytes": _BROWSER_PEAK_BUDGET_BYTES,
        "tab_budget_bytes": _PHONE_TAB_BUDGET_BYTES if _S.mobile else None,
    })


def inspect_input(name: str, tmp_path: str) -> str:
    """Pre-flight memory estimate for an uploaded volume (metadata only).

    Reads just the signal-grid shape — never the arrays — so it cannot itself run
    out of memory, then estimates the memory a full run needs and compares it to
    the browser budget: the pipeline's WASM-heap peak on a desktop, the whole
    tab on a phone / tablet (see :func:`setup`).  Returns JSON ``{shape,
    n_voxels, est_peak_mb, ok, message, precision, ceiling_voxels, device}``;
    the engine refuses to load when ``ok`` is false, surfacing *message* instead
    of letting the reduction crash with an opaque numpy ``MemoryError`` — or, on
    a phone, the OS killing the tab and the browser reloading the page.  The
    console turns a refusal into its run-it-locally card (the engine passes
    this report on: web/src/api/browserLimit.ts).
    """
    return _json(_gate_report(name, Path(tmp_path)))


def inspect_dataset_json(dataset_id: str) -> str:
    """The size gate's report (:func:`inspect_input`) for a dataset already in
    the workspace, so the console can say before a run that it will not fit.

    The gate runs at load, but a volume made here never passed it: a regridded
    one (:func:`dataset_regrid_json`) can be larger than the volume it came
    from.  Metadata only, as at load.  The same JSON as :func:`inspect_input`;
    ``ok`` true and ``n_voxels`` 0 when the workspace holds no raw volume for
    the dataset (nothing to estimate).
    """
    cfg = _require_cfg()
    ds = _ds.find_dataset(cfg, dataset_id)
    if ds is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    path = ds.raw_path
    return _json(_gate_report(path.name, path if path.is_file() else None))


def _gate_report(name: str, path: Path | None) -> dict[str, object]:
    """The size gate's verdict on the volume at *path* (None: no volume)."""
    shape, n = _peek_voxel_count(path) if path is not None else ((), 0)
    est_peak, budget_voxels = _size_gate(n)
    ok = n == 0 or n <= budget_voxels

    message = ""
    if not ok:
        dims = "×".join(str(s) for s in shape)
        head = f"“{Path(name).name}” is {dims} ({n / 1e6:.1f} M voxels). "
        # QUICKSTART.md's native route: nebula3d is not on PyPI, so from a clone.
        native = (
            "run the native build, which has no memory limit and opens the same "
            "interface (QUICKSTART.md, “Native — no size limit”):\n"
            "    git clone https://github.com/drthyang/nebula3d && cd nebula3d\n"
            '    pip install -e ".[web]"  &&  make web-install  &&  make ui\n'
            "    nebula3d-web"
        )
        if _S.mobile:
            desktop = _BROWSER_PEAK_BUDGET_BYTES // _PIPELINE_PEAK_BYTES_PER_VOXEL
            message = head + (
                f"On a phone or tablet the in-browser engine takes volumes up to "
                f"about {budget_voxels / 1e6:.0f} M voxels: a run this size would "
                f"need roughly {est_peak / 1e9:.1f} GB, and the browser reloads the "
                f"page, losing the run, once a tab uses more memory than the device "
                f"allows. Open it in a desktop browser (up to about "
                f"{desktop / 1e6:.0f} M voxels), or " + native
            )
        else:
            message = head + (
                f"Reducing it would need roughly {est_peak / 1e9:.1f} GB of browser "
                f"memory — more than the in-browser engine can hold (it targets "
                f"volumes up to about {budget_voxels / 1e6:.0f} M voxels in its "
                f"float32 compute mode). For full-resolution data this large, "
                + native
            )
    return {
        "shape": list(shape),
        "n_voxels": n,
        "est_peak_mb": est_peak / 1e6,
        "ok": ok,
        "message": message,
        # The storage precision this browser session will compute in (native
        # runs default to float64; the ceilings above are the float32 ones).
        "precision": _BROWSER_PRECISION,
        "ceiling_voxels": int(budget_voxels),
        "device": "mobile" if _S.mobile else "desktop",
    }


def _remember_inputs(names_json: str | None) -> None:
    if names_json is not None:
        _S.input_names = tuple(json.loads(names_json))
        _S.cfg = dataclasses.replace(
            _require_cfg(), reserved_stems=tuple({_safe_stem(n) for n in _S.input_names}))


def input_name_json(dataset_id: str) -> str:
    """Resolve an ID to the source name remembered by the page, even if not loaded."""
    cfg = _require_cfg()
    ids = _ds._dataset_ids(set(_ds._dataset_stems(cfg)) | set(cfg.reserved_stems))
    # The last load of a name (or another extension of the same stem) replaces it.
    return _json(next((name for name in reversed(_S.input_names)
                       if ids.get(_safe_stem(name)) == dataset_id), None))


@_writes
def load_input(name: str, tmp_path: str, names_json: str | None = None) -> str:
    """Register an uploaded volume (already written to *tmp_path* in the FS).

    Copies it to ``raw/<stem>.nxs`` (``nebula3d.load`` content-detects Mantid vs
    legacy nebula3d-HDF5, so the ``.nxs`` extension is fine for either) and returns the
    dataset id the viewers will use.  Clears the slice caches so a re-load does
    not serve a previous volume.
    """
    _remember_inputs(names_json)
    cfg = _require_cfg()
    stem = _safe_stem(name)
    dest = cfg.raw_dir / f"{stem}.nxs"
    shutil.copyfile(tmp_path, dest)
    _S.input = dest
    _S.dataset_id = _ds.dataset_id_for(cfg, stem)
    _clear_caches()
    return _S.dataset_id


def select_input(dataset_id: str, names_json: str | None = None) -> str:
    """Make *dataset_id*'s raw volume the input the next run reduces.

    A run reduces ``_S.input``, which :func:`load_input` points at the most
    recent load — not necessarily the dataset selected in the UI once several
    are loaded.  And the JS side can restart this worker (Cancel, or a worker
    crash), which discards the in-memory workspace while the page keeps the
    dataset selected.  So the engine names the dataset before each run.
    Returns JSON ``true`` when the workspace holds its raw volume, ``false``
    when it does not (the engine then reloads the file and runs).
    """
    _remember_inputs(names_json)
    cfg = _require_cfg()
    for ds in _ds.discover_datasets(cfg):
        if ds.id == dataset_id and ds.raw_path.is_file():
            _S.input = ds.raw_path
            _S.dataset_id = ds.id
            return _json(True)
    return _json(False)


@_writes
def make_demo_input(n: int = 161, names_json: str | None = None) -> str:
    """Write the synthetic demo volume to the workspace; return its id.

    The demo for when the user has no data: a simulated rock-salt-type crystal
    with FCC Bragg peaks, chemical short-range order, thermal diffuse
    scattering and planar-order rods, on top of a radial background, an
    incident-beam spot, textured Al powder rings and counting noise, so every
    pipeline stage has something real to act on (see :mod:`nebula3d.demo`).
    It is named ``synthetic_rocksalt`` so it can never pass for measured data.
    ``n`` points per axis over ±4 r.l.u.: the default 161³ (step 0.05 r.l.u.,
    4.2 M voxels) runs the full chain in seconds; the tests use a coarse grid.

    Generated float32 — what the browser computes in — so the generator's
    peak (``data`` + ``sigma`` + one slab) stays half the float64 size; on a
    phone every byte counts toward the one content process the OS kills (and
    the browser reloads) at its memory limit.  The file is the Mantid layout,
    float64 on disk as LoadMD requires (written slab by slab, so no float64
    copy is made); it records float32, which a ``dtype=None`` load restores.
    """
    from nebula3d.demo import demo_volume

    _remember_inputs(names_json)
    cfg = _require_cfg()
    dest = cfg.raw_dir / "synthetic_rocksalt.nxs"
    with whole_file(dest) as part:
        nebula3d.save(demo_volume(n, dtype=np.float32), part)
    _S.input = dest
    _S.dataset_id = _ds.dataset_id_for(cfg, dest.stem)
    _clear_caches()
    return _S.dataset_id


# ---------------------------------------------------------------------------
# Run the pipeline
# ---------------------------------------------------------------------------
class _ParamsNS:
    """Attribute view over the params dict; any unset field reads back as None.

    Matches the Pydantic ``StageParamsIn`` (all fields default to ``None``) that
    :func:`build_params` expects, without importing Pydantic.
    """

    def __init__(self, d: dict[str, object]) -> None:
        self.__dict__.update(d)

    def __getattr__(self, _name: str) -> None:  # only for fields not in __dict__
        return None


def _make_request(params_json: str, flatten_enabled: bool) -> PipelineRunRequest:
    """Duck-typed request for :func:`build_params` from a JSON params dict.

    ``build_params`` only does attribute access, so a namespace stands in for the
    Pydantic ``PipelineRunRequest`` (which we cannot import under Pyodide); the
    cast keeps the type checker happy without a runtime Pydantic dependency.
    """
    raw = json.loads(params_json) if params_json else {}
    req = SimpleNamespace(flatten_enabled=bool(flatten_enabled), params=_ParamsNS(raw))
    return cast("PipelineRunRequest", req)


def _browser_settings(params: object, params_json: str, *, run: bool = False) -> None:
    """The browser policy's part of a call's settings, in one place: its
    storage precision (float32), unless the caller explicitly pinned
    ``"precision"`` in *params_json* (the debug/validation lever used to
    compare the two modes on the same session); and, for a *run* (a run, or
    a restore of a run's outputs, which asks what a run would make), no
    figure: no matplotlib here, and nothing reads the PNG.  The pre-run
    checks keep the settings' figure, as they always did; they draw none."""
    policy = RunPolicy.browser()
    explicit = None
    try:
        explicit = (json.loads(params_json) if params_json else {}).get("precision")
    except (ValueError, AttributeError):
        explicit = None
    params.precision = (  # type: ignore[attr-defined]
        explicit if explicit in ("float64", "float32") else policy.precision)
    if run and not policy.figures:
        params.pdf_check_figure = False  # type: ignore[attr-defined]


def _run_target(
    stages: tuple[str, ...], force: bool,
    tuning_run: str | None, tuning_trial: str | None,
    params: PipelineParams | None = None,
    pdf_configs: tuple[str, ...] | None = None,
) -> tuple[Path, dict[str, Path] | None, bool]:
    """``(proc_dir, inputs, force)`` for a run: ``processed/``, or — for a
    tuning trial — the trial's own folder, reading its inputs from the run
    (mirrors the native ``POST /api/pipeline/run`` with ``tuning``).  A trial
    is forced, unless it is trial 1 and the stage's existing output is what
    it would compute with *params*: that output is then put into the trial
    folder for the run to find (``tuning.reuse_existing_output``;
    *pdf_configs* as it takes them)."""
    cfg = _require_cfg()
    if not tuning_run and not tuning_trial:
        return cfg.processed_dir, None, force
    if not tuning_run or not tuning_trial:
        raise ValueError("a tuning trial needs both a run id and a trial")
    stage, _ = _tune.parse_trial(tuning_trial)
    if set(stages) - set(_tune.TRIAL_PIPELINE_STAGES[stage]):
        raise ValueError(f"a {stage} trial runs only {_tune.TRIAL_PIPELINE_STAGES[stage]}")
    trial_run = _tune.load_run(cfg, tuning_run)
    if trial_run is not None:
        assert _S.input is not None
        _tune.check_input(trial_run, _S.dataset_id or "", _S.input)
    run, proc_dir, inputs = _tune.trial_target(cfg, tuning_run, tuning_trial)
    reused = params is not None and _tune.reuse_existing_output(
        cfg, run, tuning_trial, params, inputs, pdf_configs=pdf_configs)
    return proc_dir, inputs, not reused


@_writes
def run(
    stages_csv: str,
    params_json: str,
    flatten_enabled: bool,
    force: bool = False,
    force_from: str | None = None,
    progress: Callable[[str, str, float | None, str], None] | None = None,
    tuning_run: str | None = None,
    tuning_trial: str | None = None,
) -> str:
    """Run the selected pipeline *stages* on the loaded input; return datasets JSON.

    *stages_csv* is a comma-separated subset of :data:`nebula3d.pipeline.STAGES`
    (empty = all), so the JS caller can drive the pipeline one stage at a time
    and repaint between stages.  *params_json* is the curated ``StageParamsIn``
    override dict; *progress* is an optional JS callback
    ``progress(stage, status, fraction, message)`` streamed during the run.
    *tuning_run* + *tuning_trial* run one tuning trial into its own folder
    (see :mod:`nebula3d.server.tuning`); ``processed/`` is then only read.
    """
    if _S.input is None:
        raise RuntimeError("no input loaded; call load_input() first")
    # Free any volumes the slice viewers have cached: the pipeline needs the
    # whole WASM heap for its own peak, and stale cache entries for outputs
    # this run will overwrite are useless anyway.
    _clear_caches()
    stages = tuple(s for s in (stages_csv.split(",") if stages_csv else [])
                   if s) or STAGES
    params = build_params(_make_request(params_json, flatten_enabled))
    _browser_settings(params, params_json, run=True)
    proc_dir, inputs, force = _run_target(stages, bool(force), tuning_run, tuning_trial,
                                          params)

    cb = None
    if progress is not None:
        def cb(stage: str, status: str, fraction: float | None, message: str) -> None:
            progress(stage, status, fraction, message)  # type: ignore[misc]

    run_pipeline(
        _S.input, params, proc_dir=proc_dir, stages=stages,
        force=bool(force), force_from=force_from, progress=cb, inputs=inputs,
    )
    return datasets_json()


# ---------------------------------------------------------------------------
# Async run — parallel ring removal over the browser worker pool
# ---------------------------------------------------------------------------
#: The stages run_async runs before the rest when the ring stage fans out
#: over the browser's worker pool: the ring stage and every stage before it.
_UP_TO_RINGS: tuple[str, ...] = STAGES[:STAGES.index("rings") + 1]


def _ring_pool_js() -> object | None:
    """The ring-worker pool the JS layer installs on the worker global scope
    (``self.nebulaRingPool``); ``None`` natively or when not installed."""
    try:
        import js  # type: ignore[import-not-found]  # noqa: PLC0415 - Pyodide-only
    except ImportError:
        return None
    return getattr(js, "nebulaRingPool", None)


class _JsPlaneExecutor:
    """`nebula3d.pipeline.PlaneExecutor` over the JS ring-worker pool.

    Plane payloads cross the FFI as JS ``Uint8Array``s (created Python-side via
    ``pyodide.ffi.to_js`` so no PyProxy lingers on the JS side); results come
    back as plain JS objects whose typed arrays are copied into numpy on
    receipt.  Any worker/messaging failure marks the plane infrastructurally
    failed — the driver recomputes it in-process, so the run never breaks.
    """

    def __init__(self, pool: object,
                 progress: Callable[[str, str, float | None, str], None] | None
                 = None) -> None:
        self._pool = pool
        self._progress = progress
        self._reported: set[str] = set()

    def workers(self) -> int:
        try:
            return int(self._pool.readyCount())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - a broken pool is just "no workers"
            return 0

    def _report_infra(self, message: str) -> None:
        """Surface each distinct worker-infrastructure failure once (the plane
        itself is recomputed in-process, but a silent discard would hide e.g. a
        protocol mismatch behind a mysteriously serial run)."""
        if self._progress is None or message in self._reported:
            return
        self._reported.add(message)
        self._progress("rings", "progress", None,
                       f"ring worker degraded ({message}); affected planes "
                       "recomputed in-process")

    async def run(
        self,
        context: RingWorkerContext,
        n_planes: int,
        get_task: Callable[[int], tuple[float, np.ndarray, np.ndarray]],
        apply_result: Callable[[_PlaneResult], None],
    ) -> list[int]:
        import asyncio  # noqa: PLC0415

        from pyodide.ffi import to_js  # type: ignore[import-not-found]  # noqa: PLC0415

        pool = self._pool

        def _u8(buf: bytes | None) -> object | None:
            return None if buf is None else to_js(buf)

        pool.beginStage(  # type: ignore[attr-defined]
            context.scalars_json(),
            _u8(np.ascontiguousarray(context.axis_a, dtype=np.float64).tobytes()),
            _u8(np.ascontiguousarray(context.axis_b, dtype=np.float64).tobytes()),
            _u8(np.ascontiguousarray(context.ub_matrix, dtype=np.float64).tobytes()),
            _u8(None if context.ring_centers is None
                else np.ascontiguousarray(context.ring_centers,
                                          dtype=np.float64).tobytes()),
            _u8(None if context.ring_halfwidths is None
                else np.ascontiguousarray(context.ring_halfwidths,
                                          dtype=np.float64).tobytes()),
            _u8(None if context.ring_ceilings is None
                else np.ascontiguousarray(context.ring_ceilings,
                                          dtype=np.float64).tobytes()),
        )

        failed: list[int] = []
        # Bound in-flight planes so transient JS-side buffers stay a few MB.
        sem = asyncio.Semaphore(max(2, 2 * self.workers()))

        async def one(ip: int) -> None:
            async with sem:
                # EVERYTHING per-plane sits inside the try: a MemoryError while
                # extracting the plane (the very heap-pressure regime this
                # feature targets) must fail one plane — not escape the task,
                # abort the whole gather, and orphan in-flight workers.
                try:
                    sv, d2, m2 = get_task(ip)
                    shape = (int(d2.shape[0]), int(d2.shape[1]))
                    res = await pool.submitPlane(  # type: ignore[attr-defined]
                        ip, float(sv), shape[0], shape[1],
                        # The wire format is explicitly little-endian float64 —
                        # normalise here so a future dtype change upstream can
                        # never silently corrupt the byte protocol.
                        _u8(np.ascontiguousarray(d2, dtype="<f8").tobytes()),
                        _u8(np.ascontiguousarray(m2).astype(np.uint8).tobytes()))
                    if not bool(res.ok):
                        msg = getattr(res, "message", None)
                        if msg:
                            self._report_infra(str(msg))
                        failed.append(ip)
                        return
                    data_2d = np.frombuffer(
                        bytes(res.data.to_py()), dtype="<f8").reshape(shape)
                    mask_js = getattr(res, "mask", None)
                    mask_2d = (None if mask_js is None else np.frombuffer(
                        bytes(mask_js.to_py()), dtype=np.uint8)
                        .reshape(shape).astype(bool))
                    err = getattr(res, "err", None)
                    apply_result((ip, data_2d, mask_2d, bool(res.skipped),
                                  None if err is None else str(err)))
                except Exception as exc:  # noqa: BLE001 - failure → recompute
                    self._report_infra(str(exc))
                    failed.append(ip)

        try:
            await asyncio.gather(*(one(ip) for ip in range(n_planes)))
        finally:
            try:
                pool.endStage()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - teardown is best-effort
                pass
        return failed


@_writes
async def run_async(
    stages_csv: str,
    params_json: str,
    flatten_enabled: bool,
    force: bool = False,
    force_from: str | None = None,
    progress: Callable[[str, str, float | None, str], None] | None = None,
    tuning_run: str | None = None,
    tuning_trial: str | None = None,
) -> str:
    """Async twin of :func:`run` that fans the ring stage out over the browser
    ring-worker pool when one is available (bit-identical results either way).

    Everything else — parameter handling, resume/force semantics, artifacts,
    progress events — matches :func:`run` exactly: when the pool is absent,
    empty, the ring model is a global one, or the ring stage would be skipped
    anyway (:func:`~nebula3d.pipeline.resume_plan` says), this delegates to the
    very same single ``run_pipeline`` call ``run`` makes.  A tuning trial
    (*tuning_run* + *tuning_trial*) writes into its own folder on every path.
    """
    if _S.input is None:
        raise RuntimeError("no input loaded; call load_input() first")
    # Validate up front, exactly like run_pipeline does at its top — the
    # out-of-band ring stage must not burn minutes of compute before a bad
    # force_from raises in the trailing run_pipeline call.
    if force_from is not None and force_from not in STAGES:
        raise ValueError(f"force_from={force_from!r}; choose one of {STAGES}")
    _clear_caches()
    stages = tuple(s for s in (stages_csv.split(",") if stages_csv else [])
                   if s) or STAGES
    params = build_params(_make_request(params_json, flatten_enabled))
    _browser_settings(params, params_json, run=True)

    cb = None
    if progress is not None:
        def cb(stage: str, status: str, fraction: float | None, message: str) -> None:
            progress(stage, status, fraction, message)  # type: ignore[misc]

    # The switches as run_pipeline takes them: an input symmetrized already
    # passes the symmetry average through (run_pipeline decides it again, and
    # logs it, from `params`).
    effective, _ = resolve_symmetry_average(params, _S.input)

    # WebGPU ΔPDF core: split pdf/pdf_check out of the CPU run when the GPU
    # is usable (float32 storage only — the GPU path is f32 end to end).
    gpu = _gpu_js()
    split_pdf = (
        gpu is not None
        and params.precision == "float32"
        and any(st in stages for st in _GPU_STAGES)
        and await _gpu_usable(gpu)
    )
    cpu_stages = (tuple(st for st in stages if st not in _GPU_STAGES)
                  if split_pdf else stages)
    # A reused ΔPDF trial must carry the transform config this run stamps.
    proc_dir, inputs, force = _run_target(
        stages, bool(force), tuning_run, tuning_trial, params,
        (delta_pdf_transform_config(params.delta_pdf) + _GPU_FFT_TOKEN,) if split_pdf else None)
    # The whole run is judged, by the files there now, before any part of it computes.
    plan = resume_plan(_S.input, params, proc_dir=proc_dir, stages=stages,
                       force=bool(force), force_from=force_from, inputs=inputs)
    refuse_out_of_date_inputs(plan)

    executor = None
    pool = _ring_pool_js()
    if (
        pool is not None
        and params.rings.ring_model.strip().lower() in {"patched", "parametric"}
        and "rings" in plan
    ):
        candidate = _JsPlaneExecutor(pool, progress=cb)
        if candidate.workers() > 0:
            executor = candidate

    if executor is None:
        run_pipeline(
            _S.input, params, proc_dir=proc_dir, stages=cpu_stages,
            force=bool(force), force_from=force_from, progress=cb, inputs=inputs,
        )
    else:
        # The symmetry average first (it is in-process anyway), then the ring
        # stage out-of-band, as run_pipeline's stage-1 block runs it (from the
        # volume the chain hands it, finished by the same finish_ring_stage),
        # then the remaining CPU stages in one call with the ring output
        # handed over in memory.
        from nebula3d.pipeline import _run_paths, _stage_input  # noqa: PLC0415

        if "symmetry_average" in cpu_stages:
            run_pipeline(
                _S.input, params, proc_dir=proc_dir, stages=("symmetry_average",),
                force=bool(force), force_from=force_from, progress=cb, inputs=inputs,
            )
        paths = _run_paths(_S.input, effective, proc_dir=proc_dir)
        paths.delta_pdf.parent.mkdir(parents=True, exist_ok=True)
        src = _stage_input("rings", effective, paths, cpu_stages, inputs)
        vol = (_load_run_input(paths.input, effective, progress=cb) if src == paths.input
               else nebula3d.load(src, dtype=effective.np_dtype()))
        out = await remove_rings_async(vol, effective.rings, progress=cb,
                                       plane_executor=executor, sample=paths.input.name)
        finish_ring_stage(out, vol.mask, effective, src, paths, progress=cb)
        del vol
        run_pipeline(
            _S.input, params, proc_dir=proc_dir,
            stages=tuple(st for st in cpu_stages if st not in _UP_TO_RINGS),
            force=bool(force), force_from=force_from, progress=cb,
            carry_in=(paths.ringremoved, out), inputs=inputs,
        )

    if split_pdf:
        done = False
        try:
            done = await _run_pdf_stages_gpu(
                effective, stages, bool(force), force_from, cb, gpu,
                proc_dir=proc_dir, inputs=inputs)
        except FFTOriginError:
            raise  # the grid, not the GPU: the CPU FFT would refuse it too
        except Exception as exc:  # noqa: BLE001 - GPU must never fail the run
            _cb_emit(cb, "pdf", "progress", None,
                     f"WebGPU ΔPDF failed ({exc}); recomputing with the CPU FFT")
        if not done:
            run_pipeline(
                _S.input, params, proc_dir=proc_dir,
                stages=tuple(st for st in stages if st in _GPU_STAGES),
                force=bool(force), force_from=force_from, progress=cb,
                inputs=inputs,
            )
    return datasets_json()


# ---------------------------------------------------------------------------
# WebGPU ΔPDF backend (the FFT core runs on the GPU; everything else CPU)
# ---------------------------------------------------------------------------
#: The stages the WebGPU core computes: the ΔPDF and the stage after it, its
#: check (the stage table's order, nebula3d.stages).
_GPU_STAGES: tuple[str, ...] = STAGES[STAGES.index("pdf"):]

#: Appended to the transform_config stamp so CPU- and GPU-computed ΔPDFs never
#: masquerade as each other in the stale-cache guard (the GPU pads to strict
#: 5-smooth lengths and computes the FFT in f32).
_GPU_FFT_TOKEN = ";fft=webgpu-f32-p5"


def _five_smooth(n: int) -> int:
    """Smallest 5-smooth integer ≥ n (the GPU line kernel's radix set)."""
    m = max(1, int(n))
    while True:
        k = m
        for f in (2, 3, 5):
            while k % f == 0:
                k //= f
        if k == 1:
            return m
        m += 1


def _gpu_js() -> object | None:
    """The GPU backend the JS layer installs (``self.nebulaGpu``); None natively."""
    try:
        import js  # type: ignore[import-not-found]  # noqa: PLC0415 - Pyodide-only
    except ImportError:
        return None
    return getattr(js, "nebulaGpu", None)


async def _gpu_usable(gpu: object) -> bool:
    try:
        if bool(gpu.available()):  # type: ignore[attr-defined]
            return True
        status = await gpu.init()  # type: ignore[attr-defined]
        return bool(getattr(status, "available", False))
    except Exception:  # noqa: BLE001 - any GPU trouble is just "not usable"
        return False


async def _gpu_forward(gpu: object, plan: object) -> np.ndarray | None:
    """Run the forward FFT core on the GPU; returns the padded real volume.

    The complex intermediates never touch the wasm heap — only the compact
    input (float32) goes up and the padded real result (float32) comes back.
    """
    from pyodide.ffi import create_proxy, to_js  # type: ignore[import-not-found]  # noqa: PLC0415

    data32 = np.ascontiguousarray(plan.data, dtype=np.float32)  # type: ignore[attr-defined]
    plan.data = np.empty((0, 0, 0), dtype=np.float32)  # type: ignore[attr-defined]
    padded = [int(x) for x in plan.padded_shape]  # type: ignore[attr-defined]
    lo = [int(pw[0]) for pw in plan.pad_width]  # type: ignore[attr-defined]
    out = np.zeros(tuple(padded), dtype=np.float32)
    dp, op = create_proxy(data32), create_proxy(out)
    try:
        ok = await gpu.forwardDpdf(  # type: ignore[attr-defined]
            dp, op, to_js([int(x) for x in data32.shape]), to_js(padded),
            to_js(lo))
    finally:
        dp.destroy()
        op.destroy()
    if not bool(ok):
        plan.data = data32  # type: ignore[attr-defined]  # restore for CPU retry
        return None
    return out


async def _gpu_inverse(gpu: object, dpdf: object) -> HKLVolume | None:
    """Run the inverse FFT core on the GPU; returns the reconstruction.

    Consumes ``dpdf.data`` (the padded ΔPDF) once uploaded — the CPU fallback
    path recomputes the ΔPDF from disk if the GPU refuses mid-way.
    """
    from pyodide.ffi import create_proxy, to_js  # type: ignore[import-not-found]  # noqa: PLC0415

    from nebula3d.analysis.delta_pdf import _finish_inverse  # noqa: PLC0415

    padded = [int(x) for x in dpdf.data.shape]  # type: ignore[attr-defined]
    crop_lo = [int(pw[0]) for pw in dpdf.pad_width]  # type: ignore[attr-defined]
    out_shape = [int(x) for x in dpdf.cropped_shape]  # type: ignore[attr-defined]
    data32 = np.ascontiguousarray(dpdf.data, dtype=np.float32)  # type: ignore[attr-defined]
    dpdf.data = np.empty((0, 0, 0), dtype=np.float32)  # type: ignore[attr-defined]
    out = np.zeros(tuple(out_shape), dtype=np.float32)
    dp, op = create_proxy(data32), create_proxy(out)
    try:
        ok = await gpu.inverseDpdf(  # type: ignore[attr-defined]
            dp, op, to_js(padded), to_js(crop_lo), to_js(out_shape))
    finally:
        dp.destroy()
        op.destroy()
    if not bool(ok):
        return None
    del data32
    # _finish_inverse adds the subtracted mean back after deapodizing.
    return _finish_inverse(dpdf, out, deapodize=True,  # type: ignore[arg-type]
                           add_back_smooth_bg=True, window_floor=1e-3)


def _cb_emit(cb: object, stage: str, status: str, fraction: float | None,
             message: str) -> None:
    if cb is not None:
        cb(stage, status, fraction, message)  # type: ignore[operator]


async def _run_pdf_stages_gpu(
    params: object, stages: tuple[str, ...], force: bool,
    force_from: str | None, cb: object, gpu: object,
    proc_dir: Path | None = None, inputs: dict[str, Path] | None = None,
) -> bool:
    """The ΔPDF and its check with the GPU's FFT core, after the CPU stages
    of the run (*stages*) ran.  What it computes and what it reuses is
    :func:`~nebula3d.pipeline.resume_plan`'s decision, as for the CPU run; it
    writes what the run writes (``write_pdf_stage``, ``write_check_stage``).

    Returns False whenever the GPU cannot serve this volume — the caller then
    runs the same stages through the normal CPU ``run_pipeline`` path.
    """
    from nebula3d.analysis.delta_pdf import (  # noqa: PLC0415
        DeltaPDF,
        _finish_forward,
        _prepare_forward,
    )
    from nebula3d.pipeline import (  # noqa: PLC0415
        FORCED_REASON,
        _drop_sigma,
        _passed_through_notice,
        _pdf_reason,
        _pdf_source_record,
        _run_paths,
        _stage_input,
        window_operations,
        write_check_stage,
        write_pdf_stage,
    )

    cfg = _require_cfg()
    assert _S.input is not None
    run_params = cast(PipelineParams, params)
    proc = proc_dir or cfg.processed_dir
    paths = _run_paths(_S.input, run_params, proc_dir=proc)
    p = params.delta_pdf  # type: ignore[attr-defined]

    # The volume run_pipeline's ΔPDF stage would read: the stages switched off
    # passed through, a tuning trial's input from its run (`inputs`).
    pdf_input = _stage_input("pdf", run_params, paths, stages, inputs)
    if pdf_input == paths.input or not pdf_input.exists():
        return False  # the raw input (its edge trim), or none → the CPU path
    gpu_cfg = delta_pdf_transform_config(p) + _GPU_FFT_TOKEN
    # What to compute: the run's rule (resume_plan), asked about this path's
    # own stages only.  The CPU stages before them are the CPU run's to
    # decide (it ran them already): their state never decides here, as
    # before; and with them left out, resume_plan reads the ΔPDF's input
    # from disk, the volume found above.  A ΔPDF this core made (its own
    # stamp) follows; one the CPU made is made again.  The check writes no
    # figure here (below): its JSON is its whole output.
    plan = resume_plan(_S.input, dataclasses.replace(run_params, pdf_check_figure=False),
                       proc_dir=proc, stages=tuple(s for s in stages if s in _GPU_STAGES),
                       force=force, force_from=force_from,
                       inputs=inputs, pdf_configs=(gpu_cfg,))
    # A ΔPDF or check that would read an out-of-date output this path does not
    # make again refuses, as run_pipeline does (THY-121).
    refuse_out_of_date_inputs(plan)

    async def forward_dpdf(vol: HKLVolume, say: ProgressFn | None = None) -> DeltaPDF | None:
        plan = _prepare_forward(
            vol, apodization=p.apodization, gaussian_sigma=p.gaussian_sigma,
            zero_pad=p.zero_pad, subtract_mean=p.subtract_mean,
            real_space_angstrom=True, crop_hkl=p.crop_hkl, q_band=p.q_band,
            subtract_smooth_bg=p.subtract_smooth_bg,
            window_shape=p.window_shape,
            support=vol.mask if p.window_support else None,
            fast_len=_five_smooth,
            symmetry_ops=window_operations(run_params, vol, pdf_input, paths.input,
                                           progress=say))
        padded_real = await _gpu_forward(gpu, plan)
        if padded_real is None:
            return None
        return _finish_forward(plan, padded_real)

    dpdf: DeltaPDF | None = None
    pdf_vol: HKLVolume | None = None
    if "pdf" in stages:
        reason = plan.get("pdf")
        if reason is None:
            _cb_emit(cb, "pdf", "skip", None,
                     f"{paths.delta_pdf.name} is current")
        else:
            # A ΔPDF on disk that does not follow is said to be stale, forced
            # or not (the CPU run says it only when not forced).
            if paths.delta_pdf.exists() and (
                    reason != FORCED_REASON
                    or _pdf_reason(run_params, paths, pdf_input, (gpu_cfg,)) is not None):
                _cb_emit(cb, "pdf", "progress", None,
                         f"{paths.delta_pdf.name} stale — recomputing")
            source_record = _pdf_source_record(pdf_input, run_params, paths)
            notice = _passed_through_notice(run_params, "pdf", pdf_input)
            if notice is not None:
                _cb_emit(cb, "pdf", "progress", None, notice)
            _cb_emit(cb, "pdf", "start", None,
                     f"3D-ΔPDF FFT (apodize={p.apodization}) [WebGPU]")
            pdf_vol = nebula3d.load(pdf_input, dtype=run_params.np_dtype())
            dpdf = await forward_dpdf(pdf_vol, lambda *said: _cb_emit(cb, *said))
            if dpdf is None:
                return False
            if dpdf.window_note:  # why "auto" did not reach as far as the box
                _cb_emit(cb, "pdf", "progress", None, dpdf.window_note)
            write_pdf_stage(dpdf, pdf_vol, run_params, pdf_input, paths,
                            source_record=source_record, transform_config=gpu_cfg)
            _cb_emit(cb, "pdf", "done", 1.0,
                     f"ΔPDF complete (|Q|max {dpdf.q_max:.2f} Å⁻¹, "
                     f"shape {dpdf.data.shape}) [WebGPU]")
            if current_policy().lean_memory:
                pdf_vol = _drop_sigma(pdf_vol)

    if "pdf_check" in stages and run_params.pdf_check_enabled:
        if "pdf_check" not in plan:
            _cb_emit(cb, "pdf_check", "skip", None,
                     f"{paths.pdf_check_json.name} exists")
            return True
        _cb_emit(cb, "pdf_check", "start", None,
                 "back-FFT round-trip consistency check [WebGPU]")
        if pdf_vol is None:
            pdf_vol = nebula3d.load(pdf_input, dtype=run_params.np_dtype())
            if current_policy().lean_memory:
                pdf_vol = _drop_sigma(pdf_vol)
        if dpdf is None:
            dpdf = await forward_dpdf(pdf_vol)
            if dpdf is None:
                return False
        recon = await _gpu_inverse(gpu, dpdf)
        if recon is None:
            return False
        # figure_path=None: the PNG is a native-only artifact (nothing in the
        # web app reads it) and rendering it would drag matplotlib (~9 MB of
        # wheels) into the Pyodide boot.
        metrics = pdf_consistency_check(
            pdf_vol, dpdf, p, figure_path=None, recon=recon)
        write_check_stage(metrics, paths)
        _cb_emit(cb, "pdf_check", "done", 1.0,
                 f"back-FFT vs data: r={metrics['pearson_r']:.5f}, "
                 f"normalised RMS={metrics['normalized_rms']:.3e}")
    elif "pdf_check" in stages:
        _cb_emit(cb, "pdf_check", "skip", None, "consistency check disabled")
    return True



# ---------------------------------------------------------------------------
# JSON helpers (sanitise non-finite floats so JSON.parse in the browser is happy)
# ---------------------------------------------------------------------------
def _finite(obj: object) -> object:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_finite(v) for v in obj]
    return obj


def _json(obj: object) -> str:
    return json.dumps(_finite(obj))


# ---------------------------------------------------------------------------
# Datasets
# ---------------------------------------------------------------------------
def _dataset_dict(ds: _ds.Dataset) -> dict[str, object]:
    stages = [
        {"name": s.name, "exists": s.exists, "kind": s.kind,
         "volume_id": f"{ds.id}.{s.name}", "mtime": _ds.output_mtime(s),
         "source": _ds.output_source(ds, s)}
        for s in ds.stages
    ]
    # The raw input's size; its mtime here is when the browser copied it into
    # the in-memory filesystem, not the file's own, so it is not reported.
    raw = _ds.raw_file_stat(ds.raw_path)
    return {
        "id": ds.id, "temperature": ds.temperature, "raw_name": ds.raw_name,
        "stem": ds.stem, "stages": stages,
        "raw_file": {"size": raw[0], "mtime": None} if raw else None,
    }


def datasets_json() -> str:
    """List discovered datasets + per-stage status (mirrors GET /api/datasets)."""
    cfg = _require_cfg()
    return _json([_dataset_dict(ds) for ds in _ds.discover_datasets(cfg)])


def dataset_json(dataset_id: str) -> str:
    """One dataset, tuning views included (mirrors GET /api/datasets/{id})."""
    ds = _ds.find_dataset(_require_cfg(), dataset_id)
    if ds is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return _json(_dataset_dict(ds))


def stale_outputs_json(dataset_id: str, params_json: str, flatten_enabled: bool) -> str:
    """The outputs a run with these settings would make again, and why
    (mirrors POST /api/pipeline/stale).  A ΔPDF the WebGPU core made, with its
    own transform stamp, follows as well as one the CPU made: which one the
    run uses is decided when it runs."""
    cfg = _require_cfg()
    ds = _ds.find_dataset(cfg, dataset_id)
    if ds is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    params = build_params(_make_request(params_json, flatten_enabled))
    # As a browser run is set (its storage precision above all: an output
    # written in another precision is made again, THY-121).
    _browser_settings(params, params_json, run=True)
    cpu = delta_pdf_transform_config(params.delta_pdf)
    return _json({"stale": _ds.stale_outputs(cfg, ds, params,
                                             pdf_configs=(cpu, cpu + _GPU_FFT_TOKEN))})


# ---------------------------------------------------------------------------
# Outputs set aside before a run that may be put back (mirror the native
# /api/pipeline/set-aside endpoints; nebula3d.server.setaside)
# ---------------------------------------------------------------------------
def _own_dataset(dataset_id: str) -> _ds.Dataset:
    ds = _ds.find_dataset(_require_cfg(), dataset_id)
    if ds is None or ds.artifacts is not None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return ds


@_writes
def set_aside_json(dataset_id: str, from_stage: str) -> str:
    """Set aside the dataset's outputs from *from_stage* on; JSON
    ``{set_aside, reason, files, bytes}``.  Nothing is set aside on a phone or
    tablet, or when the files are over :data:`_SET_ASIDE_MAX_BYTES`."""
    cfg = _require_cfg()
    ds = _own_dataset(dataset_id)
    if _S.mobile:
        _aside.discard(cfg, ds.id)
        return _json({"set_aside": False, "files": [], "bytes": 0,
                      "reason": "not on a phone or tablet: the tab's memory is budgeted"})
    return _json(_aside.set_aside(cfg, ds.id, ds.raw_path, from_stage,
                                  max_bytes=_SET_ASIDE_MAX_BYTES).as_dict())


@_writes
def set_aside_restore_json(dataset_id: str, params_json: str, flatten_enabled: bool) -> str:
    """Put back what was set aside, for these settings; JSON ``{restored,
    reason, files}``.  Restored only when a run with them would then compute
    nothing (a ΔPDF the WebGPU core made follows as one the CPU made, as in
    :func:`stale_outputs_json`)."""
    cfg = _require_cfg()
    ds = _own_dataset(dataset_id)
    try:
        params = build_params(_make_request(params_json, flatten_enabled))
    except ValueError:
        _aside.discard(cfg, ds.id)
        raise
    _browser_settings(params, params_json, run=True)
    cpu = delta_pdf_transform_config(params.delta_pdf)
    out = _aside.restore(cfg, ds.id, ds.raw_path, params,
                         pdf_configs=(cpu, cpu + _GPU_FFT_TOKEN))
    _clear_caches()  # the outputs changed under any cached volume
    return _json(out.as_dict())


@_writes
def set_aside_discard_json(dataset_id: str) -> str:
    """Delete what was set aside for the dataset; JSON ``{discarded}``."""
    cfg = _require_cfg()
    ds = _ds.find_dataset(cfg, dataset_id)
    return _json({"discarded": ds is not None and _aside.discard(cfg, ds.id)})


# ---------------------------------------------------------------------------
# Tuning runs (mirror the native /api/tuning endpoints)
# ---------------------------------------------------------------------------
@_writes
def tuning_start_json(dataset_id: str, first_stage: str) -> str:
    """Create a tuning-run folder; JSON ``{run_id, dataset_id}``."""
    cfg = _require_cfg()
    ds = _ds.find_dataset(cfg, dataset_id)
    if ds is None or _tune.parse_view_id(dataset_id) is not None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    run = _tune.new_run(cfg, ds.id, ds.raw_path, first_stage)
    return _json({"run_id": run.id, "dataset_id": _tune.view_id(ds.id, run.id)})


@_writes
def tuning_promote_json(run_id: str, trial: str) -> str:
    """Copy a trial into its run's chain; JSON ``{run_id, trial, files, dataset_id}``."""
    cfg = _require_cfg()
    files = _tune.promote(cfg, run_id, trial)
    run = _tune.load_run(cfg, run_id)
    assert run is not None
    _clear_caches()  # the chain's volumes changed under any cached slices
    return _json({"run_id": run_id, "trial": trial, "files": files,
                  "dataset_id": _tune.view_id(run.dataset_id, run_id)})


def bragg_profile_json(dataset_id: str) -> str:
    """Per-peak Bragg punch metadata (mirrors GET /api/bragg/{id}/profile).

    The punch stage writes ``*_profile.json`` next to its output volume — in
    the browser that is the Pyodide virtual FS — so this only re-reads a small
    JSON file, through the server's own helper
    (:func:`nebula3d.server.modulation.bragg_profile_payload`): the
    ``has_profile: false`` shape, ``node_test`` (the nodes the punch's node
    test could not judge) and ``modulation`` (what its search left alone) are
    the native endpoint's.
    """
    out = _mod.bragg_profile_payload(_require_cfg(), dataset_id)
    if out is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return _json(out)


def modulation_check_json(body_json: str) -> str:
    """What a declared modulation means before a run (mirrors
    POST /api/modulation/check): *body_json* holds ``modulation``, ``cell``
    and ``symmetry_ops``, as the endpoint's body does."""
    body = json.loads(body_json or "{}")
    if not isinstance(body, dict):
        raise ValueError("the check takes a JSON object")
    return _json(_mod.check_payload(body.get("modulation"), cell=body.get("cell"),
                                    symmetry_ops=body.get("symmetry_ops")))


def modulation_labels_slice(dataset_id: str, plane: str, value: float,
                            interp: bool = False) -> bytes:
    """Which protected position each voxel of a slice of the punched stage
    lies in, from the punch's record (mirrors
    GET /api/modulation/{id}/labels): the slice wire format, its ``legend``
    in the header."""
    out = _mod.labels_envelope(_require_cfg(), dataset_id, plane, float(value), bool(interp))
    if out is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return out


def ring_diagnostics_json(dataset_id: str) -> str:
    """The ring removal's record (mirrors GET /api/rings/{id}/diagnostics): the
    ring candidates it detected and could not confirm on its grid, which it did
    not subtract.  The ring stage writes ``*_diagnostics.json`` next to its output
    volume (here the Pyodide virtual FS), so this only re-reads a small JSON
    file, through the same helper as the server (:mod:`nebula3d.server.rings`)."""
    out = _rings.saved_ring_diagnostics(_require_cfg(), dataset_id)
    if out is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return _json(out)


def _resolve(volume_id: str, kind: str) -> _ds.StageStatus:
    cfg = _require_cfg()
    stage = _ds.resolve_volume(cfg, volume_id)
    if stage is None:
        raise KeyError(f"unknown volume id {volume_id!r}")
    if not stage.path.exists():
        raise FileNotFoundError(f"stage output not found for {volume_id!r}")
    if stage.kind != kind:
        raise ValueError(f"{volume_id!r} is a {stage.kind} volume, expected {kind}")
    return stage


# ---------------------------------------------------------------------------
# Reciprocal-space (HKL) volumes
# ---------------------------------------------------------------------------
def volume_meta_json(volume_id: str) -> str:
    """Metadata for an HKL stage (mirrors GET /api/volumes/{id}/meta)."""
    _release_other_caches("vol")  # entering the cleanup view: drop ΔPDF/consistency
    stage = _resolve(volume_id, "hkl")
    m = _vol.volume_meta(stage.path)
    m.update(id=volume_id, stage=stage.name, kind=stage.kind)
    return _json(m)


def volume_slice(volume_id: str, plane: str, value: float, interp: bool = False
                 ) -> bytes:
    """Binary slice envelope of an HKL stage (mirrors /api/volumes/{id}/slice)."""
    stage = _resolve(volume_id, "hkl")
    return _vol.slice_envelope(stage.path, plane=plane, value=float(value),
                               interp=bool(interp))


def _cuts(cuts_json: str, width: int) -> list[list[Any]]:
    """The cuts of a several-slices call: a JSON list of *width*-long lists."""
    cuts = json.loads(cuts_json)
    if not isinstance(cuts, list) or not all(
            isinstance(c, list) and len(c) == width for c in cuts):
        raise ValueError(f"the cuts are a list of {width}-item lists")
    return cuts


def _pack_slices(version: str, slices: list[bytes | Exception]) -> bytes:
    """Several slice envelopes as one answer:

        [uint32 LE: header_len][JSON header][the envelopes, one after another]

    The header's ``items`` has one entry per cut, in order: ``{"bytes": n}``,
    the length of its envelope, or ``{"error": message}`` for a cut that
    failed (it has no envelope; the caller asks for that cut alone to get the
    error as the one-slice call raises it).  ``version`` is the file's
    (:func:`_file_version`) as these slices were read from it: taken in this
    same call, which nothing can interrupt."""
    items = [{"error": f"{type(x).__name__}: {x}"} if isinstance(x, Exception)
             else {"bytes": len(x)} for x in slices]
    header = json.dumps({"version": version, "items": items}).encode("utf-8")
    return b"".join([struct.pack("<I", len(header)), header,
                     *(x for x in slices if not isinstance(x, Exception))])


def volume_slices(volume_id: str, cuts_json: str) -> bytes:
    """Several slices of one HKL stage in one call, for a check that reads
    more than one plane of a volume: the volume is read once for all of them,
    whatever the worker's cache held before.  *cuts_json* is a JSON list of
    ``[plane, value, interp]``; the answer (:func:`_pack_slices`) holds, for
    each, the very envelope :func:`volume_slice` gives."""
    # An unknown or missing volume fails the call, as one slice does.
    version = _file_version(_resolve(volume_id, "hkl").path)
    out: list[bytes | Exception] = []
    for plane, value, interp in _cuts(cuts_json, 3):
        try:
            out.append(volume_slice(volume_id, str(plane), float(value), bool(interp)))
        except Exception as exc:  # noqa: BLE001 — the cut's own error, the others still come
            out.append(exc)
    return _pack_slices(version, out)


def slice_version_json(volume_id: str) -> str:
    """The version (:func:`_file_version`) of the file a stage's slices are
    read from, HKL or ΔPDF: JSON ``{"version": text}``, or ``null`` for a
    volume that is unknown or not there.  The page asks at every check, and
    reuses a slice it fetched only when the version it was read under
    (:func:`volume_slices`, :func:`dpdf_slices`) is this one, to the letter.
    Reads no volume data and touches no cache."""
    stage = _ds.resolve_volume(_require_cfg(), volume_id)
    if stage is None or not stage.path.exists():
        return _json({"version": None})
    return _json({"version": _file_version(stage.path)})


# ---------------------------------------------------------------------------
# Real-space ΔPDF
# ---------------------------------------------------------------------------
def volume_coverage_json(volume_id: str, edge_trim: int = 1) -> str:
    """Where an HKL stage's counts begin and end in |Q| (mirrors
    GET /api/volumes/{id}/coverage)."""
    stage = _resolve(volume_id, "hkl")
    m = _vol.volume_coverage(stage.path, edge_trim if stage.name == "raw" else None)
    return _json({**m, "id": volume_id})


def _parse_cell(cell: str) -> tuple[int, int, int]:
    """``"2,2,2"`` → (2, 2, 2): the Bragg nodes' spacing, three positive integers."""
    try:
        nodes = tuple(int(x) for x in str(cell).split(","))
    except ValueError as exc:
        raise ValueError(f"cell must be three positive integers, not {cell!r}") from exc
    if len(nodes) != 3 or min(nodes) < 1:
        raise ValueError(f"cell must be three positive integers, not {cell!r}")
    return nodes[0], nodes[1], nodes[2]


def volume_ub_check_json(volume_id: str, cell: str = "1,1,1",
                         q_max: float | None = None) -> str:
    """Whether an HKL stage's UB puts its Bragg peaks on their nodes (mirrors
    GET /api/volumes/{id}/ub)."""
    stage = _resolve(volume_id, "hkl")
    nodes = _parse_cell(cell)
    m = _vol.volume_ub_check(stage.path, nodes, None if q_max is None else float(q_max))
    return _json({**m, "id": volume_id})


@_writes
def volume_laue_compare_json(volume_id: str, params_json: str = "{}", extra_json: str = "[]",
                             progress: Callable[[float, str], None] | None = None) -> str:
    """Every candidate Laue class of an HKL stage compared by R_int, with the
    rule's suggestion (mirrors POST /api/volumes/{id}/laue-compare: the same
    payload, and the same refusal of a volume symmetrized already).

    *params_json* is the run's curated ``StageParamsIn`` (its edge trim, punch
    cell and punch footprint), *extra_json* a list of custom classes to compare
    beside the presets, *progress* ``(fraction, message)`` — the worker posts
    it as the comparison's progress.  The volume is read in the browser's
    float32, as a run reads it; the viewers' cached volumes are dropped first,
    as a run drops them, since the comparison holds its own copy.
    """
    stage = _resolve(volume_id, "hkl")
    params = build_params(_make_request(params_json, True))
    _browser_settings(params, params_json)
    extra = json.loads(extra_json) if extra_json else []
    _clear_caches()

    def cb(fraction: float, message: str) -> None:
        if progress is not None:
            progress(float(fraction), str(message))

    out = _laue.laue_compare(stage.path, params, extra=[str(x) for x in extra or []],
                             progress=cb)
    return _json({**out, "id": volume_id})


@_writes
def dataset_regrid_json(dataset_id: str, cell: str = "1,1,1", q_max: float | None = None,
                        symmetrise: bool = False) -> str:
    """Regrid a dataset's raw volume onto its refined UB, as a new dataset
    beside it (mirrors POST /api/datasets/{id}/regrid: the same fields, and a
    refusal as data, ``written`` false).

    The new file is written into the workspace's ``raw/``, where
    :func:`load_input` puts an uploaded volume, and registered as an input the
    same way (:func:`select_input`): the dataset listing shows it, and a run
    can reduce it.  It lives in Pyodide's in-memory filesystem only, like
    every file here: a restarted worker loses it, and :func:`select_input`
    then reports ``false`` for it.  The browser computes in float32, as its
    runs do, so the volume is loaded and written in float32.
    """
    cfg = _require_cfg()
    if _ds.find_dataset(cfg, dataset_id) is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    nodes = _parse_cell(cell)
    limit = None if q_max is None else float(q_max)
    if limit is not None and not (math.isfinite(limit) and limit > 0):
        raise ValueError(f"q_max must be positive, not {q_max!r}")
    # The regrid reads the volume itself and holds it twice (source and
    # regridded): drop the viewers' cached volumes first, as a run does.
    _clear_caches()
    out = _regrid.regrid_dataset_out(cfg, dataset_id, nodes, limit, bool(symmetrise),
                                     dtype=np.dtype(_BROWSER_PRECISION))
    if out["written"] and json.loads(select_input(out["dataset_id"])) is not True:
        raise RuntimeError(f"{out['file']} was written but is not listed as a dataset")
    return _json(out)


def volume_ring_isotropy_json(volume_id: str, q: str, fwhm: str) -> str:
    """Which shells of an HKL stage are powder rings (mirrors
    GET /api/volumes/{id}/rings)."""
    stage = _resolve(volume_id, "hkl")
    m = _vol.volume_ring_isotropy(stage.path, _vol.parse_ring_shells(q, fwhm))
    return _json({**m, "id": volume_id})


@_writes
def volume_ring_survey_json(volume_id: str, slice_axis: str = "H", edge_trim: int = 1) -> str:
    """The pre-run powder ring survey of an HKL stage, the raw volume before a
    run, nothing removed (mirrors GET /api/volumes/{id}/ring-survey). The
    survey loads its own copy of the volume, as a run does, in the browser's
    float32: the viewers' cached volumes are dropped first, as a run drops
    them, so the heap holds one volume at a time."""
    stage = _resolve(volume_id, "hkl")
    _clear_caches()
    m = _vol.volume_ring_survey(stage.path, slice_axis=slice_axis, edge_trim=int(edge_trim),
                                precision=_BROWSER_PRECISION)
    return _json({**m, "id": volume_id})


@_writes
def volume_bragg_sense_json(volume_id: str, params_json: str = "{}") -> str:
    """The pre-run Bragg sensing of an HKL stage, the raw volume before a run,
    nothing punched (mirrors POST /api/volumes/{id}/bragg-sense). *params_json*
    is the run's curated ``StageParamsIn`` (its edge trim and punch settings).
    The sensing loads its own copy of the volume, as a run does, in the
    browser's float32: the viewers' cached volumes are dropped first, as a run
    drops them, so the heap holds one volume at a time."""
    from nebula3d.server.bragg import volume_bragg_sense

    stage = _resolve(volume_id, "hkl")
    params = build_params(_make_request(params_json, True))
    _browser_settings(params, params_json)
    _clear_caches()
    return _json({**volume_bragg_sense(stage.path, params), "id": volume_id})


def volume_shell_floors_json(volume_id: str, q_step: float | None = None,
                             percentile: float | None = None,
                             min_count: int | None = None) -> str:
    """The floor of every |Q| shell of an HKL stage over the whole volume, and
    of the flatten's input for the flattened stage (mirrors
    GET /api/volumes/{id}/shell-floors: the same fields).  Low-memory mode, as
    every bridge call: the volumes are read a slab at a time."""
    stage = _resolve(volume_id, "hkl")
    pair = _ds.flatten_input_of(_require_cfg(), volume_id)
    m = _vol.volume_shell_floors(
        stage.path, pair[1].path if pair else None,
        q_step=None if q_step is None else float(q_step),
        percentile=None if percentile is None else float(percentile),
        min_count=None if min_count is None else int(min_count))
    return _json({"id": volume_id, "before_id": pair[0] if pair else None, **m})


def volume_texture_json(volume_id: str, limit: int = 20, min_sigma: float | None = None,
                        one_way: float | None = None, min_holes: int | None = None,
                        floor: float | None = None) -> str:
    """Whether the backfill's fills sit systematically off the diffuse around
    their holes, on every punch hole of a backfilled stage with its 3-D rim,
    against the dataset's punched stage (mirrors
    GET /api/volumes/{id}/texture: the same fields).  Low-memory mode, as
    every bridge call: the holes are labelled a slab at a time."""
    stage = _resolve(volume_id, "hkl")
    if stage.name != "backfilled":
        raise ValueError(
            f"the fills' texture is measured on a backfilled stage, not {stage.name!r}")
    pair = _ds.punched_stage_of(_require_cfg(), volume_id)
    if pair is None:
        raise FileNotFoundError(f"no punched stage on disk for {volume_id!r}")
    m = _vol.volume_texture(
        stage.path, pair[1].path, limit=int(limit),
        min_sigma=None if min_sigma is None else float(min_sigma),
        one_way=None if one_way is None else float(one_way),
        min_holes=None if min_holes is None else int(min_holes),
        floor=None if floor is None else float(floor))
    return _json({"id": volume_id, "punched_id": pair[0], **m})


def dpdf_meta_json(volume_id: str) -> str:
    """Metadata for a ΔPDF stage (mirrors GET /api/deltapdf/{id}/meta)."""
    _release_other_caches("dpdf")  # entering the ΔPDF view: drop cleanup/consistency
    stage = _resolve(volume_id, "delta_pdf")
    m = _dpdf.dpdf_meta(stage.path)
    m["id"] = volume_id
    return _json(m)


def dpdf_slice(volume_id: str, plane: str, value: float) -> bytes:
    """Binary slice envelope of a ΔPDF stage (mirrors /api/deltapdf/{id}/slice)."""
    stage = _resolve(volume_id, "delta_pdf")
    return _dpdf.dpdf_slice_envelope(stage.path, plane=plane, value=float(value))


def dpdf_slices(volume_id: str, cuts_json: str) -> bytes:
    """Several sections of one ΔPDF in one call (as :func:`volume_slices`):
    *cuts_json* is a JSON list of ``[plane, value]``, and each envelope is the
    one :func:`dpdf_slice` gives."""
    version = _file_version(_resolve(volume_id, "delta_pdf").path)
    out: list[bytes | Exception] = []
    for plane, value in _cuts(cuts_json, 2):
        try:
            out.append(dpdf_slice(volume_id, str(plane), float(value)))
        except Exception as exc:  # noqa: BLE001 — the cut's own error, the others still come
            out.append(exc)
    return _pack_slices(version, out)


def dpdf_features_json(volume_id: str, min_sigma: float = 5.0, limit: int = 12) -> str:
    """The ΔPDF's strongest extrema, grouped by the point group its data were
    symmetrised with (declared by the volume it was made from, or the
    dataset's raw file), else by sign, length and size (mirrors
    GET /api/deltapdf/{id}/features)."""
    if not float(min_sigma) > 0 or int(limit) < 1:
        raise ValueError("min_sigma must be positive and limit at least 1")
    stage = _resolve(volume_id, "delta_pdf")
    m = _dpdf.dpdf_features(stage.path, float(min_sigma), int(limit),
                            declared_by=_ds.symmetry_declared_by(_require_cfg(), volume_id))
    return _json({**m, "id": volume_id})


def dpdf_pair_signal(volume_id: str, body_json: str) -> bytes:
    """The ΔPDF at each of a structure's pair vectors, in robust σ (mirrors
    POST /api/deltapdf/{id}/pair-signal): *body_json* holds ``diffs`` and
    ``lat``, as the endpoint's body does."""
    body = json.loads(body_json or "{}")
    if not isinstance(body, dict):
        raise ValueError("the request is a JSON object with diffs and lat")
    stage = _resolve(volume_id, "delta_pdf")
    return _dpdf.dpdf_pair_signal_envelope(stage.path, body.get("diffs"), body.get("lat"))


def dpdf_correlation_lengths_json(volume_id: str, body_json: str = "{}") -> str:
    """How far the ΔPDF's correlations reach, fitted (mirrors
    POST /api/deltapdf/{id}/correlation-lengths): *body_json* holds the fit's
    settings, as the endpoint's body does."""
    body = json.loads(body_json or "{}")
    if not isinstance(body, dict):
        raise ValueError("the request is a JSON object of the fit's settings")
    stage = _resolve(volume_id, "delta_pdf")
    out = _dpdf.dpdf_correlation_lengths(
        stage.path, {k: v for k, v in body.items() if v is not None},
        declared_by=_ds.symmetry_declared_by(_require_cfg(), volume_id))
    return _json({**out, "id": volume_id})


# ---------------------------------------------------------------------------
# Back-FFT consistency check
# ---------------------------------------------------------------------------
def _band(lo: float | None, hi: float | None) -> tuple[float, float] | None:
    return (float(lo), float(hi)) if lo is not None and hi is not None else None


def _view_input(dataset_id: str) -> _cons.ViewInput:
    """The view's input volume and the run's transform, as the server takes
    them (:func:`nebula3d.server.consistency.view_input`)."""
    view = _cons.view_input(_require_cfg(), dataset_id)
    if view is None:
        raise FileNotFoundError(
            f"no ΔPDF-input volume (flattened/backfilled) for {dataset_id!r}")
    return view


def consistency_meta_json(
    dataset_id: str,
    q_min: float | None = None,
    q_max: float | None = None,
    r_min: float | None = None,
    r_max: float | None = None,
) -> str:
    """Consistency grid + agreement metrics, with the run's transform settings
    (mirrors /api/consistency/{id}/meta)."""
    view = _view_input(dataset_id)
    # The back-FFT round trip is the heaviest interactive computation (a forward
    # AND inverse 3-D FFT plus its comparison volumes).  Free the off-screen
    # views' caches first — the ΔPDF cache and the cleanup slice volumes are not
    # needed here, and in the 4 GB WASM heap (which never shrinks after a
    # pipeline run) that headroom is what keeps the round trip from OOM-ing.  The
    # reconstruction reloads its one input volume behind the FFT it is about to
    # run; the consistency cache itself is kept (the reconstruction manages its
    # own eviction).
    _release_other_caches("cons")
    meta = _cons.consistency_meta(view, _band(q_min, q_max), _band(r_min, r_max))
    return _json(meta)


def consistency_settings_json(dataset_id: str) -> str:
    """What the round trip would transform and how (mirrors
    /api/consistency/{id}/settings).  Reads the ΔPDF's record, and of a raw
    input its samples, but no volume, so unlike :func:`consistency_meta_json`
    it releases no caches."""
    return _json(_view_input(dataset_id).settings)


def consistency_check_json(dataset_id: str) -> str:
    """The pipeline's saved back-FFT check metrics (mirrors
    /api/consistency/{id}/check).  Only re-reads a small JSON file from the
    virtual FS, so unlike :func:`consistency_meta_json` it releases no caches."""
    out = _cons.saved_check(_require_cfg(), dataset_id)
    if out is None:
        raise KeyError(f"unknown dataset id {dataset_id!r}")
    return _json(out)


def consistency_slice(
    dataset_id: str,
    panel: str,
    plane: str,
    value: float,
    q_min: float | None = None,
    q_max: float | None = None,
    r_min: float | None = None,
    r_max: float | None = None,
) -> bytes:
    """Binary slice envelope of one comparison panel (data/recon/residual/dpdf)."""
    return _cons.consistency_slice_envelope(
        _view_input(dataset_id), _band(q_min, q_max), _band(r_min, r_max),
        panel=panel, plane=plane, value=float(value))


@_writes
def save_dpdf(
    dataset_id: str,
    q_min: float | None = None,
    q_max: float | None = None,
    r_min: float | None = None,
    r_max: float | None = None,
) -> bytes:
    """Band-limited ΔPDF ``.h5`` as a download envelope
    (``[uint32 LE header_len][JSON {"filename"}][h5 bytes]``).

    Mirrors POST /api/consistency/{id}/save, but the browser build has no disk
    to save to: the file is written to the virtual FS, read back, unlinked (to
    reclaim MEMFS space and keep dataset discovery clean), and handed to JS,
    which turns it into a browser download.
    """
    cfg = _require_cfg()
    out = _cons.save_reconstruction(
        _view_input(dataset_id), _band(q_min, q_max), _band(r_min, r_max),
        cfg.processed_dir)
    payload = out.read_bytes()
    out.unlink()
    header = json.dumps({"filename": out.name}).encode("utf-8")
    return struct.pack("<I", len(header)) + header + payload


# ---------------------------------------------------------------------------
# The browser adapter of the run policy
# ---------------------------------------------------------------------------
def _under_browser_policy(fn: _F) -> _F:
    """*fn*, run under the browser's policy (:meth:`RunPolicy.browser`):
    every run it starts and everything it computes reads that one, whatever
    the process's environment says."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def held_async(*args: object, **kwargs: object) -> object:
            with use_policy(RunPolicy.browser()):
                return await fn(*args, **kwargs)

        held: Callable[..., Any] = held_async
    else:
        @functools.wraps(fn)
        def held_sync(*args: object, **kwargs: object) -> object:
            with use_policy(RunPolicy.browser()):
                return fn(*args, **kwargs)

        held = held_sync
    held.browser_policy = True  # type: ignore[attr-defined]
    return cast(_F, held)


#: The bridge's public calls, as the worker calls them: each under the
#: browser's policy (setup() makes the workspace and computes nothing).
for _name, _fn in list(vars().items()):
    if (inspect.isfunction(_fn) and not _name.startswith("_") and _name != "setup"
            and _fn.__module__ == __name__):
        globals()[_name] = _under_browser_policy(_fn)
del _name, _fn
