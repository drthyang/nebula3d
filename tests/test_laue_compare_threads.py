"""The Laue comparison's slabs on threads give the serial loop's record.

The class sums (``laue_compare._class_sums``, one pass a candidate class) and
the |Q|-shell reference (``_isotropic_sums``, two passes) go over the volume a
slab of H planes at a time.  A slab is a unit of its own
(:func:`nebula3d.run_policy.units_in_order`): it reads the volume and the
masks, writes nothing, and returns its share of the sums, which the loop adds
in the slabs' order.  The masks are bit fields read through a ``_Gather``
that remembers its last call: on threads each slab reads through one of its
own.  These tests hold every thread count against the serial loop, bit for
bit (the record, the bootstrap's replicates, the progress lines); check that
one thread, the browser's policy and lean memory are the serial loop on the
calling thread, through the masks as given; that no gather is read from two
threads; that nothing is written while the slabs run; and that the share a
slab returns adds up to what the loop added before.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import threading

import numpy as np
import pytest

from nebula3d.analysis import laue_compare as lc
from nebula3d.demo import demo_volume
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.utils.counting import bincount
from tests.test_laue_compare import hex_crystal

#: Thread counts held against the serial loop.
THREADS = (2, 4, 8, 12)

_THREAD_PARAMS = [pytest.param(t, marks=pytest.mark.skipif(
    sys.platform == "emscripten", reason="Pyodide has one thread")) for t in THREADS]

native = pytest.mark.skipif(sys.platform == "emscripten", reason="Pyodide has one thread")


def _holes(vol):
    """A corner and a slab of the box unmeasured: the lowest class cannot
    judge every voxel, so the comparison reads its four masks."""
    vol.mask[:9, :7, :] = False
    vol.mask[:, 30:, 33:] = False
    vol.data[~vol.mask] = np.nan
    return vol


def _float32(vol):
    vol.data = vol.data.astype(np.float32)
    vol.sigma = vol.sigma.astype(np.float32)
    return vol


#: Each volume with the slab size that cuts it into many slabs (more than 12,
#: the last one short), so every thread count has slabs to run side by side.
CASES = {
    "hexagonal": (lambda: hex_crystal(n_hk=41, n_l=21), 3000),
    "cubic, part unmeasured": (lambda: _holes(demo_volume(41)), 5000),
    "float32": (lambda: _float32(_holes(demo_volume(41))), 5000),
}


def _record(case: str, policy: RunPolicy, **kwargs):
    """The comparison's record as text (a float's ``repr`` gives its bits
    back), every reading's bootstrap replicates, and the progress lines."""
    make, slab_voxels = CASES[case]
    lines: list[tuple[float, str]] = []
    with use_policy(policy):
        cmp = lc.compare_laue_classes(make(), slab_voxels=slab_voxels,
                                      progress=lambda f, m: lines.append((f, m)), **kwargs)
    readings = [r for c in cmp.candidates for r in (c.all, c.diffuse, c.common_all,
                                                    c.common_diffuse)]
    readings += list(cmp.isotropic.values())
    replicates = [None if r is None or r.replicates is None else r.replicates.tobytes()
                  for r in readings]
    return json.dumps(cmp.to_dict(), sort_keys=True), replicates, lines


@pytest.fixture(scope="module")
def serial():
    return {case: _record(case, RunPolicy(threads=1)) for case in CASES}


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
@pytest.mark.parametrize("case", list(CASES))
def test_every_thread_count_gives_the_serial_record(serial, case, threads):
    text, replicates, lines = _record(case, RunPolicy(threads=threads))
    want_text, want_replicates, want_lines = serial[case]
    assert text == want_text
    assert replicates == want_replicates and any(r is not None for r in replicates)
    assert lines == want_lines and len(lines) > 12  # the same lines, in the same order


