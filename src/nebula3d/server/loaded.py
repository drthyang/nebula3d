# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A volume from anywhere on the computer as a dataset of the data folder
(the Configure page's *Load volume…*), and the synthetic one (*Use demo*).

A dataset is a file in ``raw/`` whose name names its outputs in ``processed/``
(:mod:`nebula3d.server.datasets`).  So a loaded volume gets a link there: the
file stays where it is and as it is, nothing of its size is written, and
everything that reads a dataset reads this one.  The link's name is the file's
own, unless that would give the new dataset another one's outputs, or hide a
dataset the folder has: then a number goes after it (``FeGe_300K_2``), which
leaves the temperature its name gives as it is.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from nebula3d.server import datasets as _ds
from nebula3d.server.config import ServerConfig

#: The volume files *Load volume…* takes, as the in-browser build's does.
SUFFIXES: tuple[str, ...] = (".nxs", ".h5", ".hdf5")

#: The demo volume's file in ``raw/``: never to pass for measured data.
DEMO_FILE = "synthetic_rocksalt.nxs"

#: The root attribute that marks the demo volume's file as the demo (its
#: value is :data:`DEMO_FILE`).
DEMO_MARK = "nebula3d_demo"

#: Grid points per axis of the demo volume, as in the in-browser build.
DEMO_N = 161

#: Loads one at a time (:func:`load_volume`).
_LOCK = threading.Lock()

#: The name of a pipeline output (nebula3d.stages), which is no volume to load.
_OUTPUT_RE = re.compile(r"_ringremoved.*\.h5$|_(symmetrized|delta_pdf)\.h5$")


class LoadRefused(ValueError):
    """The volume was not loaded; the message says why, for the page."""


#: Why a loaded volume's link does not have the file's own name, for the page:
#: the folder has a dataset of that name ("taken") or outputs under it
#: ("outputs"), that name would change how the folder lists another dataset
#: ("listing"), or it has no ASCII letter or digit, of which a dataset's id
#: is made ("no_id"; the name tried first is then ``volume_<name>``, and a
#: name after it, numbered, means that one was not free).
RenameReason = Literal["taken", "outputs", "listing", "no_id"]


@dataclass(frozen=True)
class Loaded:
    """A loaded volume: its dataset's id, its file in ``raw/``, and why that
    file does not have the volume's own name (None when it does)."""

    dataset_id: str
    raw_path: Path
    renamed_because: RenameReason | None = None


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
    :class:`LoadRefused`, also when none of the names tried is free (20 at
    most, :func:`_names`: a load always ends)."""
    source = Path(os.path.abspath(source))
    _check_volume(source)
    # One load at a time in this server: two at once of one file would give it
    # two links, and each would change the folder under the other's checks.
    with _LOCK:
        if cfg.raw_dir.is_dir():
            for p in sorted(cfg.raw_dir.glob("*.nxs")):
                if _same_file(p, source):
                    return Loaded(_ds.dataset_id_for(cfg, p.stem), p)
        _make_folder(cfg.raw_dir)
        tried: list[str] = []
        # Why the file's own name is not the link's: the first name's reason.
        reason: RenameReason | None = None if _ds._slug(source.stem) else "no_id"
        for stem in _names(cfg, source):
            link = cfg.raw_dir / f"{stem}.nxs"
            tried.append(link.name)
            why = _taken(cfg, link)
            if why is None:
                try:
                    _link(source, link)
                except FileExistsError:  # made meanwhile, by another program
                    why = "taken"
                else:
                    return Loaded(_ds.dataset_id_for(cfg, stem), link, reason)
            reason = reason or why
    raise LoadRefused(
        f"No name in {cfg.raw_dir} gives {source.name} a dataset of its own: the data "
        f"folder has a dataset or outputs under each of the {len(tried)} tried "
        f"({tried[0]} to {tried[-1]}). Choose another data folder, or rename the file.")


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
            if legacy:
                _check_legacy(f["entry"])
        if not legacy:
            read_volume_header(path)
    except (OSError, ValueError, KeyError) as exc:
        raise LoadRefused(f"{path.name} cannot be read as a volume: {exc}") from exc


def _check_legacy(entry: object) -> None:
    """ValueError unless *entry* holds a volume in the legacy layout
    (hkl_reader._load_hdf5): a 3D ``data`` array of numbers with a point or more
    along each axis, an ``h_axis``, ``k_axis`` and ``l_axis`` of numbers and of
    its lengths, and a ``sigma`` and ``mask`` of its shape when there are any.
    Shapes and types only: no array is read.  Another file with an
    ``entry/data`` (a 2D NeXus data file, an empty group) is not a volume."""
    import h5py

    def array(name: str) -> h5py.Dataset:
        item = entry.get(name) if isinstance(entry, h5py.Group) else None
        if not isinstance(item, h5py.Dataset):
            what = "a group" if isinstance(item, h5py.Group) else "missing"
            raise ValueError(f"its entry/{name} is {what}, where a volume in the older "
                             "NEBULA3D layout has an array")
        return item

    def numbers(item: h5py.Dataset, name: str, kinds: str = "iuf") -> None:
        # Integers or floats (a mask may also be booleans): what the reader
        # turns into numbers; words, compound or complex values are not.
        if item.dtype.kind not in kinds:
            raise ValueError(f"its entry/{name} holds no numbers (its type is {item.dtype})")

    data = array("data")
    if data.ndim != 3:
        raise ValueError(f"its entry/data is {data.ndim}D, not a 3D volume of H, K and L")
    numbers(data, "data")
    if 0 in data.shape:
        raise ValueError(f"its entry/data has no points along "
                         f"{'HKL'[data.shape.index(0)]} (its shape is {data.shape})")
    for i, axis in enumerate(("h_axis", "k_axis", "l_axis")):
        values = array(axis)
        if values.shape != (data.shape[i],):
            raise ValueError(f"its entry/{axis} does not match entry/data, which has "
                             f"{data.shape[i]} points along it")
        numbers(values, axis)
    for name, kinds in (("sigma", "iuf"), ("mask", "biuf")):
        if name in entry:  # type: ignore[operator]
            if array(name).shape != data.shape:
                raise ValueError(f"its entry/{name} is not of entry/data's shape")
            numbers(array(name), name, kinds)


def _names(cfg: ServerConfig, source: Path) -> Iterator[str]:
    """Names for *source*'s dataset, the one to take first, 20 at most: its
    own, then numbered after it (``FeGe_300K_2``), then after ``loaded_``.

    Nothing that has a number goes before the file's own name: a dataset's
    temperature is the first "<number> K" in its name
    (datasets._detect_temp), so a folder's name there (``scan4k``) would
    label it with another one.  No name is offered whose temperature is not
    the file's own."""
    # A name with no ASCII letter or digit, which an id keeps, would give an empty id.
    stem = source.stem if _ds._slug(source.stem) else f"volume_{source.stem}"
    numbered = [] if _claimed(cfg, stem) else [f"{stem}_{n}" for n in range(2, 16)]
    loaded = [f"loaded_{stem}", *(f"loaded_{stem}_{n}" for n in range(2, 6))]
    temperature = _ds._detect_temp(stem)
    for name in (stem, *numbered, *loaded):
        if _ds._detect_temp(name) == temperature:
            yield name


def _claimed(cfg: ServerConfig, stem: str) -> bool:
    """Whether a ΔPDF of an older, shorter name in ``processed/`` begins
    *stem*, and so every name numbered after it.  datasets._find_delta_pdf
    gives it first to the dataset of exactly that name; only if there is
    no exact-name owner does it go to the only dataset whose name it begins.
    This check stays deliberately cautious: it skips numbered names even
    when an exact-name owner exists."""
    tail = "_delta_pdf.h5"
    try:
        return any(stem.startswith(p.name[: -len(tail)])
                   for p in cfg.processed_dir.glob(f"*{tail}"))
    except OSError:
        return False


def _taken(cfg: ServerConfig, link: Path) -> RenameReason | None:
    """Why *link* in ``raw/`` would not be a dataset of its own, or None when
    it would be: under an id not in use, with no output on disk yet, and
    every dataset the folder has listed as it is without it.  Read afresh for
    each name: the folder may change meanwhile (a run writing its outputs,
    another program), and a name found taken only because it did is read
    once more."""
    why: RenameReason | None = None
    for _ in range(2):
        if os.path.lexists(link):
            return "taken"
        before = _ds.discover_datasets(cfg)
        after = _ds.discover_datasets(cfg, also=link)
        new = next(d for d in after if d.raw_path == link)
        others = [d for d in after if d is not new]
        if any(d.artifacts is None and _ds._slug(d.stem) == _ds._slug(new.stem)
               for d in others):
            return "taken"
        if any(s.exists for s in new.stages):
            return "outputs"
        if others == [d for d in before if d.raw_path != link]:
            return None
        why = "listing"
    return why


#: What a file in ``raw/`` would do with the files :func:`_holders` names.
HoldKind = Literal["outputs", "same_id", "hidden", "changed"]


def _holders(cfg: ServerConfig, link: Path) -> dict[HoldKind, list[str]]:
    """The files on disk by which *link* in ``raw/`` would not be a dataset of
    its own (:func:`_taken`), relative to the data folder, by what it would do
    with them: be listed with these outputs ("outputs"); have the id of the
    dataset of these files ("same_id"); hide that dataset from the list
    ("hidden"); or change what it is listed with ("changed").  Kinds with no
    file are left out."""
    before = _ds.discover_datasets(cfg)
    after = _ds.discover_datasets(cfg, also=link)
    # Compare the original slug claims, not the disambiguated IDs. Merely
    # tagging an existing dataset must not add "hidden" or "changed" to
    # the refusal. Its tuning views becoming unavailable is the same clash.
    def claims(items: list[_ds.Dataset]) -> list[_ds.Dataset]:
        return [replace(d, id=_ds._slug(d.stem)) if d.artifacts is None else d
                for d in items
                if d.artifacts is None or _ds._slug(d.raw_path.stem) != _ds._slug(link.stem)]

    before, after = claims(before), claims(after)
    new = next(d for d in after if d.raw_path == link)
    others = [d for d in after if d is not new]
    ids_after = {d.id for d in others}

    def files(datasets: list[_ds.Dataset]) -> set[Path]:
        return {s.path for d in datasets for s in d.stages if s.exists}

    held: dict[HoldKind, set[Path]] = {
        "outputs": {s.path for s in new.stages if s.exists and s.name != "raw"},
        "same_id": files([d for d in others if d.id == new.id]),
        "hidden": files([d for d in before if d.id not in ids_after]),
        "changed": files([d for d in others if d.id != new.id and d not in before]
                         + [d for d in before if d.id in ids_after and d not in after]),
    }

    def shown(p: Path) -> str:
        try:
            return p.relative_to(cfg.data_root).as_posix()
        except ValueError:
            return str(p)
    return {kind: sorted(shown(p) for p in paths) for kind, paths in held.items() if paths}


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
    with _LOCK:  # no volume is loaded under its name meanwhile
        if os.path.lexists(dest):
            return _found_demo(cfg, dest)
        _check_demo_name(cfg, dest)
        _make_folder(cfg.raw_dir)
        # Under another name until it is whole: a page may list raw/ meanwhile.
        part = dest.with_suffix(f".{secrets.token_hex(4)}.part")
        try:
            save_mantid_nxs(demo_volume(DEMO_N), part)
            _mark_demo(part)
            # Again, for outputs written meanwhile (writing the demo takes
            # about a second); what appears in the moment between this check
            # and the name is not seen.
            if os.path.lexists(dest):
                raise FileExistsError(dest)
            _check_demo_name(cfg, dest)
            _publish(part, dest)
        except FileExistsError:  # put there meanwhile, by another program
            return _found_demo(cfg, dest)
        except (OSError, RuntimeError) as exc:  # RuntimeError: HDF5's, on a full disk
            raise LoadRefused(f"Could not write the demo volume to {dest}: {exc}.") from exc
        finally:
            part.unlink(missing_ok=True)
    return Loaded(_ds.dataset_id_for(cfg, dest.stem), dest)


def _check_demo_name(cfg: ServerConfig, dest: Path) -> None:
    """:class:`LoadRefused` when the demo at *dest*, which is not there, would
    be listed with outputs it did not make, or change how another dataset is
    listed, as Load volume… would not let a volume do.  Refused rather than
    written under another name: Use demo finds the demo again by its one name,
    and those outputs may be an earlier demo's whose volume was deleted, which
    the user is to keep or remove."""
    if _taken(cfg, dest) is None:
        return
    held = _holders(cfg, dest)
    said = {
        "outputs": "the demo would be listed with outputs it did not make",
        "same_id": "it would have the id of another dataset",
        "hidden": "it would hide another dataset from the list",
        "changed": "it would change what another dataset is listed with",
    }
    why = "; ".join(f"{said[kind]} ({', '.join(files)})" for kind, files in held.items())
    n = len({f for files in held.values() for f in files})
    raise LoadRefused(
        f"The demo cannot be written as raw/{DEMO_FILE}: "
        f"{why or 'this data folder has a dataset under that name'}. To use the demo, "
        f"move or remove {'it' if n == 1 else 'them'}, or choose another data folder.")


def _found_demo(cfg: ServerConfig, dest: Path) -> Loaded:
    """The demo at *dest*, which is there: :class:`LoadRefused` when the file
    there is not the demo."""
    if not _is_demo(dest):
        what = (f"a link to {link_target(dest)}" if dest.is_symlink()
                else "a file this console did not write as the demo")
        raise LoadRefused(
            f"raw/{DEMO_FILE} in this data folder is not the demo volume: it is "
            f"{what}. To use the demo, rename or remove it, or choose another "
            "data folder.")
    return Loaded(_ds.dataset_id_for(cfg, dest.stem), dest)


def _publish(part: Path, dest: Path) -> None:
    """Give the whole file *part* the name *dest*, never replacing a file put
    there since *dest* was found free (writing the demo takes about a second):
    FileExistsError then.  A hard link of *part* at *dest*, or a copy to a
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
    import shutil

    # O_BINARY: no newline translation on Windows.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(dest, flags, 0o666)
    try:
        with os.fdopen(fd, "wb") as out, open(part, "rb") as src:
            shutil.copyfileobj(src, out)
    except BaseException:
        dest.unlink(missing_ok=True)  # made by this copy: O_EXCL
        raise


def _mark_demo(path: Path) -> None:
    """Say in the file that it is the demo volume this console wrote."""
    import h5py

    with h5py.File(path, "a") as f:
        f.attrs[DEMO_MARK] = DEMO_FILE


def _is_demo(path: Path) -> bool:
    """Whether *path* is the demo volume, by what its file says (the mark
    :func:`_mark_demo` left), not by its name: a volume loaded, linked or
    copied under that name is not."""
    import h5py

    if path.is_symlink():  # Load volume…'s, to a volume elsewhere
        return False
    try:
        with h5py.File(path, "r") as f:
            mark = f.attrs.get(DEMO_MARK)
    except (OSError, ValueError):
        return False
    if isinstance(mark, bytes):
        mark = mark.decode(errors="replace")
    return bool(mark == DEMO_FILE)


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
