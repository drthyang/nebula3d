# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Reciprocal-space utility functions."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray


def ub_from_lattice(
    a: float, b: float, c: float,
    alpha: float = 90.0, beta: float = 90.0, gamma: float = 90.0,
) -> NDArray[np.float64]:
    """Construct a UB matrix (in Å^-1) for any lattice, triclinic included.

    The B matrix is the Busing–Levy (1967) matrix; U is the identity (a* along
    x, b* in the xy plane).  Inverse of :func:`direct_cell`.

    Parameters
    ----------
    a, b, c:
        Direct-lattice parameters in Å.
    alpha, beta, gamma:
        Direct-lattice angles in degrees.

    Returns
    -------
    UB:
        (3, 3) matrix in Å^-1. Column j is the j-th reciprocal basis vector.
    """
    alpha_r, beta_r, gamma_r = np.radians([alpha, beta, gamma])
    ca, cb, cg = np.cos([alpha_r, beta_r, gamma_r])
    sa, sb, sg = np.sin([alpha_r, beta_r, gamma_r])
    # Cell volume V = a·b·c·√(1 − cos²α − cos²β − cos²γ + 2·cosα·cosβ·cosγ), in Å³.
    V = a * b * c * np.sqrt(1 - ca**2 - cb**2 - cg**2 + 2 * ca * cb * cg)
    # reciprocal lattice parameters (crystallographic, 1/d)
    # a* = b·c·sinα / V,  b* = a·c·sinβ / V,  c* = a·b·sinγ / V, in Å⁻¹ (no 2π yet).
    b_star = a * c * sb / V
    c_star = a * b * sg / V
    a_star = b * c * sa / V
    # Reciprocal angles: cosβ* = (cosα·cosγ − cosβ) / (sinα·sinγ),
    # cosγ* = (cosα·cosβ − cosγ) / (sinα·sinβ);  sin = √(1 − cos²), taken positive.
    cos_beta_star = (ca * cg - cb) / (sa * sg)
    cos_gamma_star = (ca * cb - cg) / (sa * sb)
    sin_beta_star = np.sqrt(1 - cos_beta_star**2)
    sin_gamma_star = np.sqrt(1 - cos_gamma_star**2)
    # Busing–Levy B, columns = a*, b*, c* on Cartesian axes with x ∥ a* and y in the (a*, b*) plane:
    # a* = (|a*|, 0, 0),  b* = |b*|·(cosγ*, sinγ*, 0),  c* = (|c*|·cosβ*, −|c*|·sinβ*·cosα, 1/c).
    B = np.array([
        [a_star, b_star * cos_gamma_star, c_star * cos_beta_star],
        [0.0,    b_star * sin_gamma_star, -c_star * sin_beta_star * ca],
        [0.0,    0.0,                     1.0 / c],
    ], dtype=np.float64)
    # Multiply by 2π (physics convention Q = 2π/d)
    return 2 * np.pi * B


def no_cell(ub_matrix: NDArray[np.float64]) -> bool:
    """Whether *ub_matrix* says that no unit cell is known: it is the identity,
    to the last bit, what a volume gets that records none.

    A cube of a = 2π Å without a rotation has the same matrix and cannot be
    told from it; one typed as 6.283185307 Å can.
    """
    return bool(np.array_equal(np.asarray(ub_matrix, dtype=np.float64), np.eye(3)))


def direct_cell(
    ub_matrix: NDArray[np.float64],
) -> tuple[float, float, float, float, float, float]:
    """Direct-lattice ``(a, b, c, α, β, γ)`` in Å and degrees from a UB matrix.

    ``ub_matrix`` is physics-convention (columns = a*, b*, c* in Å⁻¹, Q = 2π/d);
    the direct basis is ``2π·inv(UB)ᵀ``.  The orientation U drops out: only
    lengths and angles are returned.  Raises ``LinAlgError`` for a singular UB.
    """
    # aᵢ · a*ⱼ = 2π·δᵢⱼ, so the columns of 2π·(UB⁻¹)ᵀ are the direct vectors a, b, c in Å.
    direct = 2 * np.pi * np.linalg.inv(np.asarray(ub_matrix, dtype=np.float64)).T
    vecs = direct.T  # rows a, b, c
    lengths = np.linalg.norm(vecs, axis=1)

    def angle(i: int, j: int) -> float:
        # cos θᵢⱼ = (vᵢ · vⱼ) / (|vᵢ|·|vⱼ|), clipped to [−1, 1] against rounding.
        cos = float(vecs[i] @ vecs[j]) / float(lengths[i] * lengths[j])
        return float(np.degrees(np.arccos(np.clip(cos, -1.0, 1.0))))

    a, b, c = (float(v) for v in lengths)
    # α = ∠(b, c),  β = ∠(a, c),  γ = ∠(a, b).
    return a, b, c, angle(1, 2), angle(0, 2), angle(0, 1)