def _sums_bits(sums) -> list:
    out = []
    for s in sums:
        for f in dataclasses.fields(s):
            v = getattr(s, f.name)
            out.append((f.name, v.tobytes() if isinstance(v, np.ndarray) else repr(v)))
    return out


def _pass_inputs(case: str):
    """A volume with the comparison's four masks on one gather and a
    placement, as ``compare_laue_classes`` hands them to its passes."""
    make, slab_voxels = CASES[case]
    vol = make()
    candidates, _refused = lc.laue_candidates(vol)
    largest = lc._largest_group(candidates, vol)
    bragg, _r = lc.bragg_neighbourhood(vol, (1, 1, 1), 0.25, 0.25, slab_voxels=slab_voxels)
    codes = lc._codes(vol, bragg)
    lstar = None if largest is None else lc._close_and_place(codes, largest,
                                                             slab_voxels=slab_voxels)
    lc._mark_common(codes, candidates[0].sym, slab_voxels=slab_voxels)
    gather = lc._Gather(codes)
    masks = (lc._Bits(gather, lc._MEASURED), lc._Bits(gather, lc._MEASURED, lc._BRAGG),
             lc._Bits(gather, lc._MEASURED | lc._COMMON_ALL),
             lc._Bits(gather, lc._MEASURED | lc._COMMON_DIFFUSE, lc._BRAGG))
    grid = tuple(int(n) for n in vol.data.shape)
    place = lc._Placement.make(lc._Blocks(4, grid), lstar, largest)
    return vol, candidates, masks, place, slab_voxels


def _passes(inputs, policy: RunPolicy):
    """What each of the comparison's passes gives on *inputs*, and its ticks."""
    vol, candidates, masks, place, slab_voxels = inputs
    ticks: list[float] = []
    with use_policy(policy):
        iso, width = lc._isotropic_sums(vol, masks[:2], place=place, slab_voxels=slab_voxels)
        per_class = [lc._class_sums(vol, c.sym, masks, place=place,
                                    slab_voxels=slab_voxels // 2, progress=ticks.append)
                     for c in candidates]
    return ([_sums_bits(iso), repr(width)], [_sums_bits(s) for s in per_class], ticks)


@pytest.fixture(scope="module")
def serial_passes():
    """The serial loop's passes of each case, on inputs of their own."""
    return {case: _passes(_pass_inputs(case), RunPolicy(threads=1)) for case in CASES}


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
@pytest.mark.parametrize("case", list(CASES))
def test_each_pass_gives_the_serial_sums(serial_passes, case, threads):
    inputs = _pass_inputs(case)
    assert _passes(inputs, RunPolicy(threads=threads)) == serial_passes[case]
    vol, candidates, masks, place, _slab_voxels = inputs
    assert any(s.orbits > 0 for s in lc._class_sums(vol, candidates[-1].sym, masks, place=place))


def _where_slabs_run(monkeypatch, policy: RunPolicy):
    """The threads the slabs' work ran on, and which gather each thread read
    through, in a comparison under *policy*."""
    slabs: set[str] = set()
    reads: dict[int, set[str]] = {}
    made: list[lc._Gather] = []
    orbit_terms, q_of = lc.orbit_terms, lc.q_magnitude_from_axes
    init, call = lc._Gather.__init__, lc._Gather.__call__

    def spy_terms(*args, **kwargs):
        slabs.add(threading.current_thread().name)
        return orbit_terms(*args, **kwargs)

    def spy_q(*args, **kwargs):
        slabs.add(threading.current_thread().name)
        return q_of(*args, **kwargs)

    def spy_init(self, codes):
        made.append(self)
        init(self, codes)

    def spy_call(self, index):
        reads.setdefault(id(self), set()).add(threading.current_thread().name)
        return call(self, index)

    monkeypatch.setattr(lc, "orbit_terms", spy_terms)
    monkeypatch.setattr(lc, "q_magnitude_from_axes", spy_q)
    monkeypatch.setattr(lc._Gather, "__init__", spy_init)
    monkeypatch.setattr(lc._Gather, "__call__", spy_call)
    make, slab_voxels = CASES["cubic, part unmeasured"]
    with use_policy(policy):
        lc.compare_laue_classes(make(), slab_voxels=slab_voxels)
    return slabs, reads, made


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy.browser(),
                                    RunPolicy(lean_memory=True, thin_sample=True, threads=8)],
                         ids=["one thread", "browser", "lean memory"])
