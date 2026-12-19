"""The UB refinement's nodes on worker processes.

Each node's peak is measured from the volume alone, so the nodes of a pass can
be measured in other processes and gathered in the nodes' order.  Held here:
the refinement is the serial loop's, bit for bit, at 1, 2, 4, 8 and 12 worker
processes and at any run length; a small volume, the browser's policy, lean
memory and one thread start no process; the server's trimmed copy is the
block the workers read (no further copy) and both checks' records are
unchanged on it; and a lost worker, a pool that cannot start, and a host
terminated in the middle leave no process behind.
"""

from __future__ import annotations

import dataclasses
import gc
import os
import signal
import subprocess
import sys
import textwrap
import time
import warnings
from pathlib import Path

import numpy as np
import pytest

import nebula3d
from nebula3d import shared_block, worker_pool
from nebula3d.analysis import ub_refine
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PipelineParams
from nebula3d.run_policy import _IN_UNIT, RunPolicy, use_policy
from nebula3d.server import laue
from nebula3d.server import volumes as vol_mod
from tests.test_ub_refine import UB, _crystal, _rot
from tests.test_worker_pool import _gone

SRC = Path(__file__).resolve().parents[1] / "src"

pytestmark = pytest.mark.skipif(not shared_block.available(),
                                reason="worker processes need POSIX: none in Pyodide or on Windows")


@pytest.fixture(scope="module")
def crystal():
    """A crystal turned by half a degree from the UB its volume is indexed
    with (peaks beside their nodes, so every pass moves the search), a corner
    of its box unmeasured."""
    vol = _crystal(_rot([1.0, 2.0, 3.0], 0.5) @ UB)
    vol.mask[:9, :7, :] = False
    vol.data[~vol.mask] = np.nan
    return vol


@pytest.fixture(scope="module")
def serial(crystal):
    with use_policy(RunPolicy(threads=1)):
        return ub_refine.refine_ub(crystal, fit="both")


def _shared(vol):
    out = dataclasses.replace(vol, data=shared_block.shared_copy(vol.data),
                              mask=shared_block.shared_copy(vol.mask))
    assert out.data is not None and out.mask is not None
    return out


def _bits(x) -> object:
    """*x* with every array and float in it as its bytes: equal only bit for bit."""
    if dataclasses.is_dataclass(x):
        return {f.name: _bits(getattr(x, f.name)) for f in dataclasses.fields(x)}
    if isinstance(x, np.ndarray):
        return (x.dtype.str, x.shape, x.tobytes())
    if isinstance(x, (float, np.floating)):
        return np.float64(x).tobytes()
    if isinstance(x, (tuple, list)):
        return [_bits(v) for v in x]
    return x


@pytest.fixture
def pools(monkeypatch):
    """Every pool started and every map asked of one, and no size gate: a
    small volume takes the workers, on as many as the policy's threads
    whatever this machine's cores."""
    seen = {"pids": [], "maps": 0}
    real_init, real_map = worker_pool.WorkerPool.__init__, worker_pool.WorkerPool.map

    def init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        seen["pids"].append(self.pids)

    def mapped(self, payloads):
        seen["maps"] += 1
        return real_map(self, payloads)

    monkeypatch.setattr(worker_pool.WorkerPool, "__init__", init)
    monkeypatch.setattr(worker_pool.WorkerPool, "map", mapped)
    monkeypatch.setattr(ub_refine, "WORKERS_MIN_WORK", 0)
    monkeypatch.setattr("nebula3d.run_policy._cores", lambda: 16)
    return seen


# -- the same bits ------------------------------------------------------------

def test_the_serial_refinement_finds_and_fits_peaks(serial):
    assert [p.n_found for p in serial.passes][-1] > 40 and serial.fit.n_used > 30
    assert 0.4 < serial.fit.angle_deg < 0.6  # the turn it was given


@pytest.mark.parametrize("workers", [1, 2, 4, 8, 12])
def test_the_refinement_is_the_serial_loops_at_any_worker_count(crystal, serial, pools,
                                                                monkeypatch, workers):
    # An explicit count, past the refinement's own cap: the bits do not depend on it.
    monkeypatch.setattr(worker_pool, "worker_count",
                        lambda units, policy=None, cap=None: workers)
    got = ub_refine.refine_ub(_shared(crystal), fit="both")
    assert _bits(got) == _bits(serial)
    assert [len(p) for p in pools["pids"]] == [workers]  # one pool ...
    assert pools["maps"] == 3                            # ... for the three passes
    assert _gone(pools["pids"][0])


