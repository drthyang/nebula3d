# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Correlation lengths from a 3D-ΔPDF: how fast a correlation dies with distance.

A pair correlation that repeats from cell to cell shows in the ΔPDF as a
feature at an interatomic vector d and at every lattice translation of it,
d + n. Short-range order makes those features weaker with distance, and the
length over which they fade is the correlation length ξ. This module reads
the ΔPDF at the translations of one kind of pair vector and fits the envelope

    |ΔPDF(r)| = E(r) · [ A · exp(−ρ) · ρ^(−p) · |c(r)| + b ],    ρ² = rᵀ · M · r,

with r in Å in an orthonormal frame (â along x, b̂ in the xy plane) and M a
symmetric positive tensor in Å⁻². Along a unit vector ê the amplitude falls
as exp(−t / ξ_ê) with ξ_ê = 1 / √(êᵀ·M·ê), so M's eigenvectors are the
principal directions and its eigenvalues are 1/ξ² along them. *p* is 0 for a
plain exponential (the default); (d − 1)/2 gives the Ornstein–Zernike form
of a correlation in d dimensions (p = 1: exp(−r/ξ)/r, the transform of a
Lorentzian peak 1/(κ² + q²) of half-width κ = 1/ξ in three dimensions).
*b* is a plateau: what the vectors hold that does not decay inside the
volume. *c* is the correlation's sign pattern and *E* the damping by the
instrument's resolution; both are 1 unless the caller gives them (below).

- **What is read.** The value at each vector, between voxels by a Lanczos
  kernel (``LANCZOS`` voxels each way along each axis). The ΔPDF's features
  are about one voxel wide with the default window, so reading the nearest
  voxel, or linearly between voxels, loses up to a third of a feature that
  falls between grid points, by an amount that drifts with distance and
  would bias the decay.
- **Signs.** The envelope is fitted to the size |ΔPDF|. A correlation with
  a propagation vector k (``modulation``, in r.l.u.) changes sign and size
  from vector to vector as c(r) = cos 2π k·u, u the vector in fractions of
  the cell: with k = (⅓ 0 0) the features along a go −½, −½, +1. With the
  declared symmetry c is the mean over the images of k, the pattern a
  symmetrised volume holds. The sizes are fitted with |c|, and
  ``pattern_agreement`` is the share of the features whose sign is c's: near
  1 when k is right (near 0 when the whole pattern is inverted), near ½
  when it is not the pattern. The plateau is not modulated. Only the
  vectors where |c| is at least ``MIN_PATTERN`` are fitted: where one wave's
  pattern is weak, a feature is set by what that wave leaves out (a second
  component of the correlation, say), and on a measured map those features
  made the lengths jump between settings. Without ``modulation`` the pattern
  is left to the scatter.
- **Resolution.** A resolution function that is a Gaussian in Q, of
  standard deviation σ_Q, multiplies the whole ΔPDF by
  E(r) = exp(−σ_Q²·r²/2): the features fade faster than the correlation
  does, and an uncorrected ξ is too short (on constructed volumes by 6 %
  at ξ = 0.18·√2/σ_Q and by 22 % at 0.36). With ``resolution_fwhm`` (Å⁻¹;
  one value, or three: the widths on straight cuts along a*, b* and c*)
  the fit carries E, and leaves out the vectors where E is below 1/e
  (``MIN_DAMPING``): there the features are mostly noise, and on measured
  maps fitting them made the lengths swing. Give the measured width of a
  sharp Bragg peak in the same volume: it holds the voxel's width too.
- **Independent values.** r and −r are one value. With the point group the
  data were symmetrised with (``symmetry_ops``), all images of a vector are
  one value, their mean, and M is held invariant under the group, which
  leaves it as many free components as the group allows (one for cubic, two
  for tetragonal and hexagonal, three for orthorhombic, six with none).
- **Noise.** Every vector in the volume is fitted, those with no visible
  feature too, since keeping only the visible ones would select upward
  fluctuations in the tail and lengthen ξ. The size of a value μ with
  Gaussian noise follows a folded normal distribution, and the fit maximises
  its likelihood, in units of σ, the ΔPDF's robust spread outside the
  origin's disk. The envelope is the features' root-mean-square size R. An
  angle φ splits it into a mean R·cos φ, the part every feature has, and a
  spread R·sin φ from feature to feature, so the variance is
  s₀² + (R·sin φ)². ``scatter`` is sin φ: 0 when every feature sits on the
  envelope, 1 when the sizes are spread about zero (correlations that change
  sign and size from shell to shell). Whatever the scatter, the envelope
  keeps one meaning. The fit is started at both ends (``START_ANGLES``) and
  the likelier is kept. s₀ is the noise of one value: below 1 when a value
  is a mean over images, and because reading between voxels averages them.
- **The plateau.** A feature of constant size at every vector is a
  correlation that does not decay inside the volume: long-range order, or
  Bragg intensity the punch left, which is the same thing to a ΔPDF. Without
  a term for it the fit would take it for a long ξ. A plateau of a few σ or
  more says the decay was measured on top of one, and is worth a look at
  the punch before the lengths are read.