def test_one_thread_is_the_serial_loop_through_the_masks_as_given(monkeypatch, policy):
    slabs, reads, made = _where_slabs_run(monkeypatch, policy)
    here = threading.current_thread().name
    assert slabs == {here}
    # One gather, the comparison's own: no slab made another.
    assert len(made) == 1 and set(reads) == {id(made[0])} and reads[id(made[0])] == {here}


@native
def test_on_threads_each_slab_reads_through_a_gather_of_its_own(monkeypatch):
    slabs, reads, made = _where_slabs_run(monkeypatch, RunPolicy(threads=4))
    here = threading.current_thread().name
    pool = {name for name in slabs if name.startswith("nebula3d-unit")}
    assert len(pool) > 1  # the slabs ran side by side
    # No gather was read from two threads, so none handed a slab the codes
    # another slab gathered ...
    assert all(len(names) == 1 for names in reads.values())
    # ... the comparison's own was read on this thread alone (the passes that
    # stay serial: the autocorrelation's), and the slabs' were made for them.
    assert reads[id(made[0])] == {here}
    assert len(made) > len(pool) and all(
        reads.get(id(g), {here}) <= pool for g in made[1:] if id(g) in reads)


def test_own_masks_share_one_new_gather_and_read_the_same_voxels():
    codes = np.random.default_rng(5).integers(0, 16, (6, 7, 8)).astype(np.uint8)
    gather = lc._Gather(codes)
    plain = codes > 3
    masks = (lc._Bits(gather, lc._MEASURED), lc._Bits(gather, lc._MEASURED, lc._BRAGG), plain,
             lc._Bits(codes, lc._MEASURED | lc._COMMON_DIFFUSE, lc._BRAGG))
    own = lc._own_masks(masks)
    assert own[2] is plain
    assert own[0]._gather is own[1]._gather is not gather       # shared before: shared still
    assert own[3]._gather not in (own[0]._gather, masks[3]._gather)
    assert own[0]._gather.codes is codes
    index = (np.array([0, 5, 2]), np.array([6, 0, 3]), np.array([7, 1, 0]))
    for m, o in zip(masks, own):
        assert np.array_equal(m[index], o[index]) and np.array_equal(m[slice(1, 4)],
                                                                      o[slice(1, 4)])
    assert gather._index is not own[0]._gather._index or gather._index is None


@native
def test_nothing_is_written_while_the_slabs_run():
    make, slab_voxels = CASES["cubic, part unmeasured"]
    want = _record("cubic, part unmeasured", RunPolicy(threads=1))[0]
    vol = make()
    held = vol.data.tobytes(), vol.sigma.tobytes(), vol.mask.tobytes()
    for a in (vol.data, vol.sigma, vol.mask, vol.h_axis, vol.k_axis, vol.l_axis, vol.ub_matrix):
        a.flags.writeable = False  # a write to the volume would raise
    with use_policy(RunPolicy(threads=8)):
        cmp = lc.compare_laue_classes(vol, slab_voxels=slab_voxels)
    assert json.dumps(cmp.to_dict(), sort_keys=True) == want
    assert held == (vol.data.tobytes(), vol.sigma.tobytes(), vol.mask.tobytes())


