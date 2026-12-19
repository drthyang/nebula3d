"""Worker processes for a routine's units (``nebula3d.worker_pool``) and the
unnamed shared memory they read (``nebula3d.shared_block``).

What is held here: the results come in the tasks' order at any worker count;
a worker imports numpy and the kernel file and nothing of the package; a pool
that cannot run, or that loses a worker, ends with no process left and says
so, for its caller to run the units itself; and the workers end when their
host is terminated or killed, with no name of shared memory ever left.
"""

from __future__ import annotations

import ast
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

from nebula3d import shared_block, worker_pool
from nebula3d.run_policy import _IN_UNIT, RunPolicy
from nebula3d.worker_pool import PoolFailed, PoolUnavailable, WorkerPool, worker_count

SRC = Path(__file__).resolve().parents[1] / "src"

pytestmark = pytest.mark.skipif(not shared_block.available(),
                                reason="worker processes need POSIX: none in Pyodide or on Windows")

KERNEL = '''
import os, sys, time, warnings
import numpy as np

def total(arrays, payload):
    lo, hi, mode = payload
    if mode == "die":
        os._exit(7)
    if mode == "raise":
        raise ValueError("the kernel says no")
    if mode == "warn":
        warnings.warn(f"odd slice {lo}", RuntimeWarning)
    if mode == "divide":
        return float(np.float64(1.0) / np.float64(0.0)), os.getpid()
    if mode == "slow":
        time.sleep(0.2)
    return float(arrays["data"][lo:hi].sum()), os.getpid()

def loaded(arrays, payload):
    return sorted(m for m in sys.modules
                  if m.split(".")[0] in ("nebula3d", "multiprocessing", "scipy", "h5py"))

def writes(arrays, payload):
    arrays["data"][0] = 1.0
'''


@pytest.fixture
def kernel(tmp_path):
    path = tmp_path / "toy_kernel.py"
    path.write_text(KERNEL)
    return path


@pytest.fixture
def data():
    values = np.arange(40_000, dtype=np.float64) * 0.25
    shared = shared_block.shared_copy(values)
    assert shared is not None
    return values, shared


def _gone(pids, within: float = 10.0) -> bool:
    """Whether every process of *pids* has ended (waited for up to *within* s)."""
    deadline = time.monotonic() + within
    while True:
        alive = []
        for pid in pids:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except ProcessLookupError:
                pass
            except PermissionError:  # another user's process took the id: ours is gone
                pass
        if not alive:
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


# -- shared memory with no name ---------------------------------------------

@pytest.mark.parametrize("dtype", [np.float64, np.float32, bool, np.int64])
def test_a_shared_copy_is_an_equal_c_ordered_array(dtype):
    a = np.asfortranarray((np.arange(60).reshape(3, 4, 5) % 7).astype(dtype))
    s = shared_block.shared_copy(a)
    assert s is not None and type(s) is np.ndarray
    assert s.dtype == a.dtype and s.shape == a.shape and s.flags.c_contiguous
    assert s.tobytes() == a.copy().tobytes() and s.flags.writeable
    assert s.__array_interface__["data"][0] % 4096 == 0  # page-aligned, as a large array's
    h = shared_block.handle(s)
    assert h is not None and h.offset == 0 and h.length == a.nbytes and h.shape == a.shape
    view = s[1:]
    hv = shared_block.handle(view)
    assert hv is not None and hv.fd == h.fd and hv.offset == a[0].nbytes
    s.flags.writeable = False  # a read-only copy is found all the same
    assert shared_block.handle(s) == h


def test_an_ordinary_array_and_an_empty_one_are_not_shared():
    assert shared_block.handle(np.zeros(8)) is None
    assert shared_block.handle(np.zeros(8)[2:]) is None
    assert shared_block.shared_copy(np.zeros((0, 3))) is None
    s = shared_block.shared_copy(np.zeros((4, 4)))
    assert s is not None and shared_block.handle(s[:, 1]) is None  # not contiguous


def test_the_descriptor_closes_with_the_last_array_on_the_memory():
    before = len(shared_block._BLOCKS)
    s = shared_block.shared_copy(np.ones(1000))
    assert s is not None
    fd = shared_block.handle(s).fd
    view = s[10:20]
    del s
    gc.collect()
    os.fstat(fd)  # a view still reads the memory: open
    assert shared_block.handle(view) is not None
    del view
    gc.collect()
    with pytest.raises(OSError):
        os.fstat(fd)
    assert len(shared_block._BLOCKS) == before


