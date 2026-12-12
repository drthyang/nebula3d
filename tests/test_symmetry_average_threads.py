"""The symmetry average's slabs on threads give the serial loop's bits.

:func:`nebula3d.symmetry.symmetry_average` takes its orbits a slab of H planes
at a time, each slab a unit of its own
(:func:`nebula3d.run_policy.units_in_order`): a slab reads the volume at its
own orbits' members and returns their means and σ and its share of R_int's
sums, and the loop adds the sums and writes the means, in the slabs' order.
On threads the loop writes one slab's members while later slabs are read,
which is the serial loop's result only because no two slabs touch one voxel:
that holds when the grid's index maps are a group
(:func:`nebula3d.symmetry.index_maps_are_a_group`), and where they are not the
slabs run in turn. These tests hold every thread count against the serial
loop, bit for bit (data, σ, mask and the record's counts and R_int); check
that every voxel is in exactly one slab's orbits for every Laue class; that a
grid whose maps are no group runs serially at any thread count; that one
thread, the browser's policy and lean memory are the serial loop on the
calling thread; that a slab writes nothing and reads its own orbits as given;
that an exception in a slab stops the slabs where the serial loop stops; and
that on threads the memory stays under the rule of ``docs/development.md``.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import tracemalloc
from typing import Any

import numpy as np
import pytest

from nebula3d import symmetry
from nebula3d.core import HKLVolume
from nebula3d.run_policy import RunPolicy, units_in_order, use_policy
from nebula3d.symmetry import (
    LAUE_PRESETS,
    GridSymmetry,
    close_group,
    index_maps_are_a_group,
    parse_generators,
    symmetry_average,
)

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


#: Each case: a Laue class, a grid it maps onto itself, and the voxels a slab
#: is asked to hold (so the H planes fall into several slabs, the last one
#: short): more slabs than any thread count (6/mmm, 23), fewer than most
#: (mmm, 3), and a group that mixes L with H and K (m-3m: a quarter of the
#: planes a slab, 19 slabs).
CASES = {
    "6/mmm": ((45, 45, 13), 2 * 45 * 13),
    "mmm": ((43, 29, 17), 20 * 29 * 17),
    "-3": ((37, 37, 11), 5 * 37 * 11),
    "m-3m": ((37, 37, 37), 8 * 37 * 37),
}


def _bits(a: np.ndarray) -> bytes:
    return np.ascontiguousarray(a).tobytes()


def _volume(shape, dtype=np.float32, *, estimated=False, constant_sigma=False, seed=5):
    """A volume with what the average must carry through: unmeasured voxels
    and whole unmeasured planes, NaN and inf values, ±0, and σ unknown (NaN)
    at some voxels; on a centred grid of equal steps."""
    rng = np.random.default_rng(seed)
    axes = [0.25 * (np.arange(n) - (n - 1) / 2) for n in shape]
    data = rng.normal(0.0, 1.0, shape).astype(dtype)
    data[rng.random(shape) < 0.04] = np.nan
    data[rng.random(shape) < 0.01] = np.inf
    data[rng.random(shape) < 0.02] = -0.0
    mask = rng.random(shape) > 0.3
    mask[: shape[0] // 6] = False          # slabs with no measured voxel of their own
    sigma = np.abs(rng.normal(0.0, 1.0, shape)).astype(dtype)
    sigma[rng.random(shape) < 0.15] = np.nan
    if constant_sigma:                     # one read-only value for every voxel
        sigma = np.broadcast_to(np.asarray(1.5, dtype=dtype), shape)
    return HKLVolume(data=data, sigma=sigma, mask=mask, h_axis=axes[0], k_axis=axes[1],
                     l_axis=axes[2], ub_matrix=np.eye(3), sigma_estimated=estimated)


def _group(name: str, vol: HKLVolume) -> GridSymmetry:
    return GridSymmetry.for_volume(vol, close_group(parse_generators(dict(LAUE_PRESETS)[name])))


def _average(name: str, policy: RunPolicy, **kwargs):
    """The case *name* averaged under *policy*: the volume's bits and the record."""
    shape, slab_voxels = CASES[name]
    vol = _volume(shape, **kwargs)
    sym = _group(name, vol)
    with use_policy(policy):
        stats = symmetry_average(vol, sym, slab_voxels=slab_voxels)
    r_int = None if stats.r_int is None else float(stats.r_int).hex()
    return (_bits(vol.data), _bits(vol.sigma), _bits(vol.mask),
            (stats.order, stats.measured_before, stats.measured_after, stats.orbits, r_int,
             stats.sigma_defaulted))


