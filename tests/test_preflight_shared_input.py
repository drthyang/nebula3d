"""The UB check and the Laue comparison read one trimmed copy of the raw volume.

Natively the server holds the raw volume in memory (``volumes.load_volume``).
The UB check trimmed a copy of it, and the Laue comparison read the file again
and trimmed that.  Both now ask for the cached volume's trimmed copy
(``volumes.trimmed_volume``): the bytes each read before, made once while both
run, kept by nothing but the checks reading it, and read only.  In lean memory
(the browser) each check reads as before.
"""

from __future__ import annotations

import copy
import dataclasses
import gc
import os
import sys
import threading

import numpy as np
import pytest

import nebula3d
from nebula3d.analysis import ub_refine
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PipelineParams, load_input
from nebula3d.preprocessing import sampling
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.server import laue
from nebula3d.server import volumes as vol_mod

#: Grid points per axis (8m + 1 keeps every node on a voxel).
N = 41

native = pytest.mark.skipif(sys.platform == "emscripten",
                            reason="Pyodide runs the browser's policy: each check reads alone")


@pytest.fixture
def raw(tmp_path):
    """The demo with a corner and a slab of its box unmeasured, so the
    coverage has an edge inside the volume for the trim to take."""
    vol = demo_volume(N)
    vol.mask[:9, :7, :] = False
    vol.mask[:, 30:, 33:] = False
    vol.data[~vol.mask] = np.nan
    vol.sigma[~vol.mask] = np.nan
    path = tmp_path / "demo.nxs"
    nebula3d.save(vol, path)
    vol_mod.release()
    laue.clear_cache()
    yield path
    vol_mod.release()
    laue.clear_cache()


def _same_volume(a, b) -> None:
    """Every field of two volumes, bit for bit, with the arrays' types and layout."""
    for f in dataclasses.fields(a):
        x, y = getattr(a, f.name), getattr(b, f.name)
        if isinstance(x, np.ndarray):
            assert x.dtype == y.dtype and x.shape == y.shape, f.name
            assert x.flags.c_contiguous and y.flags.c_contiguous, f.name
            assert x.tobytes() == y.tobytes(), f.name
        else:
            assert type(x) is type(y) and x == y, f.name


@native
@pytest.mark.parametrize("edge_trim", [0, 1, 2])
def test_the_comparison_reads_the_bytes_it_read_from_the_file(raw, edge_trim):
    params = PipelineParams(edge_trim=edge_trim)
    before = load_input(raw, params, stage="symmetry_average")
    assert laue._cached_input(raw, params) is None  # nothing to share yet
    cached = vol_mod.load_volume(raw)
    held = cached.data.tobytes(), cached.sigma.tobytes(), cached.mask.tobytes()
    shared = laue.comparison_input(raw, params)
    _same_volume(before, shared)
    # It is the cached volume's trimmed copy, not the file read again ...
    assert shared is vol_mod.trimmed_volume(raw, cached, raw.stat().st_mtime, edge_trim)[0]
    # ... the trim took voxels (so the bytes above say something) ...
    assert (edge_trim == 0) == (shared.mask.tobytes() == cached.mask.tobytes())
    # ... and the cached volume is as it was read.
    assert held == (cached.data.tobytes(), cached.sigma.tobytes(), cached.mask.tobytes())


@native
def test_the_ub_check_refines_on_the_bytes_it_trimmed_itself(raw, monkeypatch):
    seen = []
    refine = ub_refine.refine_ub

    def noting(vol, **kwargs):
        seen.append(vol)
        return refine(vol, **kwargs)

    monkeypatch.setattr(ub_refine, "refine_ub", noting)
    shared = vol_mod._ub_check(raw, (1, 1, 1), None)
    with use_policy(RunPolicy(lean_memory=True)):  # as before: a copy of its own
        own = vol_mod._ub_check(raw, (1, 1, 1), None)
    assert shared == own
    a, b = seen
    _same_volume(a, b)
    assert not a.data.flags.writeable and b.data.flags.writeable
    # What the check trimmed before: a copy of the cached volume, one layer.
    cached = vol_mod.load_volume(raw)
    before = dataclasses.replace(cached, data=cached.data.copy(), sigma=cached.sigma.copy(),
                                 mask=cached.mask.copy())
    assert sampling.trim_coverage_edge(before, 1) > 0
    _same_volume(a, before)


