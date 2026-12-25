# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""σ after a regrid is each voxel's propagated σ (THY-113, P1-A).

:func:`~nebula3d.analysis.ub_refine.regrid` interpolates the data
trilinearly, I′ = Σ w·I over the eight measured neighbours.  With independent
errors that sum's σ is √(Σ w²σ²); interpolating σ like the data, Σ w·σ,
overstates it wherever a voxel falls between the old ones.  Two known answers
that do not read the σ the regrid gives:

- the scatter of the regridded data over many draws of independent noise
  with a stated σ per voxel (the regrid is linear, so the regridded noise is
  Gaussian, and K draws about the known mean give K·s²/σ² ~ χ²(K));
- the data path's own weights: regridding σ placed on every second voxel
  along each axis, one of eight such lattices at a time, gives w·σ at each
  output voxel from the one neighbour of that lattice, and the squares of the
  eight runs sum to Σ w²σ², over exactly the neighbours the data use.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from scipy import stats
from scipy.spatial.transform import Rotation

from nebula3d.analysis.ub_refine import regrid
from nebula3d.core import HKLVolume

N = 21  # voxels along each axis
DRAWS = 600


def _cubic_ub(a: float = 4.0) -> np.ndarray:
    return 2 * np.pi / a * np.eye(3)


def _hex_ub(a: float = 4.0, c: float = 5.0) -> np.ndarray:
    """UB (2π included) of a hexagonal cell (γ = 120°), a* along x."""
    astar = 4 * np.pi / (np.sqrt(3) * a)
    return np.array([[astar, astar / 2, 0.0],
                     [0.0, astar * np.sqrt(3) / 2, 0.0],
                     [0.0, 0.0, 2 * np.pi / c]])


CELLS = {"cubic": _cubic_ub(), "hexagonal": _hex_ub()}
TURNS = (0.05, 0.2, 0.5)  # degrees


def _turn(deg: float) -> np.ndarray:
    axis = np.array([1.0, 2.0, 3.0]) / np.sqrt(14.0)
    return Rotation.from_rotvec(np.radians(deg) * axis).as_matrix()


def _volume(ub: np.ndarray, data: np.ndarray, sigma: np.ndarray,
            mask: np.ndarray | None = None) -> HKLVolume:
    """A small box far from the origin, 0.02 r.l.u. a voxel: there a turn of
    0.05° moves the grid by a fraction of a voxel, and 0.5° by a few."""
    axes = [np.linspace(lo, lo + 0.4, N) for lo in (4.0, 3.0, 2.0)]
    return HKLVolume(data=data, sigma=sigma,
                     mask=np.ones(data.shape, bool) if mask is None else mask,
                     h_axis=axes[0], k_axis=axes[1], l_axis=axes[2],
                     ub_matrix=np.asarray(ub, dtype=np.float64))


def _stated_sigma(seed: int) -> np.ndarray:
    """A σ that differs from voxel to voxel, between 0.5 and 2."""
    return 0.5 + 1.5 * np.random.default_rng(seed).random((N, N, N))


def _signal() -> np.ndarray:
    """Something smooth to regrid, so that the mean is not zero."""
    i, j, k = np.meshgrid(*(np.arange(N, dtype=np.float64),) * 3, indexing="ij")
    return 10.0 + 3.0 * np.sin(i / 3.0) * np.cos(j / 4.0) + 0.1 * k


@pytest.mark.usefixtures("regrid_variance_once")
@pytest.mark.parametrize("deg", TURNS)
@pytest.mark.parametrize("cell", sorted(CELLS))
def test_the_scatter_over_noise_draws_is_the_stated_sigma_voxel_by_voxel(cell, deg):
    ub = CELLS[cell]
    sigma = _stated_sigma(seed=1)
    new_ub = _turn(deg) @ ub
    clean = regrid(_volume(ub, _signal(), sigma), new_ub)
    rng = np.random.default_rng(2)
    sq = np.zeros((N, N, N))
    for _ in range(DRAWS):
        noisy = _signal() + rng.normal(0.0, sigma)
        sq += (regrid(_volume(ub, noisy, sigma), new_ub).data - clean.data) ** 2
    on = clean.mask
    assert on.sum() > 0.7 * N**3
    # K·s²/σ² ~ χ²(K) at every voxel: bounds that a voxel leaves once in 10⁹
    ratio = sq[on] / DRAWS / clean.sigma[on] ** 2
    lo, hi = stats.chi2.ppf([1e-9, 1 - 1e-9], DRAWS) / DRAWS
    assert lo < ratio.min() and ratio.max() < hi, (ratio.min(), ratio.max(), lo, hi)
    # and on average, to the per cent
    assert ratio.mean() == pytest.approx(1.0, abs=0.01)