def reciprocal_axes_orthogonal(
    ub_matrix: NDArray[np.float64], tol_deg: float = 1e-9,
    axes: tuple[int, ...] = (0, 1, 2),
) -> bool:
    """Whether a*, b* and c* meet at right angles, each to within *tol_deg*.

    True for a cubic, tetragonal or orthorhombic cell in any orientation
    (reciprocal axes are orthogonal exactly when the direct ones are).  A
    quantity that has an orthogonal form uses it for these cells, so their
    results do not change by a rounding error when the general, metric form is
    added for the others; the tolerance is the one the ΔPDF's direct angles
    snap to 90° with.  *axes* limits the test to those axes (0, 1, 2 = a*, b*,
    c*): two of them for one section, as a monoclinic cell's a*–b* plane is
    right-angled and its a*–c* plane is not.
    """
    ub = np.asarray(ub_matrix, dtype=np.float64)
    # G* = UBᵀ·UB;  cos of the angle between axes i and j = G*ᵢⱼ / √(G*ᵢᵢ·G*ⱼⱼ);
    # |cos θ| ≤ sin(tol) is |θ − 90°| ≤ tol.
    g = ub.T @ ub
    norm = np.sqrt(np.diag(g))
    limit = float(np.sin(np.radians(tol_deg)))
    pairs = [(i, j) for n, i in enumerate(axes) for j in axes[n + 1:]]
    return all(abs(float(g[i, j])) <= limit * float(norm[i] * norm[j]) for i, j in pairs)


def reciprocal_axes_cubic(
    ub_matrix: NDArray[np.float64], tol_deg: float = 1e-9, tol_len: float = 1e-9,
) -> bool:
    """Whether a*, b* and c* are at right angles and of one length: a cubic metric.

    Then Q = UB·h is a rotation of h times that length, and a quantity taken in
    H K L components (an angle, a ratio of lengths, an ellipsoid's principal
    axes) is the one in Q.  Code that has such a form keeps it for these cells,
    so their results do not change by a rounding error when the form in Q is
    used for the others.  Lengths agree to the relative *tol_len*.
    """
    if not reciprocal_axes_orthogonal(ub_matrix, tol_deg):
        return False
    lengths = np.linalg.norm(np.asarray(ub_matrix, dtype=np.float64), axis=0)
    return bool(float(lengths.max() - lengths.min()) <= tol_len * float(lengths.max()))


def d_spacing(h: int, k: int, l: int, a: float, b: float, c: float) -> float:
    """Return d-spacing (Å) for (hkl) in an orthorhombic lattice."""
    # 1/d² = (h/a)² + (k/b)² + (l/c)²  (orthogonal axes only; no 2π: Q = 2π/d).
    return 1.0 / np.sqrt((h / a) ** 2 + (k / b) ** 2 + (l / c) ** 2)


def q_to_hkl(
    q_cart: NDArray[np.float64],
    ub_matrix: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Convert Cartesian Q-vector(s) in Å^-1 to fractional HKL.

    Parameters
    ----------
    q_cart:
        Array of shape (..., 3) in Å^-1.
    ub_matrix:
        (3, 3) UB matrix (columns = reciprocal basis vectors × 2π).

    Returns
    -------
    hkl:
        Array of shape (..., 3).
    """
    # (h, k, l)ᵀ = UB⁻¹ · Q, written for row vectors: hkl = Q · (UB⁻¹)ᵀ.  Q in Å⁻¹, hkl in r.l.u.
    return q_cart @ np.linalg.inv(ub_matrix).T