@native
def test_the_codes_are_only_read_by_the_slabs(monkeypatch):
    """The passes on threads get the codes finished: a slab that wrote them
    would raise."""
    vol, candidates, masks, place, slab_voxels = _pass_inputs("cubic, part unmeasured")
    masks[0]._gather.codes.flags.writeable = False
    for a in (place.index, place.rot, place.shift, place.lstar):
        if a is not None:
            a.flags.writeable = False
    with use_policy(RunPolicy(threads=8)):
        lc._isotropic_sums(vol, masks[:2], place=place, slab_voxels=slab_voxels)
        for c in candidates:
            lc._class_sums(vol, c.sym, masks, place=place, slab_voxels=slab_voxels)


@pytest.mark.parametrize("threads", [1, pytest.param(4, marks=native)])
def test_a_progress_callback_that_raises_stops_the_slabs(threads):
    vol, candidates, masks, place, slab_voxels = _pass_inputs("hexagonal")
    seen: list[float] = []

    class Stop(Exception):
        pass

    def stop(fraction: float) -> None:
        seen.append(fraction)
        if len(seen) == 3:
            raise Stop

    with use_policy(RunPolicy(threads=threads)), pytest.raises(Stop):
        lc._class_sums(vol, candidates[0].sym, masks, place=place, slab_voxels=slab_voxels,
                       progress=stop)
    assert len(seen) == 3  # the loop ended at its third slab, as the serial loop does
    assert not [t for t in threading.enumerate() if t.name.startswith("nebula3d-unit")]


@native
def test_the_thread_setting_and_the_memory_budget_cap_the_slabs():
    small = 1 << 20  # a slab's working memory far inside the budget
    with use_policy(RunPolicy(threads=3)):
        assert lc._slab_threads(40, small) == min(3, lc.current_policy().threads_for(40))
        assert lc._slab_threads(2, small) == 2 and lc._slab_threads(1, small) == 1
    with use_policy(RunPolicy(threads=1)):
        assert lc._slab_threads(40, small) == 1
    with use_policy(RunPolicy.browser()):
        assert lc._slab_threads(40, small) == 1
    # The slabs that run at once hold no more than the budget together.
    with use_policy(RunPolicy(threads=64)):
        most = lc.current_policy().threads_for(1000)
        assert lc._slab_threads(1000, lc.SLAB_MEMORY / 3.5) == min(3, most)
        assert lc._slab_threads(1000, lc.SLAB_MEMORY) == 1
        assert lc._slab_threads(1000, 10 * lc.SLAB_MEMORY) == 1  # one slab is the serial loop


@native
def test_a_budget_of_one_slab_runs_the_serial_loop(monkeypatch):
    monkeypatch.setattr(lc, "SLAB_MEMORY", 1)
    slabs, reads, made = _where_slabs_run(monkeypatch, RunPolicy(threads=8))
    assert slabs == {threading.current_thread().name} and len(made) == 1


@native  # the count is the 64-bit build's (index arrays of 8 bytes)
@pytest.mark.parametrize("n_masks", [2, 4])
def test_a_slab_holds_what_the_budget_counts_for_it(n_masks):
    """The budget's count of a slab's working memory is the traced peak of
    the pass on one thread, on slabs whose every voxel is a representative
    (the lowest class's first slabs), to within the bounds below: a pass that
    came to hold half as much again would no longer fit the budget's count."""
    import tracemalloc

    vol, candidates, masks, place, _slab_voxels = _pass_inputs("cubic, part unmeasured")
    nh, nk, nl = vol.data.shape
    planes = 8
    lowest = candidates[0].sym
    assert lowest.order == 2 and lc.slab_planes(lowest, planes * nk * nl) == planes
    with use_policy(RunPolicy(threads=1)):
        tracemalloc.start()
        try:
            lc._class_sums(vol, lowest, masks[:n_masks], place=place,
                           slab_voxels=planes * nk * nl)
            class_peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.reset_peak()
            lc._isotropic_sums(vol, masks[:2], place=place, slab_voxels=planes * nk * nl)
            shell_peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    voxels = planes * nk * nl
    counted = voxels * (lc._CLASS_SLAB_BYTES + lc._CLASS_SLAB_BYTES_A_MASK * n_masks)
    # Slabs this small (13,448 voxels) hold more besides their per-voxel arrays
    # than real ones: about 1.1 and 1.4 times the count here, 1.0 at 161³.
    assert 0.6 * counted < class_peak < 1.5 * counted
    assert 0.6 * voxels * lc._SHELL_SLAB_BYTES < shell_peak < 1.5 * voxels * lc._SHELL_SLAB_BYTES


