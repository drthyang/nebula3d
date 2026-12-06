# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Distances on cells whose axes are not orthogonal.

The lattice's axes meet at right angles in a cubic, tetragonal or orthorhombic
cell only.  On a hexagonal (γ = 120°) or monoclinic (β ≠ 90°) one a length is
``|Q|² = hᵀ·G*·h`` with the reciprocal metric ``G* = UBᵀ·UB``, and
``|r|² = uᵀ·G·u`` with the direct metric.  Each test here takes a quantity
that used the orthogonal form and pins it on such a cell; on an orthogonal
cell the result stays bit for bit what it was.
"""

from __future__ import annotations

import numpy as np
import pytest

from nebula3d.analysis.bragg_qa import refill_test
from nebula3d.core import HKLVolume
from nebula3d.utils import ub_from_lattice

# a = b ≠ c, γ = 120°; and the same lengths with β = 120° (b unique).
HEXAGONAL = (4.5, 4.5, 4.0, 90.0, 90.0, 120.0)
MONOCLINIC = (4.5, 4.0, 4.5, 90.0, 120.0, 90.0)
ORTHORHOMBIC = (4.5, 4.2, 4.0, 90.0, 90.0, 90.0)

N = 41


def _noise_volume(cell: tuple[float, ...], seed: int = 3) -> HKLVolume:
    """A flat level with noise on −2…2 r.l.u. (0.1 r.l.u. voxels) of *cell*."""
    rng = np.random.default_rng(seed)
    data = 1.0 + 0.05 * rng.standard_normal((N, N, N))
    return HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2),
                                 sigma=np.full((N, N, N), 0.05),
                                 ub_matrix=ub_from_lattice(*cell))


def _ball(centre: tuple[int, int, int], r: float) -> np.ndarray:
    i, j, k = np.ogrid[:N, :N, :N]
    return ((i - centre[0]) ** 2 + (j - centre[1]) ** 2 + (k - centre[2]) ** 2) <= r * r


def _holes() -> np.ndarray:
    punched = np.zeros((N, N, N), dtype=bool)
    for c in ((10, 8, 10), (10, 8, 30), (30, 8, 10), (30, 8, 30), (20, 8, 20)):
        punched |= _ball(c, 3)
    return punched


# ---------------------------------------------------------------------------
# refill_test: the ΔPDF error's |r| bands
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC], ids=["hexagonal", "monoclinic"])
def test_refill_bands_reach_the_longest_vector_of_an_oblique_cell(cell):
    """The ΔPDF grid spans ±5 cells along each axis.  With a = 4.5 Å at 120°
    to the other 4.5 Å axis its longest vector lies along their difference:
    |5a − 5b| = 5·√3·4.5 = 39.0 Å in the plane, 43.0 Å with the third axis's
    20 Å, so the 40–80 Å band holds voxels.  Taking the axes as orthogonal
    gives 37.6 Å at most and leaves the band empty."""
    out = refill_test(_noise_volume(cell), _holes(), shift=(0, 12, 0), method="laplace")
    assert np.isfinite(out["pdf_error"]["40-80"]["rms"])


def test_refill_bands_on_an_orthogonal_cell_end_where_they_did():
    # 5·√(4.5² + 4.2² + 4.0²) = 36.7 Å: nothing past 40 Å
    out = refill_test(_noise_volume(ORTHORHOMBIC), _holes(), shift=(0, 12, 0), method="laplace")
    assert np.isnan(out["pdf_error"]["40-80"]["rms"])
    assert np.isfinite(out["pdf_error"]["20-40"]["rms"])
