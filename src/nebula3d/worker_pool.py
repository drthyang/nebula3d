# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Worker processes for a routine's independent units.

Threads do not speed up a loop of Python calling numpy on small arrays (one
interpreter lock); processes do.  A :class:`WorkerPool` runs one function of a
*kernel file* on a list of tasks, each in one of its worker processes, and
gives the results in the tasks' order, so the routine's own loop combines them
as its serial loop does.  The workers read the routine's large arrays from
shared memory (:mod:`nebula3d.shared_block`) and write nothing.

A worker is a fresh Python (``sys.executable -I``) running
:mod:`nebula3d._worker_main`, which imports numpy and the kernel file by its
path and **nothing of the package**: it starts in a few hundredths of a
second, holds a few tens of MiB, and never imports the host's ``__main__``
(a script without a main guard is safe).  A kernel file therefore imports
numpy (or scipy) only, takes ``(arrays, payload)`` and returns something
that pickles.  A worker holds no run policy and can start no pool; the host's
policy decides whether a pool starts and how large it is
(:func:`worker_count`).

What can end badly ends in the serial loop, never in a wrong answer:

- no pool where it cannot run (:class:`PoolUnavailable`): no processes by the
  policy, not POSIX, a frozen or embedded Python, a worker that does not start
  or finds another numpy than the host's;
- a worker that is lost, raises, or does not answer in time ends the pool
  (:class:`PoolFailed`); the caller runs the units itself, on the same code.

Workers end when their input ends: when the pool closes, and when the host is
gone (terminated, killed), since only the host holds the other end.  The
shared memory has no name, so none is left either.
"""

from __future__ import annotations

import builtins
import os
import pickle
import struct
import sys
import time
import warnings
import weakref
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from nebula3d import shared_block
from nebula3d.run_policy import RunPolicy, current_policy

if TYPE_CHECKING:
    import subprocess

#: The worker program, run by its path.
WORKER_MAIN = Path(__file__).with_name("_worker_main.py")
#: Seconds a pool's workers have to start (import numpy, load the kernel).
START_TIMEOUT = 30.0
#: Seconds a worker has to answer one task: far beyond any task's time, so
#: only a worker that will never answer is given up on.
TASK_TIMEOUT = 300.0
#: Seconds the workers have to end once their input is closed, before a kill.
CLOSE_TIMEOUT = 2.0

#: Where a re-emitted warning's location is remembered, by file, as a
#: module's ``__warningregistry__`` remembers the serial loop's.
_REGISTRIES: dict[str, dict[Any, Any]] = {}


class PoolUnavailable(RuntimeError):
    """No pool can run here; nothing was started (or all of it was ended)."""


class PoolFailed(RuntimeError):
    """The pool lost a worker or an answer and has ended; no result is kept."""


def worker_count(units: int, policy: RunPolicy | None = None, *, cap: int | None = None) -> int:
    """How many worker processes the policy allows a routine of *units*
    independent units: none (0) where it allows no processes (the browser),
    in lean memory, on one thread (``NEBULA3D_THREADS=1`` is the serial run),
    inside a unit running on a pool's thread, or off POSIX; else the thread
    budget, at most the cores, the units and the routine's own *cap*."""
    policy = current_policy() if policy is None else policy
    if not policy.processes or not shared_block.available():
        return 0
    n = policy.threads_for(units, cap=cap)
    return n if n >= 2 else 0


def _reap(procs: list[subprocess.Popen[bytes]], timeout: float) -> None:
    """End *procs*: close their input (they end on its end), wait, kill the rest."""
    for p in procs:
        try:
            if p.stdin is not None:
                p.stdin.close()
        except OSError:
            pass
    deadline = time.monotonic() + timeout
    for p in procs:
        try:
            p.wait(max(0.0, deadline - time.monotonic()))
        except Exception:  # noqa: BLE001 - still running: killed below
            pass
    for p in procs:
        if p.poll() is None:
            try:
                p.kill()
                p.wait(5.0)
            except Exception:  # noqa: BLE001 - nothing more to do for it
                pass
        try:
            if p.stdout is not None:
                p.stdout.close()
        except OSError:
            pass


