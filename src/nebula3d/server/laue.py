# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Candidate Laue classes compared by R_int, for the Configure page and the Pilot.

The FastAPI-free half of ``POST /api/volumes/{id}/laue-compare`` and of the
browser's ``webbridge.volume_laue_compare_json``: the volume read as the
symmetry average (pipeline stage 0) would read it — the raw input, its
coverage edge trimmed by the run's ``edge_trim`` (:func:`nebula3d.pipeline.load_input`)
— then :func:`nebula3d.analysis.laue_compare.compare_laue_classes` with the
run's punch cell and punch footprint.  Results are cached by the file, its
mtime and every setting that changes them, so the Pilot's call after the
page's own (or the page's again) costs nothing.  A long comparison reports its
progress under a token the client polls (:func:`progress_of`).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from nebula3d.analysis.laue_compare import bragg_radius_from_punch, compare_laue_classes
from nebula3d.analysis.regrid_noise import RegridNoise
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PipelineParams, declared_group, input_symmetry, load_input
from nebula3d.run_policy import current_policy
from nebula3d.server import volumes
from nebula3d.server.singleflight import SingleFlight

ProgressFn = Callable[[float, str], None]

_CACHE_MAX = 8
_cache: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_progress: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()
# Simultaneous requests for one cold key share one comparison
# (server.singleflight); each still hears its progress (_listeners).
_flights = SingleFlight()
_listeners: dict[tuple, list[ProgressFn]] = {}


class SymmetrizedInputError(ValueError):
    """The volume declares a symmetry it was averaged over: its equivalents
    agree by construction, and R_int cannot show which class the sample has."""


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _key(path: Path, params: PipelineParams, extra: Sequence[str]) -> tuple:
    node, origin, _ = bragg_radius_from_punch(params.punch)
    return (str(path), path.stat().st_mtime, int(params.edge_trim), str(params.precision),
            tuple(int(x) for x in params.punch.supercell), round(node, 9), round(origin, 9),
            tuple(str(x).strip() for x in extra if str(x).strip()))


def set_progress(token: str | None, fraction: float | None, message: str,
                 *, running: bool = True) -> None:
    """Record a comparison's progress under *token* (none: not recorded)."""
    if not token:
        return
    with _lock:
        _progress[token] = {"fraction": fraction, "message": message, "running": running}


def progress_of(token: str) -> dict[str, Any]:
    """The progress recorded under *token*: ``{fraction, message, running}``;
    not running when there is none (finished, or never started)."""
    with _lock:
        return dict(_progress.get(token) or {"fraction": None, "message": "", "running": False})


def drop_progress(token: str | None) -> None:
    if token:
        with _lock:
            _progress.pop(token, None)


def _cached_input(path: Path, params: PipelineParams) -> tuple[HKLVolume, float] | None:
    """The server's cached raw volume of *path* (and its mtime) where its
    trimmed copy is the comparison's input, byte for byte, else None: the raw
    volume in the cache (or being read now, which is waited for), in the
    run's precision and the loader's layout, and no symmetry sharing the trim.
    None in lean memory (the browser), which reads the file."""
    if current_policy().lean_memory:
        return None
    mtime = path.stat().st_mtime
    cached = volumes.cached_volume(path, mtime)
    dtype = np.dtype(params.np_dtype())
    if (cached is not None and cached.data.dtype == dtype and cached.sigma.dtype == dtype
            and cached.sigma.shape == cached.data.shape
            and all(a.flags.c_contiguous for a in (cached.data, cached.sigma, cached.mask))
            and input_symmetry(cached, params, path, stage="symmetry_average") is None):
        return cached, mtime
    return None


def _input(path: Path, params: PipelineParams,
           cached: tuple[HKLVolume, float] | None) -> HKLVolume:
    if cached is not None:
        return volumes.trimmed_volume(path, cached[0], cached[1], params.edge_trim)[0]
    return load_input(path, params, stage="symmetry_average")


def comparison_input(path: Path, params: PipelineParams) -> HKLVolume:
    """The volume the comparison reads: the raw input *path* as the symmetry
    average reads it (:func:`nebula3d.pipeline.load_input`: the run's
    precision, its coverage edge trimmed by the run's ``edge_trim``).  **Read
    only.**

    Natively, when the server holds the raw volume in memory
    (:func:`nebula3d.server.volumes.load_volume`'s cache) as that load would
    read it (the run's precision, the loader's layout) and no symmetry shares
    the trim (:func:`_cached_input`), it is the cached volume's trimmed copy
    (:func:`nebula3d.server.volumes.trimmed_volume`): the same bytes, with no
    second read of the file, and one copy and one trim for this comparison
    and a UB check that runs beside it.  Else, and in lean memory (the
    browser), the file is read and trimmed here, as before.
    """
    return _input(path, params, _cached_input(path, params))


