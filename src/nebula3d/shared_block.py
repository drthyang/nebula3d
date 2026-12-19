# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Arrays in shared memory that has no name.

:func:`shared_copy` gives a copy of an array whose buffer other processes can
map: the processes of a :class:`nebula3d.worker_pool.WorkerPool`, which are
handed the memory's file descriptor as they start (:func:`handle`).  The
copy is an ordinary numpy array to everything else.

The memory has **no name from the start**: on Linux an anonymous memory file
(``os.memfd_create``); elsewhere on POSIX (macOS) a POSIX shared-memory
object unlinked as soon as it is made.  So nothing can be left behind,
whatever ends the process, a kill included: the memory lives while a process
maps it or holds its descriptor, and the system frees it when the last one
ends.  Here it lives as long as an array on it does (the mapping is the
arrays' base), and its descriptor is closed when the mapping is collected.

Not on Windows and not in the browser (Pyodide has no processes):
:func:`shared_copy` gives None there, and its caller makes an ordinary copy.
"""

from __future__ import annotations

import os
import sys
import threading
import weakref
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

#: The mappings made here, by ``id``: a weak reference to the mapping, its
#: file descriptor and its length in bytes.
_BLOCKS: dict[int, tuple[weakref.ReferenceType[Any], int, int]] = {}
# Re-entrant: a mapping can be collected, and forgotten here, while this thread holds it.
_LOCK = threading.RLock()


class Handle(NamedTuple):
    """Where another process finds an array of :func:`shared_copy`: map
    *length* bytes of the descriptor *fd*; the array is at *offset*."""

    fd: int
    length: int
    offset: int
    dtype: str
    shape: tuple[int, ...]


def available() -> bool:
    """Whether this platform has shared memory of this kind: POSIX, natively."""
    return os.name == "posix" and sys.platform != "emscripten"


def _unnamed_fd(size: int) -> int | None:
    """A descriptor of *size* bytes of shared memory with no name, or None."""
    if hasattr(os, "memfd_create"):  # Linux: never had a name
        fd = os.memfd_create("nebula3d")
        try:
            os.ftruncate(fd, size)
        except OSError:
            os.close(fd)
            raise
        return fd
    return _unlinked_fd(size)


def _unlinked_fd(size: int) -> int | None:
    """The same from a POSIX shared-memory object, unlinked at once (macOS has
    no ``memfd_create``).  The standard library gives the object's descriptor
    only as the private ``SharedMemory._fd`` (there since Python 3.8): None
    where a Python has no such attribute, and the caller copies ordinarily."""
    from multiprocessing import shared_memory  # here only: Pyodide has none

    shm = shared_memory.SharedMemory(create=True, size=size)
    try:
        raw = getattr(shm, "_fd", None)
        return os.dup(raw) if isinstance(raw, int) and raw >= 0 else None
    finally:
        try:
            shm.unlink()  # the name goes now; the descriptor keeps the memory
        finally:
            shm.close()


def _forget(key: int, fd: int) -> None:
    with _LOCK:
        _BLOCKS.pop(key, None)
    try:
        os.close(fd)
    except OSError:
        pass


def shared_copy(a: NDArray[Any]) -> NDArray[Any] | None:
    """A copy of *a* (its values, dtype and shape, C order, writable) in
    unnamed shared memory, or None where there is none to be had: no such
    platform, an empty array, or the system refuses.  The caller then copies
    ordinarily (``a.copy()``): the two are equal arrays."""
    if not available() or a.size == 0:
        return None
    import mmap

    size = int(a.nbytes)
    try:
        fd = _unnamed_fd(size)
    except (OSError, ImportError, ValueError):
        return None
    if fd is None:
        return None
    try:
        mapping = mmap.mmap(fd, size)
    except (OSError, ValueError):
        os.close(fd)
        return None
    key = id(mapping)

    def collected(_ref: object, key: int = key, fd: int = fd) -> None:
        _forget(key, fd)

    with _LOCK:
        _BLOCKS[key] = (weakref.ref(mapping, collected), fd, size)
    out: NDArray[Any] = np.ndarray(a.shape, dtype=a.dtype, buffer=mapping)
    out[...] = a
    return out


def handle(a: NDArray[Any]) -> Handle | None:
    """Where another process finds *a*, when it is an array of
    :func:`shared_copy` or a C-contiguous view of one; else None."""
    base: Any = a
    while isinstance(base, np.ndarray):
        base = base.base
    with _LOCK:
        entry = _BLOCKS.get(id(base))
    mapping = entry[0]() if entry is not None else None
    if entry is None or mapping is None or mapping is not base or not a.flags.c_contiguous:
        return None
    _ref, fd, length = entry
    start = np.frombuffer(mapping, dtype=np.uint8, count=1).__array_interface__["data"][0]
    offset = int(a.__array_interface__["data"][0]) - int(start)
    if offset < 0 or offset + a.nbytes > length:
        return None
    return Handle(fd=fd, length=length, offset=offset, dtype=a.dtype.str,
                  shape=tuple(int(n) for n in a.shape))