@native
def test_the_records_are_the_ones_each_check_gave_alone(raw, monkeypatch):
    params = PipelineParams()
    ub = vol_mod.volume_ub_check(raw)
    table = laue.laue_compare(raw, params)  # the raw volume is cached: the shared copy
    vol_mod.release()
    laue.clear_cache()
    monkeypatch.setattr(laue, "comparison_input",
                        lambda path, p: load_input(path, p, stage="symmetry_average"))
    assert laue.laue_compare(raw, params) == table
    with use_policy(RunPolicy(lean_memory=True)):
        assert vol_mod.volume_ub_check(raw, (1, 1, 1), None) is not ub
        vol_mod.release()
        assert vol_mod.volume_ub_check(raw) == ub


@native
def test_one_trimmed_volume_while_a_check_reads_it_and_none_after(raw):
    cached = vol_mod.load_volume(raw)
    mtime = raw.stat().st_mtime
    a, n = vol_mod.trimmed_volume(raw, cached, mtime)
    b, m = vol_mod.trimmed_volume(raw, cached, mtime)
    assert a is b and n == m > 0
    assert laue.comparison_input(raw, PipelineParams()) is a
    # Another edge trim is another volume.
    assert vol_mod.trimmed_volume(raw, cached, mtime, 2)[0] is not a
    for arr in (a.data, a.sigma, a.mask):
        assert not arr.flags.writeable
        with pytest.raises(ValueError):
            arr[0, 0, 0] = 0
    assert cached.data.flags.writeable and a.data is not cached.data
    # Nothing here keeps it: the last check to end frees it.
    del a, b
    gc.collect()
    assert all(ref() is None for ref, _n in vol_mod._trimmed.values())
    again, k = vol_mod.trimmed_volume(raw, cached, mtime)
    assert k == n and len(vol_mod._trimmed) == 1  # made again, the dead entries dropped


@native
def test_checks_that_start_together_make_one_copy(raw, monkeypatch):
    cached = vol_mod.load_volume(raw)
    mtime = raw.stat().st_mtime
    trims = []
    started = threading.Event()
    trim = sampling.trim_coverage_edge

    def slow_trim(vol, voxels=1, **kwargs):
        trims.append(voxels)
        started.set()
        threading.Event().wait(0.2)  # the others arrive while this one trims
        return trim(vol, voxels, **kwargs)

    monkeypatch.setattr(sampling, "trim_coverage_edge", slow_trim)
    got = []

    def ask():
        got.append(vol_mod.trimmed_volume(raw, cached, mtime)[0])

    first = threading.Thread(target=ask)
    first.start()
    assert started.wait(10)
    others = [threading.Thread(target=ask) for _ in range(3)]
    for t in others:
        t.start()
    for t in [first, *others]:
        t.join(30)
    assert trims == [1] and len(got) == 4 and all(v is got[0] for v in got)


@native
def test_the_comparison_reads_the_file_where_the_cached_volume_is_not_its_input(
        raw, monkeypatch):
    read = []
    monkeypatch.setattr(laue, "load_input", lambda path, p, **kw: read.append(kw) or "read")
    # Not in memory: nothing is loaded for the comparison's sake.
    assert laue.comparison_input(raw, PipelineParams()) == "read"
    assert vol_mod.cached_count() == 0
    vol_mod.load_volume(raw)
    assert laue.comparison_input(raw, PipelineParams()) != "read"
    # Another precision than the cached volume's, a symmetry that shares the
    # trim, lean memory: the file, as before.
    assert laue.comparison_input(raw, PipelineParams(precision="float32")) == "read"
    assert laue.comparison_input(raw, PipelineParams(symmetry="-h,-k,-l")) == "read"
    with use_policy(RunPolicy(lean_memory=True)):
        assert laue.comparison_input(raw, PipelineParams()) == "read"
    with use_policy(RunPolicy.browser()):
        assert laue.comparison_input(raw, PipelineParams()) == "read"
    assert read == [{"stage": "symmetry_average"}] * 5


def test_lean_memory_trims_a_copy_of_its_own(raw, monkeypatch):
    """The browser's path: the UB check copies the cached volume and trims it
    in place, and asks for no shared one."""
    monkeypatch.setattr(vol_mod, "trimmed_volume", lambda *a, **k: pytest.fail("shared"))
    with use_policy(RunPolicy.browser()):
        out = vol_mod._ub_check(raw, (1, 1, 1), None)
    assert out["n_used"] > 0 and not vol_mod._trimmed  # the fixture released the others'


