# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The backfill's Laplace batches on threads give the serial loop's bits.

:func:`nebula3d.analysis.bragg_fill._laplace_fill` solves its batches (whole
blocks of unknowns, packed in label order) as units of their own
(:func:`nebula3d.run_policy.units_in_order`): on threads a batch reads its
unknowns and the measured voxels next to them, which no batch writes, with a
neighbour map of its own, and returns its fill, which the loop writes in the
batches' order. These tests hold every thread count against the serial loop,
bit for bit: the fill, its σ and mask, the notes, and the system each batch
hands the solver, whose arrays it allocates itself (no view at an offset: the
solver's dot products depend on alignment, docs/development.md). They check
that one thread, the browser's policy and lean memory are the serial loop on
the calling thread; that on threads each batch has a map of its own, holding
its positions alone; that what a batch reads is as given while the batches
run; and that an exception in a batch stops the batches.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import weakref
from typing import Any

import numpy as np
import pytest

from nebula3d.analysis import bragg_fill
from nebula3d.analysis.bragg_fill import backfill_bragg
from nebula3d.core import HKLVolume
from nebula3d.run_policy import RunPolicy, units_in_order, use_policy

#: Thread counts held against the serial loop.
THREADS = (2, 4, 8, 12)


def _counts(counts: tuple[int, ...]) -> list[Any]:
    """*counts* as test parameters. Pyodide has no threads: there every count
    runs the 1-thread loop, so the counts above 1 would repeat the 1-thread
    run and run natively only."""
    return [pytest.param(t, marks=pytest.mark.skipif(
        sys.platform == "emscripten" and t > 1,
        reason="Pyodide has one thread: every count is the 1-thread run, held at 1"))
        for t in counts]

#: The functions the spies wrap, as the module defines them.
_PCG, _SOLVE_BATCH = bragg_fill._pcg, bragg_fill._laplace_solve_batch


def _volume(seed: int, dtype: type = np.float64,
            shape: tuple[int, int, int] = (41, 43, 47)) -> tuple[HKLVolume, np.ndarray]:
    """Random data with many punched boxes (some touching a face of the box,
    some merged into larger holes), unmeasured voxels beside holes, a hole
    walled in by unmeasured voxels (no measured neighbour: the global median),
    signed zeros, and the punch record."""
    rng = np.random.default_rng(seed)
    data = rng.normal(1.0, 0.3, shape)
    data[rng.random(shape) < 0.02] = -0.0
    sigma = rng.uniform(0.05, 0.2, shape)
    punched = np.zeros(shape, dtype=bool)
    unmeasured = np.zeros(shape, dtype=bool)
    for _ in range(240):
        c = rng.integers(0, np.array(shape))
        r = rng.integers(0, 2, size=3)
        punched[tuple(slice(max(int(c[i] - r[i]), 0), int(c[i] + r[i]) + 1)
                      for i in range(3))] = True
    punched[10:17, 10:16, 12:20] = True          # a hole past the smallest batch size
    for _ in range(4):
        c = rng.integers(0, np.array(shape))
        r = rng.integers(1, 3, size=3)
        unmeasured[tuple(slice(max(int(c[i] - r[i]), 0), int(c[i] + r[i]) + 1)
                         for i in range(3))] = True
    unmeasured[19:26, 2:9, 25:32] = True         # a hole walled in by unmeasured voxels
    unmeasured[21:24, 4:7, 27:30] = False
    punched[21:24, 4:7, 27:30] = True
    punched &= ~unmeasured
    data[unmeasured] = 0.0
    sigma[unmeasured] = 0.0
    axes = [(np.arange(n) - n // 2) * 0.1 for n in shape]
    vol = HKLVolume(data=data.astype(dtype), sigma=sigma.astype(dtype),
                    mask=~(punched | unmeasured), h_axis=axes[0], k_axis=axes[1],
                    l_axis=axes[2], ub_matrix=2 * np.pi * np.eye(3) / 4.0)
    return vol, punched


def _bits(a: np.ndarray) -> bytes:
    return np.ascontiguousarray(a).tobytes()


def _fill(vol: HKLVolume, punched: np.ndarray | None, max_unknowns: int,
          policy: RunPolicy) -> tuple[HKLVolume, list[str]]:
    """The Laplace fill under *policy*, with its notes."""
    notes: list[str] = []
    with use_policy(policy):
        out = backfill_bragg(vol, method="laplace", punched=punched,
                             laplace_max_unknowns=max_unknowns, report=notes.append)
    return out, notes


#: Batch sizes: many batches of one or a few blocks, with the larger hole past
#: the size (the shell-median fill, and its note); fewer batches of many blocks.
MAX_UNKNOWNS = (60, 400)


@pytest.fixture(scope="module")
def serial() -> dict[tuple[Any, ...], tuple[HKLVolume, list[str]]]:
    """The serial loop's fills (one thread), per case."""
    out = {}
    for dtype in (np.float64, np.float32):
        for max_unknowns in MAX_UNKNOWNS:
            for with_record in (True, False):
                vol, punched = _volume(17, dtype)
                out[dtype, max_unknowns, with_record] = _fill(
                    vol, punched if with_record else None, max_unknowns, RunPolicy(threads=1))
    return out


@pytest.mark.parametrize("with_record", [True, False])
@pytest.mark.parametrize("max_unknowns", MAX_UNKNOWNS)
@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("threads", _counts(THREADS))
def test_every_thread_count_gives_the_serial_bits(serial, threads, dtype, max_unknowns,
                                                  with_record):
    vol, punched = _volume(17, dtype)
    given = [_bits(a) for a in (vol.data, vol.sigma, vol.mask)]
    got, notes = _fill(vol, punched if with_record else None, max_unknowns,
                       RunPolicy(threads=threads))
    want, want_notes = serial[dtype, max_unknowns, with_record]
    for name in ("data", "sigma", "mask"):
        a, b = getattr(got, name), getattr(want, name)
        assert a.dtype == b.dtype and a.shape == b.shape and _bits(a) == _bits(b), name
    assert notes == want_notes
    assert [_bits(a) for a in (vol.data, vol.sigma, vol.mask)] == given  # only read
    assert _bits(got.data) != given[0]                                    # filled


def test_the_cases_hold_many_batches_and_every_kind_of_block(serial, monkeypatch):
    # Else the comparisons above would hold little: many batches (more than
    # 2 x 12 threads, so the window of submitted units moves), an oversized
    # hole (its note), and an orphan block (no measured neighbour).
    seen: list[tuple[int, bool]] = []

    def batch(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        got = _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)
        seen.append((idx.size, bool(got[2].all())))
        return got

    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", batch)
    vol, punched = _volume(17)
    _fill(vol, punched, 60, RunPolicy(threads=1))
    assert len(seen) > 2 * max(THREADS)
    assert not all(solved for _n, solved in seen)        # an orphan block
    notes = serial[np.float64, 60, True][1]
    assert any("larger than 60 voxels" in n for n in notes)


#: _span_map as the module defines it.
_SPAN_MAP = bragg_fill._span_map


def _systems(vol: HKLVolume, punched: np.ndarray, policy: RunPolicy, monkeypatch,
             ) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Each batch's system as the solver got it, by the batch's first unknown,
    and the map each batch searched: the shared one handed to it (one thread)
    or the one its solve made (threads), with whether that one was freed when
    the solver started."""
    systems: dict[int, dict[str, Any]] = {}
    maps: list[dict[str, Any]] = []
    lock = threading.Lock()
    local = threading.local()

    def pcg(a, b, x0, dinv, **kw):
        arrays = {"data": a.data, "indices": a.indices, "indptr": a.indptr,
                  "b": b, "x0": x0, "dinv": dinv}
        record = {key: arr.copy() for key, arr in arrays.items()}
        record["shape"] = a.shape
        record["own"] = [arr.base is None and arr.flags.c_contiguous for arr in (b, x0, dinv)]
        made = getattr(local, "made", None)
        record["map_freed"] = None if made is None else made["ref"]() is None
        with lock:
            systems[local.first] = record
        return _PCG(a, b, x0, dinv, **kw)

    def span_map(idx, reach, size):
        where, start = _SPAN_MAP(idx, reach, size)
        # no strong reference kept: the solve's must be the only one
        local.made = {"ref": weakref.ref(where), "start": start, "size": where.size,
                      "at_idx": where[idx - start].copy(), "n_set": int((where >= 0).sum()),
                      "n": idx.size, "reach": reach, "lo": int(idx[0]), "hi": int(idx[-1]),
                      "volume": size, "dtype": where.dtype}
        with lock:
            maps.append(local.made)
        return where, start

    def batch(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        local.first = int(idx[0])
        local.made = None
        if where is not None:
            with lock:
                maps.append({"shared": where, "size": where.size, "dtype": where.dtype,
                             "at_idx": where[idx].copy(), "n_set": int((where >= 0).sum()),
                             "n": idx.size, "start": 0})
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)

    with monkeypatch.context() as mp, use_policy(policy):
        mp.setattr(bragg_fill, "_pcg", pcg)
        mp.setattr(bragg_fill, "_span_map", span_map)
        mp.setattr(bragg_fill, "_laplace_solve_batch", batch)
        backfill_bragg(vol, method="laplace", punched=punched, laplace_max_unknowns=60,
                       report=lambda _note: None)
    return systems, maps


@pytest.mark.parametrize("threads", _counts(THREADS))
def test_the_solver_gets_the_serial_systems_on_threads(monkeypatch, threads):
    vol, punched = _volume(23)
    want, _ = _systems(vol, punched, RunPolicy(threads=1), monkeypatch)
    got, _ = _systems(vol, punched, RunPolicy(threads=threads), monkeypatch)
    assert len(want) > 2 * threads and got.keys() == want.keys()
    for first, s in got.items():
        w = want[first]
        assert s["shape"] == w["shape"]
        for key in ("data", "indices", "indptr", "b", "x0", "dinv"):
            assert s[key].dtype == w[key].dtype and _bits(s[key]) == _bits(w[key]), key
        # fresh arrays, not views at an offset into another
        assert all(s["own"]) and all(w["own"])


@pytest.mark.parametrize("threads", _counts((1, 4)))
def test_each_batch_sees_only_its_own_positions(monkeypatch, threads):
    # On one thread the batches take turns with one map of the volume, each
    # clearing its positions after; on threads each batch's solve makes a map
    # of its own, over the span its neighbours lie in.
    vol, punched = _volume(23)
    _, maps = _systems(vol, punched, RunPolicy(threads=threads), monkeypatch)
    assert len(maps) > 2 * threads
    for m in maps:
        assert m["dtype"] == np.int32
        np.testing.assert_array_equal(m["at_idx"], np.arange(m["n"]))
        assert m["n_set"] == m["n"]   # no other batch's positions
    ran = RunPolicy(threads=threads).threads_for(len(maps))   # as far as the cores go
    if ran == 1:
        assert all("shared" in m and m["size"] == vol.data.size for m in maps)
        assert len({id(m["shared"]) for m in maps}) == 1
    else:
        size, reach = vol.data.size, vol.data.shape[1] * vol.data.shape[2]
        assert all("shared" not in m for m in maps)
        for m in maps:   # the span of every neighbour of the batch's unknowns
            assert m["reach"] == reach and m["volume"] == size
            assert m["start"] == max(m["lo"] - reach, 0)
            assert m["start"] + m["size"] == min(m["hi"] + reach + 1, size)
        # a batch's span is a share of the volume (blocks labelled in scan order)
        assert max(m["size"] for m in maps) < size
        assert sum(m["size"] for m in maps) / len(maps) < size / 4


@pytest.mark.parametrize("threads", _counts((4, 8)))
def test_a_batch_s_own_map_is_freed_before_its_solve(monkeypatch, threads):
    # The map is made inside the solve and dropped once the neighbours are
    # found: at the solver's start no reference to it is left (Python 3.10
    # would keep an argument made by the caller alive through the call).
    vol, punched = _volume(23)
    systems, maps = _systems(vol, punched, RunPolicy(threads=threads), monkeypatch)
    if RunPolicy(threads=threads).threads_for(len(maps)) == 1:
        pytest.skip("one core: the batches share one map")
    assert maps and len(systems) > 2 * threads
    assert all(s["map_freed"] is True for s in systems.values())


def test_lean_memory_searches_on_one_thread(monkeypatch):
    vol, punched = _volume(23)
    _, maps = _systems(vol, punched, RunPolicy(lean_memory=True, thin_sample=True), monkeypatch)
    assert maps == []


@pytest.mark.parametrize("threads", _counts((1, 4)))
@pytest.mark.parametrize("which", ["first", "middle", "last"])
def test_a_batch_that_did_not_converge_is_noted_whatever_its_place(monkeypatch, which, threads):
    # The loop ands the batches' convergence flags in their order: one batch
    # stopped early (first, middle or last of those the solver ran) gives the
    # note, once, and the fill is the serial loop's.
    vol, punched = _volume(29)
    solved: list[int] = []
    local = threading.local()

    def first_block(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        local.block = int(comp.min())
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)

    def noting(a, b, x0, dinv, **kw):
        solved.append(local.block)
        return _PCG(a, b, x0, dinv, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(bragg_fill, "_laplace_solve_batch", first_block)
        mp.setattr(bragg_fill, "_pcg", noting)
        want, want_notes = _fill(vol, punched, 60, RunPolicy(threads=1))
    assert len(solved) > 2 and not any("did not reach" in n for n in want_notes)
    stop = solved[{"first": 0, "middle": len(solved) // 2, "last": -1}[which]]

    def stopping(a, b, x0, dinv, **kw):
        x, ok = _PCG(a, b, x0, dinv, **kw)
        return x, ok and local.block != stop

    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", first_block)
    monkeypatch.setattr(bragg_fill, "_pcg", stopping)
    got, notes = _fill(vol, punched, 60, RunPolicy(threads=threads))
    assert notes == [*want_notes, "laplace backfill: CG did not reach tolerance"]
    for name in ("data", "sigma", "mask"):
        assert _bits(getattr(got, name)) == _bits(getattr(want, name)), name


def _where_batches_run(monkeypatch, policy: RunPolicy) -> set[str]:
    """The threads the batches ran on."""
    seen: set[str] = set()

    def batch(*args, **kwargs):
        seen.add(threading.current_thread().name)
        return _SOLVE_BATCH(*args, **kwargs)

    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", batch)
    vol, punched = _volume(29)
    _fill(vol, punched, 60, policy)
    return seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: one thread")
def test_the_batches_run_on_the_policys_threads(monkeypatch):
    seen = _where_batches_run(monkeypatch, RunPolicy(threads=4))
    assert seen and all(name.startswith("nebula3d-unit") for name in seen)
    assert 1 < len(seen) <= 4


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy.browser(),
                                    RunPolicy(lean_memory=True, thin_sample=True)])
def test_one_thread_is_the_serial_loop_on_this_thread(monkeypatch, policy):
    # NEBULA3D_THREADS=1, the browser's policy and lean memory: no pool at all.
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    assert _where_batches_run(monkeypatch, policy) == {threading.current_thread().name}


def test_one_batch_is_the_serial_loop(monkeypatch):
    # A fill of one batch (the demo's, at the default batch size) makes no pool.
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    vol, punched = _volume(29)
    seen: list[str] = []

    def batch(*args, **kwargs):
        seen.append(threading.current_thread().name)
        return _SOLVE_BATCH(*args, **kwargs)

    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", batch)
    _fill(vol, punched, bragg_fill.LAPLACE_MAX_UNKNOWNS, RunPolicy(threads=8))
    assert seen == [threading.current_thread().name]


def test_the_environment_sets_the_batch_threads(monkeypatch):
    for name in ("NEBULA3D_LOW_MEMORY", "NEBULA3D_RING_THREADS", "NEBULA3D_RING_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEBULA3D_THREADS", "1")
    assert bragg_fill._batch_threads(13) == 1
    monkeypatch.setenv("NEBULA3D_THREADS", "3")
    assert bragg_fill._batch_threads(13) == min(3, os.cpu_count() or 1)
    assert bragg_fill._batch_threads(1) == 1
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    assert bragg_fill._batch_threads(13) == 1


class _UnitLog:
    """``units_in_order`` for the backfill module, each unit's start and end
    noted, with a check run at each; and the units running at any time."""

    def __init__(self, check=None) -> None:
        self.started = 0
        self.running = 0
        self.checks: list[bool] = []
        self._check = check
        self._lock = threading.Lock()

    def units_in_order(self, unit, items, threads):
        def marked(item):
            with self._lock:
                self.started += 1
                self.running += 1
                if self._check is not None:
                    self.checks.append(self._check())
            try:
                return unit(item)
            finally:
                with self._lock:
                    if self._check is not None:
                        self.checks.append(self._check())
                    self.running -= 1

        return units_in_order(marked, items, threads)


@pytest.mark.parametrize("threads", _counts((1, 4)))
def test_what_a_batch_reads_is_as_given_while_the_batches_run(monkeypatch, threads):
    # A batch reads the measured voxels next to its unknowns (`known`); the
    # loop writes the batches' unknowns only, in the batches' order, while
    # later batches run: the measured voxels and `known` are as at the first
    # batch's start, at every batch's start and end.
    held: dict[str, Any] = {}
    lock = threading.Lock()

    def batch(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        with lock:
            if not held:
                held.update(flat=flat, known=known, values=_bits(flat[known]),
                            mask=_bits(known))
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)

    def as_given() -> bool:
        if not held:
            return True
        return (_bits(held["flat"][held["known"]]) == held["values"]
                and _bits(held["known"]) == held["mask"])

    log = _UnitLog(as_given)
    monkeypatch.setattr(bragg_fill, "units_in_order", log.units_in_order)
    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", batch)
    vol, punched = _volume(31)
    _fill(vol, punched, 60, RunPolicy(threads=threads))
    assert log.started > 2 * threads and log.checks and all(log.checks)


class _Stop(Exception):
    pass


@pytest.mark.parametrize("threads", _counts((1, 4)))
def test_an_exception_in_a_batch_stops_the_batches(monkeypatch, threads):
    # The batch holding block STOP raises: the fill stops there, with no unit
    # running or starting after, at most 2 x threads batches started past it.
    vol, punched = _volume(31)
    order: list[int] = []

    def first_blocks(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        order.append(int(comp.min()))
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)

    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", first_blocks)
    _fill(vol, punched, 60, RunPolicy(threads=1))
    stop_at = 5                                   # the sixth batch
    stop = order[stop_at]

    def failing(idx, comp, flat, known, shape, global_fill, where=None, **kw):
        if int(comp.min()) == stop:
            raise _Stop(stop)
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where, **kw)

    log = _UnitLog()
    monkeypatch.setattr(bragg_fill, "units_in_order", log.units_in_order)
    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", failing)
    given = [_bits(a) for a in (vol.data, vol.sigma, vol.mask)]
    with pytest.raises(_Stop):
        _fill(vol, punched, 60, RunPolicy(threads=threads))
    assert log.running == 0
    assert not [t for t in threading.enumerate() if t.name.startswith("nebula3d-unit")]
    started = log.started
    time.sleep(0.05)
    assert log.started == started
    ahead = 0 if threads == 1 else 2 * threads
    assert stop_at + 1 <= log.started <= stop_at + 1 + ahead
    assert [_bits(a) for a in (vol.data, vol.sigma, vol.mask)] == given
