# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The same-bits gate: are two output folders identical, bit for bit?

A change that must not move the numerics (a refactor, a speed-up) is run on
the same input before and after, in the same environment, and the two output
folders are compared here (docs/development.md, "Same-bits gate"):

    python -m nebula3d.validation same-bits BEFORE AFTER     # exit code 0, 1 or 2 (below)

- The two folders must hold the same files (sub-folders included).
- HDF5 files (``.h5``, ``.nxs``): the same tree of groups and datasets, and
  the same links: a soft or external link is compared by its class and its
  target, not followed; every dataset equal in dtype, shape and raw bytes,
  so ``-0.0`` against ``+0.0`` and a NaN with another payload count; every
  attribute of every group and dataset equal the same way (the stage record
  is one of them).
- JSON files: equal as parsed values. The key sets are equal, a float equals
  a float with the same 64 bits only, and ``1`` is not ``1.0``. Key order and
  white space are not compared.
- PNG files must be present on both sides; their pixels are not compared.
- Any other file: equal bytes.

The package version every stage file records (:data:`VERSION_ATTRIBUTE`)
changes with every release, while the numbers do not. Each side's runner
records its own versions in a side record (:data:`SIDE_RECORD`, in the
folder it writes); the attribute is then compared against the version
recorded on its own side, and passes only when each side holds its own
package's version. Without a side record on both sides it is compared like
any other attribute. The side record itself is compared as JSON, all but
its ``nebula3d_version``: both sides ran in one environment.

Not compared are the fields that hold a clock, and only those, each named in
:data:`SKIPPED`. A skipped field must still be present on both sides. How a
dataset is stored (chunks, compression) is not compared either: the values are
the same bits with or without a filter.

:func:`compare` returns a :class:`Comparison`: its ``differences``, the
places it could not compare (``errors``), what was compared, a readable
``report()`` and one ``verdict``:

- ``identical``: something was compared (at least one file and one HDF5
  dataset), and nothing differs, bit for bit: no field moved but the clock
  fields;
- ``declared``: nothing differs but what the stages' calculation numbers
  declare (:func:`_stage_numbers`): a stage whose number was raised, the
  stages after one that moved, and their records; or a preflight record whose
  own number was raised, with its reason. No bit of the rest moved.
  Exit code 0 too, but never reported as identical;
- ``different``: something differs (exit code 1 on the command line);
- ``could not compare``: a file or an object could not be read or compared,
  such as variable-length numbers (exit code 2); never reported as a
  difference, never as identical;
- ``nothing compared``: no file, or no HDF5 dataset, was compared (exit code
  2): a gate that compared nothing has not passed.

:func:`same_bits` returns the differences and the places not compared: an
empty list is "nothing differs" but what the calculation numbers declare (see
``verdict`` for "something was compared", and for "declared").