#: The volumes each case is averaged as: float32 and float64, σ measured
#: (with unknown values), estimated, and one constant for every voxel.
KINDS = {
    "float32": {"dtype": np.float32},
    "float64": {"dtype": np.float64},
    "estimated": {"dtype": np.float32, "estimated": True},
    "constant": {"dtype": np.float32, "constant_sigma": True},
}


@pytest.fixture(scope="module")
def serial():
    """The serial loop's result for each case and kind of volume."""
    return {(name, kind): _average(name, RunPolicy(threads=1), **kwargs)
            for name in CASES for kind, kwargs in KINDS.items()}


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("threads", _counts(THREADS))
@pytest.mark.parametrize("name", list(CASES))
def test_every_thread_count_gives_the_serial_bits(serial, name, threads, kind):
    got = _average(name, RunPolicy(threads=threads), **KINDS[kind])
    want = serial[name, kind]
    for what, a, b in zip(("data", "sigma", "mask", "record"), got, want):
        assert a == b, what
    shape, _ = CASES[name]
    assert got[0] != _bits(_volume(shape, **KINDS[kind]).data)   # the average changed voxels
    assert want[3][3] > 0 and want[3][4] is not None             # orbits, and an R_int


@pytest.mark.parametrize("name", list(CASES))
def test_the_cases_have_several_slabs(name):
    shape, slab_voxels = CASES[name]
    sym = _group(name, _volume(shape))
    planes = symmetry.slab_planes(sym, slab_voxels)
    assert -(-shape[0] // planes) >= 3 and shape[0] % planes  # the last slab is short


def _slabs_touching(sym: GridSymmetry, planes: int) -> np.ndarray:
    """How many slabs' orbits each voxel is a member of."""
    count = np.zeros(sym.shape, dtype=np.int32)
    for lo in range(0, sym.shape[0], planes):
        ri, rj, rl = symmetry.slab_orbits(sym, lo, min(sym.shape[0], lo + planes))
        seen = np.zeros(sym.shape, dtype=bool)
        for _pos, si, sj, sl in symmetry._orbit_images(sym, ri, rj, rl):
            seen[si, sj, sl] = True
        count += seen
    return count


@pytest.mark.parametrize("planes", [1, 3])
@pytest.mark.parametrize("name", [name for name, _ in LAUE_PRESETS])
def test_every_voxel_is_in_one_slabs_orbits_for_every_laue_class(name, planes):
    # A centred grid of equal steps: every class maps it onto itself, its
    # index maps are a group, and so each voxel belongs to the orbits of
    # exactly one slab, whatever the slabs' size.
    sym = _group(name, _volume((13, 13, 13)))
    assert index_maps_are_a_group(sym)
    count = _slabs_touching(sym, planes)
    assert count.min() == 1 and count.max() == 1


def test_an_off_centre_grid_keeps_one_slab_a_voxel():
    # Images that leave the grid do not count; the maps are a group all the same.
    vol = _volume((14, 11, 7))
    vol.h_axis = vol.h_axis + 1.0          # H from -0.625: its mirror image is mostly off the grid
    sym = _group("mmm", vol)
    assert index_maps_are_a_group(sym)
    count = _slabs_touching(sym, 2)
    assert count.min() == 1 and count.max() == 1


def test_maps_that_are_no_group_are_told_apart():
    sym = _group("6/mmm", _volume((13, 13, 5)))
    assert index_maps_are_a_group(sym)
    ops = list(sym.index_ops)
    # A translation one voxel off: its products are no longer among the maps.
    r, t = ops[3]
    off = GridSymmetry(ops=sym.ops, shape=sym.shape,
                       index_ops=(*ops[:3], (r, t + np.array([1, 0, 0])), *ops[4:]))
    assert not index_maps_are_a_group(off)
    # The identity must come first (the representatives' test skips the first map).
    assert not index_maps_are_a_group(
        GridSymmetry(ops=sym.ops, shape=sym.shape, index_ops=(ops[1], ops[0], *ops[2:])))
    # A map without its inverse among them: closed under products is not enough.
    nothing = (np.zeros((3, 3), dtype=np.int64), np.zeros(3, dtype=np.int64))
    assert not index_maps_are_a_group(
        GridSymmetry(ops=sym.ops[:2], shape=sym.shape, index_ops=(ops[0], nothing)))
    assert not index_maps_are_a_group(GridSymmetry(ops=(), shape=sym.shape, index_ops=()))
    assert index_maps_are_a_group(
        GridSymmetry(ops=sym.ops[:1], shape=sym.shape, index_ops=ops[:1]))


# ---------------------------------------------------------------------------
# A grid whose index maps are no group: the slabs run in turn
# ---------------------------------------------------------------------------
#: A grid GridSymmetry.for_volume accepts for the 4-fold k,-h,l although its
#: rounded index maps are no group: K's step is 0.1 % larger than H's (inside
#: for_volume's tolerance) and the axes are a thousand points long, so one
#: map's translation is a voxel off its products'. Two representatives then
#: reach one voxel, from different slabs.
_NO_GROUP_SHAPE = (1004, 1003, 1)


def _no_group_volume(seed=3) -> HKLVolume:
    rng = np.random.default_rng(seed)
    step_h, step_k = 0.02, 0.02 * 1002 / 1001
    shape = _NO_GROUP_SHAPE
    return HKLVolume(
        data=rng.normal(0.0, 1.0, shape).astype(np.float32),
        sigma=np.abs(rng.normal(0.0, 1.0, shape)).astype(np.float32),
        mask=rng.random(shape) > 0.25,
        h_axis=-10.02 + step_h * np.arange(shape[0]),
        k_axis=-10.02 - step_k + step_k * np.arange(shape[1]),
        l_axis=np.array([0.0]), ub_matrix=np.eye(3))


def _no_group_symmetry(vol: HKLVolume) -> GridSymmetry:
    return GridSymmetry.for_volume(vol, close_group(parse_generators("k,-h,l")))


#: Voxels a slab is asked to hold on that grid: 19 planes, 53 slabs.
_NO_GROUP_SLAB = 20_000


def test_a_grid_whose_maps_are_no_group_has_voxels_in_two_slabs():
    sym = _no_group_symmetry(_no_group_volume())
    assert sym.order == 4 and not index_maps_are_a_group(sym)
    count = _slabs_touching(sym, symmetry.slab_planes(sym, _NO_GROUP_SLAB))
    assert count.max() == 2 and int((count > 1).sum()) > 100


@pytest.mark.parametrize("threads", _counts((1, *THREADS)))
def test_a_grid_whose_maps_are_no_group_runs_in_turn_at_any_thread_count(monkeypatch, threads):
    def run() -> tuple[bytes, bytes, bytes, symmetry.AverageStats]:
        vol = _no_group_volume()
        stats = symmetry_average(vol, _no_group_symmetry(vol), slab_voxels=_NO_GROUP_SLAB)
        return _bits(vol.data), _bits(vol.sigma), _bits(vol.mask), stats

    with use_policy(RunPolicy(threads=1)):
        want = run()

    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    with use_policy(RunPolicy(threads=threads)):
        assert run() == want


# ---------------------------------------------------------------------------
# Where the slabs run
# ---------------------------------------------------------------------------
def _where_slabs_run(monkeypatch, policy: RunPolicy, name: str = "6/mmm") -> set[str]:
    """The threads the slabs' units ran on."""
    seen: set[str] = set()
    terms = symmetry.orbit_terms

    def spy(*args, **kwargs):
        seen.add(threading.current_thread().name)
        return terms(*args, **kwargs)

    monkeypatch.setattr(symmetry, "orbit_terms", spy)
    _average(name, policy)
    return seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: one thread")
def test_the_slabs_run_on_the_policys_threads(monkeypatch):
    seen = _where_slabs_run(monkeypatch, RunPolicy(threads=4))
    assert seen and all(name.startswith("nebula3d-unit") for name in seen)
    assert 1 < len(seen) <= 4


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy.browser(),
                                    RunPolicy(lean_memory=True, thin_sample=True)])