def test_the_shared_memory_object_has_no_name_once_made(monkeypatch):
    """The path taken where there is no ``memfd_create`` (macOS), which Linux
    can run too: the object is unlinked before :func:`shared_copy` returns, so
    no name is left to leak, and its descriptor still gives the memory."""
    import mmap
    from multiprocessing import shared_memory

    assert isinstance(getattr(shared_memory.SharedMemory(create=True, size=1), "_fd", None), int), \
        "SharedMemory._fd is gone in this Python: shared_block._unlinked_fd needs another way"
    names = []
    real = shared_memory.SharedMemory

    class Noting(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            names.append(self.name)

    monkeypatch.setattr(shared_memory, "SharedMemory", Noting)
    fd = shared_block._unlinked_fd(8192)
    monkeypatch.undo()
    assert fd is not None and len(names) == 1
    with pytest.raises(FileNotFoundError):
        real(name=names[0])
    with mmap.mmap(fd, 8192) as m:
        m[:4] = b"abcd"
        assert m[:4] == b"abcd"
    os.close(fd)


def test_without_the_private_descriptor_there_is_no_shared_copy(monkeypatch):
    """A Python whose ``SharedMemory`` has no ``_fd``: no shared copy (the
    caller copies ordinarily), and the object made on the way is unlinked."""
    from multiprocessing import shared_memory

    names = []
    real = shared_memory.SharedMemory

    class NoFd(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            names.append(self.name)

        def __getattribute__(self, name):
            if name == "_fd" and sys._getframe(1).f_code.co_name == "_unlinked_fd":
                raise AttributeError(name)
            return super().__getattribute__(name)

    monkeypatch.setattr(shared_memory, "SharedMemory", NoFd)
    monkeypatch.delattr(os, "memfd_create", raising=False)
    assert shared_block.shared_copy(np.ones(100)) is None
    monkeypatch.undo()
    with pytest.raises(FileNotFoundError):
        real(name=names[0])


def test_a_system_that_refuses_gives_no_shared_copy(monkeypatch):
    def refuse(size):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shared_block, "_unnamed_fd", refuse)
    assert shared_block.shared_copy(np.ones(100)) is None


@pytest.mark.parametrize("name", ["shared_block.py", "worker_pool.py", "analysis/ub_refine.py",
                                  "analysis/_ub_nodes.py"])
def test_nothing_pyodide_lacks_is_imported_when_the_module_is(name):
    """Pyodide has no processes: ``multiprocessing.shared_memory``,
    ``subprocess``, ``mmap`` and ``select`` are imported inside the functions
    that run natively, never at the top of a module the browser loads."""
    tree = ast.parse((SRC / "nebula3d" / name).read_text())
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name.split(".")[0] for n in top if isinstance(n, ast.Import) for a in n.names}
    names |= {(n.module or "").split(".")[0] for n in top if isinstance(n, ast.ImportFrom)}
    assert not names & {"multiprocessing", "subprocess", "mmap", "select", "selectors"}


@pytest.mark.parametrize("name", ["_worker_main.py", "analysis/_ub_nodes.py"])
def test_what_a_worker_runs_imports_nothing_of_the_package(name):
    tree = ast.parse((SRC / "nebula3d" / name).read_text())
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not [m for m in imported if m.split(".")[0] in ("nebula3d", "multiprocessing")]
    assert all(n.level == 0 for n in ast.walk(tree) if isinstance(n, ast.ImportFrom))


# -- the pool -----------------------------------------------------------------

@pytest.mark.parametrize("workers", [1, 2, 4, 8, 12])
def test_results_come_in_the_tasks_order_at_any_worker_count(kernel, data, workers):
    values, shared = data
    tasks = [(k, k + 500, "") for k in range(0, 40_000, 500)]
    with WorkerPool(workers, kernel, "total", {"data": shared}) as pool:
        assert pool.workers == workers and len(set(pool.pids)) == workers
        pids = pool.pids
        for _again in range(2):  # one pool, several maps
            got = pool.map(tasks)
            assert [g[0] for g in got] == [float(values[lo:hi].sum()) for lo, hi, _ in tasks]
            assert {g[1] for g in got} <= set(pids)
        assert pool.map([]) == []
    assert pool.workers == 0 and _gone(pids)


def test_a_worker_imports_numpy_and_the_kernel_and_nothing_of_the_package(kernel, data):
    with WorkerPool(2, kernel, "loaded", {"data": data[1]}) as pool:
        assert pool.map([None, None]) == [[], []]


