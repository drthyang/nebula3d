"""The symmetry sharing's blocks of H planes on threads give the serial loop's bits.

:meth:`~nebula3d.symmetry.GridSymmetry.orbit_any` and
:meth:`~nebula3d.symmetry.GridSymmetry.orbit_mean` (its row path: every group
that maps L to ±L alone) run their blocks of H planes as units of their own
(:func:`nebula3d.run_policy.units_in_order`): on threads a block reads its
inputs and writes nothing, and the loop writes each block's outputs,
``orbit_mean``'s after the last block, since an orbit spans blocks (on one
thread ``orbit_any``'s block is made in the union itself). These tests hold
every thread count against the serial loop, bit for bit, on a hexagonal, an
orthorhombic and a cubic group (whose operations that mix L with H and K take
``orbit_any``'s general path, and ``orbit_mean``'s voxel path, which stays
serial); check that one thread, the browser's policy and lean memory are the
serial loop on the calling thread (lean memory: ``orbit_mean`` in place, as
before); that nothing is written while the blocks run; and that an exception
in a block stops the blocks and leaves the values as the serial loop leaves
them.
"""

from __future__ import annotations

import os
import threading
import time

import numpy as np
import pytest

from nebula3d import symmetry
from nebula3d.core import HKLVolume
from nebula3d.run_policy import RunPolicy, units_in_order, use_policy
from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops

#: Thread counts held against the serial loop.
THREADS = (2, 4, 8, 12)

#: Each group with a grid it maps onto itself: 6/mmm mixes H and K (equal
#: steps), mmm maps each axis to itself (a grid of three sizes), m-3m mixes L
#: with H and K (orbit_any's general path; orbit_mean's voxel path, which
#: stays serial). H sizes not a multiple of a block (16 planes for orbit_any,
#: 8 for orbit_mean), so the last block is short.
GROUPS = {
    "6/mmm": ("h+k,-h,l; -k,-h,-l; -h,-k,-l", (99, 99, 13)),
    "mmm": ("-h,-k,l; -h,k,-l; -h,-k,-l", (83, 45, 27)),
    "m-3m": ("k,l,h; k,-h,l; -h,-k,-l", (37, 37, 37)),
}


def _bits(a: np.ndarray) -> bytes:
    return np.ascontiguousarray(a).tobytes()


def _group(name: str) -> GridSymmetry:
    text, shape = GROUPS[name]
    axes = [np.linspace(-3.0, 3.0, n) for n in shape]
    vol = HKLVolume(data=np.zeros(shape), sigma=np.ones(shape), mask=np.ones(shape, dtype=bool),
                    h_axis=axes[0], k_axis=axes[1], l_axis=axes[2], ub_matrix=np.eye(3))
    return GridSymmetry.for_volume(vol, parse_symmetry_ops(text))


def _values(shape, dtype=np.float64, seed=3):
    """Values with what the means must carry through: NaN, ±0, ±inf; and
    voxels to share that are not a union of orbits."""
    rng = np.random.default_rng(seed)
    values = rng.normal(0.0, 1.0, shape).astype(dtype)
    values[rng.random(shape) < 0.05] = np.nan
    values[rng.random(shape) < 0.02] = -0.0
    values[rng.random(shape) < 0.02] = 0.0
    values[rng.random(shape) < 0.005] = np.inf
    values[rng.random(shape) < 0.005] = -np.inf
    where = rng.random(shape) < 0.8
    where[:, :3] = False                 # rows of every plane with none to share
    where[8:16] = False                  # a whole block of orbit_mean's with none
    return values, where


def _seed(shape, seed=4):
    return np.random.default_rng(seed).random(shape) < 0.02


def _mean(gs: GridSymmetry, policy: RunPolicy, dtype=np.float64):
    values, where = _values(gs.shape, dtype)
    with use_policy(policy):
        n = gs.orbit_mean(values, where)
    return values, n


@pytest.fixture(scope="module")
def serial():
    """The serial loop's results for each group: orbit_any's, and
    orbit_mean's in both precisions."""
    out = {}
    for name in GROUPS:
        gs = _group(name)
        with use_policy(RunPolicy(threads=1)):
            union = gs.orbit_any(_seed(gs.shape))
        out[name] = (union, {dt: _mean(gs, RunPolicy(threads=1), dt)
                             for dt in (np.float64, np.float32)})
    return out