def test_one_thread_is_the_serial_loop_on_this_thread(monkeypatch, policy):
    # NEBULA3D_THREADS=1, the browser's policy and lean memory: no pool at all.
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    assert _where_slabs_run(monkeypatch, policy) == {threading.current_thread().name}


def test_a_single_slab_makes_no_pool(monkeypatch):
    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr("nebula3d.run_policy.ThreadPoolExecutor", no_pool)
    vol = _volume((21, 21, 9))
    with use_policy(RunPolicy(threads=8)):
        symmetry_average(vol, _group("mmm", vol))        # the default slab holds the volume


@pytest.mark.parametrize("threads", _counts((8,)))
def test_the_regrid_symmetrises_on_threads_with_the_serial_bits(monkeypatch, threads):
    # The average's second caller (the regrid onto a refined UB, when it
    # symmetrises its new file) calls it at the default slab size: on a volume
    # of three slabs it runs on the policy's threads, with the serial bits.
    from nebula3d.analysis import ub_regrid

    shape = (129, 129, 129)                 # 63 H planes a slab: 63, 63 and 3

    def symmetrised(policy: RunPolicy) -> tuple[bytes, bytes, bytes]:
        vol = _volume(shape)
        with use_policy(policy):
            ub_regrid._symmetrise(vol, _group("mmm", vol))
        return _bits(vol.data), _bits(vol.sigma), _bits(vol.mask)

    want = symmetrised(RunPolicy(threads=1))
    seen: set[str] = set()
    terms = symmetry.orbit_terms

    def spy(*args, **kwargs):
        seen.add(threading.current_thread().name)
        return terms(*args, **kwargs)

    monkeypatch.setattr(symmetry, "orbit_terms", spy)
    assert symmetrised(RunPolicy(threads=threads)) == want
    assert want[0] != _bits(_volume(shape).data)
    if (os.cpu_count() or 1) > 1:
        assert seen and all(name.startswith("nebula3d-unit") for name in seen)


