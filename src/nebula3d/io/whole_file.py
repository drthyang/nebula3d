# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""An output file is there whole, or not there."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from nebula3d.run_policy import current_policy

#: How the folders are named in which files are written; no listing looks into one.
WRITING = ".writing-"
#: One this old (s) was left by a run that was killed: a file takes minutes.
LEFT_BEHIND = 3600.0


@contextlib.contextmanager
def whole_file(path: Path, *, new: bool = False) -> Iterator[Path]:
    """Write *path* at the place yielded, a file of the same name in a folder of
    its own beside it; it is moved to *path* when the block ends.

    A run stopped anywhere in the block, killed too, leaves the *path* there was,
    or none, so nothing later takes a half-written file for a finished one.
    Files that belong to *path* are written in the same block.  In lean memory
    (the browser, whose files are in memory) an earlier *path* goes first, so
    there is never room taken for two.  With *new*, a file put at *path* by then
    is never replaced: FileExistsError.
    """
    if not new:
        path = path.resolve()  # written through a link, as before
    path.parent.mkdir(parents=True, exist_ok=True)
    for left in path.parent.glob(f"{WRITING}*"):
        with contextlib.suppress(OSError):
            if time.time() - left.stat().st_mtime > LEFT_BEHIND:
                shutil.rmtree(left)
    if not new and current_policy().lean_memory:
        path.unlink(missing_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=WRITING, dir=path.parent))
    try:
        yield folder / path.name
        if new:
            _publish(folder / path.name, path)
        else:
            os.replace(folder / path.name, path)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _publish(part: Path, dest: Path) -> None:
    """Give the whole file *part* the name *dest*, never replacing a file put
    there meanwhile: FileExistsError then.  A hard link of *part* at *dest*, or a copy to a
    file made only if the name is free, fails when the name is taken; the
    caller removes *part* after it."""
    try:
        os.link(part, dest)
    except FileExistsError:
        raise
    except OSError:
        # No hard links on this file system (FAT, exFAT, some network shares).
        # Not a rename: on macOS and Linux that replaces a file put there.
        _copy_to_new(part, dest)


def _copy_to_new(part: Path, dest: Path) -> None:
    """Copy *part* to *dest*, a file made here (FileExistsError when the name
    is taken, as a hard link would fail).  *dest* is listed half-written for
    as long as the copy takes (a fraction of a second for the demo), and
    removed when the copy breaks off."""
    # O_BINARY: no newline translation on Windows.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(dest, flags, 0o666)
    try:
        with os.fdopen(fd, "wb") as out, open(part, "rb") as src:
            shutil.copyfileobj(src, out)
    except BaseException:
        dest.unlink(missing_ok=True)  # made by this copy: O_EXCL
        raise