@pytest.mark.parametrize("threads", THREADS)
@pytest.mark.parametrize("group", list(GROUPS))
def test_orbit_any_at_every_thread_count_gives_the_serial_bits(serial, group, threads):
    gs = _group(group)
    seed = _seed(gs.shape)
    before = seed.copy()
    with use_policy(RunPolicy(threads=threads)):
        got = gs.orbit_any(seed)
    want = serial[group][0]
    assert got.dtype == want.dtype and got.shape == want.shape and got.flags.c_contiguous
    assert _bits(got) == _bits(want)
    assert _bits(seed) == _bits(before)          # the input is only read
    assert want.sum() > seed.sum()               # the union adds voxels


#: The groups whose orbit_mean takes the row path (every operation maps L to
#: ±L alone), whose blocks go on threads.
ROW_GROUPS = ("6/mmm", "mmm")


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("threads", THREADS)
@pytest.mark.parametrize("group", ROW_GROUPS)
def test_orbit_mean_rows_at_every_thread_count_give_the_serial_bits(serial, group, threads,
                                                                    dtype):
    gs = _group(group)
    assert all(symmetry._l_separate(r) for r, _t in gs.index_ops)
    want, want_n = serial[group][1][dtype]
    got, n = _mean(gs, RunPolicy(threads=threads), dtype)
    assert got.dtype == want.dtype == dtype
    assert _bits(got) == _bits(want)
    assert n == want_n
    values, _ = _values(gs.shape, dtype)
    assert _bits(got) != _bits(values)           # the means changed voxels


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("threads", THREADS)
def test_orbit_mean_on_the_voxel_path_runs_serially_at_any_thread_count(monkeypatch, serial,
                                                                        threads, dtype):
    # m-3m mixes L with H and K: orbit_mean takes the voxel path, whose chunks
    # read the means earlier chunks wrote, so it runs in turn whatever the
    # thread count: no units, and the serial bits.
    gs = _group("m-3m")
    assert not all(symmetry._l_separate(r) for r, _t in gs.index_ops)

    def no_units(*args, **kwargs):
        raise AssertionError("the voxel path made units")

    monkeypatch.setattr(symmetry, "units_in_order", no_units)
    want, want_n = serial["m-3m"][1][dtype]
    got, n = _mean(gs, RunPolicy(threads=threads), dtype)
    assert got.dtype == want.dtype == dtype
    assert _bits(got) == _bits(want) and n == want_n


def test_an_orbit_spans_blocks_and_its_means_are_the_serial_ones():
    # -h maps plane i to plane nh - 1 - i: plane 0's orbit lies in the first
    # and the last block, and the 6-fold mixes H and K across many blocks.
    gs = _group("6/mmm")
    nh = gs.shape[0]
    values = np.zeros(gs.shape)
    values[0, 49, 6] = 6.0                       # H = -3, K = 0: H and -H in the orbit
    where = np.ones(gs.shape, dtype=bool)
    with use_policy(RunPolicy(threads=4)):
        gs.orbit_mean(values, where)
    assert values[0, 49, 6] == values[nh - 1, 49, 6] != 0.0
    serial_values = np.zeros(gs.shape)
    serial_values[0, 49, 6] = 6.0
    with use_policy(RunPolicy(threads=1)):
        gs.orbit_mean(serial_values, where)
    assert _bits(values) == _bits(serial_values)


def _where_blocks_run(monkeypatch, policy: RunPolicy) -> dict[str, set[str]]:
    """The threads orbit_any's and orbit_mean's blocks ran on, and whether
    orbit_mean's blocks kept their maps (the in-place path)."""
    seen: dict[str, set[str]] = {"any": set(), "mean": set(), "maps": set()}
    pullback = symmetry._or_pullback
    block_mean = GridSymmetry._rows_block_mean

    def spy_any(*args, **kwargs):
        seen["any"].add(threading.current_thread().name)
        return pullback(*args, **kwargs)

    def spy_mean(self, *args, keep_maps, **kwargs):
        seen["mean"].add(threading.current_thread().name)
        seen["maps"].add(str(keep_maps))
        return block_mean(self, *args, keep_maps=keep_maps, **kwargs)

    monkeypatch.setattr(symmetry, "_or_pullback", spy_any)
    monkeypatch.setattr(GridSymmetry, "_rows_block_mean", spy_mean)
    gs = _group("6/mmm")
    values, where = _values(gs.shape)
    with use_policy(policy):
        gs.orbit_any(_seed(gs.shape))
        gs.orbit_mean(values, where)
    return seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: one thread")
def test_the_blocks_run_on_the_policys_threads(monkeypatch):
    seen = _where_blocks_run(monkeypatch, RunPolicy(threads=4))
    for what in ("any", "mean"):
        assert seen[what] and all(name.startswith("nebula3d-unit") for name in seen[what])
        assert 1 < len(seen[what]) <= 4
    assert seen["maps"] == {"False"}             # the kept means, natively


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy.browser(),
                                    RunPolicy(lean_memory=True, thin_sample=True)])
