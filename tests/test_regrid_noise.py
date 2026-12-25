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


@pytest.mark.usefixtures("regrid_variance_once")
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


@pytest.mark.usefixtures("regrid_variance_once")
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


# ---------------------------------------------------------------------------
# orbits the regrid measured only in part (round 3, item 3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cell", ["cubic", "hexagonal"])
def test_measurable_is_the_regrids_own_mask_on_a_full_box(cell):
    """Where the old volume fills its box, the voxels the regrid measures are
    exactly those whose old neighbours all lie in the old grid: the rule the
    factor counts an orbit's images by.  (The edge trim leaves a full box
    alone: the volume's faces are not a coverage edge.)"""
    ub = CUBIC if cell == "cubic" else HEXAGONAL
    n = 21
    ax = np.linspace(-1.0, 1.0, n)
    vol = HKLVolume(data=np.zeros((n, n, n)), sigma=np.ones((n, n, n)),
                    mask=np.ones((n, n, n), bool), h_axis=ax, k_axis=ax.copy(),
                    l_axis=ax.copy(), ub_matrix=ub)
    new_ub = _turn(2.0) @ ub
    rg = regrid(vol, new_ub)
    matrix, offset = _index_map(vol, new_ub)
    noise = RegridNoise(matrix=matrix, offset=offset)
    points = np.indices((n, n, n)).reshape(3, -1).T.astype(np.float64)
    got = noise.measurable(points, (n, n, n)).reshape(n, n, n)
    assert not rg.mask.all() and rg.mask.any()  # the turn loses the box's corners
    assert np.array_equal(got, rg.mask)


def _exact_variance(noise, idx, sym, pre_mask):
    """Σ_c coef_c² of the set's sum, from the regrid's weights over the images
    the average used (those measured before it): the known answer, in old σ²."""
    dims = np.asarray(pre_mask.shape)
    coef = {}
    for o in idx:
        images = set()
        for r, t in sym.index_ops:
            v = tuple(int(x) for x in (r @ o + t))
            if all(0 <= v[d] < dims[d] for d in range(3)) and pre_mask[v]:
                images.add(v)
        for v in images:
            coef[v] = coef.get(v, 0.0) + 1.0 / len(images)
    keys, w = noise._corners(np.array(list(coef), dtype=np.float64))
    return noise._shared(keys, w * np.array(list(coef.values())))


@pytest.mark.parametrize("group", ["m-3m", "4/m", "6/m"])
def test_an_orbit_the_regrid_measured_only_in_part_counts_the_images_used(group):
    """A regrid loses the box's corners, so near them an orbit's images are
    partly unmeasured and the average is over fewer of them.  Counting every
    image on the grid overstated the variance (1.03 to 1.08 here); counting
    those the regrid could measure gives the exact variance, from the
    regrid's own coefficients over the images the average used."""
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops, symmetry_average

    ops_text, ub = {"m-3m": ("k,l,h; -h,k,l; k,h,l; h,k,-l", CUBIC),
                    "4/m": ("-k,h,l; h,k,-l", CUBIC),
                    "6/m": ("h+k,-h,l; h,k,-l", HEXAGONAL)}[group]
    n = 11
    ax = np.linspace(-1.0, 1.0, n)
    vol = HKLVolume(data=np.zeros((n, n, n)), sigma=np.ones((n, n, n)),
                    mask=np.ones((n, n, n), bool), h_axis=ax, k_axis=ax.copy(),
                    l_axis=ax.copy(), ub_matrix=ub)
    new_ub = _turn(3.0) @ ub
    rg = regrid(vol, new_ub)
    pre_mask = rg.mask.copy()
    sym = GridSymmetry.for_volume(rg, parse_symmetry_ops(ops_text))
    symmetry_average(rg, sym)
    i = np.indices((n, n, n)).reshape(3, -1).T
    r = np.sqrt(((i - np.array([8, 2, 7])) ** 2).sum(axis=1))  # a shell near a corner
    idx = i[(r > 1.6) & (r <= 3.2) & rg.mask.ravel()]
    matrix, offset = _index_map(vol, new_ub)
    noise = RegridNoise(matrix=matrix, offset=offset)
    exact = _exact_variance(noise, idx, sym, pre_mask)
    sig2 = float((rg.sigma[tuple(idx.T)] ** 2).sum())
    predicted = noise.sum_factor_over(idx, sym.index_ops, (n, n, n)) * sig2
    assert predicted == pytest.approx(exact, rel=1e-9), predicted / exact
    # the teeth: with every image on the grid counted (the rule before), it is not

    class Every(RegridNoise):
        def measurable(self, points, shape):
            return np.ones(points.shape[0], dtype=bool)

    every = Every(matrix=matrix, offset=offset)
    assert every.sum_factor_over(idx, sym.index_ops, (n, n, n)) * sig2 > 1.03 * exact


# ---------------------------------------------------------------------------
# round 4: the estimated kind after an average, and the box's face
# ---------------------------------------------------------------------------


