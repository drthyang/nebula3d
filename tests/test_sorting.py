"""The stable-sort helpers return numpy's own permutation, index for index.

``nebula3d.utils.sorting`` replaces ``np.argsort(key, kind="stable")`` calls in
the pipeline on the grounds that a stable sort's permutation is unique. These
tests hold each helper to the numpy call it replaces on adversarial keys: ties
everywhere, sorted and reversed runs, the extremes of the range, empty and
single-element arrays, and every integer width.
"""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest

from nebula3d.utils.sorting import as_uint16_key, stable_argsort_small

INT_DTYPES = [np.int8, np.uint8, np.int16, np.uint16, np.int32, np.uint32, np.int64, np.uint64]


def _same_permutation(got: np.ndarray, key: np.ndarray) -> None:
    want = np.argsort(key, kind="stable")
    assert got.dtype == want.dtype == np.intp
    assert got.shape == want.shape
    assert np.array_equal(got, want)


@cache
def _small_keys() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(90_417)
    n = 5_003
    return {
        "empty": np.zeros(0, dtype=np.int64),
        "one": np.array([7]),
        "two equal": np.array([3, 3]),
        "two reversed": np.array([4, 1]),
        "all equal": np.full(n, 11),
        "all zero": np.zeros(n, dtype=np.int64),
        "all at the top": np.full(n, 65_535),
        "sorted": np.arange(n),
        "reversed": np.arange(n)[::-1].copy(),
        "sorted with ties": np.repeat(np.arange(50), 101),
        "reversed with ties": np.repeat(np.arange(50), 101)[::-1].copy(),
        "alternating": np.tile([5, 2], n // 2),
        "zigzag": np.concatenate([np.arange(100), np.arange(100)[::-1]] * 20),
        "extremes": np.tile([65_535, 0, 65_535, 1, 0], 777),
        "few values, many ties": rng.integers(0, 5, n),
        "the shell range": rng.integers(0, 400, n),
        "the full uint16 range": rng.integers(0, 65_536, n),
        "top byte only": rng.integers(0, 256, n) << 8,
        "low byte only, high set": rng.integers(0, 256, n) | 0xFF00,
        "sorted runs": np.concatenate([np.sort(rng.integers(0, 300, 400)) for _ in range(12)]),
        "large, many ties": rng.integers(0, 600, 2_000_003),
    }


@pytest.mark.parametrize("dtype", INT_DTYPES, ids=lambda d: np.dtype(d).name)
@pytest.mark.parametrize("name", list(_small_keys()))
def test_the_permutation_is_numpys_stable_sort(name, dtype):
    raw = _small_keys()[name]
    info = np.iinfo(dtype)
    if raw.size and (raw.min() < info.min or raw.max() > info.max):
        pytest.skip("the key does not fit this dtype")
    key = raw.astype(dtype)
    _same_permutation(stable_argsort_small(key), key)


@pytest.mark.parametrize("dtype", [np.int32, np.int64, np.uint32, np.uint64])
def test_a_key_that_fits_is_sorted_as_uint16(dtype):
    key = np.array([0, 65_535, 3, 3, 2], dtype=dtype)
    narrow = as_uint16_key(key)
    assert narrow.dtype == np.uint16
    assert np.array_equal(narrow.astype(np.int64), key.astype(np.int64))


@pytest.mark.parametrize("dtype", [np.int8, np.uint8, np.int16, np.uint16])
def test_a_narrow_key_is_left_as_it_is(dtype):
    key = np.array([0, 5, 3, 3, 2], dtype=dtype)
    assert as_uint16_key(key) is key


@pytest.mark.parametrize("values, dtype", [
    ([0, 65_536, 3], np.int32),       # one past the top
    ([0, 65_536, 3], np.uint32),
    ([0, -1, 3], np.int32),            # below zero
    ([0, -1, 3], np.int64),
    ([2**40, 1, 1], np.int64),
    ([2**63, 0], np.uint64),
])
def test_a_key_outside_the_range_falls_back_to_numpys_sort(values, dtype):
    key = np.array(values, dtype=dtype)
    assert as_uint16_key(key) is key
    _same_permutation(stable_argsort_small(key), key)


@pytest.mark.parametrize("dtype", [np.int32, np.int64])
def test_a_key_outside_the_range_with_ties(dtype):
    rng = np.random.default_rng(71_239)
    key = rng.integers(-3, 3, 10_001).astype(dtype)
    key[::97] = 70_000
    assert as_uint16_key(key) is key
    _same_permutation(stable_argsort_small(key), key)


@pytest.mark.parametrize("key", [
    np.array([1.0, 0.0, 1.0]), np.array([True, False, True]), np.zeros(0, dtype=np.int32),
])
def test_other_dtypes_and_empty_keys_pass_through(key):
    assert as_uint16_key(key) is key
    _same_permutation(stable_argsort_small(key), key)


def test_a_list_is_taken_as_an_array():
    _same_permutation(stable_argsort_small([3, 1, 3, 0]), np.array([3, 1, 3, 0]))


def test_two_dimensional_keys_are_sorted_along_the_last_axis():
    rng = np.random.default_rng(55_801)
    key = rng.integers(0, 9, (13, 211)).astype(np.int32)
    _same_permutation(stable_argsort_small(key), key)