def test_one_thread_is_the_serial_loop_on_this_thread(monkeypatch, policy):
    # NEBULA3D_THREADS=1, the browser's policy and lean memory: no pool at all.
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    seen = _where_blocks_run(monkeypatch, policy)
    here = {threading.current_thread().name}
    assert seen["any"] == here and seen["mean"] == here
    # Lean memory writes each block's means to their orbits at once, as before.
    assert seen["maps"] == ({"True"} if policy.lean_memory else {"False"})


def test_the_environment_sets_the_block_threads(monkeypatch):
    for name in ("NEBULA3D_LOW_MEMORY", "NEBULA3D_RING_THREADS", "NEBULA3D_RING_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEBULA3D_THREADS", "1")
    assert symmetry._block_threads(13) == 1
    monkeypatch.setenv("NEBULA3D_THREADS", "3")
    assert symmetry._block_threads(13) == min(3, os.cpu_count() or 1)
    assert symmetry._block_threads(1) == 1
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    assert symmetry._block_threads(13) == 1


class _UnitLog:
    """``units_in_order`` for the symmetry module, each unit's start and end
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


@pytest.mark.parametrize("threads", [1, 4])
def test_nothing_is_written_while_the_blocks_run(monkeypatch, threads):
    # orbit_mean's blocks read voxels of other blocks (an orbit spans blocks):
    # the values and the voxels to share are as given at every block's start
    # and end, and the means are written after the last block. orbit_any
    # reads the mask alone.
    gs = _group("6/mmm")
    values, where = _values(gs.shape)
    given, sharing = _bits(values), _bits(where)
    log = _UnitLog(lambda: _bits(values) == given and _bits(where) == sharing)
    monkeypatch.setattr(symmetry, "units_in_order", log.units_in_order)
    with use_policy(RunPolicy(threads=threads)):
        gs.orbit_mean(values, where)
    assert log.started == -(-gs.shape[0] // 8)  # every block of 8 planes
    assert log.checks and all(log.checks)
    assert _bits(values) != given                 # written, after the blocks
    assert _bits(where) == sharing
    seed = _seed(gs.shape)
    held = _bits(seed)
    log = _UnitLog(lambda: _bits(seed) == held)
    monkeypatch.setattr(symmetry, "units_in_order", log.units_in_order)
    with use_policy(RunPolicy(threads=threads)):
        gs.orbit_any(seed)
    assert log.started == -(-gs.shape[0] // 16) and all(log.checks)


class _Stop(Exception):
    pass


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("routine", ["orbit_any", "orbit_mean"])
def test_an_exception_in_a_block_stops_the_blocks(monkeypatch, routine, threads):
    gs = _group("6/mmm")
    stop_lo = 48                                 # block 3 of 16 planes, block 6 of 8
    log = _UnitLog()
    monkeypatch.setattr(symmetry, "units_in_order", log.units_in_order)
    if routine == "orbit_any":
        pullback = symmetry._or_pullback

        def failing(out, lo, *args, **kwargs):
            if lo == stop_lo:
                raise _Stop(lo)
            return pullback(out, lo, *args, **kwargs)

        monkeypatch.setattr(symmetry, "_or_pullback", failing)
        block = 16
    else:
        block_mean = GridSymmetry._rows_block_mean

        def failing(self, values, where, lo, *args, **kwargs):
            if lo == stop_lo:
                raise _Stop(lo)
            return block_mean(self, values, where, lo, *args, **kwargs)

        monkeypatch.setattr(GridSymmetry, "_rows_block_mean", failing)
        block = 8
    values, where = _values(gs.shape)
    given = _bits(values)
    with use_policy(RunPolicy(threads=threads)), pytest.raises(_Stop):
        if routine == "orbit_any":
            gs.orbit_any(_seed(gs.shape))
        else:
            gs.orbit_mean(values, where)
    # Nothing still running once the exception is out, no unit thread left,
    # and nothing starts after.
    assert log.running == 0
    assert not [t for t in threading.enumerate() if t.name.startswith("nebula3d-unit")]
    started = log.started
    time.sleep(0.05)
    assert log.started == started
    # The serial loop stops at the failing block; the threads may have started
    # at most 2 × threads blocks past it.
    stop_block = stop_lo // block + 1
    ahead = 0 if threads == 1 else 2 * threads
    assert stop_block <= log.started <= stop_block + ahead
    # The values are as the serial loop leaves them: untouched (no mean is
    # written before the last block).
    assert _bits(values) == given
