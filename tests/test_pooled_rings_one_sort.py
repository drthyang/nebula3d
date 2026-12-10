"""The ring stage's pass 1 sorts each plane once for both of its profiles.

``fit_pooled_rings`` bins a plane's |Q| once and sorts its values once
(``_plane_order``, numpy's stable order by radix passes), then reads both the
all-azimuth shell profile and the sector profiles from that order. Before, each
profile binned the plane and ran its own ``np.lexsort((values, cell))``. These
tests hold the new profiles to the old ones bit for bit (signed zeros, ties,
NaN and infinite values outside the selection, |Q| on the bin edges, φ on the
sector edges, a cell index too wide for a uint16), the old sector routine kept
here as the reference.
"""

from __future__ import annotations

import numpy as np
import pytest

from nebula3d.preprocessing.pooled_rings import (
    _MIN_VOXELS_PER_BIN,
    _plane_order,
    _sector_profiles_sorted,
    _shell_profile,
    _shell_profile_sorted,
)
from nebula3d.preprocessing.radial_background import _robust_radial_profile
from nebula3d.utils.counting import bincount


def _sector_profiles_reference(q, phi, data, edges, n_sec):
    """The sector profiles as the stage computed them before (one lexsort per plane)."""
    n_bins = edges.size - 1
    qi = np.digitize(q, edges) - 1
    si = np.floor((phi + np.pi) / (2.0 * np.pi) * n_sec).astype(np.intp) % n_sec
    ok = (qi >= 0) & (qi < n_bins)
    key = si[ok] * n_bins + qi[ok]
    vals = data[ok]
    n = bincount(key, minlength=n_sec * n_bins)
    sorted_vals = vals[np.lexsort((vals, key))]
    starts = np.zeros_like(n)
    np.cumsum(n[:-1], out=starts[1:])
    med = np.full(n_sec * n_bins, np.nan)
    nz = np.nonzero(n > 0)[0]
    med[nz] = 0.5 * (sorted_vals[starts[nz] + (n[nz] - 1) // 2]
                     + sorted_vals[starts[nz] + n[nz] // 2])
    return (med.reshape(n_sec, n_bins).astype(np.float32),
            n.reshape(n_sec, n_bins).astype(np.float32))


def _bits_equal(a: np.ndarray, b: np.ndarray) -> bool:
    a, b = np.asarray(a), np.asarray(b)
    if a.dtype != b.dtype or a.shape != b.shape:
        return False
    view = {8: np.uint64, 4: np.uint32}[a.dtype.itemsize]
    return bool(np.array_equal(a.view(view), b.view(view)))


SPECIALS = np.array([0.0, -0.0, np.nan, -np.nan, np.inf, -np.inf, 1.0, -1.0,
                     np.finfo(np.float64).smallest_subnormal, 1e30, -1e30])


def _plane(seed: int, shape: tuple[int, int] | None = None, n_sec: int = 72,
           n_bins: int | None = None):
    """An adversarial plane: values with ties and signed zeros, NaN and ±inf
    (outside the selections, as the stage's masks leave them), |Q| on and past
    the bin edges, φ on the sector edges and at ±π."""
    rng = np.random.default_rng(seed)
    shape = shape or (int(rng.integers(1, 70)), int(rng.integers(1, 70)))
    size = shape[0] * shape[1]
    n_bins = n_bins or int(rng.integers(1, 120))
    step = float(rng.choice([0.01, 0.025, 0.1]))
    q_min = float(rng.choice([0.0, 0.3, 1.0]))
    edges = np.arange(q_min, q_min + (n_bins + 0.5) * step, step)[: n_bins + 1]
    q2 = rng.uniform(q_min - 2 * step, edges[-1] + 2 * step, size)
    on_edge = rng.random(size) < 0.1
    q2[on_edge] = rng.choice(edges, int(on_edge.sum()))
    phi_edges = -np.pi + 2.0 * np.pi * np.arange(n_sec + 1) / n_sec
    phi2 = rng.uniform(-np.pi, np.pi, size)
    on_sector_edge = rng.random(size) < 0.1
    phi2[on_sector_edge] = rng.choice(phi_edges, int(on_sector_edge.sum()))
    phi2[rng.random(size) < 0.01] = np.pi
    phi2[rng.random(size) < 0.01] = -np.pi
    kind = seed % 4
    if kind == 0:
        data2 = rng.integers(-2, 3, size).astype(np.float64)
        data2[rng.random(size) < 0.3] = -0.0
    elif kind == 1:
        data2 = np.round(rng.normal(size=size), 1)
    elif kind == 2:
        data2 = rng.normal(size=size).astype(np.float32).astype(np.float64)
    else:
        data2 = rng.choice(np.array([0.0, -0.0, 1.0, -1.0, 0.5]), size)
    special = rng.random(size) < 0.05
    data2[special] = rng.choice(SPECIALS, int(special.sum()))
    mask = rng.random(size) < 0.9
    valid2 = mask & np.isfinite(data2)
    fit2 = valid2 & (rng.random(size) < 0.85)
    return (q2.reshape(shape), np.broadcast_to(phi2.reshape(shape), shape),
            data2.reshape(shape), valid2.reshape(shape), fit2.reshape(shape), edges)


def _check(q2, phi2, data2, valid2, fit2, edges, n_sec):
    n_bins = edges.size - 1
    qi, by_value = _plane_order(q2, data2, edges)
    got_prof, got_cnt = _shell_profile_sorted(qi, data2, valid2, by_value, n_bins)
    want_prof, want_cnt = _robust_radial_profile(
        q2[valid2], data2[valid2], edges, (10.0, 80.0), _MIN_VOXELS_PER_BIN, "median")
    assert _bits_equal(got_prof, want_prof)
    assert _bits_equal(got_cnt, want_cnt)
    whole = _shell_profile(q2, data2, valid2, edges)
    if whole is not None:   # the stage's own routine, where the plane has enough voxels
        assert _bits_equal(got_prof, whole[0]) and _bits_equal(got_cnt, whole[1])
    got_med, got_n = _sector_profiles_sorted(qi, phi2, data2, fit2, by_value, n_bins, n_sec)
    want_med, want_n = _sector_profiles_reference(
        q2[fit2], phi2[fit2], data2[fit2], edges, n_sec)
    assert _bits_equal(got_med, want_med)
    assert _bits_equal(got_n, want_n)


@pytest.mark.parametrize("chunk", range(8))
def test_both_profiles_from_one_sort_are_the_old_ones(chunk):
    for seed in range(4_100 + chunk * 50, 4_100 + (chunk + 1) * 50):
        q2, phi2, data2, valid2, fit2, edges = _plane(seed)
        _check(q2, phi2, data2, valid2, fit2, edges, 72)


@pytest.mark.parametrize("seed", [8_301, 8_302, 8_303, 8_304])
def test_a_stage_sized_plane(seed):
    q2, phi2, data2, valid2, fit2, edges = _plane(seed, shape=(161, 161), n_bins=300)
    _check(q2, phi2, data2, valid2, fit2, edges, 72)


@pytest.mark.parametrize("seed", [8_411, 8_412])
def test_a_cell_index_too_wide_for_uint16(seed):
    # 72 sectors × 1000 bins = 72 000 cells: the grouping falls back to numpy's stable sort.
    q2, phi2, data2, valid2, fit2, edges = _plane(seed, shape=(120, 120), n_bins=1000)
    _check(q2, phi2, data2, valid2, fit2, edges, 72)


@pytest.mark.parametrize("n_sec", [1, 2, 5, 36])
def test_other_sector_counts(n_sec):
    q2, phi2, data2, valid2, fit2, edges = _plane(9_000 + n_sec, n_sec=n_sec)
    _check(q2, phi2, data2, valid2, fit2, edges, n_sec)


def test_signed_zeros_decide_the_median_sign():
    # A cell holding only −0.0 and +0.0: its median is −0.0 or +0.0 depending on which
    # sit in the middle, which is the sorts' tie order; the profiles must keep it.
    edges = np.array([0.0, 1.0, 2.0])
    data2 = np.array([[-0.0, 0.0, -0.0, 0.0, -0.0, -0.0, 0.0, 0.0, -0.0, 0.0]])
    q2 = np.full(data2.shape, 0.5)
    q2[0, 5:] = 1.5
    phi2 = np.broadcast_to(np.linspace(-3.0, 3.0, data2.size).reshape(data2.shape), data2.shape)
    valid2 = np.ones(data2.shape, dtype=bool)
    _check(q2, phi2, data2, valid2, valid2.copy(), edges, 1)
    _check(q2, phi2, data2, valid2, valid2.copy(), edges, 3)


def test_an_empty_selection():
    q2, phi2, data2, valid2, fit2, edges = _plane(9_501)
    none = np.zeros_like(valid2)
    _check(q2, phi2, data2, none, none, edges, 72)
