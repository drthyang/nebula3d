# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The units of a ΔPDF's three axes, for the labels of the example scripts.

Å when the volume records a unit cell.  Without one (its UB is the identity)
the axes count cells: x in units of a, y of b, z of c.
"""
from __future__ import annotations

from typing import NamedTuple

import numpy as np

from nebula3d.utils import no_cell


class AxisUnits(NamedTuple):
    x: str
    y: str
    z: str
    #: A default given in Å (a radius, a view's half-width) times this is the
    #: same place without a cell, where 1 cell used to be drawn as 2π Å.
    per_angstrom: float
    #: The unit of a distance |r|, which takes a = b = c without a cell.
    r: str
    #: The unit of the cell lengths in a printed line.
    cell: str


def axis_units(ub_matrix) -> AxisUnits:
    """The units for a volume's or a ΔPDF's *ub_matrix* (None: a file that
    records none, which is in Å as it says)."""
    if ub_matrix is None or not no_cell(ub_matrix):
        return AxisUnits("Å", "Å", "Å", 1.0, "Å", "Å")
    print("  no unit cell in this file: distances are in units of a, b, c, not Å", flush=True)
    return AxisUnits("a", "b", "c", 1.0 / (2.0 * np.pi), "a, taking a = b = c", "(no cell)")


def pdf_units(pdf) -> AxisUnits:
    """The units of a loaded ΔPDF file, which names them itself."""
    return axis_units(np.eye(3) if tuple(pdf.units) == ("a", "b", "c") else None)