def _variance_from_the_data_path(vol: HKLVolume, new_ub: np.ndarray) -> np.ndarray:
    """Σ w²σ² at each output voxel, with the w the data are regridded with."""
    total = np.zeros(vol.shape)
    idx = np.indices(vol.shape)
    finite_sigma = np.where(np.isfinite(vol.sigma), vol.sigma, 0.0)
    for parity in itertools.product((0, 1), repeat=3):
        on = np.all([idx[d] % 2 == parity[d] for d in range(3)], axis=0)
        lattice = HKLVolume(data=np.where(on, finite_sigma, 0.0), sigma=vol.sigma,
                            mask=vol.mask, h_axis=vol.h_axis, k_axis=vol.k_axis,
                            l_axis=vol.l_axis, ub_matrix=vol.ub_matrix)
        total += regrid(lattice, new_ub).data.astype(np.float64) ** 2
    return total


@pytest.mark.parametrize("deg", TURNS)
@pytest.mark.parametrize("cell", sorted(CELLS))
def test_sigma_is_the_root_sum_of_the_data_weights_squared_times_sigma_squared(cell, deg):
    ub = CELLS[cell]
    vol = _volume(ub, _signal(), _stated_sigma(seed=3))
    new_ub = _turn(deg) @ ub
    out = regrid(vol, new_ub)
    expected = np.sqrt(_variance_from_the_data_path(vol, new_ub))
    assert out.mask.sum() > 0.7 * N**3
    assert np.allclose(out.sigma[out.mask], expected[out.mask], rtol=1e-9, atol=0.0)
    assert not out.sigma[~out.mask].any()


def test_sigma_follows_the_data_where_a_neighbour_is_unmeasured_or_has_no_usable_sigma():
    """Masked neighbours, a σ of zero and a σ that is not finite: the data
    leave out a masked neighbour and one whose σ is not finite (the voxel is
    unmeasured unless that neighbour's weight is below 10⁻⁶), and keep one
    whose σ is zero.  σ follows the same weights."""
    ub = _cubic_ub()
    sigma = _stated_sigma(seed=4)
    rng = np.random.default_rng(5)
    mask = rng.random((N, N, N)) > 0.02
    sigma[rng.random((N, N, N)) < 0.02] = 0.0
    sigma[rng.random((N, N, N)) < 0.02] = np.nan
    sigma[rng.random((N, N, N)) < 0.01] = np.inf
    vol = _volume(ub, _signal(), sigma, mask)
    new_ub = _turn(0.5) @ ub
    out = regrid(vol, new_ub)
    expected = np.sqrt(_variance_from_the_data_path(vol, new_ub))
    assert 0.3 * N**3 < out.mask.sum() < 0.9 * N**3
    assert np.allclose(out.sigma[out.mask], expected[out.mask], rtol=1e-9, atol=0.0)
    assert np.isfinite(out.sigma).all() and not out.sigma[~out.mask].any()


def test_a_neighbour_left_out_for_a_weight_below_a_millionth_is_left_out_of_sigma_too():
    """A stretch along H by 1 + ε puts output voxel 0 at input H index
    ε·h₀/Δh, 10⁻⁸ from voxel 0: the voxel stays measured though its H
    neighbour is masked, and that neighbour's huge σ must not reach it."""
    ub = _cubic_ub()
    axes_h0, step = 4.0, 0.4 / (N - 1)
    eps = 1e-8 * step / axes_h0
    sigma = np.ones((N, N, N))
    sigma[1] = 1e6
    mask = np.ones((N, N, N), bool)
    mask[1] = False
    vol = _volume(ub, _signal(), sigma, mask)
    out = regrid(vol, ub @ np.diag([1.0 + eps, 1.0, 1.0]))
    assert out.mask[0].all()
    # the data are voxel 0's to a part in 10⁸; so is σ, voxel 0's σ of 1
    assert np.allclose(out.data[0], vol.data[0], rtol=1e-7)
    assert np.allclose(out.sigma[0], 1.0, rtol=1e-7)


def test_regridding_onto_the_same_ub_keeps_sigma_bit_for_bit():
    for dtype in (np.float64, np.float32):
        vol = _volume(_cubic_ub(), _signal().astype(dtype),
                      _stated_sigma(seed=6).astype(dtype))
        vol.mask[:2] = False
        out = regrid(vol, vol.ub_matrix)
        assert out.sigma.dtype == dtype
        assert np.array_equal(out.sigma[out.mask], vol.sigma[vol.mask])