@pytest.mark.parametrize(("threads", "workers"),
                         [(2, 2), (3, 3), (4, 4), (8, 4), (9, 3), (10, 3), (12, 3), (16, 3)])
def test_the_policys_threads_are_the_worker_count_up_to_the_cap(crystal, serial, pools,
                                                                threads, workers):
    """As many workers as the thread setting, at most ``NODE_WORKERS_MAX``
    (4), and at most ``NODE_WORKERS_MAX_ABOVE_8_THREADS`` (3) where the
    setting is above 8: the preflight's memory, not the cores, bounds them."""
    assert ub_refine.NODE_WORKERS_MAX == 4
    assert ub_refine.NODE_WORKERS_MAX_ABOVE_8_THREADS == 3
    assert ub_refine.node_work(crystal)[0] > 4 * ub_refine.NODE_RUN  # the runs do not bound it
    with use_policy(RunPolicy(threads=threads)):
        got = ub_refine.refine_ub(_shared(crystal), fit="both")
    assert _bits(got) == _bits(serial)
    assert [len(p) for p in pools["pids"]] == [workers]


def test_few_nodes_start_no_more_workers_than_runs(crystal, serial, pools, monkeypatch):
    nodes = ub_refine.node_work(crystal)[0]
    monkeypatch.setattr(ub_refine, "NODE_RUN", -(-nodes // 3))  # three runs in the widest pass
    with use_policy(RunPolicy(threads=8)):
        assert _bits(ub_refine.refine_ub(_shared(crystal), fit="both")) == _bits(serial)
    assert [len(p) for p in pools["pids"]] == [3]


@pytest.mark.parametrize("run", [1, 7, 50])
def test_the_run_length_changes_nothing(crystal, serial, pools, monkeypatch, run):
    monkeypatch.setattr(ub_refine, "NODE_RUN", run)
    with use_policy(RunPolicy(threads=4)):
        assert _bits(ub_refine.refine_ub(_shared(crystal), fit="both")) == _bits(serial)
    assert pools["maps"] == 3


def test_a_float32_volume_is_read_as_the_serial_loop_reads_it(crystal, pools):
    vol = dataclasses.replace(crystal, data=crystal.data.astype(np.float32))
    with use_policy(RunPolicy(threads=1)):
        want = ub_refine.refine_ub(vol, fit="both")
    with use_policy(RunPolicy(threads=4)):
        got = ub_refine.refine_ub(_shared(vol), fit="both")
    assert _bits(got) == _bits(want) and pools["maps"] == 3


# -- when no process starts -----------------------------------------------------

def test_a_small_volume_stays_serial(crystal, serial, monkeypatch):
    """The size gate, as shipped: the demo crystal reads far fewer voxels than
    the gate asks, so no process starts and no copy is shared."""
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a) or 1 / 0)
    nodes, work = ub_refine.node_work(crystal)
    assert nodes > 100 and 0 < work < ub_refine.WORKERS_MIN_WORK
    assert not ub_refine.wants_shared(crystal)
    with use_policy(RunPolicy(threads=8)):
        assert _bits(ub_refine.refine_ub(_shared(crystal), fit="both")) == _bits(serial)
    assert started == []
    demo = demo_volume(161)
    assert ub_refine.node_work(demo)[1] < ub_refine.WORKERS_MIN_WORK // 10
    copy = vol_mod.working_copy(demo)
    assert shared_block.handle(copy.data) is None and shared_block.handle(copy.mask) is None


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy(lean_memory=True),
                                    RunPolicy(processes=False), RunPolicy.browser()],
                         ids=["one thread", "lean memory", "no processes", "browser"])
def test_the_policy_can_forbid_the_workers(crystal, serial, pools, policy):
    with use_policy(policy):
        assert not ub_refine.wants_shared(crystal)
        got = ub_refine.refine_ub(_shared(crystal), fit="both")
        copy = vol_mod.working_copy(crystal)
    assert _bits(got) == _bits(serial) and pools["pids"] == []
    assert shared_block.handle(copy.data) is None


