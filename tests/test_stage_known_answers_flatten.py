# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Known answers through the flatten's stage function, ``pipeline.flatten``.

The stage is called as ``run_pipeline`` calls it: the backfill's output (every
voxel measured but an unmeasured region open to the box faces, 0 and masked)
and its :class:`~nebula3d.pipeline.FlattenParams`, with a progress callback.
The volume is a planted radial background B(|Q|) (|Q| from a hexagonal UB),
a localized diffuse feature F (a Gaussian in h, k, l) and normal noise of
standard deviation s from a seeded generator, and below the fit range a
low-|Q| halo (a beam halo, small-angle scattering) that the model must not
see.  Two modes: the default (the ``model`` estimator without an ion: a
constant) on a constant background, also with the floor at the 20th
percentile, and ``q2_term`` (constant + b·Q²) on a background rising as Q²,
the |Q| range kept below the fit range's end, so the Q² term is never held.
A last input has no background at all.

The known answer follows the documented rule (``radial_flatten``): each |Q|
shell's floor is its ``floor_percentile`` (p, 25 % by default), the model is
fitted by least squares to the floors of the shells in ``fit_q_range`` at
their centres, and the fitted curve is
subtracted at each voxel's |Q|.  For this input each shell's floor converges,
as its voxels grow in number, to the p-quantile of the shell's distribution:
the mixture of N(B(Q_v) + F_v + H_v, s²) over its voxels v (H the halo),
which is computed here
exactly (bisection on the mixture's distribution function).  Fitted through
those quantiles, the model gives the expected removal.  It is the planted
background plus the floor's offset Φ⁻¹(p)·s (−0.674·s; the floor lies below
the noise's mean by design, as test_radial_flatten pins), up to a bound from
the feature and from B's spread within a shell; that relation is checked too.
Masked voxels are not compared: they are no part of this known answer.
"""

from __future__ import annotations

import dataclasses
import functools
from dataclasses import dataclass

import numpy as np
import pytest
from scipy.special import ndtr, ndtri

from nebula3d import pipeline
from nebula3d.core import HKLVolume
from nebula3d.utils import ub_from_lattice

N = 61
AXIS = (np.arange(N) - 30) * 0.1  # h, k, l from −3 to 3 r.l.u.
UB = ub_from_lattice(4.2, 4.2, 6.5, 90.0, 90.0, 120.0)
NOISE = 0.3  # s
FEATURE = (2.0, (1.2, 0.7, 0.4), 0.15)  # amplitude, centre (h, k, l), width (r.l.u.)
#: The halo, HALO·(1 − Q/q_h)² below q_h and 0 above it: q_h is short of the
#: fit range's start, so no fitted shell holds any of it.  Its amplitude is
#: the input's, set for the halo to matter: a fit over every shell would take
#: it in and move by many times its tolerance (the last negative control).
HALO = 24.0
HALO_END = 0.9 * pipeline.FlattenParams().fit_q_range[0]  # type: ignore[index]


@dataclass(frozen=True)
class Case:
    const: float  # the planted background, const + b2·Q²
    b2: float
    q2_term: bool  # the stage's mode
    seed: int
    percentile: float = 25.0  # the stage's floor_percentile


CASES = {
    "constant": Case(const=2.0, b2=0.0, q2_term=False, seed=641_021),
    "rising-q2": Case(const=1.0, b2=0.08, q2_term=True, seed=641_022),
    "zero": Case(const=0.0, b2=0.0, q2_term=False, seed=641_023),
    "constant-p20": Case(const=2.0, b2=0.0, q2_term=False, seed=641_024, percentile=20.0),
}
PRECISIONS = {"float64": np.float64, "float32": np.float32}


@functools.cache
def _grid() -> tuple[np.ndarray, np.ndarray]:
    """|Q| (Å⁻¹) of every voxel, |UB·(h, k, l)|, and the feature F."""
    h, k, l_ = np.meshgrid(AXIS, AXIS, AXIS, indexing="ij")
    hkl = np.stack([h.ravel(), k.ravel(), l_.ravel()])
    q = np.sqrt(np.square(UB @ hkl).sum(axis=0)).reshape(h.shape)
    amp, (h0, k0, l0), w = FEATURE
    feature = amp * np.exp(-((h - h0) ** 2 + (k - k0) ** 2 + (l_ - l0) ** 2) / (2 * w * w))
    return q, feature


def _halo(q: np.ndarray) -> np.ndarray:
    return HALO * np.square(np.clip(1.0 - q / HALO_END, 0.0, None))


def _measured() -> np.ndarray:
    """Measured everywhere but an open gap: the top L planes and a wedge."""
    m = np.ones((N, N, N), dtype=bool)
    m[:, :, -6:] = False
    m[AXIS > 2.0, :, :] &= ~(AXIS < -2.0)[:, None]
    return m


def _background(case: Case, q: np.ndarray, scale: float = 1.0) -> np.ndarray:
    return scale * (case.const + case.b2 * q * q)


def _input(case: Case, dtype: type) -> tuple[HKLVolume, np.ndarray]:
    """The backfill's output: B + F + H + noise where measured, 0 and masked in the gap."""
    q, feature = _grid()
    noise = np.random.default_rng(case.seed).normal(0.0, NOISE, q.shape)
    measured = _measured()
    data = np.where(measured, _background(case, q) + feature + _halo(q) + noise, 0.0)
    data = data.astype(dtype)
    sigma = np.where(measured, NOISE, 0.0).astype(dtype)
    vol = HKLVolume(data=data, sigma=sigma, mask=measured, h_axis=AXIS, k_axis=AXIS,
                    l_axis=AXIS, ub_matrix=UB)
    return vol, noise


def _params(case: Case) -> pipeline.FlattenParams:
    return pipeline.FlattenParams(q2_term=case.q2_term, floor_percentile=case.percentile)


def _run(vol: HKLVolume, params: pipeline.FlattenParams) -> HKLVolume:
    """``pipeline.flatten`` as ``run_pipeline`` calls it."""
    events: list[tuple] = []
    return pipeline.flatten(vol, params, progress=lambda *a: events.append(a))


# ---------------------------------------------------------------------------
# The expected removal and its tolerance
# ---------------------------------------------------------------------------
@dataclass
class Expected:
    removed: np.ndarray  # the model through the shells' population floors, at each voxel
    tol: np.ndarray  # how far the stage's removal may lie from it (sampling)
    offset_bound: np.ndarray  # how far it may lie from B + Φ⁻¹(p)·s (the estimator)
    leverage: np.ndarray  # Σ_b |(x(Q)ᵀW)_b|: how much a shift of every floor moves the fit


def _design(q: np.ndarray, q2: bool) -> np.ndarray:
    """The model's columns at *q*: 1, and Q² in the q2_term mode (no ion)."""
    cols = [np.ones_like(q)] + ([q * q] if q2 else [])
    return np.stack(cols, axis=-1)


def _floor_fit(case: Case, scale: float, params: pipeline.FlattenParams) -> Expected:
    """The documented rule on the population, and its sampling tolerance.

    Shells (``radial_flatten.shell_edges``): ``q_step`` apart from the smallest
    to the largest |Q| of the measured voxels; a shell with fewer than
    ``min_count`` of them gets no floor.  Floor of shell b: the p-quantile
    x_b of the mixture of N(μ_v, s²), μ_v = B_v + F_v + H_v, over its N_b voxels.
    The model: least squares through (centre_b, x_b) over the shells in
    ``fit_q_range``, coef = W·x with W = (XᵀX)⁻¹Xᵀ; the removal at Q is
    x(Q)ᵀ·coef.

    Tolerance, from the noise and the voxels per shell.  The stage's floor is
    the sample p-quantile of the N_b noisy values.  The values are
    independent, so the empirical distribution function at x_b has variance
    Σ F_v(1 − F_v)/N_b² ≤ p(1 − p)/N_b (F_v(1 − F_v) is concave), and the
    sample quantile is about normal with standard deviation
    sd_b ≤ √(p(1 − p)/N_b) / f_b, f_b the mixture's density at x_b.  Through
    the fit, the removal's error at Q is x(Q)ᵀ·W·δ with δ_b independent:
    sd(Q)² = x(Q)ᵀ·W·diag(sd_b²)·Wᵀ·x(Q).  Bounded at every Q at once by
    5·sd(Q): with k model terms, |x(Q)ᵀ·Δ| ≤ sd(Q)·√(ΔᵀC⁻¹Δ) (Cauchy–Schwarz,
    Scheffé) and ΔᵀC⁻¹Δ ~ χ²_k, so it fails with probability P(χ²_k > 25):
    5.7e-7 for the constant, 3.7e-6 with Q².  np.percentile interpolates
    between neighbouring order statistics, about 1/(N_b·f_b) apart; two such
    gaps a shell (that, the quantile's O(1/N) bias, and a voxel at a shell
    edge binned to the other side) are added in absolute value through the
    fit: Σ_b |(x(Q)ᵀW)_b|·2/(N_b·f_b).
    """
    q, feature = _grid()
    background = _background(case, q, scale)
    measured = _measured()
    s, p = NOISE, params.floor_percentile / 100.0
    qv, mu = q[measured], (background + feature + _halo(q))[measured]
    edges = np.arange(qv.min(), qv.max() + params.q_step, params.q_step)
    centres = 0.5 * (edges[:-1] + edges[1:])
    nb = centres.size
    b = np.clip(np.digitize(qv, edges) - 1, 0, nb - 1)
    count = np.bincount(b, minlength=nb).astype(np.float64)
    full = count >= params.min_count
    # x_b by bisection: the mean of Φ((x − μ_v)/s) over the shell is p
    lo = np.full(nb, mu.min() - 10 * s)
    hi = np.full(nb, mu.max() + 10 * s)
    for _ in range(64):
        mid = 0.5 * (lo + hi)
        cdf = np.bincount(b, weights=ndtr((mid[b] - mu) / s), minlength=nb)
        below = cdf < p * count
        lo, hi = np.where(below, mid, lo), np.where(below, hi, mid)
    x = 0.5 * (lo + hi)
    zv = (x[b] - mu) / s
    dens = np.bincount(b, weights=np.exp(-0.5 * zv * zv), minlength=nb)
    dens = dens / (np.sqrt(2 * np.pi) * s * np.maximum(count, 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        sd = np.sqrt(p * (1 - p) / count) / dens
        gap = 2.0 / (count * dens)
    fit_lo, fit_hi = params.fit_q_range or (-np.inf, np.inf)
    sel = full & (centres >= fit_lo) & (centres <= fit_hi)
    assert sel.sum() >= 10
    xs = _design(centres[sel], params.q2_term)
    w = np.linalg.solve(xs.T @ xs, xs.T)  # coef = w @ x_b
    coef = w @ x[sel]
    cov = w @ np.diag(sd[sel] ** 2) @ w.T

    # How far the population floor may lie from B(centre) + Φ⁻¹(p)·s: the
    # p-quantile of a mixture lies between its components' smallest and
    # largest p-quantiles.  No μ_v is below min B_v in the shell; all but the
    # fraction φ_b of voxels where F_v > ε have μ_v ≤ max B_v + ε, so
    # (1 − φ_b)·Φ((x − max B − ε)/s) ≤ p and x ≤ max B + ε + s·Φ⁻¹(p/(1 − φ_b)).
    # (No fitted shell holds any of the halo.)
    # B + Φ⁻¹(p)·s is in the model's span, so the fit gives it back, and the
    # expected removal lies within Σ_b |(x(Q)ᵀW)_b|·δ_b of it.
    eps = 0.01 * s
    bv = background[measured]
    bmin = np.full(nb, np.inf)
    bmax = np.full(nb, -np.inf)
    np.minimum.at(bmin, b, bv)
    np.maximum.at(bmax, b, bv)
    frac = np.bincount(b, weights=(feature[measured] > eps).astype(float),
                       minlength=nb) / np.maximum(count, 1)
    z = ndtri(p)
    b_centre = _background(case, centres, scale)
    with np.errstate(divide="ignore"):
        top = np.where(frac < 1 - p, ndtri(np.minimum(p / (1 - frac), 1.0)), np.inf)
    upper = bmax + eps + s * top - (b_centre + z * s)
    lower = bmin - b_centre
    delta = np.maximum(np.abs(upper), np.abs(lower))

    removed = np.zeros(q.shape)
    tol = np.zeros(q.shape)
    offset = np.zeros(q.shape)
    leverage = np.zeros(q.shape)
    flat = (removed.reshape(-1), tol.reshape(-1), offset.reshape(-1), leverage.reshape(-1))
    qf = q.reshape(-1)
    for lo_i in range(0, qf.size, 20_000):
        xq = _design(qf[lo_i:lo_i + 20_000], params.q2_term)
        wq = np.abs(xq @ w)
        flat[0][lo_i:lo_i + 20_000] = xq @ coef
        flat[1][lo_i:lo_i + 20_000] = (5 * np.sqrt(np.einsum("ni,ij,nj->n", xq, cov, xq))
                                       + wq @ gap[sel])
        flat[2][lo_i:lo_i + 20_000] = wq @ delta[sel]
        flat[3][lo_i:lo_i + 20_000] = wq.sum(axis=1)
    return Expected(removed=removed, tol=tol, offset_bound=offset, leverage=leverage)


@functools.cache
def _expected(name: str, scale: float = 1.0, fit_range: bool = True) -> Expected:
    case = CASES[name]
    params = _params(case)
    if not fit_range:
        params = dataclasses.replace(params, fit_q_range=None)
    return _floor_fit(case, scale, params)


def _worst(actual: np.ndarray, expected: np.ndarray, tol: np.ndarray) -> float:
    """The largest |actual − expected| / tol: ≤ 1 is a pass of the known answer."""
    return float((np.abs(actual - expected) / tol).max())


@dataclass
class Flattened:
    data_in: np.ndarray  # a copy (low-memory mode subtracts in place)
    vol_in: HKLVolume
    out: HKLVolume
    noise: np.ndarray
    float32: bool


def _flattened(name: str, precision: str = "float64") -> Flattened:
    case, dtype = CASES[name], PRECISIONS[precision]
    vol, noise = _input(case, dtype)
    data_in = vol.data.copy()
    sigma_in, mask_in = vol.sigma.copy(), vol.mask.copy()
    out = _run(vol, _params(case))
    vol_in = HKLVolume(data=data_in, sigma=sigma_in, mask=mask_in, h_axis=AXIS,
                       k_axis=AXIS, l_axis=AXIS, ub_matrix=UB)
    return Flattened(data_in=data_in, vol_in=vol_in, out=out, noise=noise,
                     float32=dtype == np.float32)


def _float32_tol(r: Flattened, exp: Expected) -> np.ndarray | float:
    """In float32 each stored value is within half a step of the float64 it
    stands for, a step at most that at the largest |value|: the floors move
    by at most half of it, the fit by leverage times that, and the input and
    output values compared each by half a step more."""
    if not r.float32:
        return 0.0
    step = float(np.spacing(np.float32(np.abs(r.data_in).max())))
    return step * (0.5 * exp.leverage + 1.0)


each = pytest.mark.parametrize("name", list(CASES))
memory = pytest.mark.parametrize("memory", ["native", "low-memory"])
both = pytest.mark.parametrize("precision", list(PRECISIONS))


# ---------------------------------------------------------------------------
# The known answers
# ---------------------------------------------------------------------------
def test_the_flatten_defaults_these_tests_describe():
    p = pipeline.FlattenParams()
    assert (p.estimator, p.ion, p.q2_term) == ("model", None, False)
    assert p.floor_percentile == 25  # the docstrings' 25 % and −0.674·s
    assert p.fit_q_range is not None and HALO_END < p.fit_q_range[0]


@each
def test_the_floor_rule_on_the_planted_input_is_the_background_and_its_offset(name):
    """The expected removal itself (no stage): the planted background plus the
    floor's offset Φ⁻¹(p)·s, within the estimator's bound."""
    case = CASES[name]
    q, _ = _grid()
    exp = _expected(name)
    p = _params(case).floor_percentile / 100.0
    planted = _background(case, q) + ndtri(p) * NOISE
    m = _measured()
    assert (np.abs(exp.removed - planted)[m] <= exp.offset_bound[m]).all()


@each
@both
@memory
def test_the_removed_background_is_the_planted_one_by_the_floor_rule(name, precision, memory,
                                                                    monkeypatch):
    if memory == "low-memory":
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    r = _flattened(name, precision)
    exp = _expected(name)
    m = r.vol_in.mask
    removed = r.data_in.astype(np.float64) - r.out.data.astype(np.float64)
    tol = exp.tol + _float32_tol(r, exp)
    assert _worst(removed[m], exp.removed[m], tol[m]) <= 1.0
    np.testing.assert_array_equal(r.out.mask, r.vol_in.mask)
    assert r.out.sigma.tobytes() == r.vol_in.sigma.tobytes()


@each
def test_the_planted_feature_survives(name):
    """Over the feature (F above 1e-3 of its peak), what the flatten leaves,
    less the known noise and the pedestal the floor rule leaves (B minus the
    expected removal), is the planted feature: its integral within the sum of
    the removal's tolerance over those voxels."""
    case = CASES[name]
    q, feature = _grid()
    r = _flattened(name)
    exp = _expected(name)
    region = r.vol_in.mask & (feature > 1e-3 * FEATURE[0])
    left = r.out.data - r.noise - (_background(case, q) - exp.removed)
    assert abs(left[region].sum() - feature[region].sum()) <= exp.tol[region].sum()


def test_with_no_background_only_the_floor_offset_is_removed():
    """No pedestal planted: the stage removes Φ⁻¹(p)·s (the floor of the noise,
    by the documented rule) and nothing beyond it, within the same bounds."""
    r = _flattened("zero")
    exp = _expected("zero")
    m = r.vol_in.mask
    removed = r.data_in - r.out.data
    p = _params(CASES["zero"]).floor_percentile / 100.0
    offset = ndtri(p) * NOISE
    assert (np.abs(removed - offset)[m] <= (exp.tol + exp.offset_bound)[m]).all()


# ---------------------------------------------------------------------------
# Negative controls: the comparison can fail
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["constant", "rising-q2"])
def test_the_comparison_rejects_twice_the_background(name):
    r = _flattened(name)
    wrong = _expected(name, scale=2.0)
    m = r.vol_in.mask
    removed = r.data_in - r.out.data
    assert _worst(removed[m], wrong.removed[m], wrong.tol[m]) > 1.0


@pytest.mark.parametrize("name", ["constant", "rising-q2"])
def test_the_comparison_rejects_a_fit_over_every_shell(name):
    """The same rule with no fit range takes the halo's shells in: that is not
    what the stage removes."""
    r = _flattened(name)
    wrong = _expected(name, fit_range=False)
    m = r.vol_in.mask
    removed = r.data_in - r.out.data
    assert _worst(removed[m], wrong.removed[m], wrong.tol[m]) > 1.0


def test_the_comparison_rejects_the_background_without_the_floor_offset():
    """The planted background itself is not what the floor rule removes."""
    q, _ = _grid()
    r = _flattened("constant")
    exp = _expected("constant")
    m = r.vol_in.mask
    removed = r.data_in - r.out.data
    assert _worst(removed[m], _background(CASES["constant"], q)[m], exp.tol[m]) > 1.0
