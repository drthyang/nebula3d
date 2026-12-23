# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The noise neighbouring voxels share after a regrid (THY-113 P1-A, the punch).

:meth:`RegridNoise.sum_factor` claims ``Var(Σ I′) = F · Σ σ′²`` over a set of
new voxels.  The known answer here does not read it: the variance of the
regridded noise summed over the set, over many draws of independent noise of
one σ.  For the σ this version writes (propagated) and the one earlier
versions wrote (interpolated, Σ w·σ), on a cubic and a hexagonal cell, for a
voxel, a cube, a sphere and a shell.  And the map the punch reads back from a
regridded file's two UBs is the regrid's own.  Synthetic data only.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from nebula3d.analysis.regrid_noise import (
    ESTIMATED,
    INTERPOLATED,
    PROPAGATED,
    RegridNoise,
    index_map,
)
from nebula3d.analysis.ub_refine import _index_map, regrid
from nebula3d.core import HKLVolume

N = 25
DRAWS = 1200
CUBIC = 2 * np.pi / 4.0 * np.eye(3)
_ASTAR = 4 * np.pi / (np.sqrt(3) * 4.0)
HEXAGONAL = np.array([[_ASTAR, _ASTAR / 2, 0.0], [0.0, _ASTAR * np.sqrt(3) / 2, 0.0],
                      [0.0, 0.0, 2 * np.pi / 5.0]])


def _turn(deg):
    axis = np.array([1.0, 2.0, 3.0]) / np.sqrt(14.0)
    return Rotation.from_rotvec(np.radians(deg) * axis).as_matrix()


def _volume(ub, data):
    axes = [np.linspace(lo, lo + 0.48, N) for lo in (4.0, 3.0, 2.0)]
    return HKLVolume(data=data, sigma=np.ones(data.shape), mask=np.ones(data.shape, bool),
                     h_axis=axes[0], k_axis=axes[1], l_axis=axes[2], ub_matrix=ub)


