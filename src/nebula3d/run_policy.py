# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""How a run trades memory, sampling, precision, file size and cores.

One :class:`RunPolicy` is handed to a run, and its stages and helpers read
the one in effect (:func:`current_policy`) instead of the environment.  Two
adapters make one:

- :meth:`RunPolicy.from_environment`, the native one (the command line, the
  server, scripts).  It is the one place that reads the environment for
  these choices: ``NEBULA3D_LOW_MEMORY``, ``NEBULA3D_THREADS`` (with its
  old names ``NEBULA3D_RING_THREADS`` and ``NEBULA3D_RING_WORKERS``) and the
  platform.
- :meth:`RunPolicy.browser`, the browser build's, which
  :mod:`nebula3d.webbridge` hands to every call it serves.

:func:`nebula3d.pipeline.run_pipeline` takes one (``policy=``) and holds it
for the whole run; :func:`use_policy` hands one to any other call, for that
call only, so a test runs the browser's policy natively by passing it, with
no process-wide switch.  With none handed, the environment's is in effect,
read when asked.

Lean memory and the thinner sample are two things: lean memory gives the same
values with less memory; the thinner sample is the one choice that reads other
voxels, so a decision can come out otherwise (``docs/web.md``, "Native and
browser parity").  The native adapter turns both on with
``NEBULA3D_LOW_MEMORY=1``, as the browser's policy has both.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import os
import sys
import warnings
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal, ParamSpec, TypeVar

_P = ParamSpec("_P")
_R = TypeVar("_R")
_T = TypeVar("_T")

#: The low-memory mode, natively: lean memory and the thinner sample.
LOW_MEMORY_ENV = "NEBULA3D_LOW_MEMORY"
#: The most threads a routine it covers runs at once, and a cap on the ring
#: stage's worker processes (:data:`COVERED`).
THREADS_ENV = "NEBULA3D_THREADS"
#: The thread setting's old names, read when it is unset (the smaller one when both are),
#: each with its old meaning (:func:`_thread_setting`).
THREADS_ALIASES = ("NEBULA3D_RING_THREADS", "NEBULA3D_RING_WORKERS")
#: The thread budget when no setting names one: ``min(8, cores)``.
DEFAULT_MAX_THREADS = 8
#: The routines the thread setting covers.  Not covered: the 3D FFTs
#: (``scipy.fft``, ``workers=-1``) and BLAS, which use every core.
COVERED = (
    "the ring test's slab threads (ring_isotropy._slab_workers) and its sort's",
    "the ring survey's profile threads (ring_survey._profile_workers)",
    "the ring stage's worker processes (pipeline._resolve_ring_workers)",
    "the ring stage's planes, both passes (pooled_rings._plane_workers)",
    "the symmetry sharing's blocks of H planes, orbit_any and orbit_mean's row path "
    "(symmetry._block_threads)",
    "the backfill's Laplace batches (bragg_fill._batch_threads)",
    "the symmetry average's slabs of H planes (symmetry._slab_threads)",
    "the Laue comparison's slabs, the class sums and the |Q|-shell passes, within their "
    "memory budget (laue_compare._slab_threads)",
    "the UB check's worker processes, on a volume past its size gate, at most "
    "ub_refine.node_workers_max (ub_refine.node_workers)",
    "the Bragg punch's node test and the record's peak cores, their units of boxes "
    "(bragg_batch._in_order)",
)


def _cores() -> int:
    return os.cpu_count() or 1


def _working_compression_here() -> Literal["lzf"] | None:
    """LZF + shuffle where a run's working files live in memory (Pyodide's
    in-memory filesystem, inside the tab's memory limit): written several
    times faster than gzip for a little more memory, and read only by the
    package's own h5py, since they never leave the tab; none on a disk, where
    the run is the one waiting for the write
    (:func:`nebula3d.io.mantid_nxs.working_compression`)."""
    return "lzf" if sys.platform == "emscripten" else None


#: The old names' values already warned about: each is said once a process.
_WARNED: set[tuple[str, str]] = set()


def _count(text: str) -> int | None:
    """*text* as a whole number in decimal digits, or None."""
    return int(text) if text.isdecimal() else None


def _thread_setting() -> int | None:
    """``NEBULA3D_THREADS``, else its old names, else None (unset).

    The new name is strict: a value that is not a whole number of at least 1
    is refused.  The old names keep main's meanings: ``NEBULA3D_RING_THREADS``
    counts when it is a whole number of at least 1 and is otherwise ignored;
    ``NEBULA3D_RING_WORKERS`` is any integer, 0 or below meaning the serial
    run, as 1.  An old name's value that is no count is ignored, with a
    warning (once a process for each value) that says what is used instead.
    When both old names count, the smaller is used.
    """
    text = os.environ.get(THREADS_ENV, "").strip()
    if text:
        n = _count(text)
        if n is None or n < 1:
            raise ValueError(f"{THREADS_ENV} must be a whole number of threads, at least 1, "
                             f"not {text!r}")
        return n
    found: list[int] = []
    ignored: list[tuple[str, str]] = []
    ring_threads = os.environ.get("NEBULA3D_RING_THREADS", "").strip()
    if ring_threads:
        n = _count(ring_threads)
        if n is not None and n > 0:
            found.append(n)
        else:
            ignored.append(("NEBULA3D_RING_THREADS", ring_threads))
    ring_workers = os.environ.get("NEBULA3D_RING_WORKERS", "").strip()
    if ring_workers:
        try:  # what main's int() took; 0 or below is the serial run, as 1
            found.append(max(1, int(ring_workers)))
        except ValueError:
            ignored.append(("NEBULA3D_RING_WORKERS", ring_workers))
    threads = min(found) if found else None
    for name, value in ignored:
        if (name, value) in _WARNED:
            continue
        _WARNED.add((name, value))
        using = (f"{threads} thread{'s' if threads != 1 else ''}" if threads is not None
                 else f"each routine's own count, at most {min(DEFAULT_MAX_THREADS, _cores())} "
                      f"threads")
        warnings.warn(f"{name}={value!r} is not a thread count: ignored; using {using}",
                      RuntimeWarning, stacklevel=2)
    return threads


@dataclass(frozen=True)
class RunPolicy:
    """How a run trades memory, sampling, precision, file size and cores."""

    #: Same values, less memory: a stage drops a volume-sized cache it can
    #: recompute, writes its output over its (disposable) input, sorts with
    #: the routine whose scratch is smaller, reads in smaller slabs; no memory
    #: is traded for speed, so a routine runs on one thread.
    lean_memory: bool = False
    #: The ring test's sample: at most an eighth of the volume's voxels, read
    #: in slabs of one plane.  Other voxels than the full sample: a ring near
    #: the test's thresholds can be judged otherwise.
    thin_sample: bool = False
    #: The storage precision a run's settings get when they pin none
    #: (``PipelineParams.precision``); None: the settings' own.
    precision: Literal["float64", "float32"] | None = None
    #: Whether a run draws its figures (the check's PNG).
    figures: bool = True
    #: The compression of a run's working files (its stage outputs and ΔPDF;
    #: :data:`nebula3d.io.mantid_nxs.Compression`).  A file handed to the user
    #: is not one: it keeps the writers' default, gzip.
    compression: Literal["gzip", "lzf"] | None = None
    #: The most threads a covered routine runs at once, and a cap on the
    #: ring stage's worker processes (``NEBULA3D_THREADS``, :data:`COVERED`;
    #: not the FFTs or BLAS); None: each routine's own count, at most
    #: :data:`DEFAULT_MAX_THREADS` threads.
    threads: int | None = None
    #: Whether a routine may start worker processes.
    processes: bool = True

    def __post_init__(self) -> None:
        if self.threads is not None and int(self.threads) < 1:
            raise ValueError(f"threads must be at least 1, not {self.threads!r}")

    @classmethod
    def from_environment(cls) -> RunPolicy:
        """The native adapter: the environment's policy, read now.

        ``NEBULA3D_LOW_MEMORY=1`` turns on lean memory and the thinner sample
        (the browser's path); ``NEBULA3D_THREADS`` sets the threads of the
        routines it covers and caps the ring stage's worker processes
        (:data:`COVERED`; unset: each routine's own count), and its old
        names stand for it in every one of them; the platform decides
        the working files' compression and whether processes exist (Pyodide
        has none)."""
        low = os.environ.get(LOW_MEMORY_ENV) == "1"
        return cls(lean_memory=low, thin_sample=low,
                   compression=_working_compression_here(),
                   threads=_thread_setting(),
                   processes=sys.platform != "emscripten")

    @classmethod
    def browser(cls) -> RunPolicy:
        """The browser adapter: the browser build's policy.

        Its 4 GB WebAssembly heap, not the CPU, bounds the volume, and Pyodide
        has no threads or processes: lean memory, the thinner sample, float32
        storage, no figure (no matplotlib), one thread, no processes, and the
        working files stored with LZF + shuffle where they live in memory."""
        return cls(lean_memory=True, thin_sample=True, precision="float32", figures=False,
                   compression=_working_compression_here(), threads=1, processes=False)

    @property
    def thread_budget(self) -> int:
        """The most threads a routine runs on: :attr:`threads`, or
        ``min(8, cores)`` when no setting names a number."""
        if self.threads is not None:
            return int(self.threads)
        return min(DEFAULT_MAX_THREADS, _cores())

    def threads_for(self, units: int, *, cap: int | None = None) -> int:
        """Threads for a routine of *units* independent units: one in lean
        memory (a thread holds its unit's temporaries), for fewer than two
        units, or inside a unit of :func:`units_in_order` running on a pool's
        thread (a threaded routine a unit calls runs serially, so the threads
        do not multiply); else the fewest of the budget
        (:attr:`thread_budget`), the cores, the units and the routine's own
        *cap*."""
        if self.lean_memory or units < 2 or _IN_UNIT.get():
            return 1
        n = min(self.thread_budget, _cores(), int(units))
        if cap is not None:
            n = min(n, int(cap))
        return max(1, n)

    def cap_workers(self, workers: int) -> int:
        """*workers* (a routine's own choice) under ``NEBULA3D_THREADS``:
        unchanged when it is unset."""
        workers = max(1, int(workers))
        return workers if self.threads is None else min(workers, int(self.threads))


#: The policy handed to the run in progress, per thread and task.
_POLICY: contextvars.ContextVar[RunPolicy | None] = contextvars.ContextVar(
    "nebula3d_run_policy", default=None)

#: Set in the context a unit of :func:`units_in_order` runs in on a pool's
#: thread: :meth:`RunPolicy.threads_for` then gives one thread, so a threaded
#: routine the unit calls runs serially. The serial loop sets nothing.
_IN_UNIT: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nebula3d_in_unit", default=False)


def current_policy() -> RunPolicy:
    """The policy in effect: the one handed to the run or call in progress
    (:func:`use_policy`), else the environment's, read now
    (:meth:`RunPolicy.from_environment`).

    A thread a routine starts does not inherit it: a unit of work handed to
    a thread goes through :func:`with_policy`, and a worker process is sent
    the policy with its work."""
    policy = _POLICY.get()
    return policy if policy is not None else RunPolicy.from_environment()


@contextlib.contextmanager
def use_policy(policy: RunPolicy | None = None) -> Iterator[RunPolicy]:
    """Hand *policy* to everything called inside the block (this thread or
    task only), and yield it.  None hands on the one in effect, fixed for the
    block: :func:`current_policy` at its start."""
    policy = current_policy() if policy is None else policy
    token = _POLICY.set(policy)
    try:
        yield policy
    finally:
        _POLICY.reset(token)


def with_policy(fn: Callable[_P, _R], policy: RunPolicy | None = None) -> Callable[_P, _R]:
    """*fn*, run under *policy* (default: the one in effect now, where the
    unit is made): the form in which a routine hands a unit of work to a
    thread, which does not inherit the caller's policy."""
    held = current_policy() if policy is None else policy

    @functools.wraps(fn)
    def run(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with use_policy(held):
            return fn(*args, **kwargs)

    return run


@contextlib.contextmanager
def units_in_order(unit: Callable[[_T], _R], items: Iterable[_T],
                   threads: int) -> Iterator[Iterator[tuple[_T, _R]]]:
    """Each of *items* with its unit's result, ``(item, unit(item))``, in the
    items' order: a routine's independent units, for the routine's own loop
    over them, on this thread, to combine as its serial loop does::

        with units_in_order(unit, range(n), threads) as done:
            for i, result in done:
                ...   # writes, sums and progress, in the serial loop's order

    A unit runs the routine's code on its own inputs and writes nothing: it
    returns its outputs and whatever crosses units (a sum, a count), and the
    loop writes and adds them. So the result is the serial loop's whatever the
    number of threads and their timing.

    *items* are read, as a list, before any unit runs: they must not depend
    on what the loop writes.

    One thread (*threads* at most 1: lean memory, so the browser, and
    ``NEBULA3D_THREADS=1``; :meth:`RunPolicy.threads_for`), or fewer than two
    items: the serial loop itself, each unit run on this thread when the loop
    asks for its result, with no pool. More: the units run on a pool of
    *threads* threads, at most ``2 · threads`` of them submitted and not yet
    taken by the loop (so at most that many results wait). Each runs in a copy
    of this thread's context taken as it is submitted, as the serial loop
    would run it (numpy's ``errstate`` and every other context variable), and
    under the policy in effect where the units are made (:func:`with_policy`).
    What a context variable holds is then reachable from every unit: it must
    be something no unit writes. A threaded routine a unit on the pool calls
    runs serially (:meth:`RunPolicy.threads_for` gives one thread there), so
    the threads do not multiply; on one thread nothing changes.

    An exception ends the loop where the serial loop would end: a unit's when
    the loop reaches its item (the first in the items' order), or the loop's
    own (a progress callback that stops the run, a keyboard interrupt), as
    does leaving the loop early. On leaving the block the units not yet
    started are cancelled and the running ones (at most *threads*) are waited
    for; their results are dropped.
    """
    items = list(items)
    if threads <= 1 or len(items) < 2:
        yield ((item, unit(item)) for item in items)
        return
    pool = ThreadPoolExecutor(max_workers=int(threads), thread_name_prefix="nebula3d-unit")
    try:
        yield _results_in_order(pool, with_policy(unit), items, 2 * int(threads))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _results_in_order(pool: ThreadPoolExecutor, run: Callable[[_T], _R], items: list[_T],
                      ahead: int) -> Iterator[tuple[_T, _R]]:
    """*items* with their results from *pool*, in order, at most *ahead* units
    submitted and not yet handed to the loop (the next is submitted once the
    loop has taken a result and asks for the following one). Each unit runs
    in a copy of the context of the thread that submits it, the loop's, marked
    as a unit's (:data:`_IN_UNIT`)."""

    def submit(item: _T) -> Future[_R]:
        context = contextvars.copy_context()
        context.run(_IN_UNIT.set, True)
        return pool.submit(context.run, run, item)

    started: deque[Future[_R]] = deque(submit(item) for item in items[:ahead])
    for n, item in enumerate(items):
        yield item, started.popleft().result()
        if n + ahead < len(items):
            started.append(submit(items[n + ahead]))