- **Uncertainty.** The 16th and 84th percentiles over bootstrap resamples of
  the independent values. It covers the scatter about the envelope, not a
  wrong model and not the limits below.
- **What cannot be measured.** A ξ at or above ``ceiling`` is not
  distinguished from no decay: the vectors fitted reach no further
  (``"range"``); the reciprocal-space peak of a longer correlation is
  narrower than the Bragg punch and was removed with the Bragg peak
  (``"punch"``, 1 / the punch radius); or the resolution's damping is down
  to 1/e at √2/σ_Q (with three widths, σ_Q in the direction where the peak
  is widest; in the others vectors past it can be fitted) (``"resolution"``, also
  when it is what ended the range). The last two are reported only when the caller gives
  the radius and the width. The fit corrects for the resolution, not for
  the punch.

The amplitudes are relative: the ΔPDF carries no absolute scale, so A is in
units of σ and only the decay is physical.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import optimize

from nebula3d.analysis.delta_pdf import _unit_axes
from nebula3d.analysis.dpdf_features import TooManyVectors, _grouping, sigma_outside_origin
from nebula3d.utils.counting import bincount

__all__ = ["CorrelationLengths", "LANCZOS", "MIN_DAMPING", "MIN_PATTERN", "NoDecayMeasured",
           "correlation_lengths", "width_warning"]

#: The Lanczos kernel's half-width in voxels: a value between voxels is read
#: from the 2·LANCZOS voxels around it along each axis.
LANCZOS = 3

#: Positions read at a time: the working arrays stay near 15 MB.
READ_CHUNK = 8192

#: A decay faster than this many e-folds before the nearest vector is not
#: looked for: nothing would be left of it at any vector read.
MAX_EFOLDS_TO_NEAREST = 10.0

#: The fit is started with the sizes close to the envelope and spread widely
#: about it (the angle φ of the objective), and the likelier end is kept.
START_ANGLES = (0.3, 1.2)

#: With a modulation, a vector is fitted only where the pattern |c| is at least
#: this. Where one wave's pattern is weak, a feature's size and sign are set by
#: what that wave leaves out (a second component of the correlation, say), and
#: the envelope has nothing to say about it.
MIN_PATTERN = 0.4

#: With a resolution, a vector is fitted only where the damping E is at least
#: this: further out the features are mostly noise, and a fit there is of
#: noise divided by a small number.
MIN_DAMPING = float(np.exp(-1.0))

#: Gaussian FWHM = 2·√(2·ln 2)·σ.
_FWHM_PER_SIGMA = 2.0 * np.sqrt(2.0 * np.log(2.0))

_LOG2 = float(np.log(2.0))

#: The fit's parameters before the tensor's: log A, log f, log s₀, log b.
N_SCALARS = 4
_TRIL = np.tril_indices(3)

Vector = tuple[float, float, float]


class NoDecayMeasured(ValueError):
    """Too few of the vectors read hold a feature to fit a decay to."""


@dataclass(frozen=True)
class CorrelationLengths:
    """:func:`correlation_lengths`' result. Lengths in Å, amplitudes in σ."""

    xi: Vector  # along the principal directions, longest first
    xi_low: Vector  # bootstrap 16th percentile of each
    xi_high: Vector  # bootstrap 84th percentile of each
    directions: tuple[Vector, Vector, Vector]  # unit vectors, orthonormal frame (â ∥ x, b̂ in xy)
    directions_uvw: tuple[Vector, Vector, Vector]  # the same along a, b, c; largest component ±1
    xi_axes: Vector  # along a, b, c
    xi_axes_low: Vector
    xi_axes_high: Vector
    tensor: NDArray[np.float64]  # M (Å⁻²), orthonormal frame
    amplitude: float  # A of the envelope A·exp(−ρ)·ρ^(−power) + plateau, where |c| = E = 1
    power: float
    plateau: float  # b: the size that does not decay inside the volume
    scatter: float  # the share of the envelope that is spread: 0 (none) to 1 (all)
    noise: float  # s₀: the noise of one value, in σ
    sigma: float  # robust σ of the ΔPDF outside the origin's disk
    origin_radius: float  # the origin's disk, left out
    min_sigma: float  # a value at or above this many σ counts as a feature
    n_vectors: int  # vectors read (outside the origin's disk)
    n_values: int  # independent values fitted
    n_features: int  # of them, at or above min_sigma
    free_components: int  # of M, under the grouping
    grouped_by: str
    r_nearest: float  # the shortest vector fitted
    r_range: float  # the longest
    ceiling: float  # a ξ at or above this is not distinguished from no decay
    ceiling_from: str  # "range", "punch" or "resolution"
    n_boot: int  # bootstrap fits that converged
    r: NDArray[np.float64]  # |r| of each independent value
    rho: NDArray[np.float64]  # the fitted ρ of each
    values: NDArray[np.float64]  # each value (signed), in σ
    pattern: NDArray[np.float64]  # c at each value (1 without a modulation)
    damping: NDArray[np.float64]  # E at each value (1 without a resolution)
    modulation: Vector | None = None  # k, r.l.u.
    pattern_agreement: float | None = None  # share of the features with c's sign
    resolution_sigma: Vector | None = None  # σ_Q along a*, b*, c* (Å⁻¹)

    def envelope(self, rho: ArrayLike) -> NDArray[np.float64]:
        """The fitted envelope A·exp(−ρ)·ρ^(−power) + plateau, in σ, at *rho*:
        compare with ``(|values| / damping - plateau) / |pattern| + plateau``.
        Only the decaying part is modulated."""
        p = np.asarray(rho, dtype=np.float64)
        return self.amplitude * np.exp(-p) * p ** (-self.power) + self.plateau


