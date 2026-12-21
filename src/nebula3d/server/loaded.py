# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A volume from anywhere on the computer as a dataset of the data folder
(the Configure page's *Load volume…*), and the synthetic one (*Use demo*).

A dataset is a file in ``raw/`` whose name names its outputs in ``processed/``
(:mod:`nebula3d.server.datasets`).  So a loaded volume gets a link there: the
file stays where it is and as it is, nothing of its size is written, and
everything that reads a dataset reads this one.  The link's name is the file's
own, unless that would give the new dataset another one's outputs, or hide a
dataset the folder has: then the name of the file's folder goes before it.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from nebula3d.server import datasets as _ds
from nebula3d.server.config import ServerConfig

#: The volume files *Load volume…* takes, as the in-browser build's does.
SUFFIXES: tuple[str, ...] = (".nxs", ".h5", ".hdf5")

#: The demo volume's file in ``raw/``: never to pass for measured data.
DEMO_FILE = "synthetic_rocksalt.nxs"

#: Grid points per axis of the demo volume, as in the in-browser build.
DEMO_N = 161

#: The name of a pipeline output (nebula3d.stages), which is no volume to load.
_OUTPUT_RE = re.compile(r"_ringremoved.*\.h5$|_(symmetrized|delta_pdf)\.h5$")


class LoadRefused(ValueError):
    """The volume was not loaded; the message says why, for the page."""


@dataclass(frozen=True)
class Loaded:
    """A loaded volume: its dataset's id and its file in ``raw/``."""

    dataset_id: str
    raw_path: Path


def link_target(raw_path: Path) -> str | None:
    """Where the volume of a dataset lies when its file in ``raw/`` is a link
    to it (whether it is still there or not), or None when it is the file
    itself."""
    try:
        return os.path.normpath(raw_path.parent / os.readlink(raw_path))
    except OSError:
        return None


def load_volume(cfg: ServerConfig, source: Path) -> Loaded:
    """Make the volume *source* a dataset of the data folder, by a link to it
    in ``raw/``; the same file loaded again is the same dataset.  Raises
    :class:`LoadRefused`."""
    source = Path(os.path.abspath(source))
    _check_volume(source)
    if cfg.raw_dir.is_dir():
        for p in sorted(cfg.raw_dir.glob("*.nxs")):
            if _same_file(p, source):
                return Loaded(_ds._slug(p.stem), p)
    _make_folder(cfg.raw_dir)
    before = _ds.discover_datasets(cfg)
    for stem in _names(source):
        link = cfg.raw_dir / f"{stem}.nxs"
        if not _is_free(cfg, link, before):
            continue
        try:
            _link(source, link)
        except FileExistsError:  # made by another request meanwhile
            continue
        return Loaded(_ds._slug(stem), link)
    raise AssertionError("unreachable: _names never ends")


def _check_volume(path: Path) -> None:
    """:class:`LoadRefused` unless *path* is a volume, by what the file says
    of itself: no array is read."""
    import h5py

    from nebula3d.io.mantid_nxs import read_volume_header

    if path.suffix.lower() not in SUFFIXES:
        raise LoadRefused(f"{path.name} is not one of the volume files this opens "
                          f"({', '.join(SUFFIXES)}).")
    try:
        with h5py.File(path, "r") as f:
            legacy = "MDHistoWorkspace" not in f and "entry/data" in f
        if not legacy:
            read_volume_header(path)
    except (OSError, ValueError, KeyError) as exc:
        raise LoadRefused(f"{path.name} cannot be read as a volume: {exc}") from exc


def _names(source: Path) -> Iterator[str]:
    """Names for *source*'s dataset, the one to take first: its own, then with
    its folder's before it, then numbered."""
    # A name with no letter or digit an id keeps would give an empty id.
    stem = source.stem if _ds._slug(source.stem) else f"volume_{source.stem}"
    yield stem
    folder = source.parent.name[:60] or "loaded"
    yield f"{folder}_{stem}"
    n = 2
    while True:
        yield f"{folder}-{n}_{stem}"
        n += 1


def _is_free(cfg: ServerConfig, link: Path, before: list[_ds.Dataset]) -> bool:
    """Whether *link* in ``raw/`` would be a dataset of its own: under an id
    not in use, with no output on disk yet, and every dataset the folder has
    (*before*) listed as it is now."""
    if os.path.lexists(link):
        return False
    after = _ds.discover_datasets(cfg, also=link)
    new = next(d for d in after if d.raw_path == link)
    others = [d for d in after if d is not new]
    return (not any(s.exists for s in new.stages)
            and all(d.id != new.id for d in others)
            and others == [d for d in before if d.raw_path != link])


def _link(source: Path, link: Path) -> None:
    """Link *link* to *source*.  A hard link where symbolic ones are not to be
    had (Windows without the right to make them; the same disk only)."""
    try:
        os.symlink(source, link)
    except FileExistsError:
        raise
    except OSError as exc:
        try:
            os.link(source, link)
        except OSError:
            raise LoadRefused(
                f"Could not make a link to {source} in {link.parent}: {exc.strerror or exc}. "
                "Choose a data folder that can be written, or put the volume in its raw/ "
                "folder yourself.") from exc


def _make_folder(folder: Path) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LoadRefused(f"Could not make the folder {folder}: {exc.strerror or exc}. "
                          "Choose a data folder that can be written.") from exc


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:  # a link whose volume is gone
        return False


def load_demo(cfg: ServerConfig) -> Loaded:
    """The synthetic demo volume (:mod:`nebula3d.demo`) as a dataset of the
    data folder: written to ``raw/`` the first time, found there after that.
    Raises :class:`LoadRefused`."""
    from nebula3d.demo import demo_volume
    from nebula3d.io.mantid_nxs import save_mantid_nxs

    dest = cfg.raw_dir / DEMO_FILE
    if not dest.is_file():
        _make_folder(cfg.raw_dir)
        # Under another name until it is whole: a page may list raw/ meanwhile.
        part = dest.with_suffix(f".{secrets.token_hex(4)}.part")
        try:
            save_mantid_nxs(demo_volume(DEMO_N), part)
            os.replace(part, dest)
        except (OSError, RuntimeError) as exc:  # RuntimeError: HDF5's, on a full disk
            raise LoadRefused(f"Could not write the demo volume to {dest}: {exc}.") from exc
        finally:
            part.unlink(missing_ok=True)
    return Loaded(_ds._slug(dest.stem), dest)


def loose_volumes(cfg: ServerConfig) -> int:
    """How many volumes lie in the data folder itself while its ``raw/``,
    where datasets are looked for, holds none; 0 when it holds one.  Pipeline
    outputs are not counted."""
    try:
        if cfg.raw_dir.is_dir() and any(cfg.raw_dir.glob("*.nxs")):
            return 0
        return sum(1 for p in cfg.data_root.iterdir()
                   if p.suffix.lower() in SUFFIXES and p.is_file()
                   and not _OUTPUT_RE.search(p.name))
    except OSError:
        return 0
