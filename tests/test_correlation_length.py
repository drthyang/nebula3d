# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Correlation lengths from the decay of a ΔPDF's features with distance.

Constructed volumes: a Gaussian peak at every lattice translation of one
vector, its amplitude an envelope with a planted correlation length, over
noise; and one diffuse-scattering volume made from planted correlations and
taken through the ΔPDF transform. Every cell, length and amplitude here is
made up.
"""

from __future__ import annotations

import functools
import itertools

import numpy as np
import pytest

from nebula3d.analysis.correlation_length import (
    MIN_DAMPING,
    MIN_PATTERN,
    CorrelationLengths,
    NoDecayMeasured,
    _lanczos_read,
    correlation_lengths,
)
from nebula3d.analysis.delta_pdf import _unit_axes, compute_delta_pdf
from nebula3d.analysis.dpdf_features import TooManyVectors
from nebula3d.core import HKLVolume
from nebula3d.symmetry import parse_symmetry_ops

STEP = 0.25  # Å per voxel
WIDTH = 0.3  # the planted peaks' Gaussian σ, Å
NOISE = 0.01  # the volume's noise, in units of the envelope's amplitude at ρ = 0
ORTHO = (90.0, 90.0, 90.0)
CELL = (4.0, 5.0, 6.3)
XI = (12.0, 6.0, 3.0)  # planted along a, b, c of CELL
MMM = "h,-k,-l; -h,k,-l; -h,-k,-l"
M3M = "-k,h,l; k,l,h; h,k,-l"
SIX_MMM = "h,k,l; h+k,-h,l; k,h,l; h,k,-l"


def _frame(angles):
    """Columns â, b̂, ĉ in the orthonormal frame."""
    units = _unit_axes(angles)
    return np.column_stack([units["x"], units["y"], units["z"]])


def _volume(cell, angles, envelope, *, sign=lambda n: 1.0, difference=(0.0, 0.0, 0.0),
            shape=(161, 161, 161), noise=NOISE, seed=0):
    """Noise plus a Gaussian at every (difference + n)·cell inside the volume,
    of amplitude ``sign(n)·envelope(r)``, r the vector in the orthonormal frame."""
    axes = [(np.arange(s) - s // 2) * STEP for s in shape]
    frame = _frame(angles)
    lat = np.asarray(cell, dtype=float)
    data = noise * np.random.default_rng(seed).standard_normal(shape)
    reach = [int(abs(a[0]) // c) + 1 for a, c in zip(axes, lat)]
    half = int(np.ceil(4 * WIDTH / STEP)) + 1
    for n in itertools.product(*[range(-m, m + 1) for m in reach]):
        along = (np.asarray(n) + difference) * lat  # Å along a, b, c
        if not along.any() or (np.abs(along) > [abs(a[0]) for a in axes]).any():
            continue
        amp = sign(n) * envelope(frame @ along)
        centre = [int(round(along[a] / STEP)) + shape[a] // 2 for a in range(3)]
        cut = tuple(slice(max(centre[a] - half, 0), min(centre[a] + half + 1, shape[a]))
                    for a in range(3))
        offset = np.stack(np.meshgrid(*[axes[a][cut[a]] - along[a] for a in range(3)],
                                      indexing="ij"), axis=-1) @ frame.T
        data[cut] += amp * np.exp(-0.5 * (offset ** 2).sum(-1) / WIDTH ** 2)
    return data.astype(np.float32), axes


def _exponential(xi):
    """exp(−ρ) with ξ = *xi* along the orthonormal frame's x, y, z."""
    return lambda r: float(np.exp(-np.sqrt(((r / np.asarray(xi)) ** 2).sum())))


def _alternating(n):
    return (-1.0) ** sum(n)


@functools.cache
def _orthorhombic():
    return _volume(CELL, ORTHO, _exponential(XI), sign=_alternating)


def _fit(data, axes, cell=CELL, angles=ORTHO, ops=None, **kw) -> CorrelationLengths:
    kw.setdefault("n_boot", 30)
    return correlation_lengths(
        data, axes[0], axes[1], axes[2], angles, cell,
        symmetry_ops=parse_symmetry_ops(ops) if isinstance(ops, str) else ops, **kw)