The records the server computes before a run (UB check, Laue comparison, ring
survey, Bragg sensing, shell floors) are written as JSON files by
:func:`write_preflight_records`, into a folder this module compares like any
other.
"""

from __future__ import annotations

import fnmatch
import json
import math
import struct
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

import h5py
import numpy as np

if TYPE_CHECKING:
    from nebula3d.pipeline import PipelineParams

__all__ = [
    "SIDE_RECORD",
    "SKIPPED",
    "VERSION_ATTRIBUTE",
    "Comparison",
    "Difference",
    "Skipped",
    "compare",
    "same_bits",
    "write_preflight_records",
]


@dataclass(frozen=True)
class Skipped:
    """One field the comparison leaves out, because it holds a clock."""

    kind: str  #: "attribute", "dataset" or "json key"
    name: str  #: the attribute's name, the end of the dataset's path, or the key
    files: str  #: the file names it is skipped in (a glob)
    where: str  #: where in the file
    why: str


#: Every field that is not compared. Nothing else is skipped: a new field that
#: changes from run to run fails the gate until it is listed here, in the open.
SKIPPED: tuple[Skipped, ...] = (
    Skipped("attribute", "file_time", "*", "the root group of an HDF5 file",
            "when the file was written"),
    Skipped("dataset", "instrument_parameter_map/date", "*", "a dataset whose path ends so",
            "the Mantid layout's write stamp"),
    Skipped("json key", "timing_s", "*_diagnostics.json", "a key of the top level",
            "the ring stage's seconds per step, in its diagnostics"),
    Skipped("json key", "timing_s", "ring_survey.json", "a key of the top level",
            "the ring survey's seconds per step (a preflight record)"),
    Skipped("json key", "seconds", "bragg_sense.json", "a key of the top level",
            "the Bragg sensing's elapsed seconds (a preflight record)"),
)

#: The attribute that records the package version in every stage file (the
#: group, the name): compared against each side's own package version.
VERSION_ATTRIBUTE: tuple[str, str] = ("/MDHistoWorkspace/nebula3d", "version")
#: The side record a runner writes into its output folder: the versions it
#: ran with (``nebula3d_version``, and Python, numpy, scipy, h5py, HDF5). It
#: covers every file below its folder.
SIDE_RECORD = "same_bits_side.json"

_HDF5_SUFFIXES = (".h5", ".hdf5", ".nxs")
#: Bytes of one dataset read at a time from each side.
_BLOCK_BYTES = 64 << 20


@dataclass(frozen=True)
class Difference:
    """One place where the two folders differ."""

    file: str  #: the file, relative to the folders
    where: str  #: a dataset or group ("/a/b"), an attribute ("/a/b@name"), a JSON key, or ""
    what: str  #: what differs, in a few words
    differing: int | None = None  #: how many elements differ
    total: int | None = None  #: out of how many
    max_abs_diff: float | int | None = None  #: the largest |a - b| among them (numbers only)
    detail: str = ""

    def line(self) -> str:
        """The difference on one line."""
        place = self.file + (f" :: {self.where}" if self.where else "")
        parts = [f"{place}: {self.what}"]
        if self.differing is not None:
            of = "" if self.total is None else f" of {self.total:,}"
            parts.append(f"{self.differing:,}{of} differ")
        gap = self.max_abs_diff
        if isinstance(gap, int):  # integers: exact, however large
            parts.append(f"largest |a - b| = {gap}")
        elif gap is not None:
            parts.append("largest |a - b| = 0 (the sign of a zero, or a NaN's bits)"
                         if gap == 0.0 else f"largest |a - b| = {gap:.6g}")
        if self.detail:
            parts.append(self.detail)
        return "; ".join(parts)


@dataclass
class Comparison:
    """What :func:`compare` found."""

    a: Path
    b: Path
    differences: list[Difference] = field(default_factory=list)
    files: int = 0  #: files present on both sides
    datasets: int = 0  #: HDF5 datasets compared
    attributes: int = 0  #: HDF5 attributes compared
    links: int = 0  #: HDF5 soft and external links compared
    json_files: int = 0  #: JSON files compared
    other_files: int = 0  #: files compared as bytes
    not_compared: list[str] = field(default_factory=list)  #: present on both sides, content unread
    skipped: dict[str, int] = field(default_factory=dict)  #: skipped field -> times met
    #: The package versions of the two sides, as their side records hold them
    #: (A's, B's), when they differ.
    versions: set[tuple[str, str]] = field(default_factory=set)
    #: Places that could not be compared (a file that cannot be read, a kind of
    #: data this module does not compare): never a pass.
    errors: list[Difference] = field(default_factory=list)
    #: Differences that a calculation number declares.  In a preflight record
    #: (:func:`_preflight_numbers`, listed first): its own number was raised.
    #: In a stage's files (:func:`_stage_numbers`): the stage's number was
    #: raised, or a stage before it moved; and its records' numbers and digests
    #: of their inputs.
    #: Shown, not counted as differences.
    declared: list[Difference] = field(default_factory=list)
    #: Each calculation number that differs between the two sides: the stage,
    #: or the preflight record's place ("demo/preflight/ub_check") -> (A's, B's).
    numbers: dict[str, tuple[int, int]] = field(default_factory=dict)
    #: The stages whose output moved with their number the same on both sides
    #: and no stage before them moved ("folder: stage", the number), and the
    #: preflight records that moved with theirs the same (place, number): its
    #: differences are counted, and the report says to raise the number.
    forgotten: list[tuple[str, int]] = field(default_factory=list)

    #: The stages whose output moved after a stage before them moved (in the
    #: same run), with their number the same on both sides: declared with that
    #: stage, so whether their own calculation changed is not seen here
    #: ("folder/stage (name)").
    unchecked: list[str] = field(default_factory=list)

    @property
    def identical(self) -> bool:
        """Nothing differs, nothing is declared, and everything met was compared
        (see :attr:`verdict` for whether anything was compared at all)."""
        return not self.differences and not self.errors and not self.declared

    @property
    def compared_nothing(self) -> bool:
        """No file, or no HDF5 dataset, was compared."""
        return self.files == 0 or self.datasets == 0

    @property
    def verdict(self) -> str:
        """``"could not compare"``, ``"different"``, ``"nothing compared"``,
        ``"declared"`` or ``"identical"``, in that order of precedence."""
        if self.errors:
            return "could not compare"
        if self.differences:
            return "different"
        if self.compared_nothing:
            return "nothing compared"
        if self.declared:
            return "declared"
        return "identical"

    @property
    def exit_code(self) -> int:
        """The command line's: 0 identical or declared, 1 different, 2 otherwise."""
        return {"identical": 0, "declared": 0, "different": 1}.get(self.verdict, 2)

    def report(self, limit: int = 60) -> str:
        """A readable report: what was compared, what was skipped, and every
        difference (the first *limit* of them)."""
        lines = [
            f"same-bits: A = {self.a}",
            f"           B = {self.b}",
            f"compared {self.files} files: {self.datasets} datasets, {self.attributes} "
            f"attributes and {self.links} soft or external links in HDF5 files, "
            f"{self.json_files} JSON files, {self.other_files} other files by their bytes",
        ]
        if self.not_compared:
            lines.append(f"present on both sides, content not compared: {len(self.not_compared)} "
                         f"({', '.join(sorted({Path(n).suffix for n in self.not_compared}))})")
        if self.skipped:
            met = ", ".join(f"{name} ({n})" for name, n in sorted(self.skipped.items()))
            lines.append(f"clock fields skipped: {met}")
        for ver_a, ver_b in sorted(self.versions):
            lines.append(f"package versions differ: A {ver_a}, B {ver_b} (each stage file's "
                         "version attribute compared against its own side's)")
        for stage, (n_a, n_b) in sorted(self.numbers.items()):
            lines.append(f"calculation number of the {stage}: A {n_a}, B {n_b}")
            lines += _raises(stage, n_a, n_b)
        if self.declared:
            lines.append(f"declared by the calculation numbers: {len(self.declared)} places "
                         "(a raised number, a stage before that moved, or a record)")
            lines += [f"  - {d.line()}" for d in self.declared[:limit]]
            if len(self.declared) > limit:
                lines.append(f"  ... and {len(self.declared) - limit} more")
        if self.errors:
            lines.append(f"COULD NOT COMPARE: {len(self.errors)} places")
            lines += [f"  - {d.line()}" for d in self.errors[:limit]]
            if len(self.errors) > limit:
                lines.append(f"  ... and {len(self.errors) - limit} more")
        for place, number in self.forgotten:
            lines.append(f"{place}: its output moved, and its calculation number did not "
                         f"({number} on both sides): raise it in nebula3d.stages and say why "
                         "in CALCULATION_HISTORY, or find what moved it")
        if self.differences:
            lines.append(f"NOT IDENTICAL: {len(self.differences)} differences")
            lines += [f"  - {d.line()}" for d in self.differences[:limit]]
            if len(self.differences) > limit:
                lines.append(f"  ... and {len(self.differences) - limit} more")
        for place in self.unchecked:
            lines.append(f"not checked: {place}: its output moved after a stage before it "
                         "moved, so whether its own calculation changed (and its number "
                         "should rise) is not seen here")
        if self.verdict == "nothing compared":
            lines.append("NOTHING COMPARED: no file, or no HDF5 dataset, was compared")
        elif self.verdict == "declared":
            stages = sorted({s for s in self.numbers}
                            | {p.split(" (")[0].split("/")[-1] for p in self.unchecked})
            lines.append("DECLARED: no bit moved but where the calculation numbers "
                         f"declare it ({', '.join(stages) or 'records only'}); not identical")
        elif self.verdict == "identical":
            lines.append("IDENTICAL")
        return "\n".join(lines)


def same_bits(a: str | Path, b: str | Path) -> list[Difference]:
    """The differences between the output folders *a* and *b*, and the places
    that could not be compared: an empty list when nothing differs but what
    the stages' calculation numbers declare (this module's rules).  Bit for
    bit only when :func:`compare`'s verdict is ``"identical"``."""
    found = compare(a, b)
    return found.differences + found.errors