# ---------------------------------------------------------------------------
# The two checks at once
# ---------------------------------------------------------------------------
@native
def test_the_checks_run_together_on_one_copy_and_give_the_records_of_each_alone(
        raw, monkeypatch):
    """The UB check and the Laue comparison started together, as the server's
    request threads run them: one read of the file, one trimmed copy, held
    until the last of them ends, and the records each gives alone."""
    params = PipelineParams()
    alone_ub = vol_mod.volume_ub_check(raw)
    alone_laue = laue.laue_compare(raw, params)
    vol_mod.release()
    laue.clear_cache()
    assert vol_mod.cached_count() == 0

    trims: list[int] = []
    inputs: dict[str, list] = {"ub": [], "laue": []}
    alive_after_ub: list[bool] = []
    ub_done, laue_reading = threading.Event(), threading.Event()
    trim, refine, compare = sampling.trim_coverage_edge, ub_refine.refine_ub, \
        laue.compare_laue_classes

    def counting_trim(vol, voxels=1, **kwargs):
        trims.append(voxels)
        return trim(vol, voxels, **kwargs)

    def noting_refine(vol, **kwargs):
        inputs["ub"].append(vol)
        laue_reading.wait(30)  # the comparison holds the copy too before this check ends
        return refine(vol, **kwargs)

    def noting_compare(vol, **kwargs):
        inputs["laue"].append(vol)
        laue_reading.set()
        ub_done.wait(30)  # the UB check has ended: the copy is this comparison's alone
        alive_after_ub.append(not vol.data.flags.writeable and vol.mask.any())
        return compare(vol, **kwargs)

    monkeypatch.setattr(sampling, "trim_coverage_edge", counting_trim)
    monkeypatch.setattr(ub_refine, "refine_ub", noting_refine)
    monkeypatch.setattr(laue, "compare_laue_classes", noting_compare)
    reading, load = threading.Event(), nebula3d.load

    def noting_load(path, **kwargs):
        reading.set()
        return load(path, **kwargs)

    monkeypatch.setattr(nebula3d, "load", noting_load)
    reads = vol_mod.read_count()
    got: dict[str, object] = {}

    def ub():
        try:
            got["ub"] = vol_mod.volume_ub_check(raw)
        finally:
            ub_done.set()

    def compare_classes():
        # Started as the UB check reads the file: that read is waited for.
        got["laue"] = laue.laue_compare(raw, params)

    threads = [threading.Thread(target=ub), threading.Thread(target=compare_classes)]
    threads[0].start()
    # The read of the file itself, not any load under way: the UB check is a load
    # of its own before it reads, and a comparison that looks then finds no volume
    # and reads the file for itself.
    assert reading.wait(60)
    threads[1].start()
    for t in threads:
        t.join(120)
    assert got["ub"] == alone_ub and got["laue"] == alone_laue
    assert vol_mod.read_count() == reads + 1  # the file was read once, for both
    assert trims == [1]                       # and trimmed once
    assert inputs["ub"][0] is inputs["laue"][0]
    assert alive_after_ub == [True]
    # Nothing keeps the copy once both have ended.
    inputs.clear()
    gc.collect()
    assert all(ref() is None for ref, _n in vol_mod._trimmed.values())


@native
def test_a_read_under_way_is_waited_for_and_nothing_else_is_read(raw, monkeypatch):
    reading, go = threading.Event(), threading.Event()
    load = nebula3d.load

    def slow_load(path, **kwargs):
        reading.set()
        go.wait(30)
        return load(path, **kwargs)

    mtime = raw.stat().st_mtime
    reads = vol_mod.read_count()
    assert vol_mod.cached_volume(raw, mtime) is None and vol_mod.read_count() == reads
    monkeypatch.setattr(nebula3d, "load", slow_load)
    got = []
    reader = threading.Thread(target=lambda: got.append(vol_mod.load_volume(raw)))
    reader.start()
    assert reading.wait(30)
    waiter = threading.Thread(target=lambda: got.append(vol_mod.cached_volume(raw, mtime)))
    waiter.start()
    waiter.join(0.2)
    assert waiter.is_alive()  # it waits for the read, and reads nothing itself
    go.set()
    reader.join(30)
    waiter.join(30)
    assert len(got) == 2 and got[0] is got[1] and vol_mod.read_count() == reads + 1


