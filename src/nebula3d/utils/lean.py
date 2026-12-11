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

from math import isfinite as _finite
from typing import Any

import numpy as np
from numpy.typing import NDArray


def cross3(a: NDArray[Any], b: NDArray[Any]) -> NDArray[Any]:
    """``np.cross(a, b)`` for two float64 3-vectors (1-D arrays of 3).

    numpy computes each component as two products, each rounded, then their
    difference (``a1·b2 − a2·b1``, ``a2·b0 − a0·b2``, ``a0·b1 − a1·b0``, by
    separate ufunc calls, so nothing is fused); the same three expressions in
    Python floats round the same way.

    When a component is not finite (a NaN or an infinity among the inputs, or
    a product that overflows) the result is ``np.cross``'s own: which NaN's
    bits a product carries depends on the order in which the compiled code
    takes its operands (a C compiler may swap them, the product of two numbers
    being the same either way), so only numpy's loop gives numpy's NaN.  With
    every component finite, every product and difference was of finite
    numbers, which do not depend on that order.  Any other input goes to
    ``np.cross`` too.
    """
    if not (type(a) is np.ndarray and type(b) is np.ndarray
            and a.dtype == np.float64 and b.dtype == np.float64
            and a.shape == (3,) and b.shape == (3,)):
        return np.cross(a, b)
    a0, a1, a2 = float(a[0]), float(a[1]), float(a[2])
    b0, b1, b2 = float(b[0]), float(b[1]), float(b[2])
    c0, c1, c2 = a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0
    if not (_finite(c0) and _finite(c1) and _finite(c2)):
        return np.cross(a, b)
    return np.array([c0, c1, c2])


#: The sum ``np.mean`` takes (``numpy._core._methods.umr_sum``).
_SUM = np.add.reduce


def median_1d(values: NDArray[Any]) -> np.floating[Any]:
    """``np.median(values)`` for a 1-D float64 or float32 array, without its
    wrappers.

    ``np.median`` partitions a copy of the values at ``kth = [n//2 − 1, n//2,
    −1]`` (``n`` even) or ``[n//2, −1]`` (odd), the ``−1`` because a NaN sorts
    last; takes ``np.mean`` of the middle one or two: their sum by
    ``np.add.reduce`` (which starts from +0.0, so a −0.0 middle gives +0.0),
    divided by their count as an ``np.intp`` and cast back to the dtype; and
    returns the last value instead when it is a NaN.  The same calls, on the
    same values, in the same order.  Any other input goes to ``np.median``.
    """
    a = values
    if not (type(a) is np.ndarray and a.ndim == 1 and a.size > 0
            and (a.dtype == np.float64 or a.dtype == np.float32)):
        return np.median(a)
    n = a.size
    h = n // 2
    part = a.copy()   # np.partition(a, kth, axis=None) partitions a.flatten(), a copy
    if n % 2:
        part.partition([h, -1])
        mid = part[h:h + 1]
    else:
        part.partition([h - 1, h, -1])
        mid = part[h - 1:h + 1]
    total = _SUM(mid, axis=0)
    mean = total.dtype.type(total / np.intp(mid.size))
    last = part[-1]
    return last if last != last else mean   # a NaN: np.median returns the one sorted last