def test_reads_a_peak_between_voxels():
    """A peak one voxel wide that falls between grid points is read to 3 %; the
    eight voxels around it hold as little as 69 % of it. A constant is read exactly."""
    grid = np.arange(21) - 10.0
    for offset in ((0.25, 0.4, 0.1), (0.5, 0.0, 0.0), (0.5, 0.5, 0.5)):
        r2 = sum((grid.reshape([-1 if a == b else 1 for b in range(3)]) - offset[a]) ** 2
                 for a in range(3))
        peak = np.exp(-0.5 * r2)
        at = np.array([[10.0 + o for o in offset]])
        assert _lanczos_read(peak, at)[0] == pytest.approx(1.0, abs=0.03)
    assert peak[10:12, 10:12, 10:12].max() < 0.69  # the last offset: half a voxel on each axis
    flat = np.full((9, 9, 9), 2.5, dtype=np.float32)
    assert _lanczos_read(flat, np.array([[4.3, 3.9, 4.5], [0.2, 8.0, 7.7]])) == pytest.approx(2.5)


def test_recovers_an_anisotropic_decay():
    """Three planted lengths along a, b, c of an orthorhombic cell, with no
    symmetry declared: six free components, the principal directions on the
    axes, and each length to 3 %."""
    data, axes = _orthorhombic()
    fit = _fit(data, axes)
    assert fit.xi == pytest.approx(XI, rel=0.03)
    assert fit.xi_axes == pytest.approx(XI, rel=0.03)
    assert all(lo <= x <= hi for lo, x, hi in zip(fit.xi_low, fit.xi, fit.xi_high))
    assert all(hi - lo < 0.1 * x for lo, x, hi in zip(fit.xi_low, fit.xi, fit.xi_high))
    assert np.abs(np.array(fit.directions_uvw)) == pytest.approx(np.eye(3), abs=0.05)
    assert fit.free_components == 6
    assert fit.grouped_by == "r ≡ −r only (no symmetry declared)"
    assert fit.n_vectors == 2 * fit.n_values  # r and −r are one value
    assert fit.n_features < fit.n_values  # the tail is in the noise, and fitted
    assert fit.power == 0.0 and fit.n_boot == 30
    assert fit.tensor == pytest.approx(np.diag(1.0 / np.square(XI)), abs=2e-3)
    # The envelope follows the features it was fitted to.
    strong = np.abs(fit.values) > 20
    assert fit.envelope(fit.rho[strong]) == pytest.approx(np.abs(fit.values[strong]), rel=0.1)


def test_the_sign_pattern_does_not_matter():
    """The envelope is of |ΔPDF|: all-positive features give the lengths of
    alternating ones."""
    data, axes = _volume(CELL, ORTHO, _exponential(XI))
    assert _fit(data, axes).xi == pytest.approx(_fit(*_orthorhombic()).xi, rel=0.02)


def test_declared_symmetry_holds_the_tensor_invariant():
    """mmm leaves the tensor three components, and its images are one value."""
    data, axes = _orthorhombic()
    plain, fit = _fit(data, axes), _fit(data, axes, ops=MMM)
    assert fit.free_components == 3
    assert fit.grouped_by == "declared symmetry (mmm: 8 operations, r ≡ −r)" or (
        fit.grouped_by.startswith("declared symmetry (") and "8 operations" in fit.grouped_by)
    assert fit.n_values < 0.4 * plain.n_values
    assert fit.xi == pytest.approx(XI, rel=0.03)
    off = fit.tensor - np.diag(np.diag(fit.tensor))
    assert np.abs(off).max() < 1e-12


def test_cubic_symmetry_leaves_one_length():
    data, axes = _volume((4.0, 4.0, 4.0), ORTHO, _exponential((7.0, 7.0, 7.0)),
                         sign=_alternating, shape=(121, 121, 121))
    fit = _fit(data, axes, cell=(4.0, 4.0, 4.0), ops=M3M)
    assert fit.free_components == 1
    assert fit.xi == pytest.approx((7.0, 7.0, 7.0), rel=0.03)
    assert fit.xi[0] == pytest.approx(fit.xi[2], rel=1e-9)


