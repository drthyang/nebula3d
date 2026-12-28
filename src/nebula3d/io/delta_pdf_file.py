# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Read and write 3D-ΔPDF files.

A ΔPDF is written as a Mantid MDHistoWorkspace (the SaveMD version 2 layout of
:func:`nebula3d.io.mantid_nxs.write_md_histo`), so Mantid Workbench and other
NeXus tools open it:

MDHistoWorkspace/data/signal
    the ΔPDF ``(na, nb, nc)`` as stored (float64 on disk, as LoadMD requires);
    errors_squared and mask are zero
MDHistoWorkspace/data/D2, D1, D0
    bin edges of x (along a), y (along b), z (along c) in Å, frame
    'General Frame' — oblique coordinates for a non-orthogonal cell. A volume
    without a cell (UB the identity) has them in units of a, b and c
MDHistoWorkspace/experiment0/sample/oriented_lattice
    the source volume's UB and unit cell (where the cell lives)
MDHistoWorkspace/experiment0/logs/<name>/value
    provenance as run logs: q_max, apodization, source_file, transform_config, …
MDHistoWorkspace/nebula3d
    exact axes and UB, and the in-memory dtype

Without a cell, earlier versions wrote 2π times the number of cells and called
it Angstrom; :func:`load_delta_pdf` gives those in units of a, b, c too.

Files written before that keep everything at the root: ``data``, bin-centre
``x_axis``/``y_axis``/``z_axis``, the provenance as attributes, and the direct
cell as ``lat_a/b/c`` (Å) and ``lat_alpha/beta/gamma`` (degrees; absent in the
oldest files, read as 90°).  :func:`load_delta_pdf` reads both layouts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from nebula3d.io.mantid_nxs import (
    COORDINATE_SYSTEM_NONE,
    Compression,
    MDDim,
    dim_centers,
    nebula3d_group,
    read_run_logs,
    read_signal,
    read_ub_matrix,
    read_unit_cell,
    resolve_dtype,
    write_md_histo,
)
from nebula3d.utils.reciprocal_space import direct_cell, no_cell

if TYPE_CHECKING:
    import h5py

_PathLike = str | Path
_Cell = tuple[float, float, float, float, float, float]

_CELL_KEYS = ("a", "b", "c", "alpha", "beta", "gamma")
_LEGACY_CELL_ATTRS = tuple(f"lat_{k}" for k in _CELL_KEYS)

#: Units of the provenance logs NEBULA3D writes (the rest are dimensionless).
LOG_UNITS: dict[str, str] = {
    "q_max": "Angstrom^-1",
    "q_band": "Angstrom^-1",
    "r_band": "Angstrom",
    "crop_hkl": "r.l.u.",
    "subtract_smooth_bg": "r.l.u.",
}

#: The axes' units in the file, with a cell and without one.
_ANGSTROM = ("Angstrom",) * 3
#: How a file may write Å, in lower case.
_ANGSTROM_NAMES = ("angstrom", "angstroms", "å")
_PER_AXIS = ("a", "b", "c")
#: Without a cell: a radius means nothing until a, b and c are taken as equal.
_NO_CELL_LOG_UNITS = {**LOG_UNITS, "r_band": "a, taking a = b = c"}


@dataclass
class DeltaPdfFile:
    """What a ΔPDF file holds, in either layout.

    ``data`` is None when read with ``read_data=False``; ``shape`` is its
    shape either way (the stored array's).  ``lattice`` maps
    a/b/c (Å) and alpha/beta/gamma (degrees) to their values, None for any the
    file does not record; ``ub_matrix`` is the source volume's UB (physics
    convention), the identity for a volume without a cell (as
    :func:`save_delta_pdf` takes it, so a copy keeps its units), None when
    unknown or in a legacy file.  ``logs`` holds the
    provenance: numbers as float, text as str.  ``units`` are the three axes':
    Å, or a, b and c for a volume without a cell.
    """

    data: NDArray[np.floating] | None
    x_axis: NDArray[np.float64]
    y_axis: NDArray[np.float64]
    z_axis: NDArray[np.float64]
    lattice: dict[str, float | None] = field(
        default_factory=lambda: dict.fromkeys(_CELL_KEYS))
    ub_matrix: NDArray[np.float64] | None = None
    logs: dict[str, float | str] = field(default_factory=dict)
    shape: tuple[int, ...] | None = None
    units: tuple[str, str, str] = ("Å", "Å", "Å")

    @property
    def cell(self) -> _Cell | None:
        """``(a, b, c, α, β, γ)``, angles 90° where unknown; None without a/b/c."""
        return _cell(self.lattice)