def compare(a: str | Path, b: str | Path) -> Comparison:
    """Compare the output folders *a* and *b* (this module's rules)."""
    a, b = Path(a), Path(b)
    for folder in (a, b):
        if not folder.is_dir():
            raise NotADirectoryError(f"{folder} is not a folder")
    out = Comparison(a=a, b=b)
    (dirs_a, files_a), (dirs_b, files_b) = _entries(a), _entries(b)
    for name in sorted(dirs_a - dirs_b):
        out.differences.append(Difference(name, "", "the folder is only in A"))
    for name in sorted(dirs_b - dirs_a):
        out.differences.append(Difference(name, "", "the folder is only in B"))
    for name in sorted(files_a - files_b):
        out.differences.append(Difference(name, "", "the file is only in A"))
    for name in sorted(files_b - files_a):
        out.differences.append(Difference(name, "", "the file is only in B"))
    versions_a, versions_b = _side_versions(a, files_a, out), _side_versions(b, files_b, out)
    for name in sorted(files_a & files_b):
        pa, pb = a / name, b / name
        own_a, own_b = _own_version(versions_a, name), _own_version(versions_b, name)
        try:
            _compare_file(name, pa, pb, out,
                          None if own_a is None or own_b is None else (own_a, own_b))
        except Exception as err:  # a file that cannot be read is never a pass
            out.errors.append(_error(name, "", err))
    _stage_numbers(out)
    return out


def _side_versions(root: Path, files: set[str], out: Comparison) -> dict[str, str]:
    """The package version of each side record under *root*, by its folder
    (relative, ``""`` for *root* itself); one that cannot be read is an error."""
    found: dict[str, str] = {}
    for name in files:
        rel = Path(name)
        if rel.name != SIDE_RECORD:
            continue
        try:
            # A str: _read_side_record checks it.
            found[rel.parent.as_posix() if rel.parent != Path(".") else ""] = str(
                _read_side_record(root / rel)["nebula3d_version"])
        except Exception as err:
            out.errors.append(_error(name, "", err))
    return found


def _read_side_record(path: Path) -> dict[str, object]:
    record = json.loads(path.read_text())
    if not isinstance(record, dict) or not isinstance(record.get("nebula3d_version"), str):
        raise ValueError(f"{path.name} holds no nebula3d_version")
    return record


def _own_version(versions: dict[str, str], name: str) -> str | None:
    """The version of the nearest side record in a folder above the file *name*."""
    for folder in Path(name).parents:
        key = folder.as_posix() if folder != Path(".") else ""
        if key in versions:
            return versions[key]
    return None


def _compare_file(name: str, pa: Path, pb: Path, out: Comparison,
                  own_versions: tuple[str, str] | None) -> None:
    for path in (pa, pb):
        if not path.is_file():  # a dangling link, a socket, ...
            raise OSError(f"{path} is not a readable file")
    out.files += 1
    suffix = pa.suffix.lower()
    if pa.name == SIDE_RECORD:
        _compare_side_record(name, pa, pb, out)
    elif suffix in _HDF5_SUFFIXES:
        _compare_hdf5(name, pa, pb, out, own_versions)
    elif suffix == ".json":
        _compare_json_file(name, pa, pb, out)
    elif suffix == ".png":
        out.not_compared.append(name)
    else:
        out.other_files += 1
        if pa.read_bytes() != pb.read_bytes():
            out.differences.append(Difference(name, "", "the bytes differ"))


def _error(file: str, where: str, err: BaseException) -> Difference:
    return Difference(file, where, "could not compare", detail=f"{type(err).__name__}: {err}")


def _entries(root: Path) -> tuple[set[str], set[str]]:
    """The folders and the other entries (files, and links that lead to no
    folder, dangling ones included) under *root*, relative to it."""
    dirs: set[str] = set()
    files: set[str] = set()
    for p in root.rglob("*"):
        (dirs if p.is_dir() else files).add(p.relative_to(root).as_posix())
    return dirs, files


def _skip(out: Comparison, kind: str, name: str, file: str) -> bool:
    """Whether the field is one of :data:`SKIPPED` (counted in *out* if so)."""
    base = Path(file).name
    for s in SKIPPED:
        if s.kind == kind and s.name == name and fnmatch.fnmatchcase(base, s.files):
            label = f"{kind} {name}"
            out.skipped[label] = out.skipped.get(label, 0) + 1
            return True
    return False


# ---------------------------------------------------------------------------
# Arrays
# ---------------------------------------------------------------------------
def _count_differing(a: np.ndarray, b: np.ndarray) -> tuple[int, float | int | None]:
    """How many elements of two arrays of one dtype and shape differ in their
    bytes, and the largest ``|a - b|`` among those: numbers only, an exact
    ``int`` for integers, else a float (0.0 when the differing elements are
    equal as numbers, or NaN on both sides)."""
    if a.dtype.kind == "O":
        flat_a, flat_b = a.reshape(-1).tolist(), b.reshape(-1).tolist()
        for x in (*flat_a, *flat_b):
            if not isinstance(x, (str, bytes, int, float)):
                # Variable-length numbers, references: not compared here.
                raise TypeError(f"variable-length data holding {type(x).__name__}")
        return sum(type(x) is not type(y) or x != y for x, y in zip(flat_a, flat_b)), None
    if a.dtype.hasobject:
        raise TypeError(f"a compound type with variable-length fields ({a.dtype})")
    size = a.dtype.itemsize
    if a.size == 0 or size == 0:
        return 0, None
    a, b = np.ascontiguousarray(a).reshape(-1), np.ascontiguousarray(b).reshape(-1)
    if a.tobytes() == b.tobytes():
        return 0, None
    differ = (a.view(np.uint8).reshape(-1, size) != b.view(np.uint8).reshape(-1, size)).any(axis=1)
    n = int(differ.sum())
    if a.dtype.kind in "biu":  # in Python integers: exact beyond 2**53
        return n, int(max(abs(int(x) - int(y))
                          for x, y in zip(a[differ].tolist(), b[differ].tolist())))
    if a.dtype.kind not in "fc":
        return n, None
    wide = np.complex128 if a.dtype.kind == "c" else np.float64
    with np.errstate(all="ignore"):
        gap = np.abs(a[differ].astype(wide) - b[differ].astype(wide)).astype(np.float64)
    gap = gap[~np.isnan(gap)]
    return n, float(gap.max()) if gap.size else 0.0


def _as_array(value: object) -> np.ndarray:
    """*value* (an attribute, or a block of a dataset) as an array; text as
    Python objects, since a string's length is not its type."""
    a = np.asarray(value)
    return a.astype(object) if a.dtype.kind in "USO" else a


