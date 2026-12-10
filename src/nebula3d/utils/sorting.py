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