@native
def test_a_read_that_ends_between_the_look_and_the_wait_is_found(raw, monkeypatch):
    """The volume is not cached when the comparison looks, and by the time it
    would wait the UB check's read has ended: it is in the cache by then, and
    the comparison takes its trimmed copy instead of reading the file again."""
    params = PipelineParams()
    mtime = raw.stat().st_mtime
    look, wait = vol_mod._cached_volume, vol_mod._flights.wait
    read: list = []
    waits: list = []

    def look_then_the_read_ends(key):
        found = look(key)
        if not read:
            assert found is None  # the first look, before the read ends
            read.append(None)     # load_volume looks too
            read[0] = vol_mod.load_volume(raw)
        return found

    def noting_wait(key, kind):
        waits.append(wait(key, kind))
        return waits[-1]

    monkeypatch.setattr(vol_mod, "_cached_volume", look_then_the_read_ends)
    monkeypatch.setattr(vol_mod._flights, "wait", noting_wait)
    monkeypatch.setattr(laue, "load_input",
                        lambda *a, **k: pytest.fail("the comparison read the file itself"))
    reads = vol_mod.read_count()
    got = laue.comparison_input(raw, params)
    assert waits == [None]  # no read was under way any more: the gap was met
    assert got is vol_mod.trimmed_volume(raw, read[0], mtime, params.edge_trim)[0]
    assert vol_mod.read_count() == reads + 1  # the UB check's


@native
def test_a_waiter_gets_the_volume_of_a_read_that_was_not_kept(raw, monkeypatch):
    """The file changes while it is read, so the volume is not cached: whoever
    waits for that read gets its volume from the read, not from the cache."""
    reading, waiting, go = threading.Event(), threading.Event(), threading.Event()
    load = nebula3d.load
    mtime = raw.stat().st_mtime

    def load_a_file_that_changes(path, **kwargs):
        reading.set()
        assert go.wait(30)
        vol = load(path, **kwargs)
        os.utime(path, (mtime + 10, mtime + 10))
        return vol

    class Noted(threading.Event):
        def wait(self, timeout=None):
            waiting.set()
            return super().wait(timeout)

    monkeypatch.setattr(nebula3d, "load", load_a_file_that_changes)
    read, waited = [], []
    reader = threading.Thread(target=lambda: read.append(vol_mod.load_volume(raw)))
    reader.start()
    assert reading.wait(30)
    (call,) = vol_mod._flights._calls.values()  # the read under way
    call.done = Noted()
    waiter = threading.Thread(target=lambda: waited.append(vol_mod.cached_volume(raw, mtime)))
    waiter.start()
    assert waiting.wait(30)  # it has looked in the cache, and waits
    go.set()
    reader.join(30)
    waiter.join(30)
    assert vol_mod.cached_count() == 0
    assert len(read) == len(waited) == 1 and waited[0] is read[0]


@native
def test_nothing_is_read_where_no_volume_is_cached_or_being_read(raw, monkeypatch):
    monkeypatch.setattr(nebula3d, "load", lambda *a, **k: pytest.fail("the file was read"))
    reads = vol_mod.read_count()
    assert vol_mod.cached_volume(raw, raw.stat().st_mtime) is None
    assert vol_mod.read_count() == reads and vol_mod.cached_count() == 0


@native
def test_the_comparisons_own_read_gives_the_record_of_the_shared_copy(raw, monkeypatch):
    """What the comparison answered when it missed the cached volume."""
    params = PipelineParams()
    own = laue.laue_compare(raw, params)
    assert vol_mod.cached_count() == 0  # it read the file itself
    laue.clear_cache()
    vol_mod.load_volume(raw)
    assert laue._cached_input(raw, params) is not None
    monkeypatch.setattr(laue, "load_input",
                        lambda *a, **k: pytest.fail("the comparison read the file itself"))
    shared = laue.laue_compare(raw, params)
    assert repr(own) == repr(shared)  # a float's repr gives its bits