def _lanczos_read(data: NDArray[np.floating], t: NDArray[np.float64]) -> NDArray[np.float64]:
    """*data* at the positions *t* (n, 3), in voxels, by a separable Lanczos
    kernel. A voxel that is not finite counts as 0; past a face the face's
    voxel repeats."""
    out = np.empty(len(t))
    offsets = np.arange(1 - LANCZOS, LANCZOS + 1)
    for s in range(0, len(t), READ_CHUNK):
        part = t[s:s + READ_CHUNK]
        base = np.floor(part).astype(np.int64)
        index, weight = [], []
        for ax in range(3):
            at = base[:, ax, None] + offsets[None, :]
            # Lanczos kernel L(x) = sinc(x)·sinc(x / a) for |x| < a, else 0 (a = LANCZOS,
            # sinc(x) = sin πx / πx); the 2a weights are scaled to sum to 1.
            x = part[:, ax, None] - at
            w = np.where(np.abs(x) < LANCZOS, np.sinc(x) * np.sinc(x / LANCZOS), 0.0)
            weight.append(w / w.sum(axis=1, keepdims=True))
            index.append(np.clip(at, 0, data.shape[ax] - 1))
        block = data[index[0][:, :, None, None], index[1][:, None, :, None],
                     index[2][:, None, None, :]].astype(np.float64)
        if not np.isfinite(block).all():
            block = np.where(np.isfinite(block), block, 0.0)
        # Σ_ijk block[n, i, j, k]·w₀[n, i]·w₁[n, j]·w₂[n, k], one axis at a time.
        block = (block * weight[2][:, None, None, :]).sum(axis=3)
        block = (block * weight[1][:, None, :]).sum(axis=2)
        out[s:s + len(part)] = (block * weight[0]).sum(axis=1)
    return out


def _translations(axes: Sequence[NDArray[np.float64]], differences: NDArray[np.float64],
                  lengths: NDArray[np.float64], max_vectors: int) -> NDArray[np.float64]:
    """Every u = d + n (d one of *differences*, n integers) whose vector
    u·lengths lies in the volume, each once."""
    start = np.array([float(a[0]) for a in axes])
    end = np.array([float(a[-1]) for a in axes])
    steps = np.array([(float(a[-1]) - float(a[0])) / (a.size - 1) if a.size > 1 else 1.0
                      for a in axes])
    lo, hi = np.minimum(start, end), np.maximum(start, end)
    slack = 1e-6 * np.abs(steps)  # a vector on the volume's face is inside it
    # n (integers, per axis) with lo ≤ (d + n)·L ≤ hi: from ⌈lo/L − d⌉ to ⌊hi/L − d⌋.
    first = np.ceil((lo - slack) / lengths - differences).astype(np.int64)
    last = np.floor((hi + slack) / lengths - differences).astype(np.int64)
    total = int(np.maximum(last - first + 1, 0).prod(axis=1).sum())
    if total > max_vectors:
        raise TooManyVectors(total, max_vectors)
    found = []
    for d, lo_n, hi_n in zip(differences, first, last):
        grids = np.meshgrid(*[np.arange(lo_n[a], hi_n[a] + 1) for a in range(3)], indexing="ij")
        found.append(np.stack([g.ravel() for g in grids], axis=1) + d)
    # Two differences one lattice translation apart name the same vectors.
    return np.unique(np.round(np.concatenate(found), 6), axis=0)


def _orbits(u: NDArray[np.float64], ops: NDArray[np.int64],
            ) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """One representative per set of *u* (n, 3) that are images of one another
    under *ops* (on fractional coordinates), and each u's set."""
    best = np.round(u, 5) + 0.0
    for m in ops:
        cand = np.round(u @ m.T.astype(np.float64), 5) + 0.0
        # Keep the lexicographically largest image as the set's name.
        gt = cand > best
        eq = cand == best
        better = gt[:, 0] | (eq[:, 0] & (gt[:, 1] | (eq[:, 1] & gt[:, 2])))
        best[better] = cand[better]
    reps, inverse = np.unique(best, axis=0, return_inverse=True)
    return reps, inverse.reshape(-1)


