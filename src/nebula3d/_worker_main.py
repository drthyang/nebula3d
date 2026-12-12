# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A worker process of :class:`nebula3d.worker_pool.WorkerPool`.

Run by its path, in Python's isolated mode (``python -I _worker_main.py``),
never imported: **it imports the standard library, numpy and the one kernel
file it is told to load by path, and nothing of the package.**  It reads
messages on its standard input and answers on its standard output, each a
length (8 bytes, little endian) and a pickle:

1. the start: the host's ``sys.path`` (so ``import numpy`` finds the host's
   numpy), the kernel file and its function, and where the shared arrays are
   (:class:`nebula3d.shared_block.Handle`, mapped read-only).  Answer:
   ``("ready", numpy's version and file)``.
2. each task ``(errstate, payload)``: ``function(arrays, payload)`` under the
   host's numpy error state.  Answer: ``("ok", result, warnings)`` or
   ``("error", text, [])``.

It ends when its input ends: the host closed the pool, or is gone.
"""

from __future__ import annotations

import os
import pickle
import signal
import struct
import sys
import traceback
import warnings
from typing import Any, BinaryIO


def _read(stream: BinaryIO) -> Any:  # noqa: ANN401 - a message
    head = stream.read(8)
    if len(head) < 8:
        raise EOFError
    (length,) = struct.unpack("<Q", head)
    body = stream.read(length)
    if len(body) < length:
        raise EOFError
    return pickle.loads(body)


def _write(stream: BinaryIO, message: object) -> None:
    body = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(struct.pack("<Q", len(body)) + body)
    stream.flush()


def main() -> int:
    # An interrupt at the terminal reaches the host's whole process group: the
    # host decides, and the worker ends when its input does.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    inbox = os.fdopen(os.dup(0), "rb")
    outbox = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # anything printed goes to the host's error stream, not into the answers
    try:
        start = _read(inbox)
    except EOFError:
        return 0
    try:
        sys.path[:] = start["path"]
        import importlib.util
        import mmap

        import numpy as np

        spec = importlib.util.spec_from_file_location("_nebula3d_kernel", start["kernel"])
        if spec is None or spec.loader is None:
            raise ImportError(f"no kernel at {start['kernel']}")
        kernel = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = kernel
        spec.loader.exec_module(kernel)
        function = getattr(kernel, start["function"])
        arrays = {}
        for name, (fd, length, offset, dtype, shape) in start["arrays"].items():
            mapping = mmap.mmap(fd, length, prot=mmap.PROT_READ)
            arrays[name] = np.ndarray(shape, dtype=np.dtype(dtype), buffer=mapping,
                                      offset=offset)
        for fd in {where[0] for where in start["arrays"].values()}:
            os.close(fd)  # the mappings keep the memory
    except BaseException:  # noqa: BLE001 - told to the host, which runs serially
        _write(outbox, ("error", traceback.format_exc(), []))
        return 1
    _write(outbox, ("ready", (np.__version__, np.__file__), []))

    while True:
        try:
            errstate, payload = _read(inbox)
        except EOFError:
            return 0
        try:
            with warnings.catch_warnings(record=True) as caught, np.errstate(**errstate):
                warnings.simplefilter("always")
                result = function(arrays, payload)
            seen = [(type(w.message).__module__, type(w.message).__name__, str(w.message),
                     w.filename, w.lineno) for w in caught]
            answer = ("ok", result, seen)
        except Exception:  # noqa: BLE001 - told to the host, which runs serially
            answer = ("error", traceback.format_exc(), [])
        try:
            _write(outbox, answer)
        except (BrokenPipeError, OSError):
            return 0  # the host is gone


if __name__ == "__main__":
    sys.exit(main())