def _blocks(ds: h5py.Dataset) -> Iterator[tuple[slice, ...] | tuple[()]]:
    """Selections that read *ds* whole, a bounded number of bytes at a time."""
    if ds.ndim == 0:
        yield ()
        return
    row = max(1, int(np.prod(ds.shape[1:], dtype=np.int64)) * max(1, ds.dtype.itemsize))
    step = max(1, _BLOCK_BYTES // row)
    for start in range(0, ds.shape[0], step):
        yield (slice(start, start + step),)


# ---------------------------------------------------------------------------
# HDF5
# ---------------------------------------------------------------------------
_Object: TypeAlias = h5py.Group | h5py.Dataset | h5py.Datatype


def _walk(fh: h5py.File) -> tuple[dict[str, _Object], dict[str, tuple[str, ...]]]:
    """Every object of *fh* reached by hard links, by path, and every link
    of every group, by path: ``("hard",)``, ``("soft", target)`` or
    ``("external", file, target)``. Soft and external links are not
    followed (a dangling one is listed all the same); a group reached a
    second time (a hard link to a group seen) is listed, not walked again."""
    objects: dict[str, _Object] = {"/": fh}
    links: dict[str, tuple[str, ...]] = {}
    walked = {fh.id}

    def visit(group: h5py.Group, prefix: str) -> None:
        for key in group:
            path = f"{prefix}/{key}" if prefix != "/" else f"/{key}"
            link = group.get(key, getlink=True)
            if isinstance(link, h5py.SoftLink):
                links[path] = ("soft", str(link.path))
            elif isinstance(link, h5py.ExternalLink):
                links[path] = ("external", str(link.filename), str(link.path))
            else:
                links[path] = ("hard",)
                obj = group[key]
                objects[path] = obj
                if isinstance(obj, h5py.Group) and obj.id not in walked:
                    walked.add(obj.id)
                    visit(obj, path)

    visit(fh, "/")
    return objects, links


def _kind(obj: _Object) -> str:
    if isinstance(obj, h5py.Dataset):
        return "dataset"
    return "named datatype" if isinstance(obj, h5py.Datatype) else "group"


def _link_kind(link: tuple[str, ...], obj: _Object | None) -> str:
    return _kind(obj) if link[0] == "hard" and obj is not None else f"{link[0]} link"


def _compare_links(name: str, links_a: dict[str, tuple[str, ...]],
                   links_b: dict[str, tuple[str, ...]], objs_a: dict[str, _Object],
                   objs_b: dict[str, _Object], out: Comparison) -> None:
    for path in sorted(set(links_a) - set(links_b)):
        kind = _link_kind(links_a[path], objs_a.get(path))
        out.differences.append(Difference(name, path, f"the {kind} is only in A"))
    for path in sorted(set(links_b) - set(links_a)):
        kind = _link_kind(links_b[path], objs_b.get(path))
        out.differences.append(Difference(name, path, f"the {kind} is only in B"))
    for path in sorted(set(links_a) & set(links_b)):
        la, lb = links_a[path], links_b[path]
        if la[0] != lb[0]:
            out.differences.append(Difference(
                name, path, f"a {_link_kind(la, objs_a.get(path))} in A, "
                            f"a {_link_kind(lb, objs_b.get(path))} in B"))
        elif la[0] != "hard":
            out.links += 1
            if la != lb:
                out.differences.append(Difference(
                    name, path, f"the {la[0]} link's target differs",
                    detail=f"{':'.join(la[1:])} against {':'.join(lb[1:])}"))


def _compare_hdf5(name: str, pa: Path, pb: Path, out: Comparison,
                  own_versions: tuple[str, str] | None = None) -> None:
    with h5py.File(pa, "r") as fa, h5py.File(pb, "r") as fb:
        (objs_a, links_a), (objs_b, links_b) = _walk(fa), _walk(fb)
        _compare_links(name, links_a, links_b, objs_a, objs_b, out)
        for path in sorted(set(objs_a) & set(objs_b)):
            oa, ob = objs_a[path], objs_b[path]
            if _kind(oa) != _kind(ob):
                out.differences.append(
                    Difference(name, path, f"a {_kind(oa)} in A, a {_kind(ob)} in B"))
                continue
            try:
                _compare_attributes(name, path, oa, ob, out, own_versions)
                if isinstance(oa, h5py.Dataset) and isinstance(ob, h5py.Dataset):
                    _compare_dataset(name, path, oa, ob, out)
            except Exception as err:  # never a pass, never a difference
                out.errors.append(_error(name, path, err))


def _compare_attributes(name: str, path: str, oa: _Object, ob: _Object,
                        out: Comparison, own_versions: tuple[str, str] | None = None) -> None:
    names_a, names_b = set(oa.attrs), set(ob.attrs)
    for attr in sorted(names_a - names_b):
        out.differences.append(Difference(name, f"{path}@{attr}", "the attribute is only in A"))
    for attr in sorted(names_b - names_a):
        out.differences.append(Difference(name, f"{path}@{attr}", "the attribute is only in B"))
    for attr in sorted(names_a & names_b):
        if path == "/" and _skip(out, "attribute", attr, name):
            continue
        out.attributes += 1
        where = f"{path}@{attr}"
        # The type as stored (a fixed-length string is not a variable-length one).
        ta, tb = oa.attrs.get_id(attr).dtype, ob.attrs.get_id(attr).dtype
        raw_a, raw_b = oa.attrs[attr], ob.attrs[attr]
        if isinstance(raw_a, h5py.Empty) or isinstance(raw_b, h5py.Empty):
            _compare_empty(name, where, "attribute", ta, tb, raw_a, raw_b, out)
            continue
        va, vb = _as_array(raw_a), _as_array(raw_b)
        if (ta != tb or va.dtype != vb.dtype
                or h5py.check_string_dtype(ta) != h5py.check_string_dtype(tb)):
            out.differences.append(Difference(
                name, where, "the attribute's type differs",
                detail=f"{ta} ({va.dtype}) against {tb} ({vb.dtype})"))
            continue
        if va.shape != vb.shape:
            out.differences.append(Difference(name, where, "the attribute's shape differs",
                                              detail=f"{va.shape} against {vb.shape}"))
            continue
        if (path, attr) == VERSION_ATTRIBUTE and own_versions is not None:
            _compare_version(name, where, va, vb, own_versions, out)
            continue
        n, gap = _count_differing(va, vb)
        if n:
            out.differences.append(Difference(
                name, where, "the attribute's value differs", differing=n, total=int(va.size),
                max_abs_diff=gap, detail=_value_detail(va, vb)))


def _compare_empty(name: str, where: str, kind: str, ta: np.dtype, tb: np.dtype,
                   a: object, b: object, out: Comparison) -> None:
    """An attribute or dataset with a null dataspace (``h5py.Empty``) on one
    side or both: it holds no value, so it is its type alone."""
    empty_a, empty_b = isinstance(a, h5py.Empty), isinstance(b, h5py.Empty)
    if empty_a != empty_b:
        out.differences.append(Difference(
            name, where, f"the {kind}'s shape differs",
            detail=f"{'empty' if empty_a else 'a value'} against "
                   f"{'empty' if empty_b else 'a value'}"))
    elif ta != tb or h5py.check_string_dtype(ta) != h5py.check_string_dtype(tb):
        out.differences.append(Difference(name, where, f"the {kind}'s type differs",
                                          detail=f"{ta} against {tb}"))


def _text(value: np.ndarray) -> str | None:
    item = value[()] if value.ndim == 0 else None
    if isinstance(item, bytes):
        return item.decode("utf-8", errors="replace")
    return item if isinstance(item, str) else None


def _compare_version(name: str, where: str, va: np.ndarray, vb: np.ndarray,
                     own: tuple[str, str], out: Comparison) -> None:
    """:data:`VERSION_ATTRIBUTE`: each side must hold its own package's version."""
    text_a, text_b = _text(va), _text(vb)
    if (text_a, text_b) == own:
        if own[0] != own[1]:
            out.versions.add(own)
        return
    out.differences.append(Difference(
        name, where, "the version attribute is not its own side's package version",
        detail=f"A holds {text_a!r} (its package {own[0]}), "
               f"B holds {text_b!r} (its package {own[1]})"))


def _value_detail(va: np.ndarray, vb: np.ndarray) -> str:
    """A differing attribute, shown: the keys that differ when both sides are
    JSON text (the stage record), else the two values, shortened."""
    if va.ndim == 0:
        a, b = va[()], vb[()]
        text_a = a.decode(errors="replace") if isinstance(a, bytes) else a
        text_b = b.decode(errors="replace") if isinstance(b, bytes) else b
        if isinstance(text_a, str) and isinstance(text_b, str):
            try:
                ja, jb = json.loads(text_a), json.loads(text_b)
            except ValueError:
                pass
            else:
                found: list[_Leaf] = []
                _json_differences(ja, jb, "", found, None)
                if found:
                    keys = ", ".join(leaf.path or "/" for leaf in found[:5])
                    return f"JSON text; differs at {keys}" + (" ..." if len(found) > 5 else "")
        return f"{_short(a)} against {_short(b)}"
    return ""


def _short(value: object, width: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= width else text[:width - 3] + "..."


def _compare_dataset(name: str, path: str, da: h5py.Dataset, db: h5py.Dataset,
                     out: Comparison) -> None:
    if _skip_dataset(out, path, name):
        return
    out.datasets += 1
    if (da.dtype != db.dtype
            or h5py.check_string_dtype(da.dtype) != h5py.check_string_dtype(db.dtype)):
        out.differences.append(Difference(name, path, "the dataset's dtype differs",
                                          detail=f"{da.dtype} against {db.dtype}"))
        return
    if da.shape != db.shape:
        out.differences.append(Difference(name, path, "the dataset's shape differs",
                                          detail=f"{da.shape} against {db.shape}"))
        return
    if da.shape is None:  # a null dataspace on both sides: no value, the same type
        return
    differing, largest = 0, None
    for sel in _blocks(da):
        n, gap = _count_differing(_as_array(da[sel]), _as_array(db[sel]))
        differing += n
        if gap is not None:
            largest = gap if largest is None else max(largest, gap)
    if differing:
        out.differences.append(Difference(name, path, "the dataset's values differ",
                                          differing=differing, total=int(da.size),
                                          max_abs_diff=largest))


def _skip_dataset(out: Comparison, path: str, file: str) -> bool:
    for s in SKIPPED:
        if s.kind == "dataset" and path.endswith("/" + s.name):
            return _skip(out, "dataset", s.name, file)
    return False


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Leaf:
    path: str  #: a JSON pointer ("/a/0/b"; "" is the whole document)
    what: str
    gap: float | None = None


def _number(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _gap(a: object, b: object) -> float | int | None:
    """``|a - b|`` of two numbers (exact for two integers); 0.0 when equal or
    NaN on both sides."""
    if not (_number(a) and _number(b)):
        return None
    if isinstance(a, int) and isinstance(b, int):
        return abs(a - b)
    try:
        gap = abs(float(a) - float(b))  # type: ignore[arg-type]
    except OverflowError:
        return math.inf
    return 0.0 if math.isnan(gap) else gap


def _json_differences(a: object, b: object, path: str, found: list[_Leaf],
                      skip: tuple[Comparison, str] | None) -> None:
    """Append to *found* every place the parsed JSON values *a* and *b* differ.
    *skip* (the comparison and the file's name) turns on the top level's
    skipped keys (:data:`SKIPPED`)."""
    if type(a) is not type(b):
        found.append(_Leaf(path, f"{type(a).__name__} against {type(b).__name__}", _gap(a, b)))
    elif isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) - set(b)):
            found.append(_Leaf(f"{path}/{key}", "the key is only in A"))
        for key in sorted(set(b) - set(a)):
            found.append(_Leaf(f"{path}/{key}", "the key is only in B"))
        for key in sorted(set(a) & set(b)):
            if skip is not None and path == "" and _skip(skip[0], "json key", key, skip[1]):
                continue
            _json_differences(a[key], b[key], f"{path}/{key}", found, skip)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            found.append(_Leaf(path, f"{len(a)} items against {len(b)}"))
        for i, (x, y) in enumerate(zip(a, b)):
            _json_differences(x, y, f"{path}/{i}", found, skip)
    elif isinstance(a, float) and isinstance(b, float):
        if struct.pack("<d", a) != struct.pack("<d", b):
            found.append(_Leaf(path, "the value differs", _gap(a, b)))
    elif a != b:
        found.append(_Leaf(path, "the value differs", _gap(a, b)))


def _compare_side_record(name: str, pa: Path, pb: Path, out: Comparison) -> None:
    """A side record (:data:`SIDE_RECORD`): equal, all but the package version."""
    out.json_files += 1
    ra, rb = _read_side_record(pa), _read_side_record(pb)
    ra.pop("nebula3d_version")
    rb.pop("nebula3d_version")
    found: list[_Leaf] = []
    _json_differences(ra, rb, "", found, None)
    for leaf in found:
        key = leaf.path.lstrip("/").split("/")[0]
        out.differences.append(Difference(
            name, leaf.path or "/", "the two sides ran in different environments",
            detail=f"{key}: {ra.get(key)!r} against {rb.get(key)!r}"))


def _compare_json_file(name: str, pa: Path, pb: Path, out: Comparison) -> None:
    out.json_files += 1
    ja, jb = json.loads(pa.read_text()), json.loads(pb.read_text())  # unreadable: an error
    found: list[_Leaf] = []
    _json_differences(ja, jb, "", found, (out, name))
    # A stage's number in its JSON (the check's) is a difference of its own,
    # which the calculation numbers read (_stage_numbers).
    for leaf in [leaf for leaf in found if leaf.path == _JSON_NUMBER]:
        found.remove(leaf)
        out.differences.append(Difference(name, leaf.path, f"the JSON {leaf.what}"))
    if not found:
        return
    gaps = [leaf.gap for leaf in found if leaf.gap is not None]
    first = found[0]
    # A preflight record's moved fields are what a raise of its number is read against.
    shown = 5 if _preflight_of(name) is None else len(found)  # every one
    more = (f"; then {', '.join(leaf.path or '/' for leaf in found[1:shown])}"
            if len(found) > 1 else "")
    last = f" ... and {len(found) - shown} more" if len(found) > shown else ""
    out.differences.append(Difference(
        name, first.path or "/", "the JSON values differ", differing=len(found),
        max_abs_diff=max(gaps) if gaps else None,
        detail=f"first: {first.what}{more}{last}"))


# ---------------------------------------------------------------------------
# The stages' calculation numbers (THY-121)
# ---------------------------------------------------------------------------
#: Where a stage output records what made it (its group, the attribute).
_STAGE_RECORD = ("/MDHistoWorkspace/nebula3d", "stage_record")
#: The ΔPDF's run logs that record what made it, not what it computed.
_LOGS = "/MDHistoWorkspace/experiment0/logs/"
_RECORD_LOGS = ("calculation", "source_record")
#: A run log that says which declared operations the ΔPDF's window took: a
#: record where only B holds it and it names what B's own input declares
#: (:func:`_names_its_input_s_operations`), else compared like any value.
_NEW_RECORD_LOG = "window_symmetry"
#: The key of a JSON file that holds its number (the check's, a preflight record's).
_JSON_NUMBER = "/calculation"


def _is_record_field(d: Difference) -> bool:
    """Whether *d* is in a field that records what made a stage's output (its
    stage record, the ΔPDF's record logs, the check's number), not in what it
    computed."""
    if d.where == "@".join(_STAGE_RECORD):
        return True
    if d.where.startswith(_LOGS):
        log = d.where[len(_LOGS):]
        return log.split("/")[0].split("@")[0] in _RECORD_LOGS or (
            log in (_NEW_RECORD_LOG, f"{_NEW_RECORD_LOG}/value")  # nothing beside the value
            and d.what.endswith("is only in B"))
    return d.where == _JSON_NUMBER and d.file.endswith(".json")


def _stage_suffixes() -> list[tuple[str, str]]:
    """(the end of a file's name, its stage) for every file of the stage table,
    the longest ends first (a stage's file names extend the one before's)."""
    from nebula3d import stages

    names = stages.file_names("")
    ends = [(names[f.field], st.name) for st in stages.STAGE_TABLE for f in st.files]
    return sorted(ends, key=lambda end: -len(end[0]))


def _stage_of(name: str, ends: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The folder and the stage of the file *name* (relative), or None for a
    file no stage writes (the raw input, a preflight record, a side record)."""
    rel = Path(name)
    for end, stage in ends:
        if rel.name.endswith(end) and rel.name != end:
            return rel.parent.as_posix(), stage
    return None


def _number_in(path: Path, stage: str) -> int | None:
    """The calculation number a stage's file records: its stage record's, the
    ΔPDF's ``calculation`` log, the check's JSON key; 1 when it records none
    (written before the numbers); None when it is no file of a stage's number."""
    def whole(value: object) -> int:
        try:
            number = int(value)  # type: ignore[call-overload]
        except (TypeError, ValueError, OverflowError):
            return 1
        return number if number >= 1 else 1

    if path.suffix == ".json":
        if stage != "pdf_check":
            return None
        saved = json.loads(path.read_text())
        return whole(saved.get(_JSON_NUMBER[1:], 1)) if isinstance(saved, dict) else 1
    if path.suffix.lower() not in _HDF5_SUFFIXES:
        return None
    with h5py.File(path, "r") as fh:
        group = fh.get(_STAGE_RECORD[0])
        text = group.attrs.get(_STAGE_RECORD[1]) if isinstance(group, h5py.Group) else None
        if text is not None:
            record = json.loads(text.decode() if isinstance(text, bytes) else str(text))
            return whole(record.get("calculation", 1)) if isinstance(record, dict) else 1
        log = fh.get(_LOGS + "calculation/value")
        if isinstance(log, h5py.Dataset):
            return whole(np.asarray(log[()]).reshape(-1)[0])
        return 1 if stage == "pdf" else None


def _stage_record_change(a: Path, b: Path) -> str:
    """How the stage records of the files *a* and *b* differ: ``"number"`` (in
    their calculation numbers alone, one recorded or not), ``"input"`` (in the
    digest of their input too), or ``"more"``."""
    def record(path: Path) -> dict[str, object]:
        with h5py.File(path, "r") as fh:
            raw = fh[_STAGE_RECORD[0]].attrs[_STAGE_RECORD[1]]
        found = json.loads(raw.decode() if isinstance(raw, bytes) else str(raw))
        return found if isinstance(found, dict) else {"": found}

    ra, rb = record(a), record(b)
    rest_a = {k: v for k, v in ra.items() if k not in ("calculation", "source")}
    rest_b = {k: v for k, v in rb.items() if k not in ("calculation", "source")}
    if rest_a != rest_b:
        return "more"
    return "input" if ra.get("source") != rb.get("source") else "number"


def _names_its_input_s_operations(pdf: Path) -> bool:
    """Whether the ΔPDF *pdf* has no unit cell and its record of the operations
    its window took, a log as the writer makes one (no attribute more), names those
    its input declares, whatever their order.  The
    input is the file its ``source_file`` names, beside it; without that file
    there is nothing to hold the record to, and the answer is no."""
    from nebula3d.io import load_delta_pdf
    from nebula3d.pipeline import recorded_operations, usable_operations
    from nebula3d.utils.reciprocal_space import no_cell

    with h5py.File(pdf, "r") as fh:
        attrs = [{k: v.decode() if isinstance(v, bytes) else str(v)
                  for k, v in fh[there].attrs.items()} if there in fh else None
                 for there in (f"{_LOGS}{_NEW_RECORD_LOG}{of}" for of in ("", "/value"))]
    if attrs != [{"NX_class": "NXlog"}, {"units": " "}]:
        return False
    dpdf = load_delta_pdf(pdf, read_data=False)
    source = pdf.parent / Path(str(dpdf.logs.get("source_file") or "")).name
    if not source.is_file() or dpdf.ub_matrix is None or not no_cell(dpdf.ub_matrix):
        return False
    took, declared = (usable_operations(of)[0]
                      for of in (recorded_operations(pdf), source))
    return took is not None and declared is not None and (
        {m.tobytes() for m in took} == {m.tobytes() for m in declared})


def _record_declared(d: Difference, out: Comparison, changed_before: bool) -> bool:
    """Whether the record field *d* differs as the calculation numbers explain:
    a number (recorded or not; whether it went down is judged apart), or the
    digest of an input when a stage before it changed."""
    if d.where == "@".join(_STAGE_RECORD):
        change = _stage_record_change(out.a / d.file, out.b / d.file)
        return change == "number" or (change == "input" and changed_before)
    if d.where.startswith(_LOGS):
        log = d.where[len(_LOGS):].split("/")[0].split("@")[0]
        if log == "source_record":
            return changed_before
        if log == _NEW_RECORD_LOG:
            return _names_its_input_s_operations(out.b / d.file)
        return True  # the ΔPDF's number
    return True  # the check's number


def _reason(name: str, number: int) -> str:
    """Why the calculation number of *name* (a stage, or the place of a
    preflight record) was raised to *number*; empty when no words say so."""
    from nebula3d import stages

    why = stages.CALCULATION_HISTORY.get((Path(name).name, number), "").strip()
    return why if any(c.isalnum() for c in why) else ""


def _raises(name: str, n_a: int, n_b: int) -> list[str]:
    """The report's lines on a number raised from *n_a* to *n_b*: the reason of
    each step, up to the first that has none (a damaged number has no end of
    them)."""
    lines: list[str] = []
    n = n_a + 1
    while n <= n_b and (why := _reason(name, n)):
        lines.append(f"  {n}: {why}")
        n += 1
    return lines + ([f"  {n}: NO REASON in CALCULATION_HISTORY"] if n <= n_b else [])


def _preflight_of(name: str) -> str | None:
    """The preflight record the file *name* (relative) holds, or None: a file
    ``<record>.json`` in a folder :data:`PREFLIGHT_FOLDER`, nothing else."""
    rel = Path(name)
    known = rel.parent.name == PREFLIGHT_FOLDER and rel.stem in PREFLIGHT_RECORDS
    return rel.stem if known and rel.suffix == ".json" else None


def _preflight_number(path: Path) -> int | None:
    """The number the preflight record *path* holds: 1 when it holds none (from
    before the numbers), None when what it holds is no whole number from 1."""
    saved = json.loads(path.read_text())
    number = saved.get(_JSON_NUMBER[1:], 1) if isinstance(saved, dict) else None
    return number if type(number) is int and number >= 1 else None


def _preflight_numbers(found: list[Difference], out: Comparison) -> list[Difference]:
    """Apply the preflight records' calculation numbers to the differences
    *found* in files no stage writes, and return those that count.

    A record may move only when its own number, in its own file, was raised and
    :data:`nebula3d.stages.CALCULATION_HISTORY` gives a reason for every step.
    A number that went down, or is no whole number from 1, fails.  Nothing
    else declares it: not a stage that moved, although the shell floors read a
    run's output.  A file on one side only stays a difference.
    """
    kept: list[Difference] = []
    by_file: dict[str, list[Difference]] = {}
    for d in found:
        if _preflight_of(d.file) is None:
            kept.append(d)
        else:
            by_file.setdefault(d.file, []).append(d)
    for file, diffs in by_file.items():
        if any(d.where == "" for d in diffs):  # the whole file, on one side only
            kept += diffs
            continue
        name = Path(file).with_suffix("").as_posix()
        n_a, n_b = (_preflight_number(root / file) for root in (out.a, out.b))
        if n_a is None or n_b is None:
            kept += [*diffs, Difference(file, _JSON_NUMBER, "a calculation number that is no "
                                        "whole number from 1")]
            continue
        if n_a != n_b:
            out.numbers[name] = (n_a, n_b)
        content = [d for d in diffs if d.where != _JSON_NUMBER]
        if n_b < n_a:
            kept += [*content, Difference(file, "", f"the {name}'s calculation number went down",
                                          detail=f"{n_a} in A, {n_b} in B")]
        elif n_b == n_a:
            # the number's own field: 1 written on one side, none on the other
            out.declared += [d for d in diffs if d.where == _JSON_NUMBER]
            kept += content
            if content:
                out.forgotten.append((name, n_a))
        elif all(_reason(name, n) for n in range(n_a + 1, n_b + 1)):
            out.declared += diffs
        else:
            kept += [*diffs, Difference(file, _JSON_NUMBER, "a raised calculation number "
                                        "without a reason in CALCULATION_HISTORY")]
    return kept


def _stage_numbers(out: Comparison) -> None:
    """Apply the stages' calculation numbers to what *out* found.

    A stage's output may move only when its number was raised, or a stage
    before it in the same run (folder) moved; it then reads its input from a
    file that moved.  Such moves are declared (:attr:`Comparison.declared`),
    not counted.  One that moved with neither fails the gate: its number was
    forgotten.  A number that went down fails too.  Its records
    (:func:`_is_record_field`) may differ in their numbers and in the digests
    of their inputs; a stage record that differs in anything else is counted.
    The numbers are read from the stages' own files (none recorded: 1).
    """
    try:
        ends = _stage_suffixes()
    except Exception as err:  # the stage table cannot be read: compare as before
        out.errors.append(_error("", "", err))
        return
    from nebula3d import stages

    order = {name: i for i, name in enumerate(stages.STAGES)}
    log_names = {st.name: st.log_name for st in stages.STAGE_TABLE}
    by_stage: dict[tuple[str, str], list[Difference]] = {}
    rest: list[Difference] = []
    for d in out.differences:
        place = _stage_of(d.file, ends)
        if place is None or "only in" in d.what and d.where == "":
            rest.append(d)  # a whole file only on one side stays a difference
        else:
            by_stage.setdefault(place, []).append(d)
    rest = _preflight_numbers(rest, out)  # first: listed before the stages' many records
    # the numbers each side's files record, by folder and stage
    numbers: dict[tuple[str, str], tuple[int, int]] = {}
    for root, side in ((out.a, 0), (out.b, 1)):
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            rel = path.relative_to(root).as_posix()
            place = _stage_of(rel, ends)
            if place is None:
                continue
            try:
                n = _number_in(path, place[1])
            except Exception as err:
                out.errors.append(_error(rel, "", err))
                continue
            if n is not None:
                pair = numbers.get(place, (1, 1))
                numbers[place] = (n, pair[1]) if side == 0 else (pair[0], n)
    for (_folder, stage), (n_a, n_b) in numbers.items():
        if n_a != n_b:
            out.numbers[stage] = (n_a, n_b)
    kept: list[Difference] = []
    folders = sorted({folder for folder, _ in by_stage} | {folder for folder, _ in numbers})
    for folder in folders:
        moved_before = False  # a stage before, in this run, moved
        changed_before = False  # a stage before, in this run, differs at all
        for stage in sorted({s for f, s in by_stage if f == folder}
                            | {s for f, s in numbers if f == folder}, key=order.__getitem__):
            diffs = by_stage.get((folder, stage), [])
            n_a, n_b = numbers.get((folder, stage), (1, 1))
            name = log_names[stage]
            where = f"{folder}/" if folder not in ("", ".") else ""
            if n_b < n_a:
                kept.append(Difference(where + stage, "", f"the {name}'s calculation number "
                                       f"went down", detail=f"{n_a} in A, {n_b} in B"))
            records = [d for d in diffs if _is_record_field(d)]
            content = [d for d in diffs if not _is_record_field(d)]
            for d in records:
                (out.declared if _record_declared(d, out, changed_before) else kept).append(d)
            if content:
                if n_b > n_a or moved_before:
                    out.declared += content
                    if n_b <= n_a:
                        out.unchecked.append(f"{where}{stage} ({name})")
                else:
                    kept += content
                    out.forgotten.append((f"{where}{stage} ({name})", n_a))
                moved_before = True
            changed_before = changed_before or bool(diffs) or n_a != n_b
    out.differences = rest + kept


# ---------------------------------------------------------------------------
# The preflight records
# ---------------------------------------------------------------------------
#: The folder of a gate run that holds them (``scripts/same_bits_run.py``).
PREFLIGHT_FOLDER = "preflight"
#: The preflight records, in the order they are computed, and the file of each.
PREFLIGHT_RECORDS: tuple[str, ...] = (
    "ub_check", "laue_compare", "ring_survey", "bragg_sense", "shell_floors")


def _plain(value: object) -> object:
    """JSON's ``default``: a numpy scalar or array as plain Python values
    (``float(x)`` of a numpy float is exact)."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} is not a JSON value")


def write_preflight_records(
    raw: str | Path,
    out_dir: str | Path,
    params: PipelineParams | None = None,
    *,
    flattened: str | Path | None = None,
    before_flatten: str | Path | None = None,
    records: tuple[str, ...] = PREFLIGHT_RECORDS,
) -> dict[str, Path]:
    """Compute the records the server computes before a run, by the functions
    the server calls, and write each as ``<record>.json`` into *out_dir*.

    *raw* is the raw volume and *params* the run's settings
    (:class:`~nebula3d.pipeline.PipelineParams`; the defaults when ``None``).
    The UB check (:func:`nebula3d.server.volumes.volume_ub_check`), the Laue
    comparison (:func:`nebula3d.server.laue.laue_compare`), the ring survey
    (:func:`nebula3d.server.volumes.volume_ring_survey`) and the Bragg sensing
    (:func:`nebula3d.server.bragg.volume_bragg_sense`) read *raw*. The shell
    floors (:func:`nebula3d.server.volumes.volume_shell_floors`) read a run's
    *flattened* output with the flatten's input *before_flatten*, and are
    left out when *flattened* is ``None``. *records* chooses among
    :data:`PREFLIGHT_RECORDS`. Returns the file written for each record.

    A check that refuses the volume as the server would (a ``ValueError``:
    too few peaks for the UB fit, a volume symmetrized already for the Laue
    comparison) is recorded as ``{"refused": <its message>}``.

    Each file also holds the record's calculation number, under
    ``calculation``: the imported package's own
    (:data:`nebula3d.stages.PREFLIGHT_CALCULATION`), 1 from a package without
    numbers, so the gate, which runs the head's copy of this function on both
    sides, records each side's.

    The server's caches are emptied first, so every record is computed here.
    A float is written with ``repr``'s digits, which give its 64 bits back.
    """
    from nebula3d import stages
    from nebula3d.pipeline import PipelineParams
    from nebula3d.server import bragg, laue, volumes

    numbers: Mapping[str, int] = getattr(stages, "PREFLIGHT_CALCULATION", {})
    key = _JSON_NUMBER[1:]
    raw, out_dir = Path(raw), Path(out_dir)
    p = params if params is not None else PipelineParams()
    unknown = [r for r in records if r not in PREFLIGHT_RECORDS]
    if unknown:
        raise ValueError(f"unknown preflight records {unknown}; choose from {PREFLIGHT_RECORDS}")
    volumes.release()
    laue.clear_cache()
    bragg._sense_cache.clear()
    out_dir.mkdir(parents=True, exist_ok=True)

    def compute(record: str) -> Mapping[str, object] | None:
        if record == "ub_check":
            return volumes.volume_ub_check(raw)
        if record == "laue_compare":
            return laue.laue_compare(raw, p)
        if record == "ring_survey":
            return volumes.volume_ring_survey(
                raw, slice_axis=p.rings.slice_axis, edge_trim=int(p.edge_trim),
                precision=p.precision)
        if record == "bragg_sense":
            return bragg.volume_bragg_sense(raw, p)
        if flattened is None:
            return None
        return volumes.volume_shell_floors(
            Path(flattened), None if before_flatten is None else Path(before_flatten))

    written: dict[str, Path] = {}
    try:
        for record in records:
            try:
                result = compute(record)
            except ValueError as refusal:
                result = {"refused": str(refusal)}
            if result is None:
                continue
            if key in result:
                raise RuntimeError(f"the {record} result has a field named {key!r} of its own")
            result = {**result, key: numbers.get(record, 1)}
            path = out_dir / f"{record}.json"
            path.write_text(json.dumps(result, sort_keys=True, indent=1, default=_plain) + "\n")
            written[record] = path
    finally:
        volumes.release()
        laue.clear_cache()
        bragg._sense_cache.clear()
    return written
