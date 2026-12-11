# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""``nebula3d.utils.lean``: numpy's routines on a few values, held to numpy
bit for bit (the dtype, the shape and every byte of the result) on adversarial
inputs: signed zeros, NaNs of either sign and other payloads, infinities,
subnormals, the largest and smallest numbers, ties, in float64 and float32.
numpy warns where its arithmetic overflows or is invalid (∞ − ∞); the
references here are numpy's own calls, so the warnings are switched off.

Which NaN's bits a product carries can depend on the order in which compiled
code takes its operands; on Linux x86 CPython's and numpy's differ for some
NaN inputs.  So ``cross3`` hands every case with a component that is not
finite to ``np.cross``, which is checked here, and the comparisons on special
vectors hold on every platform."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from fractions import Fraction

import numpy as np
import pytest

from nebula3d.utils.lean import cross3, median_1d

_NAN_PAYLOAD = np.array([0x7FF8_0000_0000_1234], dtype=np.uint64).view(np.float64)[0]
_NEG_NAN = np.array([0xFFF8_0000_0000_0000], dtype=np.uint64).view(np.float64)[0]
SPECIAL64 = np.array([0.0, -0.0, 1.0, -1.0, 0.5, -3.0, np.inf, -np.inf, np.nan, _NAN_PAYLOAD,
                      _NEG_NAN, 5e-324, -5e-324, 2.2250738585072014e-308, 1.7976931348623157e308,
                      -1.7976931348623157e308, 1e-160, 1e160, 1.0 + 2.0 ** -52, 3.0],
                     dtype=np.float64)


@pytest.fixture(autouse=True)
def _quiet() -> Iterator[None]:
    with np.errstate(all="ignore"):
        yield


def _same(got: np.ndarray, want: np.ndarray) -> bool:
    return (type(got) is type(want) and got.dtype == want.dtype and got.shape == want.shape
            and got.tobytes() == want.tobytes())


def _vectors(rng: np.random.Generator, n: int) -> np.ndarray:
    """*n* 3-vectors: specials, random numbers of every scale, and mixes."""
    special = rng.choice(SPECIAL64, size=(n, 3))
    normal = rng.normal(size=(n, 3)) * 10.0 ** rng.integers(-300, 300, size=(n, 3))
    pick = rng.random((n, 3)) < 0.5
    return np.where(pick, special, normal)


def test_cross3_is_np_cross_on_every_pair_of_special_vectors() -> None:
    small = SPECIAL64[[0, 1, 2, 3, 6, 8, 10, 11]]
    vecs = [np.array(v) for v in itertools.product(small, repeat=3)]
    rng = np.random.default_rng(11)
    for i in rng.choice(len(vecs), size=(4000, 2)):
        a, b = vecs[i[0]], vecs[i[1]]
        assert _same(cross3(a, b), np.cross(a, b)), (a, b)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_cross3_is_np_cross_on_random_and_special_vectors(seed: int) -> None:
    rng = np.random.default_rng(seed)
    a, b = _vectors(rng, 20000), _vectors(rng, 20000)
    for x, y in zip(a, b):
        x, y = np.ascontiguousarray(x), np.ascontiguousarray(y)
        assert _same(cross3(x, y), np.cross(x, y)), (x, y)


def test_cross3_keeps_the_sign_of_zero_components() -> None:
    # 0·0 − 0·0 = +0, (−0)·1 − 0·0 = −0 − 0 = −0, and so on: numpy's signs
    for a in ([0.0, -0.0, 1.0], [-0.0, -0.0, -0.0], [1.0, 0.0, 0.0], [-1.0, 0.0, -0.0]):
        for b in ([0.0, 0.0, 1.0], [-0.0, 1.0, 0.0], [1.0, -0.0, 0.0], [-0.0, -0.0, -1.0]):
            x, y = np.array(a), np.array(b)
            assert _same(cross3(x, y), np.cross(x, y)), (a, b)


def test_cross3_hands_anything_else_to_numpy() -> None:
    rng = np.random.default_rng(5)
    a32 = rng.normal(size=3).astype(np.float32)
    b32 = rng.normal(size=3).astype(np.float32)
    b64 = rng.normal(size=3)
    for a, b in ((a32, b32), (a32, b64), (b64, a32), (np.array([1, 2, 3]), b64),
                 (rng.normal(size=(4, 3)), b64), (b64[None, :], b64)):
        got, want = cross3(a, b), np.cross(a, b)
        assert _same(got, want), (a.dtype, b.dtype, a.shape)
    assert cross3(a32, b32).dtype == np.float32
    with pytest.raises(ValueError):
        cross3(np.ones(4), np.ones(3))


