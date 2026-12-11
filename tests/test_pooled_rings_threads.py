"""The ring stage's planes on threads give the serial loop's bits.

A plane of either pass of :func:`~nebula3d.preprocessing.fit_pooled_rings` is
a unit of its own (:func:`nebula3d.run_policy.units_in_order`): it reads the
volume and writes nothing; the stage's loop writes its outputs and adds the
sums that cross planes (Σ|I|, the removed intensity) in plane order, with
the progress. These tests hold every thread count against the serial loop,
bit for bit, on every stack axis, with planes the stage leaves; check that
one thread (and the browser's policy) is the serial loop on the calling
thread; that no plane runs while the ring test keeps its direction cells;
and that a progress callback that stops the run stops the planes promptly
and leaves the input as the serial loop leaves it.
"""

from __future__ import annotations

import dataclasses
import os
import threading
import time

import numpy as np
import pytest

from nebula3d.preprocessing import fit_pooled_rings, pooled_rings, ring_isotropy
from nebula3d.run_policy import RunPolicy, use_policy
from tests.test_pooled_rings import _config, _volume

#: Thread counts held against the serial loop.
THREADS = (2, 4, 8, 12)
#: Each stack axis with its config: L planes (161 of them, the progress lines
#: every 30), K planes (each plane strided in memory), H planes (21).
PLANES = {"hk0": {"pool_deg": 12.0}, "h0l": {"pool_deg": 12.0}, "0kl": {}}


def _bits(a: np.ndarray) -> bytes:
    return np.ascontiguousarray(a).tobytes()


def _input(plane: str):
    """The test volume with planes the stage leaves along *plane*'s stack: one
    fully masked (the 30th, whose progress line the serial loop skips) and one
    with too few valid voxels."""
    vol, *_ = _volume(seed=5)
    axis = pooled_rings._PLANES[plane][0]
    mask = vol.mask.copy()
    first = [slice(None)] * 3
    first[axis] = 29 if vol.data.shape[axis] > 29 else 0
    mask[tuple(first)] = False
    second = [slice(None)] * 3
    second[axis] = 3
    keep = np.zeros(mask[tuple(second)].shape, dtype=bool)
    keep.flat[:50] = True
    mask[tuple(second)] = keep
    return dataclasses.replace(vol, mask=mask)


def _fit(plane: str, policy: RunPolicy):
    vol = _input(plane)
    lines: list[tuple[float, str]] = []
    with use_policy(policy):
        res = fit_pooled_rings(vol, _config(plane=plane, **PLANES[plane]), return_ring=True,
                               progress=lambda f, m: lines.append((f, m)))
    diag = {k: v for k, v in res.diagnostics.items() if k != "timing_s"}
    return res, repr(diag), lines


@pytest.fixture(scope="module")
def serial():
    """The serial loop's result on each stack axis."""
    return {plane: _fit(plane, RunPolicy(threads=1)) for plane in PLANES}


@pytest.mark.parametrize("threads", THREADS)
@pytest.mark.parametrize("plane", list(PLANES))
def test_every_thread_count_gives_the_serial_bits(serial, plane, threads):
    want, want_diag, want_lines = serial[plane]
    got, got_diag, got_lines = _fit(plane, RunPolicy(threads=threads))
    assert want.diagnostics["status"] == "fitted"
    assert want.diagnostics["n_planes_fitted"] < want.diagnostics["n_planes"]  # some left
    for name in ("data", "mask", "sigma"):
        a, b = getattr(want.cleaned, name), getattr(got.cleaned, name)
        assert a.dtype == b.dtype and _bits(a) == _bits(b), name
    assert _bits(want.ring) == _bits(got.ring)
    assert got_diag == want_diag              # the removed fraction's sums included
    assert got_lines == want_lines            # the same lines, fractions, order
    if plane == "hk0":   # planes 30, 60, …, 150 in each pass; the left 30th has none
        assert [m for _, m in want_lines] == [
            f"{what} {i}/161" for what in ("sector profiles", "pooled subtraction")
            for i in (60, 90, 120, 150)]


def _where_planes_run(monkeypatch, policy: RunPolicy, *, env_low: bool = False) -> set[str]:
    """The threads the planes of both passes ran on."""
    seen: set[str] = set()
    inputs = pooled_rings._plane_inputs

    def spy(*args, **kwargs):
        seen.add(threading.current_thread().name)
        return inputs(*args, **kwargs)

    monkeypatch.setattr(pooled_rings, "_plane_inputs", spy)
    if env_low:
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    vol, *_ = _volume(seed=5)
    with use_policy(policy):
        fit_pooled_rings(vol, _config(plane="hk0", pool_deg=12.0))
    return seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: one thread")
