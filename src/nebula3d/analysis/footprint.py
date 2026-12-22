# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The footprint: the region in hkl a Bragg peak's punch takes.

One module sizes the hole a peak gets and says which voxels it holds
(``GLOSSARY.md``).  Its callers are the punch (round 1), the tail sweep
(round 2) and the punch's record; the detection measures a peak and hands the
measurement over (:class:`Measured`), and never sizes a hole itself.

The interface
-------------
``Footprints(vol, settings)`` binds a grid (its axes and UB) and the punch
settings, read once.  On the binding:

- :meth:`Footprints.size` — the footprint of a peak at a centre: the
  resolution ellipsoid (the *node ellipsoid*) without a measurement, else
  by the first rule the measurement allows: own width, learned profile,
  fitted covariance.
- :meth:`Footprints.cut` — the voxels a footprint takes at a place: its
  window on the grid, the body (ellipsoid, or capsule when stretched) and the
  integer-H guard.  A footprint that is not final is finished first (intensity
  scale, φ-tail, margin).
- :meth:`Footprints.carve` — a batch of them cleared from a keep-mask.

Units: radius settings, the margin and the cap are in Å⁻¹; tails, guards,
offsets, extents and segments in r.l.u.; a shape matrix ``A`` is symmetric
positive definite in r.l.u.⁻², the hole ``δᵀAδ ≤ 1`` about the centre.

numpy only, and no state outside a binding: the browser build imports it as it
is, and two bindings share nothing.

The functions before the binding (:func:`ellipsoid_inside`,
:func:`capsule_inside`, :func:`bounding_radii`, :func:`spherical_frame`, …)
are the kernels the binding is made of.  The detection's own measurements
(the significance aperture, the background shells, the learned profile) read a
node ellipsoid through them; they are not a second way to size a hole.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final, NamedTuple, Protocol

import numpy as np
from numpy.typing import NDArray

from nebula3d.core import HKLVolume
from nebula3d.utils.lean import cross3
from nebula3d.utils.reciprocal_space import reciprocal_axes_orthogonal

__all__ = [
    "RESOLUTION_RADII_Q",
    "Cut",
    "Footprint",
    "Footprints",
    "LearnedProfile",
    "Measured",
    "Place",
]

#: The default resolution radii (rρ, rθ, rφ) in Å⁻¹, along a peak's radial,
#: polar and azimuthal axes: their one home.
RESOLUTION_RADII_Q: Final[tuple[float, float, float]] = (0.097, 0.072, 0.115)

Frame = tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]
Box = tuple[slice, slice, slice]


# ---------------------------------------------------------------------------
# Kernels
# ---------------------------------------------------------------------------