def test_a_worker_cannot_write_the_shared_arrays(kernel, data):
    values, shared = data
    pool = WorkerPool(1, kernel, "writes", {"data": shared})
    with pytest.raises(PoolFailed, match="read-only"):
        pool.map([None])
    assert shared.tobytes() == values.tobytes()


@pytest.mark.parametrize("mode, says", [("die", "ended without an answer"),
                                        ("raise", "the kernel says no")])
def test_a_lost_worker_or_a_raising_kernel_ends_the_pool_with_nothing_left(kernel, data, mode,
                                                                           says):
    pool = WorkerPool(4, kernel, "total", {"data": data[1]})
    pids = pool.pids
    tasks = [(0, 10, ""), (0, 10, ""), (0, 10, mode), (0, 10, "")] * 6
    with pytest.raises(PoolFailed, match=says):
        pool.map(tasks)
    assert pool.workers == 0 and _gone(pids)
    with pytest.raises(PoolFailed, match="closed"):
        pool.map(tasks[:1])
    pool.close()  # closing again is nothing


def test_a_worker_killed_between_maps_is_found_at_the_next(kernel, data):
    pool = WorkerPool(3, kernel, "total", {"data": data[1]})
    pids = pool.pids
    assert len(pool.map([(0, 10, "")] * 6)) == 6
    os.kill(pids[1], signal.SIGKILL)
    with pytest.raises(PoolFailed):
        pool.map([(0, 10, "")] * 30)
    assert _gone(pids)


def test_a_worker_that_does_not_answer_is_given_up_on(kernel, data):
    pool = WorkerPool(2, kernel, "total", {"data": data[1]}, task_timeout=0.05)
    pids = pool.pids
    with pytest.raises(PoolFailed, match="answered in"):
        pool.map([(0, 10, "slow")] * 4)
    assert _gone(pids)


def test_a_workers_warnings_are_given_again_in_the_tasks_order(kernel, data):
    with WorkerPool(3, kernel, "total", {"data": data[1]}) as pool:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            pool.map([(7, 9, "warn"), (0, 10, ""), (3, 9, "warn"), (5, 9, "warn")])
        assert [(w.category, str(w.message)) for w in caught] == [
            (RuntimeWarning, "odd slice 7"), (RuntimeWarning, "odd slice 3"),
            (RuntimeWarning, "odd slice 5")]
        assert all(Path(w.filename) == kernel for w in caught)
        with warnings.catch_warnings():  # this process's filters decide, as in the serial loop
            warnings.simplefilter("error")
            with pytest.raises(RuntimeWarning, match="odd slice 7"):
                pool.map([(7, 9, "warn")])


def test_the_hosts_numpy_error_state_is_the_workers(kernel, data):
    with WorkerPool(1, kernel, "total", {"data": data[1]}) as pool:
        with np.errstate(divide="ignore"), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            assert pool.map([(0, 1, "divide")])[0][0] == np.inf
        assert caught == []
        with np.errstate(divide="warn"), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            pool.map([(0, 1, "divide")])
        assert [w.category for w in caught] == [RuntimeWarning]
        with np.errstate(divide="raise"), pytest.raises(PoolFailed, match="FloatingPointError"):
            pool.map([(0, 1, "divide")])  # the caller's own run raises it, as the serial loop


def test_an_error_state_that_calls_back_is_not_handed_over(kernel, data):
    pool = WorkerPool(1, kernel, "total", {"data": data[1]})
    pids = pool.pids
    old = np.seterrcall(lambda *a: None)
    try:
        with np.errstate(divide="call"), pytest.raises(PoolFailed, match="error state"):
            pool.map([(0, 1, "")])
    finally:
        np.seterrcall(old)
    assert _gone(pids)


def test_no_pool_where_it_cannot_run_and_no_process_left(kernel, data, tmp_path, monkeypatch):
    values, shared = data
    with pytest.raises(PoolUnavailable, match="not in shared memory: data"):
        WorkerPool(2, kernel, "total", {"data": values})
    with pytest.raises(PoolUnavailable, match="no workers"):
        WorkerPool(0, kernel, "total", {"data": shared})

    started = []
    real = subprocess.Popen

    class Noting(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self.pid)

    monkeypatch.setattr(subprocess, "Popen", Noting)
    with pytest.raises(PoolUnavailable, match="No such file"):
        WorkerPool(3, tmp_path / "missing.py", "total", {"data": shared})
    with pytest.raises(PoolUnavailable, match="nothing_there"):
        WorkerPool(3, kernel, "nothing_there", {"data": shared})
    assert len(started) == 6 and _gone(started)

    started.clear()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(PoolUnavailable, match="frozen"):
        WorkerPool(2, kernel, "total", {"data": shared})
    monkeypatch.undo()
    monkeypatch.setattr(subprocess, "Popen", Noting)
    monkeypatch.setattr(sys, "executable", "")
    with pytest.raises(PoolUnavailable, match="frozen or embedded"):
        WorkerPool(2, kernel, "total", {"data": shared})
    assert started == []