def test_hexagonal_cell_in_plane_and_along_c():
    """γ = 120°: one length in the plane, one along c. 6/mmm leaves two
    components, and the lengths along a and b are the in-plane one."""
    cell, angles = (5.0, 5.0, 8.0), (90.0, 90.0, 120.0)
    data, axes = _volume(cell, angles, _exponential((9.0, 9.0, 4.0)),
                         sign=lambda n: (-1.0) ** n[2])  # a sign pattern 6/mmm keeps
    fit = _fit(data, axes, cell, angles, ops=SIX_MMM)
    assert fit.free_components == 2
    assert fit.xi_axes == pytest.approx((9.0, 9.0, 4.0), rel=0.03)
    assert fit.xi == pytest.approx((9.0, 9.0, 4.0), rel=0.03)
    # Without the symmetry the same lengths come out of six free components.
    free = _fit(data, axes, cell, angles)
    assert free.free_components == 6
    assert free.xi_axes == pytest.approx((9.0, 9.0, 4.0), rel=0.05)


def test_principal_directions_off_the_axes():
    """The long direction along [1 1 0] of a cubic cell, not along an axis."""
    long_axis = np.array([1.0, 1.0, 0.0]) / np.sqrt(2.0)
    tensor = np.eye(3) / 4.0 ** 2 + (1 / 12.0 ** 2 - 1 / 4.0 ** 2) * np.outer(long_axis, long_axis)
    data, axes = _volume((4.0, 4.0, 4.0), ORTHO,
                         lambda r: float(np.exp(-np.sqrt(r @ tensor @ r))), sign=_alternating)
    fit = _fit(data, axes, cell=(4.0, 4.0, 4.0))
    assert fit.xi == pytest.approx((12.0, 4.0, 4.0), rel=0.04)
    assert abs(np.dot(fit.directions[0], long_axis)) > 0.999
    assert np.abs(fit.directions_uvw[0]) == pytest.approx((1.0, 1.0, 0.0), abs=0.03)
    # Along an axis ξ = 1/√(êᵀ·M·ê): between the two principal lengths.
    along_a = 1.0 / np.sqrt(tensor[0, 0])
    assert fit.xi_axes[0] == pytest.approx(along_a, rel=0.04)
    assert fit.xi_axes[2] == pytest.approx(4.0, rel=0.04)


def test_ornstein_zernike_power():
    """exp(−r/ξ)/r planted: power 1 returns ξ, and a plain exponential, which
    has to take up the 1/r, returns a shorter one."""
    xi = 8.0

    def envelope(r):
        length = float(np.linalg.norm(r))
        return 4.0 * np.exp(-length / xi) / length

    data, axes = _volume((4.0, 4.0, 4.0), ORTHO, envelope, sign=_alternating)
    kw = dict(cell=(4.0, 4.0, 4.0), isotropic=True)
    fit = _fit(data, axes, power=1.0, **kw)
    assert fit.xi == pytest.approx((xi, xi, xi), rel=0.04)
    assert fit.power == 1.0 and fit.free_components == 1
    assert _fit(data, axes, **kw).xi[0] < 0.85 * xi


def test_a_pair_difference_off_the_lattice():
    """Features at (½ ½ 0) + n decay with the planted lengths; the lattice
    vectors themselves hold nothing, and say so."""
    data, axes = _volume(CELL, ORTHO, _exponential(XI), difference=(0.5, 0.5, 0.0))
    fit = _fit(data, axes, differences=(0.5, 0.5, 0.0))
    assert fit.xi_axes == pytest.approx(XI, rel=0.04)
    assert fit.r_nearest == pytest.approx(np.hypot(2.0, 2.5), abs=1e-6)
    with pytest.raises(NoDecayMeasured, match="reach 4σ"):
        _fit(data, axes)


