# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""3D-ΔPDF computation via Fourier transform of diffuse scattering.

The three-dimensional difference pair distribution function (3D-ΔPDF) is:

    Δρ(r) = FT[ I_diffuse(Q) ]
           = FT[ I_total(Q) − I_Bragg(Q) ]

where I_diffuse is the background-corrected, Bragg-punched, backfilled
volume. The result reveals real-space pair correlations from local disorder.

References
----------
Weber & Simonov, Z. Kristallogr. 227, 238–247 (2012)
Simonov, Weber & Steurer, J. Appl. Cryst. 47, 2011–2018 (2014)
"""

from __future__ import annotations

import dataclasses
import functools
import itertools
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage
from scipy.fft import fftfreq, fftn, fftshift, ifftn, ifftshift, next_fast_len
from scipy.ndimage import gaussian_filter

from nebula3d.core import HKLVolume, q_magnitude_from_axes
from nebula3d.symmetry import format_op, point_group
from nebula3d.utils.counting import bincount
from nebula3d.utils.reciprocal_space import direct_cell, no_cell

Window = Literal["hann", "gaussian", "none"]
WindowShape = Literal["auto", "separable", "ellipsoid"]

_AXES = "xyz"  # real-space axes along a, b, c


def _axis_cosines(
    cell_angles: tuple[float, float, float],
) -> tuple[float, float, float]:
    """``(cos α, cos β, cos γ)``, snapping 90° to an exact zero so an orthogonal
    cell reproduces ``sqrt(x² + y² + z²)`` bit-for-bit."""
    return tuple(  # type: ignore[return-value]
        0.0 if abs(float(t) - 90.0) < 1e-9 else float(np.cos(np.radians(t)))
        for t in cell_angles)


def real_space_radius(
    x: NDArray[np.floating] | float,
    y: NDArray[np.floating] | float,
    z: NDArray[np.floating] | float,
    cell_angles: tuple[float, float, float] = (90.0, 90.0, 90.0),
) -> NDArray[np.float64]:
    """True distance ``|r|`` (Å) of oblique ΔPDF coordinates ``(x, y, z)``.

    ``r = x·â + y·b̂ + z·ĉ``, so
    ``|r|² = x² + y² + z² + 2(xy·cos γ + xz·cos β + yz·cos α)``.  The arguments
    broadcast: pass the 1-D axes as ``x[:, None, None]`` etc. for a full grid,
    which then costs one volume-sized array (no meshgrids).
    """
    ca, cb, cg = _axis_cosines(cell_angles)
    x, y, z = (np.asarray(v, dtype=np.float64) for v in (x, y, z))
    r2 = np.asarray(z * (2.0 * (cb * x + ca * y)))  # the only full-size array
    r2 += z * z
    r2 += x * x + y * y + 2.0 * cg * x * y
    return np.sqrt(np.maximum(r2, 0.0, out=r2), out=r2)


def _unit_axes(
    cell_angles: tuple[float, float, float],
) -> dict[str, NDArray[np.float64]]:
    """Unit vectors â, b̂, ĉ in an orthonormal frame (â along x, b̂ in xy)."""
    ca, cb, cg = _axis_cosines(cell_angles)
    # b̂ = (cos γ, sin γ, 0);  ĉ = (cos β, (cos α − cos β·cos γ) / sin γ, √(1 − ĉx² − ĉy²)),
    # so that â·b̂ = cos γ, â·ĉ = cos β, b̂·ĉ = cos α and |ĉ| = 1.
    sg = float(np.sqrt(1.0 - cg * cg))
    cy = (ca - cb * cg) / sg
    c_hat = np.array([cb, cy, np.sqrt(max(1.0 - cb * cb - cy * cy, 0.0))])
    return {"x": np.array([1.0, 0.0, 0.0]), "y": np.array([cg, sg, 0.0]), "z": c_hat}


def section_geometry(
    cell_angles: tuple[float, float, float],
    horizontal: str,
    vertical: str,
    cut: float,
) -> tuple[float, tuple[float, float], float]:
    """How to draw one ΔPDF section, and where true distances sit in it.

    The section is spanned by two lattice axes (``'x'``, ``'y'``, ``'z'`` =
    along a, b, c) at ``cut`` Å along the third.  Drawn at its real angle θ,
    the point with in-plane coordinates ``(h, v)`` appears at
    ``X = h + v·cos θ``, ``Y = v·sin θ`` (horizontal axis to the right).

    Returns ``(θ in degrees, (cx, cy), d)``: the display position of the
    section point nearest the origin and the plane's distance from it, so a
    point drawn at ``(X, Y)`` has ``|r|² = (X − cx)² + (Y − cy)² + d²``.  For an
    orthogonal cell this is ``(90, (0, 0), |cut|)``.
    """
    units = _unit_axes(cell_angles)
    fixed = next(ax for ax in _AXES if ax not in (horizontal, vertical))
    e_h, e_v = units[horizontal], units[vertical]
    # cos θ = ê_h·ê_v;  ŷ = (ê_v − cos θ·ê_h) / |…| is the in-plane unit vector ⊥ ê_h.
    # p₀ = cut·ê_fixed is the plane's point on the third axis: (x0, y0) are its in-plane
    # components along (ê_h, ŷ) and d = |p₀ − x0·ê_h − y0·ŷ| its out-of-plane part, so the
    # point drawn at (X, Y) is r = (X + x0)·ê_h + (Y + y0)·ŷ + (out-of-plane part of p₀).
    cos_t = float(e_h @ e_v)
    y_hat = e_v - cos_t * e_h
    y_hat /= np.linalg.norm(y_hat)
    p0 = float(cut) * units[fixed]
    x0, y0 = float(p0 @ e_h), float(p0 @ y_hat)
    perp = float(np.linalg.norm(p0 - x0 * e_h - y0 * y_hat))
    angle = 90.0 if cos_t == 0.0 else float(np.degrees(np.arccos(cos_t)))
    return angle, (-x0 + 0.0, -y0 + 0.0), perp

#: Threads for the 3D FFTs.  ``-1`` = all cores (scipy.fft / pocketfft).  The
#: transform is the dominant cost of the Q–R band round trip; multithreading it
#: is bit-for-bit identical to the single-threaded result (same pocketfft plan,
#: just split over independent 1-D transforms).
_FFT_WORKERS = -1


@dataclass(frozen=True)
class EllipsoidWindow:
    """An apodization window that depends on one ellipsoidal radius ρ.

    ``w = f(ρ)`` with ``ρ² = (h, k, l)·form·(h, k, l)ᵀ`` (h, k, l in r.l.u.)
    and ``f`` the profile the separable window uses along one axis: Hann
    ``cos²(πρ/2)``, the Gaussian shifted to zero at ``ρ = 1``, or 1 for
    ``"none"`` — and 0 for ``ρ ≥ 1``.  ``form`` comes from
    :func:`_invariant_ellipsoid`, so the window is invariant under the
    lattice's point symmetry and vanishes on the box faces — or, fitted to a
    measured support (:func:`_fit_to_support`), the same ellipsoid shrunk by
    ``scale``.  It is never materialised in 3-D: :meth:`planes` yields one H
    plane at a time, which the forward transform, the weighted mean and the
    deapodization stream.
    """

    form: NDArray[np.float64]
    kind: Window
    sigma: float
    h_axis: NDArray[np.float64]
    k_axis: NDArray[np.float64]
    l_axis: NDArray[np.float64]
    # ρ = ρ_box / scale: < 1 when the ellipsoid was shrunk to the support.
    scale: float = 1.0

    def rho2_planes(self) -> Iterator[NDArray[np.float64]]:
        """``ρ²`` on each H plane in turn, as ``(nk, nl)`` float64."""
        f = self.form
        k = self.k_axis[:, None]
        l_ = self.l_axis[None, :]
        # ρ² = kl + h·lin + f₀₀h²: the two plane-sized terms are shared.
        kl = f[1, 1] * k * k + 2.0 * f[1, 2] * k * l_ + f[2, 2] * l_ * l_
        lin = 2.0 * (f[0, 1] * k + f[0, 2] * l_)
        for h in self.h_axis:
            rho2 = kl + float(h) * lin
            rho2 += f[0, 0] * float(h) * float(h)
            yield rho2

    def planes(self) -> Iterator[NDArray[np.float64]]:
        """The window on each H plane in turn, as ``(nk, nl)`` float64."""
        for rho2 in self.rho2_planes():
            yield _radial_taper(rho2, self.kind, self.sigma)

    def weighted_mean(
        self, data: NDArray[np.floating],
        support: NDArray[np.bool_] | None = None,
    ) -> float:
        """``Σ w·data / Σ w`` over *support* (all voxels if None), in float64
        one plane at a time.  *data* must be zero outside the support."""
        acc = total = 0.0
        for i, w in enumerate(self.planes()):
            total += float(w.sum() if support is None else w[support[i]].sum())
            acc += float((w * data[i]).sum(dtype=np.float64))
        return acc / total if total else 0.0

    def apply(self, data: NDArray[np.floating]) -> None:
        """Multiply *data* by the window in place, one plane at a time."""
        for i, w in enumerate(self.planes()):
            data[i] *= w


@dataclass
class DeltaPDF:
    """Real-space 3D-ΔPDF result.

    Attributes
    ----------
    data:
        Shape (na, nb, nc) real-valued ΔPDF in Å^-3 (or arbitrary units).
    x_axis, y_axis, z_axis:
        Real-space coordinates along the direct axes a, b, c, in Å (``u·|a|``,
        ``v·|b|``, ``w·|c|`` for fractional ``u, v, w``) — or fractional units
        if ``real_space_angstrom=False`` was passed to :func:`compute_delta_pdf`
        or the volume records no cell (:func:`nebula3d.utils.no_cell`).
        The grid is the FFT's native one, so for a non-orthogonal cell these
        are *oblique* coordinates: the point ``(x, y, z)`` sits at
        ``r = x·â + y·b̂ + z·ĉ``.  Use :attr:`cell_angles` with
        :func:`real_space_radius` / :func:`section_geometry` for true distances
        and for drawing sections at their real angles.
    q_max:
        |Q|_max used in the transform (Å^-1), for reference.
    apodization:
        Window function applied before FFT.
    """

    data: NDArray[np.floating]
    x_axis: NDArray[np.float64]
    y_axis: NDArray[np.float64]
    z_axis: NDArray[np.float64]
    q_max: float
    apodization: str

    # --- inverse-transform metadata (populated by compute_delta_pdf) ----------
    # Everything needed to map the ΔPDF back to the reciprocal-space volume it
    # came from (see invert_delta_pdf).  Optional / default-None so older callers
    # and serialised results stay valid.
    pad_width: tuple[tuple[int, int], ...] | None = None
    cropped_shape: tuple[int, int, int] | None = None
    # The window: three 1-D factors (separable) or an ellipsoid; one is set.
    window_axes: tuple[NDArray[np.float64], ...] | None = None
    window_ellipsoid: EllipsoidWindow | None = None
    # Window-weighted mean removed BEFORE windowing (input = w·(I − bg − c)).
    subtracted_mean: float = 0.0
    smooth_bg: NDArray[np.floating] | None = None
    h_axis_c: NDArray[np.float64] | None = None
    k_axis_c: NDArray[np.float64] | None = None
    l_axis_c: NDArray[np.float64] | None = None
    ub_matrix: NDArray[np.float64] | None = None
    # Voxels whose data were transformed (cropped grid): the support given,
    # cut to the |Q| band.  Outside it the transform input was ΔI = 0.  None
    # when every voxel was (no support or all True, and no band that cuts).
    support: NDArray[np.bool_] | None = None
    # Share of the window's weight on unmeasured space reaching a box face
    # (where the coverage ends): ~0 means the transform never reached past the
    # measured reciprocal space.  None without a support.
    window_open_weight: float | None = None
    # Why "auto" cut the window to the shortest reach of axes the lattice, or
    # without a cell the declared operations, map onto each other
    # (:func:`unequal_axes_window_note`); None otherwise.
    window_note: str | None = None
    # The operations declared for a volume without a cell, as text ("h,k,l;
    # …"), when they map one axis onto another (:func:`move_axes`); else None,
    # as for every volume with a cell.
    window_symmetry: str | None = None

    @property
    def window_shape(self) -> str:
        """The window geometry used: ``"separable"`` or ``"ellipsoid"``."""
        return "ellipsoid" if self.window_ellipsoid is not None else "separable"

    @property
    def cell_angles(self) -> tuple[float, float, float]:
        """Direct-cell angles ``(α, β, γ)`` in degrees between the b–c, a–c and
        a–b axes; ``(90, 90, 90)`` when the UB matrix is unknown or singular."""
        if self.ub_matrix is None:
            return (90.0, 90.0, 90.0)
        try:
            _, _, _, alpha, beta, gamma = direct_cell(self.ub_matrix)
        except np.linalg.LinAlgError:
            return (90.0, 90.0, 90.0)
        return (alpha, beta, gamma)

    def slice_hk0(self) -> NDArray[np.floating]:
        """Return the l=0 (z=0) slice."""
        mid = self.data.shape[2] // 2
        return self.data[:, :, mid]

    def slice_h0l(self) -> NDArray[np.floating]:
        """Return the k=0 (y=0) slice."""
        mid = self.data.shape[1] // 2
        return self.data[:, mid, :]

    def slice_0kl(self) -> NDArray[np.floating]:
        """Return the h=0 (x=0) slice."""
        mid = self.data.shape[0] // 2
        return self.data[mid, :, :]


@dataclass
class _ForwardPlan:
    """Everything between the pure-Python preparation and the FFT core.

    ``data`` is the compact (cropped, NaN-filled, background/band-processed,
    mean-subtracted, windowed) volume that enters the transform; the padded
    array is materialised only inside the FFT core — a replaceable backend
    (scipy here; WebGPU in the browser) that computes
    ``fftshift(real(fftn(ifftshift(pad(data)))))``.
    """

    data: NDArray[np.floating]
    pad_width: list[tuple[int, int]]
    padded_shape: tuple[int, ...]
    cropped_shape: tuple[int, ...]
    window_axes: tuple[NDArray[np.float64], ...] | None
    window_ellipsoid: EllipsoidWindow | None
    subtracted_mean: float
    smooth_bg: NDArray[np.floating] | None
    h_axis: NDArray[np.float64]
    k_axis: NDArray[np.float64]
    l_axis: NDArray[np.float64]
    q_max: float
    apodization: str
    real_space_angstrom: bool
    ub_matrix: NDArray[np.float64]
    support: NDArray[np.bool_] | None = None
    window_open_weight: float | None = None
    window_note: str | None = None
    window_symmetry: str | None = None


def _fft_core_forward(plan: _ForwardPlan) -> NDArray[np.floating]:
    """The scipy FFT backend: pad → centred transform → real part.

    The input has its Q=0 origin at the array centre, but fftn treats index
    [0,0,0] as the origin.  Without ifftshift the transform picks up a linear
    phase ramp e^{-iπk} → (-1)^k, which flips the sign of real-space features
    by pixel parity and splits each correlation peak into mixed +/- lobes.
    The correct centred transform is fftshift(fftn(ifftshift(·))) — computed
    in explicit steps that free each intermediate before the next allocates
    (the complex spectrum alone is 2 padded volumes), and taking the real
    part BEFORE fftshift (they commute: fftshift only permutes elements) so
    the shift copies a real array, not a complex one.
    """
    data = np.pad(plan.data, plan.pad_width, mode="constant")
    # Release the compact volume as soon as the padded copy exists (the same
    # rebinding discipline the pre-refactor code had — peak stays 2 volumes).
    plan.data = np.empty((0, 0, 0), dtype=data.dtype)
    data = ifftshift(data)
    # pocketfft dispatches on dtype: float64 -> complex128, float32 ->
    # complex64 — the float32 mode halves the transform's peak automatically.
    # Unnormalised DFT, per axis: F[n] = Σ_m I[m]·exp(−2πi·m·n / N), with m, n counted from
    # the centre voxel (the two shifts) — no 1/N and no Δh·Δk·Δl volume factor.
    ft = fftn(data, workers=_FFT_WORKERS)
    del data  # free the padded input before the real-part copy below
    # Materialise the real part (valid for centrosymmetric I(Q)): np.real()
    # returns a VIEW that would otherwise pin the complex buffer (2 padded
    # volumes) for the DeltaPDF's whole lifetime.
    out = np.ascontiguousarray(ft.real)
    del ft
    return fftshift(out)


def _finish_forward(
    plan: _ForwardPlan, delta_pdf: NDArray[np.floating],
) -> DeltaPDF:
    """Real-space axes + the DeltaPDF dataclass (backend-independent)."""
    nh, nk, nl = plan.padded_shape
    h_axis, k_axis, l_axis = plan.h_axis, plan.k_axis, plan.l_axis
    dh = (h_axis[-1] - h_axis[0]) / max(len(h_axis) - 1, 1)
    dk = (k_axis[-1] - k_axis[0]) / max(len(k_axis) - 1, 1)
    dl = (l_axis[-1] - l_axis[0]) / max(len(l_axis) - 1, 1)

    # FFT frequency grid (in reciprocal of HKL step → direct lattice units)
    # u_j = j / (N·Δh), j centred on 0: the conjugate of h in exp(−2πi·h·u), so u counts
    # unit cells along a (range ±1/(2Δh), step 1/(N·Δh)); likewise v along b, w along c.
    x_frac = fftshift(fftfreq(nh, d=dh))
    y_frac = fftshift(fftfreq(nk, d=dk))
    z_frac = fftshift(fftfreq(nl, d=dl))

    if plan.real_space_angstrom and not no_cell(plan.ub_matrix):
        # Convert fractional direct-lattice coordinates to Å
        # Real-space basis vectors = columns of (UB/2π)^{-T}  times 2π
        # i.e., direct lattice = 2π * inv(UB)^T
        try:
            direct = 2 * np.pi * np.linalg.inv(plan.ub_matrix).T
            a_vec = direct[:, 0]
            b_vec = direct[:, 1]
            c_vec = direct[:, 2]
            x_axis = x_frac * np.linalg.norm(a_vec)
            y_axis = y_frac * np.linalg.norm(b_vec)
            z_axis = z_frac * np.linalg.norm(c_vec)
        except np.linalg.LinAlgError:
            x_axis, y_axis, z_axis = x_frac, y_frac, z_frac
    else:
        x_axis, y_axis, z_axis = x_frac, y_frac, z_frac

    return DeltaPDF(
        data=delta_pdf,
        x_axis=x_axis,
        y_axis=y_axis,
        z_axis=z_axis,
        q_max=plan.q_max,
        apodization=plan.apodization,  # type: ignore[arg-type]
        pad_width=tuple(tuple(pw) for pw in plan.pad_width),  # type: ignore[misc]
        cropped_shape=plan.cropped_shape,  # type: ignore[arg-type]
        window_axes=plan.window_axes,
        window_ellipsoid=plan.window_ellipsoid,
        subtracted_mean=plan.subtracted_mean,
        smooth_bg=plan.smooth_bg,
        h_axis_c=h_axis,
        k_axis_c=k_axis,
        l_axis_c=l_axis,
        ub_matrix=plan.ub_matrix.copy(),
        support=plan.support,
        window_open_weight=plan.window_open_weight,
        window_note=plan.window_note,
        window_symmetry=plan.window_symmetry,
    )


def compute_delta_pdf(
    vol: HKLVolume,
    apodization: Window = "gaussian",
    gaussian_sigma: float = 0.4,
    zero_pad: bool = True,
    subtract_mean: bool = True,
    real_space_angstrom: bool = True,
    crop_hkl: tuple[float, float, float] | None = None,
    q_band: tuple[float, float] | None = None,
    subtract_smooth_bg: float | tuple[float, float, float] | None = None,
    window_shape: WindowShape = "auto",
    support: NDArray[np.bool_] | None = None,
    support_tol: float = 1e-3,
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> DeltaPDF:
    """Compute the 3D-ΔPDF from a diffuse scattering volume.

    The input *vol* should be the fully cleaned, Bragg-punched, and
    backfilled diffuse scattering volume.

    Parameters
    ----------
    vol:
        Cleaned HKLVolume (output of backfill_bragg).
    apodization:
        Window function applied in Q-space before FFT to suppress
        termination ripples:
        - ``"gaussian"`` (default): Gaussian with σ = *gaussian_sigma* × the
          box half-width, shifted to reach zero at the box edge
        - ``"hann"``: cosine-squared taper
        - ``"none"``: no window (hard truncation)

        The defaults, ``"gaussian"`` with *gaussian_sigma* 0.4, are the
        pipeline's (:class:`nebula3d.pipeline.DeltaPdfParams`), so a call
        with no window transforms as the pipeline's ΔPDF stage does.  Before
        2026-10 they were ``"hann"`` and 0.5.
    gaussian_sigma:
        Width parameter for Gaussian window (fraction of Q_max).
    zero_pad:
        Pad to the next fast FFT length (5-smooth) for an efficient FFT.
    subtract_mean:
        Subtract the window-weighted mean intensity ``Σ w·I / Σ w`` before
        windowing, so the transformed input sums to zero (no r=0 spike)
        and the removed constant lands only at r≈0 (no box-edge streaks).
    real_space_angstrom:
        If True, compute real-space axes in Å using the UB matrix; a volume
        without a cell (its UB the identity) has none to use, and gets
        fractional units.
        If False, axes are in fractional units (1/HKL step).
    crop_hkl:
        Optional ``(h_max, k_max, l_max)`` in r.l.u.  When given, the
        volume is symmetrically cropped to ``|H| ≤ h_max``,
        ``|K| ≤ k_max``, ``|L| ≤ l_max`` before the FFT.  Cropping to a
        smaller, more uniform region of Q-space suppresses edge artifacts
        that arise from incomplete coverage or detector gaps at high Q.
    q_band:
        Optional spherical ``(q_min, q_max)`` shell in Å⁻¹, a hard cut:
        outside the shell nothing is transformed.  As outside a *support*,
        the input there is ``ΔI = 0`` rather than ``I = 0``: the mean is taken
        over the shell (and the support) only, so the cut adds no step of
        ``−c`` at its edge.  Unlike a support, the band does not move the
        window, which stays fitted to the box and the coverage.  ``None``
        keeps the full cropped reciprocal-space range.
    subtract_smooth_bg:
        Optional Gaussian-blur sigma in r.l.u.  When set, a smooth
        Gaussian-blurred background is subtracted from the (filled) volume
        *before* windowing so that only the oscillatory diffuse modulation
        transforms.  The broad diffuse envelope that survives ring removal /
        Bragg punch / backfill is approximately separable; its FT would
        otherwise concentrate on the principal axes as a bright cross through
        the origin (see ``docs/algorithms/delta_pdf.md``).  Typical value
        ``~1.5``.  Trade-off: also removes genuine very-long-period / low-``r``
        correlations, which live at the same scale as the background.

        Pass a scalar for an isotropic-in-r.l.u. 3D blur, or a tuple
        ``(sigma_h, sigma_k, sigma_l)`` for per-axis control.  Use
        ``sigma_h = 0`` (e.g. ``(0, 1.5, 1.5)``) to estimate the background
        **slice-wise** — independently on each H plane — which is the right
        choice for H-layered/modulated data (an isotropic H-blur would smear
        the H=0/±1/3/±2/3 layers into each other's background).  This is
        mathematically identical to doing the 2D per-plane background
        subtraction and then a single 3D FFT (subtraction is linear and
        commutes with the transform).

        Where some voxels hold no data — off the *support*, or non-finite
        when no support is given — the background is the blur normalised over
        the voxels S that do, ``G*(I·S) / G*S`` on S, and 0 off S, so the
        unmeasured voxels are not averaged in as zeros (which pulled it down
        near the edge of the coverage and left a positive shelf in
        ``I − background``).  Near that edge the normalised blur is one-sided,
        so a background that slopes or curves there still leaves a bias.  It
        depends on the slope, the curvature and the coverage, and is not
        bounded by the old shelf: where the background falls towards the edge
        it can be larger.  A volume where every voxel holds data is blurred as
        before.  The background is kept in the result (``smooth_bg``), 0 off
        S, and :func:`invert_delta_pdf` adds it back: with a support the
        inverse is 0 off it; without one a voxel with no data can come back
        non-zero for an input that is not centrosymmetric, as the ΔPDF keeps
        only the real part of the transform.
    window_shape:
        Geometry of the window whose profile *apodization* sets:

        - ``"separable"``: a product of 1-D tapers along H, K and L, each
          zero at its own pair of box faces.
        - ``"ellipsoid"``: the taper as a function of ρ, the radius of the
          largest ellipsoid that fits in the box and that every symmetry of
          the lattice (found from the UB) maps onto itself; ``ρ = 1`` on it.
          For a hexagonal cell, ``ρ² = (Q⊥/d_ab)² + (Q∥/d_c)²`` with ``d`` the
          distances of the box faces from ``Q = 0``.
        - ``"auto"``: ``"ellipsoid"`` when a symmetry of the lattice mixes the
          axes in a way no product of 1-D tapers can follow — the 6-fold axis
          of a hexagonal cell, ``(h, k, l) → (−k, h + k, l)`` — otherwise
          ``"separable"``.  Where a symmetry maps one axis onto another that
          the box reaches less far (a tetragonal or cubic box cropped
          unequally), the taper along each such axis reaches zero at the
          shortest reach, so the window keeps the lattice's symmetry; the
          ΔPDF's ``window_note`` says so.  The lattice's symmetry is read from
          the UB to 5 % of its metric, so a nearly tetragonal cell (b/a within
          about 2.5 % of 1) counts.  With a *support*, ``"ellipsoid"`` also
          where the coverage ends inside the box (below).  ``"none"`` stays no
          window at all.

        A volume without a cell (:func:`nebula3d.utils.no_cell`) shows no
        lattice, so the only symmetry is ``r ≡ −r``: ``"auto"`` is separable
        over the whole box (or the ellipsoid, for a *support*), and the
        ellipsoid touches all six faces.  See *symmetry_ops*.
    support:
        Optional boolean mask on *vol*'s grid: True where the volume holds
        data (measured or filled), False where it does not — e.g. the
        backfilled volume's ``mask``, False on the unmeasured space it leaves
        open.  Outside the support the transform input is ``ΔI = 0`` rather
        than ``I = 0``, and the mean is taken over the support, so a missing
        region adds no step of ``−c``.  Unsupported space that reaches the box
        faces is where the coverage ends: the window is then an ellipsoid
        (``"auto"`` switches to one when the separable window puts more than
        *support_tol* of its weight there) shrunk until at most *support_tol*
        of its weight lies on that space, so it tapers to zero at the
        coverage edge instead of the box faces.  Holes enclosed by data do
        not shrink it.  ``None``, or a mask that is all True, changes nothing.
    support_tol:
        Largest fraction of the window's weight allowed on unsupported space
        that reaches the box faces.  0 shrinks the ellipsoid until none is
        inside it; the default ignores thin channels of a few voxels, which
        would otherwise collapse the window.
    symmetry_ops:
        The symmetry operations declared for the data, as HKL matrices.  Read
        only for a volume without a cell.  Operations that map one axis onto
        another or mix two (4/mmm, 6/mmm; :func:`move_axes`) shape the window
        as a lattice of that symmetry would; those that only turn axes round
        (−1, 2/m, mmm) take nothing from the whole box.

    Returns
    -------
    DeltaPDF
    """

    plan = _prepare_forward(
        vol, apodization=apodization, gaussian_sigma=gaussian_sigma,
        zero_pad=zero_pad, subtract_mean=subtract_mean,
        real_space_angstrom=real_space_angstrom, crop_hkl=crop_hkl,
        q_band=q_band, subtract_smooth_bg=subtract_smooth_bg,
        window_shape=window_shape, support=support, support_tol=support_tol,
        symmetry_ops=symmetry_ops)
    delta_pdf = _fft_core_forward(plan)
    return _finish_forward(plan, delta_pdf)


#: How far from 0, as a share of the step, an axis may sit at the voxel the
#: transform takes as Q = 0.
FFT_ORIGIN_TOL = 1e-3


class WindowSupportError(ValueError):
    """The measured coverage leaves the apodization window no room around Q = 0."""


#: What the user sees when the coverage gaps reach Q = 0 (WindowSupportError).
#: The web page offers "Symmetrize here" beside it, which switches the symmetry
#: average on (stage 0, ``PipelineParams.symmetry_average``) with the Laue class
#: the file declares or the user chooses.
WINDOW_SUPPORT_MESSAGE = (
    "No measured region around Q = 0 for the 3D-ΔPDF window. Unmeasured voxels "
    "open to the box edge reach the origin, so a window shrunk to the coverage has "
    "no room left. This usually means the volume still has gaps through Q = 0, for "
    "example a volume that is not symmetrized. Symmetrize here: switch on the "
    "symmetry average (stage 0) with the sample's Laue class, and the gaps fill from "
    "their symmetry equivalents. Or fill the volume before the transform, or turn off "
    "\"Taper to the measured coverage\" (3D-ΔPDF stage, Advanced): the window then "
    "tapers to the box faces, and the unmeasured voxels count as zero intensity "
    "instead of ΔI = 0."
)


class FFTOriginError(ValueError):
    """The grid does not hold Q = 0 on the voxel the transform takes as it."""


def check_fft_origin(h_axis: NDArray[np.floating], k_axis: NDArray[np.floating],
                     l_axis: NDArray[np.floating]) -> None:
    """Refuse a grid whose Q = 0 is not on the transform's origin voxel.

    The transform takes index ``n // 2`` of each axis as Q = 0 (the symmetric
    zero-pad keeps it there). An axis that is off by δ multiplies every
    feature of the 3D-ΔPDF at x by cos(2π·δ·x): an even grid with a bin edge
    at 0 puts ``n // 2`` at +step/2, so with a 0.1 r.l.u. step a feature three
    cells out keeps cos(0.3π) = 0.59 of its value. Nothing is phase-corrected
    or shifted here; the grid has to be re-binned, or cropped when it has a bin
    at 0 but runs further on one side.
    Raises :class:`FFTOriginError` naming each axis that is off and by how much.
    """
    off = []
    for name, axis in (("H", h_axis), ("K", k_axis), ("L", l_axis)):
        ax = np.asarray(axis, dtype=np.float64)
        if ax.size < 2:
            continue
        step = abs(float(ax[1] - ax[0]))
        mid = ax.size // 2
        tol = FFT_ORIGIN_TOL * step
        if abs(ax[mid]) <= tol:
            continue
        zero = int(np.argmin(np.abs(ax)))
        if abs(ax[zero]) <= tol:
            off.append(f"{name} has its bin at 0 on index {zero}, not on its centre "
                       f"index {mid} ({zero} bins below 0, {ax.size - 1 - zero} above)")
        else:
            off.append(f"{name} has no bin centred at 0: its centre index {mid} of "
                       f"{ax.size} sits at {ax[mid]:+.4g} r.l.u., {ax[mid] / step:+.3g} "
                       f"of its {step:.4g} step")
    if off:
        raise FFTOriginError(
            "The 3D-ΔPDF takes the centre voxel of each axis (index n // 2) as "
            "Q = 0, but on this grid " + "; ".join(off) + ". Off that voxel the "
            "transform would scale every feature at x by cos(2π·δ·x), δ being the "
            "offset, so nothing was transformed. Re-bin the volume with a bin "
            "centred at Q = 0 on each axis (bin edges at ±(m + ½)·step, an odd "
            "number of bins); an axis with its bin at 0 that runs further on one "
            "side can instead be cropped symmetric about 0 (crop_hkl).")


def _prepare_forward(
    vol: HKLVolume,
    *,
    apodization: Window = "gaussian",
    gaussian_sigma: float = 0.4,
    zero_pad: bool = True,
    subtract_mean: bool = True,
    real_space_angstrom: bool = True,
    crop_hkl: tuple[float, float, float] | None = None,
    q_band: tuple[float, float] | None = None,
    subtract_smooth_bg: float | tuple[float, float, float] | None = None,
    window_shape: WindowShape = "auto",
    support: NDArray[np.bool_] | None = None,
    support_tol: float = 1e-3,
    fast_len: Callable[[int], int] = next_fast_len,
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> _ForwardPlan:
    """All pure-Python preparation up to (but excluding) the FFT core.

    ``fast_len`` is injectable so a backend with different fast radices can
    choose its own padded lengths (the WebGPU core pads to strict 5-smooth);
    the choice is recorded in the plan/DeltaPDF ``pad_width``, keeping the
    inverse self-consistent whichever backend produced the result.
    """
    data = vol.masked_data()  # NaN at masked voxels
    if support is not None:
        support = np.asarray(support, dtype=bool)
        if support.shape != data.shape:
            raise ValueError(f"support has shape {support.shape}, the volume "
                             f"{data.shape}")

    # Crop Q-space symmetrically to ±(h_max, k_max, l_max) in r.l.u.
    h_axis = vol.h_axis.copy()
    k_axis = vol.k_axis.copy()
    l_axis = vol.l_axis.copy()
    if crop_hkl is not None:
        h_max, k_max, l_max = crop_hkl
        ih = np.where(np.abs(h_axis) <= h_max)[0]
        ik = np.where(np.abs(k_axis) <= k_max)[0]
        il = np.where(np.abs(l_axis) <= l_max)[0]
        data    = data[ih[0]:ih[-1]+1, ik[0]:ik[-1]+1, il[0]:il[-1]+1]
        if support is not None:
            support = support[ih[0]:ih[-1]+1, ik[0]:ik[-1]+1, il[0]:il[-1]+1]
        h_axis  = h_axis[ih[0]:ih[-1]+1]
        k_axis  = k_axis[ik[0]:ik[-1]+1]
        l_axis  = l_axis[il[0]:il[-1]+1]
    check_fft_origin(h_axis, k_axis, l_axis)

    # Replace NaN with zero (filled volume should have no NaN).  With a
    # support, a voxel carries data only where it is supported and finite;
    # an all-True support is no support (the transform stays bit-identical).
    supp: NDArray[np.bool_] | None = None
    if support is not None:
        supp = support & np.isfinite(data)
        if supp.all():
            supp = None
    held = np.isfinite(data) if supp is None else supp
    data = np.where(held, data, 0.0)
    # The voxels that hold data, kept for the smooth background's blur only.
    held_for_bg: NDArray[np.bool_] | None = held if subtract_smooth_bg else None
    del held

    # Subtract a smooth (Gaussian-blurred) background BEFORE windowing so that
    # only the oscillatory diffuse modulation transforms.  Without this, the
    # broad ~separable diffuse envelope that survives ring removal / punch /
    # backfill FTs into a bright cross on the y_K=0 / z_L=0 axes (the scalar
    # subtract_mean below only removes the DC term, not the envelope shape).
    # sigma is in r.l.u.  See docs/algorithms/delta_pdf.md.
    #
    # A scalar sigma blurs all three axes equally.  A per-axis (sigma_h, sigma_k,
    # sigma_l) lets you set sigma_h=0 to estimate the background INDEPENDENTLY on
    # each H plane (slice-wise) — identical to running the 2D per-plane bg, then
    # one 3D FFT.  This is the right model for H-layered/modulated data, where an
    # isotropic H-blur (e.g. 1.5 r.l.u. ≈ 45 px on a 0.033-step H axis) would
    # smear the H=0/±1/3/±2/3 layers into each other's background.
    smooth_bg: NDArray[np.floating] | None = None
    if subtract_smooth_bg:
        if isinstance(subtract_smooth_bg, tuple):
            sig_h, sig_k, sig_l = (float(s) for s in subtract_smooth_bg)
        else:
            sig_h = sig_k = sig_l = float(subtract_smooth_bg)
        dh0 = (h_axis[-1] - h_axis[0]) / max(len(h_axis) - 1, 1)
        dk0 = (k_axis[-1] - k_axis[0]) / max(len(k_axis) - 1, 1)
        dl0 = (l_axis[-1] - l_axis[0]) / max(len(l_axis) - 1, 1)
        # Blur width in voxels: σ_px = σ (r.l.u.) / step (r.l.u. per voxel), per axis.
        sigma_px = (sig_h / dh0, sig_k / dk0, sig_l / dl0)
        # G*(I·S): the voxels without data are 0 in ``data``.
        smooth_bg = gaussian_filter(data, sigma=sigma_px, mode="nearest")
        assert held_for_bg is not None
        if not held_for_bg.all():
            # Some voxels hold no data (off the support, or non-finite without
            # one).  Averaged in as zeros they would pull the background down
            # near the coverage's edge, and I − bg would carry a positive shelf
            # there into the transform.  The background is instead the
            # normalised blur over the voxels S that hold data,
            # bg = G*(I·S) / G*S on S (the same σ, axes and edges for both
            # blurs), and 0 off S, where I is 0 too.  With a support those voxels
            # are zeroed after the mean, as before; without one they go in as −c,
            # c the mean, as without the option (c itself changes with it).
            # Near the edge the normalised blur is one-sided: a background that
            # slopes or curves there keeps a bias, not bounded by the old shelf.
            # G*S at a voxel of S is at least the
            # kernel's own centre weight, so it is never 0 there; ``ok`` guards
            # it anyway.  A volume where every voxel holds data skips this and
            # keeps the plain blur, bit for bit.
            weight = held_for_bg.astype(smooth_bg.dtype)
            gaussian_filter(weight, sigma=sigma_px, mode="nearest", output=weight)
            ok = held_for_bg & (weight > 0)
            np.divide(smooth_bg, weight, out=smooth_bg, where=ok)
            del weight
            np.logical_not(ok, out=ok)
            smooth_bg[ok] = 0.0
            del ok
        data = data - smooth_bg
    del held_for_bg

    # ``kept``: the voxels whose ΔI is transformed, the support cut to the
    # |Q| band (None when that is every voxel).  The band is a hard cut of the
    # data, not of the coverage: the window below is still fitted to ``supp``
    # alone, so a band neither reshapes nor shrinks it.
    q_mag = None
    kept = supp
    if q_band is not None:
        qmin, qmax = q_band
        if qmax <= qmin:
            raise ValueError("q_band must satisfy q_max > q_min")
        q_mag = q_magnitude_from_axes(h_axis, k_axis, l_axis, vol.ub_matrix)
        in_band = (q_mag >= qmin) & (q_mag <= qmax)
        if not np.any(in_band):
            raise ValueError(f"q_band {q_band} selects no voxels")
        data = np.where(in_band, data, 0.0)
        if not in_band.all():  # a band that cuts nothing is no band
            kept = in_band if supp is None else np.logical_and(supp, in_band, out=in_band)

    # Shape of the (cropped, bg-subtracted) volume that actually enters the
    # transform — recorded so invert_delta_pdf can un-pad back to it.
    cropped_shape = data.shape

    # Remove the DC term, then apodize.  The constant removed is the
    # window-weighted mean c = Σ w·I / Σ w, so the windowed input w·(I − c)
    # sums to exactly zero (no r = 0 spike) and still tapers with the window
    # at the box faces.  The removed term c·w transforms into the window's
    # own resolution peak at r = 0, which is all a constant in I(Q) may
    # change.  The earlier order (window, then subtract the plain mean)
    # left a step of that mean at the box faces against the zero padding;
    # its transform, a 3-D sinc sampled off its zeros, drew a dashed line of
    # alternating sign along every grid axis (a sizeable fraction of the
    # strongest correlation on measured data).  See docs/algorithms/delta_pdf.md.
    #
    # Outside the support the input is ΔI = 0: the mean is weighted over the
    # support only, and those voxels are zeroed after it is subtracted.  Read
    # as I = 0 instead, a missing region pulls c down and leaves a step of −c
    # at its edge (the larger the unmeasured share of the box, the further c
    # falls below the mean over the data).  The space a |Q| band cuts away is
    # no different: the mean is weighted over ``kept``, the support inside
    # the band, and everything outside it is zeroed after the subtraction.
    window_axes, ellipsoid = _apodization_window(
        window_shape, apodization, gaussian_sigma,
        (h_axis, k_axis, l_axis), vol.ub_matrix, support=supp, tol=support_tol,
        symmetry_ops=symmetry_ops)
    open_weight = (_window_weight_on(window_axes, ellipsoid, _open_space(supp))
                   if supp is not None else None)
    subtracted_mean = 0.0
    if subtract_mean:
        subtracted_mean = (
            ellipsoid.weighted_mean(data, kept) if ellipsoid is not None
            else _window_weighted_mean(data, window_axes, kept))  # type: ignore[arg-type]
        data -= data.dtype.type(subtracted_mean)
        if kept is not None:
            for i in range(data.shape[0]):
                data[i][~kept[i]] = 0.0
    if ellipsoid is not None:
        ellipsoid.apply(data)  # plane by plane; no 3-D window either
    else:
        # Apply the separable window as three broadcast in-place multiplies —
        # never materialising the full 3-D window array (a volume-sized
        # float64).
        assert window_axes is not None
        data *= window_axes[0][:, None, None]
        data *= window_axes[1][None, :, None]
        data *= window_axes[2][None, None, :]

    # Zero-pad to the next fast FFT length (11-smooth; scipy.fft.next_fast_len
    # — pocketfft has fast radices up to 11).  pocketfft transforms these just
    # as fast as powers of two, but the pad is far smaller (e.g. 360→375
    # instead of 360→512 — ~2.6× less memory for the padded and complex
    # arrays), which is what keeps full-resolution volumes inside the
    # browser's WASM heap.  Pad SYMMETRICALLY so the Q=0 origin (at index s//2
    # of each axis) stays at the centre of the padded array — one-sided
    # padding would shift the origin and reintroduce the phase ramp that the
    # FFT core's ifftshift removes.  The padded length is an implementation
    # detail recorded per-result in ``pad_width``: invert_delta_pdf reads the
    # stored values, so a backend with a different fast-length rule (the
    # WebGPU path pads to 5-smooth) stays self-consistent on inversion.
    if zero_pad:
        padded_shape = tuple(fast_len(s) for s in data.shape)
    else:
        padded_shape = data.shape
    pad_width = []
    for s, ps in zip(data.shape, padded_shape):
        lo = ps // 2 - s // 2          # land the origin on the new centre ps//2
        pad_width.append((lo, ps - s - lo))

    # Everything below is backend-replaceable: prepare-plan → FFT core →
    # finish (the browser's WebGPU path swaps only the core).
    if q_mag is None:
        # max|Q| over the (cropped) grid.  |Q| = ‖UB·hkl‖ is convex, so its
        # maximum over the axis-aligned hkl box is attained at a corner — and the
        # grid endpoints ARE those corners.  Evaluating 8 corners is exact and
        # avoids materialising a full (nh,nk,nl,3) meshgrid just for one scalar.
        q_max = _q_max_from_axes(h_axis, k_axis, l_axis, vol.ub_matrix)
    else:
        if q_band is not None:
            qmin, qmax_in = q_band
            retained = q_mag[(q_mag >= qmin) & (q_mag <= qmax_in)]
            q_max = float(np.max(retained))
        else:
            q_max = float(np.max(q_mag))
    del q_mag

    plan = _ForwardPlan(
        data=data,
        pad_width=pad_width,
        padded_shape=padded_shape,
        cropped_shape=cropped_shape,
        window_axes=window_axes,
        window_ellipsoid=ellipsoid,
        subtracted_mean=subtracted_mean,
        smooth_bg=smooth_bg,
        h_axis=h_axis,
        k_axis=k_axis,
        l_axis=l_axis,
        q_max=q_max,
        apodization=apodization,
        real_space_angstrom=real_space_angstrom,
        ub_matrix=vol.ub_matrix,
        support=kept,
        window_open_weight=open_weight,
        window_note=(unequal_axes_window_note((h_axis, k_axis, l_axis), vol.ub_matrix,
                                              symmetry_ops)
                     if window_shape == "auto" and apodization != "none" and ellipsoid is None
                     else None),
        window_symmetry=("; ".join(format_op(m) for m in symmetry_ops)
                         if symmetry_ops is not None and move_axes(symmetry_ops)
                         and no_cell(vol.ub_matrix) else None),
    )
    del data  # the plan owns the compact volume now
    return plan





def invert_delta_pdf(
    dpdf: DeltaPDF,
    *,
    deapodize: bool = True,
    add_back_smooth_bg: bool = True,
    window_floor: float = 1e-3,
    consume: bool = False,
) -> HKLVolume:
    """Inverse-transform a 3D-ΔPDF back to its reciprocal-space diffuse volume.

    This is the exact mathematical inverse of :func:`compute_delta_pdf`: undo the
    centred FFT, strip the symmetric zero-padding, then (optionally) divide out
    the apodization window and restore the subtracted mean / smooth background —
    recovering the cleaned diffuse intensity ``I(Q)`` that produced the ΔPDF.

    Round-tripping ``compute_delta_pdf → invert_delta_pdf`` is the consistency
    check: the reconstruction should reproduce the transformed volume to
    numerical precision (the input is centrosymmetric — ``mmm`` Laue — so the
    real-part projection in the forward transform loses nothing).  Where it
    *doesn't* match, the discrepancy localises what the transform settings
    discard: high-|Q| detail removed by ``crop_hkl`` and, for ``hann``, the
    edge planes where the window vanishes.

    Parameters
    ----------
    deapodize:
        Divide out the apodization window to recover the un-tapered intensity.
        Stable for ``gaussian`` (never zero); for ``hann`` the division is
        clamped by *window_floor* and the edge planes are unreliable.  ``False``
        returns the windowed reconstruction — what a naive inverse FFT yields.
    add_back_smooth_bg:
        Re-add the smooth background removed by ``subtract_smooth_bg`` (only if
        it was used).  ``False`` keeps only the oscillatory modulation.
    window_floor:
        Smallest window value (relative to its peak) the deapodization divides
        by; also defines the reliable-region ``mask``.
    consume:
        Release ``dpdf.data`` (replaced by an empty array) as soon as it has
        been copied for the transform.  Opt-in for memory-critical callers
        (the in-browser pipeline's consistency check) that never slice the
        ΔPDF afterwards: the padded volume is 1 volume-equivalent that would
        otherwise sit under the inverse FFT's complex transient.

    Returns
    -------
    HKLVolume
        Reciprocal-space reconstruction on the (possibly cropped) HKL grid of
        the transform input.  ``mask`` marks where the window exceeds
        *window_floor*, inside the support and the |Q| band the transform
        kept (the reliably recoverable region).
    """
    if (dpdf.pad_width is None or dpdf.cropped_shape is None
            or (dpdf.window_axes is None and dpdf.window_ellipsoid is None)
            or dpdf.h_axis_c is None
            or dpdf.k_axis_c is None or dpdf.l_axis_c is None):
        raise ValueError(
            "DeltaPDF is missing the inverse metadata (pad_width / cropped_shape "
            "/ window / cropped axes); recompute it with compute_delta_pdf "
            "from this build before inverting.")

    prep_pad = _fft_core_inverse(dpdf, consume=consume)

    # Strip the symmetric zero-padding → the windowed input win·(I − bg − c).
    sl = tuple(slice(lo, lo + n)
               for (lo, _hi), n in zip(dpdf.pad_width, dpdf.cropped_shape))
    prep = np.array(prep_pad[sl])
    del prep_pad  # the padded inverse is no longer needed
    return _finish_inverse(dpdf, prep, deapodize=deapodize,
                           add_back_smooth_bg=add_back_smooth_bg,
                           window_floor=window_floor)


def _fft_core_inverse(dpdf: DeltaPDF, *, consume: bool) -> NDArray[np.floating]:
    """The scipy inverse-FFT backend: centred inverse transform, real part.

    Exact inverse of fftshift(fftn(ifftshift(·))).  The stored ΔPDF is real
    (FT of centrosymmetric I(Q)); ifftn of it is real up to round-off.
    Stepwise with prompt frees, real part before fftshift (they commute) —
    same memory discipline as the forward transform.  Backend-replaceable
    (the browser's WebGPU path swaps this core, returning the same padded
    real volume).
    """
    work = ifftshift(dpdf.data)
    if consume:
        dpdf.data = np.empty((0, 0, 0), dtype=work.dtype)
    # Inverse DFT, per axis: I[m] = (1/N)·Σ_n F[n]·exp(+2πi·m·n / N) (the 1/N sits here).
    ft = ifftn(work, workers=_FFT_WORKERS)
    del work
    prep_pad = np.ascontiguousarray(ft.real)
    del ft
    return fftshift(prep_pad)


def _finish_inverse(
    dpdf: DeltaPDF,
    prep: NDArray[np.floating],
    *,
    deapodize: bool,
    add_back_smooth_bg: bool,
    window_floor: float,
) -> HKLVolume:
    """Deapodize + rebuild the reciprocal-space HKLVolume (backend-agnostic).

    ``prep`` is the un-padded windowed input ``win·(I − bg − c)``, with ``c``
    the window-weighted mean :func:`compute_delta_pdf` removed — the common
    meeting point of the scipy and WebGPU cores.  ``c`` goes back after the
    window is divided out (or as ``c·win`` when it is not).  Outside
    ``dpdf.support`` (off the support given, or outside the |Q| band) the
    input was ``ΔI = 0``, not data: ``c`` does not go back there, and those
    voxels are left out of the reliable ``mask``.
    """
    # invert_delta_pdf validated these; repeat for direct callers + narrowing.
    assert (dpdf.h_axis_c is not None
            and dpdf.k_axis_c is not None and dpdf.l_axis_c is not None)

    # The window one H plane at a time, never the full 3-D array.  Separable:
    # each element is (wh[i]*wk[j])*wl[k], and the maximum of a non-negative
    # separable product is exactly (wh.max()*wk.max())*wl.max().  Ellipsoid:
    # the profile peaks at 1 (ρ = 0).
    planes: Iterator[NDArray[np.float64]]
    if dpdf.window_ellipsoid is not None:
        planes = dpdf.window_ellipsoid.planes()
        peak = 1.0
    else:
        assert dpdf.window_axes is not None
        wh, wk, wl = dpdf.window_axes
        planes = ((wh[i] * wk)[:, None] * wl[None, :] for i in range(len(wh)))
        peak = float((wh.max() * wk.max()) * wl.max())
    mean = prep.dtype.type(dpdf.subtracted_mean)
    if deapodize:
        # Deapodize one H-plane at a time instead of materialising the full
        # 3-D window (+ a fresh zero-filled output): peak drops by ~2 volumes.
        # The where-divide + zero-fill reproduces
        # ``np.divide(..., out=np.zeros_like(prep), where=reliable)``.
        # I = prep / w + c where w ≥ window_floor·max(w) (and inside the support); set to 0
        # elsewhere (a smooth background, if any, is added to every voxel afterwards).
        thr = window_floor * peak
        reliable = np.empty(prep.shape, dtype=bool)
        for i, win_i in enumerate(planes):
            rel_i = win_i >= thr
            if dpdf.support is not None:
                rel_i &= dpdf.support[i]  # no data there: ΔI = 0 went in
            np.divide(prep[i], win_i, out=prep[i], where=rel_i)
            prep[i] += mean
            prep[i][~rel_i] = 0.0
            reliable[i] = rel_i
        recon = prep
    else:
        if mean:
            for i, win_i in enumerate(planes):
                # prep + c·w = w·(I − bg) where data were transformed.  Off the support and
                # outside the band 0 went in, not −c·w: nothing is added there, prep stays 0.
                back = mean * win_i.astype(prep.dtype)
                if dpdf.support is not None:
                    back[~dpdf.support[i]] = 0.0
                prep[i] += back
        recon = prep
        reliable = (np.ones(recon.shape, dtype=bool) if dpdf.support is None
                    else dpdf.support.copy())

    if add_back_smooth_bg and dpdf.smooth_bg is not None:
        recon = recon + dpdf.smooth_bg

    ub = (np.asarray(dpdf.ub_matrix, dtype=np.float64)
          if dpdf.ub_matrix is not None else np.eye(3, dtype=np.float64))
    # Zero-stride broadcast view instead of a materialised zeros volume: the
    # reconstruction has no error estimate and nothing writes to it.
    zero_sigma = np.broadcast_to(recon.dtype.type(0.0), recon.shape)
    return HKLVolume(
        data=recon,
        sigma=zero_sigma,
        mask=reliable,
        h_axis=dpdf.h_axis_c.copy(),
        k_axis=dpdf.k_axis_c.copy(),
        l_axis=dpdf.l_axis_c.copy(),
        ub_matrix=ub.copy(),
    )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _window_axes(
    shape: tuple[int, ...], kind: Window, sigma: float
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """The three separable 1-D apodization factors (kept for exact inversion).

    Every window but ``"none"`` reaches zero at the box edge: the data stop
    there, and a window that does not vanish where the data are cut leaves a
    step whose transform is a streak along the axis normal to that face.  The
    Gaussian is therefore shifted down by its edge value and rescaled to peak
    at 1, ``(g − g_edge) / (1 − g_edge)``; for σ = 0.4 that moves it by at
    most 4.4 % and narrows its FWHM by 3 %.  A single-plane axis keeps 1.
    """
    return (_taper_1d(shape[0], kind, sigma), _taper_1d(shape[1], kind, sigma),
            _taper_1d(shape[2], kind, sigma))


def _taper_1d(n: int, kind: Window, sigma: float) -> NDArray[np.float64]:
    """The separable window along one axis of *n* points, from face to face."""
    if n == 1:
        return np.ones(1, dtype=np.float64)
    if kind == "hann":
        # Hann: w_i = ½·(1 − cos(2π·i / (n − 1))) = cos²(π·x / 2), x = −1 … 1 across the axis.
        return np.hanning(n).astype(np.float64)
    if kind == "gaussian":
        # g(x) = exp(−x² / (2σ²)), x = −1 … 1 across the axis (box faces at ±1, σ in the same
        # units); g_edge = g(±1) = exp(−1 / (2σ²));  w = max((g − g_edge) / (1 − g_edge), 0).
        x = np.linspace(-1, 1, n)
        g = np.exp(-0.5 * (x / sigma) ** 2)
        edge = np.exp(-0.5 / sigma**2)
        return np.clip((g - edge) / (1.0 - edge), 0.0, None).astype(np.float64)
    return np.ones(n, dtype=np.float64)


def _window_weighted_mean(
    data: NDArray[np.floating],
    window_axes: tuple[NDArray[np.float64], ...],
    support: NDArray[np.bool_] | None = None,
) -> float:
    """``Σ w·data / Σ w`` for the separable window, accumulated in float64.

    Over *support* when given (*data* must be zero outside it).  One plane at
    a time, so neither the 3-D window nor a float64 copy of a float32 volume
    is ever materialised.
    """
    wh, wk, wl = window_axes
    if support is None:
        # Σ_ijk w_ijk with w_ijk = wh_i·wk_j·wl_k factorises into the three 1-D sums.
        total = float((wh.sum() * wk.sum()) * wl.sum())
    else:
        # Σ_ijk wh_i·wk_j·wl_k·S_ijk = Σ_i wh_i·(wkᵀ·S_i·wl), S = 1 on the support, 0 off it.
        total = sum(float(wh[i]) * float(wk @ (support[i] @ wl))
                    for i in range(len(wh)) if wh[i] != 0.0)
    if total == 0.0:
        return 0.0
    acc = 0.0
    for i in range(data.shape[0]):
        if wh[i] != 0.0:
            # Σ_ijk wh_i·wk_j·wl_k·data_ijk, one H plane at a time: wh_i·(wkᵀ·data_i·wl).
            acc += float(wh[i]) * float(wk @ (data[i].astype(np.float64) @ wl))
    return acc / total


#: ρ² at or above this is on or outside the ellipsoid, where the window is 0.
#: The ellipsoid touches the box faces at ρ = 1, which the quadratic form may
#: land a few ulp below; the taper there is ~1e-20, so this changes nothing
#: but makes the face voxels exactly zero.
_RHO2_EDGE = 1.0 - 1e-12


def _radial_taper(
    rho2: NDArray[np.float64], kind: Window, sigma: float,
) -> NDArray[np.float64]:
    """The window profile at ρ² (overwrites *rho2*), zero for ``ρ ≥ 1``.

    The same profiles as :func:`_window_axes` along one axis: Hann
    ``cos²(πρ/2)`` (``np.hanning`` is ``cos²(πx/2)`` on ``x ∈ [−1, 1]``), the
    Gaussian shifted to zero at ``ρ = 1``, and 1 for ``"none"``.
    """
    outside = rho2 >= _RHO2_EDGE
    if kind == "hann":
        # w = cos²(π·ρ / 2), ρ = √(ρ² clipped to [0, 1]).
        w = np.sqrt(np.clip(rho2, 0.0, 1.0, out=rho2), out=rho2)
        w *= 0.5 * np.pi
        np.cos(w, out=w)
        w *= w
    elif kind == "gaussian":
        # w = (exp(−ρ² / (2σ²)) − e) / (1 − e), e = exp(−1 / (2σ²)) the Gaussian's value at ρ = 1.
        edge = np.exp(-0.5 / sigma**2)
        w = np.exp(rho2 * (-0.5 / sigma**2), out=rho2)
        w -= edge
        w /= 1.0 - edge
    else:
        w = np.ones_like(rho2)
    w[outside] = 0.0
    return w


#: Relative tolerance on the reciprocal metric when looking for the lattice's
#: point symmetry.  Refined UBs are not exactly symmetric: on a hexagonal cell
#: with a and b 1 % apart and the angles up to 0.4° from 90/90/120 (the
#: perturbed cell in tests/test_delta_pdf_window.py) the 24 operations of
#: 6/mmm are off by ≤ 2.2 %, the nearest other candidate by 67 %.
_LATTICE_TOL = 0.05


@functools.lru_cache(maxsize=1)
def _unimodular_candidates() -> NDArray[np.int64]:
    """Every 3×3 matrix with entries in {−1, 0, 1} and determinant ±1."""
    m = np.array(list(itertools.product((-1, 0, 1), repeat=9)),
                 dtype=np.int64).reshape(-1, 3, 3)
    det = np.rint(np.linalg.det(m.astype(np.float64))).astype(np.int64)
    return m[np.abs(det) == 1]


def _lattice_point_group(
    ub: NDArray[np.float64], tol: float = _LATTICE_TOL,
) -> NDArray[np.int64]:
    """The lattice's point symmetry as integer matrices acting on ``(h, k, l)``.

    ``R`` is kept when ``(h, k, l) → R·(h, k, l)`` maps every Q onto a Q of
    the same length — ``Rᵀ·G*·R = G*`` with ``G* = UBᵀ·UB`` — to within *tol*
    relative to ``√(G*_ii·G*_jj)``.  Candidates have entries in {−1, 0, 1},
    which covers conventional and reduced cells (the hexagonal 6-fold is
    ``(h, k, l) → (−k, h + k, l)``).  Returns an ``(n, 3, 3)`` array; just
    ±identity for a singular UB.
    """
    g = np.asarray(ub, dtype=np.float64).T @ np.asarray(ub, dtype=np.float64)
    diag = np.diag(g)
    if not np.all(diag > 0.0):
        return np.array([np.eye(3, dtype=np.int64), -np.eye(3, dtype=np.int64)])
    cand = _unimodular_candidates()
    r = cand.astype(np.float64)
    # moved_n = R_nᵀ·G*·R_n;  err_n = max_ij |moved_n − G*|_ij / √(G*_ii·G*_jj).
    # G* = UBᵀ·UB is the reciprocal metric (Å⁻²): |Q|² = hklᵀ·G*·hkl.
    moved = np.einsum("nji,jk,nkl->nil", r, g, r)
    err = (np.abs(moved - g) / np.sqrt(np.outer(diag, diag))).max(axis=(1, 2))
    return cand[err <= tol]


def _invariant_ellipsoid(
    ops: NDArray[np.int64], half: NDArray[np.float64],
) -> NDArray[np.float64]:
    """The largest ellipsoid ``xᵀ·M·x ≤ 1`` inside the box ``|x_i| ≤ half[i]``
    that every operation ``x → R·x`` of the group *ops* maps onto itself.

    Its shape matrix ``A = M⁻¹`` fits the box iff ``A_ii ≤ half_i²`` and is
    invariant iff ``R·A·Rᵀ = A``.  The largest such ellipsoid (maximum
    ``det A``) is unique, and its optimality condition makes ``M`` a
    positive combination of the face terms averaged over the group:
    ``M = Σ_i λ_i·F_i`` with ``F_i = ⟨r_i r_iᵀ⟩_R / half_i²`` (``r_i`` the
    i-th row of R), i.e. ``ρ² = Σ_i λ_i·⟨(R·x)_i²⟩_R / half_i²``.  The weights
    are D-optimal-design weights, found by the monotone multiplicative
    update ``λ_i ← λ_i·tr(F_i·M⁻¹)``.  A last rescale makes the ellipsoid
    touch the nearest face exactly, so it fits the box whatever the
    iteration's residual.  Without symmetry beyond sign flips this is the
    index-space sphere ``Σ (x_i/half_i)²``; for a hexagonal box (half-widths
    X, X, X_L) it is ``(4/3)(h² + hk + k²)/X² + l²/X_L²``.
    """
    dim = len(half)
    if dim == 0:
        return np.zeros((0, 0))
    r = ops.astype(np.float64)
    # F_i = ⟨r_i·r_iᵀ⟩_R / half_i², r_i the i-th row of R (mean over the group).
    faces = np.einsum("nij,nik->ijk", r, r) / len(r)
    faces /= (np.asarray(half, dtype=np.float64) ** 2)[:, None, None]
    lam = np.ones(dim)
    for _ in range(1000):
        # A = M⁻¹ with M = Σ_i λ_i·F_i;  λ_i ← λ_i·tr(F_i·A)  (Σ_jk F_i[j,k]·A[j,k], A symmetric).
        shape = np.linalg.inv(np.tensordot(lam, faces, axes=1))
        new = lam * np.einsum("ijk,jk->i", faces, shape)
        done = float(np.abs(new - lam).max()) < 1e-13
        lam = new
        if done:
            break
    form = np.tensordot(lam, faces, axes=1)
    # Rescale M by s = max_i (M⁻¹)_ii / half_i²: the extent along axis i is √((M⁻¹)_ii), so
    # after M → s·M the largest extent / half-width ratio is exactly 1 (touches that face).
    form *= float(np.max(np.diag(np.linalg.inv(form)) / np.asarray(half) ** 2))
    return 0.5 * (form + form.T)


def _apodization_window(
    window_shape: WindowShape,
    kind: Window,
    sigma: float,
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    ub: NDArray[np.float64],
    support: NDArray[np.bool_] | None = None,
    tol: float = 1e-3,
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> tuple[tuple[NDArray[np.float64], ...] | None, EllipsoidWindow | None]:
    """The window for this box: ``(window_axes, None)`` or ``(None, ellipsoid)``.

    Single-plane axes take no part: the symmetry is restricted to the
    operations that leave them alone, and ρ ignores them.  The ellipsoid is
    centred on ``Q = 0``, with half-widths ``min(−axis[0], axis[-1])``.

    ``"auto"`` takes the ellipsoid when a lattice operation mixes two axes:
    no product of 1-D tapers has that symmetry.  Where the operations only
    map axes onto each other (signed permutations), it keeps the separable
    window, and where they map an axis onto another that the box reaches
    less far (a tetragonal or cubic box cropped unequally), the taper along
    every axis of such a set, the shortest included, is one function of h
    about ``Q = 0`` reaching zero at the set's shortest reach
    (:func:`_swap_reaches`, :func:`_cut_to_reach`), so the window has the
    lattice's symmetry, on an even axis too; the data beyond get no weight.  With a
    *support*, unsupported space that reaches the box faces
    (:func:`_open_space`) is where the coverage ends: ``"auto"`` also takes
    the ellipsoid when that separable window puts more than *tol* of its
    weight there, and the ellipsoid is shrunk to it (:func:`_fit_to_support`).
    An explicit ``"separable"`` or ``"ellipsoid"`` is that window, over the
    whole box, as before.
    """
    if window_shape not in ("auto", "separable", "ellipsoid"):
        raise ValueError(f"unknown window_shape {window_shape!r}")
    shape = tuple(len(ax) for ax in axes)
    if window_shape == "separable" or (window_shape == "auto" and kind == "none"):
        return _window_axes(shape, kind, sigma), None

    active, ops, half = _box_operations(axes, ub, symmetry_ops)

    open_: NDArray[np.bool_] | None = None
    if window_shape == "auto":
        # A product of 1-D tapers is invariant under signed permutations of
        # axes that reach equally far, never under an operation that mixes two
        # axes; and it cannot follow a coverage edge inside the box.
        use = bool(np.any(np.count_nonzero(ops, axis=2) != 1))
        separable: tuple[NDArray[np.float64], ...] = _window_axes(shape, kind, sigma)
        if not use and np.all(half > 0.0):
            separable = _symmetric_separable(axes, active, ops, half, kind, sigma)
        if not use and support is not None:
            open_ = _open_space(support)
            use = _separable_weight_on(separable, open_) > tol
        if not use or np.any(half <= 0.0):
            return separable, None
    elif np.any(half <= 0.0):
        raise ValueError("an ellipsoid window needs Q = 0 inside the box")

    form = np.zeros((3, 3))
    form[np.ix_(active, active)] = _invariant_ellipsoid(ops, half)
    ell = EllipsoidWindow(
        form=form, kind=kind, sigma=float(sigma),
        h_axis=np.asarray(axes[0], dtype=np.float64).copy(),
        k_axis=np.asarray(axes[1], dtype=np.float64).copy(),
        l_axis=np.asarray(axes[2], dtype=np.float64).copy())
    if support is not None:
        if open_ is None:
            open_ = _open_space(support)
        if open_.any():
            ell = _fit_to_support(ell, open_, tol)
    return None, ell


_AXIS_NAMES = ("H", "K", "L")

#: The symmetry every ΔPDF has, whatever the lattice: r ≡ −r.
_FRIEDEL = np.array([np.eye(3, dtype=np.int64), -np.eye(3, dtype=np.int64)])


def move_axes(ops: Sequence[NDArray[np.int64]]) -> bool:
    """Whether an operation of *ops* maps one of H, K and L onto another or
    mixes two.  Those of −1, 2/m and mmm (axes along H, K, L) only change
    signs: every window that is even along each axis has that symmetry."""
    return any(np.count_nonzero(m) != np.count_nonzero(np.diag(m)) for m in ops)


def _box_operations(
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    ub: NDArray[np.float64],
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> tuple[list[int], NDArray[np.int64], NDArray[np.float64]]:
    """The box's active axes (more than one plane), the lattice's operations
    restricted to them (those that leave the single-plane axes alone), and
    each active axis's half-width from ``Q = 0``, ``min(−axis[0], axis[-1])``.

    Without a cell the UB is the identity, which would read as a cubic
    lattice nobody gave: the operations are then ±1 and, when the data
    declare some that move the axes (*symmetry_ops*, :func:`move_axes`), the
    group they make."""
    if not no_cell(ub):
        return _on_axes(axes, _lattice_point_group(ub))
    if symmetry_ops is None or not move_axes(symmetry_ops):
        return _on_axes(axes, _FRIEDEL)
    return _on_axes(axes, np.array(point_group([*symmetry_ops, *_FRIEDEL])))


def _on_axes(
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    ops: NDArray[np.int64],
) -> tuple[list[int], NDArray[np.int64], NDArray[np.float64]]:
    """:func:`_box_operations` for the operations *ops*."""
    shape = tuple(len(ax) for ax in axes)
    active = [i for i, n in enumerate(shape) if n > 1]
    for j in (i for i in range(3) if i not in active):
        unit = np.zeros(3, dtype=np.int64)
        unit[j] = 1
        ops = ops[(np.abs(ops[:, j, :]) == unit).all(axis=1)
                  & (np.abs(ops[:, :, j]) == unit).all(axis=1)]
    ops = ops[:, active][:, :, active]
    half = np.array([min(-float(axes[i][0]), float(axes[i][-1])) for i in active])
    return active, ops, half


def _steps(axes: tuple[NDArray[np.float64], ...], active: Sequence[int]) -> NDArray[np.float64]:
    """Each active axis's step (r.l.u.)."""
    return np.array([abs(float(axes[i][1]) - float(axes[i][0])) for i in active])


def _swap_reaches(
    ops: NDArray[np.int64], half: NDArray[np.float64], steps: NDArray[np.float64],
) -> dict[int, float]:
    """The axes (positions among the active ones) the window must not reach
    as far as the box does, each with the reach it should have.

    *ops* are signed permutations of the axes (the lattice's point group on
    the active axes, read from the UB to :data:`_LATTICE_TOL`), *half* each
    axis's half-width from ``Q = 0`` and *steps* its step, both in r.l.u.
    The axes the operations map onto each other form sets (H and K for a
    tetragonal cell with c unique, all three for a cubic one); a product of
    1-D windows has the operations' symmetry only when the axes of a set
    reach equally far, so every axis of a set where one reaches less far
    gets the set's shortest reach, the shortest axis included; the axes of a
    set that reach equally far are not returned.
    Two reaches are equal when they differ by at most
    :data:`FFT_ORIGIN_TOL` of the set's smallest step (the tolerance the
    transform allows for ``Q = 0`` on its centre bin): far above rounding
    and far below a voxel, so a box whose axes are equal keeps its window.
    """
    n = len(half)
    parent = list(range(n))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for r in np.asarray(ops):
        for i in range(n):
            j = int(np.argmax(np.abs(r[i])))
            a, b = root(i), root(j)
            if a != b:
                parent[b] = a
    out: dict[int, float] = {}
    for top in {root(i) for i in range(n)}:
        members = [i for i in range(n) if root(i) == top]
        shortest = min(float(half[i]) for i in members)
        tol = FFT_ORIGIN_TOL * min(float(steps[i]) for i in members)
        if any(float(half[i]) - shortest > tol for i in members):
            # every axis of the set, the shortest too: its taper is then the same
            # function of h on each (_cut_to_reach), whatever their steps and lengths
            out.update({i: shortest for i in members})
    return out


def _symmetric_separable(
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    active: Sequence[int], ops: NDArray[np.int64], half: NDArray[np.float64],
    kind: Window, sigma: float,
) -> tuple[NDArray[np.float64], ...]:
    """The separable window cut where *ops*, signed permutations of the axes
    (:func:`_box_operations`), map an axis onto a shorter one
    (:func:`_swap_reaches`)."""
    window = _window_axes(tuple(len(ax) for ax in axes), kind, sigma)
    reach = _swap_reaches(ops, half, _steps(axes, active))
    return _cut_to_reach(window, axes, {active[i]: r for i, r in reach.items()}, kind, sigma)


def _cut_to_reach(
    window_axes: tuple[NDArray[np.float64], ...],
    axes: tuple[NDArray[np.float64], ...], reach: dict[int, float],
    kind: Window, sigma: float,
) -> tuple[NDArray[np.float64], ...]:
    """*window_axes* with the taper along each axis i of *reach* the 1-D
    taper's own profile evaluated at ``h / reach[i]`` about ``Q = 0``
    (:func:`_taper_at`), and zero beyond: the same function of h on every
    axis of a set, whatever its step or whether its length is even, so the
    window has the set's symmetry wherever the grids share an h."""
    out = list(window_axes)
    for i, r in reach.items():
        ax = np.asarray(axes[i], dtype=np.float64)
        out[i] = _taper_at(ax / r, kind, sigma)
    return tuple(out)


def _taper_at(x: NDArray[np.float64], kind: Window, sigma: float) -> NDArray[np.float64]:
    """:func:`_taper_1d`'s profile at the positions *x* (the box faces at ±1),
    and zero for ``|x| > 1``: Hann ``cos²(πx/2)``, the Gaussian shifted to zero
    at ``|x| = 1``, or 1."""
    inside = np.abs(x) <= 1.0
    if kind == "hann":
        # cos²(π·x/2) = ½·(1 + cos(π·x)), the Hann taper of x = −1 … 1 across the axis.
        w = 0.5 * (1.0 + np.cos(np.pi * x))
    elif kind == "gaussian":
        # (g − g_edge) / (1 − g_edge), g(x) = exp(−x² / (2σ²)), g_edge = g(±1).
        g = np.exp(-0.5 * (x / sigma) ** 2)
        edge = np.exp(-0.5 / sigma**2)
        w = np.clip((g - edge) / (1.0 - edge), 0.0, None)
    else:
        w = np.ones_like(x)
    return np.where(inside, w, 0.0).astype(np.float64)


def unequal_axes_window_note(
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    ub: NDArray[np.float64],
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> str | None:
    """Why ``"auto"``'s window does not reach as far as this box along some
    axis, in words, or None when it does: where the lattice, or without a cell
    the declared operations, map an axis onto another that the box reaches less
    far (:func:`_swap_reaches`).
    None too where an operation mixes two axes (the ellipsoid then, for that
    reason) or ``Q = 0`` is not inside the box.  The ΔPDF records it
    (``window_note``) and logs it; the ΔPDF's number (THY-121) reads it to
    tell which earlier ΔPDFs this rule changed."""
    active, ops, half = _box_operations(axes, ub, symmetry_ops)
    if np.any(np.count_nonzero(ops, axis=2) != 1) or np.any(half <= 0.0):
        return None
    reach = _swap_reaches(ops, half, _steps(axes, active))
    if not reach:
        return None
    names = [_AXIS_NAMES[i] for i in active]
    cut = ", ".join(f"{names[i]} at {r:.6g} r.l.u. (the box reaches {half[i]:.6g})"
                    for i, r in sorted(reach.items()) if float(half[i]) > r)
    who, makes = (("the declared symmetry operations map", "those operations make")
                  if no_cell(ub) else
                  (f"the lattice (read from the UB, to {100 * _LATTICE_TOL:g} % of its metric) "
                   "maps", "the lattice makes"))
    return (f"The window reaches zero at the shortest reach of the axes {who} onto each "
            f"other: along {cut}. A window that is a product of one per axis gives "
            f"directions {makes} equivalent the same weight only if those axes "
            "reach equally far, so the data beyond get no weight. window_shape "
            "\"separable\" keeps the separable window over the whole box.")


def window_same_as_cubic(
    axes: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    window_shape: str, kind: Window, sigma: float, *,
    ellipsoid: bool,
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> bool:
    """Whether a volume without a cell, *symmetry_ops* declared for it, keeps,
    on this box and to the last bit, the window it had when its UB, the
    identity, was taken as a cubic lattice (*ellipsoid*: that window was one).
    Both windows are made and compared.  The ΔPDF's number (THY-121) and the
    Q-R page's note read it."""
    if window_shape == "separable" or (window_shape == "auto" and kind == "none"):
        return True  # no symmetry is read
    active, cubic, half = _on_axes(axes, _lattice_point_group(np.eye(3)))
    if np.any(half <= 0.0):
        return True  # no reach was compared: separable over the whole box
    _, now, _ = _box_operations(axes, np.eye(3), symmetry_ops)
    if window_shape == "auto":
        if np.any(np.count_nonzero(now, axis=2) != 1):
            if not ellipsoid:
                return False
        elif not all(np.array_equal(a, b) for a, b in zip(
                _symmetric_separable(axes, active, cubic, half, kind, sigma),
                _symmetric_separable(axes, active, now, half, kind, sigma))):
            return False  # so the ellipsoid might not be asked for either
    return not ellipsoid or np.array_equal(_invariant_ellipsoid(cubic, half),
                                           _invariant_ellipsoid(now, half))


def _open_space(support: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Unsupported voxels connected to a box face (26-neighbour): where the
    coverage ends.  Unsupported holes enclosed by supported voxels are not.

    Single-plane axes are dropped first, so a 2-D section's holes are holes.
    Bool arrays only: ``binary_fill_holes`` needs a few 1-byte volumes.
    """
    flat = support.reshape([n for n in support.shape if n > 1])
    if flat.ndim == 0:
        return np.zeros(support.shape, dtype=bool)
    filled = ndimage.binary_fill_holes(
        flat, structure=np.ones((3,) * flat.ndim, dtype=bool))
    return np.logical_not(filled, out=filled).reshape(support.shape)


def _window_weight_on(
    window_axes: tuple[NDArray[np.float64], ...] | None,
    ellipsoid: EllipsoidWindow | None,
    region: NDArray[np.bool_],
) -> float:
    """Fraction of the window's weight (separable or ellipsoid) in *region*."""
    if not region.any():
        return 0.0
    if ellipsoid is None:
        assert window_axes is not None
        return _separable_weight_on(window_axes, region)
    total = on = 0.0
    for i, rho2 in enumerate(ellipsoid.rho2_planes()):
        w = _radial_taper(rho2, ellipsoid.kind, ellipsoid.sigma)
        total += float(w.sum())
        if region[i].any():
            on += float(w[region[i]].sum())
    return on / total if total else 0.0


def _separable_weight_on(
    window_axes: tuple[NDArray[np.float64], ...], region: NDArray[np.bool_],
) -> float:
    """Fraction of the separable window's weight that lies in *region*."""
    wh, wk, wl = window_axes
    total = float((wh.sum() * wk.sum()) * wl.sum())
    on = sum(float(wh[i]) * float(wk @ (region[i] @ wl))
             for i in range(len(wh)) if wh[i] != 0.0 and region[i].any())
    return on / total if total else 0.0


#: ρ-histogram bins and scale steps for :func:`_fit_to_support`.
_FIT_BINS = 4096
_FIT_SCALES = np.arange(1000, 0, -1) / 1000.0


def _fit_to_support(
    ell: EllipsoidWindow, open_: NDArray[np.bool_], tol: float,
) -> EllipsoidWindow:
    """Shrink *ell* until at most *tol* of its weight lies on *open_*.

    One pass over the planes histograms ``ρ`` over all voxels and over the
    open ones; the open fraction of the weight ``Σ_open f(ρ/s) / Σ f(ρ/s)``
    is then cheap for any scale ``s``, and the largest ``s`` (in steps of
    0.001) that meets *tol* is kept.  ``tol = 0`` uses the exact smallest
    ``ρ`` of an open voxel instead, so no open voxel keeps any weight.  The
    shrunk window is the same ellipsoid scaled, so it stays invariant.
    """
    h, k, l_ = ell.h_axis, ell.k_axis, ell.l_axis
    corners = np.array([(a, b, c) for a in (h[0], h[-1]) for b in (k[0], k[-1])
                        for c in (l_[0], l_[-1])])
    # ρ_max = max over the 8 box corners x of √(xᵀ·form·x): the largest ρ on the grid.
    rho_max = float(np.sqrt(np.einsum("ni,ij,nj->n", corners, ell.form, corners).max()))
    rho_max = max(rho_max, 1.0) * (1.0 + 1e-9)
    hist_all = np.zeros(_FIT_BINS)
    hist_open = np.zeros(_FIT_BINS)
    rho_open_min = np.inf
    for i, rho2 in enumerate(ell.rho2_planes()):
        rho = np.sqrt(np.maximum(rho2, 0.0, out=rho2), out=rho2)
        # Histogram bin of ρ: b = ⌊ρ·n_bins / ρ_max⌋ (bin width ρ_max / n_bins).
        b = np.minimum((rho * (_FIT_BINS / rho_max)).astype(np.intp), _FIT_BINS - 1)
        hist_all += bincount(b.ravel(), minlength=_FIT_BINS)
        if open_[i].any():
            hist_open += bincount(b[open_[i]], minlength=_FIT_BINS)
            rho_open_min = min(rho_open_min, float(rho[open_[i]].min()))
    if tol <= 0.0:
        scale = min(1.0, rho_open_min)
    else:
        # Bin centres ρ_b = (b + ½)·ρ_max / n_bins.  For scale s the shrunk window is f(ρ / s);
        # keep the largest s with Σ_b f(ρ_b / s)·n_open[b] ≤ tol·Σ_b f(ρ_b / s)·n_all[b].
        centres = (np.arange(_FIT_BINS) + 0.5) * (rho_max / _FIT_BINS)
        scale = 0.0
        for s in _FIT_SCALES:
            w = _radial_taper((centres / s) ** 2, ell.kind, ell.sigma)
            total = float(w @ hist_all)
            if total > 0.0 and float(w @ hist_open) <= tol * total:
                scale = float(s)
                break
    if scale <= 0.0:
        raise WindowSupportError(WINDOW_SUPPORT_MESSAGE)
    if scale >= 1.0:
        return ell
    # form → form / s² makes ρ → ρ / s: the same ellipsoid with every semi-axis times s.
    return dataclasses.replace(ell, form=ell.form / scale**2, scale=scale)


def _build_window(shape: tuple[int, ...], kind: Window, sigma: float) -> NDArray:
    """Build a 3D separable apodization window."""
    wh, wk, wl = _window_axes(shape, kind, sigma)
    return wh[:, None, None] * wk[None, :, None] * wl[None, None, :]


def _q_max_from_axes(
    h_axis: NDArray[np.float64],
    k_axis: NDArray[np.float64],
    l_axis: NDArray[np.float64],
    ub_matrix: NDArray[np.float64],
) -> float:
    """Exact max |Q| (Å⁻¹) over the hkl box spanned by the axes, from 8 corners.

    ``|Q| = ‖UB·hkl‖`` is convex in ``hkl``; its maximum over the axis-aligned
    box ``[h_axis bounds]×[k]×[l]`` is therefore at a vertex, and the axis
    endpoints supply those vertices.  Bit-identical to ``q_magnitude().max()``
    over the regular grid, without the full meshgrid + matmul.
    """
    corners = np.array(
        [(hh, kk, ll)
         for hh in (h_axis[0], h_axis[-1])
         for kk in (k_axis[0], k_axis[-1])
         for ll in (l_axis[0], l_axis[-1])],
        dtype=np.float64,
    )
    return float(np.linalg.norm(corners @ np.asarray(ub_matrix).T, axis=1).max())