def window_axes(
    h: NDArray[np.float64], k: NDArray[np.float64], l: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """A window's H, K and L coordinates as arrays of shapes (n, 1, 1),
    (1, m, 1) and (1, 1, p), which broadcast to the window's (n, m, p).

    ``np.meshgrid(h, k, l, indexing="ij")``'s values without its three
    window-sized copies.  Their uses in the punch are elementwise (+, −, ×, ÷,
    powers, comparisons, clip), so each voxel's result has the same operands in
    the same order: the same bits, and the arrays they end in have the window's
    shape.  One use is not elementwise: the punch's core moments
    (``BraggRemover._core_moments``) sum products of the axes with their
    weights, a sum in the product's memory order; meshgrid's products were
    C-ordered whatever the weights' order, and a broadcast product takes the
    weights' order, so the weights are made C-ordered there.  Boolean
    selections (``win[mask]``) take C order anyway.  Every value there is
    finite (axes, offsets, shape matrices, the excess over the background), so
    which loop numpy picks for broadcast operands cannot change a NaN's bits
    either.
    """
    return h[:, None, None], k[None, :, None], l[None, None, :]


# Twin: bragg_batch.quadratic_form, the same terms in the same order. Keep the two in step
# (tests/test_punch_batched.py holds them equal, bit for bit).
def ellipsoid_inside(
    dh: NDArray[np.float64],
    dk: NDArray[np.float64],
    dl: NDArray[np.float64],
    *,
    radii: tuple[float, float, float] | None = None,
    shape_matrix: NDArray[np.float64] | None = None,
) -> NDArray[np.bool_]:
    """Boolean mask of voxels inside the punch quadratic form ``δᵀ A δ ≤ 1``.

    ``δ = (dh, dk, dl)`` are HKL offsets from the peak centre.  This is the
    single punch-shape kernel; the shape ``A`` is given one of two equivalent
    ways:

    - ``radii=(rh, rk, rl)`` — an axis-aligned ellipsoid, ``A = diag(1/r²)``.
      Evaluated with the historical ``(d/r)²`` arithmetic so the punch is
      *bit-identical* to the pre-Q-space kernel (the diagonal fast path).
    - ``shape_matrix`` — a general 3×3 symmetric (SPD) ``A`` in HKL coordinates,
      e.g. ``UBᵀ M UB`` for a Q-space resolution ellipsoid ``M`` (the
      forward-looking general path; see ``ROADMAP.md`` → Phase 6).

    Exactly one of ``radii`` / ``shape_matrix`` must be supplied.  The two
    descriptions agree to floating-point tolerance when ``A = diag(1/r²)``; the
    diagonal fast path is kept because it reproduces the old result exactly,
    while general ``A`` may flip a voxel sitting exactly on the ``quad == 1``
    boundary (different arithmetic path).
    """
    if (radii is None) == (shape_matrix is None):
        raise ValueError("supply exactly one of radii / shape_matrix")
    if radii is not None:
        rh, rk, rl = radii
        quad = (dh / rh) ** 2 + (dk / rk) ** 2 + (dl / rl) ** 2
    else:
        a = shape_matrix
        assert a is not None  # narrowed by the xor check above
        # δᵀAδ written out for a symmetric A: Σᵢ Aᵢᵢ·δᵢ² + 2·Σᵢ<ⱼ Aᵢⱼ·δᵢ·δⱼ,
        # δ = (dh, dk, dl) in r.l.u.
        quad = (
            a[0, 0] * dh * dh + a[1, 1] * dk * dk + a[2, 2] * dl * dl
            + 2.0 * a[0, 1] * dh * dk
            + 2.0 * a[0, 2] * dh * dl
            + 2.0 * a[1, 2] * dk * dl
        )
    return quad <= 1.0


def capsule_inside(
    dh: NDArray[np.float64],
    dk: NDArray[np.float64],
    dl: NDArray[np.float64],
    shape_matrix: NDArray[np.float64],
    segment: NDArray[np.float64],
) -> NDArray[np.bool_]:
    """Voxels within the ellipsoid ``δᵀAδ ≤ 1`` swept along ±*segment* (HKL).

    The punch stretched along a direction: δ is inside when
    ``min over t ∈ [−1, 1] of (δ − t·s)ᵀ A (δ − t·s) ≤ 1``, the minimum at
    ``t* = clip(sᵀAδ / sᵀAs, −1, 1)``.  The union of the ellipsoid moved
    from −s to +s, exactly, with no widening across s.
    """
    a = np.asarray(shape_matrix, dtype=np.float64)
    s = np.asarray(segment, dtype=np.float64)
    a_s = a @ s
    sas = float(s @ a_s)
    # (δ − t·s)ᵀ·A·(δ − t·s) = δᵀAδ − 2t·sᵀAδ + t²·sᵀAs, with quad = δᵀAδ, proj = sᵀAδ,
    # sas = sᵀAs, evaluated at t* = clip(proj / sas, −1, 1).
    quad = (a[0, 0] * dh * dh + a[1, 1] * dk * dk + a[2, 2] * dl * dl
            + 2.0 * a[0, 1] * dh * dk + 2.0 * a[0, 2] * dh * dl + 2.0 * a[1, 2] * dk * dl)
    if not sas > 0:
        return quad <= 1.0
    proj = a_s[0] * dh + a_s[1] * dk + a_s[2] * dl
    t = np.clip(proj / sas, -1.0, 1.0)
    return quad - 2.0 * t * proj + t * t * sas <= 1.0


# Twin: bragg_batch._clip_stacked, on stacks of matrices. Keep the two in step
# (tests/test_punch_batched.py holds them equal, bit for bit).
def clip_ellipsoid(
    m: NDArray[np.float64],
    ref: NDArray[np.float64],
    *,
    upper: bool,
) -> NDArray[np.float64]:
    """Clip ellipsoid ``m`` to contain ``ref`` (floor) or lie inside it (``upper``).

    Both are radius matrices: the ellipsoid is ``xᵀm⁻¹x ≤ 1``, so ``m = A⁻¹ =
    R diag(r²) Rᵀ``.  In the frame where ``ref`` is the unit sphere, ``m``'s
    principal radii below 1 are raised to 1 (floor) or those above 1 lowered to
    1 (ceiling).  ``m`` is unchanged wherever it already complies, and the
    result is the same in any linear frame (HKL or Q).
    """
    w, v = np.linalg.eigh(ref)
    w = np.clip(w, np.finfo(np.float64).tiny, None)
    # ref = V·diag(w)·Vᵀ gives ref^½ = V·diag(√w)·Vᵀ and ref^−½ = V·diag(1/√w)·Vᵀ
    half = (v * np.sqrt(w)) @ v.T
    ihalf = (v / np.sqrt(w)) @ v.T
    # m in the frame where ref is the unit sphere: ref^−½·m·ref^−½ = U·diag(λ)·Uᵀ, λ = its squared
    # principal radii there (clipped at 1 from above or below)
    lam, u = np.linalg.eigh(ihalf @ m @ ihalf)
    lam = np.minimum(lam, 1.0) if upper else np.maximum(lam, 1.0)
    # back to the original frame: ref^½·U·diag(λ)·Uᵀ·ref^½, then symmetrised
    out = half @ ((u * lam) @ u.T) @ half
    return np.asarray(0.5 * (out + out.T), dtype=np.float64)


# Twin: bragg_batch.node_shapes_stacked, on stacks of centres. Keep the two in step
# (tests/test_punch_batched.py holds them equal, bit for bit).
def spherical_frame(
    ub: NDArray[np.float64],
    center_hkl: tuple[float, float, float],
) -> Frame | None:
    """Orthonormal Cartesian-Q spherical frame ``(ρ̂, θ̂, φ̂)`` at a peak.

    With ``UB`` mapping hkl→Q (Å⁻¹) and the **polar axis = c\\*** (Qz):

    - ``ρ̂ = Q/|Q|`` — radial (longitudinal, the |Q| / Δd-d direction).
    - ``φ̂ = (ẑ × ρ̂)/|ẑ × ρ̂|`` — azimuthal tangent in the a\\*–b\\* plane
      (the powder-ring tangent; ``ẑ`` = unit c\\*).
    - ``θ̂ = φ̂ × ρ̂`` — polar tangent (completes a right-handed frame,
      ``ρ̂ × θ̂ = φ̂``; the ellipsoid is invariant to the axis sign anyway).

    Returns ``None`` if the peak is at the origin (no radial direction).  When
    ``Q̂ ∥ ẑ`` the azimuth is degenerate, so ``φ̂`` is built from a\\* instead;
    the two transverse axes are then an arbitrary (but orthonormal) basis of
    the plane ⊥ Q̂, which is the physically correct behaviour (a peak on the
    pole has no distinguished azimuth).
    """
    q = ub @ np.asarray(center_hkl, dtype=float)
    nq = float(np.linalg.norm(q))
    if nq <= 0 or not np.isfinite(nq):
        return None
    rho_hat = q / nq
    z = ub[:, 2] / max(float(np.linalg.norm(ub[:, 2])), 1e-300)  # unit c*
    # cross3 = np.cross for two float64 3-vectors, without its wrapper
    phi = cross3(z, rho_hat)
    if float(np.linalg.norm(phi)) < 1e-8:  # Q̂ ∥ c* → azimuth degenerate
        a = ub[:, 0] / max(float(np.linalg.norm(ub[:, 0])), 1e-300)  # unit a*
        phi = cross3(a, rho_hat)
    npn = float(np.linalg.norm(phi))
    if npn < 1e-12:  # pathological: pick any perpendicular
        phi = cross3(np.array([1.0, 0.0, 0.0]), rho_hat)
        npn = float(np.linalg.norm(phi))
        if npn < 1e-12:
            phi = cross3(np.array([0.0, 1.0, 0.0]), rho_hat)
            npn = float(np.linalg.norm(phi))
    phi_hat = phi / npn
    theta_hat = cross3(phi_hat, rho_hat)
    return rho_hat, theta_hat, phi_hat


def shape_from_q_radii(
    ub: NDArray[np.float64],
    radii_q: tuple[float, float, float],
) -> NDArray[np.float64]:
    """HKL shape matrix for Q radii along a*, b*, c*.

    The punch is ``δhklᵀ A δhkl ≤ 1`` (see :func:`ellipsoid_inside`).  With
    radii (ra, rb, rc) (Å^-1) and the reciprocal metric ``G* = UBᵀ·UB``,
    ``A_ij = G*_ij / (rᵢ·rⱼ)``: ``A = D·G*·D`` with ``D = diag(1/rᵢ)``, the
    ellipsoid ``|UB·D·δhkl| ≤ 1``.  It reaches rᵢ along each reciprocal
    axis (``A_ii = |a*ᵢ|²/rᵢ²``), and with equal radii it is ``G*/r²``, the
    sphere ``|δQ| ≤ r`` that ``punch_q_radius`` punches, on any cell.

    Where the axes are at right angles ``G*`` is diagonal and that is the
    ellipsoid with principal radii (ra, rb, rc) along them, built as
    ``Pᵀ diag(1/r²) P`` with ``P = ê·UB`` (``ê`` = unit reciprocal-axis
    directions), the form kept there.  On an oblique cell (hexagonal,
    monoclinic) ``P`` would add the projections on the unit axes as if
    those were orthogonal, and the punch would stop short of the radii:
    at 0.89 of them along a* and b* at 60°, for equal radii.
    """
    ra, rb, rc = (float(r) for r in radii_q)
    if min(ra, rb, rc) <= 0:
        raise ValueError("Q-space radii must be positive")
    if not reciprocal_axes_orthogonal(ub):
        # A_ij = G*_ij / (rᵢ·rⱼ) (r.l.u.⁻²): δ = t·eᵢ meets the surface at t·|a*ᵢ| = rᵢ, and
        # equal radii give (UBᵀ·UB) / r², as the Q-sphere of the "q" frame.
        r = np.array([ra, rb, rc], dtype=np.float64)
        return np.asarray((ub.T @ ub) / np.outer(r, r), dtype=np.float64)
    unit = ub / np.linalg.norm(ub, axis=0)  # columns = unit recip-axis dirs
    # P·δhkl = (â*·δQ, b̂*·δQ, ĉ*·δQ): the projections of δQ = UB·δhkl (Å⁻¹) on the unit
    # reciprocal axes
    p = unit.T @ ub
    d = np.diag([1.0 / ra**2, 1.0 / rb**2, 1.0 / rc**2])
    return p.T @ d @ p


# Twin: bragg_batch.half_boxes_stacked, on stacks of matrices. Keep the two in step
# (tests/test_punch_batched.py holds them equal, bit for bit).
def bounding_radii(shape_matrix: NDArray[np.float64]) -> tuple[float, float, float]:
    """HKL half-extents of ``δᵀAδ ≤ 1`` (for local-window sizing).

    The extent along HKL axis ``i`` is ``sqrt((A⁻¹)_ii)``.
    """
    inv = np.linalg.inv(shape_matrix)
    return (
        float(np.sqrt(max(inv[0, 0], 0.0))),
        float(np.sqrt(max(inv[1, 1], 0.0))),
        float(np.sqrt(max(inv[2, 2], 0.0))),
    )


def _inverse(a: NDArray[np.float64]) -> NDArray[np.float64]:
    """``np.linalg.inv(a)``, typed: a radius matrix from a shape matrix, or back."""
    return np.asarray(np.linalg.inv(a), dtype=np.float64)


def grid_steps(vol: HKLVolume) -> tuple[float, float, float]:
    """The grid's steps along H, K and L (r.l.u., signed); 1 for an axis of
    one voxel."""
    def step(axis: NDArray) -> float:
        if axis.size < 2:
            return 1.0
        return float(axis[1] - axis[0])

    return (
        step(vol.h_axis),
        step(vol.k_axis),
        step(vol.l_axis),
    )


def kl_ring_directions(
    ub: NDArray[np.float64],
    hkl: tuple[float, float, float],
) -> tuple[float, float, float, float] | None:
    """Metric-aware radial and tangent unit vectors in the displayed K-L plane.

    Powder rings are constant-|Q| contours, with
    ``Q = UB @ hkl`` and ``|Q|² = hkl @ (UB.T @ UB) @ hkl``.  On a fixed-H
    ``0kl`` slice, the local radial direction in K-L coordinates is the K/L
    gradient of |Q|²; the ring tangent is perpendicular to that gradient.
    For an orthonormal UB this reduces to the familiar ``radial=(K,L)``,
    ``tangent=(-L,K)``.
    """
    metric = ub.T @ ub
    x = np.asarray(hkl, dtype=float)
    # ∂|Q|²/∂(h, k, l) = 2·g·hkl, g = UBᵀ·UB; its (K, L) part, normalised, is the in-plane
    # normal of the constant-|Q| contour, and (−lrad, krad) its tangent
    grad = 2.0 * (metric @ x)
    krad, lrad = float(grad[1]), float(grad[2])
    radial_norm = float(np.hypot(krad, lrad))
    if radial_norm <= 0:
        return None
    krad /= radial_norm
    lrad /= radial_norm
    ktan, ltan = -lrad, krad
    return krad, lrad, ktan, ltan


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


class LearnedProfile(Protocol):
    """A dataset's learned Bragg profile, as the profile footprint reads it."""

    def radii(self, q_abs: float, level: float) -> NDArray[np.float64]:
        """Distances (Å⁻¹) along ρ̂, θ̂, φ̂ at which the profile falls to
        *level* (a fraction of the centre), for a peak at |Q| = *q_abs*."""
        ...


@dataclass(frozen=True, eq=False, slots=True)
class Measured:
    """What the detection measured at a peak; the footprint never measures.

    ``amp`` is the peak's excess over its background and ``noise`` the local
    per-voxel error (data units).  ``fwhm`` and ``reference`` are the peak's
    line-cut widths and the Bragg reference width along H, K, L (r.l.u.);
    ``profile`` the learned profile; ``cov`` the core's covariance (r.l.u.²,
    corrected for the core cut).  ``constrain`` clips the covariance footprint
    between its floor and ceiling (``None``: as the settings say);
    ``floor`` and ``ceiling`` (radius matrices, r.l.u.²) replace the node
    ellipsoid's, for the direct beam only.
    """

    amp: float = float("nan")
    noise: float = float("nan")
    fwhm: NDArray[np.float64] | None = None
    reference: NDArray[np.float64] | None = None
    profile: LearnedProfile | None = None
    cov: NDArray[np.float64] | None = None
    constrain: bool | None = None
    floor: NDArray[np.float64] | None = None
    ceiling: NDArray[np.float64] | None = None


class Place(NamedTuple):
    """Where a footprint is cut: the centre ``at`` (H, K, L), the voxel
    ``voxel`` its window is built about, the peak's ``intensity`` (for the
    intensity scale), round 1's rotation-aware half-segment ``stretch``
    (r.l.u.; None cuts the footprint itself) and the Bragg ``node`` whose
    integer-H guard applies (None: no guard)."""

    at: tuple[float, float, float]
    voxel: tuple[int, int, int]
    intensity: float = float("nan")
    stretch: tuple[float, float, float] | None = None
    node: tuple[float, float, float] | None = None


@dataclass(frozen=True, eq=False, slots=True)
class Footprint:
    """The hole a peak gets, about its centre.

    ``kind`` says which rule sized it: ``"resolution"`` (the node ellipsoid),
    ``"own"`` (the peak's own width), ``"profile"`` (the learned profile),
    ``"tilted"`` (the fitted covariance) or ``"box"`` (axis-aligned half-extents
    in H, K, L: where the frame is undefined, and the direct beam's fixed
    radii).  ``shape`` is ``A`` (r.l.u.⁻², ``δᵀAδ ≤ 1`` inside), ``None`` for a
    box.  ``final`` footprints are cut as they are; the others are finished
    when taken (:meth:`Footprints.cut`).  ``tail`` is a box's φ-tail (r.l.u.).

    A punch holds one for every peak, so it is kept small: slots, and nothing
    worked out and kept beside what it is made of.
    """

    kind: str
    shape: NDArray[np.float64] | None
    final: bool
    tail: float = 0.0
    _extent: tuple[float, float, float] | None = dataclasses.field(default=None, repr=False)

    @classmethod
    def box(cls, radii: tuple[float, float, float], tail: float = 0.0) -> Footprint:
        """The axis-aligned ellipsoid of half-extents *radii* along H, K, L
        (r.l.u.), with a φ-tail of *tail*: final."""
        return cls("box", None, True, tail, radii)

    @classmethod
    def fixed(cls, shape: NDArray[np.float64], kind: str = "tilted") -> Footprint:
        """The ellipsoid ``δᵀ·shape·δ ≤ 1`` as it is: final."""
        return cls(kind, shape, True)

    @property
    def extent(self) -> tuple[float, float, float]:
        """Half-extents along H, K and L (r.l.u.): the bounding box of the
        hole about its centre.  A box's are its radii; a shape matrix's are
        worked out each time they are asked (a cut asks once)."""
        if self._extent is not None:
            return self._extent
        assert self.shape is not None  # a box is made with its extent
        return bounding_radii(self.shape)


@dataclass(frozen=True, eq=False, slots=True)
class Cut:
    """The voxels a footprint takes at a place: on the window ``box`` of the
    grid, the ``body`` (the ellipsoid or capsule) and the integer-H ``guard``
    (None without one; it broadcasts to the window).  ``footprint`` is the
    final footprint that was cut."""

    box: Box
    body: NDArray[np.bool_]
    guard: NDArray[np.bool_] | None
    footprint: Footprint

    @property
    def taken(self) -> NDArray[np.bool_]:
        """The voxels taken: the body inside the guard."""
        return self.body if self.guard is None else self.body & self.guard


@dataclass(frozen=True)
class _Settings:
    """The punch settings a binding sizes footprints by, as read at binding."""

    punch_frame: str
    punch_spherical_radii: tuple[float, float, float] | None
    punch_q_radius: float | None
    punch_q_radii: tuple[float, float, float] | None
    intensity_scale: bool
    max_radius_scale: float
    margin: float
    phi_tail_hkl: float
    profile_n_sigma: float
    profile_max_radius_q: float
    integer_fit_radius_n_sigma: float
    integer_fit_max_radius_hkl: tuple[float, float, float] | None
    integer_fit_unconstrained: bool
    integer_h_guard_hkl: float | None


_SETTING_NAMES: Final = tuple(f.name for f in dataclasses.fields(_Settings))


# ---------------------------------------------------------------------------
# The binding
# ---------------------------------------------------------------------------


class Footprints:
    """The footprints of one grid under one set of punch settings.

    *vol* gives the grid (axes, UB, shape); its data are not read.  *settings*
    is any object with the punch's field names (``BraggRemover``,
    ``PunchParams``): they are read once, here, so a settings object changed
    afterwards does not change this binding, and one without a field raises
    ``TypeError`` naming it.  *override* replaces fields by name.  *h_forms*
    are the forms the integer-H guard applies to (H alone when None; with a
    symmetry the group's, ``GridSymmetry.h_forms``), or a function that makes
    them: it is called when a guard is first cut, once, so a binding that
    cuts no guarded hole (a detection's measurements, a record) never pays
    for them (a matrix inverse per operation of the group).

    A changed UB or changed settings need a new binding.
    """

    def __init__(
        self,
        vol: HKLVolume,
        settings: object,
        *,
        h_forms: (Sequence[NDArray[np.int64]]
                  | Callable[[], Sequence[NDArray[np.int64]]] | None) = None,
        **override: object,
    ) -> None:
        unknown = sorted(set(override) - set(_SETTING_NAMES))
        if unknown:
            raise TypeError(f"Footprints: no setting named {unknown[0]!r}")
        values: dict[str, Any] = {}
        for name in _SETTING_NAMES:
            if name in override:
                values[name] = override[name]
                continue
            try:
                values[name] = getattr(settings, name)
            except AttributeError:
                raise TypeError(
                    f"Footprints: the settings ({type(settings).__name__}) have no "
                    f"{name!r}") from None
        self._s = _Settings(**values)
        self._ub = vol.ub_matrix
        self._axes = (vol.h_axis, vol.k_axis, vol.l_axis)
        self._grid_shape = vol.shape
        self._steps = grid_steps(vol)
        self._h_forms_given = h_forms
        self._h_forms: tuple[NDArray[np.int64], ...] | None = None
        # The last spherical frame computed (``frame``): the UB array, its
        # bytes, the centre's bytes and the frame.
        self._last_frame: tuple[Any, bytes, bytes, Frame | None] | None = None
        self._box_extent: tuple[float, float, float] | None = None

    # -- reading the binding ------------------------------------------------

    @property
    def steps(self) -> tuple[float, float, float]:
        """The grid's steps along H, K and L (r.l.u., signed)."""
        return self._steps

    @property
    def ub(self) -> NDArray[np.float64]:
        """The UB matrix the binding sizes by (the grid's, hkl → Q in Å⁻¹)."""
        return self._ub

    @property
    def settings(self) -> _Settings:
        """The punch settings as read at binding (frozen): what the stacked
        sizing of many centres at once reads (``analysis.bragg_batch``)."""
        return self._s

    @property
    def box_extent(self) -> tuple[float, float, float]:
        """The HKL bounding box of the base Q ellipsoid.

        The axis-aligned fallback (a peak where the frame is undefined)
        punches it, and the default direct-beam punch is twice it.  In the
        spherical frame it is taken at a representative off-pole point along
        a* — the bounding-box scale depends on the radii and orientation, not
        on |Q|.
        """
        if self._box_extent is None:
            if str(self._s.punch_frame).lower() == "spherical":
                a = self._spherical_shape_matrix((1.0, 0.0, 0.0))
            else:
                a = self._q_shape_matrix()
            if a is None:
                raise ValueError("the punch ellipsoid is undefined for this UB matrix")
            self._box_extent = bounding_radii(a)
        return self._box_extent

    def frame(self, center_hkl: tuple[float, float, float]) -> Frame | None:
        """:func:`spherical_frame` at *center_hkl*, kept for the last centre asked.

        The node test asks for the frame at a node's voxel up to four times in
        a row (the background shell, the significance, the width test, the
        fit), and the record twice at a peak's centre.  The frame depends on
        the UB matrix and the centre alone; it is computed again unless both
        are the last call's: the same UB array (kept, so it cannot be another
        array at the same address) holding the same bytes, and a centre of the
        same bits (−0.0 is not 0.0 here).  The arrays returned are the kept
        ones, shared by every caller, so they are read-only: a write raises
        instead of changing every later frame at that centre.
        """
        ub = self._ub
        c = np.asarray(center_hkl, dtype=float).tobytes()
        u = np.asarray(ub).tobytes()
        last = self._last_frame
        if last is not None and last[0] is ub and last[1] == u and last[2] == c:
            return last[3]
        frame = spherical_frame(ub, center_hkl)
        if frame is not None:
            for v in frame:
                v.flags.writeable = False
        self._last_frame = (ub, u, c, frame)
        return frame

    # Twin: bragg_batch.StackedSizes.ceilings, on stacks of centres. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def ceiling(self, center_hkl: tuple[float, float, float]) -> NDArray[np.float64] | None:
        """The radius matrix (r.l.u.²) a covariance footprint at *center_hkl*
        may not exceed: the node ellipsoid's radii × ``max_radius_scale``, or
        ``integer_fit_max_radius_hkl``.  ``None`` where the frame is undefined."""
        a = self._active_shape_matrix(center_hkl)
        if a is None:
            return None
        return self._fit_ceiling(_inverse(a))

    # Twin: bragg_batch._windows, many windows at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def window(self, idx: tuple[int, int, int], radius_hkl: NDArray[np.float64]) -> Box:
        """Grid window around voxel ``idx`` covering ellipsoid ``radius_hkl``.

        The ellipsoid's HKL bounding box plus one voxel, so the window has the
        same extent in Å⁻¹ along every axis.  A fixed r.l.u. window spans
        |a*|/|c*| times more Q along a* than along c*, and truncates peaks along
        the short reciprocal axis.
        """
        steps = np.abs(np.asarray(self._steps))
        # half-extent of the ellipsoid along HKL axis i: √(Mᵢᵢ), M = A⁻¹ the radius matrix (r.l.u.²)
        half = np.sqrt(np.clip(np.diag(radius_hkl), 0.0, None))
        out = []
        for i, n, h, s in zip(idx, self._grid_shape, half, steps):
            w = int(np.ceil(h / s)) + 1
            out.append(slice(max(0, i - w), min(n, i + w + 1)))
        return out[0], out[1], out[2]

    # -- sizing -------------------------------------------------------------

    def size(
        self,
        at_hkl: tuple[float, float, float],
        measured: Measured | None = None,
        *,
        scale: float = 1.0,
    ) -> Footprint | None:
        """The footprint of a peak centred at *at_hkl*.

        Without a measurement, the node ellipsoid: the resolution ellipsoid of
        the punch frame, its radii × *scale* (the significance aperture's; 1
        for the hole).  It is not final: taken, it is scaled by the peak's
        intensity and given the margin.  ``None`` where the frame is undefined
        (the origin, in the spherical frame).

        With *measured*, the first rule it allows:

        1. **own width** — every ``fwhm`` finite: final.
        2. **profile** — a learned ``profile``, where the spherical frame is
           defined: final.
        3. **tilted** — a ``cov``, where the node ellipsoid (its floor) is
           defined: not final.

        ``None`` when none applies; NaN measurements never raise, the next
        rule applies.  Which fields a detection fills is ``punch_footprint``'s
        policy, not decided here.
        """
        if measured is None:
            a = self._active_shape_matrix(at_hkl, scale=scale)
            return None if a is None else Footprint("resolution", a, False)
        if measured.fwhm is not None and np.all(np.isfinite(measured.fwhm)):
            return Footprint("own", self._own(measured), True)
        if measured.profile is not None:
            shape = self._profile(at_hkl, measured)
            if shape is not None:
                return Footprint("profile", shape, True)
        if measured.cov is not None:
            shape = self._tilted(at_hkl, measured)
            if shape is not None:
                return Footprint("tilted", shape, False)
        return None

    def _own(self, measured: Measured) -> NDArray[np.float64]:
        """The own-width footprint's shape (``punch_footprint="own"``).

        Along H, K and L the peak's line-cut FWHM (at least the reference, the
        Bragg width) gives a Gaussian σ; the radius is where that Gaussian of
        the peak's excess falls to ``profile_n_sigma`` × the local noise, at
        least half the FWHM, capped at ``profile_max_radius_q``, plus
        ``margin`` (both in Å⁻¹, taken along each axis).

        The hole reaches each radius along its axis in the reciprocal metric:
        ``A_ij = G*_ij / (R_i·R_j)``, ``R_i`` the radius in Å⁻¹
        (:func:`shape_from_q_radii`, as ``punch_q_radii``).  Where the axes
        meet at right angles that is ``diag(1/r²)`` in r.l.u., computed so.
        On an oblique cell (hexagonal, monoclinic) ``diag(1/r²)`` is an
        ellipsoid with its axes along H, K and L in r.l.u., not in Q: on a
        hexagonal cell, for equal radii along a* and b*, it overshoots them
        along a* + b* (√(3/2)) and falls short along a* − b* (1/√2)
        (THY-113 P0-A).
        """
        fwhm, reference = measured.fwhm, measured.reference
        if fwhm is None or reference is None:
            raise TypeError("an own-width measurement needs fwhm and its reference width")
        amp, noise = measured.amp, measured.noise
        width = np.maximum(fwhm, reference)
        level = (float(self._s.profile_n_sigma) * noise
                 if np.isfinite(noise) and noise > 0 else np.nan)
        # Gaussian σ = FWHM / (2·√(2 ln 2)); amp·exp(−r²/2σ²) = level at r = σ·√(2·ln(amp/level)),
        # per H, K, L axis in r.l.u.
        sigma = width / (2.0 * np.sqrt(2.0 * np.log(2.0)))
        reach = (sigma * np.sqrt(2.0 * np.log(amp / level))
                 if np.isfinite(level) and amp > level else 0.5 * width)
        # |a*|, |b*|, |c*| in Å⁻¹ per r.l.u.: the cap and the margin (Å⁻¹) divided by them
        # are in r.l.u.
        q_per_rlu = np.linalg.norm(np.asarray(self._ub, dtype=np.float64), axis=0)
        cap = float(self._s.profile_max_radius_q) / q_per_rlu
        radii = np.minimum(np.maximum(reach, 0.5 * width), np.maximum(cap, 0.5 * width))
        radii = radii + max(0.0, float(self._s.margin)) / q_per_rlu
        if reciprocal_axes_orthogonal(self._ub):
            return np.diag(1.0 / radii**2)
        # R_i = rᵢ·|a*ᵢ| (Å⁻¹), and A_ij = G*_ij / (R_i·R_j) (r.l.u.⁻²): A_ii = 1/rᵢ², and
        # the cross terms G*_ij (a*ᵢ·a*ⱼ) are kept
        q_radii = radii * q_per_rlu
        return shape_from_q_radii(
            self._ub, (float(q_radii[0]), float(q_radii[1]), float(q_radii[2])))

    def _profile(
        self, at_hkl: tuple[float, float, float], measured: Measured,
    ) -> NDArray[np.float64] | None:
        """The profile-matched footprint's shape, or ``None`` where the frame
        is undefined (the origin).

        Along each of the peak's ρ̂, θ̂, φ̂ the radius is where its predicted
        tail — its excess times the profile — falls to ``profile_n_sigma`` ×
        the local noise, floored at the punch-frame (resolution) radii, capped
        at ``profile_max_radius_q``, plus ``margin``.
        """
        profile = measured.profile
        assert profile is not None
        frame = spherical_frame(self._ub, at_hkl)
        if frame is None:
            return None
        amp, noise = measured.amp, measured.noise
        # the profile value at which the predicted tail amp·profile(d) meets the noise:
        # level = n_σ·noise / amp
        level = (float(self._s.profile_n_sigma) * noise / amp
                 if amp > 0 and np.isfinite(noise) and noise > 0 else np.inf)
        q_abs = float(np.linalg.norm(self._ub @ np.asarray(at_hkl)))
        floor = np.asarray(self._s.punch_spherical_radii or RESOLUTION_RADII_Q, float)
        reach = profile.radii(q_abs, level)
        radii = np.minimum(np.maximum(reach, floor),
                           max(float(self._s.profile_max_radius_q), float(floor.max())))
        radii = radii + max(0.0, float(self._s.margin))
        r_mat = np.column_stack(frame)
        # A_Q = R·diag(1/r²)·Rᵀ, R = [ρ̂ θ̂ φ̂], radii r in Å⁻¹; A = UBᵀ·A_Q·UB in HKL
        a_q = (r_mat / radii**2) @ r_mat.T
        ub = self._ub
        shape = np.asarray(ub.T @ a_q @ ub, dtype=np.float64)
        return 0.5 * (shape + shape.T)

    # Twin: bragg_batch.fitted_shapes_stacked, on stacks of peaks. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _tilted(
        self, at_hkl: tuple[float, float, float], measured: Measured,
    ) -> NDArray[np.float64] | None:
        """The covariance footprint's shape: sized in Q, between the floor
        (the node ellipsoid at *at_hkl*) and its ceiling unless the
        measurement brings its own.  ``None`` where the floor is undefined."""
        cov = measured.cov
        assert cov is not None
        floor = measured.floor
        if floor is None:
            a_floor = self._active_shape_matrix(at_hkl)
            if a_floor is None:
                return None
            floor = _inverse(a_floor)
        ceiling = measured.ceiling if measured.ceiling is not None else self._fit_ceiling(floor)
        constrain = (not self._s.integer_fit_unconstrained if measured.constrain is None
                     else measured.constrain)
        return self._shape_from_q_covariance(cov, floor, ceiling, constrain=constrain)

    # -- cutting ------------------------------------------------------------

    def cut(
        self,
        footprint: Footprint | None,
        place: Place,
        *,
        reference: float | None = None,
        box: Box | None = None,
        pad: int = 0,
        segment: NDArray[np.float64] | None = None,
    ) -> Cut:
        """The voxels *footprint* takes at *place*.

        A footprint that is not final is finished first: a covariance
        footprint scaled by the peak's intensity against *reference* (needed
        with ``intensity_scale``), its φ-tail folded in and the margin added; a node
        ellipsoid, or ``None``, sized anew at the place from the settings'
        radii with the scale and the margin (the box of the base ellipsoid
        where the frame is undefined).  Taking a final footprint again gives
        the same cut.

        As the punch cuts it (neither *box* nor *segment*): the window is the
        footprint's bounding box about ``place.voxel``, the body the ellipsoid,
        or the capsule swept along ±``place.stretch``.

        As the tail sweep reads it: with *segment* (r.l.u.) the body is the
        footprint swept along ±*segment* on a window *pad* voxels wider than
        the capsule's bounding box; with *box* it is the footprint as round 1
        cut it (swept along ``place.stretch``, if any) on that window.

        The guard is the integer-H slab about ``place.node`` under every H
        form of the binding, ``None`` without a node or a guard setting.
        """
        final = self._finish(footprint, place, reference)
        if box is None and segment is None:
            return self._punched(final, place)
        return self._swept(final, place, box, pad, segment)

    def carve(
        self,
        keep: NDArray[np.bool_],
        items: Iterable[tuple[Footprint | None, Place, bool]],
        *,
        reference: float | None = None,
        protect: NDArray[np.bool_] | None = None,
    ) -> list[Footprint]:
        """Clear each item's footprint from *keep*, in place.

        An item is ``(footprint, place, protected)``: its cut
        (:meth:`cut`, with *reference*) is cleared from *keep*, less the
        voxels of *protect* (the volume's shape) when the item is protected.
        Voxels are only ever cleared, each inside its cut's window, so the
        result does not depend on the order of the items.  Returns the final
        footprints, in the items' order.
        """
        finals: list[Footprint] = []
        for footprint, place, protected in items:
            cut = self.cut(footprint, place, reference=reference)
            punch = cut.body  # this cut's own array: changed in place
            if cut.guard is not None:
                punch &= cut.guard
            if protected and protect is not None:
                punch &= ~protect[cut.box]
            keep[cut.box] &= ~punch
            finals.append(cut.footprint)
        return finals

    def _finish(
        self, footprint: Footprint | None, place: Place, reference: float | None,
    ) -> Footprint:
        """*footprint* as the punch cuts it at *place*: final.  *reference* is
        the intensity scaling's reference (``None`` only without scaling: with
        ``intensity_scale`` set and no reference it raises ``ValueError``,
        where a missing reference would otherwise scale against 1)."""
        if footprint is not None and footprint.final:
            return footprint
        if reference is None and self._s.intensity_scale:
            raise ValueError("intensity_scale is set: the footprint needs its scaling reference")
        s = self._scale_factor(place.intensity, reference if reference is not None else 1.0)

        # (1) The covariance fit (either frame): tilted ellipsoid with the
        #     φ-tail and margin folded into the matrix.
        if footprint is not None and footprint.kind == "tilted":
            assert footprint.shape is not None
            # the covariance fit's A / s²: every radius × s (the intensity scaling), and its
            # φ-tail (r.l.u.) × s too
            a = self._inflate_q_isotropic(
                self._fold_phi_tail(
                    footprint.shape / (s * s), place.at,
                    max(0.0, float(self._s.phi_tail_hkl)) * s),
                self._s.margin)
            return Footprint("tilted", a, True)

        # (2) No per-peak fit (search peaks, shape fit off, peaks too weak
        #     to measure): the base ellipsoid + Q-space margin + folded
        #     φ-tail.  ``_active_shape_matrix`` is per-peak in the spherical
        #     frame.
        _a = self._active_shape_matrix(place.at, scale=s, margin_q=self._s.margin)
        if _a is not None:  # None only when the frame is undefined (origin)
            a = self._fold_phi_tail(
                _a, place.at,
                max(0.0, float(self._s.phi_tail_hkl)) * s)
            return Footprint("resolution", a, True)

        # (3) Frame undefined (origin): the base's HKL bounding box,
        #     axis-aligned, with the union φ-tail.
        rh_base, rk_base, rl_base = self.box_extent
        mh, mk, ml = self._axis_hkl_margins_from_q_margin(self._s.margin)
        radii = (
            rh_base * s + mh,
            rk_base * s + mk,
            rl_base * s + ml,
        )
        return Footprint.box(radii, max(0.0, float(self._s.phi_tail_hkl)) * s)

    def _punched(self, final: Footprint, place: Place) -> Cut:
        """A final footprint's cut as the punch makes it: one ellipsoid,
        optionally stretched along ±``place.stretch`` (with a shape matrix:
        :func:`capsule_inside`, the rotation-aware round 1).

        A shape matrix cuts the general quadratic form ``δhklᵀ A δhkl ≤ 1``;
        the extent is then only the HKL bounding box used to size the local
        window, and the φ-tail is not added.  A box cuts the axis-aligned
        ellipsoid of its extent, with its φ-tail along the local K-L tangent.
        """
        dh, dk, dl = self._steps
        nh, nk, nl = self._grid_shape
        ih, ik, il = place.voxel
        rh, rk, rl = final.extent
        shape_matrix = final.shape
        phi_tail = final.tail
        stretch = (None if place.stretch is None or shape_matrix is None
                   else np.asarray(place.stretch, dtype=np.float64))
        if stretch is not None:
            rh, rk, rl = rh + abs(stretch[0]), rk + abs(stretch[1]), rl + abs(stretch[2])
        ch, ck, cl = place.at
        # The K-L ring directions are read only with a φ-tail.
        radial_tangent = (kl_ring_directions(self._ub, (ch, ck, cl)) if phi_tail > 0
                          else None)
        if phi_tail > 0 and radial_tangent is not None:
            krad, lrad, ktan, ltan = radial_tangent
            wk_extra = abs(ktan) * phi_tail
            wl_extra = abs(ltan) * phi_tail
        else:
            wk_extra = wl_extra = 0.0
        wh, wk, wl = (
            int(np.ceil(rh / abs(dh))),
            int(np.ceil((rk + wk_extra) / abs(dk))),
            int(np.ceil((rl + wl_extra) / abs(dl))),
        )
        hs, he = max(0, ih - wh), min(nh, ih + wh + 1)
        ks, ke = max(0, ik - wk), min(nk, ik + wk + 1)
        ls, le = max(0, il - wl), min(nl, il + wl + 1)
        h_axis, k_axis, l_axis = self._axes
        HH, KK, LL = window_axes(h_axis[hs:he], k_axis[ks:ke], l_axis[ls:le])
        dH, dK, dL = HH - ch, KK - ck, LL - cl
        if stretch is not None and shape_matrix is not None:
            punch = capsule_inside(dH, dK, dL, shape_matrix, stretch)
        elif shape_matrix is not None:
            punch = ellipsoid_inside(dH, dK, dL, shape_matrix=shape_matrix)
        else:
            punch = ellipsoid_inside(dH, dK, dL, radii=(rh, rk, rl))
        if shape_matrix is None and phi_tail > 0 and radial_tangent is not None:
            krad, lrad, ktan, ltan = radial_tangent
            # legacy φ-tail (axis-aligned punch only): a second ellipsoid in the K-L
            # radial/tangent frame,
            # (δH/rh)² + (d_rad/R)² + (d_tan/T)² ≤ 1 with d_rad = δK·krad + δL·lrad,
            # d_tan = δK·ktan + δL·ltan (r.l.u.), R = √((krad·rk)² + (lrad·rl)²),
            # T = √((ktan·rk)² + (ltan·rl)²) + phi_tail
            d_rad = dK * krad + dL * lrad
            d_tan = dK * ktan + dL * ltan
            radial_half = max(float(np.hypot(krad * rk, lrad * rl)), 1e-12)
            tangent_half = max(float(np.hypot(ktan * rk, ltan * rl)) + phi_tail, 1e-12)
            phi_ell = (
                (dH / rh) ** 2
                + (d_rad / radial_half) ** 2
                + (d_tan / tangent_half) ** 2
            )
            punch |= phi_ell <= 1.0
        return Cut((slice(hs, he), slice(ks, ke), slice(ls, le)), punch,
                   self._guard((HH, KK, LL), place), final)

    def _swept(
        self,
        final: Footprint,
        place: Place,
        box: Box | None,
        pad: int,
        segment: NDArray[np.float64] | None,
    ) -> Cut:
        """A final footprint's cut as the tail sweep reads it: on its own
        window (the capsule's bounding box and *pad* voxels) swept along
        ±*segment*, or on *box* as round 1 cut it.  Round 1's unstretched hole
        is the capsule with a zero segment here, as the sweep has always built
        it, not :func:`ellipsoid_inside`."""
        if final.shape is None:
            raise ValueError("a box footprint has no swept form")
        a = np.asarray(final.shape, dtype=np.float64)
        if box is None:
            assert segment is not None
            steps = np.abs(np.asarray(self._steps))
            # Half-extent of the capsule along each HKL axis: √((A⁻¹)_ii) for the ellipsoid
            # δᵀ·A·δ ≤ 1, plus |segment_i|; the window adds the pad.
            reach = np.sqrt(np.clip(np.diag(np.linalg.inv(a)), 0.0, None)) + np.abs(segment)
            half = np.ceil(reach / steps).astype(int) + pad
            b0, b1, b2 = (slice(max(0, i - w), min(n, i + w + 1))
                          for i, w, n in zip(place.voxel, half, self._grid_shape))
            box = (b0, b1, b2)
        h_axis, k_axis, l_axis = self._axes
        grids = window_axes(h_axis[box[0]], k_axis[box[1]], l_axis[box[2]])
        dh, dk, dl = (g - c for g, c in zip(grids, place.at))
        if segment is not None:
            body = capsule_inside(dh, dk, dl, a, segment)
        elif place.stretch is not None:
            body = capsule_inside(dh, dk, dl, a, np.asarray(place.stretch, dtype=np.float64))
        else:
            body = capsule_inside(dh, dk, dl, a, np.zeros(3))
        return Cut(box, body, self._guard(grids, place), final)

    def _forms(self) -> tuple[NDArray[np.int64], ...]:
        """The forms the integer-H guard applies to: made when first asked
        (the first guarded cut), then kept."""
        if self._h_forms is None:
            given = self._h_forms_given
            if given is None:
                self._h_forms = (np.array([1, 0, 0]),)
            else:
                self._h_forms = tuple(given() if callable(given) else given)
        return self._h_forms

    def _guard(
        self, grids: Sequence[NDArray[np.float64]], place: Place,
    ) -> NDArray[np.bool_] | None:
        """The integer-H guard's slab on a window (*grids*: its H, K, L
        coordinates), about the place's node; ``None`` when disabled."""
        if place.node is None or self._s.integer_h_guard_hkl is None:
            return None
        h, k, l = place.node
        node = (float(h), float(k), float(l))
        half_width = float(self._s.integer_h_guard_hkl)
        out: NDArray[np.bool_] | None = None
        for form in self._forms():
            offset: NDArray[np.float64] | float = 0.0
            # offset = f·(hkl − node), f = the H form (an integer row: H, or its image
            # under the symmetry); the punch keeps to |offset| ≤ half_width (r.l.u.)
            for c, grid, n0 in zip(form, grids, node):
                if c:
                    d = grid - n0
                    offset = offset + (d if c == 1 else float(c) * d)
            ok = np.asarray(np.abs(offset) <= max(float(half_width), 0.0))
            out = ok if out is None else out & ok
        return out

    # -- the rules ----------------------------------------------------------

    def _q_shape_matrix(
        self,
        *,
        scale: float = 1.0,
        margin_q: float = 0.0,
    ) -> NDArray[np.float64] | None:
        """HKL shape matrix ``A`` for the ``"q"`` frame, or ``None`` in the spherical one.

        The punch is ``δhklᵀ A δhkl ≤ 1`` (see :func:`ellipsoid_inside`).  With
        the metric ``g = UBᵀUB``:

        - ``punch_q_radius`` ρ (Å^-1, isotropic) → ``A = g / ρ²`` — a true Q-sphere
          ``|δQ| ≤ ρ`` for any crystal system.
        - ``punch_q_radii`` (ra, rb, rc) (Å^-1, the punch's reach along the
          reciprocal axes a*, b*, c*) → ``A_ij = g_ij / (rᵢ·rⱼ)``
          (:func:`shape_from_q_radii`), the anisotropic generalisation:
          equal radii give the Q-sphere above.

        ``scale`` applies intensity scaling; ``margin_q`` is an additive Q-space
        guard band (Å^-1) applied after scaling, matching the web Bragg controls.
        """
        if str(self._s.punch_frame).lower() != "q":
            return None
        ub = self._ub
        scale = max(0.0, float(scale))
        margin_q = max(0.0, float(margin_q))
        if self._s.punch_q_radii is not None:
            radii = tuple(
                float(r) * scale + margin_q for r in self._s.punch_q_radii
            )
            return shape_from_q_radii(ub, radii)  # type: ignore[arg-type]
        if self._s.punch_q_radius is not None:
            rho = float(self._s.punch_q_radius) * scale + margin_q
            if rho <= 0:
                raise ValueError("punch_q_radius must be positive")
            return (ub.T @ ub) / rho**2
        raise ValueError('punch_frame="q" requires punch_q_radius or punch_q_radii')

    # Twin: bragg_batch.node_shapes_stacked, on stacks of centres. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _spherical_shape_matrix(
        self,
        center_hkl: tuple[float, float, float],
        *,
        scale: float = 1.0,
        margin_q: float = 0.0,
    ) -> NDArray[np.float64] | None:
        """HKL shape matrix ``A`` (``δhklᵀAδhkl ≤ 1``) for the spherical punch.

        Builds ``A_Q = R diag(1/rρ², 1/rθ², 1/rφ²) Rᵀ`` with ``R = [ρ̂ θ̂ φ̂]`` at
        this peak, then ``A = UBᵀ A_Q UB``.  ``scale`` multiplies the radii;
        ``margin_q`` (Å⁻¹) is added to each radius after scaling — same contract as
        :meth:`_q_shape_matrix`.  Returns ``None`` at the origin (frame undefined).

        Isotropic ``rρ=rθ=rφ=ρ`` reduces to ``A = (UBᵀUB)/ρ²`` (a true Q-sphere),
        identical to the q-frame isotropic punch.
        """
        if self._s.punch_spherical_radii is None:
            raise ValueError(
                'punch_frame="spherical" requires punch_spherical_radii'
            )
        scale = max(0.0, float(scale))
        margin_q = max(0.0, float(margin_q))
        radii = tuple(float(r) * scale + margin_q for r in self._s.punch_spherical_radii)
        if min(radii) <= 0:
            raise ValueError("spherical radii must be positive")
        frame = self.frame(center_hkl)
        if frame is None:
            return None
        r_mat = np.column_stack(frame)  # columns ρ̂, θ̂, φ̂
        d = np.diag([1.0 / r**2 for r in radii])
        a_q = r_mat @ d @ r_mat.T
        ub = self._ub
        return np.asarray(ub.T @ a_q @ ub, dtype=np.float64)

    def _active_shape_matrix(
        self,
        center_hkl: tuple[float, float, float],
        *,
        scale: float = 1.0,
        margin_q: float = 0.0,
    ) -> NDArray[np.float64] | None:
        """Per-peak punch shape matrix for the active frame, or ``None``.

        Dispatches on ``punch_frame``: ``"q"`` → the global a\\*/b\\*/c\\* ellipsoid
        (``center_hkl`` ignored); ``"spherical"`` → the per-peak spherical frame,
        ``None`` at the origin (frame undefined).
        """
        frame = str(self._s.punch_frame).lower()
        if frame == "spherical":
            return self._spherical_shape_matrix(
                center_hkl, scale=scale, margin_q=margin_q)
        if frame == "q":
            return self._q_shape_matrix(scale=scale, margin_q=margin_q)
        return None

    # Twin: bragg_batch.fitted_shapes_stacked, on stacks of peaks. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _shape_from_q_covariance(
        self,
        cov_hkl: NDArray[np.float64],
        floor_hkl: NDArray[np.float64],
        ceiling_hkl: NDArray[np.float64],
        *,
        constrain: bool = True,
    ) -> NDArray[np.float64]:
        """HKL punch shape ``A`` from a peak's HKL covariance, sized in Q.

        The principal axes come from ``Σ_Q = UB·C·UBᵀ`` (Å⁻²), where the metric
        is physical; an eigen-decomposition in HKL would skew them by the
        |a*|:|b*|:|c*| ratios.  Each principal radius is
        ``integer_fit_radius_n_sigma``·σ plus half a voxel along that Q axis.
        With ``constrain`` the ellipsoid is clipped to lie inside
        ``ceiling_hkl`` and then to contain ``floor_hkl`` (radius matrices,
        ``A⁻¹``; see :func:`clip_ellipsoid`), so it is never smaller than the
        resolution.  Returns ``A = UBᵀ·M_Q⁻¹·UB``.
        """
        ub = self._ub
        n_sigma = max(float(self._s.integer_fit_radius_n_sigma), 0.0)
        lam, u = np.linalg.eigh(ub @ cov_hkl @ ub.T)
        # Half the voxel along each principal axis (columns = one grid step
        # along H, K, L in Q) — the same pad the profile's resolution flag uses.
        voxel_q = ub * np.abs(np.asarray(self._steps))
        # padᵢ = ½·√Σⱼ (ûᵢ·vⱼ)², vⱼ = column j of voxel_q (Å⁻¹), ûᵢ = principal axis i of Σ_Q
        pad = 0.5 * np.sqrt(((u.T @ voxel_q) ** 2).sum(axis=1))
        # rᵢ = n_σ·√λᵢ + padᵢ (Å⁻¹), λᵢ = the eigenvalues of Σ_Q = UB·C·UBᵀ (Å⁻²)
        r = n_sigma * np.sqrt(np.clip(lam, 0.0, None)) + pad
        r = np.maximum(r, np.finfo(np.float64).eps)
        # radius matrix in Q: M_Q = U·diag(r²)·Uᵀ, the ellipsoid δQᵀ·M_Q⁻¹·δQ ≤ 1
        m_q = (u * r**2) @ u.T
        if constrain:
            # the ceiling and floor radius matrices taken from HKL to Q: UB·M_hkl·UBᵀ
            m_q = clip_ellipsoid(m_q, ub @ ceiling_hkl @ ub.T, upper=True)
            m_q = clip_ellipsoid(m_q, ub @ floor_hkl @ ub.T, upper=False)
        a = ub.T @ np.linalg.inv(m_q) @ ub
        return np.asarray(0.5 * (a + a.T), dtype=np.float64)

    # Twin: bragg_batch.StackedSizes.ceilings, on stacks of centres. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _fit_ceiling(self, floor_hkl: NDArray[np.float64]) -> NDArray[np.float64]:
        """Radius matrix the covariance fit may not exceed (HKL)."""
        if self._s.integer_fit_max_radius_hkl is not None:
            return np.diag([float(r) ** 2 for r in self._s.integer_fit_max_radius_hkl])
        # radius matrix (squared radii) × max_radius_scale²: every radius × max_radius_scale
        return floor_hkl * float(self._s.max_radius_scale) ** 2

    def _fold_phi_tail(
        self,
        shape_matrix: NDArray[np.float64],
        center_hkl: tuple[float, float, float],
        phi_tail: float,
    ) -> NDArray[np.float64]:
        """Inflate ``A`` along the local K-L ring tangent by ``phi_tail`` (a rank-1
        modification of the covariance), replacing the legacy union-of-ellipsoids.

        The half-extent of ``δᵀAδ ≤ 1`` along unit ``u`` is ``sqrt(uᵀ A⁻¹ u)``;
        adding ``(2·h_t·φ + φ²)·t̂t̂ᵀ`` to ``A⁻¹`` grows the tangential half-extent
        from ``h_t`` to ``h_t + φ`` and leaves orthogonal extents unchanged.
        """
        if phi_tail <= 0:
            return shape_matrix
        rt = kl_ring_directions(self._ub, center_hkl)
        if rt is None:
            return shape_matrix
        _, _, ktan, ltan = rt
        t = np.array([0.0, ktan, ltan])  # unit K-L tangent (H component 0)
        cov = np.linalg.inv(shape_matrix)
        h_t = float(np.sqrt(max(float(t @ cov @ t), 0.0)))
        tau = 2.0 * h_t * phi_tail + phi_tail * phi_tail
        return np.asarray(np.linalg.inv(cov + tau * np.outer(t, t)), dtype=np.float64)

    def _axis_hkl_margins_from_q_margin(
        self,
        margin_q: float,
    ) -> tuple[float, float, float]:
        """Axis-aligned HKL margins equivalent to a Q-space guard band."""
        margin_q = max(0.0, float(margin_q))
        if margin_q <= 0:
            return 0.0, 0.0, 0.0
        # |a*|, |b*|, |c*| (Å⁻¹ per r.l.u.) = the column norms of UB;
        # margin (r.l.u.) = margin_q / |axis*|
        q_per_hkl = np.linalg.norm(self._ub, axis=0)
        return tuple(
            float(margin_q / q) if q > 0 and np.isfinite(q) else 0.0
            for q in q_per_hkl
        )  # type: ignore[return-value]

    def _inflate_q_isotropic(
        self,
        shape_matrix: NDArray[np.float64],
        margin_q: float,
    ) -> NDArray[np.float64]:
        """Grow each principal radius (taken in Q) by a Q-space margin (both
        frames size in Q)."""
        margin_q = max(0.0, float(margin_q))
        if margin_q <= 0:
            return shape_matrix
        ub = self._ub
        ub_inv = np.linalg.inv(ub)
        # A_Q = UB⁻ᵀ·A·UB⁻¹ = V·diag(λ)·Vᵀ (δQᵀ·A_Q·δQ ≤ 1); each principal radius 1/√λᵢ (Å⁻¹) grows
        # by margin_q, and A' = UBᵀ·V·diag(1/r²)·Vᵀ·UB takes it back to HKL
        lam, vecs = np.linalg.eigh(ub_inv.T @ shape_matrix @ ub_inv)  # A in Q
        radii = 1.0 / np.sqrt(np.clip(lam, 1e-300, None)) + margin_q
        a = ub.T @ ((vecs / radii**2) @ vecs.T) @ ub
        return np.asarray(0.5 * (a + a.T), dtype=np.float64)

    def _scale_factor(self, peak: float, ref: float) -> float:
        if not self._s.intensity_scale or not np.isfinite(peak) or ref <= 0:
            return 1.0
        # radius multiplier: (I / I_ref)^⅓ clipped to [1, max_radius_scale]
        return float(np.clip((peak / ref) ** (1.0 / 3.0), 1.0, self._s.max_radius_scale))