def _sets():
    i = np.indices((N, N, N)).reshape(3, -1).T
    c = np.array([N // 2] * 3)
    r = np.sqrt(((i - c) ** 2).sum(axis=1))
    return {
        "one voxel": i[np.all(i == c, axis=1)],
        "cube of 3": i[np.all(np.abs(i - c) <= 1, axis=1)],
        "sphere of radius 4": i[r <= 4.0],
        "shell from 4 to 6": i[(r > 4.0) & (r <= 6.0)],
    }


@pytest.mark.parametrize("deg", [0.2, 0.5])
@pytest.mark.parametrize("cell", ["cubic", "hexagonal"])
def test_the_factor_is_the_variance_of_the_sum_over_noise_draws(cell, deg):
    ub = CUBIC if cell == "cubic" else HEXAGONAL
    new_ub = _turn(deg) @ ub
    ref = regrid(_volume(ub, np.zeros((N, N, N))), new_ub)
    sigma_new = ref.sigma.astype(np.float64)
    # the earlier versions' σ, Σ w·σ: the data path applied to σ (= 1) itself
    sigma_old = regrid(_volume(ub, np.ones((N, N, N))), new_ub).data.astype(np.float64)
    sets = _sets()
    for idx in sets.values():
        assert ref.mask[tuple(idx.T)].all()
    rng = np.random.default_rng(5)
    sums = {name: [] for name in sets}
    for _ in range(DRAWS):
        d = regrid(_volume(ub, rng.standard_normal((N, N, N))), new_ub).data
        for name, idx in sets.items():
            sums[name].append(float(d[tuple(idx.T)].sum()))
    matrix, offset = _index_map(_volume(ub, np.zeros((N, N, N))), new_ub)
    # no σ with the data: the loader's estimate √|I′| on counts of mean 1 = σ²
    # (one, here) is about the old σ, so the estimated form, like the
    # interpolated σ, counts each new voxel's σ′² as one old σ²
    sigma_est = np.ones((N, N, N))
    for kind, sigma in ((PROPAGATED, sigma_new), (INTERPOLATED, sigma_old),
                        (ESTIMATED, sigma_est)):
        noise = RegridNoise(matrix=matrix, offset=offset, sigma=kind)
        for name, idx in sets.items():
            measured = np.var(sums[name]) / float((sigma[tuple(idx.T)] ** 2).sum())
            factor = noise.sum_factor(idx)
            # 1200 draws: the variance to √(2/1200) ≈ 4 %; five times that
            assert measured == pytest.approx(factor, rel=0.2), (kind, name, measured, factor)
    # the factor matters: a sphere's variance is several times Σσ² of the propagated σ
    big = RegridNoise(matrix=matrix, offset=offset).sum_factor(sets["sphere of radius 4"])
    assert big > 2.0
    assert RegridNoise(matrix=matrix, offset=offset).sum_factor(sets["one voxel"]) == (
        pytest.approx(1.0, rel=1e-12))


def test_the_map_from_the_two_ubs_is_the_regrids_own():
    vol = _volume(HEXAGONAL, np.zeros((N, N, N)))
    new_ub = _turn(0.3) @ HEXAGONAL
    m1, o1 = _index_map(vol, new_ub)
    m2, o2 = index_map((vol.h_axis, vol.k_axis, vol.l_axis), HEXAGONAL, new_ub)
    assert np.array_equal(m1, m2) and np.array_equal(o1, o2)


def test_no_voxels_and_one_voxel():
    noise = RegridNoise(matrix=np.eye(3), offset=np.array([0.3, 0.4, 0.5]))
    assert noise.sum_factor(np.zeros((0, 3), dtype=int)) == 1.0
    assert noise.sum_factor(np.array([[3, 3, 3]])) == pytest.approx(1.0)
    old = RegridNoise(matrix=np.eye(3), offset=np.array([0.3, 0.4, 0.5]), sigma=INTERPOLATED)
    # one voxel of interpolated σ: Σw² / (Σw)² < 1, the old σ overstated it
    assert old.sum_factor(np.array([[3, 3, 3]])) < 1.0


def test_symmetrised_after_the_regrid_the_factor_is_the_mean_over_the_images():
    """Regridded, then averaged over 4/mmm (the symmetry average): a sum over a
    sphere off every symmetry element varies as the mean of its images'
    factors says, times Σ σ² of the averaged volume."""
    from nebula3d.symmetry import GridSymmetry, close_group, parse_generators, symmetry_average

    n = 25
    ax = np.linspace(-1.2, 1.2, n)
    ub = CUBIC
    new_ub = _turn(0.5) @ ub

    def vol(data):
        return HKLVolume(data=data, sigma=np.ones(data.shape), mask=np.ones(data.shape, bool),
                         h_axis=ax, k_axis=ax.copy(), l_axis=ax.copy(), ub_matrix=ub)

    ops = close_group(parse_generators("-k,h,l; -h,k,l; h,k,-l"))
    i = np.indices((n, n, n)).reshape(3, -1).T
    centre = np.array([18, 7, 16])  # off every mirror and axis of 4/mmm
    idx = i[np.sqrt(((i - centre) ** 2).sum(axis=1)) <= 2.5]
    rng = np.random.default_rng(9)
    sums = []
    sigma = None
    for _ in range(DRAWS):
        rg = regrid(vol(rng.standard_normal((n, n, n))), new_ub)
        sym = GridSymmetry.for_volume(rg, ops)
        symmetry_average(rg, sym)
        sums.append(float(rg.data[tuple(idx.T)].sum()))
        sigma = rg.sigma.astype(np.float64)
    matrix, offset = _index_map(vol(np.zeros((n, n, n))), new_ub)
    noise = RegridNoise(matrix=matrix, offset=offset)
    factor = noise.sum_factor_over(idx, sym.index_ops, (n, n, n))
    measured = np.var(sums) / float((sigma[tuple(idx.T)] ** 2).sum())
    assert measured == pytest.approx(factor, rel=0.2), (measured, factor)
    assert factor > 1.5  # the images' noise is shared too