def test_noise_alone_measures_no_decay():
    data = (NOISE * np.random.default_rng(3).standard_normal((81, 81, 81))).astype(np.float32)
    axes = [(np.arange(81) - 40) * STEP] * 3
    with pytest.raises(NoDecayMeasured):
        _fit(data, axes)
    with pytest.raises(NoDecayMeasured, match="no spread"):
        _fit(np.zeros((21, 21, 21), dtype=np.float32), [(np.arange(21) - 10) * STEP] * 3)


def test_plateau_takes_what_does_not_decay():
    """A feature of constant size at every lattice vector (what Bragg intensity
    left by the punch looks like, 3σ or 6σ here) is the plateau, not a longer
    ξ; the decay on top of it is still found. Without one the plateau is nothing."""
    clean = _fit(*_orthorhombic())
    assert clean.plateau < 0.1 and clean.noise < 1.2
    rng = np.random.default_rng(5)
    data, axes = _volume(CELL, ORTHO,
                         lambda r: _exponential(XI)(r) + 6 * NOISE * rng.choice((0.5, 1.0)),
                         sign=_alternating)
    fit = _fit(data, axes)
    assert 3.0 < fit.plateau < 6.0
    assert fit.xi == pytest.approx(XI, rel=0.1)


def test_ceiling_names_the_shortest_limit():
    data, axes = _orthorhombic()
    fit = _fit(data, axes, n_boot=0)
    assert (fit.ceiling_from, fit.ceiling) == ("range", fit.r_range)
    assert fit.n_boot == 0 and np.isnan(fit.xi_low).all()
    assert fit.r_nearest == pytest.approx(4.0, abs=1e-6)  # one cell along a
    assert fit.r_range == pytest.approx(np.linalg.norm([20.0, 20.0, 18.9]), abs=1e-6)
    punched = _fit(data, axes, n_boot=0, punch_radius=0.1)
    assert (punched.ceiling_from, punched.ceiling) == ("punch", pytest.approx(10.0))
    # A Gaussian of FWHM 0.05 Å⁻¹: σ_Q = 0.05/2.3548, √2/σ_Q = 66.6 Å, past the range.
    assert _fit(data, axes, n_boot=0, resolution_fwhm=0.05).ceiling_from == "range"
    assert punched.xi == fit.xi and punched.resolution_sigma is None  # the punch is reported only
    # FWHM 0.2 Å⁻¹: √2/σ_Q = 16.65 Å. No vector past it is fitted, so it is the
    # ceiling; a shorter punch limit still wins.
    blurred = _fit(data, axes, n_boot=0, resolution_fwhm=0.2)
    assert (blurred.ceiling_from, blurred.ceiling) == ("resolution", pytest.approx(16.65, abs=0.01))
    assert 15.0 < blurred.r_range <= 16.66 and blurred.damping.min() >= MIN_DAMPING
    assert blurred.n_values < fit.n_values
    assert blurred.resolution_sigma == pytest.approx((0.2 / 2.3548,) * 3, rel=1e-4)
    assert _fit(data, axes, n_boot=0, resolution_fwhm=0.2, punch_radius=0.1).ceiling_from == "punch"
    # Three widths along a*, b*, c*: the widest sets the ceiling.
    wide_c = _fit(data, axes, n_boot=0, resolution_fwhm=(0.05, 0.05, 0.4), ops=MMM)
    assert (wide_c.ceiling_from, wide_c.ceiling) == ("resolution", pytest.approx(8.33, abs=0.01))
    # So wide that nothing is left to fit.
    with pytest.raises(NoDecayMeasured):
        _fit(data, axes, n_boot=0, resolution_fwhm=2.0)


def _third(n):
    """cos 2π k·n for k = (⅓ 0 0): +1, −½, −½ along a."""
    return float(np.cos(2 * np.pi * n[0] / 3))


