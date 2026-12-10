# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Stable sorts that return numpy's own permutation, in less time.

A stable sort's permutation is unique: the keys put the elements in order and
equal keys keep their original order, so every correct stable sort of the same
keys under the same ordering returns the same indices.  The helpers here sort
keys that order exactly as the caller's do, by a stable sort numpy runs faster,
so their result is the caller's ``np.argsort(key, kind="stable")``, index for
index (``tests/test_sorting.py`` checks it bit for bit on adversarial keys).

numpy sorts integers of at most 16 bits stably by radix (two counting passes,
time linear in the length) and wider integers by timsort (``n log n``
comparisons).  A |Q| shell index has a few hundred values, so it fits a uint16
and is sorted by radix there.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

#: The largest value a uint16 holds.
_U16_MAX = 0xFFFF


def as_uint16_key(key: ArrayLike) -> NDArray[Any]:
    """*key* as uint16 when that keeps every value: an integer array whose
    values all lie in [0, 65 535].  Otherwise *key* as given (an empty array,
    a key with a value outside that range, any other dtype).

    The cast keeps each value, so it keeps the order of any two keys and the
    ties between them: a stable sort of the result is the stable sort of *key*.
    Integers of at most 16 bits are returned as they are (numpy sorts them by
    radix already).
    """
    k = np.asarray(key)
    if k.size == 0 or not np.issubdtype(k.dtype, np.integer) or k.dtype.itemsize <= 2:
        return k
    if int(k.min()) < 0 or int(k.max()) > _U16_MAX:
        return k
    return k.astype(np.uint16)


def stable_argsort_small(key: ArrayLike) -> NDArray[np.intp]:
    """``np.argsort(key, kind="stable")`` along the last axis, for an integer
    *key*.

    When every value lies in [0, 65 535] (:func:`as_uint16_key`), the key is
    sorted as uint16, which numpy sorts by radix; otherwise numpy's stable sort
    of *key* as given.  Either way the permutation is that call's.
    """
    return np.argsort(as_uint16_key(key), kind="stable")


#: The sign bit of a float64's bit pattern.
_SIGN = np.uint64(1 << 63)
#: Every NaN's key: after every number's, and the same for all of them.
_NAN_KEY = np.uint64(0xFFFF_FFFF_FFFF_FFFF)


def float64_order_key(values: ArrayLike) -> NDArray[np.uint64]:
    """An unsigned integer per float64 value that orders as numpy's sort
    orders the values.

    numpy's sort compares floats by ``a < b`` with NaN after every number, so
    −0.0 and +0.0 are equal and so are any two NaNs.  The key is the value's
    bit pattern with the sign bit set when the sign is +, and every bit
    flipped when it is − (a larger magnitude then gives a smaller key); −0.0
    takes +0.0's key and every NaN the largest key.  So ``key(a) < key(b)``
    exactly when numpy puts ``a`` before ``b``, and ``key(a) == key(b)`` exactly
    when it holds them equal.
    """
    v = np.ascontiguousarray(values, dtype=np.float64)
    bits = v.view(np.uint64)
    key = np.where(bits >= _SIGN, ~bits, bits | _SIGN)
    key[v == 0.0] = _SIGN           # −0.0 sorts with +0.0
    key[np.isnan(v)] = _NAN_KEY     # every NaN last, all equal
    return key


def stable_argsort_float64(values: ArrayLike) -> NDArray[np.intp]:
    """``np.argsort(values, kind="stable")`` for a 1-D float64 array.

    The values' keys (:func:`float64_order_key`) are sorted by four stable
    radix passes over their 16-bit digits, the least significant first: after
    the pass over digit ``j`` the order is stable in digits ``j`` down to 0, so
    after the fourth it is the stable sort of the whole key, which is numpy's
    stable sort of the values.  Anything but a 1-D float64 array is sorted by
    ``np.argsort(values, kind="stable")`` itself.
    """
    v = np.asarray(values)
    if v.dtype != np.float64 or v.ndim != 1 or v.size < 2:
        return np.argsort(v, kind="stable")
    key = float64_order_key(v)
    order = np.argsort(key.astype(np.uint16), kind="stable")   # the lowest 16 bits
    for shift in (16, 32, 48):
        digit = (key[order] >> np.uint64(shift)).astype(np.uint16)
        order = order[np.argsort(digit, kind="stable")]
    return order