def test_a_worker_that_finds_another_numpy_starts_no_pool(kernel, data, monkeypatch):
    monkeypatch.setattr(np, "__version__", "0.0.1")
    with pytest.raises(PoolUnavailable, match="another numpy"):
        WorkerPool(2, kernel, "total", {"data": data[1]})


def test_a_pool_nobody_closed_is_ended_when_it_is_collected(kernel, data):
    pool = WorkerPool(3, kernel, "total", {"data": data[1]})
    pids = pool.pids
    del pool
    gc.collect()
    assert _gone(pids)


def test_the_policy_decides_the_count(monkeypatch):
    monkeypatch.setattr("nebula3d.run_policy._cores", lambda: 16)
    assert worker_count(100, RunPolicy()) == 8          # the default thread budget
    assert worker_count(100, RunPolicy(threads=12)) == 12
    assert worker_count(3, RunPolicy(threads=12)) == 3  # no more than the units
    assert worker_count(100, RunPolicy(threads=12), cap=4) == 4  # ... or the routine's cap
    assert worker_count(100, RunPolicy(threads=3), cap=4) == 3
    assert worker_count(100, RunPolicy(threads=1), cap=4) == 0
    assert worker_count(100, RunPolicy(threads=1)) == 0  # the serial run
    assert worker_count(1, RunPolicy()) == 0
    assert worker_count(100, RunPolicy(lean_memory=True)) == 0
    assert worker_count(100, RunPolicy(processes=False)) == 0
    assert worker_count(100, RunPolicy.browser()) == 0
    token = _IN_UNIT.set(True)  # inside a unit on a pool's thread: no pool of its own
    try:
        assert worker_count(100, RunPolicy()) == 0
    finally:
        _IN_UNIT.reset(token)
    monkeypatch.setattr("nebula3d.run_policy._cores", lambda: 2)
    assert worker_count(100, RunPolicy(threads=12)) == 2
    monkeypatch.setattr(shared_block, "available", lambda: False)
    assert worker_count(100, RunPolicy()) == 0


# -- the host is terminated or killed ---------------------------------------

HOST = '''
import sys
import numpy as np
from nebula3d import shared_block
from nebula3d.worker_pool import WorkerPool

shared = shared_block.shared_copy(np.ones(200_000))
pool = WorkerPool(3, sys.argv[1], "total", {"data": shared})
print(" ".join(str(p) for p in pool.pids), flush=True)
pool.map([(0, 10, "slow")] * 600)   # two minutes of work: the host is ended during it
'''


@pytest.mark.parametrize("how", [signal.SIGTERM, signal.SIGKILL])
def test_workers_end_when_their_host_is_terminated_or_killed(kernel, tmp_path, how):
    """The server cancels a job with SIGTERM, and the system kills with
    SIGKILL: neither runs any of the host's clean-up.  The workers end all the
    same (their input ends with the host), and the shared memory had no name."""
    script = tmp_path / "host.py"
    script.write_text(textwrap.dedent(HOST))
    env = dict(os.environ, PYTHONPATH=str(SRC))
    host = subprocess.Popen([sys.executable, str(script), str(kernel)], env=env,
                            stdout=subprocess.PIPE, text=True)
    try:
        pids = [int(p) for p in host.stdout.readline().split()]
        assert len(pids) == 3 and not _gone(pids, within=0.3)  # at work
        host.send_signal(how)
        assert host.wait(10) == -how
        assert _gone(pids)
    finally:
        host.kill()
        host.stdout.close()


def test_an_interrupt_at_the_terminal_leaves_the_host_to_decide(kernel, data):
    """Ctrl-C reaches the whole process group: a worker ignores it, so the
    host's own handling ends the pool and no worker dies with a traceback."""
    with WorkerPool(2, kernel, "total", {"data": data[1]}) as pool:
        for pid in pool.pids:
            os.kill(pid, signal.SIGINT)
        time.sleep(0.2)
        assert len(pool.map([(0, 10, "")] * 4)) == 4


def test_the_worker_program_is_where_the_pool_expects_it():
    assert worker_pool.WORKER_MAIN.is_file()