def save_delta_pdf(
    path: _PathLike,
    data: NDArray[np.floating],
    x_axis: NDArray[np.float64],
    y_axis: NDArray[np.float64],
    z_axis: NDArray[np.float64],
    *,
    ub_matrix: NDArray[np.float64] | None = None,
    logs: Mapping[str, float | str] | None = None,
    compression: Compression = "gzip",
) -> None:
    """Write a ΔPDF ``(na, nb, nc)`` in the MDHistoWorkspace layout.

    The array keeps its stored order, so D2 = x (along a), D1 = y (along b),
    D0 = z (along c), in Å.  *ub_matrix* is the source volume's (it carries
    the cell); the identity says there is no cell, and the axes are then in
    units of a, b and c, as :func:`~nebula3d.analysis.delta_pdf.compute_delta_pdf`
    gives them.  *logs* are the provenance values (see :data:`LOG_UNITS`).
    *compression*: ``None`` stores the ΔPDF without the gzip filter, ``"lzf"``
    with h5py's LZF filter, for a file only h5py reads (see
    :data:`nebula3d.io.mantid_nxs.Compression`).
    """
    bare = ub_matrix is not None and no_cell(ub_matrix)
    unit = _PER_AXIS if bare else _ANGSTROM
    dims = (
        MDDim("x", x_axis, unit[0], "General Frame", (1.0, 0.0, 0.0)),
        MDDim("y", y_axis, unit[1], "General Frame", (0.0, 1.0, 0.0)),
        MDDim("z", z_axis, unit[2], "General Frame", (0.0, 0.0, 1.0)),
    )
    write_md_histo(
        path, data, dims, content="delta_pdf", ub_matrix=ub_matrix,
        coordinate_system=COORDINATE_SYSTEM_NONE, logs=logs,
        log_units=_NO_CELL_LOG_UNITS if bare else LOG_UNITS,
        compression=compression)


class DeltaPdfUnitsError(ValueError):
    """A ΔPDF file that does not say what unit its axes are in."""


def load_delta_pdf(
    path: _PathLike,
    *,
    dtype: np.dtype | type | None = None,
    read_data: bool = True,
) -> DeltaPdfFile:
    """Read a ΔPDF file written in either layout.

    ``dtype=None`` keeps the ΔPDF's own precision (the in-memory dtype NEBULA3D
    recorded; the stored one in a legacy file).  ``read_data=False`` reads only
    the axes, cell and provenance — cheap on a multi-GB file.
    """
    import h5py

    path = Path(path)
    with h5py.File(path, "r") as f:
        if "MDHistoWorkspace" in f:
            return _load_md_histo(path, f["MDHistoWorkspace"], dtype, read_data)
        return _load_legacy(f, dtype, read_data)


def cell_from_legacy_attrs(attrs: Mapping[str, object]) -> _Cell | None:
    """``(a, b, c, α, β, γ)`` from a legacy ΔPDF file's ``lat_*`` attributes,
    or ``None`` without a/b/c; angles 90° where absent (the oldest files)."""
    return _cell(_legacy_lattice(attrs))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _cell(lattice: Mapping[str, float | None]) -> _Cell | None:
    if any(lattice.get(k) is None for k in _CELL_KEYS[:3]):
        return None
    values = (lattice.get(k) for k in _CELL_KEYS)
    return tuple(90.0 if v is None else float(v) for v in values)  # type: ignore[return-value]


