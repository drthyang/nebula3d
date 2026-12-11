# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The shell test's cell medians read their values sorted by key, then by
value (``ring_isotropy._sorted_by_key``): ``val[np.lexsort((val, key))]``.

Natively the sort is two stable radix sorts (the values as float64, then the
keys in that order), lexsort's own two passes; low-memory mode keeps the
lexsort. Either way, and on threads by key ranges, the result must be the
lexsort's to the bit: the same values in the same order, so a -0.0 and a +0.0
of one cell keep their places, and so does every NaN's payload. Held here on
adversarial float32 values (ties, signed zeros, infinities, NaNs, subnormals,
the extremes) and keys (ties, one key, keys past 16 bits, empty and
one-element arrays).
"""

from __future__ import annotations

from functools import cache
from typing import Any

import numpy as np
import pytest

from nebula3d.preprocessing import ring_isotropy as ri
from nebula3d.utils.sorting import stable_argsort_float64

#: Widening a signalling NaN to float64 raises the invalid flag; the stage's
#: values are finite, the tests' are not.
pytestmark = pytest.mark.filterwarnings("ignore:invalid value encountered in cast:RuntimeWarning")

F32 = np.finfo(np.float32)
#: float32 NaNs with other payloads and signs, quiet and signalling.
NANS = np.array([0x7FC0_0000, 0xFFC0_0000, 0x7F80_0001, 0x7FBF_FFFF, 0xFFFF_FFFF],
                dtype=np.uint32).view(np.float32)
SPECIALS = np.concatenate([
    np.array([0.0, -0.0, np.inf, -np.inf, F32.max, -F32.max, F32.tiny, -F32.tiny,
              F32.smallest_subnormal, -F32.smallest_subnormal, 1.0, -1.0, 0.5, -0.5],
             dtype=np.float32),
    NANS,
])


def _reference(key: np.ndarray, val: np.ndarray) -> np.ndarray:
    return val[np.lexsort((val, key))]


def _same_bits(got: np.ndarray, want: np.ndarray) -> None:
    assert got.dtype == want.dtype == np.float32
    assert got.shape == want.shape
    assert got.tobytes() == want.tobytes()


@cache
def _cases() -> dict[str, tuple[np.ndarray, np.ndarray]]:
    rng = np.random.default_rng(52_861)
    n = 6_007

    def vals(kind: str, size: int = n) -> np.ndarray:
        if kind == "specials":
            return rng.choice(SPECIALS, size)
        if kind == "zeros":
            return rng.choice(np.array([0.0, -0.0], dtype=np.float32), size)
        if kind == "few":
            return rng.choice(np.array([-2.5, -0.0, 0.0, 1.0, 3.25], dtype=np.float32), size)
        return rng.normal(0.0, 1.0, size).astype(np.float32)

    def keys(kind: str, size: int = n) -> np.ndarray:
        if kind == "one":
            return np.full(size, 7, dtype=np.int32)
        if kind == "wide":    # past 16 bits: the keys' sort falls back to numpy's
            return rng.integers(0, 300_000, size).astype(np.int32)
        if kind == "top":
            return rng.choice(np.array([0, 65_535], dtype=np.int32), size)
        return rng.integers(0, 40, size).astype(np.int32)

    cases = {f"{v} values, {k} keys": (keys(k), vals(v))
             for v in ("specials", "zeros", "few", "normal")
             for k in ("one", "wide", "top", "small")}
    cases["empty"] = (np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float32))
    cases["one"] = (np.array([3], dtype=np.int32), np.array([-0.0], dtype=np.float32))
    cases["two equal"] = (np.array([3, 3], dtype=np.int32), np.array([0.0, -0.0], dtype=np.float32))
    cases["two reversed"] = (np.array([4, 1], dtype=np.int32),
                             np.array([1.0, 2.0], dtype=np.float32))
    cases["sorted by value, keys reversed"] = (np.repeat(np.arange(60, dtype=np.int32)[::-1], 100),
                                               np.sort(vals("specials", 6_000)))
    return cases


@pytest.mark.parametrize("lean", [False, True], ids=["native", "low-memory"])
@pytest.mark.parametrize("name", sorted(_cases()))
def test_the_order_is_the_lexsorts(name: str, lean: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    key, val = _cases()[name]
    if lean:
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    else:
        monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)
    _same_bits(ri._by_key_then_value(key, val), _reference(key, val))


@pytest.mark.parametrize("name", sorted(_cases()))
def test_the_float64_copy_sorts_as_the_float32_values(name: str) -> None:
    _key, val = _cases()[name]
    got = stable_argsort_float64(val.astype(np.float64))
    want = np.argsort(val, kind="stable")
    assert got.dtype == want.dtype and np.array_equal(got, want)


@cache
def _large() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Past the size the threads take: about the cells and bins of one call."""
    rng = np.random.default_rng(77_120)
    n, n_keys = 1_200_011, 9_000
    key = rng.integers(0, n_keys, n).astype(np.int32)
    val = rng.choice(np.concatenate([SPECIALS, rng.normal(0, 1, 64).astype(np.float32)]), n)
    return key, val, np.bincount(key, minlength=n_keys).astype(np.int64)


@pytest.mark.parametrize("workers", [1, 2, 3, 8])
def test_threads_join_the_same_order(workers: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)
    key, val, count = _large()
    _same_bits(ri._sorted_by_key(key, val, count, workers), _reference(key, val))


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    for name in ("stable_argsort_float64", "stable_argsort_small"):
        real = getattr(ri, name)

        def spy(*a: Any, _real: Any = real, _name: str = name) -> Any:
            calls.append(_name)
            return _real(*a)
        monkeypatch.setattr(ri, name, spy)
    return calls


def test_natively_the_radix_sorts_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)
    calls = _counting(monkeypatch)
    key, val = _cases()["normal values, small keys"]
    ri._sorted_by_key(key, val, np.bincount(key).astype(np.int64), 1)
    assert calls == ["stable_argsort_float64", "stable_argsort_small"]


def test_low_memory_mode_keeps_the_lexsort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    calls = _counting(monkeypatch)
    key, val = _cases()["normal values, small keys"]
    _same_bits(ri._sorted_by_key(key, val, np.bincount(key).astype(np.int64), 1),
               _reference(key, val))
    assert calls == []