def _group_mean(rotations: NDArray[np.float64], s: NDArray[np.float64]) -> NDArray[np.float64]:
    """(1/|G|)·Σ_g R_g·S·R_gᵀ over *rotations* (g, 3, 3)."""
    return (rotations @ s @ rotations.transpose(0, 2, 1)).mean(axis=0)


def _quadratic(x: NDArray[np.float64], m: NDArray[np.float64]) -> NDArray[np.float64]:
    """xᵀ·M·x for each row of *x* (n, 3)."""
    return ((x @ m) * x).sum(axis=1)


def width_warning(widths: Vector | None, symmetry_ops: Sequence[ArrayLike] | None,
                  lengths: Vector, cell_angles: Vector) -> str | None:
    """Check the three FWHMs against the symmetry applicable to this cell."""
    if widths is None or np.ptp(widths) == 0:
        return None
    ops = _grouping(symmetry_ops, None, lengths, cell_angles).ops
    if ops is not None and any(row.sum() == 1 and widths[i] != widths[row.argmax()]
                               for op in np.abs(ops) for i, row in enumerate(op)):
        return ("These three widths do not follow the declared symmetry: "
                "the lengths can be wrong, the more so the more they differ.")
    return None


def _resolution_tensor(sigma_q: NDArray[np.float64], basis: NDArray[np.float64],
                       ) -> NDArray[np.float64]:
    """C of the damping exp(−½·rᵀ·C·r) for the widths *sigma_q* (σ along a*, b*,
    c*, Å⁻¹) on the cell *basis* (columns a, b, c; orthonormal frame).

    Each width is a sharp peak's on the straight cut through its centre along that
    axis. The peak assumed is exp(−½·qᵀ·C⁻¹·q) with ê*_i·C⁻¹·ê*_j = (ê*_i·ê*_j)/(σ_i·σ_j),
    ê*_i the reciprocal axes' unit vectors (the rows of B⁻¹, normalised): C = S·Sᵀ,
    where S takes ê*_i to σ_i·ê*_i. One width (three equal ones) is C = σ_Q²·1. On
    rhombohedral, monoclinic and triclinic cells, and on any cell for a peak that
    breaks its symmetry, other Gaussians have the same three cuts: this C is an
    assumption there. It keeps the symmetry of the cell and the widths, and becomes
    round as the widths become equal.
    """
    if (sigma_q == sigma_q[0]).all():
        return np.diag(sigma_q ** 2)
    star = np.linalg.inv(basis)
    star /= np.linalg.norm(star, axis=1, keepdims=True)
    s = (star.T * sigma_q) @ np.linalg.inv(star.T)
    return s @ s.T


def _free_components(rotations: NDArray[np.float64]) -> int:
    """How many components of a symmetric tensor stay free when it is averaged
    over *rotations* (orthonormal frame): the rank of S → mean_g R·S·Rᵀ."""
    images = []
    for i, j in zip(*_TRIL):
        s = np.zeros((3, 3))
        s[i, j] = s[j, i] = 1.0
        images.append(_group_mean(rotations, s)[_TRIL])
    # A projector's singular values are 0 or 1; a refined cell is not exactly
    # symmetric, so the cut is taken half-way.
    singular = np.linalg.svd(np.array(images), compute_uv=False)
    return int((singular > 0.5).sum())


class _Shape:
    """M from its parameters, and the gradient back: one log κ (isotropic,
    M = κ²·1), or the six entries of a lower-triangular L in units of *scale*
    (M = the group average of L·Lᵀ, positive by construction)."""

    def __init__(self, isotropic: bool, rotations: NDArray[np.float64], scale: float) -> None:
        self.isotropic = isotropic
        self.rotations = rotations
        self.scale = scale
        self.n = 1 if isotropic else 6

    def start(self, kappa: float) -> NDArray[np.float64]:
        if self.isotropic:
            return np.array([np.log(kappa)])
        return (np.eye(3) * (kappa / self.scale))[_TRIL]

    def start_from(self, m: NDArray[np.float64]) -> NDArray[np.float64] | None:
        """The parameters of the tensor *m*; None when it is not positive."""
        m = _group_mean(self.rotations, m)
        try:
            low = np.linalg.cholesky(0.5 * (m + m.T))
        except np.linalg.LinAlgError:
            return None
        if self.isotropic:
            return np.array([0.5 * np.log(np.trace(m) / 3.0)])
        return low[_TRIL] / self.scale

    def tensor(self, p: NDArray[np.float64]) -> NDArray[np.float64]:
        if self.isotropic:
            return float(np.exp(2.0 * p[0])) * np.eye(3)
        low = np.zeros((3, 3))
        low[_TRIL] = p * self.scale
        # M = (1/|G|)·Σ_g R_g·(L·Lᵀ)·R_gᵀ
        return _group_mean(self.rotations, low @ low.T)

    def gradient(self, p: NDArray[np.float64], g_m: NDArray[np.float64]) -> NDArray[np.float64]:
        """∂/∂p from ∂/∂M (*g_m*, symmetric)."""
        if self.isotropic:
            # M = κ²·1, so ∂/∂(log κ) = 2κ²·tr(∂/∂M).
            return np.array([2.0 * np.exp(2.0 * p[0]) * np.trace(g_m)])
        low = np.zeros((3, 3))
        low[_TRIL] = p * self.scale
        # The average's adjoint: ∂/∂S = (1/|G|)·Σ_g R_gᵀ·(∂/∂M)·R_g for S = L·Lᵀ;
        # then ∂/∂L = 2·(∂/∂S)·L, its lower triangle, times the unit of the entries.
        g_s = _group_mean(self.rotations.transpose(0, 2, 1), g_m)
        return (2.0 * g_s @ low)[_TRIL] * self.scale