def test_no_workers_inside_a_unit_on_a_pools_thread(crystal, serial, pools):
    token = _IN_UNIT.set(True)
    try:
        got = ub_refine.refine_ub(_shared(crystal), fit="both")
    finally:
        _IN_UNIT.reset(token)
    assert _bits(got) == _bits(serial) and pools["pids"] == []


def test_a_volume_not_in_shared_memory_is_measured_serially(crystal, serial, pools):
    with use_policy(RunPolicy(threads=8)):
        assert _bits(ub_refine.refine_ub(crystal, fit="both")) == _bits(serial)
        only_data = dataclasses.replace(crystal, data=shared_block.shared_copy(crystal.data))
        assert _bits(ub_refine.refine_ub(only_data, fit="both")) == _bits(serial)
    assert pools["pids"] == []


# -- when the workers fail ------------------------------------------------------

def test_a_worker_lost_between_passes_ends_in_the_serial_loop(crystal, serial, pools,
                                                              monkeypatch):
    fit = ub_refine.fit_ub
    fits = []

    def killing(*args, **kwargs):
        fits.append(1)
        if len(fits) == 1:  # after the first pass's nodes, before the second's
            os.kill(pools["pids"][0][1], signal.SIGKILL)
        return fit(*args, **kwargs)

    monkeypatch.setattr(ub_refine, "fit_ub", killing)
    with use_policy(RunPolicy(threads=4)), pytest.warns(RuntimeWarning,
                                                        match="measured serially instead"):
        got = ub_refine.refine_ub(_shared(crystal), fit="both")
    assert _bits(got) == _bits(serial)
    assert pools["maps"] == 2 and _gone(pools["pids"][0])  # the third pass asked nothing


def test_a_pool_that_cannot_start_ends_in_the_serial_loop(crystal, serial, pools, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with use_policy(RunPolicy(threads=4)), pytest.warns(RuntimeWarning,
                                                        match="no worker processes"):
        got = ub_refine.refine_ub(_shared(crystal), fit="both")
    assert _bits(got) == _bits(serial) and pools["pids"] == []


def test_the_workers_end_when_the_refinement_raises(crystal, pools, monkeypatch):
    def failing(*args, **kwargs):
        raise ValueError("no fit today")

    monkeypatch.setattr(ub_refine, "fit_ub", failing)
    with use_policy(RunPolicy(threads=4)), pytest.raises(ValueError, match="no fit today"):
        ub_refine.refine_ub(_shared(crystal), fit="both")
    assert len(pools["pids"]) == 1 and _gone(pools["pids"][0])


HOST = '''
import dataclasses, sys
import numpy as np
from nebula3d import shared_block
from nebula3d.analysis import ub_refine
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.run_policy import RunPolicy, use_policy

ub_refine.WORKERS_MIN_WORK = 0
vol = demo_volume(81)  # simulated; its peaks sit on their nodes
vol = dataclasses.replace(vol, data=shared_block.shared_copy(vol.data),
                          mask=shared_block.shared_copy(vol.mask))
with use_policy(RunPolicy(threads=3)), ub_refine.node_workers(vol) as workers:
    print(" ".join(str(p) for p in workers._pool.pids), flush=True)
    while True:   # a check that never ends: the host is terminated in the middle
        ub_refine.measure_centres(vol, workers=workers)
'''


def test_a_check_terminated_in_the_middle_leaves_no_worker(tmp_path):
    """The server cancels a job's process with SIGTERM, which runs none of its
    clean-up: the workers end with it, and their shared memory has no name."""
    script = tmp_path / "host.py"
    script.write_text(textwrap.dedent(HOST))
    host = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True,
                            env=dict(os.environ, PYTHONPATH=str(SRC)))
    try:
        pids = [int(p) for p in host.stdout.readline().split()]
        assert len(pids) == 3 and not _gone(pids, within=0.3)
        host.send_signal(signal.SIGTERM)
        assert host.wait(10) == -signal.SIGTERM
        assert _gone(pids)
    finally:
        host.kill()
        host.stdout.close()


# -- the server's checks --------------------------------------------------------