def test_the_planes_run_on_the_policys_threads(monkeypatch):
    seen = _where_planes_run(monkeypatch, RunPolicy(threads=4))
    assert seen and all(name.startswith("nebula3d-unit") for name in seen)
    assert 1 < len(seen) <= 4


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy.browser(),
                                    RunPolicy(lean_memory=True, thin_sample=True)])
def test_one_thread_is_the_serial_loop_on_this_thread(monkeypatch, policy):
    # NEBULA3D_THREADS=1, the browser's policy and lean memory: no pool at all.
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    assert _where_planes_run(monkeypatch, policy) == {threading.current_thread().name}


def test_the_environment_sets_the_plane_threads(monkeypatch):
    for name in ("NEBULA3D_LOW_MEMORY", "NEBULA3D_RING_THREADS", "NEBULA3D_RING_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEBULA3D_THREADS", "1")
    assert pooled_rings._plane_workers(161) == 1
    monkeypatch.setenv("NEBULA3D_THREADS", "3")
    assert pooled_rings._plane_workers(161) == min(3, os.cpu_count() or 1)
    assert pooled_rings._plane_workers(1) == 1
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    assert pooled_rings._plane_workers(161) == 1


def test_no_plane_runs_while_the_direction_cells_are_kept(monkeypatch):
    # The ring test keeps every voxel's direction cell across its passes
    # (ring_isotropy.DirectionCells, which nothing locks): it runs between
    # the two passes, after pass 1's planes have all ended and before any of
    # pass 2's starts.
    events: list[tuple[str, float]] = []
    lock = threading.Lock()

    def note(what: str, fn):
        def spy(*args, **kwargs):
            with lock:
                events.append((what + " start", time.perf_counter()))
            try:
                return fn(*args, **kwargs)
            finally:
                with lock:
                    events.append((what + " end", time.perf_counter()))
        return spy

    monkeypatch.setattr(pooled_rings, "_sampling_keep", note("pass1", pooled_rings._sampling_keep))
    monkeypatch.setattr(pooled_rings, "_evaluate", note("pass2", pooled_rings._evaluate))
    monkeypatch.setattr(ring_isotropy.DirectionCells, "of_slab",
                        note("cells", ring_isotropy.DirectionCells.of_slab))
    vol, *_ = _volume(seed=5)
    with use_policy(RunPolicy(threads=4)):
        res = fit_pooled_rings(vol, _config(plane="hk0", pool_deg=12.0))
    assert res.diagnostics["status"] == "fitted"
    names = [name for name, _ in events]
    cells = [k for k, name in enumerate(names) if name.startswith("cells")]
    assert cells, "the ring test kept no direction cells"
    last_pass1 = max(k for k, name in enumerate(names) if name.startswith("pass1"))
    first_pass2 = min(k for k, name in enumerate(names) if name.startswith("pass2"))
    assert last_pass1 < min(cells) and max(cells) < first_pass2


class _Stop(Exception):
    pass


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("stop_at", ["sector profiles 60/161", "pooled subtraction 90/161"])
def test_a_progress_callback_that_stops_the_run_stops_the_planes(monkeypatch, threads, stop_at):
    started = {"pass1": 0, "pass2": 0}
    running = [0]
    lock = threading.Lock()

    def counted(what: str, fn):
        def spy(*args, **kwargs):
            with lock:
                started[what] += 1
                running[0] += 1
            try:
                return fn(*args, **kwargs)
            finally:
                with lock:
                    running[0] -= 1
        return spy

    monkeypatch.setattr(pooled_rings, "_sampling_keep",
                        counted("pass1", pooled_rings._sampling_keep))
    monkeypatch.setattr(pooled_rings, "_evaluate", counted("pass2", pooled_rings._evaluate))

    def progress(fraction: float, message: str) -> None:
        if message == stop_at:
            raise _Stop(message)

    vol, *_ = _volume(seed=5)
    data, mask = vol.data.copy(), vol.mask.copy()
    with use_policy(RunPolicy(threads=threads)), pytest.raises(_Stop):
        fit_pooled_rings(vol, _config(plane="hk0", pool_deg=12.0), progress=progress)
    # Nothing still running once the exception is out, and nothing starts after.
    assert running[0] == 0
    seen = dict(started)
    time.sleep(0.05)
    assert started == seen
    # The serial loop stops at the plane whose line stopped it; the threads may
    # have started at most 2 × threads planes past it.
    stop_plane = int(stop_at.split()[-1].split("/")[0])
    stopped_pass = "pass1" if stop_at.startswith("sector") else "pass2"
    ahead = 0 if threads == 1 else 2 * threads
    assert stop_plane <= started[stopped_pass] <= stop_plane + ahead
    if stopped_pass == "pass1":
        assert started["pass2"] == 0
    # The input is as the serial loop leaves it natively: untouched.
    assert _bits(vol.data) == _bits(data) and _bits(vol.mask) == _bits(mask)