def test_cross3_leaves_every_non_finite_result_to_numpy(monkeypatch: pytest.MonkeyPatch) -> None:
    real = np.cross
    calls: list[int] = []

    def spy(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(np, "cross", spy)
    rng = np.random.default_rng(6)
    seen = {True: 0, False: 0}
    for x, y in zip(_vectors(rng, 5000), _vectors(rng, 5000)):
        x, y = np.ascontiguousarray(x), np.ascontiguousarray(y)
        with np.errstate(all="ignore"):
            finite = bool(np.isfinite(real(x, y)).all())
        calls.clear()
        got = cross3(x, y)
        assert len(calls) == (0 if finite else 1), (x, y)
        with np.errstate(all="ignore"):
            assert _same(got, real(x, y))
        seen[finite] += 1
    assert seen[True] > 500 and seen[False] > 500
    # finite inputs whose product overflows (to ∞, and ∞ − ∞ = NaN), and NaN and ∞ inputs
    for x, y in (([1e300, 1.0, 0.0], [0.0, 1e300, 1.0]), ([1e300, 1e300, 0.0], [1e300, 1e300, 0.0]),
                 ([np.nan, 1.0, 2.0], [1.0, 2.0, 3.0]), ([np.inf, 0.0, 0.0], [0.0, 0.0, 1.0])):
        calls.clear()
        cross3(np.array(x), np.array(y))
        assert calls == [1]


def test_cross3_rounds_each_product_apart() -> None:
    """No fused multiply-add on either side: with x = 1 + 2⁻²⁷, x·x needs 54
    bits, so x·x − x·x is exactly 0 when each product is rounded apart (two
    roundings, then the difference), and the rounding error of x·x (2⁻⁵⁴,
    not 0) when the first product is fused into the difference.  cross3's
    products are Python floats, each rounded by its own bytecode (two
    multiplications, then a subtraction: no expression is compiled), and
    np.cross's are separate ufunc calls."""
    x = 1.0 + 2.0 ** -27
    a = np.array([0.0, x, x])
    got, want = cross3(a, a.copy()), np.cross(a, a.copy())
    assert _same(got, want)
    assert got.tolist() == [0.0, 0.0, 0.0] and not np.signbit(got).any()
    # and the fused value, x·x exact minus x·x rounded, is not 0: the test tells the two apart
    assert Fraction(x) * Fraction(x) - Fraction(x * x) == Fraction(1, 2 ** 54)


def test_cross3_returns_a_new_array() -> None:
    a, b = np.array([1.0, 2.0, 3.0]), np.array([-4.0, 5.0, 0.5])
    out = cross3(a, b)
    assert out.flags.owndata and out.flags.c_contiguous and out.flags.writeable
    out[:] = 0.0
    assert a.tolist() == [1.0, 2.0, 3.0] and b.tolist() == [-4.0, 5.0, 0.5]


def _same_scalar(got: object, want: object) -> bool:
    """The same type (np.float64, np.float32) and the same bytes."""
    return type(got) is type(want) and np.asarray(got).tobytes() == np.asarray(want).tobytes()


def _arrays(rng: np.random.Generator, dtype: type) -> list[np.ndarray]:
    """Arrays of every small length and a few large ones: ties, signed zeros
    (alone, in pairs, in the middle), NaNs of either sign and payload,
    infinities, subnormals, extremes whose sum overflows, random values."""
    special = SPECIAL64.astype(dtype)
    out = []
    for n in list(range(1, 40)) + [64, 99, 100, 255, 256, 600, 601, 1001]:
        for kind in range(6):
            if kind == 0:     # zeros of both signs and a few ones: ties at the middle
                x = rng.choice(np.array([0.0, -0.0, 1.0, -1.0], dtype=dtype), size=n)
            elif kind == 1:   # specials
                x = rng.choice(special, size=n)
            elif kind == 2:   # random, rounded to make ties
                x = np.round(rng.normal(size=n), 1).astype(dtype)
            elif kind == 3:   # random with a few specials sprinkled
                x = rng.normal(size=n).astype(dtype)
                k = rng.integers(0, n, size=max(1, n // 7))
                x[k] = rng.choice(special, size=k.size)
            elif kind == 4:   # all equal (−0.0, +0.0, or a number)
                x = np.full(n, rng.choice(np.array([-0.0, 0.0, 2.5]))).astype(dtype)
            else:             # finite specials only (no NaN): the mean is what is returned
                x = rng.choice(special[np.isfinite(special)], size=n)
            out.append(x)
    return out


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("seed", [1, 2])
def test_median_1d_is_np_median(dtype: type, seed: int) -> None:
    rng = np.random.default_rng(seed)
    for x in _arrays(rng, dtype):
        before = x.tobytes()
        got = median_1d(x)
        assert x.tobytes() == before   # the input is not touched
        assert _same_scalar(got, np.median(x)), x
        # a strided view of the same values, and its negation
        y = np.repeat(x, 2)[::2]
        assert _same_scalar(median_1d(y), np.median(y)), y
        assert _same_scalar(median_1d(-x), np.median(-x)), -x


def test_median_1d_turns_a_negative_zero_middle_into_positive_zero() -> None:
    for x in ([-0.0], [-0.0, -0.0], [-1.0, -0.0, 3.0], [-0.0, -0.0, 0.0, 5.0], [0.0, -0.0]):
        for dtype in (np.float64, np.float32):
            a = np.array(x, dtype=dtype)
            got = median_1d(a)
            assert _same_scalar(got, np.median(a)), a
            assert not np.signbit(got)


def test_median_1d_returns_numpys_nan() -> None:
    for nan in (np.nan, _NAN_PAYLOAD, _NEG_NAN):
        for dtype in (np.float64, np.float32):
            a = np.array([1.0, nan, -2.0, 7.0], dtype=dtype)
            got = median_1d(a)
            assert _same_scalar(got, np.median(a))
            assert np.isnan(got)


def test_median_1d_hands_anything_else_to_numpy() -> None:
    cases = [np.array([3, 1, 2]), np.array([1.5, 2.5], dtype=np.float16),
             np.array([[1.0, 4.0], [2.0, 3.0]]), np.array(2.0), [3.0, 1.0, 2.0],
             np.array([1.0, 2.0, 4.0], dtype=">f8")]
    for a in cases:
        assert _same_scalar(median_1d(a), np.median(a)), a  # type: ignore[arg-type]
    with pytest.warns(RuntimeWarning):
        assert np.isnan(median_1d(np.array([], dtype=np.float64)))