def test_sign_pattern_from_a_propagation_vector():
    """Features that go +1, −½, −½ along a (k = ⅓ 0 0). Left to the scatter,
    the pattern costs a fifth of the long length; with k the lengths come back
    to 3 %, the scatter goes, and every feature has the pattern's sign. A
    wrong k is seen in the signs."""
    data, axes = _volume(CELL, ORTHO, _exponential(XI), sign=_third)
    plain = _fit(data, axes)
    assert plain.scatter > 0.25 and plain.xi[0] < 0.85 * XI[0]
    assert plain.modulation is None and plain.pattern_agreement is None
    assert (plain.pattern == 1.0).all() and (plain.damping == 1.0).all()

    fit = _fit(data, axes, modulation=(1 / 3, 0, 0))
    assert fit.xi_axes == pytest.approx(XI, rel=0.03)
    assert fit.scatter < 0.05
    assert fit.pattern_agreement == pytest.approx(1.0)
    assert fit.modulation == pytest.approx((1 / 3, 0, 0))
    assert sorted(set(np.round(np.abs(fit.pattern), 6))) == [0.5, 1.0]
    # The envelope is what a value is with the pattern divided out.
    strong = np.abs(fit.values) > 20
    assert fit.envelope(fit.rho[strong]) == pytest.approx(
        np.abs(fit.values[strong] / fit.pattern[strong]), rel=0.1)

    # mmm keeps k = (⅓ 0 0) up to its sign: the same pattern, fewer values.
    sym = _fit(data, axes, modulation=(1 / 3, 0, 0), ops=MMM)
    assert sym.xi_axes == pytest.approx(XI, rel=0.03) and sym.pattern_agreement == 1.0
    for wrong in ((0.5, 0, 0), (0, 1 / 3, 0)):
        assert 0.3 < _fit(data, axes, modulation=wrong, n_boot=0).pattern_agreement < 0.7
    with pytest.raises(ValueError, match="modulation"):
        _fit(data, axes, modulation=(np.nan, 0, 0))


def test_fits_only_where_the_pattern_is_strong():
    """Two waves: (⅓ ¼ 0), which mmm makes cos(2πx/3)·cos(2πy/4), and a quarter
    as much of (⅓ 0 0). On the rows where the first is zero (odd y) the map
    holds only the second. Given the first as the modulation, those rows are
    left out, the signs agree, and the lengths come back to 5 %; the scatter
    is the ±25 % the second wave adds to the rows kept."""
    def two_waves(n):
        along_a = np.cos(2 * np.pi * n[0] / 3)
        return float(along_a * (np.cos(2 * np.pi * n[1] / 4) + 0.25))

    data, axes = _volume(CELL, ORTHO, _exponential(XI), sign=two_waves)
    fit = _fit(data, axes, modulation=(1 / 3, 0.25, 0), ops=MMM)
    assert fit.xi_axes == pytest.approx(XI, rel=0.05)
    assert fit.pattern_agreement == 1.0
    assert np.abs(fit.pattern).min() >= MIN_PATTERN
    assert 0.1 < fit.scatter < 0.4
    everything = _fit(data, axes, ops=MMM, n_boot=0)
    assert 0.4 * everything.n_values < fit.n_values < 0.6 * everything.n_values
    # A wave that is weak everywhere it is read leaves nothing to fit.
    with pytest.raises(NoDecayMeasured, match="pattern"):
        _fit(data, axes, modulation=(0.25, 0.25, 0.25), ops=M3M, cell=(4.0, 4.0, 4.0), r_max=5.0)


def _damped(xi, fwhm):
    """exp(−ρ) times the damping of a Gaussian resolution of *fwhm* (Å⁻¹;
    one value or three along x, y, z): exp(−½·Σ σ_i²·r_i²), σ = FWHM/2.3548."""
    sigma = np.broadcast_to(np.asarray(fwhm, dtype=float), (3,)) / (2 * np.sqrt(2 * np.log(2)))
    decay = _exponential(xi)
    return lambda r: decay(r) * float(np.exp(-0.5 * ((sigma * r) ** 2).sum()))