def _objective(theta: NDArray[np.float64], x: NDArray[np.float64], y: NDArray[np.float64],
               w: NDArray[np.float64], power: float, shape: _Shape,
               gain: NDArray[np.float64], damping: NDArray[np.float64],
               ) -> tuple[float, NDArray[np.float64]]:
    """−log likelihood of the sizes *y* (in σ) at the vectors *x* (Å), with
    weights *w*, and its gradient. θ = (log A, φ, log s₀, log b, shape …);
    *gain* is E·|c| and *damping* E at each vector."""
    log_a, phi, log_s0, log_b = theta[:N_SCALARS]
    m = shape.tensor(theta[N_SCALARS:])
    rho = np.sqrt(np.maximum(_quadratic(x, m), 1e-24))
    # The RMS size R = E·(A·exp(−ρ)·ρ^(−p)·|c| + b) is split by the angle φ into a
    # mean μ = R·cos φ and a spread R·sin φ: variance s² = s₀² + (R·sin φ)², so that
    # μ² + (R·sin φ)² = R² whatever φ is.
    decaying = gain * np.exp(np.minimum(log_a - rho - power * np.log(rho), 60.0))
    plateau = float(np.exp(log_b)) * damping
    size = decaying + plateau
    cos_phi, sin_phi = float(np.cos(phi)), float(np.sin(phi))
    mu = size * cos_phi
    s02 = np.exp(2.0 * log_s0)
    s2 = s02 + (size * sin_phi) ** 2
    # Folded normal: p(y) = [φ((y − μ)/s) + φ((y + μ)/s)] / s for y ≥ 0, so
    # −log p = ½·log s² + (y² + μ²)/(2s²) − log cosh(y·μ/s²) + const.
    t = y * mu / s2
    log_cosh = np.abs(t) + np.log1p(np.exp(-2.0 * np.abs(t))) - _LOG2
    nll = 0.5 * np.log(s2) + (y * y + mu * mu) / (2.0 * s2) - log_cosh
    tanh = np.tanh(t)
    d_s2 = 0.5 / s2 - (y * y + mu * mu) / (2.0 * s2 * s2) + tanh * t / s2
    d_mu = (mu - tanh * y) / s2
    # ∂/∂R through μ = R·cos φ and s² = s₀² + R²·sin² φ; ∂/∂φ through the same two.
    d_size = d_mu * cos_phi + d_s2 * 2.0 * size * sin_phi ** 2
    d_phi = np.sum(w * (-d_mu * size * sin_phi + d_s2 * 2.0 * size * size * sin_phi * cos_phi))
    # With D = E·|c|·A·exp(−ρ)·ρ^(−p): ∂D/∂ρ = −D·(1 + p/ρ) and ∂ρ/∂M = r·rᵀ / (2ρ).
    c = w * d_size * decaying * (-1.0 - power / rho) / (2.0 * rho)
    g_m = (x * c[:, None]).T @ x
    grad = np.concatenate([
        [np.sum(w * d_size * decaying), d_phi,
         np.sum(w * d_s2) * 2.0 * s02, np.sum(w * d_size * plateau)],
        shape.gradient(theta[N_SCALARS:], g_m),
    ])
    return float(np.sum(w * nll)), grad


def _fit(start: NDArray[np.float64], bounds: list[tuple[float, float]], x: NDArray[np.float64],
         y: NDArray[np.float64], w: NDArray[np.float64], power: float, shape: _Shape,
         gain: NDArray[np.float64], damping: NDArray[np.float64],
         ) -> optimize.OptimizeResult:
    return optimize.minimize(_objective, start, args=(x, y, w, power, shape, gain, damping),
                             jac=True, method="L-BFGS-B", bounds=bounds,
                             options={"maxiter": 500, "maxfun": 2000})