@pytest.fixture
def raw(tmp_path, crystal):
    vol = dataclasses.replace(crystal, data=crystal.data.copy(), sigma=crystal.sigma.copy(),
                              mask=crystal.mask.copy())
    vol.mask[:, 60:, 66:] = False
    vol.data[~vol.mask] = np.nan
    vol.sigma[~vol.mask] = np.nan
    path = tmp_path / "crystal.nxs"
    nebula3d.save(vol, path)
    vol_mod.release()
    laue.clear_cache()
    yield path
    vol_mod.release()
    laue.clear_cache()


def test_the_servers_check_measures_on_workers_that_read_its_trimmed_copy(raw, pools,
                                                                           monkeypatch):
    with use_policy(RunPolicy(threads=1)):
        want = vol_mod.volume_ub_check(raw)
    vol_mod.release()
    assert pools["pids"] == []

    refined = []
    refine = ub_refine.refine_ub

    def noting(vol, **kwargs):
        refined.append((shared_block.handle(vol.data), shared_block.handle(vol.mask),
                        shared_block.handle(vol.sigma), vol.data.flags.writeable))
        return refine(vol, **kwargs)

    monkeypatch.setattr(ub_refine, "refine_ub", noting)
    blocks = len(shared_block._BLOCKS)
    with use_policy(RunPolicy(threads=4)):
        got = vol_mod.volume_ub_check(raw)
    assert got == want
    data, mask, sigma, writeable = refined[0]
    # The trimmed copy is the block the workers map: data and mask, read only; σ is not read.
    assert data is not None and mask is not None and sigma is None and not writeable
    assert [len(p) for p in pools["pids"]] == [4] and pools["maps"] == 3
    assert _gone(pools["pids"][0])
    # Nothing keeps the copy once the check has ended: its memory goes with it.
    gc.collect()
    assert len(shared_block._BLOCKS) == blocks


def test_both_records_are_unchanged_on_a_shared_trimmed_copy(raw, pools):
    """The Laue comparison reads the same trimmed copy: in shared memory or
    not, its record is the same, and so is the UB check's beside it."""
    params = PipelineParams()
    with use_policy(RunPolicy(threads=1)):
        want_ub, want_laue = vol_mod.volume_ub_check(raw), laue.laue_compare(raw, params)
    vol_mod.release()
    laue.clear_cache()
    with use_policy(RunPolicy(threads=4)):
        cached = vol_mod.load_volume(raw)
        held = vol_mod.trimmed_volume(raw, cached, raw.stat().st_mtime, 1)[0]
        assert shared_block.handle(held.data) is not None
        assert laue.comparison_input(raw, params) is held
        assert laue.laue_compare(raw, params) == want_laue
        assert vol_mod.volume_ub_check(raw) == want_ub
    assert pools["maps"] == 3


def test_a_working_copy_is_equal_shared_or_not(crystal, pools):
    with use_policy(RunPolicy(threads=1)):
        plain = vol_mod.working_copy(crystal)
    with use_policy(RunPolicy(threads=4)):
        shared = vol_mod.working_copy(crystal)
    assert shared_block.handle(plain.data) is None
    assert shared_block.handle(shared.data) is not None
    assert shared_block.handle(shared.mask) is not None
    assert shared_block.handle(shared.sigma) is None
    for name in ("data", "sigma", "mask"):
        a, b = getattr(plain, name), getattr(shared, name)
        assert a is not getattr(crystal, name) and b is not getattr(crystal, name)
        assert a.dtype == b.dtype and a.flags.c_contiguous and b.flags.c_contiguous
        assert a.tobytes() == b.tobytes() == getattr(crystal, name).tobytes()
        assert b.flags.writeable


def test_a_refused_shared_copy_is_an_ordinary_one(crystal, pools, monkeypatch):
    monkeypatch.setattr(shared_block, "shared_copy", lambda a: None)
    with use_policy(RunPolicy(threads=4)), warnings.catch_warnings():
        warnings.simplefilter("error")
        copy = vol_mod.working_copy(crystal)
        assert copy.data.tobytes() == crystal.data.tobytes()
        ub_refine.refine_ub(copy, fit="both")
    assert pools["pids"] == []


