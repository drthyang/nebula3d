# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""An output file is there whole, or not there."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

#: The folder beside the outputs in which one is written; no listing looks into it.
WRITING = ".writing"


@contextlib.contextmanager
def whole_file(path: Path) -> Iterator[Path]:
    """Write *path* at the place yielded, a file of the same name in
    :data:`WRITING`; it is moved to *path* when the block ends.

    A run stopped anywhere in the block, killed too, leaves no *path*, so nothing
    later takes a half-written file for a finished one.  An earlier *path* goes
    first, as when it was written over: there is never room taken for two.
    Files that belong to *path* are written in the same block.
    """
    part = path.parent / WRITING / path.name
    part.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    try:
        yield part
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
        with contextlib.suppress(OSError):  # another file is being written there
            part.parent.rmdir()