def _add_orbits_before(s, d, a, nu, members, *, chi2=None, dof=None, block=None) -> None:
    """``_Sums.add_orbits`` as it was before a slab returned its share."""
    s.dev += float(d.sum())
    s.mag += float(a.sum())
    s.noise += float(nu.sum())
    s.orbits += int(d.size)
    s.voxels += int(np.rint(members.sum()))
    s.pairs += int(np.rint((members * (members - 1.0) / 2.0).sum()))
    s.nonzero += int(np.count_nonzero(a > 0))
    s.dd += float(np.dot(d, d))
    s.dn += float(np.dot(d, nu))
    s.nn += float(np.dot(nu, nu))
    if chi2 is not None and dof is not None:
        s.chi2 += float(chi2.sum())
        s.dof += float(dof.sum())
    if block is not None and s.block_dev is not None and s.block_noise is not None:
        n = s.block_dev.size
        s.block_dev += bincount(block, d, minlength=n)[:n]
        s.block_noise += bincount(block, nu, minlength=n)[:n]


@pytest.mark.parametrize("with_blocks", [True, False])
@pytest.mark.parametrize("with_chi2", [True, False])
def test_shares_added_in_order_are_the_sums_added_before(with_blocks, with_chi2):
    rng = np.random.default_rng(11)
    n_blocks = 37
    old = lc._Sums(block_dev=np.zeros(n_blocks) if with_blocks else None,
                   block_noise=np.zeros(n_blocks) if with_blocks else None)
    new = dataclasses.replace(old, block_dev=None if old.block_dev is None else np.zeros(n_blocks),
                              block_noise=None if old.block_noise is None
                              else np.zeros(n_blocks))
    direct = dataclasses.replace(new, block_dev=None if old.block_dev is None
                                 else np.zeros(n_blocks),
                                 block_noise=None if old.block_noise is None
                                 else np.zeros(n_blocks))
    shares = []
    for size in (0, 1, 7, 900, 5000, 3, 12345):
        d = np.abs(rng.normal(0.0, 10.0 ** rng.integers(-3, 6), size))
        a = np.abs(rng.normal(0.0, 1e3, size))
        a[rng.random(size) < 0.2] = 0.0
        nu = np.abs(rng.normal(0.0, 3.0, size))
        members = rng.integers(2, 25, size).astype(np.float64)
        chi2 = rng.random(size) * 5 if with_chi2 else None
        dof = np.maximum(members - 1.0, 0.0) if with_chi2 else None
        # Every orbit placed, where a placement is given, as the passes do.
        block = rng.integers(0, n_blocks, size).astype(np.intp)
        _add_orbits_before(old, d, a, nu, members, chi2=chi2, dof=dof, block=block)
        direct.add_orbits(d, a, nu, members, chi2=chi2, dof=dof, block=block)
        shares.append(lc._share(d, a, nu, members, chi2=chi2, dof=dof, block=block,
                                blocks=n_blocks if with_blocks else None))
    for share in shares:  # made first, added after, in the same order
        new.add(share)
    assert _sums_bits([new]) == _sums_bits([old]) == _sums_bits([direct])
    assert old.orbits == 18256 and old.dd > 0
    assert (old.chi2 > 0) == with_chi2
    assert (old.block_dev is not None and old.block_dev.sum() > 0) == with_blocks