@pytest.mark.parametrize("fwhm,short", [(0.05, 0.06), (0.1, 0.22), (0.2, 0.52)])
def test_resolution_is_corrected_for(fwhm, short):
    """A Gaussian resolution damps the features by exp(−σ_Q²·r²/2). Uncorrected,
    the 12 Å length reads 6 %, 22 % and 52 % short for a FWHM of 0.05, 0.1 and
    0.2 Å⁻¹ (√2/σ_Q of 67, 33 and 17 Å); with the width given it comes back to 3 %."""
    data, axes = _volume(CELL, ORTHO, _damped(XI, fwhm), sign=_alternating)
    assert _fit(data, axes, n_boot=0).xi[0] == pytest.approx((1 - short) * XI[0], rel=0.03)
    fit = _fit(data, axes, resolution_fwhm=fwhm)
    assert fit.xi_axes == pytest.approx(XI, rel=0.03)
    assert MIN_DAMPING <= fit.damping.min() < fit.damping.max() <= 1.0
    assert fit.damping == pytest.approx(np.exp(-0.5 * (fwhm / 2.3548 * fit.r) ** 2), rel=1e-3)


def test_anisotropic_resolution_with_a_sign_pattern():
    """Three widths along a*, b*, c* and the period-3 pattern together."""
    widths = (0.1, 0.05, 0.15)
    data, axes = _volume(CELL, ORTHO, _damped(XI, widths), sign=_third)
    assert _fit(data, axes, n_boot=0).xi[0] < 0.7 * XI[0]
    fit = _fit(data, axes, resolution_fwhm=widths, modulation=(1 / 3, 0, 0), ops=MMM)
    assert fit.xi_axes == pytest.approx(XI, rel=0.03)
    assert fit.pattern_agreement == 1.0
    assert (fit.ceiling_from, fit.ceiling) == ("resolution", pytest.approx(22.2, abs=0.05))
    with pytest.raises(ValueError, match="widths"):
        _fit(data, axes, resolution_fwhm=(0.1, -0.1, 0.1))


def test_r_max_and_the_bootstrap_seed():
    data, axes = _orthorhombic()
    near = _fit(data, axes, r_max=15.0)
    assert near.r_range <= 15.0 and near.n_values < _fit(data, axes, n_boot=0).n_values
    assert near.xi == pytest.approx(XI, rel=0.05)
    again, other = _fit(data, axes, r_max=15.0), _fit(data, axes, r_max=15.0, seed=1)
    assert again.xi_low == near.xi_low and again.xi_high == near.xi_high
    assert other.xi == near.xi and other.xi_low != near.xi_low


def test_refuses_what_it_cannot_fit():
    data, axes = _orthorhombic()
    with pytest.raises(TooManyVectors):
        _fit(data, axes, max_vectors=100)
    with pytest.raises(ValueError, match="3-D"):
        correlation_lengths(data[0], axes[0], axes[1], axes[2], ORTHO, CELL)
    with pytest.raises(ValueError, match="power"):
        _fit(data, axes, power=-1.0)
    with pytest.raises(ValueError, match="min_sigma"):
        _fit(data, axes, min_sigma=0.0)
    with pytest.raises(ValueError, match="cell lengths"):
        _fit(data, axes, cell=(4.0, 0.0, 6.3))