# ---------------------------------------------------------------------------
# Side by side only on the one copy; else in turn, as before
# ---------------------------------------------------------------------------
def _run_both(raw, params, policy, first, monkeypatch, cached=True):
    """The UB check and the Laue comparison of *raw* asked at once under
    *policy*, *first* asked first and the other while that one computes; the
    raw volume in the server's memory, as the preflight's earlier checks leave
    it (*cached*).  Returns the two records and the most checks that computed
    at one time."""
    vol_mod.release()
    laue.clear_cache()
    if cached:
        vol_mod.load_volume(raw)
    lock = threading.Lock()
    active: set[str] = set()
    most = [0]
    entered = {"ub": threading.Event(), "laue": threading.Event()}
    asked = threading.Event()
    refine, compare = ub_refine.refine_ub, laue.compare_laue_classes

    def computing(name, fn):
        def wrapped(*args, **kwargs):
            with lock:
                active.add(name)
                most[0] = max(most[0], len(active))
            entered[name].set()
            other = entered["laue" if name == "ub" else "ub"]
            if name == first:
                # Give the other check, asked meanwhile, the time to compute
                # beside this one if anything lets it.
                asked.wait(30)
                other.wait(0.5)
            try:
                return fn(*args, **kwargs)
            finally:
                with lock:
                    active.discard(name)
        return wrapped

    monkeypatch.setattr(ub_refine, "refine_ub", computing("ub", refine))
    monkeypatch.setattr(laue, "compare_laue_classes", computing("laue", compare))
    got: dict[str, object] = {}

    def ask(name):
        with use_policy(policy):  # a thread does not inherit the policy
            got[name] = (vol_mod.volume_ub_check(raw) if name == "ub"
                         else laue.laue_compare(raw, params))

    second = "laue" if first == "ub" else "ub"
    threads = {name: threading.Thread(target=ask, args=(name,)) for name in (first, second)}
    threads[first].start()
    assert entered[first].wait(60)
    threads[second].start()
    asked.set()
    for t in threads.values():
        t.join(120)
    assert not any(t.is_alive() for t in threads.values())
    monkeypatch.setattr(ub_refine, "refine_ub", refine)
    monkeypatch.setattr(laue, "compare_laue_classes", compare)
    return got["ub"], got["laue"], most[0]


#: The cases where a check holds a volume of its own, so the two run in turn:
#: the settings of the comparison, and the policy both run under.
IN_TURN = {
    "lean memory": ({}, RunPolicy(lean_memory=True, thin_sample=True)),
    "the browser's policy": ({}, RunPolicy.browser()),
    "one thread": ({}, RunPolicy(threads=1)),
    "edge trim 2": ({"edge_trim": 2}, RunPolicy(threads=4)),
    "edge trim 0": ({"edge_trim": 0}, RunPolicy(threads=4)),
    "float32": ({"precision": "float32"}, RunPolicy(threads=4)),
    "a symmetry sharing the trim": ({"symmetry": "-h,-k,-l"}, RunPolicy(threads=4)),
}


#: Each case's records alone: the same whichever check is asked first, so the
#: two orders are held against one pair.
_ALONE: dict[str, tuple] = {}


@native
@pytest.mark.parametrize("first", ["ub", "laue"])
@pytest.mark.parametrize("case", list(IN_TURN))
def test_checks_that_cannot_share_the_copy_run_in_turn(raw, monkeypatch, case, first):
    settings, policy = IN_TURN[case]
    params = PipelineParams(**settings)
    if policy.precision is not None:  # the browser's runs are float32
        params = PipelineParams(**{**settings, "precision": policy.precision})
    if case not in _ALONE:
        with use_policy(policy):
            _ALONE[case] = copy.deepcopy((vol_mod.volume_ub_check(raw),
                                          laue.laue_compare(raw, params)))
    ub, table, most = _run_both(raw, params, policy, first, monkeypatch)
    assert most == 1  # never both at once, whichever was asked first
    assert (ub, table) == _ALONE[case]
    assert vol_mod._turns[str(raw)].busy() == (0, False)


@native
@pytest.mark.parametrize("first", ["ub", "laue"])
@pytest.mark.parametrize("threads", [2, 8])
def test_checks_that_share_the_copy_run_side_by_side(raw, monkeypatch, threads, first):
    params, policy = PipelineParams(), RunPolicy(threads=threads)
    alone_ub = vol_mod.volume_ub_check(raw)
    alone_laue = laue.laue_compare(raw, params)
    trims: list[int] = []
    trim = sampling.trim_coverage_edge

    def counting(vol, voxels=1, **kwargs):
        trims.append(voxels)
        return trim(vol, voxels, **kwargs)

    monkeypatch.setattr(sampling, "trim_coverage_edge", counting)
    ub, table, most = _run_both(raw, params, policy, first, monkeypatch)
    assert most == 2 and trims == [1]  # both at once, on one trimmed copy
    assert ub == alone_ub and table == alone_laue
    assert vol_mod._turns[str(raw)].busy() == (0, False)