def _lengths_of(m: NDArray[np.float64], unit: NDArray[np.float64],
                ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Principal ξ (longest first), their directions (rows), and ξ along the
    rows of *unit*: ξ = 1/√(eigenvalue) and 1/√(êᵀ·M·ê)."""
    with np.errstate(divide="ignore"):
        eigval, eigvec = np.linalg.eigh(m)  # ascending 1/ξ²: longest ξ first
        xi = 1.0 / np.sqrt(np.maximum(eigval, 0.0))
        along = 1.0 / np.sqrt(np.maximum(_quadratic(unit, m), 0.0))
    return xi, eigvec.T, along


def correlation_lengths(
    data: NDArray[np.floating],
    x_axis: NDArray[np.floating],
    y_axis: NDArray[np.floating],
    z_axis: NDArray[np.floating],
    cell_angles: tuple[float, float, float],
    lengths: ArrayLike,
    *,
    differences: ArrayLike = (0.0, 0.0, 0.0),
    symmetry_ops: Sequence[ArrayLike] | None = None,
    symmetry_label: str | None = None,
    isotropic: bool = False,
    power: float = 0.0,
    r_max: float | None = None,
    min_sigma: float = 4.0,
    modulation: ArrayLike | None = None,
    resolution_fwhm: float | ArrayLike | None = None,
    punch_radius: float | None = None,
    n_boot: int = 200,
    seed: int = 0,
    floor: tuple[float, float] | None = None,
    max_vectors: int = 2_000_000,
) -> CorrelationLengths:
    """The correlation lengths of the features at *differences* and their
    lattice translations (the module's docstring has the model).

    *data* is indexed ``[ix, iy, iz]`` on the oblique axes along a, b, c (Å),
    with the origin on index n//2 of each; *lengths* are the cell lengths
    (Å). *differences* are pair differences r_j − r_i as fractions of the
    cell, one or an (n, 3) array; the default, zero, is the lattice vectors
    themselves (a site and its own translations). All of them share one
    envelope, so they should be one kind of pair: on a centred lattice, zero
    and the centring translations, (0 0 0), (½ ½ 0), (½ 0 ½), (0 ½ ½) for F.

    *symmetry_ops* is the point group the data were symmetrised with, as
    matrices on (h, k, l) (:func:`nebula3d.symmetry.parse_symmetry_ops`), and
    *symmetry_label* its name. With *isotropic* one ξ is fitted. *r_max*
    (Å) leaves out longer vectors. *modulation* is the correlation's
    propagation vector k (r.l.u.), for its sign pattern. *resolution_fwhm*
    (Å⁻¹, of a Gaussian: one value, or three: the FWHM on a straight cut
    through the peak's centre along a*, b*, c*) is corrected for and sets
    ``ceiling``; *punch_radius* (Å⁻¹) only sets ``ceiling``. Three widths have
    to be equal along equivalent axes. Check with :func:`width_warning`.
    On rhombohedral, monoclinic and triclinic cells, or if the peak
    breaks the cell's symmetry, they do not fix its shape: the fit assumes one
    (docs/algorithms/correlation_length.md).
    *floor* is :func:`~nebula3d.analysis.dpdf_features.sigma_outside_origin`'s
    result for this volume, when the caller keeps it.

    Raises :class:`NoDecayMeasured` when fewer values reach *min_sigma* than
    the fit has shape parameters plus two, and
    :class:`~nebula3d.analysis.dpdf_features.TooManyVectors` past *max_vectors*.
    """
    d = np.asarray(data)
    if d.ndim != 3:
        raise ValueError("the ΔPDF must be a 3-D array")
    if power < 0:
        raise ValueError("power must not be negative")
    if min_sigma <= 0:
        raise ValueError("min_sigma must be positive")
    axes = [np.asarray(a, dtype=np.float64) for a in (x_axis, y_axis, z_axis)]
    lat = np.asarray(lengths, dtype=np.float64).reshape(3)
    diff = np.asarray(differences, dtype=np.float64).reshape(-1, 3)
    if not (np.isfinite(diff).all() and np.isfinite(lat).all() and (lat > 0).all()):
        raise ValueError("the pair differences must be finite and the cell lengths positive")
    wave = None if modulation is None else np.asarray(modulation, dtype=np.float64).reshape(3)
    if wave is not None and not np.isfinite(wave).all():
        raise ValueError("the modulation must be finite")
    widths = None
    if resolution_fwhm is not None:
        widths = np.asarray(resolution_fwhm, dtype=np.float64)
        widths = np.full(3, float(widths)) if widths.ndim == 0 else widths.reshape(3)
        if not (np.isfinite(widths).all() and (widths >= 0).all()):
            raise ValueError("the resolution's widths must be finite and not negative")
    sigma, origin_radius = floor if floor is not None else sigma_outside_origin(
        d, axes[0], axes[1], axes[2], cell_angles)
    if not sigma > 0:
        raise NoDecayMeasured("the ΔPDF has no spread outside the origin's disk")

    # The vectors, in the orthonormal frame: r = E·(u·lengths), E's columns â, b̂, ĉ.
    units = _unit_axes(cell_angles)
    frame = np.column_stack([units["x"], units["y"], units["z"]])
    u_all = _translations(axes, diff, lat, max_vectors)
    r_all = np.linalg.norm((u_all * lat) @ frame.T, axis=1)
    keep = r_all >= origin_radius
    if r_max is not None:
        keep &= r_all <= r_max
    u_all = u_all[keep]
    if not len(u_all):
        raise NoDecayMeasured("no vector lies in the volume outside the origin's disk")
    start = np.array([float(a[0]) for a in axes])
    steps = np.array([(float(a[-1]) - float(a[0])) / (a.size - 1) if a.size > 1 else 1.0
                      for a in axes])
    read = _lanczos_read(d, (u_all * lat - start) / steps) / sigma

    # Independent values: the mean over each set of images.
    grouping = _grouping(symmetry_ops, symmetry_label, tuple(lat.tolist()), cell_angles)
    if grouping.ops is not None:
        ops, grouped_by = grouping.ops, grouping.text
    else:
        ops = np.stack([np.eye(3, dtype=np.int64), -np.eye(3, dtype=np.int64)])
        why = grouping.text[grouping.text.index("(") + 1:-1]
        grouped_by = f"r ≡ −r only ({why})"
    reps, member = _orbits(u_all, ops)
    values = bincount(member, weights=read, minlength=len(reps)) / bincount(member)
    x = (reps * lat) @ frame.T
    r = np.linalg.norm(x, axis=1)
    y = np.abs(values)

    # The group in the orthonormal frame: R = B·R_frac·B⁻¹, B's columns a, b, c (Å).
    basis = frame * lat[None, :]
    rotations = basis @ ops.astype(np.float64) @ np.linalg.inv(basis)
    free = _free_components(rotations)
    if isotropic:
        free = 1

    # The sign pattern c = the mean over the images of cos 2π k·u, and the
    # resolution's damping E = exp(−½·rᵀ·C·r).
    pattern = np.ones(len(reps))
    if wave is not None:
        pattern = np.zeros(len(reps))
        for op in ops:
            pattern += np.cos(2.0 * np.pi * (reps @ op.T.astype(np.float64)) @ wave)
        pattern /= len(ops)
        strong = np.abs(pattern) >= MIN_PATTERN
        reps, values, x, r, y, pattern = (reps[strong], values[strong], x[strong], r[strong],
                                          y[strong], pattern[strong])
        if not len(y):
            raise NoDecayMeasured("the pattern is weak at every vector read")
    damping = np.ones(len(reps))
    sigma_q = None
    sigma_widest = 0.0  # σ_Q in the direction the resolution damps most
    cut_by_resolution = False
    if widths is not None:
        sigma_q = widths / _FWHM_PER_SIGMA
        width = _resolution_tensor(sigma_q, basis)
        sigma_widest = float(np.sqrt(np.linalg.eigvalsh(width)[-1]))
        damping = np.exp(-0.5 * _quadratic(x, width))
        kept = damping >= MIN_DAMPING
        cut_by_resolution = not bool(kept.all())
        reps, values, x, r, y = reps[kept], values[kept], x[kept], r[kept], y[kept]
        pattern, damping = pattern[kept], damping[kept]
        if not len(y):
            raise NoDecayMeasured("the resolution damps every vector read below 1/e")
    gain = np.abs(pattern) * damping
    feature = y >= min_sigma
    n_features = int(feature.sum())
    if n_features < free + 2:
        raise NoDecayMeasured(
            f"{n_features} of the {len(y)} values read reach {min_sigma:g}σ; "
            f"a decay with {free} free component{'s' if free != 1 else ''} needs {free + 2}")

    # A first guess from the features: log y = log A − κ·r, a straight line.
    r_nearest, r_range = float(r.min()), float(r.max())
    kappa_max = MAX_EFOLDS_TO_NEAREST / r_nearest
    kappa_min = 1.0 / (100.0 * r_range)
    # (the sizes with the pattern and the damping divided out, where those leave something)
    bare = np.log(y[feature] / np.maximum(gain[feature], 0.05))
    slope = float(np.polyfit(r[feature], bare, 1)[0]) if np.ptp(r[feature]) > 0 else 0.0
    kappa0 = float(np.clip(-slope if slope < 0 else 1.0 / np.median(r[feature]),
                           10.0 * kappa_min, 0.5 * kappa_max))
    shape = _Shape(isotropic, rotations, kappa0)
    bounds = [(-20.0, 40.0), (0.0, 0.5 * np.pi), (np.log(0.1), np.log(100.0)),
              (np.log(1e-3), 40.0)]
    bounds += [(np.log(kappa_min), np.log(kappa_max))] if isotropic \
        else [(-kappa_max / kappa0, kappa_max / kappa0)] * 6
    starts = [shape.start(float(np.clip(kappa0 * factor, 2.0 * kappa_min, 0.9 * kappa_max)))
              for factor in (1.0, 0.3, 3.0)]
    # An anisotropic guess from the features' second moments: for a density
    # exp(−ρ)·ρ^(−p) in three dimensions ⟨ρ²⟩ = (4 − p)·(3 − p), so
    # ⟨r·rᵀ⟩ = ⅓·(4 − p)·(3 − p)·M⁻¹. The sizes are the weights; averaging over
    # the group (in start_from) stands in for the images the values were merged from.
    if power < 3:
        moments = (x[feature] * y[feature, None]).T @ x[feature] / y[feature].sum()
        if np.linalg.matrix_rank(moments) == 3:
            guess = shape.start_from((4.0 - power) * (3.0 - power) / 3.0 * np.linalg.inv(moments))
            if guess is not None:
                starts.append(np.clip(guess, bounds[N_SCALARS][0], bounds[N_SCALARS][1]))
    ones = np.ones(len(y))
    best = None
    for shape_start, phi in itertools.product(starts, START_ANGLES):
        # Start A so the envelope passes through the features at this tensor.
        rho = np.sqrt(_quadratic(x[feature], shape.tensor(shape_start)))
        log_a = float(np.mean(bare + rho + power * np.log(rho)))
        first = np.concatenate([[log_a, phi, 0.0, np.log(0.5)], shape_start])
        res = _fit(first, bounds, x, y, ones, power, shape, gain, damping)
        if best is None or res.fun < best.fun:
            best = res
    assert best is not None
    theta = best.x
    tensor = shape.tensor(theta[N_SCALARS:])
    xi, directions, xi_axes = _lengths_of(tensor, frame.T)

    # Bootstrap over the independent values, each fit started at the best one.
    rng = np.random.default_rng(seed)
    boot_xi, boot_axes = [], []
    for _ in range(max(int(n_boot), 0)):
        w = rng.multinomial(len(y), np.full(len(y), 1.0 / len(y))).astype(np.float64)
        res = _fit(theta, bounds, x, y, w, power, shape, gain, damping)
        if not np.isfinite(res.fun):
            continue
        b_xi, _, b_axes = _lengths_of(shape.tensor(res.x[N_SCALARS:]), frame.T)
        boot_xi.append(b_xi)
        boot_axes.append(b_axes)
    if boot_xi:
        xi_low, xi_high = np.percentile(np.array(boot_xi), [16.0, 84.0], axis=0)
        axes_low, axes_high = np.percentile(np.array(boot_axes), [16.0, 84.0], axis=0)
    else:
        xi_low = xi_high = axes_low = axes_high = np.full(3, np.nan)

    # What the ΔPDF cannot show: the shortest of the limits the caller named.
    limits = {"range": r_range}
    if punch_radius is not None and punch_radius > 0:
        limits["punch"] = 1.0 / float(punch_radius)
    if sigma_widest > 0:
        # exp(−σ_Q²·r²/2) = 1/e at r = √2/σ_Q, σ_Q = FWHM / (2·√(2·ln 2)); the widest σ_Q.
        limits["resolution"] = float(np.sqrt(2.0) / sigma_widest)
    ceiling_from = min(limits, key=lambda k: limits[k])
    if ceiling_from == "range" and cut_by_resolution:
        ceiling_from = "resolution"  # the vectors end where the damping falls below 1/e

    def triple(v: NDArray[np.float64]) -> Vector:
        return (float(v[0]), float(v[1]), float(v[2]))

    # Of the features the pattern says something about, the share with its sign.
    agreement = None
    if wave is not None and feature.any():
        agreement = float(np.mean(np.sign(values[feature]) == np.sign(pattern[feature])))

    # A direction along a, b, c: v = B·w, scaled so its largest component is ±1.
    uvw = np.linalg.solve(basis, directions.T).T
    uvw /= np.abs(uvw).max(axis=1, keepdims=True)
    return CorrelationLengths(
        xi=triple(xi), xi_low=triple(xi_low), xi_high=triple(xi_high),
        directions=(triple(directions[0]), triple(directions[1]), triple(directions[2])),
        directions_uvw=(triple(uvw[0]), triple(uvw[1]), triple(uvw[2])),
        xi_axes=triple(xi_axes), xi_axes_low=triple(axes_low), xi_axes_high=triple(axes_high),
        tensor=tensor, amplitude=float(np.exp(theta[0])), power=float(power),
        plateau=float(np.exp(theta[3])),
        scatter=float(np.sin(theta[1])), noise=float(np.exp(theta[2])),
        sigma=float(sigma), origin_radius=float(origin_radius), min_sigma=float(min_sigma),
        n_vectors=int(len(u_all)), n_values=int(len(y)), n_features=n_features,
        free_components=free, grouped_by=grouped_by,
        r_nearest=r_nearest, r_range=r_range,
        ceiling=float(limits[ceiling_from]), ceiling_from=ceiling_from, n_boot=len(boot_xi),
        r=r, rho=np.sqrt(_quadratic(x, tensor)), values=values,
        pattern=pattern, damping=damping,
        modulation=None if wave is None else triple(wave), pattern_agreement=agreement,
        resolution_sigma=None if sigma_q is None else triple(sigma_q),
    )