def side_by_side(params: PipelineParams, cached: tuple[HKLVolume, float] | None) -> bool:
    """Whether the comparison may compute beside a UB check of the same file
    (:class:`nebula3d.server.volumes.CheckTurn`): only where the two read one
    trimmed copy, so the server holds no more than when they ran in turn.
    That is natively, on more than one thread (``NEBULA3D_THREADS=1`` is the
    serial run), with the cached volume as the comparison's input
    (*cached*, :func:`_cached_input`) and the UB check's edge trim.  In every
    other case the comparison holds a volume of its own and computes alone:
    it waits for a UB check under way, and a UB check waits for it."""
    policy = current_policy()
    return (cached is not None and not policy.lean_memory and policy.thread_budget > 1
            and max(0, int(params.edge_trim)) == volumes.UB_EDGE_TRIM)


#: The comparison's note on a regridded raw volume (THY-113 P1-A, the review):
#: measured on synthetic crystals, the regrid's interpolation reads as broken
#: symmetry in both readings, the diffuse one through strong peaks' tails.
REGRIDDED_NOTE = (
    "This volume is regridded. Interpolation reshapes each Bragg peak a little "
    "differently at each of its equivalent positions, and that reads as broken symmetry: "
    "in the reading over all voxels most, and in the diffuse reading too where strong "
    "peaks' tails reach past the Bragg neighbourhood (on a synthetic hexagonal crystal it "
    "kept the true class with peaks 1,000 times the noise and lost it at 5,000). Weigh "
    "the diffuse reading first, and a class it rejects by a few per cent with care.")


def laue_compare(path: Path, params: PipelineParams, *, extra: Sequence[str] = (),
                 progress: ProgressFn | None = None) -> dict[str, Any]:
    """Compare the candidate Laue classes of the raw volume *path* by R_int.

    *params* are the run's settings: its ``edge_trim`` (the raw input is
    trimmed as stage 0 trims it), its precision and its punch (the Bragg
    nodes' cell and the neighbourhood the diffuse reading leaves out).
    *extra* adds classes beyond the presets (the user's custom generators).
    Raises :class:`SymmetrizedInputError` for a volume that declares the
    symmetry it was averaged over.  The payload is
    :meth:`~nebula3d.analysis.laue_compare.LaueComparison.to_dict` with the
    file's name and the edge trim.
    """
    path = Path(path)
    declared = declared_group(path)
    if declared is not None:
        label, order = declared
        raise SymmetrizedInputError(
            f"{path.name} declares {label} ({order} operations): it is symmetrized already, so "
            "its equivalent voxels agree by construction and R_int cannot show which class the "
            "sample has. Compare the classes on the unsymmetrized volume.")
    key = _key(path, params, extra)

    def cached() -> dict[str, Any] | None:
        with _lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
            return hit

    def report(fraction: float, message: str) -> None:
        with _lock:
            heard = list(_listeners.get(key, ()))
        for fn in heard:
            fn(fraction, message)

    def compare() -> dict[str, Any]:
        hit = cached()  # compared since this caller looked
        if hit is not None:
            return hit
        report(0.0, "reading the raw volume")
        source = _cached_input(path, params)
        with volumes.checking(path, alone=not side_by_side(params, source)):
            vol = _input(path, params, source)
            del source
            cmp = compare_laue_classes(vol, cell=params.punch.supercell, punch=params.punch,
                                       extra=extra, progress=report)
            del vol
        if RegridNoise.read(path) is not None:  # a regridded raw volume
            cmp.notes.append(REGRIDDED_NOTE)
        out = {"volume": path.name, "edge_trim": int(params.edge_trim), **cmp.to_dict()}
        with _lock:
            _cache[key] = out
            _cache.move_to_end(key)
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)
        return out

    hit = cached()
    if hit is not None:
        if progress is not None:
            progress(1.0, "done")
        return hit
    if progress is None:
        return _flights.run(key, compare)
    # A request that arrives while the comparison runs waits for it and hears
    # its progress from then on.
    with _lock:
        _listeners.setdefault(key, []).append(progress)
    try:
        return _flights.run(key, compare)
    finally:
        with _lock:
            heard = _listeners.get(key, [])
            if progress in heard:
                heard.remove(progress)
            if not heard:
                _listeners.pop(key, None)