class WorkerPool:
    """*workers* processes running ``function(arrays, payload)`` of the file
    *kernel* (see the module docstring).  *arrays* are arrays of
    :func:`nebula3d.shared_block.shared_copy`, by the names the function reads
    them under.  Use as a context manager, or :meth:`close` it.

    Raises :class:`PoolUnavailable` when the pool cannot start; no process is
    left then.
    """

    def __init__(self, workers: int, kernel: str | Path, function: str,
                 arrays: Mapping[str, NDArray[Any]], *,
                 start_timeout: float = START_TIMEOUT,
                 task_timeout: float = TASK_TIMEOUT) -> None:
        import subprocess

        self._procs: list[subprocess.Popen[bytes]] = []
        self._closed = False
        self._task_timeout = float(task_timeout)
        self._arrays = dict(arrays)  # held: their mappings keep the descriptors open
        if workers < 1:
            raise PoolUnavailable("no workers asked for")
        if not shared_block.available():
            raise PoolUnavailable("no worker processes on this platform")
        if getattr(sys, "frozen", False) or not sys.executable:
            raise PoolUnavailable("this Python cannot be started again as a worker "
                                  "(a frozen or embedded interpreter)")
        handles = {name: shared_block.handle(a) for name, a in self._arrays.items()}
        missing = [name for name, h in handles.items() if h is None]
        if missing:
            raise PoolUnavailable(f"not in shared memory: {', '.join(missing)}")
        fds = sorted({h.fd for h in handles.values() if h is not None})
        start = {"path": list(sys.path), "kernel": str(kernel), "function": function,
                 "arrays": {name: tuple(h) for name, h in handles.items() if h is not None}}
        self._finalizer = weakref.finalize(self, _reap, self._procs, 0.0)
        try:
            for _ in range(int(workers)):
                self._procs.append(subprocess.Popen(
                    [sys.executable, "-I", str(WORKER_MAIN)], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, pass_fds=fds, close_fds=True, bufsize=0))
            for p in self._procs:
                self._send(p, start)
            deadline = time.monotonic() + float(start_timeout)
            for p in self._procs:
                kind, value, _warned = self._receive(p, deadline)
                if kind != "ready":
                    raise PoolFailed(f"a worker did not start:\n{value}")
                if tuple(value) != (np.__version__, np.__file__):
                    raise PoolFailed(f"a worker found another numpy ({value[0]} at {value[1]}) "
                                     f"than the host's ({np.__version__} at {np.__file__})")
        except (OSError, PoolFailed, pickle.PickleError, EOFError, ValueError) as exc:
            self.close(kill=True)
            raise PoolUnavailable(str(exc)) from exc
        except BaseException:
            self.close(kill=True)
            raise

    # -- the host's side of the workers' messages ---------------------------
    @staticmethod
    def _send(p: subprocess.Popen[bytes], message: object) -> None:
        body = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
        data = memoryview(struct.pack("<Q", len(body)) + body)
        assert p.stdin is not None
        fd = p.stdin.fileno()
        try:
            while data:
                data = data[os.write(fd, data):]
        except OSError as exc:  # a broken pipe: the worker is gone
            raise PoolFailed(f"a worker (pid {p.pid}) is gone: {exc}") from exc

    @staticmethod
    def _receive(p: subprocess.Popen[bytes], deadline: float) -> tuple[str, Any, list[Any]]:
        import selectors

        assert p.stdout is not None
        fd = p.stdout.fileno()

        def exactly(n: int) -> bytes:
            parts: list[bytes] = []
            with selectors.DefaultSelector() as waiting:  # not select(): any descriptor number
                waiting.register(fd, selectors.EVENT_READ)
                while n > 0:
                    if not waiting.select(max(0.0, deadline - time.monotonic())):
                        raise PoolFailed(f"a worker (pid {p.pid}) did not answer in time")
                    part = os.read(fd, min(n, 1 << 20))
                    if not part:
                        raise PoolFailed(f"a worker (pid {p.pid}) ended without an answer "
                                         f"(exit status {p.poll()})")
                    parts.append(part)
                    n -= len(part)
            return b"".join(parts)

        try:
            (length,) = struct.unpack("<Q", exactly(8))
            kind, value, warned = pickle.loads(exactly(length))
        except PoolFailed:
            raise
        except Exception as exc:  # noqa: BLE001 - a broken pipe or an answer that is not one
            raise PoolFailed(f"a worker (pid {p.pid}) gave no readable answer: "
                             f"{type(exc).__name__}: {exc}") from exc
        return kind, value, warned

    # -- the pool ------------------------------------------------------------
    @property
    def workers(self) -> int:
        """The number of worker processes (0 once the pool is closed)."""
        return 0 if self._closed else len(self._procs)

    @property
    def pids(self) -> tuple[int, ...]:
        """The worker processes' ids (for the tests and the memory readings)."""
        return tuple(p.pid for p in self._procs)

    def map(self, payloads: Sequence[object]) -> list[Any]:
        """``function(arrays, payload)`` for each of *payloads*, in their
        order, each run by one worker under this thread's numpy error state.
        A warning a worker's numpy gave is given again here, in the payloads'
        order, through this process's warning filters.

        Raises :class:`PoolFailed`, and the pool is closed, when a worker is
        lost, raises, or does not answer within the task timeout: the caller
        runs the units itself (an error of the function's own is then raised
        by the caller's run, as the serial loop raises it).
        """
        import selectors

        if self._closed:
            raise PoolFailed("the pool is closed")
        errstate = np.geterr()
        if any(v not in ("ignore", "warn", "raise", "print") for v in errstate.values()):
            self.close(kill=True)  # a callback or a log object: not the workers' to call
            raise PoolFailed("this numpy error state cannot be handed to a worker")
        payloads = list(payloads)
        answers: list[tuple[Any, list[Any]] | None] = [None] * len(payloads)
        following = 0
        busy: dict[int, tuple[subprocess.Popen[bytes], int]] = {}
        try:
            with selectors.DefaultSelector() as waiting:
                def give(p: subprocess.Popen[bytes]) -> None:
                    nonlocal following
                    if following < len(payloads):
                        assert p.stdout is not None
                        self._send(p, (errstate, payloads[following]))
                        busy[p.stdout.fileno()] = (p, following)
                        following += 1

                for p in self._procs:
                    assert p.stdout is not None
                    waiting.register(p.stdout.fileno(), selectors.EVENT_READ)
                    give(p)
                while busy:
                    ready = waiting.select(self._task_timeout)
                    if not ready:
                        raise PoolFailed(f"no worker answered in {self._task_timeout:g} s")
                    for key, _events in ready:
                        if key.fd not in busy:  # an idle worker's output ended: it is gone
                            raise PoolFailed("a worker ended while it waited for work")
                        p, index = busy.pop(key.fd)
                        kind, value, warned = self._receive(
                            p, time.monotonic() + self._task_timeout)
                        if kind != "ok":
                            raise PoolFailed(f"a worker raised:\n{value}")
                        answers[index] = (value, warned)
                        give(p)
        except BaseException:
            self.close(kill=True)
            raise
        results = []
        for answer in answers:
            assert answer is not None
            value, warned = answer
            for module, name, text, filename, lineno in warned:
                _warn_again(module, name, text, filename, lineno)
            results.append(value)
        return results

    def close(self, *, kill: bool = False) -> None:
        """End the workers (they end as their input closes; one that does not
        within :data:`CLOSE_TIMEOUT` seconds is killed, at once with *kill*)."""
        if self._closed:
            return
        self._closed = True
        self._finalizer.detach()
        _reap(self._procs, 0.0 if kill else CLOSE_TIMEOUT)
        self._arrays.clear()

    def __enter__(self) -> WorkerPool:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close(kill=exc[0] is not None)


def _warn_again(module: str, name: str, text: str, filename: str, lineno: int) -> None:
    """Give a worker's warning in this process, as the serial loop would have."""
    held = sys.modules.get(module) if module != "builtins" else builtins
    category = getattr(held, name, None)
    if not (isinstance(category, type) and issubclass(category, Warning)):
        category = RuntimeWarning
    warnings.warn_explicit(text, category, filename, int(lineno),
                           registry=_REGISTRIES.setdefault(filename, {}))