def test_the_environment_sets_the_slab_threads(monkeypatch):
    for name in ("NEBULA3D_LOW_MEMORY", "NEBULA3D_RING_THREADS", "NEBULA3D_RING_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEBULA3D_THREADS", "1")
    assert symmetry._slab_threads(13) == 1
    monkeypatch.setenv("NEBULA3D_THREADS", "3")
    assert symmetry._slab_threads(13) == min(3, os.cpu_count() or 1)
    assert symmetry._slab_threads(1) == 1
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    assert symmetry._slab_threads(13) == 1


# ---------------------------------------------------------------------------
# What a slab reads and writes
# ---------------------------------------------------------------------------
class _UnitLog:
    """``units_in_order`` for the symmetry module, each unit's start and end
    noted, with a check of its item run at each; and the units running at any
    time."""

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
            try:
                if self._check is not None:
                    before = self._check(item)
                result = unit(item)
                if self._check is not None:
                    after = self._check(item)
                    with self._lock:
                        self.checks.extend((before, after))
                return result
            finally:
                with self._lock:
                    self.running -= 1

        return units_in_order(marked, items, threads)


@pytest.mark.parametrize("threads", _counts((1, 4)))
@pytest.mark.parametrize("name", ["6/mmm", "m-3m"])
def test_a_slab_reads_its_own_orbits_as_given(monkeypatch, name, threads):
    # The loop writes earlier slabs' means while later slabs run: at a slab's
    # start and at its end, every member of its own orbits holds what the
    # volume was given (data, σ and mask), whatever the loop has written.
    shape, slab_voxels = CASES[name]
    vol = _volume(shape)
    sym = _group(name, vol)
    planes = symmetry.slab_planes(sym, slab_voxels)
    given = {what: getattr(vol, what).copy() for what in ("data", "sigma", "mask")}

    def own_orbits_as_given(lo: int) -> bool:
        ri, rj, rl = symmetry.slab_orbits(sym, lo, min(shape[0], lo + planes))
        ok = True
        for _pos, si, sj, sl in symmetry._orbit_images(sym, ri, rj, rl):
            for what, was in given.items():
                ok = ok and _bits(getattr(vol, what)[si, sj, sl]) == _bits(was[si, sj, sl])
        return ok

    log = _UnitLog(own_orbits_as_given)
    monkeypatch.setattr(symmetry, "units_in_order", log.units_in_order)
    with use_policy(RunPolicy(threads=threads)):
        symmetry_average(vol, sym, slab_voxels=slab_voxels)
    slabs = -(-shape[0] // planes)
    assert log.started == slabs and len(log.checks) == 2 * slabs and all(log.checks)
    assert _bits(vol.data) != _bits(given["data"])       # and the means were written


def test_a_slab_writes_nothing():
    # On one thread the loop writes between the units: what a unit leaves in
    # the volume is what it found.
    shape, slab_voxels = CASES["6/mmm"]
    vol = _volume(shape)
    sym = _group("6/mmm", vol)
    found: list[bool] = []

    def unchanged_units(unit, items, threads):
        def marked(item):
            held = [_bits(a) for a in (vol.data, vol.sigma, vol.mask)]
            result = unit(item)
            found.append(held == [_bits(a) for a in (vol.data, vol.sigma, vol.mask)])
            return result

        return units_in_order(marked, items, threads)

    patch = pytest.MonkeyPatch()
    patch.setattr(symmetry, "units_in_order", unchanged_units)
    try:
        with use_policy(RunPolicy(threads=1)):
            symmetry_average(vol, sym, slab_voxels=slab_voxels)
    finally:
        patch.undo()
    assert len(found) >= 3 and all(found)


class _Stop(Exception):
    pass


@pytest.mark.parametrize("threads", _counts((1, 4)))
def test_an_exception_in_a_slab_stops_the_slabs_where_the_serial_loop_stops(monkeypatch, threads):
    shape, slab_voxels = CASES["6/mmm"]
    planes = symmetry.slab_planes(_group("6/mmm", _volume(shape)), slab_voxels)
    stop_slab = 9
    stop_lo = stop_slab * planes
    slab_orbits = symmetry.slab_orbits

    def failing(sym, lo, hi):
        if lo == stop_lo:
            raise _Stop(lo)
        return slab_orbits(sym, lo, hi)

    def stopped(policy: RunPolicy, log: _UnitLog | None):
        vol = _volume(shape)
        sym = _group("6/mmm", vol)
        with monkeypatch.context() as patch:
            patch.setattr(symmetry, "slab_orbits", failing)
            if log is not None:
                patch.setattr(symmetry, "units_in_order", log.units_in_order)
            with use_policy(policy), pytest.raises(_Stop):
                symmetry_average(vol, sym, slab_voxels=slab_voxels)
        return _bits(vol.data), _bits(vol.sigma), _bits(vol.mask)

    want = stopped(RunPolicy(threads=1), None)
    log = _UnitLog()
    got = stopped(RunPolicy(threads=threads), log)
    # Nothing still running once the exception is out, no unit thread left,
    # and nothing starts after.
    assert log.running == 0
    assert not [t for t in threading.enumerate() if t.name.startswith("nebula3d-unit")]
    started = log.started
    time.sleep(0.05)
    assert log.started == started
    # The serial loop stops at the failing slab; the threads may have started
    # at most 2 × threads slabs past it.
    ahead = 0 if threads == 1 else 2 * threads
    assert stop_slab + 1 <= log.started <= stop_slab + 1 + ahead
    # The volume is as the serial loop leaves it: the slabs before the failing
    # one written, the others as given.
    assert got == want
    assert got[0] != _bits(_volume(shape).data)


# ---------------------------------------------------------------------------
# Memory on threads
# ---------------------------------------------------------------------------
def _traced(name: str, n: int, threads: int, outputs: list[int] | None = None) -> int:
    """The traced peak of the average of an n³ volume over *name* on
    *threads* threads, in slabs of 65,536 voxels; with *outputs*, the bytes
    each slab returned are added to it."""
    rng = np.random.default_rng(n)
    axis = 0.05 * (np.arange(n) - (n - 1) / 2)
    shape = (n, n, n)
    vol = HKLVolume(data=rng.random(shape, dtype=np.float32),
                    sigma=rng.random(shape, dtype=np.float32), mask=rng.random(shape) > 0.3,
                    h_axis=axis, k_axis=axis.copy(), l_axis=axis.copy(), ub_matrix=np.eye(3))
    sym = _group(name, vol)

    def noting(unit, items, n_threads):
        def noted(item):
            got = unit(item)
            if got is not None and outputs is not None:
                outputs.append(sum(a.nbytes for a in got if isinstance(a, np.ndarray)))
            return got

        return units_in_order(noted, items, n_threads)

    patch = pytest.MonkeyPatch()
    patch.setattr(symmetry, "units_in_order", noting)
    try:
        with use_policy(RunPolicy(threads=threads)):
            tracemalloc.start()
            try:
                symmetry_average(vol, sym, slab_voxels=1 << 16)
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
    finally:
        patch.undo()


@pytest.mark.skipif(sys.platform == "emscripten" or (os.cpu_count() or 1) < 2,
                    reason="one thread is all there is")
@pytest.mark.parametrize("name, small, big", [("6/mmm", 97, 145), ("mmm", 97, 145),
                                              ("m-3m", 49, 73)])
def test_on_threads_the_memory_stays_under_the_rule(name, small, big):
    # docs/development.md: at T threads a routine holds up to T units' working
    # memory and 2 × T waiting outputs, where the serial loop holds one unit's;
    # here the loop's own write pass (under a unit's working memory) runs
    # beside them. One thread's traced peak stands for a unit's working
    # memory (it is the largest slab's, or the loop's write pass). Measured
    # at 97³ in slabs of 65,536 voxels, 1 → 4 threads (8, 12): 6/mmm 3.6 →
    # 8.3 MB (9.0, 8.8; a slab returns up to 0.74 MB), mmm 3.3 → 12.7 MB
    # (19.3, 19.3; 0.55 MB), m-3m 0.66 → 2.7 MB (4.8, 6.6; 0.05 MB). Fixed
    # by the slab and the threads, not by the grid: the same bound on a grid
    # 1.5 times as fine. (m-3m on smaller grids here, for the suite's time.)
    threads = min(4, os.cpu_count() or 1)
    outputs: list[int] = []
    one = _traced(name, small, 1, outputs)
    bound = (threads + 1) * one + 2 * threads * max(outputs)
    assert one < _traced(name, small, threads) < bound
    grown = _traced(name, big, 1) - one       # what the one-thread peak gains with the grid
    assert _traced(name, big, threads) < bound + (threads + 1) * grown
