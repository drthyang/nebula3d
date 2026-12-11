# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""numpy routines on a few values, without numpy's wrappers.

The punch calls some numpy routines hundreds of thousands of times on three
values or a small window, where the Python wrapper around the arithmetic costs
more than the arithmetic.  The helpers here do the same arithmetic on the same
operands in the same order, so their result is numpy's to the bit
(``tests/test_lean.py`` holds each to the numpy routine on adversarial inputs:
signed zeros, NaN, infinities, subnormals, both precisions).  For anything
outside their narrow case they call the numpy routine itself.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import NDArray


def cross3(a: NDArray[Any], b: NDArray[Any]) -> NDArray[Any]:
    """``np.cross(a, b)`` for two float64 3-vectors (1-D arrays of 3).

    numpy computes each component as two products, each rounded, then their
    difference (``a1·b2 − a2·b1``, ``a2·b0 − a0·b2``, ``a0·b1 − a1·b0``, by
    separate ufunc calls, so nothing is fused); the same three expressions in
    Python floats round the same way.  Any other input goes to ``np.cross``.
    Where numpy would warn (an overflow, ∞ − ∞) the values are the same and
    no warning is raised.
    """
    if not (type(a) is np.ndarray and type(b) is np.ndarray
            and a.dtype == np.float64 and b.dtype == np.float64
            and a.shape == (3,) and b.shape == (3,)):
        return np.cross(a, b)
    a0, a1, a2 = float(a[0]), float(a[1]), float(a[2])
    b0, b1, b2 = float(b[0]), float(b[1]), float(b[2])
    return np.array([a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0])
