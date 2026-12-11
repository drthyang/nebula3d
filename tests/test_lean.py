# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""``nebula3d.utils.lean``: numpy's routines on a few values, held to numpy
bit for bit (the dtype, the shape and every byte of the result) on adversarial
inputs: signed zeros, NaNs of either sign and other payloads, infinities,
subnormals, the largest and smallest numbers, ties, in float64 and float32.
numpy warns where its arithmetic overflows or is invalid (∞ − ∞); Python's
float arithmetic gives the same values without the warning, so the warnings
are switched off here."""

from __future__ import annotations

import itertools
from collections.abc import Iterator

import numpy as np
import pytest

from nebula3d.utils.lean import cross3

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


def test_cross3_returns_a_new_array() -> None:
    a, b = np.array([1.0, 2.0, 3.0]), np.array([-4.0, 5.0, 0.5])
    out = cross3(a, b)
    assert out.flags.owndata and out.flags.c_contiguous and out.flags.writeable
    out[:] = 0.0
    assert a.tolist() == [1.0, 2.0, 3.0] and b.tolist() == [-4.0, 5.0, 0.5]