def _load_md_histo(
    path: Path, root: h5py.Group, dtype: np.dtype | type | None, read_data: bool,
) -> DeltaPdfFile:
    extra = nebula3d_group(root)
    content = str(extra.attrs.get("content", "")) if extra is not None else ""
    if content and content != "delta_pdf":
        raise ValueError(f"{path.name} holds a NEBULA3D {content!r}, not a ΔPDF — "
                         "read it with nebula3d.load")
    data_grp = root["data"]
    ub = read_ub_matrix(root, extra)
    cell: tuple[float, ...] | None = read_unit_cell(root)
    bare, before = _axis_units(path, data_grp, ub)
    if cell is None and ub is not None and not bare:
        try:  # a UB Mantid could not store (left-handed): the exact copy only
            cell = direct_cell(ub)
        except np.linalg.LinAlgError:
            cell = None
    axes = [dim_centers(data_grp, d, extra) for d in ("D2", "D1", "D0")]
    logs = read_run_logs(root)
    if before:
        # An earlier version's: 2π Å for every cell, along each axis.
        axes = [a / (2.0 * np.pi) for a in axes]
        band = str(logs.get("r_band", ""))
        if band:
            try:
                logs["r_band"] = ",".join(
                    f"{float(v) / (2.0 * np.pi):.12g}" for v in band.split(","))
            except ValueError:  # damaged: no numbers to bring to these units
                del logs["r_band"]
    return DeltaPdfFile(
        data=(read_signal(data_grp, resolve_dtype(dtype, extra)) if read_data
              else None),
        x_axis=axes[0],
        y_axis=axes[1],
        z_axis=axes[2],
        lattice=(dict(zip(_CELL_KEYS, cell)) if cell is not None and not bare
                 else dict.fromkeys(_CELL_KEYS)),
        ub_matrix=np.eye(3) if bare else ub,
        logs=logs,
        shape=tuple(int(n) for n in data_grp["signal"].shape),
        units=("a", "b", "c") if bare else ("Å", "Å", "Å"),
    )


def _axis_units(path: Path, data_grp: h5py.Group, ub: NDArray[np.float64] | None
                ) -> tuple[bool, bool]:
    """Whether the axes are in units of a, b, c, and whether an earlier version
    wrote them as 2π times that and called it Angstrom.

    The axes' units and the UB (the identity: no unit cell) have to agree.  An
    axis without a unit takes what the others say; :class:`DeltaPdfUnitsError` where
    nothing says it, or they contradict one another: a wrong guess is wrong by 2π.
    With a cell, an axis whose unit is missing or not one of these is in Å, as
    it always was.
    """
    said = [data_grp[d].attrs.get("units") for d in ("D2", "D1", "D0")]
    units = ["" if u is None else _text(u).strip() for u in said]
    none = ub is not None and no_cell(ub)
    per_axis = [u == own for u, own in zip(units, _PER_AXIS)]
    angstrom = [u.lower() in _ANGSTROM_NAMES for u in units]
    if any(per_axis) and all(p or not u for p, u in zip(per_axis, units)) and (none or ub is None):
        return True, False
    if none and any(angstrom) and all(a or not u for a, u in zip(angstrom, units)):
        return True, True
    if none or any(u in _PER_AXIS for u in units):
        shown = ", ".join(repr(u) if u else "none" for u in units)
        cell = ("the file gives no UB" if ub is None else
                "the file records no unit cell" if none else "the file records a unit cell")
        raise DeltaPdfUnitsError(
            f"{path.name}: the units of its x, y and z axes ({shown}) do not say whether they "
            f"are in Å or in units of a, b and c, and {cell}. Compute the ΔPDF again.")
    return False, False


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _load_legacy(
    f: h5py.File, dtype: np.dtype | type | None, read_data: bool,
) -> DeltaPdfFile:
    attrs = f.attrs
    logs: dict[str, float | str] = {}
    for key, value in attrs.items():
        if key in _LEGACY_CELL_ATTRS:
            continue
        if isinstance(value, bytes | str):
            logs[key] = value.decode() if isinstance(value, bytes) else value
        elif np.ndim(value) == 0:
            logs[key] = float(value)
    return DeltaPdfFile(
        data=np.asarray(f["data"][()], dtype=dtype) if read_data else None,
        x_axis=np.asarray(f["x_axis"][()], dtype=np.float64),
        y_axis=np.asarray(f["y_axis"][()], dtype=np.float64),
        z_axis=np.asarray(f["z_axis"][()], dtype=np.float64),
        lattice=_legacy_lattice(attrs),
        logs=logs,
        shape=tuple(int(n) for n in f["data"].shape),
    )


def _legacy_lattice(attrs: Mapping[str, object]) -> dict[str, float | None]:
    return {k: (float(attrs[a]) if a in attrs else None)  # type: ignore[arg-type]
            for k, a in zip(_CELL_KEYS, _LEGACY_CELL_ATTRS)}
