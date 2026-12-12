"""The ring stage's weighted median reads lanes laid out with the stack last.

Pass 2 pools each plane's sector profile with its neighbours' by a weighted
median along the stack of (plane, sector shift) entries of every (sector, |Q|
bin) lane. Natively the profiles are held with the stack axis last, so each
lane the median sorts is contiguous (``_weighted_median_lanes_last``); in
low-memory mode they keep the stack-first layout and ``_weighted_median``.
The sort is numpy's default ``argsort`` in both, whose order of tied values
is part of the output's bits: these tests show that it is handed the same
values in the same order, lane by lane, and returns the same permutation,
and that the two medians and the whole stage agree bit for bit.
"""

from __future__ import annotations

import os
import threading
import types

import numpy as np
import pytest

from nebula3d.preprocessing import pooled_rings
from nebula3d.preprocessing.pooled_rings import (
    _weighted_median,
    _weighted_median_lanes_last,
    fit_pooled_rings,
)
from nebula3d.run_policy import RunPolicy, units_in_order, use_policy
from tests.test_pooled_rings import _config, _volume


def _bits(a: np.ndarray) -> np.ndarray:
    a = np.ascontiguousarray(a)
    return a.view({8: np.uint64, 4: np.uint32}[a.dtype.itemsize])


def _lanes(seed: int, n: int, s: int = 7, b: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """Stack-first values and weights (n, s, b) as pass 2 builds them: medians
    with ties and signed zeros, NaN where a cell was empty, weights that are
    counts times a kernel, many of them zero."""
    rng = np.random.default_rng(seed)
    values = np.round(rng.normal(size=(n, s, b)), int(rng.integers(0, 2))).astype(np.float32)
    values[rng.random(values.shape) < 0.2] = -0.0
    values[rng.random(values.shape) < 0.1] = 0.0
    values[rng.random(values.shape) < 0.1] = np.nan
    values[rng.random(values.shape) < 0.02] = np.inf
    values[rng.random(values.shape) < 0.02] = -np.inf
    counts = rng.integers(0, 4, values.shape).astype(np.float32)
    kernel = rng.choice(np.array([0.0, 0.25, 0.5, 1.0], dtype=np.float32), values.shape)
    weights = counts * kernel
    return values, weights


def _last(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(np.moveaxis(a, 0, -1))


@pytest.mark.parametrize("n", [1, 2, 3, 17, 87, 250])
@pytest.mark.parametrize("seed", [6_101, 6_102, 6_103])
def test_both_layouts_give_the_same_median_and_weight(n, seed):
    values, weights = _lanes(seed + n, n)
    med, total = _weighted_median(values, weights)
    med_l, total_l = _weighted_median_lanes_last(_last(values), _last(weights))
    assert med_l.dtype == med.dtype == np.float32 and total_l.dtype == total.dtype
    assert np.array_equal(_bits(med_l), _bits(med))
    assert np.array_equal(_bits(total_l), _bits(total))


def test_lanes_with_no_weight_and_all_ties():
    values = np.zeros((9, 4, 3), dtype=np.float32)
    values[::2] = -0.0
    weights = np.ones_like(values)
    weights[:, 0, :] = 0.0                     # no weight: NaN
    weights[:, 1, 0] = np.float32(0.25)
    values[:, 2, :] = np.nan                   # NaN values carry no weight
    for v, w in ((values, weights), (values[:1], weights[:1])):
        med, total = _weighted_median(v, w)
        med_l, total_l = _weighted_median_lanes_last(_last(v), _last(w))
        assert np.array_equal(_bits(med_l), _bits(med))
        assert np.array_equal(_bits(total_l), _bits(total))


class _SortLog:
    """numpy for pooled_rings with ``argsort`` recorded: every call's lanes (the
    values along the sorted axis, lane by lane) and the permutation returned."""

    def __init__(self) -> None:
        self.calls: list[tuple[np.ndarray, np.ndarray]] = []

    def numpy(self) -> types.SimpleNamespace:
        def argsort(a, axis=-1, **kw):
            out = np.argsort(a, axis=axis, **kw)
            a = np.asarray(a)
            n = a.shape[axis]
            self.calls.append((np.moveaxis(a, axis, -1).reshape(-1, n).copy(),
                               np.moveaxis(out, axis, -1).reshape(-1, n).copy()))
            return out

        return types.SimpleNamespace(**{**vars(np), "argsort": argsort})


def _run(monkeypatch, cfg, lanes_last: bool):
    vol, *_ = _volume(seed=3)   # a fresh input: low-memory mode writes over it
    log = _SortLog()
    monkeypatch.setattr(pooled_rings, "np", log.numpy())
    monkeypatch.setattr(pooled_rings, "_lanes_last", lambda: lanes_last)
    # The serial loop: the log is its sequence of sorts, plane after plane
    # (on threads the planes' sorts interleave in no fixed order).
    with use_policy(RunPolicy(threads=1)):
        res = fit_pooled_rings(vol, cfg, return_ring=True)
    monkeypatch.undo()
    return res, log.calls


@pytest.mark.parametrize("plane, kw", [("0kl", {}), ("hk0", {"pool_deg": 12.0})])
def test_the_sort_gets_the_same_lanes_and_returns_the_same_order(monkeypatch, plane, kw):
    cfg = _config(plane=plane, **kw)
    first, sorts_first = _run(monkeypatch, cfg, lanes_last=False)
    last, sorts_last = _run(monkeypatch, cfg, lanes_last=True)
    # pass 2 sorted something, the same number of times in both layouts
    assert first.diagnostics["status"] == "fitted"
    assert len(sorts_first) == len(sorts_last) > 0
    for (lanes_a, order_a), (lanes_b, order_b) in zip(sorts_first, sorts_last):
        assert lanes_a.shape == lanes_b.shape
        assert np.array_equal(_bits(lanes_a), _bits(lanes_b))   # same values, same order
        assert np.array_equal(order_a, order_b)                 # same permutation
    for a, b in ((first.cleaned.data, last.cleaned.data), (first.ring, last.ring),
                 (first.cleaned.mask, last.cleaned.mask)):
        assert a.dtype == b.dtype and np.array_equal(a.view(np.uint8), b.view(np.uint8))
    da = {k: v for k, v in first.diagnostics.items() if k != "timing_s"}
    db = {k: v for k, v in last.diagnostics.items() if k != "timing_s"}
    assert repr(da) == repr(db)


class _PlaneSortLog:
    """numpy for pooled_rings with ``argsort`` recorded per plane: every call
    a plane's unit makes (its lanes and the permutation returned), in the
    order that unit makes them, under the plane's number (the calls made
    between the passes, on the calling thread, under None); and the threads
    the planes' sorts ran on. A unit's plane is noted as the unit starts, on
    its own thread (``units_in_order`` wrapped)."""

    def __init__(self) -> None:
        self.calls: dict[int | None, list[tuple[np.ndarray, np.ndarray]]] = {}
        self.threads: set[str] = set()
        self._plane = threading.local()
        self._lock = threading.Lock()

    def numpy(self) -> types.SimpleNamespace:
        def argsort(a, axis=-1, **kw):
            out = np.argsort(a, axis=axis, **kw)
            a = np.asarray(a)
            n = a.shape[axis]
            plane = getattr(self._plane, "i", None)   # None: between the passes
            with self._lock:
                if plane is not None:
                    self.threads.add(threading.current_thread().name)
                self.calls.setdefault(plane, []).append(
                    (np.moveaxis(a, axis, -1).reshape(-1, n).copy(),
                     np.moveaxis(out, axis, -1).reshape(-1, n).copy()))
            return out

        return types.SimpleNamespace(**{**vars(np), "argsort": argsort})

    def units_in_order(self, unit, items, threads):
        def tagged(i):
            self._plane.i = i
            try:
                return unit(i)
            finally:
                self._plane.i = None

        return units_in_order(tagged, items, threads)


def _run_per_plane(monkeypatch, cfg, lanes_last: bool, threads: int):
    vol, *_ = _volume(seed=3)
    log = _PlaneSortLog()
    monkeypatch.setattr(pooled_rings, "np", log.numpy())
    monkeypatch.setattr(pooled_rings, "_lanes_last", lambda: lanes_last)
    monkeypatch.setattr(pooled_rings, "units_in_order", log.units_in_order)
    with use_policy(RunPolicy(threads=threads)):
        res = fit_pooled_rings(vol, cfg, return_ring=True)
    monkeypatch.undo()
    return res, log


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no plane threads")
@pytest.mark.parametrize("plane, kw", [("0kl", {}), ("hk0", {"pool_deg": 12.0})])
def test_on_threads_each_plane_sorts_the_same_lanes_as_the_serial_loop(monkeypatch, plane, kw):
    # The planes on 8 threads, the stack last: each plane's sorts get the lanes
    # the serial loop's do, in both layouts, and return the same permutations.
    cfg = _config(plane=plane, **kw)
    threaded, log = _run_per_plane(monkeypatch, cfg, lanes_last=True, threads=8)
    assert any(name.startswith("nebula3d-unit") for name in log.threads)   # on threads
    assert threaded.diagnostics["status"] == "fitted"
    for lanes_last in (True, False):
        serial, log_serial = _run_per_plane(monkeypatch, cfg, lanes_last=lanes_last, threads=1)
        assert log_serial.threads == {threading.current_thread().name}
        assert set(log.calls) == set(log_serial.calls) and len(log.calls) > 1
        for i, calls in log_serial.calls.items():
            assert len(log.calls[i]) == len(calls), i
            for (lanes_a, order_a), (lanes_b, order_b) in zip(calls, log.calls[i]):
                assert lanes_a.shape == lanes_b.shape, i
                assert np.array_equal(_bits(lanes_a), _bits(lanes_b)), i
                assert np.array_equal(order_a, order_b), i
        for a, b in ((serial.cleaned.data, threaded.cleaned.data), (serial.ring, threaded.ring),
                     (serial.cleaned.mask, threaded.cleaned.mask)):
            assert a.dtype == b.dtype and np.array_equal(a.view(np.uint8), b.view(np.uint8))


def test_low_memory_mode_keeps_the_stack_first_layout(monkeypatch):
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    assert pooled_rings._lanes_last() is False
    monkeypatch.delenv("NEBULA3D_LOW_MEMORY")
    assert pooled_rings._lanes_last() is True
