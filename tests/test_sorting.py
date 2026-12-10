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

from nebula3d.utils.sorting import (
    as_uint16_key,
    float64_order_key,
    stable_argsort_float64,
    stable_argsort_small,
)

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


# --- float64: the values' stable order by radix passes over their keys -------

_NAN_BITS = [0x7FF8_0000_0000_0000, 0xFFF8_0000_0000_0000, 0x7FF0_0000_0000_0001,
             0xFFF0_0000_0000_0001, 0x7FFF_FFFF_FFFF_FFFF, 0xFFFF_FFFF_FFFF_FFFF,
             0x7FF4_0000_DEAD_BEEF]
NANS = np.array(_NAN_BITS, dtype=np.uint64).view(np.float64)
TINY = np.finfo(np.float64).smallest_subnormal
NORMAL = np.finfo(np.float64).tiny
BIG = np.finfo(np.float64).max
SPECIALS = np.concatenate([
    [0.0, -0.0, np.inf, -np.inf, TINY, -TINY, 2 * TINY, -2 * TINY, NORMAL, -NORMAL,
     np.nextafter(NORMAL, 0.0), -np.nextafter(NORMAL, 0.0), BIG, -BIG, 1.0, -1.0,
     np.nextafter(1.0, 2.0), np.nextafter(1.0, 0.0), -np.nextafter(1.0, 2.0),
     -np.nextafter(1.0, 0.0), 0.5, -0.5, 2.0, -2.0, 1e-300, -1e-300, 1e300, -1e300],
    NANS,
])


def _float_eq(got: np.ndarray, values: np.ndarray) -> None:
    want = np.argsort(values, kind="stable")
    assert got.dtype == want.dtype == np.intp
    assert np.array_equal(got, want)


def _digit_patterns(j: int) -> np.ndarray:
    """Values whose keys differ only in 16-bit digit ``j`` (with ties): each
    radix pass has to order them on its own."""
    rng = np.random.default_rng(31_007 + j)
    base = np.uint64(0x4010_2030_4050_6070)
    d = rng.integers(0, 4, 600).astype(np.uint64) << np.uint64(16 * j)
    bits = (base & ~(np.uint64(0xFFFF) << np.uint64(16 * j))) | d
    v = bits.view(np.float64).copy()
    v[::3] *= -1.0
    return v


@cache
def _float_cases() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(64_811)
    n = 4_001
    alternating = np.tile([0.0, -0.0], n // 2)
    cases = {
        "empty": np.zeros(0),
        "one": np.array([1.5]),
        "one NaN": np.array([np.nan]),
        "+0 then -0": np.array([0.0, -0.0]),
        "-0 then +0": np.array([-0.0, 0.0]),
        "all +0": np.zeros(n),
        "all -0": np.full(n, -0.0),
        "alternating signed zeros": alternating,
        "signed zeros among numbers":
            np.concatenate([alternating[:200], [1.0, -1.0, TINY, -TINY]] * 9),
        "NaNs of every payload and sign": np.tile(NANS, 50),
        "NaNs among numbers": np.concatenate([NANS, [3.0, -3.0, 0.0, -0.0], NANS[::-1]] * 30),
        "the specials": SPECIALS.copy(),
        "the specials, repeated and shuffled": rng.permutation(np.tile(SPECIALS, 40)),
        "the specials, reversed": SPECIALS[::-1].copy(),
        "sorted": np.sort(rng.normal(size=n)),
        "reversed": np.sort(rng.normal(size=n))[::-1].copy(),
        "all equal": np.full(n, 2.75),
        "few values, many ties": rng.integers(-2, 3, n).astype(np.float64),
        "rounded, many ties": np.round(rng.normal(size=n), 1),
        "float32 values": rng.normal(size=n).astype(np.float32).astype(np.float64),
        "negatives only": -rng.exponential(size=n),
        "positives only": rng.exponential(size=n),
        "ulp neighbours of 0 and 1": np.concatenate([
            np.nextafter(np.zeros(20), 1.0), -np.nextafter(np.zeros(20), 1.0),
            np.nextafter(np.ones(20), 2.0), np.nextafter(np.ones(20), 0.0), [0.0, -0.0, 1.0] * 7]),
        "subnormals": rng.permutation(np.concatenate([
            np.arange(1, 400) * TINY, -np.arange(1, 400) * TINY, [0.0, -0.0] * 50])),
        "large, ties and specials": np.where(rng.random(300_007) < 0.01,
                                             rng.choice(SPECIALS, 300_007),
                                             np.round(rng.normal(size=300_007), 2)),
    }
    for j in range(4):
        cases[f"keys differing in digit {j} only"] = _digit_patterns(j)
    return cases


@pytest.mark.parametrize("name", list(_float_cases()))
def test_the_float_permutation_is_numpys_stable_sort(name):
    values = _float_cases()[name]
    _float_eq(stable_argsort_float64(values), values)


def _generated(i: int) -> np.ndarray:
    """One of many generated arrays: random bits (NaNs of any payload,
    infinities, subnormals), small integers with signed zeros, rounded normals,
    float32 values, each with specials dropped in at random."""
    rng = np.random.default_rng(1_000_003 + 7 * i)
    size = int(rng.choice([0, 1, 2, 3, 5, 17, int(rng.integers(4, 3_000))]))
    kind = i % 5
    if kind == 0:
        v = rng.integers(0, 2**64, size, dtype=np.uint64).view(np.float64)
    elif kind == 1:
        v = rng.integers(-3, 4, size).astype(np.float64)
        v[rng.random(size) < 0.3] = -0.0
    elif kind == 2:
        scale = 10.0 ** rng.integers(-3, 4)
        v = np.round(rng.normal(scale=scale, size=size), int(rng.integers(0, 3)))
    elif kind == 3:
        v = rng.normal(size=size).astype(np.float32).astype(np.float64)
    else:
        v = rng.choice(SPECIALS, size) if size else np.zeros(0)
    v = np.array(v, dtype=np.float64)
    if size:
        drop = rng.random(size) < 0.05
        v[drop] = rng.choice(SPECIALS, int(drop.sum()))
    return v


@pytest.mark.parametrize("chunk", range(10))
def test_the_float_permutation_on_generated_arrays(chunk):
    for i in range(chunk * 200, (chunk + 1) * 200):
        values = _generated(i)
        _float_eq(stable_argsort_float64(values), values)


def test_the_key_orders_as_numpys_sort():
    # numpy's order of the specials, NaNs last; keys must rise with it and tie exactly where
    # numpy's comparison ties (±0, any two NaNs).
    v = SPECIALS[np.argsort(SPECIALS, kind="stable")]
    key = float64_order_key(v)
    for a, b, ka, kb in zip(v[:-1], v[1:], key[:-1], key[1:]):
        equal = (a == b) or (np.isnan(a) and np.isnan(b))
        assert (ka == kb) if equal else (ka < kb), (a, b)


@pytest.mark.parametrize("values", [
    np.array([1.0, -0.0, 0.0], dtype=np.float32),
    np.array([[3.0, 1.0], [0.0, -0.0]]),
    np.array([3, 1, 2]),
    [2.0, -0.0, 0.0, np.nan],
])
def test_anything_but_1d_float64_is_numpys_sort(values):
    _float_eq(stable_argsort_float64(values), np.asarray(values))
