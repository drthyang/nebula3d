"""The UB check and the Laue comparison read one trimmed copy of the raw volume.

Natively the server holds the raw volume in memory (``volumes.load_volume``).
The UB check trimmed a copy of it, and the Laue comparison read the file again
and trimmed that.  Both now ask for the cached volume's trimmed copy
(``volumes.trimmed_volume``): the bytes each read before, made once while both
run, kept by nothing but the checks reading it, and read only.  In lean memory
(the browser) each check reads as before.
"""

from __future__ import annotations

import dataclasses
import gc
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
    assert laue.comparison_input(raw, params) is not None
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