def _box(n, ub=np.eye(3)):
    ax = np.linspace(-1.0, 1.0, n)
    return HKLVolume(data=np.zeros((n, n, n)), sigma=np.ones((n, n, n)),
                     mask=np.ones((n, n, n), bool), h_axis=ax, k_axis=ax.copy(),
                     l_axis=ax.copy(), ub_matrix=ub)


def _about(deg, axis):
    a = np.array(axis, dtype=np.float64) / np.linalg.norm(axis)
    return Rotation.from_rotvec(np.radians(deg) * a).as_matrix()


@pytest.mark.parametrize("case", ["one hole, inversion", "5 % holes, m-3m"])
def test_the_estimated_kind_after_an_average_is_cautious_where_images_were_lost(case):
    """No σ came with the data, so after the average σ is √|mean|, about one
    old σ per voxel however many images the mean took.  Where an image the
    rule counts was lost to a hole inside the coverage, the average used
    fewer, and a denominator of one old σ² per voxel put the variance under
    the exact one by the images' ratio (0.50 on Codex's input: 11³, 0.5°
    about (1,2,3), old voxel (2,2,2) alone unmeasured, inversion; false
    Bragg peaks on noise at 81³).  The cautious form (round 4, D-105) never
    goes under it."""
    n = 11
    vol = _box(n)
    if case == "one hole, inversion":
        vol.mask[2, 2, 2] = False
        ops, deg, axis = "-h,-k,-l", 0.5, (1, 2, 3)
    else:
        vol.mask &= np.random.default_rng(4).random((n, n, n)) >= 0.05
        ops, deg, axis = "k,l,h; -h,k,l; k,h,l; h,k,-l", 3.0, (1, 2, 3)
    new_ub = _about(deg, axis)
    rg = regrid(vol, new_ub)
    pre_mask = rg.mask.copy()
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops, symmetry_average

    sym = GridSymmetry.for_volume(rg, parse_symmetry_ops(ops))
    symmetry_average(rg, sym)
    i = np.indices((n, n, n)).reshape(3, -1).T
    if case == "one hole, inversion":
        # the images of the voxels the hole unmeasured: measured once, not twice
        lost = i[~pre_mask.ravel() & rg.mask.ravel()]
        sets = [lost @ -np.eye(3, dtype=np.int64) + (n - 1)]
        sets.append(i[np.all(np.abs(i - sets[0][0]) <= 1, axis=1)])
    else:
        c = np.array([8, 2, 7])
        r = np.sqrt(((i - c) ** 2).sum(axis=1))
        sets = [i[r <= 1.6], i[(r > 1.6) & (r <= 3.2)]]
    matrix, offset = _index_map(vol, new_ub)
    noise = RegridNoise(matrix=matrix, offset=offset, sigma=ESTIMATED)
    for idx in sets:
        idx = idx[rg.mask[tuple(idx.T)]]
        exact = _exact_variance(noise, idx, sym, pre_mask)
        # √|mean| on counts: one old σ² per voxel of the set
        predicted = noise.sum_factor_over(idx, sym.index_ops, (n, n, n)) * float(idx.shape[0])
        assert predicted >= exact * (1.0 - 1e-9), (case, idx.shape[0], predicted / exact)


def test_measurable_is_the_regrids_own_acceptance_on_the_boxs_face():
    """A turn about the cube's diagonal leaves its two corners on the box's
    face, where rounding decides whether the regrid takes the sample: on
    one machine it took one and not the other (Codex's input, 11³, 0.3°
    about (1,1,1)), on others neither.  The factor counts the images the
    regrid measured, by the regrid's own arithmetic, whichever way rounding
    went, so a corner's variance is exact (0.5 of it with both counted and
    one taken)."""
    n = 11
    vol = _box(n)
    new_ub = _about(0.3, (1, 1, 1))
    rg = regrid(vol, new_ub)
    pre_mask = rg.mask.copy()
    corners = np.array([[0, 0, 0], [n - 1, n - 1, n - 1]])
    matrix, offset = _index_map(vol, new_ub)
    # the degenerate case: both corners' samples sit on the box's face to rounding
    faces = corners.astype(np.float64) @ matrix.T + offset
    assert np.abs(faces - corners).max() < 1e-12, faces
    noise = RegridNoise(matrix=matrix, offset=offset, sigma=ESTIMATED)
    points = np.indices((n, n, n)).reshape(3, -1).T.astype(np.float64)
    assert np.array_equal(noise.measurable(points, (n, n, n)).reshape(n, n, n), pre_mask)
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops, symmetry_average

    sym = GridSymmetry.for_volume(rg, parse_symmetry_ops("-h,-k,-l"))
    symmetry_average(rg, sym)
    for c in corners[rg.mask[tuple(corners.T)]]:  # the orbit measured at all
        idx = c[None, :]
        exact = _exact_variance(noise, idx, sym, pre_mask)
        predicted = noise.sum_factor_over(idx, sym.index_ops, (n, n, n)) * 1.0
        assert predicted == pytest.approx(exact, rel=1e-9), (c, predicted, exact)
    # the box is made once per shape and shared by the copies replace() makes
    import dataclasses

    other = dataclasses.replace(noise, sigma=PROPAGATED)
    assert other.boxes is noise.boxes and (n, n, n) in noise.boxes