@native
@pytest.mark.parametrize("first", ["ub", "laue"])
def test_a_float32_file_under_a_float64_run_is_checked_in_turn(tmp_path, monkeypatch, first):
    """A raw file stored in float32: the server's cached volume is float32,
    the comparison reads the run's float64, so it reads the file for itself
    and the two checks take turns."""
    vol = demo_volume(N)
    vol.mask[:9, :7, :] = False
    vol.data = vol.data.astype(np.float32)
    vol.sigma = vol.sigma.astype(np.float32)
    path = tmp_path / "demo32.nxs"
    nebula3d.save(vol, path)
    vol_mod.release()
    laue.clear_cache()
    params, policy = PipelineParams(), RunPolicy(threads=4)
    assert vol_mod.load_volume(path).data.dtype == np.float32 and params.precision == "float64"
    alone_ub = vol_mod.volume_ub_check(path)
    alone_laue = laue.laue_compare(path, params)
    reads: list[str] = []
    read = laue.load_input
    monkeypatch.setattr(laue, "load_input", lambda *a, **k: reads.append("file") or read(*a, **k))
    ub, table, most = _run_both(path, params, policy, first, monkeypatch)
    assert reads == ["file"] and most == 1
    assert ub == alone_ub and table == alone_laue
    vol_mod.release()
    laue.clear_cache()


@native
def test_a_comparison_that_reads_the_file_runs_in_turn(raw, monkeypatch):
    """The raw volume not in the server's memory when the comparison is asked
    first: it reads the file for itself, so the UB check waits for it."""
    params, policy = PipelineParams(), RunPolicy(threads=4)
    alone_ub = vol_mod.volume_ub_check(raw)
    alone_laue = laue.laue_compare(raw, params)
    reads: list[str] = []
    read = laue.load_input
    monkeypatch.setattr(laue, "load_input", lambda *a, **k: reads.append("file") or read(*a, **k))
    ub, table, most = _run_both(raw, params, policy, "laue", monkeypatch, cached=False)
    assert reads == ["file"] and most == 1
    assert ub == alone_ub and table == alone_laue


def test_a_turn_alone_waits_for_the_others_and_they_for_it():
    turns = vol_mod.CheckTurn()
    turns._enter(False)
    turns._enter(False)  # side by side: both in
    assert turns.busy() == (2, False)
    if sys.platform == "emscripten":
        turns._leave(False)
        turns._leave(False)
        turns._enter(True)
        assert turns.busy() == (0, True)
        turns._leave(True)
        return
    got: list[str] = []
    alone = threading.Thread(target=lambda: (turns._enter(True), got.append("alone")))
    alone.start()
    alone.join(0.2)
    assert alone.is_alive() and not got  # it waits for both
    turns._leave(False)
    alone.join(0.2)
    assert alone.is_alive()
    turns._leave(False)
    alone.join(30)
    assert got == ["alone"] and turns.busy() == (0, True)
    beside = threading.Thread(target=lambda: (turns._enter(False), got.append("beside")))
    beside.start()
    beside.join(0.2)
    assert beside.is_alive()  # and the next waits for it
    turns._leave(True)
    beside.join(30)
    assert got == ["alone", "beside"] and turns.busy() == (1, False)
    turns._leave(False)


@native
def test_two_turns_that_go_on_alone_take_it_one_after_the_other(tmp_path):
    """Two checks that began side by side and each find they need a volume of
    their own (the UB check on a symmetrised volume): no deadlock, one at a
    time."""
    path = tmp_path / "volume.nxs"
    inside: list[int] = []
    most = [0]
    lock = threading.Lock()
    both_in = threading.Barrier(2)

    def check():
        with vol_mod.checking(path, alone=False) as turn:
            both_in.wait(30)
            turn.alone()
            with lock:
                inside.append(1)
                most[0] = max(most[0], len(inside))
            threading.Event().wait(0.1)
            with lock:
                inside.pop()

    threads = [threading.Thread(target=check) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads) and most[0] == 1
    assert vol_mod._turns[str(path)].busy() == (0, False)