@pytest.mark.parametrize("ub", [np.zeros((3, 3)), np.full((3, 3), np.nan), np.eye(3) * 1e-300])
def test_a_volume_without_a_usable_ub_gets_an_ordinary_copy_and_no_error(crystal, pools, ub):
    """The copy is also made for the Laue comparison, which asks nothing of
    the node count: counting must never fail it."""
    vol = dataclasses.replace(crystal, ub_matrix=ub)
    with use_policy(RunPolicy(threads=4)), np.errstate(all="ignore"):
        assert ub_refine.wants_shared(vol) in (False, True)  # an answer, not an error
        copy = vol_mod.working_copy(vol)
    assert copy.data.tobytes() == crystal.data.tobytes()



@pytest.mark.parametrize(("shape", "h_range"),
                         [((0, 4, 4), (-2.0, 2.0)), ((4, 4, 4), (-1e15, 1e15))],
                         ids=["an empty axis", "an axis of 1e15 r.l.u."])
def test_a_volume_whose_nodes_cannot_be_listed_gets_its_copy_and_no_error(shape, h_range):
    """``wants_shared`` never raises, whatever the volume, and lists no
    node: the trimmed copy is also the Laue comparison's."""
    vol = HKLVolume.from_arrays(np.zeros(shape), h_range, (-2.0, 2.0), (-2.0, 2.0), ub_matrix=UB)
    with use_policy(RunPolicy(threads=4)), np.errstate(all="ignore"):
        wants = ub_refine.wants_shared(vol)
        copy = vol_mod.working_copy(vol)
    assert wants is (0 not in shape)  # no node on an empty axis; 2e15 of them: past the gate
    assert copy.data.shape == shape and copy.data.tobytes() == vol.data.tobytes()


@pytest.mark.parametrize(("points", "wants"), [(4, False), (3001, True)],
                         ids=["coarse", "fine"])
def test_a_wide_volume_is_answered_without_listing_its_nodes(crystal, points, wants):
    """Axes out to ±150 r.l.u. hold 27 million candidate nodes: the answer
    comes from the axes' ends, at once."""
    axis = np.linspace(-150.0, 150.0, points)
    # The data is not read.
    vol = dataclasses.replace(crystal, h_axis=axis, k_axis=axis, l_axis=axis)
    with use_policy(RunPolicy(threads=4)):
        t = time.perf_counter()
        assert ub_refine.wants_shared(vol) is wants
        assert time.perf_counter() - t < 0.25


@pytest.mark.parametrize("make", [lambda c: c, lambda c: demo_volume(81)], ids=["crystal", "demo"])
def test_the_copy_is_shared_exactly_where_the_size_gate_is_passed(crystal, monkeypatch, make):
    vol = make(crystal)
    work = ub_refine.node_work(vol)[1]
    assert work > 0
    with use_policy(RunPolicy(threads=4)):
        monkeypatch.setattr(ub_refine, "WORKERS_MIN_WORK", work)
        assert ub_refine.wants_shared(vol) is True
        monkeypatch.setattr(ub_refine, "WORKERS_MIN_WORK", work + 1)
        assert ub_refine.wants_shared(vol) is False


LEAN = '''
import sys
import numpy as np
import nebula3d
from nebula3d.demo import demo_volume
from nebula3d.server import volumes

path = sys.argv[1]
nebula3d.save(demo_volume(41), path)
from pathlib import Path
record = volumes.volume_ub_check(Path(path))
assert record["n_used"] > 3, record["n_used"]
print(",".join(sorted(m for m in sys.modules if m in (
    "nebula3d.shared_block", "nebula3d.worker_pool", "nebula3d._worker_main",
    "multiprocessing.shared_memory", "nebula3d.analysis._ub_nodes"))))
'''


@pytest.mark.parametrize("low_memory", ["1", "0"], ids=["lean memory", "a small volume"])
def test_the_serial_paths_import_nothing_of_the_pool(tmp_path, low_memory):
    """In lean memory (the browser's path), and natively on a volume below
    the size gate, a UB check imports the node's own code and no module of
    the worker pool or the shared memory: what the serial path loads is what
    it loaded before, with the loop's body in its own file."""
    script = tmp_path / "lean.py"
    script.write_text(textwrap.dedent(LEAN))
    env = {k: v for k, v in os.environ.items() if k != "NEBULA3D_THREADS"}
    env.update(PYTHONPATH=str(SRC), NEBULA3D_LOW_MEMORY=low_memory)
    done = subprocess.run([sys.executable, str(script), str(tmp_path / "demo.nxs")], env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "nebula3d.analysis._ub_nodes"
