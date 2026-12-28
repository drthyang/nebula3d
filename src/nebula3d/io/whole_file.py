# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""An output file is there whole, or not there."""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from nebula3d.run_policy import current_policy

#: How the folders are named in which files are written; no dataset listing
#: looks into one.
WRITING = ".nebula3d-writing-"
#: One this old (s) was left by a run that was killed: a file takes minutes, and
#: the computer may have slept meanwhile.
LEFT_BEHIND = 24 * 3600.0


def _written(path: Path) -> bool:
    """Whether the file is there; a disk that does not answer raises."""
    try:
        path.stat()
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENAMETOOLONG):
            return False
        raise
    return True


@contextlib.contextmanager
def whole_file(path: Path, *sides: Path, new: bool = False) -> Iterator[Path]:
    """Write *path* at the place yielded, a file of the same name in a folder of
    its own beside it; it is moved to *path* when the block ends.

    A run stopped anywhere in the block, killed too, leaves the *path* there was,
    or none, so nothing later takes a half-written file for a finished one.
    The files *sides* that belong to *path* are written beside the place yielded
    and move with it: the old *path* goes, then each of theirs, the new ones
    come, *path* last; one not written this time is gone.  In lean memory
    (the browser, whose files are in memory) the old one goes before the block,
    so there is never room taken for two.  With *new*, a file at *path* by then
    is never replaced: FileExistsError.
    """
    target = path if new else path.resolve()  # written through a link, as before
    target.parent.mkdir(parents=True, exist_ok=True)
    for left in target.parent.glob(f"{WRITING}*"):
        with contextlib.suppress(OSError):
            if time.time() - left.stat().st_mtime > LEFT_BEHIND:
                shutil.rmtree(left)
    if not new and current_policy().lean_memory:
        target.unlink(missing_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=WRITING, dir=target.parent))
    part = folder / path.name
    try:
        yield part
        if new:
            _link(part, target)
            return
        # Names are freed before the moves: the browser's file system keeps a
        # file that is replaced, and gives it back when the new one goes.
        part.stat()  # it is there, before anything goes
        written = [side for side in sides if _written(folder / side.name)]
        target.unlink(missing_ok=True)
        for side in sides:
            if side in written:
                side.unlink(missing_ok=True)
                shutil.move(folder / side.name, side)  # a copy where *path* leads to another disk
            else:
                with contextlib.suppress(OSError):  # its name may be too long to be there
                    side.unlink()
        os.replace(part, target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _link(part: Path, target: Path) -> None:
    """Give the whole file *part* the name *target*, never one that is taken:
    FileExistsError.  A hard link does both at once; where there are none (the
    browser, FAT and exFAT drives) the name is looked at right before the move."""
    try:
        os.link(part, target)
    except FileExistsError:
        raise
    except (AttributeError, OSError):
        if os.path.lexists(target):
            raise FileExistsError(target) from None
        os.replace(part, target)