def test_through_the_transform():
    """Planted in reciprocal space: I(h) = c + Σ_n α_n·cos 2π h·n with
    α_n = ±exp(−ρ_n), lengths 1.5, 1.0 and 0.7 cells, plus noise, taken
    through :func:`compute_delta_pdf` with its default window. The ΔPDF's
    voxels are a/8.1, so its lattice vectors fall between grid points. The
    lengths come back to 3 %."""
    a, per_cell = 4.0, 10
    xi_cells = np.array([1.5, 1.0, 0.7])
    n = np.arange(-per_cell // 2, per_cell // 2)
    grid = np.stack(np.meshgrid(n, n, n, indexing="ij"), axis=-1).astype(float)
    alpha = np.exp(-np.sqrt(((grid / xi_cells) ** 2).sum(-1))) * (-1.0) ** grid.sum(-1)
    alpha[(grid == -per_cell // 2).any(-1)] = 0.0  # no partner at +5: keep α_n = α_−n
    alpha[per_cell // 2, per_cell // 2, per_cell // 2] = 0.0  # n = 0 is no pair
    # One reciprocal cell on h = j/10, then the 81 points of h = −4 … 4 (period 1).
    one_cell = np.fft.fftn(np.fft.ifftshift(alpha)).real
    index = np.arange(81) % per_cell
    intensity = 5.0 + one_cell[np.ix_(index, index, index)]
    intensity += 2.0 * np.random.default_rng(0).standard_normal(intensity.shape)
    vol = HKLVolume.from_arrays(intensity, (-4, 4), (-4, 4), (-4, 4),
                                ub_matrix=(2 * np.pi / a) * np.eye(3))
    dpdf = compute_delta_pdf(vol)
    step = float(dpdf.x_axis[1] - dpdf.x_axis[0])
    assert a / step == pytest.approx(8.1)

    fit = correlation_lengths(dpdf.data, dpdf.x_axis, dpdf.y_axis, dpdf.z_axis,
                              dpdf.cell_angles, (a, a, a), r_max=4.5 * a, n_boot=30,
                              symmetry_ops=parse_symmetry_ops(MMM))
    assert np.array(fit.xi_axes) / a == pytest.approx(xi_cells, rel=0.03)
    assert fit.free_components == 3
    assert 0 < fit.n_features < fit.n_values


def test_pattern_and_resolution_through_the_transform():
    """As above with α_n = cos(2π n₁/3)·exp(−ρ_n)·exp(−σ_Q²·r_n²/2), a
    resolution of FWHM 0.08 Å⁻¹, on 12 points per reciprocal cell. The long
    length reads 17 % short with neither given, 8 % short with the pattern
    alone, and to 3 % with both."""
    a, per_cell, fwhm = 4.0, 12, 0.08
    xi_cells = np.array([1.5, 1.0, 0.7])
    n = np.arange(-per_cell // 2, per_cell // 2)
    grid = np.stack(np.meshgrid(n, n, n, indexing="ij"), axis=-1).astype(float)
    sigma_q = fwhm / (2 * np.sqrt(2 * np.log(2)))
    alpha = (np.exp(-np.sqrt(((grid / xi_cells) ** 2).sum(-1)))
             * np.cos(2 * np.pi * grid[..., 0] / 3)
             * np.exp(-0.5 * sigma_q ** 2 * a * a * (grid ** 2).sum(-1)))
    alpha[(grid == -per_cell // 2).any(-1)] = 0.0
    alpha[per_cell // 2, per_cell // 2, per_cell // 2] = 0.0
    one_cell = np.fft.fftn(np.fft.ifftshift(alpha)).real
    index = np.arange(97) % per_cell  # h = −4 … 4 in steps of 1/12
    intensity = 5.0 + one_cell[np.ix_(index, index, index)]
    intensity += 2.0 * np.random.default_rng(0).standard_normal(intensity.shape)
    vol = HKLVolume.from_arrays(intensity, (-4, 4), (-4, 4), (-4, 4),
                                ub_matrix=(2 * np.pi / a) * np.eye(3))
    dpdf = compute_delta_pdf(vol)

    def fit(**kw):
        return correlation_lengths(dpdf.data, dpdf.x_axis, dpdf.y_axis, dpdf.z_axis,
                                   dpdf.cell_angles, (a, a, a), r_max=5.5 * a, n_boot=30,
                                   symmetry_ops=parse_symmetry_ops(MMM), **kw)

    assert fit().xi_axes[0] / a == pytest.approx(0.83 * 1.5, rel=0.03)
    pattern_only = fit(modulation=(1 / 3, 0, 0))
    assert pattern_only.xi_axes[0] / a == pytest.approx(0.92 * 1.5, rel=0.03)
    both = fit(modulation=(1 / 3, 0, 0), resolution_fwhm=fwhm)
    assert np.array(both.xi_axes) / a == pytest.approx(xi_cells, rel=0.03)
    assert both.pattern_agreement == 1.0 and both.scatter < 0.1
