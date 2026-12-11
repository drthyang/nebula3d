# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Bragg peak removal (punch step) for 3D-ΔPDF preparation.

Bragg peaks sit at (near-)integer (h, k, l) positions and are orders of magnitude
stronger than the diffuse signal. They must be excised ("punched") before
Fourier transforming to the 3D-ΔPDF.

Strategy
--------
1. Enumerate the integer (h,k,l) nodes within the HKL grid extent.
2. **Data-driven detection** (``min_intensity`` set): keep only nodes that carry
   a real peak (local max above ``min_intensity`` and above the local background
   by ``min_prominence``).  This crystal has many systematic absences — punching
   every node would gouge diffuse signal at the ~3/4 of nodes that are extinct.
   Each surviving peak is re-centred on its local argmax (peaks drift off the
   exact integer by thermal contraction etc.).
3. Punch a 3D ellipsoidal hole at each detected peak.  Its size is set in Q
   (Å⁻¹), where the instrument resolution lives — per peak in the local
   spherical frame (radial, polar, azimuthal), or along a*, b*, c*.  With
   ``punch_footprint="profile"`` each peak is punched along those axes as far
   as its tail, predicted from the dataset's own stacked Bragg profile, is
   measurable; otherwise the ellipsoid optionally **scales with intensity**.
   Radii in fractional HKL were removed: they depend on the cell, not on the
   resolution, and are wrong along non-orthogonal axes.
4. The mask is built on **local windows** around each peak, never a full-volume
   array per peak, so it scales to thousands of peaks on a 50M-voxel volume.

Punch → backfill (``nebula3d.analysis.backfill_bragg``) → ΔPDF.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from nebula3d.analysis.misorientation import Misorientation, capsule_inside, diagnose
from nebula3d.analysis.tail_sweep import (
    SETTINGS as TAIL_SWEEP_SETTINGS,
)
from nebula3d.analysis.tail_sweep import (
    NodeHole,
    TailSweep,
    not_run,
    sweep_tails,
)
from nebula3d.core import HKLVolume, q_bin_indices, q_magnitude_from_axes
from nebula3d.modulation import Modulation, h_planes, protected_mask
from nebula3d.run_policy import current_policy
from nebula3d.symmetry import GridSymmetry
from nebula3d.utils.lean import cross3, median_1d
from nebula3d.utils.reciprocal_space import reciprocal_axes_orthogonal
from nebula3d.utils.sorting import stable_argsort_small


@dataclass(frozen=True)
class _PeakPunch:
    """Internal Bragg peak description used to build the punch mask.

    ``detect_peaks()`` keeps returning the historical ``(ih, ik, il, intensity)``
    tuples for callers/tests.  Internally we keep the richer fitted HKL centre
    and optional per-peak shape so integer-node detection can decide at the
    lattice node, recenter on the nearby maximum, and punch the fitted peak
    footprint rather than a one-size-fits-all voxel-centred ellipsoid.
    """

    ih: int
    ik: int
    il: int
    intensity: float
    center_hkl: tuple[float, float, float]
    # Per-peak 3×3 HKL shape matrix A (punch where δᵀAδ ≤ 1), set by the
    # covariance fit; ``None`` punches the punch-frame ellipsoid.
    shape_hkl: NDArray[np.float64] | None = None
    source_node_hkl: tuple[int, int, int] | None = None
    local_background: float = float("nan")
    # Integrated excess over the resolution aperture in standard errors (see
    # ``BraggRemover._peak_significance``); NaN when not computed.
    significance: float = float("nan")
    # ``shape_hkl`` is the final profile-matched footprint (margin included):
    # punched as is, without intensity scaling.
    profile_shape: bool = False
    # Which final footprint ``shape_hkl`` is: "profile" (the shared Bragg
    # profile) or "own" (the peak's own measured width); None otherwise.
    footprint_kind: str | None = None
    # Which pass found it: "integer" (the node test, or every node when no
    # test is set) or "search".  A search peak at a node the node test left to
    # the search keeps "search" and takes that node as ``source_node_hkl``
    # (``BraggRemover._claim_left_nodes``).
    found_by: str = "integer"
    # Whether ``center_hkl`` is the fitted centroid of the peak's core (the
    # integer pass's position fit), not a voxel's centre: the centres the
    # misorientation is fitted from (``BraggRemover._diagnose_rotation``).
    centre_fitted: bool = False
    # Round 1 made rotation-aware (``BraggRemover.rotation_aware``): the punch
    # is this peak's footprint swept along ±stretch_hkl (HKL), the shift a
    # turned UB predicts at its node (ω × q); None punches the footprint.
    stretch_hkl: tuple[float, float, float] | None = None

    def as_tuple(self) -> tuple[int, int, int, float]:
        return self.ih, self.ik, self.il, self.intensity


def _window_axes(
    h: NDArray[np.float64], k: NDArray[np.float64], l: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """A window's H, K and L coordinates as arrays of shapes (n, 1, 1),
    (1, m, 1) and (1, 1, p), which broadcast to the window's (n, m, p).

    ``np.meshgrid(h, k, l, indexing="ij")``'s values without its three
    window-sized copies.  Their uses in the punch are elementwise (+, −, ×, ÷,
    powers, comparisons, clip), so each voxel's result has the same operands in
    the same order: the same bits, and the arrays they end in have the window's
    shape.  One use is not elementwise: :meth:`BraggRemover._core_moments` sums
    products of the axes with its weights, a sum in the product's memory
    order; meshgrid's products were C-ordered whatever the weights' order, and
    a broadcast product takes the weights' order, so the weights are made
    C-ordered there.  Boolean selections (``win[mask]``) take C order anyway.
    Every value there is finite (axes, offsets, shape matrices, the excess over
    the background), so which loop numpy picks for broadcast operands cannot
    change a NaN's bits either.
    """
    return h[:, None, None], k[None, :, None], l[None, None, :]


def _ellipsoid_inside(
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


def _core_variance_fraction(frac: float) -> float:
    """Second moment of a 3-D Gaussian's core, as a fraction of its variance.

    The shape fit weights only the voxels whose excess is at least ``frac`` of
    the peak's.  For a Gaussian that core is the ellipsoid ``δᵀΣ⁻¹δ ≤ c`` with
    ``c = 2 ln(1/frac)``, and its excess-weighted second moment is ``κ·Σ`` with
    ``κ = P(χ²₅ ≤ c) / P(χ²₃ ≤ c)``.  κ is the same along every principal axis,
    so the cut shrinks the widths but not the tilt.  ``κ(0.35) = 0.368`` (widths
    ×0.607); dividing the core's covariance by κ recovers Σ.
    """
    if not 0.0 < frac < 1.0:
        return 1.0
    from scipy.special import gammainc

    # κ = P(5/2, c/2) / P(3/2, c/2) with c/2 = ln(1/frac); P(n/2, c/2) = P(χ²ₙ ≤ c) is the
    # regularised lower incomplete gamma function (scipy's gammainc)
    x = -float(np.log(frac))  # c / 2
    return float(gammainc(2.5, x) / gammainc(1.5, x))


def _clip_ellipsoid(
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


def _profile_reach(
    distances: NDArray[np.float64], profile: NDArray[np.float64], level: float,
) -> float:
    """Distance at which a non-increasing profile (1 at 0) falls below *level*.

    Interpolated in log of the profile between grid points; the last distance
    when it never falls that low, 0 when *level* is at least 1.
    """
    if not level < 1.0:
        return 0.0
    below = np.flatnonzero(profile < level)
    if below.size == 0:
        return float(distances[-1])
    j = int(below[0])
    if j == 0:
        return 0.0
    p0, p1 = float(profile[j - 1]), float(profile[j])
    d0, d1 = float(distances[j - 1]), float(distances[j])
    if p1 <= 0:  # fell to zero: interpolate linearly
        # linear between the two points when p₁ = 0: d = d₀ + (d₁ − d₀)·(p₀ − level) / p₀
        return d0 + (d1 - d0) * (p0 - level) / max(p0, 1e-300)
    # log-linear: t = (ln p₀ − ln level) / (ln p₀ − ln p₁), clipped to [0, 1]; d = d₀ + t·(d₁ − d₀)
    t = (np.log(p0) - np.log(level)) / max(np.log(p0) - np.log(p1), 1e-12)
    return d0 + (d1 - d0) * float(np.clip(t, 0.0, 1.0))


def _monotone_profile(
    distances: NDArray[np.float64], med: NDArray[np.float64],
) -> NDArray[np.float64]:
    """A stacked profile made usable: gaps interpolated, extended past the
    last sample by its own exponential decay (zero if it is not decaying),
    clipped to [0, 1] and non-increasing.  ``med[0]`` is the centre (1)."""
    p = np.asarray(med, dtype=np.float64).copy()
    valid = np.isfinite(p)
    out = np.zeros_like(p)
    out[0] = 1.0
    if int(valid.sum()) < 2:
        return out
    idx = np.flatnonzero(valid)
    last = int(idx[-1])
    p[:last + 1] = np.interp(distances[:last + 1], distances[valid], p[valid])
    if last < p.size - 1:
        tail = [i for i in idx if p[i] > 0][-5:]
        # exponential tail p(d) = p_last·exp(slope·(d − d_last)); slope = the straight-line fit
        # of ln p against d over the last (up to 5) positive samples, used only when negative
        slope = (float(np.polyfit(distances[tail], np.log(p[tail]), 1)[0])
                 if len(tail) >= 2 and p[last] > 0 else 0.0)
        p[last + 1:] = (p[last] * np.exp(slope * (distances[last + 1:] - distances[last]))
                        if slope < 0 else 0.0)
    p = np.clip(p, 0.0, 1.0)
    p[0] = 1.0
    return np.minimum.accumulate(p)


def _gaussian_core_width(distances: NDArray[np.float64], p: NDArray[np.float64]) -> float:
    """σ of the Gaussian fitted to a stacked profile's core (where it is ≥ 0.1).

    ``log p = −d²/2σ²`` by least squares through the origin; with fewer than
    two core points (a sub-voxel core) from the first crossing of 0.5.
    """
    core = (distances > 0) & (p >= 0.1)
    if int(core.sum()) >= 2:
        # least squares through the origin of y = ln p on x = d²: slope = Σxy / Σx² = −1/(2σ²),
        # so σ = √(−1 / (2·slope))
        x, y = distances[core] ** 2, np.log(p[core])
        slope = float((x @ y) / (x @ x))
        if slope < 0:
            return float(np.sqrt(-0.5 / slope))
    # fallback: σ = HWHM / √(2 ln 2), HWHM = where p first falls to 0.5 (at least one grid step)
    return max(_profile_reach(distances, p, 0.5), float(distances[1])) / np.sqrt(2 * np.log(2))


def _bragg_template(
    distances: NDArray[np.float64], raw: NDArray[np.float64],
) -> NDArray[np.float64]:
    """The punch template of the stacked (ρ̂, θ̂, φ̂) profiles of one |Q| bin.

    Per axis, the Gaussian fitted to that axis's core, or the measured profile
    where it reaches further: the core plus every tail the stacked peaks show,
    a halo common to all directions included.  On some data that adds only a
    mosaic tail (e.g. along c*) across Q.  On other data every axis also has a
    halo that is the peak's own: it falls off exponentially and keeps the same
    fraction of the peak at every |Q|, where thermal diffuse would grow as Q².
    Left outside the punch, such a halo is a bright rim the fill cannot
    follow.  Thermal diffuse peaked at the node is punched with it.
    Non-increasing, 1 at 0.
    """
    out = np.empty_like(raw)
    for k in range(3):
        sig = _gaussian_core_width(distances, raw[k])
        # Gaussian core: exp(−½·(d/σ)²), d = distance from the peak centre along this axis
        core = np.exp(-0.5 * (distances / sig) ** 2)
        t = np.clip(np.maximum(core, raw[k]), 0.0, 1.0)
        t[0] = 1.0
        out[k] = np.minimum.accumulate(t)
    return out


@dataclass(frozen=True)
class _BraggProfile:
    """A dataset's Bragg peak profile along each peak's (ρ̂, θ̂, φ̂) axes.

    ``raw[b, axis]`` is the stacked, normalised excess of the peaks in |Q|
    bin ``b`` against distance (Å⁻¹) along that axis; ``profiles[b, axis]``
    its punch template (see :func:`_bragg_template`): 1 at the centre,
    non-increasing.  Learned by :meth:`BraggRemover._learn_profile`.
    """

    q_centers: NDArray[np.float64]  # (n_bins,) median |Q| of each bin (Å⁻¹)
    distances: NDArray[np.float64]  # (n_dist,) ascending from 0 (Å⁻¹)
    profiles: NDArray[np.float64]  # (n_bins, 3, n_dist): the Bragg template
    n_peaks: tuple[int, ...]
    raw: NDArray[np.float64] | None = None  # the stacked profiles it came from
    # Of the peaks stacked (sum of n_peaks), those the search found at nodes
    # the node test left to it (``found_by="search"``); the rest the node test's.
    from_search: int = 0

    def radii(self, q_abs: float, level: float) -> NDArray[np.float64]:
        """Distances along ρ̂, θ̂, φ̂ at which the profile falls to *level*.

        Linear in |Q| between bins, constant beyond the outer bins.
        """
        reach = np.array([[_profile_reach(self.distances, p, level) for p in b]
                          for b in self.profiles])  # (n_bins, 3)
        if reach.shape[0] == 1:
            return reach[0]
        return np.array([np.interp(q_abs, self.q_centers, reach[:, a])
                         for a in range(3)])


# The Bragg width a search candidate is compared with (search_max_width_ratio):
# measured at up to this many of the strongest integer peaks, and used only
# when there are at least _WIDTH_REFERENCE_MIN of them.
_WIDTH_REFERENCE_PEAKS = 40
_WIDTH_REFERENCE_MIN = 5
# A search candidate within this share of the node spacing (per axis) of a
# punched Bragg node is that peak's wing, punched whatever its width.
_WING_REACH = 0.25
# Voxels either side of a peak through which the width test's baseline runs.
_FWHM_REACH = 5
# The fewest measured voxels a shell's median is taken from: the node test's
# background shell, 1–2× the resolution ellipsoid (BraggRemover.
# _background_shell), and the width test's two shells (_broader_than_bragg).
# It is also the node test's resolution guard: at a node whose background
# shell holds fewer, the test does not judge (BraggRemover._detect_integer;
# the grid that takes, BraggRemover.node_test_limit).
_SHELL_MIN_VOXELS = 8


@dataclass(frozen=True, eq=False)
class Detection:
    """What the punch's first step found (:meth:`BraggRemover.detect`).

    ``peaks`` are the peaks to punch, round 1's rotation-aware changes made;
    ``reference`` the intensity-scaling reference; ``footprint`` the learned
    Bragg profile (None without one). The reports, each a copy of the step's
    own: ``node_report`` the nodes the node test could not judge (empty with
    the floors test or no integer pass), ``search_report`` the search's floors
    in data units and its width test (empty with no search pass), ``turn``
    the diagnosis of a turned UB, and ``stretched`` / ``centred`` the node
    punches round 1 swept along it and those it moved to the turned node.
    """

    peaks: list[_PeakPunch]
    reference: float
    footprint: _BraggProfile | None
    node_report: dict[str, Any]
    search_report: dict[str, Any]
    turn: Misorientation | None
    stretched: int
    centred: int


@dataclass(frozen=True)
class ProfileInputs:
    """What a record of the punched peaks (``pipeline.bragg_profile_from_records``)
    takes from the remover that punched them, for one volume: the HKL
    bounding box of the base ellipsoid, the grid's steps (signed), the
    spherical punch's shape matrix and frame at a peak centre, and the legacy
    H planes the search leaves alone (a mask that broadcasts to the volume,
    made when called)."""

    base_radii: tuple[float, float, float]
    steps: tuple[float, float, float]
    spherical_shape_matrix: Callable[[tuple[float, float, float]], NDArray[np.float64] | None]
    spherical_frame: Callable[
        [tuple[float, float, float]],
        tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]] | None]
    search_excluded_h: Callable[[], NDArray[np.bool_]]

    @classmethod
    def of(cls, remover: BraggRemover, vol: HKLVolume) -> ProfileInputs:
        """The inputs *remover* gives a record of its peaks on *vol*."""
        return cls(
            base_radii=remover._fit_base_radii(vol),  # noqa: SLF001 - the remover's own module
            steps=remover._steps(vol),  # noqa: SLF001
            spherical_shape_matrix=functools.partial(
                remover._spherical_shape_matrix, vol),  # noqa: SLF001
            spherical_frame=functools.partial(remover._spherical_frame_at, vol),  # noqa: SLF001
            search_excluded_h=functools.partial(
                remover._search_excluded_h_mask, vol))  # noqa: SLF001


@dataclass(frozen=True, eq=False)
class PunchResult:
    """The punch (:meth:`BraggRemover.punch`): the keep-mask (True = valid,
    False = punched) and what it found. ``round1`` is the keep-mask before
    round 2, the tail sweep (the same array when the sweep added nothing);
    ``shared`` the voxels the symmetry sharing punched beyond round 1's own,
    among the measured ones (None without a symmetry); ``sweep`` round 2's
    record; ``profile_inputs`` what a record of the peaks takes from the
    remover."""

    keep: NDArray[np.bool_]
    round1: NDArray[np.bool_]
    found: Detection
    shared: int | None
    sweep: TailSweep
    profile_inputs: ProfileInputs


class PunchLog:
    """What :meth:`BraggRemover.punch` tells a caller as its steps end, for a
    run log: each method is called at that moment, between the steps. These
    say nothing; a caller's subclass says what it wants."""

    def detected(self, found: Detection) -> None:
        """The detection ended; no voxel is punched yet."""

    def round1(self, found: Detection, shared: int | None) -> None:
        """Round 1 ended (the peaks' centres, the direct beam, and with a
        symmetry its sharing, which punched *shared* more voxels); round 2,
        the tail sweep, has not begun."""

    def swept(self, sweep: TailSweep) -> None:
        """Round 2 ended, or did not run (``sweep.ran``)."""


@dataclass
class BraggRemover:
    """Detect and punch Bragg reflections in an HKLVolume.

    Parameters
    ----------
    mode:
        ``"integer"`` (default) punches at integer (h,k,l) nodes (symmetry-based).
        ``"auto"`` / ``"search"`` finds *any* sharp peak as a high-tail outlier above the
        robust per-|Q|-shell diffuse level — catches off-integer satellites
        (small-domain / superlattice reflections) the integer mode misses, at the
        cost of also removing any sharp *structural* diffuse (acceptable when only
        magnetic diffuse is wanted).  ``"both"`` takes the union.
    punch_frame:
        Frame the punch ellipsoid is sized in, both in Å⁻¹.  ``"spherical"``
        (default): ``punch_spherical_radii`` (rρ, rθ, rφ) along each peak's own
        radial (Q̂), polar and azimuthal (a*–b* ring tangent, about c*) axes.
        ``"q"``: ``punch_q_radius`` (a Q-sphere) or ``punch_q_radii`` along a*,
        b*, c*.  This ellipsoid is the punch for peaks without a shape fit, and
        the floor of the covariance fit, which grows it along the peak's own
        principal axes where the peak is wider.
    punch_spherical_radii:
        (rρ, rθ, rφ) half-radii in Å⁻¹ for the spherical frame.
    punch_q_radius, punch_q_radii:
        Isotropic, or per-a*/b*/c*, half-radii in Å⁻¹ for the ``"q"`` frame.
    integer_detect:
        How an integer node is judged to carry a Bragg peak.  ``"floors"``
        (default): the thresholds below — ``min_intensity`` and
        ``min_prominence`` (absolute, in the data's intensity units), the
        optional per-|Q|-shell ``integer_n_mad``, or the local
        ``integer_local_prominence_n_mad`` catch — then the
        ``min_significance`` gate.  ``"significance"``: significance alone; a
        node is a Bragg peak when the integrated excess at its window's
        brightest voxel (the gate's aperture) over that voxel's own background
        — the median of a shell between 1× and 2× the resolution ellipsoid, as
        in peak integration — clears ``min_significance`` standard errors,
        corrected for picking the brightest of the window's voxels (see
        :meth:`_window_threshold`).  The shell keeps a broad diffuse maximum at
        a node, which stands no higher than its own surroundings, from passing
        on good counting statistics.  Nothing in the test depends on the
        intensity units, so data of any scale (X-ray rates, neutron counts)
        are judged alike; requires ``min_significance``.  The shell's median
        needs 8 measured voxels (``_SHELL_MIN_VOXELS``); at a node whose shell
        holds fewer (on a grid too coarse for the resolution ellipsoid, see
        :meth:`node_test_limit`, or at the edge of the measured volume) the
        test does not judge: with ``mode="both"`` the node is left to the
        search pass, whose peak in the node's window is then the node's Bragg
        peak (see :meth:`_claim_left_nodes`); with ``mode="integer"`` it is
        judged against its window's median instead, provisionally (see
        :meth:`_detect_integer`).
    integer_max_shell_fraction:
        With ``integer_detect="significance"``, also reject a node whose excess
        is resolvably broader than a Bragg peak (see
        :meth:`_broader_than_bragg`): of the core's excess over a far shell
        (3×–4× the resolution ellipsoid), more than this fraction is still
        there in the 1×–2× shell, by over two standard errors.  Bragg peaks
        keep a few per cent; broad superlattice or short-range-order maxima
        at nodes keep a large share, and a punch that takes only their core
        leaves the skirt.  ``None`` (default) skips the test.
    min_intensity:
        Detection threshold.  ``None`` (default) punches **every** integer node
        (legacy behaviour).  When set, only nodes whose local peak intensity
        exceeds this value (and the local background by ``min_prominence``) are
        punched — the data-driven path that skips systematic absences.  Unused
        with ``integer_detect="significance"``.
    min_prominence:
        A detected peak must exceed its local-window median by at least this.
    integer_n_mad:
        Optional per-|Q|-shell threshold for integer-node detection.  When set,
        each integer node's local peak must also exceed the robust diffuse level
        in its |Q| shell (``median + integer_n_mad * MAD``).  This keeps the
        lattice-aware search sensitive to weak high-|Q| Bragg peaks without
        punching extinct nodes from a flat global floor alone.
    integer_q_step:
        |Q| shell width for ``integer_n_mad``.  ``None`` reuses
        ``search_q_step``.
    integer_optimize_position:
        If True, move accepted integer-node peaks to the excess-weighted
        centroid of their core (see ``integer_optimize_shape``) — a continuous
        HKL punch centre instead of the hottest voxel centre.
    integer_optimize_shape:
        If True, fit each integer-node peak's punch ellipsoid, tilt included,
        from the covariance of its core, in Q.  The core is the voxels connected
        to the peak above the ``integer_fit_threshold_frac`` cut, in a window
        sized in Å⁻¹; its covariance is corrected for the cut.  Principal radii
        are ``integer_fit_radius_n_sigma``·σ plus half a voxel along each Q
        axis.  The ellipsoid always contains the resolution ellipsoid of the
        active ``punch_frame`` and lies inside ``max_radius_scale``× it (or
        inside ``integer_fit_max_radius_hkl``).
    integer_fit_unconstrained:
        If True, covariance-fit radii are not clipped to the floor/ceiling.
        Useful for diagnosing the measured Bragg profile, but it can create
        very small or very large punch ellipsoids on noisy fits.
    integer_fit_threshold_frac:
        Fraction of peak excess above local background used to select voxels for
        the centroid/shape fit.
    integer_fit_noise_n_mad:
        The covariance fit measures a peak only when its core cut
        (``integer_fit_threshold_frac`` × the excess) clears this many robust
        noise sigmas of the fit window (peak ≳ 8.6× noise at the defaults).
        Weaker peaks get the resolution ellipsoid: their core would follow the
        surrounding signal, not the peak.
    integer_fit_radius_n_sigma:
        Convert fitted second-moment widths to punch half-radii by this factor.
        A small half-voxel padding is added before clipping.
    integer_fit_max_radius_hkl:
        Optional upper clamp for fitted integer-node radii.  ``None`` uses
        ``max_radius_scale`` × the resolution ellipsoid.
    integer_h_guard_hkl:
        Optional half-width around the source integer-H plane for integer-node
        punches.  When set, fitted/scaled integer punches are clipped to
        ``|H - H_integer| <= integer_h_guard_hkl`` so strong Bragg peaks on
        integer-H planes cannot bleed into fractional-H diffuse planes.
    supercell:
        ``(n_h, n_k, n_l)`` when the volume is indexed on that supercell of the
        Bragg lattice.  Integer-mode nodes are then the parent cell's only:
        h, k and l multiples of n_h, n_k and n_l.  The other integer nodes hold
        superstructure or nothing (e.g. short-range superstructure order,
        broader than the Bragg peaks).  The search pass still finds them, so
        use ``mode="integer"`` to keep them.
    detect_window_hkl:
        Half-width (HKL) of the window used to locate/centre a peak and estimate
        its local background.
    detect_window_q:
        The same window sized in Å⁻¹ instead: the bounding box of a Q-sphere of
        this radius, capped at 0.3 r.l.u. per axis so it stays in the node's own
        cell.  Overrides ``detect_window_hkl`` when set.
    min_significance:
        Keep a detection (integer node or search summit) only when its
        integrated excess over the local background clears this many standard
        errors: ``z = Σ(I − bg) / √Σσ²`` over the voxels inside the resolution
        ellipsoid (the punch-frame ellipsoid) scaled by
        ``significance_aperture``, with ``bg`` the median of the detection
        window.  This is what separates a peak from noise where the noise
        varies — e.g. at the high-|Q| edge of the coverage, where a threshold
        set by the whole |Q| shell passes single-voxel noise.  ``None``
        disables the gate.
    significance_aperture:
        Scale of the resolution ellipsoid summed for ``min_significance``.
    significance_noise:
        Error model for ``min_significance``.  ``"sigma"`` (default): the
        volume's per-voxel ``sigma``; voxels without a usable one take the
        window's robust scatter (1.4826·MAD).  ``"mad"``: the window's robust
        scatter for every voxel — for volumes whose ``sigma`` is not a real
        error estimate (``HKLVolume.from_arrays`` falls back to ``√|I|``).
    punch_footprint:
        ``"ellipsoid"`` (default): the punch-frame ellipsoid, or the
        covariance fit of an integer peak, scaled by ``intensity_scale``.
        ``"profile"``: a profile-matched ellipsoid.  The dataset's own Bragg
        profile along each peak's (ρ̂, θ̂, φ̂) axes is learned from its
        brightest integer peaks (see :meth:`_learn_profile`). Each peak's
        radius along each axis is where that peak's predicted tail (its
        excess × the profile) falls to ``profile_n_sigma`` × the local noise;
        the punch-frame ellipsoid is the floor, ``profile_max_radius_q`` the
        ceiling.  A bright peak is punched as far as its tail is measurable, a
        weak one at the resolution; there is no intensity scaling.  Falls back
        to ``"ellipsoid"`` when too few bright peaks are found.  Every peak
        shares the profile's shape: a sharp spike on a broad maximum gets the
        wide punch of a Bragg peak of its height.
        ``"own"``: each peak punched to its own width.  Along H, K and L its
        line-cut FWHM (above a straight baseline, as the search's width test
        measures it; at least the Bragg reference width) defines a Gaussian,
        punched out to where it falls to ``profile_n_sigma`` × the local noise,
        capped at ``profile_max_radius_q``.  A peak whose width cannot be
        measured on every axis keeps the profile footprint.
    profile_n_sigma:
        Noise level (in local σ) at which the profile-matched punch stops.
    profile_max_radius_q:
        Largest profile-matched radius (Å⁻¹); also the reach of the profile.
    profile_calibration_peaks:
        How many of the brightest peaks the profile is learned from.
    profile_q_bins:
        |Q| ranges the profile is learned in (each needs 20 peaks).
    intensity_scale:
        If True, multiply the punch radii by ``clip((I/intensity_ref)**(1/3), 1,
        max_radius_scale)`` so bright peaks (longer tails) get larger holes.
    intensity_ref:
        Reference intensity for the scaling.  ``None`` → the median intensity
        of every detection candidate, computed once — counting candidates the
        ``min_significance`` gate rejects, so the gate changes which peaks
        are punched but not how large.
    max_radius_scale:
        Upper clamp on the intensity radius multiplier.
    margin:
        Extra half-width (Å⁻¹) added to every punch radius — a guard band so the
        peak's faint wings are removed too.
    punch_incident_beam:
        Punch the nearest voxel to (0,0,0) as a separate incident-beam remnant,
        not as a Bragg reflection.  It is much brighter and broader than Bragg
        peaks, so it has independent radii / margin / tail settings.
    incident_beam_radii:
        Independent HKL half-radii for the incident-beam punch.  Defaults to
        twice the HKL bounding box of the Bragg punch when unset.
    incident_beam_margin:
        Extra margin for the incident-beam punch.
    incident_beam_phi_tail_hkl:
        Extra K-L tangential half-width for the incident-beam remnant.
    incident_beam_q_radii:
        Q-space incident/direct-beam half-radii along a*, b*, c* in Å⁻¹.
        When set, this is converted through the UB matrix into the same general
        HKL shape-matrix punch used by the Q-space Bragg footprint.
    incident_beam_q_margin:
        Q-space margin in Å⁻¹ added to each ``incident_beam_q_radii`` component.
    incident_beam_ellipsoid_radii_hkl:
        If set, punch the incident beam as an origin-centred **anisotropic
        ellipsoid** ``(rh, rk, rl)`` in fractional HKL units.  Takes precedence
        over ``incident_beam_sphere_radius_hkl``.  Use this when the direct-beam
        footprint differs substantially along H, K, and L (size from linecuts
        through the origin).
    incident_beam_sphere_radius_hkl:
        If set (and ``incident_beam_ellipsoid_radii_hkl`` is *not* set), punch
        the incident beam as an isotropic HKL sphere around the origin.
    force_origin:
        Deprecated alias for ``punch_incident_beam``.
    phi_tail_hkl:
        Extra tangential half-width in the K-L plane, along the local powder-ring
        φ direction.  Use this when Bragg tails smear along rings rather than
        along the H/K/L grid axes.
    search_min_intensity, search_min_prominence:
        Floors of the search pass: a candidate must exceed
        ``search_min_intensity`` and stand ``search_min_prominence`` above the
        median of its 3×3×3 neighbourhood, besides the per-|Q|-shell
        ``search_n_mad`` threshold.  In units set by ``search_floor_unit``.
    search_floor_unit:
        ``"data"`` (default): the search floors are in the data's intensity
        units.  ``"scatter"``: they are multiples of the diffuse scatter, the
        median over |Q| shells (weighted by voxel count) of each shell's robust
        scatter 1.4826·MAD.  The floors then follow the data's scale, so a
        volume multiplied by any factor is punched the same.
    search_protect:
        The sample's declared modulation (:class:`nebula3d.modulation.Modulation`):
        the satellites **G** ± m·**k**, or the planes through them, that the
        search leaves alone, on the parent lattice of ``supercell`` and, with
        ``symmetry_ops``, at every equivalent position.  ``None`` (default)
        declares none.  The legacy H planes below are left alone too.  A
        protected voxel is never a search candidate, still counts in the
        search's local-maximum test (so the voxel beside a brighter protected
        peak is its flank, not a peak), and no search peak's footprint takes
        it; the integer pass is not affected.
    search_exclude_h_centers:
        Legacy: H-plane centres excluded from the hkl-agnostic search stage.
        Use this to protect known fractional-H diffuse planes while still using
        ``mode="both"`` for integer Bragg plus off-integer satellites elsewhere;
        a modulation is declared with ``search_protect``.
    search_exclude_h_half_width:
        Half-width in H around each legacy protected centre or fraction.
    search_max_width_ratio:
        Keep the search to peaks as sharp as Bragg peaks (``mode="both"``): a
        search candidate whose full width at half maximum exceeds this × the
        dataset's Bragg width along any axis is a broad maximum —
        short-range-order diffuse, not a spurious reflection — and is left
        unpunched.  Widths come from line cuts through the peak, the half
        maximum taken above a straight baseline through the points
        ``_FWHM_REACH`` voxels either side, so a sharp peak on the flank of a
        broad maximum still measures sharp.  The Bragg width is the per-axis
        median over the strongest integer peaks (needs at least five),
        floored at one voxel.
        A candidate within a quarter of the node spacing of a punched Bragg
        node is that peak's wing and is punched whatever its width: very strong
        peaks reach past their punch, and their wings measure broad.
        ``None`` (default) punches every candidate.
    subtract_profile:
        Reserved (profile-subtraction path not implemented in this pass).
    rotation_aware:
        Make round 1 follow a UB turned in the reduction (THY-60).  The
        rotation ω is always fitted to the strong integer peaks' centres and
        recorded (:mod:`nebula3d.analysis.misorientation`); when it is
        significant, explains the offsets and is resolved on the grid
        (``Misorientation.active``), each integer peak whose predicted shift
        |ω × q| reaches half a voxel is punched as its footprint swept along
        ±(ω × q), and one whose centre could not be fitted is centred where
        the rotation puts it.  A fitted centre is kept: it measures the
        peak's actual position, whatever else moved it (a cell error, strain),
        where the rotation only predicts it.  Otherwise round 1 is unchanged.
    tail_sweep:
        Round 2 (:mod:`nebula3d.analysis.tail_sweep`): ``"off"`` (default
        here), ``"auto"`` (only when the rotation is active, as above) or
        ``"on"`` (whenever a rotation was fitted).  On the punched volume, at
        each Bragg node, the tail a turned UB leaves beside the round-1 hole
        along ±ω × q̂ is added to the holes: voxels ``min_significance`` (5σ
        by default) above the diffuse at their distance from the hole, in the
        volume's σ, connected to the hole and confined to the search region,
        within per-node and per-|Q|-shell caps.  The declared modulation and
        the integer-H guard are respected.
    symmetry_ops:
        The Laue operations (integer HKL matrices, see
        :func:`nebula3d.symmetry.parse_symmetry_ops`) the volume was
        symmetrised with, or ``None``.  Symmetrised data hold the same values
        at every equivalent voxel, so the punch must treat them alike, but its
        detection windows and neighbourhoods are boxes on the HKL grid, which
        operations that mix the axes (the hexagonal 6-fold) do not map onto
        themselves.  With the operations set, every punch decision is shared
        across the symmetry orbit: a voxel punched at one equivalent position
        is punched at all of them (the integer pass of ``mode="both"`` before
        the search runs on its residual), and ``integer_h_guard_hkl`` and the
        search exclusions protect every plane equivalent to the H planes they
        name.
    """

    mode: str = "integer"
    integer_detect: str = "floors"
    integer_max_shell_fraction: float | None = None
    min_intensity: float | None = None
    min_prominence: float = 1.0
    integer_n_mad: float | None = None
    integer_q_step: float | None = None
    integer_min_shell_size: int = 20
    # Local relative-prominence catch for *small but sharp* Bragg at integer
    # nodes: keep a node when (peak - local_bg) >= integer_local_prominence_n_mad
    # * (1.4826 * local MAD), measured in the detection window — even if it is
    # below the absolute min_intensity / min_prominence floors and the per-|Q|
    # shell threshold.  Position-locked to integer nodes (never a thirds plane),
    # so it is inherently safe for the fractional-H diffuse.  ``None`` disables.
    integer_local_prominence_n_mad: float | None = None
    integer_local_min_prominence: float = 0.0
    integer_optimize_position: bool = False
    # The covariance fit in Q (a tilted ellipsoid following the peak's real
    # orientation), floored at the resolution ellipsoid; the φ-tail folds in as
    # a tangential inflation.
    integer_optimize_shape: bool = False
    integer_fit_unconstrained: bool = False
    integer_fit_threshold_frac: float = 0.35
    # The covariance fit's core cut must clear this many robust noise sigmas
    # (1.4826·MAD of the fit window); weaker peaks get the resolution ellipsoid.
    integer_fit_noise_n_mad: float = 3.0
    integer_fit_radius_n_sigma: float = 2.5
    integer_fit_max_radius_hkl: tuple[float, float, float] | None = None
    integer_h_guard_hkl: float | None = None
    supercell: tuple[int, int, int] = (1, 1, 1)
    detect_window_hkl: float = 0.2
    detect_window_q: float | None = None
    # --- noise-aware detection gate (integer and search) ---
    min_significance: float | None = None
    significance_aperture: float = 0.5
    significance_noise: str = "sigma"
    # --- punch footprint ---
    punch_footprint: str = "ellipsoid"
    profile_n_sigma: float = 3.0
    profile_max_radius_q: float = 0.5
    profile_calibration_peaks: int = 400
    profile_q_bins: int = 3
    intensity_scale: bool = False
    intensity_ref: float | None = None
    max_radius_scale: float = 3.0
    margin: float = 0.0
    punch_incident_beam: bool = True
    incident_beam_radii: tuple[float, float, float] | None = None
    incident_beam_margin: float = 0.08
    incident_beam_phi_tail_hkl: float = 0.0
    incident_beam_q_radii: tuple[float, float, float] | None = None
    incident_beam_q_margin: float = 0.0
    incident_beam_ellipsoid_radii_hkl: tuple[float, float, float] | None = None
    incident_beam_sphere_radius_hkl: float | None = None
    # Fit a tilted covariance ellipsoid in Q to the direct-beam remnant at the
    # origin (analogue of ``integer_optimize_shape`` for Bragg peaks).  The fit
    # always contains the fixed direct-beam punch, so it only follows/expands
    # the real beam shape, never punches smaller; falls back to the fixed punch
    # when the origin is masked or no excess is found.
    incident_beam_fit_covariance: bool = False
    force_origin: bool | None = None
    phi_tail_hkl: float = 0.0
    # --- punch size, in Q (Å⁻¹) ---
    # Both frames feed the quadratic-form kernel ``δhklᵀ A δhkl ≤ 1`` with ``A``
    # built from the UB metric.  ``"spherical"`` (default) sizes the punch in the
    # *local* spherical frame at each peak — (rρ, rθ, rφ) with rρ along Q̂, rφ
    # along the azimuthal (a*–b* plane) tangent ẑ×Q̂ (ẑ = c*) and rθ along the
    # polar tangent Q̂×φ̂ — rebuilt per peak (see ``_spherical_frame``).  ``"q"``
    # uses one Q-sphere or fixed a*/b*/c* radii (see ``_q_shape_matrix``).  The
    # covariance fit floors at this ellipsoid and tilts with the measured peak.
    punch_frame: str = "spherical"
    punch_q_radius: float | None = None  # isotropic, Å^-1  (A = g / ρ²)
    punch_q_radii: tuple[float, float, float] | None = None  # per a*,b*,c*, Å^-1
    punch_spherical_radii: tuple[float, float, float] | None = (0.097, 0.072, 0.115)
    # --- search mode (|Q|-shell outlier detection) ---
    search_q_step: float = 0.05
    search_n_mad: float = 8.0
    search_min_intensity: float = 2.0
    search_min_prominence: float = 0.0
    search_floor_unit: str = "data"
    # The sample's declared modulation: the positions the search leaves alone
    # (nebula3d.modulation).  None declares none.
    search_protect: Modulation | None = None
    search_exclude_h_centers: tuple[float, ...] | None = None
    search_exclude_h_half_width: float = 0.0
    # Legacy periodic H protection: fractional parts (mod 1, in [0,1)) of H to
    # protect across the WHOLE range, e.g. (1/3, 2/3) shields every integer±1/3
    # plane — not just a fixed centre list.  Uses the same
    # search_exclude_h_half_width.  ``None`` disables.  A modulation is
    # declared with search_protect.
    search_exclude_h_fractions: tuple[float, ...] | None = None
    search_max_width_ratio: float | None = None
    subtract_profile: bool = False
    # A UB turned in the reduction (THY-60): round 1 follows the fitted
    # rotation when it is active, and round 2 sweeps the tails it leaves.
    rotation_aware: bool = False
    tail_sweep: str = "off"
    # Laue operations the data were symmetrised with: punch decisions are
    # shared across each symmetry orbit (see the class docstring).
    symmetry_ops: tuple[NDArray[np.int64], ...] | None = None
    _symmetry_cache: dict[tuple[object, ...], GridSymmetry] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)
    # The last spherical frame computed (``_spherical_frame_at``): the UB
    # array, its bytes, the centre's bytes and the frame.
    _last_frame: tuple[Any, bytes, bytes, Any] | None = dataclasses.field(
        default=None, init=False, repr=False, compare=False)
    # The voxels the search leaves alone on a grid (``_search_protected``).
    _protected_cache: dict[tuple[object, ...], NDArray[np.bool_] | None] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)
    # What the last search pass measured and used: the diffuse scatter and the
    # floors in data units (see ``search_floor_unit``), for the run log.
    _search_report: dict[str, Any] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)
    # What the last integer pass's node test (``integer_detect="significance"``)
    # could not judge, for the run log and the punch's record (see
    # ``_detect_integer``); empty with the floors test or no integer pass.
    _node_report: dict[str, Any] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)
    # The last detection's misorientation diagnosis and what round 1 did with
    # it ("misorientation", "stretched", "centred"). These three reports are
    # the detection's working state: a caller reads the copies in
    # ``detect()``'s Detection (``punch()``'s ``found``).
    _rotation_report: dict[str, Any] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        frame = str(self.punch_frame).lower()
        if frame not in {"spherical", "q"}:
            raise ValueError(
                f"punch_frame={self.punch_frame!r}: choose 'spherical' or 'q' (radii "
                f"in Å⁻¹).  The fractional-HKL frame was removed — HKL radii depend "
                f"on the cell, not on the resolution.")
        if self.punch_footprint not in {"ellipsoid", "profile", "own"}:
            raise ValueError(
                f"punch_footprint={self.punch_footprint!r}: choose 'ellipsoid', "
                f"'profile' or 'own'")
        if self.significance_noise not in {"sigma", "mad"}:
            raise ValueError(
                f"significance_noise={self.significance_noise!r}: choose 'sigma' "
                f"or 'mad'")
        if self.integer_detect not in {"floors", "significance"}:
            raise ValueError(
                f"integer_detect={self.integer_detect!r}: choose 'floors' or "
                f"'significance'")
        if self.integer_detect == "significance" and self.min_significance is None:
            raise ValueError(
                'integer_detect="significance" needs min_significance: it is the '
                "only test of an integer node")
        if self.search_floor_unit not in {"data", "scatter"}:
            raise ValueError(
                f"search_floor_unit={self.search_floor_unit!r}: choose 'data' or "
                f"'scatter'")
        if self.tail_sweep not in TAIL_SWEEP_SETTINGS:
            raise ValueError(
                f"tail_sweep={self.tail_sweep!r}: choose one of {TAIL_SWEEP_SETTINGS}")
        cell = tuple(self.supercell)
        if len(cell) != 3 or any(int(n) != n or n < 1 for n in cell):
            raise ValueError(
                f"supercell={self.supercell!r}: three positive integers, e.g. (2, 2, 2)")
        self.supercell = (int(cell[0]), int(cell[1]), int(cell[2]))

    @staticmethod
    def _shape_matrix_from_q_radii(
        vol: HKLVolume,
        radii_q: tuple[float, float, float],
    ) -> NDArray[np.float64]:
        """HKL shape matrix for Q radii along a*, b*, c*.

        The punch is ``δhklᵀ A δhkl ≤ 1`` (see :func:`_ellipsoid_inside`).  With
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
        ub = vol.ub_matrix
        if not reciprocal_axes_orthogonal(ub):
            # A_ij = G*_ij / (rᵢ·rⱼ) (r.l.u.⁻²): δ = t·eᵢ meets the surface at t·|a*ᵢ| = rᵢ, and
            # equal radii give (UBᵀ·UB) / r², as the Q-sphere of _q_shape_matrix.
            r = np.array([ra, rb, rc], dtype=np.float64)
            return np.asarray((ub.T @ ub) / np.outer(r, r), dtype=np.float64)
        unit = ub / np.linalg.norm(ub, axis=0)  # columns = unit recip-axis dirs
        # P·δhkl = (â*·δQ, b̂*·δQ, ĉ*·δQ): the projections of δQ = UB·δhkl (Å⁻¹) on the unit
        # reciprocal axes
        p = unit.T @ ub
        d = np.diag([1.0 / ra**2, 1.0 / rb**2, 1.0 / rc**2])
        return p.T @ d @ p

    def _q_shape_matrix(
        self,
        vol: HKLVolume,
        *,
        scale: float = 1.0,
        margin_q: float = 0.0,
    ) -> NDArray[np.float64] | None:
        """HKL shape matrix ``A`` for the ``"q"`` frame, or ``None`` in the spherical one.

        The punch is ``δhklᵀ A δhkl ≤ 1`` (see :func:`_ellipsoid_inside`).  With
        the metric ``g = UBᵀUB``:

        - ``punch_q_radius`` ρ (Å^-1, isotropic) → ``A = g / ρ²`` — a true Q-sphere
          ``|δQ| ≤ ρ`` for any crystal system.
        - ``punch_q_radii`` (ra, rb, rc) (Å^-1, the punch's reach along the
          reciprocal axes a*, b*, c*) → ``A_ij = g_ij / (rᵢ·rⱼ)``
          (:meth:`_shape_matrix_from_q_radii`), the anisotropic generalisation:
          equal radii give the Q-sphere above.

        ``scale`` applies intensity scaling; ``margin_q`` is an additive Q-space
        guard band (Å^-1) applied after scaling, matching the web Bragg controls.
        """
        if str(self.punch_frame).lower() != "q":
            return None
        ub = vol.ub_matrix
        scale = max(0.0, float(scale))
        margin_q = max(0.0, float(margin_q))
        if self.punch_q_radii is not None:
            radii = tuple(
                float(r) * scale + margin_q for r in self.punch_q_radii
            )
            return self._shape_matrix_from_q_radii(vol, radii)  # type: ignore[arg-type]
        if self.punch_q_radius is not None:
            rho = float(self.punch_q_radius) * scale + margin_q
            if rho <= 0:
                raise ValueError("punch_q_radius must be positive")
            return (ub.T @ ub) / rho**2
        raise ValueError('punch_frame="q" requires punch_q_radius or punch_q_radii')

    @staticmethod
    def _spherical_frame(
        vol: HKLVolume,
        center_hkl: tuple[float, float, float],
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]] | None:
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
        ub = vol.ub_matrix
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

    def _spherical_frame_at(
        self,
        vol: HKLVolume,
        center_hkl: tuple[float, float, float],
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]] | None:
        """:meth:`_spherical_frame`, kept for the last centre asked.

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
        ub = vol.ub_matrix
        c = np.asarray(center_hkl, dtype=float).tobytes()
        u = np.asarray(ub).tobytes()
        last = self._last_frame
        if last is not None and last[0] is ub and last[1] == u and last[2] == c:
            return last[3]
        frame = self._spherical_frame(vol, center_hkl)
        if frame is not None:
            for v in frame:
                v.flags.writeable = False
        self._last_frame = (ub, u, c, frame)
        return frame

    def _spherical_shape_matrix(
        self,
        vol: HKLVolume,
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
        if self.punch_spherical_radii is None:
            raise ValueError(
                'punch_frame="spherical" requires punch_spherical_radii'
            )
        scale = max(0.0, float(scale))
        margin_q = max(0.0, float(margin_q))
        radii = tuple(float(r) * scale + margin_q for r in self.punch_spherical_radii)
        if min(radii) <= 0:
            raise ValueError("spherical radii must be positive")
        frame = self._spherical_frame_at(vol, center_hkl)
        if frame is None:
            return None
        r_mat = np.column_stack(frame)  # columns ρ̂, θ̂, φ̂
        d = np.diag([1.0 / r**2 for r in radii])
        a_q = r_mat @ d @ r_mat.T
        ub = vol.ub_matrix
        return np.asarray(ub.T @ a_q @ ub, dtype=np.float64)

    def _active_shape_matrix(
        self,
        vol: HKLVolume,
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
        frame = str(self.punch_frame).lower()
        if frame == "spherical":
            return self._spherical_shape_matrix(
                vol, center_hkl, scale=scale, margin_q=margin_q)
        if frame == "q":
            return self._q_shape_matrix(vol, scale=scale, margin_q=margin_q)
        return None

    @staticmethod
    def _ellipsoid_bounding_radii(
        shape_matrix: NDArray[np.float64],
    ) -> tuple[float, float, float]:
        """HKL half-extents of ``δᵀAδ ≤ 1`` (for local-window sizing).

        The extent along HKL axis ``i`` is ``sqrt((A⁻¹)_ii)``.
        """
        inv = np.linalg.inv(shape_matrix)
        return (
            float(np.sqrt(max(inv[0, 0], 0.0))),
            float(np.sqrt(max(inv[1, 1], 0.0))),
            float(np.sqrt(max(inv[2, 2], 0.0))),
        )

    def _h_guard_for(
        self, peak: _PeakPunch,
    ) -> tuple[tuple[float, float, float], float] | None:
        """Integer-H guard for a peak: its source node and the slab half-width,
        or ``None`` if disabled."""
        if peak.source_node_hkl is None or self.integer_h_guard_hkl is None:
            return None
        h, k, l = peak.source_node_hkl
        return ((float(h), float(k), float(l)), float(self.integer_h_guard_hkl))

    def _grid_symmetry(self, vol: HKLVolume) -> GridSymmetry | None:
        """The declared symmetry on *vol*'s grid, or ``None`` without one."""
        if self.symmetry_ops is None:
            return None
        key = tuple((a.size, float(a[0]), float(a[-1]))
                    for a in (vol.h_axis, vol.k_axis, vol.l_axis))
        if key not in self._symmetry_cache:
            self._symmetry_cache[key] = GridSymmetry.for_volume(vol, self.symmetry_ops)
        return self._symmetry_cache[key]

    def _h_forms(self, vol: HKLVolume) -> tuple[NDArray[np.int64], ...]:
        """Coordinates the H-plane rules apply to: H, and with ``symmetry_ops``
        every image of H under the group (see :meth:`GridSymmetry.h_forms`)."""
        gs = self._grid_symmetry(vol)
        return (np.array([1, 0, 0]),) if gs is None else gs.h_forms()

    def _symmetric_keep(
        self, vol: HKLVolume, keep: NDArray[np.bool_],
    ) -> NDArray[np.bool_]:
        """*keep* with every punch shared across its symmetry orbit.

        A voxel is punched when any equivalent voxel is; unchanged without
        ``symmetry_ops``.
        """
        gs = self._grid_symmetry(vol)
        if gs is None:
            return keep
        return ~gs.orbit_any(~keep)

    def _fit_base_radii(self, vol: HKLVolume) -> tuple[float, float, float]:
        """The HKL bounding box of the base Q ellipsoid.

        The axis-aligned fallback (a peak where the frame is undefined)
        punches it, and the default direct-beam punch is twice it.  In the
        spherical frame it is taken at a representative off-pole point along
        a* — the bounding-box scale depends on the radii and orientation, not
        on |Q|.
        """
        if str(self.punch_frame).lower() == "spherical":
            a = self._spherical_shape_matrix(vol, (1.0, 0.0, 0.0))
        else:
            a = self._q_shape_matrix(vol)
        if a is None:
            raise ValueError("the punch ellipsoid is undefined for this UB matrix")
        return self._ellipsoid_bounding_radii(a)

    def _shape_from_q_covariance(
        self,
        vol: HKLVolume,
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
        ``A⁻¹``; see :func:`_clip_ellipsoid`), so it is never smaller than the
        resolution.  Returns ``A = UBᵀ·M_Q⁻¹·UB``.
        """
        ub = vol.ub_matrix
        n_sigma = max(float(self.integer_fit_radius_n_sigma), 0.0)
        lam, u = np.linalg.eigh(ub @ cov_hkl @ ub.T)
        # Half the voxel along each principal axis (columns = one grid step
        # along H, K, L in Q) — the same pad the profile's resolution flag uses.
        voxel_q = ub * np.abs(np.asarray(self._steps(vol)))
        # padᵢ = ½·√Σⱼ (ûᵢ·vⱼ)², vⱼ = column j of voxel_q (Å⁻¹), ûᵢ = principal axis i of Σ_Q
        pad = 0.5 * np.sqrt(((u.T @ voxel_q) ** 2).sum(axis=1))
        # rᵢ = n_σ·√λᵢ + padᵢ (Å⁻¹), λᵢ = the eigenvalues of Σ_Q = UB·C·UBᵀ (Å⁻²)
        r = n_sigma * np.sqrt(np.clip(lam, 0.0, None)) + pad
        r = np.maximum(r, np.finfo(np.float64).eps)
        # radius matrix in Q: M_Q = U·diag(r²)·Uᵀ, the ellipsoid δQᵀ·M_Q⁻¹·δQ ≤ 1
        m_q = (u * r**2) @ u.T
        if constrain:
            # the ceiling and floor radius matrices taken from HKL to Q: UB·M_hkl·UBᵀ
            m_q = _clip_ellipsoid(m_q, ub @ ceiling_hkl @ ub.T, upper=True)
            m_q = _clip_ellipsoid(m_q, ub @ floor_hkl @ ub.T, upper=False)
        a = ub.T @ np.linalg.inv(m_q) @ ub
        return np.asarray(0.5 * (a + a.T), dtype=np.float64)

    def _fit_ceiling(self, floor_hkl: NDArray[np.float64]) -> NDArray[np.float64]:
        """Radius matrix the covariance fit may not exceed (HKL)."""
        if self.integer_fit_max_radius_hkl is not None:
            return np.diag([float(r) ** 2 for r in self.integer_fit_max_radius_hkl])
        # radius matrix (squared radii) × max_radius_scale²: every radius × max_radius_scale
        return floor_hkl * float(self.max_radius_scale) ** 2

    def _window_around(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        radius_hkl: NDArray[np.float64],
    ) -> tuple[slice, slice, slice]:
        """Grid window around voxel ``idx`` covering ellipsoid ``radius_hkl``.

        The ellipsoid's HKL bounding box plus one voxel, so the window has the
        same extent in Å⁻¹ along every axis.  A fixed r.l.u. window spans
        |a*|/|c*| times more Q along a* than along c*, and truncates peaks along
        the short reciprocal axis.
        """
        steps = np.abs(np.asarray(self._steps(vol)))
        # half-extent of the ellipsoid along HKL axis i: √(Mᵢᵢ), M = A⁻¹ the radius matrix (r.l.u.²)
        half = np.sqrt(np.clip(np.diag(radius_hkl), 0.0, None))
        out = []
        for i, n, h, s in zip(idx, vol.shape, half, steps):
            w = int(np.ceil(h / s)) + 1
            out.append(slice(max(0, i - w), min(n, i + w + 1)))
        return out[0], out[1], out[2]

    def _core_moments(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        local_bg: float,
        window: tuple[slice, slice, slice],
        *,
        about: tuple[float, float, float] | None = None,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]] | None:
        """Excess-weighted centroid and covariance (HKL) of the peak core at ``idx``.

        The core is the region connected to voxel ``idx`` whose excess over
        ``local_bg`` is at least ``integer_fit_threshold_frac`` of the excess at
        ``idx``.  Only connected voxels count, so a neighbouring satellite in the
        window is not averaged in.  The covariance is divided by
        :func:`_core_variance_fraction`, so for a Gaussian peak it is the peak's
        own Σ, not the smaller Σ of the cut core.  ``about`` takes second moments
        about a fixed point (the direct beam's origin) instead of the centroid.
        ``None`` when there is no measurable peak: the core has fewer than 3
        voxels, or the cut is within ``integer_fit_noise_n_mad`` robust noise
        sigmas (1.4826·MAD of the window) of the background.
        """
        from scipy import ndimage

        sh, sk, sl = window
        win = np.asarray(vol.data[sh, sk, sl], dtype=np.float64)
        valid = vol.mask[sh, sk, sl] & np.isfinite(win)
        loc = (idx[0] - sh.start, idx[1] - sk.start, idx[2] - sl.start)
        if not valid[loc] or int(valid.sum()) < 3:
            return None
        excess = np.where(valid, win - float(local_bg), 0.0)
        peak_excess = float(excess[loc])
        if not np.isfinite(peak_excess) or peak_excess <= 0:
            return None
        # The cut must clear the noise: on a weak peak it sits in the scatter,
        # and the core spreads along whatever it touches (on real data, ring
        # residue on the |Q| sphere), not the peak.
        vals = win[valid]
        noise = 1.4826 * float(median_1d(np.abs(vals - median_1d(vals))))
        frac = max(0.0, float(self.integer_fit_threshold_frac))
        cut = frac * peak_excess
        if cut < max(0.0, float(self.integer_fit_noise_n_mad)) * noise:
            return None
        labels, _ = ndimage.label(valid & (excess >= cut),
                                  structure=np.ones((3, 3, 3), dtype=bool))
        core = labels == labels[loc]
        if int(core.sum()) < 3:
            return None
        weights = np.where(core, excess, 0.0)
        wsum = float(weights.sum())
        if wsum <= 0:
            return None
        coords = _window_axes(vol.h_axis[sh], vol.k_axis[sk], vol.l_axis[sl])
        # The products below are summed in their memory order. With meshgrid's
        # C-ordered copies they came out C-ordered whatever the weights' order;
        # with broadcast axes they take the weights' order, so the weights are
        # made C-ordered (no copy when they are, as now).
        weights = np.ascontiguousarray(weights)
        # centroid = Σw·x / Σw and Cᵢⱼ = Σw·dᵢ·dⱼ / Σw over the core, w = the excess over the
        # background, x = (h, k, l), d = x − origin (r.l.u.); C is then divided by κ, the core cut's
        # share of a Gaussian's variance
        mean = np.array([float((weights * c).sum() / wsum) for c in coords])
        origin = mean if about is None else np.asarray(about, dtype=float)
        d = [c - o for c, o in zip(coords, origin)]
        cov = np.empty((3, 3))
        for i in range(3):
            for j in range(i, 3):
                cov[i, j] = cov[j, i] = float((weights * d[i] * d[j]).sum() / wsum)
        return mean, cov / _core_variance_fraction(frac)

    def _fold_phi_tail(
        self,
        vol: HKLVolume,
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
        rt = self._kl_ring_directions(vol, center_hkl)
        if rt is None:
            return shape_matrix
        _, _, ktan, ltan = rt
        t = np.array([0.0, ktan, ltan])  # unit K-L tangent (H component 0)
        cov = np.linalg.inv(shape_matrix)
        h_t = float(np.sqrt(max(float(t @ cov @ t), 0.0)))
        tau = 2.0 * h_t * phi_tail + phi_tail * phi_tail
        return np.asarray(np.linalg.inv(cov + tau * np.outer(t, t)), dtype=np.float64)

    @staticmethod
    def _axis_hkl_margins_from_q_margin(
        vol: HKLVolume,
        margin_q: float,
    ) -> tuple[float, float, float]:
        """Axis-aligned HKL margins equivalent to a Q-space guard band."""
        margin_q = max(0.0, float(margin_q))
        if margin_q <= 0:
            return 0.0, 0.0, 0.0
        # |a*|, |b*|, |c*| (Å⁻¹ per r.l.u.) = the column norms of UB;
        # margin (r.l.u.) = margin_q / |axis*|
        q_per_hkl = np.linalg.norm(vol.ub_matrix, axis=0)
        return tuple(
            float(margin_q / q) if q > 0 and np.isfinite(q) else 0.0
            for q in q_per_hkl
        )  # type: ignore[return-value]

    @staticmethod
    def _inflate_q_isotropic(
        vol: HKLVolume,
        shape_matrix: NDArray[np.float64],
        margin_q: float,
    ) -> NDArray[np.float64]:
        """Grow each principal radius (taken in Q) by a Q-space margin."""
        margin_q = max(0.0, float(margin_q))
        if margin_q <= 0:
            return shape_matrix
        ub = vol.ub_matrix
        ub_inv = np.linalg.inv(ub)
        # A_Q = UB⁻ᵀ·A·UB⁻¹ = V·diag(λ)·Vᵀ (δQᵀ·A_Q·δQ ≤ 1); each principal radius 1/√λᵢ (Å⁻¹) grows
        # by margin_q, and A' = UBᵀ·V·diag(1/r²)·Vᵀ·UB takes it back to HKL
        lam, vecs = np.linalg.eigh(ub_inv.T @ shape_matrix @ ub_inv)  # A in Q
        radii = 1.0 / np.sqrt(np.clip(lam, 1e-300, None)) + margin_q
        a = ub.T @ ((vecs / radii**2) @ vecs.T) @ ub
        return np.asarray(0.5 * (a + a.T), dtype=np.float64)

    def _inflate_for_frame(
        self,
        vol: HKLVolume,
        shape_matrix: NDArray[np.float64],
        margin: float,
    ) -> NDArray[np.float64]:
        """Inflate a punch shape by the Å⁻¹ margin (both frames size in Q)."""
        return self._inflate_q_isotropic(vol, shape_matrix, margin)

    @staticmethod
    def _steps(vol: HKLVolume) -> tuple[float, float, float]:
        def step(axis: NDArray) -> float:
            if axis.size < 2:
                return 1.0
            return float(axis[1] - axis[0])

        return (
            step(vol.h_axis),
            step(vol.k_axis),
            step(vol.l_axis),
        )

    def _detect_half_widths(self, vol: HKLVolume) -> tuple[int, int, int]:
        """Voxel half-widths of the detection window along H, K, L.

        ``detect_window_q`` (Å⁻¹) gives the bounding box of a Q-sphere, capped
        at 0.3 r.l.u. per axis — the window must stay in the node's own cell,
        where it cannot reach a neighbouring node's peak.  Otherwise
        ``detect_window_hkl`` is the half-width in r.l.u. along every axis.
        """
        steps = np.abs(np.asarray(self._steps(vol)))
        if self.detect_window_q is None:
            w = self.detect_window_hkl / steps
            return tuple(max(1, int(round(float(x)))) for x in w)  # type: ignore[return-value]
        rho = max(0.0, float(self.detect_window_q))
        ub = vol.ub_matrix
        # HKL half-extent of the Q-sphere |δQ| ≤ ρ along axis i: ρ·√((g⁻¹)ᵢᵢ), g = UBᵀ·UB (r.l.u.)
        ext = rho * np.sqrt(np.clip(np.diag(np.linalg.inv(ub.T @ ub)), 0.0, None))
        cap = np.maximum(1, np.floor(0.3 / steps + 1e-9)).astype(int)
        w = np.maximum(1, np.round(ext / steps).astype(int))
        return tuple(int(x) for x in np.minimum(w, cap))  # type: ignore[return-value]

    @staticmethod
    def _box(
        vol: HKLVolume, idx: tuple[int, int, int], half: tuple[int, int, int],
    ) -> tuple[slice, slice, slice]:
        out = [slice(max(0, i - w), min(n, i + w + 1))
               for i, w, n in zip(idx, half, vol.shape)]
        return out[0], out[1], out[2]

    def _peak_significance(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        local_bg: float,
        noise: float,
    ) -> float:
        """Integrated excess at voxel ``idx`` in standard errors.

        ``z = Σ(I − local_bg) / √Σσ²`` over the valid voxels inside the
        resolution (punch-frame) ellipsoid scaled by ``significance_aperture``,
        centred on the voxel; the voxel itself always counts.  ``noise`` (the
        detection window's 1.4826·MAD) stands in for ``σ`` where the volume has
        no usable one, and everywhere with ``significance_noise="mad"``.
        ``inf`` when the error is zero (nothing to judge against) or the frame
        is undefined (the origin).
        """
        center = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                  float(vol.l_axis[idx[2]]))
        a = self._active_shape_matrix(
            vol, center, scale=max(float(self.significance_aperture), 1e-6))
        if a is None:
            return float("inf")
        steps = np.abs(np.asarray(self._steps(vol)))
        ext = self._ellipsoid_bounding_radii(a)
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = _window_axes(vol.h_axis[sl[0]] - center[0],
                                  vol.k_axis[sl[1]] - center[1],
                                  vol.l_axis[sl[2]] - center[2])
        inside = _ellipsoid_inside(hh, kk, ll, shape_matrix=a)
        inside[idx[0] - sl[0].start, idx[1] - sl[1].start, idx[2] - sl[2].start] = True
        win = vol.data[sl]
        use = inside & vol.mask[sl] & np.isfinite(win)
        if not use.any():
            return float("-inf")
        excess = float((win[use].astype(np.float64) - float(local_bg)).sum())
        noise2 = float(noise) ** 2 if np.isfinite(noise) else 0.0
        if self.significance_noise == "sigma":
            s = vol.sigma[sl][use].astype(np.float64)
            s2 = np.where(np.isfinite(s) & (s > 0), s * s, noise2)
            var = float(s2.sum())
        else:
            var = noise2 * int(use.sum())
        if var <= 0:  # no error estimate anywhere (e.g. zeroed voxels): keep
            return float("inf")
        return excess / float(np.sqrt(var))

    def _window_stats(
        self, vol: HKLVolume, idx: tuple[int, int, int],
    ) -> tuple[float, float] | None:
        """Median and robust scatter (1.4826·MAD) of the detection window at ``idx``."""
        sl = self._box(vol, idx, self._detect_half_widths(vol))
        win = vol.data[sl]
        vals = win[vol.mask[sl] & np.isfinite(win)].astype(np.float64)
        if vals.size < 3:
            return None
        med = float(median_1d(vals))
        return med, 1.4826 * float(median_1d(np.abs(vals - med)))

    def _window_noise(self, vol: HKLVolume, idx: tuple[int, int, int]) -> float:
        """Typical per-voxel error in the detection window at ``idx``.

        The median usable ``sigma`` (``significance_noise="sigma"``), else — or
        when there is none — the window's robust scatter.  NaN if the window
        is (nearly) empty.
        """
        sl = self._box(vol, idx, self._detect_half_widths(vol))
        win = vol.data[sl]
        ok = vol.mask[sl] & np.isfinite(win)
        if self.significance_noise == "sigma":
            s = vol.sigma[sl][ok].astype(np.float64)
            s = s[np.isfinite(s) & (s > 0)]
            if s.size >= 3:
                return float(median_1d(s))
        stats = self._window_stats(vol, idx)
        return float("nan") if stats is None else stats[1]

    def _learn_profile(
        self, vol: HKLVolume, peaks: list[_PeakPunch],
    ) -> _BraggProfile | None:
        """Stack the brightest peaks' profiles along their (ρ̂, θ̂, φ̂) axes.

        Calibration peaks are the peaks at integer nodes, the node test's and
        those the search found at nodes the node test left to it
        (:meth:`_claim_left_nodes`), or all *peaks* when there are none, with
        a positive excess, more than twice the reach
        (``profile_max_radius_q``) from the origin and a ≥ 90 %-measured
        window, most significant first, at most ``profile_calibration_peaks``.
        For each, the excess over its own background (the median beyond 0.8 ×
        the reach), divided by its centre excess, is sampled in thin cylinders
        along ρ̂, θ̂ and φ̂.  Voxels nearer another peak are left out, so a
        neighbouring node does not enter the profile.  Per |Q| bin and axis the
        median is taken, extended exponentially past the last sample, and made
        non-increasing; the punch follows its template, the Gaussian core or
        the measured tails where they reach further (:func:`_bragg_template`).
        ``None`` with fewer than 20 calibration peaks.
        """
        from scipy.spatial import cKDTree

        min_per_bin = 20
        ub = vol.ub_matrix
        # Q length of one voxel step along H, K, L: |a*|·ΔH, |b*|·ΔK, |c*|·ΔL (Å⁻¹)
        qvox = np.linalg.norm(ub, axis=0) * np.abs(np.asarray(self._steps(vol)))
        rmax = max(float(self.profile_max_radius_q), float(qvox.max()))
        half = tuple(int(h) for h in np.ceil(rmax / qvox))
        step = 0.5 * float(qvox.min())
        edges = np.arange(0.0, rmax + step, step)
        n_d = edges.size - 1
        rc = max(0.03, 0.75 * float(qvox.max()))  # cylinder radius
        if not peaks:
            return None
        centres_q = np.array([ub @ np.asarray(p.center_hkl, dtype=float) for p in peaks])
        tree = cKDTree(centres_q)

        def excess(p: _PeakPunch) -> float:
            return float(p.intensity) - float(p.local_background)

        pool = [p for p in peaks if p.source_node_hkl is not None] or list(peaks)
        pool = [p for p in pool if np.isfinite(excess(p)) and excess(p) > 0
                and np.linalg.norm(ub @ np.asarray(p.center_hkl, dtype=float)) > 2 * rmax]
        pool.sort(key=lambda p: p.significance if np.isfinite(p.significance)
                  else excess(p), reverse=True)
        axes = (vol.h_axis, vol.k_axis, vol.l_axis)
        samples: list[tuple[float, NDArray[np.int64], NDArray[np.float64]]] = []
        from_search = 0  # samples from peaks the search found at left nodes
        for p in pool:
            if len(samples) >= int(self.profile_calibration_peaks):
                break
            c = np.asarray(p.center_hkl, dtype=float)
            q0 = ub @ c
            sl = self._box(vol, (p.ih, p.ik, p.il), half)  # type: ignore[arg-type]
            win = vol.data[sl].astype(np.float64)
            ok = vol.mask[sl] & np.isfinite(win)
            if ok.mean() < 0.9:
                continue
            frame = self._spherical_frame(vol, (float(c[0]), float(c[1]), float(c[2])))
            if frame is None:
                continue
            grids = np.meshgrid(*(a[s_] - v for a, s_, v in zip(axes, sl, c)),
                                indexing="ij")
            # δQ = UB·δhkl for every voxel of the window (Å⁻¹), r = |δQ|
            dq = np.tensordot(ub, np.array(grids), axes=1).reshape(3, -1).T
            r = np.linalg.norm(dq, axis=1)
            own = ok.ravel().copy()
            for j in tree.query_ball_point(q0, 2 * rmax):
                d = centres_q[j] - q0
                if float(d @ d) > 1e-12:
                    # keep the voxels no nearer to neighbour j than to this peak:
                    # |δQ − d| ≥ |δQ|, d = Q_j − Q₀
                    own &= np.linalg.norm(dq - d, axis=1) >= r
            far = own & (r > 0.8 * rmax)
            if int(far.sum()) < 30:
                continue
            vals = win.ravel()
            bg = float(median_1d(vals[far]))
            amp = float(p.intensity) - bg
            if not amp > 0:
                continue
            # loc = the components of δQ along (ρ̂, θ̂, φ̂); e = (I − bg) / (I_peak − bg),
            # the excess as a fraction of the centre's
            loc = dq @ np.column_stack(frame)
            e = (vals - bg) / amp
            keys, values = [], []
            for k in range(3):
                # perp = distance from axis k (Å⁻¹): the profile along k is read
                # in the cylinder perp < rc
                perp = np.sqrt(np.sum(np.delete(loc, k, axis=1) ** 2, axis=1))
                sel = own & (perp < rc) & (np.abs(loc[:, k]) < rmax)
                b = np.searchsorted(edges, np.abs(loc[sel, k]), side="right") - 1
                keys.append(k * n_d + b)
                values.append(e[sel])
            samples.append((float(np.linalg.norm(q0)), np.concatenate(keys),
                            np.concatenate(values)))
            from_search += int(p.found_by == "search" and p.source_node_hkl is not None)
        n_bins = min(int(self.profile_q_bins), len(samples) // min_per_bin)
        if n_bins < 1:
            return None
        qs = np.array([s_[0] for s_ in samples])
        cuts = np.quantile(qs, np.linspace(0.0, 1.0, n_bins + 1)[1:-1])
        which = np.searchsorted(cuts, qs, side="right")
        dist = np.concatenate([[0.0], 0.5 * (edges[1:] + edges[:-1])])
        raw = np.zeros((n_bins, 3, dist.size))
        q_centers = np.zeros(n_bins)
        counts = []
        for b in range(n_bins):
            members = [s_ for s_, w in zip(samples, which) if w == b]
            q_centers[b] = float(np.median([m[0] for m in members]))
            counts.append(len(members))
            key = np.concatenate([m[1] for m in members])
            val = np.concatenate([m[2] for m in members])
            order = np.argsort(key, kind="stable")
            key, val = key[order], val[order]
            bounds = np.searchsorted(key, np.arange(3 * n_d + 1))
            for k in range(3):
                med = np.full(n_d, np.nan)
                for d in range(n_d):
                    seg = val[bounds[k * n_d + d]:bounds[k * n_d + d + 1]]
                    if seg.size >= 5:
                        med[d] = float(median_1d(seg))
                raw[b, k] = _monotone_profile(dist, np.concatenate([[1.0], med]))
        profiles = np.stack([_bragg_template(dist, raw[b]) for b in range(n_bins)])
        return _BraggProfile(q_centers=q_centers, distances=dist, profiles=profiles,
                             n_peaks=tuple(counts), raw=raw, from_search=from_search)

    def _with_profile_shape(
        self, vol: HKLVolume, rec: _PeakPunch, profile: _BraggProfile,
    ) -> _PeakPunch:
        """*rec* with its profile-matched footprint as ``shape_hkl``.

        Along each of the peak's ρ̂, θ̂, φ̂ the radius is where its predicted
        tail — its excess times the profile — falls to ``profile_n_sigma`` ×
        the local noise, floored at the punch-frame (resolution) radii, capped
        at ``profile_max_radius_q``, plus ``margin``.  Unchanged where the
        frame is undefined (the origin).
        """
        frame = self._spherical_frame(vol, rec.center_hkl)
        if frame is None:
            return rec
        idx = (rec.ih, rec.ik, rec.il)
        bg = rec.local_background
        if not np.isfinite(bg):
            stats = self._window_stats(vol, idx)
            bg = stats[0] if stats is not None else float("nan")
        amp = float(rec.intensity) - float(bg)
        noise = self._window_noise(vol, idx)
        # the profile value at which the predicted tail amp·profile(d) meets the noise:
        # level = n_σ·noise / amp
        level = (float(self.profile_n_sigma) * noise / amp
                 if amp > 0 and np.isfinite(noise) and noise > 0 else np.inf)
        q_abs = float(np.linalg.norm(vol.ub_matrix @ np.asarray(rec.center_hkl)))
        floor = np.asarray(self.punch_spherical_radii or (0.097, 0.072, 0.115), float)
        reach = profile.radii(q_abs, level)
        radii = np.minimum(np.maximum(reach, floor),
                           max(float(self.profile_max_radius_q), float(floor.max())))
        radii = radii + max(0.0, float(self.margin))
        r_mat = np.column_stack(frame)
        # A_Q = R·diag(1/r²)·Rᵀ, R = [ρ̂ θ̂ φ̂], radii r in Å⁻¹; A = UBᵀ·A_Q·UB in HKL
        a_q = (r_mat / radii**2) @ r_mat.T
        ub = vol.ub_matrix
        shape = np.asarray(ub.T @ a_q @ ub, dtype=np.float64)
        return dataclasses.replace(rec, shape_hkl=0.5 * (shape + shape.T),
                                   profile_shape=True, footprint_kind="profile")

    def _with_own_width(
        self, vol: HKLVolume, rec: _PeakPunch, profile: _BraggProfile | None,
        reference: NDArray[np.float64],
    ) -> _PeakPunch:
        """*rec* punched to its own width (``punch_footprint="own"``).

        Along H, K and L the peak's line-cut FWHM (at least *reference*, the
        Bragg width) gives a Gaussian σ; the radius is where that Gaussian of
        the peak's excess falls to ``profile_n_sigma`` × the local noise, at
        least half the FWHM, capped at ``profile_max_radius_q``, plus
        ``margin`` (both in Å⁻¹, taken along each axis).  A peak whose width
        cannot be measured on every axis keeps the profile footprint.
        """
        idx = (rec.ih, rec.ik, rec.il)
        fwhm = self._line_fwhm(vol, idx, interpolate=True)
        if not np.all(np.isfinite(fwhm)):
            return self._with_profile_shape(vol, rec, profile) if profile is not None else rec
        width = np.maximum(fwhm, reference)
        bg = rec.local_background
        if not np.isfinite(bg):
            stats = self._window_stats(vol, idx)
            bg = stats[0] if stats is not None else float("nan")
        amp = float(rec.intensity) - float(bg)
        noise = self._window_noise(vol, idx)
        level = (float(self.profile_n_sigma) * noise
                 if np.isfinite(noise) and noise > 0 else np.nan)
        # Gaussian σ = FWHM / (2·√(2 ln 2)); amp·exp(−r²/2σ²) = level at r = σ·√(2·ln(amp/level)),
        # per H, K, L axis in r.l.u.
        sigma = width / (2.0 * np.sqrt(2.0 * np.log(2.0)))
        reach = (sigma * np.sqrt(2.0 * np.log(amp / level))
                 if np.isfinite(level) and amp > level else 0.5 * width)
        # |a*|, |b*|, |c*| in Å⁻¹ per r.l.u.: the cap and the margin (Å⁻¹) divided by them
        # are in r.l.u.
        q_per_rlu = np.linalg.norm(np.asarray(vol.ub_matrix, dtype=np.float64), axis=0)
        cap = float(self.profile_max_radius_q) / q_per_rlu
        radii = np.minimum(np.maximum(reach, 0.5 * width), np.maximum(cap, 0.5 * width))
        radii = radii + max(0.0, float(self.margin)) / q_per_rlu
        return dataclasses.replace(rec, shape_hkl=np.diag(1.0 / radii**2),
                                   profile_shape=True, footprint_kind="own")

    def _bragg_width(self, vol: HKLVolume, integer: list[_PeakPunch]) -> NDArray[np.float64] | None:
        """Median line-cut FWHM (r.l.u., per H/K/L axis) of the strongest
        integer peaks, at least one voxel; None when too few were found."""
        steps = np.array([
            abs(float(a[1] - a[0])) if len(a) > 1 else np.inf
            for a in (vol.h_axis, vol.k_axis, vol.l_axis)])
        strongest = sorted(integer, key=lambda r: -r.intensity)[:_WIDTH_REFERENCE_PEAKS]
        if len(strongest) < _WIDTH_REFERENCE_MIN:
            return None
        widths = np.array([self._line_fwhm(vol, (r.ih, r.ik, r.il), interpolate=True)
                           for r in strongest])
        return np.maximum(np.nan_to_num(np.nanmedian(widths, axis=0), nan=0.0), 0.5 * steps)

    def _footprints(
        self, vol: HKLVolume, peaks: list[_PeakPunch], profile: _BraggProfile | None,
        reference: NDArray[np.float64] | None = None,
    ) -> list[_PeakPunch]:
        """The final footprint of each peak, by ``punch_footprint``."""
        if self.punch_footprint == "own":
            if reference is None:
                reference = np.array([
                    abs(float(a[1] - a[0])) if len(a) > 1 else 0.0
                    for a in (vol.h_axis, vol.k_axis, vol.l_axis)])
            return [self._with_own_width(vol, p, profile, reference) for p in peaks]
        return self._profile_footprints(vol, peaks, profile)

    def _profile_footprints(
        self, vol: HKLVolume, peaks: list[_PeakPunch], profile: _BraggProfile | None,
    ) -> list[_PeakPunch]:
        if profile is None:
            return peaks
        return [self._with_profile_shape(vol, p, profile) for p in peaks]

    def enumerate_bragg(self, vol: HKLVolume) -> list[tuple[int, int, int]]:
        """Integer (h,k,l) nodes of the parent lattice within the grid extent.

        Every integer node, or with ``supercell`` the multiples of its factors.
        """
        nh, nk, nl = self.supercell

        def nodes(axis: NDArray[np.float64], n: int) -> list[int]:
            return [i for i in range(int(np.ceil(axis.min())), int(np.floor(axis.max())) + 1)
                    if i % n == 0]

        hs, ks, ls = nodes(vol.h_axis, nh), nodes(vol.k_axis, nk), nodes(vol.l_axis, nl)
        return [(h, k, l) for h in hs for k in ks for l in ls
                if (h, k, l) != (0, 0, 0)]

    def detect_peaks(self, vol: HKLVolume) -> list[tuple[int, int, int, float]]:
        """Return ``(ih, ik, il, intensity)`` peak-centre voxels to punch.

        Dispatches on ``mode``:

        - ``"integer"`` — peaks at integer (h,k,l) nodes (symmetry-based; skips
          systematic absences when ``min_intensity`` is set).
        - ``"auto"`` / ``"search"`` — any sharp peak, found as a high-tail outlier above the
          robust per-|Q|-shell diffuse level.  Catches off-integer satellites
          (e.g. small-domain / superlattice reflections) the integer mode misses.
        - ``"both"`` — the union of the two (integer centres take precedence).
        """
        return [p.as_tuple() for p in self._detect_peak_records(vol)]

    def _detect_peak_records(self, vol: HKLVolume) -> list[_PeakPunch]:
        """Internal detector dispatch returning rich punch records."""
        return self._detect(vol)[0]

    def _detect(
        self, vol: HKLVolume,
    ) -> tuple[list[_PeakPunch], float, _BraggProfile | None]:
        """Detected peaks, the intensity-scaling reference, and the learned profile.

        The reference is the median intensity of every candidate, the ones the
        ``min_significance`` gate rejected included (see
        :meth:`_scaling_reference`).  With ``punch_footprint="profile"`` the
        dataset's Bragg profile is learned from the integer peaks (see
        :meth:`_learn_profile`) and every peak carries its profile-matched
        footprint; the profile is ``None`` otherwise, or when too few bright
        peaks were found (the peaks then keep the ellipsoid footprint).

        With ``mode="both"``, a search peak at a node the node test left to the
        search (:meth:`_claim_left_nodes`) is that node's Bragg peak: the
        profile is then learned again from the node test's peaks and these,
        and every peak's footprint is taken from it.
        """
        rejected: list[float] = []
        # The own-width footprint falls back to the profile for a peak it
        # cannot measure, so it learns the profile too.
        learn = self.punch_footprint in {"profile", "own"}
        profile: _BraggProfile | None = None
        # This detection's reports only: a pass it does not run reports nothing.
        self._node_report.clear()
        self._search_report.clear()
        self._rotation_report.clear()
        if self.mode == "integer":
            peaks = self._detect_integer(vol, rejected)
            turn = self._diagnose_rotation(vol, peaks)
            if learn:
                profile = self._learn_profile(vol, peaks)
                peaks = self._footprints(vol, peaks, profile, self._bragg_width(vol, peaks))
            peaks = self._stretch(vol, peaks, turn)
        elif self.mode in {"auto", "search"}:
            peaks = self._detect_search(vol, rejected)
            self._diagnose_rotation(vol, [])
            if learn:
                profile = self._learn_profile(vol, peaks)
                peaks = self._footprints(vol, peaks, profile)
        elif self.mode == "both":
            # Sequential: punch the integer Bragg first, then search on the
            # residual.  With the strong integer peaks already masked out, the
            # per-|Q|-shell statistics are no longer inflated by them, so the
            # off-integer satellites stand out as clean outliers.
            found = self._detect_integer(vol, rejected)
            # The nodes the node test could not judge, left to the search.
            left: list[tuple[int, int, int]] = list(self._node_report.get("nodes", []))
            reference = self._bragg_width(vol, found) if learn else None
            # A turned UB, read off the node test's peaks: with rotation_aware
            # and the rotation active, the integer punches follow it before
            # the search reads their residual.
            turn = self._diagnose_rotation(vol, found)
            integer = found
            if learn:
                profile = self._learn_profile(vol, found)
                integer = self._footprints(vol, found, profile, reference)
            integer = self._stretch(vol, integer, turn)
            keep = self._punch_centers(
                vol, np.ones(vol.shape, dtype=bool), integer,
                reference=self._scaling_reference(integer, rejected))
            keep = self._symmetric_keep(vol, keep)
            residual = dataclasses.replace(vol, mask=vol.mask & keep)
            search = self._claim_left_nodes(vol, self._sharp_only(
                vol, residual, self._detect_search(residual, rejected), integer), left)
            claimed = [p for p in search if p.source_node_hkl is not None]
            if learn and claimed:
                # The search's Bragg peaks at the left nodes are Bragg peaks
                # like the node test's: the profile is learned from both.
                profile = self._learn_profile(vol, found + claimed)
                integer = self._stretch(vol, self._footprints(vol, found, profile, reference),
                                        turn)
            if learn:
                search = self._footprints(vol, search, profile, reference)
            peaks = integer + search
        else:
            raise ValueError(f"Unknown mode: {self.mode!r}")
        return peaks, self._scaling_reference(peaks, rejected), profile

    def _diagnose_rotation(self, vol: HKLVolume, peaks: list[_PeakPunch]) -> Misorientation:
        """The rotation a turned UB gives the integer peaks' centres
        (:func:`nebula3d.analysis.misorientation.diagnose`), kept in the
        rotation report.  Fitted from the node test's peaks whose centre was
        fitted and whose significance reaches
        :data:`~nebula3d.analysis.misorientation.FIT_MIN_SIGNIFICANCE`; on
        symmetrised data (``symmetry_ops``) not fitted at all."""
        from nebula3d.analysis.misorientation import FIT_MIN_SIGNIFICANCE

        at_nodes = [p for p in peaks if p.source_node_hkl is not None]
        strong = [p for p in at_nodes
                  if p.found_by == "integer" and p.centre_fitted
                  and np.isfinite(p.significance) and p.significance >= FIT_MIN_SIGNIFICANCE]
        turn = diagnose(
            vol.ub_matrix,
            np.array([p.source_node_hkl for p in strong], dtype=np.float64).reshape(-1, 3),
            np.array([p.center_hkl for p in strong], dtype=np.float64).reshape(-1, 3),
            np.array([p.significance for p in strong], dtype=np.float64),
            np.array([p.source_node_hkl for p in at_nodes], dtype=np.float64).reshape(-1, 3),
            self.voxel_edge_q(vol), symmetrised=self.symmetry_ops is not None)
        self._rotation_report.update(misorientation=turn, stretched=0, centred=0)
        return turn

    def _stretch(
        self, vol: HKLVolume, peaks: list[_PeakPunch], turn: Misorientation,
    ) -> list[_PeakPunch]:
        """*peaks* with round 1 made rotation-aware (``rotation_aware``), or
        unchanged.  Only with the rotation active, and only the integer pass's
        peaks whose predicted shift |ω × q| reaches half a voxel: each is
        punched as its footprint stretched by |ω × q| along ω × q̂, swept
        ±½(ω × q) about its centre (``stretch_hkl``,
        :data:`~nebula3d.analysis.misorientation.ROUND1_STRETCH`), and
        one whose centre was not fitted is moved to where the rotation puts
        its node (a fitted centre is the peak's measured position, and stays)."""
        from nebula3d.analysis.misorientation import ROUND1_STRETCH
        from nebula3d.analysis.tail_sweep import MIN_SHIFT_VOXELS

        if not (self.rotation_aware and turn.active):
            return peaks
        ub = np.asarray(vol.ub_matrix, dtype=np.float64)
        ub_inv = np.linalg.inv(ub)
        floor = MIN_SHIFT_VOXELS * self.voxel_edge_q(vol)
        out: list[_PeakPunch] = []
        stretched = centred = 0
        for p in peaks:
            if p.found_by != "integer" or p.source_node_hkl is None:
                out.append(p)
                continue
            node = np.asarray(p.source_node_hkl, dtype=np.float64)
            # ω × q at the node, q = UB·hkl (Å⁻¹): the shift the fitted rotation ω predicts there
            shift = turn.shift(ub @ node)
            if float(np.linalg.norm(shift)) < floor:
                out.append(p)
                continue
            # the shift in HKL: UB⁻¹·(ω × q); the punch is swept ±ROUND1_STRETCH × it
            # about the centre
            move = ub_inv @ shift
            seg = ROUND1_STRETCH * move
            stretch = (float(seg[0]), float(seg[1]), float(seg[2]))
            if p.centre_fitted:
                out.append(dataclasses.replace(p, stretch_hkl=stretch))
            else:
                c = node + move
                centre = (float(c[0]), float(c[1]), float(c[2]))
                out.append(dataclasses.replace(
                    p, center_hkl=centre, stretch_hkl=stretch,
                    ih=int(np.argmin(np.abs(vol.h_axis - centre[0]))),
                    ik=int(np.argmin(np.abs(vol.k_axis - centre[1]))),
                    il=int(np.argmin(np.abs(vol.l_axis - centre[2])))))
                centred += 1
            stretched += 1
        self._rotation_report.update(stretched=stretched, centred=centred)
        return out

    def _node_holes(
        self, vol: HKLVolume, peaks: list[_PeakPunch], reference: float | None,
    ) -> list[NodeHole]:
        """The Bragg nodes' round-1 punches, for the tail sweep."""
        r_base = self._fit_base_radii(vol)
        ref = (reference if reference is not None else self._scaling_reference(peaks)
               ) if self.intensity_scale else None
        out = []
        for p in peaks:
            if p.source_node_hkl is None:
                continue
            a, _, _ = self._final_punch(vol, p, ref, r_base)
            if a is None:
                continue
            h, k, l = p.source_node_hkl
            out.append(NodeHole(
                node=(int(h), int(k), int(l)), centre_hkl=p.center_hkl, index=(p.ih, p.ik, p.il),
                shape=a, stretch=None if p.stretch_hkl is None else np.asarray(p.stretch_hkl),
                h_guard=self._h_guard_for(p)))
        return out

    def _sweep_tails(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        peaks: list[_PeakPunch],
        reference: float | None,
        turn: Misorientation | None,
    ) -> tuple[NDArray[np.bool_], TailSweep]:
        """Round 2 (``tail_sweep``) on the round-1 *keep*, along the *turn*
        the detection diagnosed: the keep-mask with the tails added to the
        holes, and the sweep's record.  Runs
        with ``"on"`` whenever a rotation was fitted, with ``"auto"`` only
        when it is active; *keep* comes back unchanged otherwise.  On
        symmetrised data no rotation is fitted, so it never runs there."""
        setting = self.tail_sweep
        if setting == "off":
            sweep = not_run(setting, "off")
        elif turn is None or not turn.fitted:
            sweep = not_run(setting, "no_rotation" if turn is None else turn.status)
        elif setting == "auto" and not turn.active:
            sweep = not_run(setting, turn.status)
        else:
            sweep = sweep_tails(
                vol, keep, self._node_holes(vol, peaks, reference), turn.vector(),
                z_gate=float(self.min_significance) if self.min_significance is not None else 5.0,
                setting=setting, protect=self._search_protected(vol),
                h_forms=self._h_forms(vol))
        if not sweep.added.size:
            return keep, sweep
        out = keep.copy()
        out.reshape(-1)[sweep.added] = False
        return out, sweep

    def _claim_left_nodes(
        self, vol: HKLVolume, search: list[_PeakPunch],
        left: list[tuple[int, int, int]],
    ) -> list[_PeakPunch]:
        """*search* with the Bragg peaks of the nodes the node test left to the
        search pass (*left*: their background shell under the floor).

        A search peak inside the window of such a node, the box the node test
        searches about the node's nearest voxel (:meth:`_detect_half_widths`),
        is that node's Bragg peak: the brightest there takes the node as its
        ``source_node_hkl`` and keeps ``found_by="search"``.  It is then
        punched (``integer_h_guard_hkl`` included) and learned from
        (:meth:`_learn_profile`) as the node test's peaks are.  The window
        stays in the node's own cell, so the node is the one nearest the peak
        (of the parent lattice, with ``supercell``).
        """
        if not left or not search:
            return search
        axes = (vol.h_axis, vol.k_axis, vol.l_axis)
        half = self._detect_half_widths(vol)
        cell = np.asarray(self.supercell, dtype=np.float64)
        nodes = set(left)
        best: dict[tuple[int, int, int], int] = {}
        for i, p in enumerate(search):
            # nearest node of the parent lattice: n·round(hkl / n) per axis,
            # n = the supercell factors
            r = np.round(np.asarray(p.center_hkl, dtype=np.float64) / cell) * cell
            node = (int(r[0]), int(r[1]), int(r[2]))
            if node not in nodes:
                continue
            centre = [int(np.argmin(np.abs(ax - v))) for ax, v in zip(axes, node)]
            if any(abs(j - c) > w for j, c, w in zip((p.ih, p.ik, p.il), centre, half)):
                continue
            if node not in best or p.intensity > search[best[node]].intensity:
                best[node] = i
        out = list(search)
        for node, i in best.items():
            out[i] = dataclasses.replace(out[i], source_node_hkl=node)
        return out

    def _sharp_only(
        self, vol: HKLVolume, residual: HKLVolume,
        search: list[_PeakPunch], integer: list[_PeakPunch],
    ) -> list[_PeakPunch]:
        """The *search* peaks no broader than ``search_max_width_ratio`` × the
        Bragg width on every axis (see that parameter).

        The Bragg width is measured on *vol* at the strongest *integer* peaks;
        each candidate on the *residual* (the integer punches masked), so a
        nearby Bragg tail does not widen it.  An axis that cannot be measured
        does not count as broad, and a candidate on a punched node's wing is
        kept as a peak.
        """
        ratio = self.search_max_width_ratio
        if ratio is None or not search:
            return search
        steps = np.array([
            abs(float(a[1] - a[0])) if len(a) > 1 else np.inf
            for a in (vol.h_axis, vol.k_axis, vol.l_axis)])
        strongest = sorted(integer, key=lambda r: -r.intensity)[:_WIDTH_REFERENCE_PEAKS]
        if len(strongest) < _WIDTH_REFERENCE_MIN:
            self._search_report["width_reference"] = None
            return search
        widths = np.array([self._line_fwhm(vol, (r.ih, r.ik, r.il)) for r in strongest])
        reference = np.maximum(np.nan_to_num(np.nanmedian(widths, axis=0), nan=0.0), steps)
        self._search_report["width_reference"] = tuple(float(w) for w in reference)
        # The punched Bragg nodes, and how near one a wing lies (per axis).
        nodes = np.array([r.source_node_hkl for r in integer if r.source_node_hkl is not None],
                         dtype=np.float64).reshape(-1, 3)
        reach = _WING_REACH * np.asarray(self.supercell, dtype=np.float64)
        sharp = []
        for peak in search:
            centre = np.asarray(peak.center_hkl, dtype=np.float64)
            if nodes.size and bool(np.any(np.all(np.abs(nodes - centre) <= reach, axis=1))):
                sharp.append(peak)  # a Bragg wing
                continue
            w = self._line_fwhm(residual, (peak.ih, peak.ik, peak.il))
            if not bool(np.any(w > float(ratio) * reference)):  # NaN axes never broad
                sharp.append(peak)
        self._search_report["broad_kept"] = len(search) - len(sharp)
        return sharp

    @staticmethod
    def _line_fwhm(vol: HKLVolume, idx: tuple[int, int, int],
                   interpolate: bool = False) -> NDArray[np.float64]:
        """Per-axis full width at half maximum (r.l.u.) of the peak at voxel *idx*.

        Line cuts through the voxel along H, K and L, the half maximum taken
        above a straight baseline through the points ``_FWHM_REACH`` voxels
        either side, so a sharp peak on the flank of a broad maximum measures
        sharp.  NaN for an axis whose cut leaves the grid or meets a masked
        voxel at its ends, or where the voxel stands no higher than the
        baseline.  The width counts the voxels above half maximum (whole
        voxels, as the width test compares them); ``interpolate`` places the
        half-maximum crossings between voxels instead, so a peak narrower
        than the grid measures its own width rather than one voxel.
        """
        out = np.full(3, np.nan)
        n = _FWHM_REACH
        for axis, ax in enumerate((vol.h_axis, vol.k_axis, vol.l_axis)):
            c = idx[axis]
            if c - n < 0 or c + n >= len(ax):
                continue
            sl: list[int | slice] = list(idx)
            sl[axis] = slice(c - n, c + n + 1)
            line = np.asarray(vol.data[tuple(sl)], dtype=np.float64)
            ok = np.asarray(vol.mask[tuple(sl)], dtype=bool) & np.isfinite(line)
            if not (ok[0] and ok[-1] and ok[n]):
                continue
            base = 0.5 * (line[0] + line[-1])
            top = line[n]
            if not top > base:
                continue
            half = base + 0.5 * (top - base)
            lo = n
            while lo > 0 and ok[lo - 1] and line[lo - 1] > half:
                lo -= 1
            hi = n
            while hi < 2 * n and ok[hi + 1] and line[hi + 1] > half:
                hi += 1
            step = abs(float(ax[1] - ax[0]))
            if not interpolate:
                out[axis] = (hi - lo + 1) * step
                continue
            # half-maximum crossings by linear interpolation between voxels (in voxel indices):
            # left = (lo − 1) + (half − I[lo−1]) / (I[lo] − I[lo−1]),
            # right = hi + (I[hi] − half) / (I[hi] − I[hi+1]);
            # half a voxel past lo or hi where a crossing cannot be interpolated;
            # FWHM = (right − left)·step (r.l.u.)
            left = (lo - 1 + (half - line[lo - 1]) / (line[lo] - line[lo - 1])
                    if lo > 0 and ok[lo - 1] and line[lo] > line[lo - 1] else lo - 0.5)
            right = (hi + (line[hi] - half) / (line[hi] - line[hi + 1])
                     if hi < 2 * n and ok[hi + 1] and line[hi] > line[hi + 1] else hi + 0.5)
            out[axis] = (right - left) * step
        return out

    def _scaling_reference(
        self, peaks: list[_PeakPunch], rejected: list[float] | None = None,
    ) -> float:
        """Reference intensity of the cube-root punch scaling.

        ``intensity_ref`` when set; otherwise the median intensity of *peaks*
        and of the *rejected* candidates (those the significance gate dropped),
        so that adding the gate does not resize the punches it keeps.
        """
        if self.intensity_ref is not None:
            return float(self.intensity_ref)
        ints = [p.intensity for p in peaks] + list(rejected or ())
        finite = np.array([v for v in ints if np.isfinite(v)])
        return float(np.median(finite)) if finite.size else 1.0

    def _punches_incident_beam(self) -> bool:
        return self.punch_incident_beam if self.force_origin is None else bool(self.force_origin)

    def _incident_beam_center(self, vol: HKLVolume) -> tuple[int, int, int] | None:
        """Nearest valid voxel to the incident beam at (0,0,0)."""
        if not self._punches_incident_beam():
            return None
        ih = int(np.argmin(np.abs(vol.h_axis)))
        ik = int(np.argmin(np.abs(vol.k_axis)))
        il = int(np.argmin(np.abs(vol.l_axis)))
        if not (vol.mask[ih, ik, il] and np.isfinite(vol.data[ih, ik, il])):
            return None
        return ih, ik, il

    def _detect_integer(
        self, vol: HKLVolume, rejected: list[float] | None = None,
    ) -> list[_PeakPunch]:
        """Peaks at integer (h,k,l) nodes.

        With ``min_intensity`` and ``integer_n_mad`` unset every node is returned
        at its nearest voxel (legacy punch-all).  When either is set, each node is
        examined in a local window: the peak is re-centred on the window argmax
        and kept only if it clears the requested absolute, local-prominence, and
        per-|Q|-shell thresholds — extinct nodes are dropped.  With
        ``min_significance`` a kept node must also clear the noise-aware gate;
        the intensities of the nodes it rejects are appended to *rejected*.

        With ``integer_detect="significance"`` significance is the whole test:
        a node is kept when its excess over its shell background is
        significant, whatever its size in data units.  Every node is a
        candidate there, so none is appended to *rejected* (the scaling
        reference is the median of the kept peaks).

        Resolution: the shell background is the median of the measured voxels
        between 1× and 2× the resolution ellipsoid R (:meth:`_background_shell`),
        and a median needs ``_SHELL_MIN_VOXELS`` (8) of them.  The shell's
        Q-volume is (2³ − 1) = 7 times the ellipsoid's, (28π/3)·rρ·rθ·rφ, so
        8 voxels need a voxel Q-volume of (7π/6)·rρ·rθ·rφ or less: at the
        default R (0.097, 0.072, 0.115) Å⁻¹ a cubic voxel of 0.143 Å⁻¹ or less,
        about 2·r_min (:meth:`node_test_limit`).  The count is checked at each
        node, around the voxel judged, since it varies with the direction of
        Q (the ellipsoid turns with it, the grid does not) and with the mask:
        a node whose shell holds fewer is not judged.  Without the guard the
        test fell back on the window's median, which on a coarse grid passes
        the diffuse at a node: a saddle's corner stands many σ above its
        window's median (on the validation's dev crystal at 0.161 Å⁻¹ a voxel,
        96 % of the nodes held 2 to 6 shell voxels, and dozens of forbidden
        nodes were punched).  With ``mode="both"`` a node not judged is left to
        the search pass, which punches it only if it stands out of its |Q|
        shell, and then as that node's Bragg peak (:meth:`_claim_left_nodes`).
        A Bragg peak the search cannot see may remain: one below its floors,
        the lesser error, or one in a |Q| shell too thin for its statistics
        (under 20 voxels, at the box's far corners), which it does not read.
        With ``mode="integer"`` there is no search pass to
        leave it to: it is judged as before the guard, against its window's
        median, and the width test, whose shells are as thin, takes it as no
        broader than a Bragg peak.  That verdict is provisional, and the run
        log says so.  ``_node_report`` holds the counts: the nodes examined
        (a measured window), those whose shell was under the floor, and the
        grid against the limit.
        """
        nh, nk, nl = vol.shape
        data, valid = vol.data, (vol.mask & np.isfinite(vol.data))
        by_significance = self.integer_detect == "significance"
        self._node_report.clear()
        # The nodes examined (a measured window) and those whose background
        # shell holds under _SHELL_MIN_VOXELS measured voxels (the guard).
        examined = 0
        under_floor: list[tuple[int, int, int]] = []
        # mode="both": a node the test cannot judge is left to the search pass.
        leave_to_search = self.mode == "both"

        def nearest(axis: NDArray, val: int) -> int:
            return int(np.argmin(np.abs(axis - val)))

        out: list[_PeakPunch] = []
        if (not by_significance and self.min_intensity is None
                and self.integer_n_mad is None):
            for h, k, l in self.enumerate_bragg(vol):
                ih = nearest(vol.h_axis, h)
                ik = nearest(vol.k_axis, k)
                il = nearest(vol.l_axis, l)
                out.append(
                    _PeakPunch(
                        ih=ih,
                        ik=ik,
                        il=il,
                        intensity=float("nan"),
                        center_hkl=(
                            float(vol.h_axis[ih]),
                            float(vol.k_axis[ik]),
                            float(vol.l_axis[il]),
                        ),
                        source_node_hkl=(h, k, l),
                    )
                )
            return out

        shell_thr = None
        shell_bins = None
        if self.integer_n_mad is not None and not by_significance:
            shell_bins, shell_thr = self._q_shell_thresholds(
                vol,
                q_step=self.integer_q_step or self.search_q_step,
                n_mad=float(self.integer_n_mad),
                min_intensity=(
                    -np.inf if self.min_intensity is None else float(self.min_intensity)
                ),
                min_shell_size=int(self.integer_min_shell_size),
            )

        wph, wpk, wpl = self._detect_half_widths(vol)
        for h, k, l in self.enumerate_bragg(vol):
            ih, ik, il = (nearest(vol.h_axis, h), nearest(vol.k_axis, k),
                          nearest(vol.l_axis, l))
            hs, he = max(0, ih - wph), min(nh, ih + wph + 1)
            ks, ke = max(0, ik - wpk), min(nk, ik + wpk + 1)
            ls, le = max(0, il - wpl), min(nl, il + wpl + 1)
            win = data[hs:he, ks:ke, ls:le]
            wval = valid[hs:he, ks:ke, ls:le]
            if wval.sum() < 3:
                continue
            wv = np.where(wval, win, np.nan)
            peak = float(np.nanmax(wv))
            if not np.isfinite(peak):
                continue
            local_bg = float(np.nanmedian(wv))
            prom = peak - local_bg
            # re-centre on the true peak (thermal/lattice drift off the integer)
            off = np.unravel_index(int(np.nanargmax(wv)), wv.shape)
            ph = int(hs + int(off[0]))
            pk = int(ks + int(off[1]))
            pl = int(ls + int(off[2]))

            if by_significance:
                examined += 1
                # A window whose maximum is its median holds no excess at all.
                if not prom > 0:
                    continue
                # robust σ of the window: 1.4826·MAD, MAD = median |I − median| (= σ for a Gaussian)
                noise = float(np.nanmedian(np.abs(wv - local_bg))) * 1.4826
                shell = self._background_shell(vol, (ph, pk, pl))
                shell_bg = None
                if shell is not None:  # None only at the origin (no frame)
                    if shell.size >= _SHELL_MIN_VOXELS:
                        shell_bg = float(median_1d(shell))
                    else:
                        # Under the floor: the test cannot judge this node
                        # (the docstring, Resolution). Left to the search pass,
                        # or with mode="integer" judged against the window's
                        # median below, provisionally.
                        under_floor.append((h, k, l))
                        if leave_to_search:
                            continue
                z = self._peak_significance(
                    vol, (ph, pk, pl), local_bg if shell_bg is None else shell_bg, noise)
                if not z >= self._window_threshold(int(wval.sum())):
                    continue
                if (self.integer_max_shell_fraction is not None
                        and self._broader_than_bragg(vol, (ph, pk, pl), noise)):
                    continue
                out.append(self._integer_record(
                    vol, (h, k, l), (ph, pk, pl), peak, local_bg, z))
                continue

            # Relative path: small-but-sharp peak, prominent in LOCAL-MAD units.
            # Catches weak Bragg at nodes that the absolute floors miss.
            ok_rel = False
            if self.integer_local_prominence_n_mad is not None and prom > 0:
                local_mad = float(np.nanmedian(np.abs(wv - local_bg))) * 1.4826
                ok_rel = (
                    local_mad > 0
                    and prom >= self.integer_local_prominence_n_mad * local_mad
                    and prom >= self.integer_local_min_prominence
                )

            # Absolute path: clears the configured floors and per-|Q| shell threshold.
            ok_abs = True
            if self.min_intensity is not None and peak < self.min_intensity:
                ok_abs = False
            if prom < self.min_prominence:
                ok_abs = False
            if ok_abs and shell_thr is not None and shell_bins is not None:
                if peak < float(shell_thr[shell_bins[ph, pk, pl]]):
                    ok_abs = False

            if not (ok_abs or ok_rel):
                continue
            # Noise-aware gate: the peak's integrated excess must clear
            # min_significance standard errors (see _peak_significance).
            z = float("nan")
            if self.min_significance is not None:
                noise = float(np.nanmedian(np.abs(wv - local_bg))) * 1.4826
                z = self._peak_significance(vol, (ph, pk, pl), local_bg, noise)
                if z < float(self.min_significance):
                    if rejected is not None:
                        rejected.append(peak)
                    continue
            out.append(self._integer_record(
                vol, (h, k, l), (ph, pk, pl), peak, local_bg, z))
        if by_significance:
            self._node_report.update(
                examined=examined, under_floor=len(under_floor), nodes=under_floor,
                min_voxels=_SHELL_MIN_VOXELS, voxel_q=self.voxel_edge_q(vol),
                needs_q=self.node_test_limit(vol), left_to_search=leave_to_search)
        return out

    def _background_shell(
        self, vol: HKLVolume, idx: tuple[int, int, int],
    ) -> NDArray[np.float64] | None:
        """The measured voxels between 1× and 2× the resolution ellipsoid around
        voxel *idx*: the peak's own background, as in a peak-integration
        annulus, whose median the node test takes when they are
        ``_SHELL_MIN_VOXELS`` or more (see :meth:`_detect_integer`).  Their
        values, as many as the grid, the box and the mask leave; ``None`` at
        the origin, where the frame is undefined."""
        center = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                  float(vol.l_axis[idx[2]]))
        a = self._active_shape_matrix(vol, center)
        if a is None:
            return None
        steps = np.abs(np.asarray(self._steps(vol)))
        # A/4 is the ellipsoid with every radius doubled: δᵀ(A/4)δ ≤ 1 ⇔ δᵀAδ ≤ 4,
        # the shell's outer edge
        ext = self._ellipsoid_bounding_radii(a / 4.0)
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = _window_axes(vol.h_axis[sl[0]] - center[0],
                                  vol.k_axis[sl[1]] - center[1],
                                  vol.l_axis[sl[2]] - center[2])
        quad = (a[0, 0] * hh * hh + a[1, 1] * kk * kk + a[2, 2] * ll * ll
                + 2.0 * a[0, 1] * hh * kk + 2.0 * a[0, 2] * hh * ll
                + 2.0 * a[1, 2] * kk * ll)
        win = vol.data[sl]
        # the shell: 1 < δᵀAδ ≤ 4, between 1× and 2× the resolution ellipsoid
        shell = (quad > 1.0) & (quad <= 4.0) & vol.mask[sl] & np.isfinite(win)
        return np.asarray(win[shell], dtype=np.float64)

    @staticmethod
    def voxel_edge_q(vol: HKLVolume) -> float:
        """A voxel's size in Å⁻¹: the edge of a cube of its Q-volume,
        ∛(|det UB|·ΔH·ΔK·ΔL), the step itself on a cubic grid.  What counts
        when voxels are counted in a Q-volume, as the node test's background
        shell counts them (:meth:`node_test_limit`)."""
        steps = np.abs(np.asarray(BraggRemover._steps(vol), dtype=np.float64))
        det = abs(float(np.linalg.det(np.asarray(vol.ub_matrix, dtype=np.float64))))
        return float((det * float(np.prod(steps))) ** (1.0 / 3.0))

    def node_test_limit(self, vol: HKLVolume) -> float:
        """The largest voxel (Å⁻¹, :meth:`voxel_edge_q`) whose grid gives the
        node test's background shell ``_SHELL_MIN_VOXELS`` voxels, on average
        over the directions of Q.

        The shell runs from 1× to 2× the resolution ellipsoid R (the punch
        frame's, :meth:`_active_shape_matrix`): (2³ − 1) times R's Q-volume
        V_R, which is (4π/3)·rρ·rθ·rφ in the spherical frame.  It holds
        ``_SHELL_MIN_VOXELS`` voxels when a voxel's Q-volume is at most
        7·V_R / ``_SHELL_MIN_VOXELS``: (7π/6)·rρ·rθ·rφ for 8, so a cubic
        voxel of 0.143 Å⁻¹ at the default R (0.097, 0.072, 0.115) Å⁻¹, about
        2·r_min.  V_R is the same at every node (R turns with Q, its volume
        does not); the count about a node varies with the direction, a few
        voxels either way near the limit, which the test checks at each node
        (:meth:`_detect_integer`).
        """
        a = self._active_shape_matrix(vol, (1.0, 0.0, 0.0))
        if a is None:  # never off the origin: the frame is defined at (1, 0, 0)
            raise ValueError("the punch ellipsoid is undefined for this UB matrix")
        det_ub = abs(float(np.linalg.det(np.asarray(vol.ub_matrix, dtype=np.float64))))
        # R's Q-volume: (4π/3)/√det A in H, K, L, times |det UB| into Q.
        v_r = 4.0 / 3.0 * np.pi * det_ub / float(np.sqrt(np.linalg.det(a)))
        return float(((2.0 ** 3 - 1.0) * v_r / _SHELL_MIN_VOXELS) ** (1.0 / 3.0))

    def _broader_than_bragg(
        self, vol: HKLVolume, idx: tuple[int, int, int], noise: float,
    ) -> bool:
        """Whether the excess at voxel *idx* is resolvably broader than a Bragg peak.

        Against the median of a far shell (3×–4× the resolution ellipsoid), the
        fraction of the core's excess (the gate's aperture) that the 1×–2×
        shell still holds: a resolution-limited peak has fallen off there, a
        maximum a few times wider has not.  True when that fraction exceeds
        ``integer_max_shell_fraction`` by more than two standard errors, so a
        weak peak, whose fraction is poorly measured, is not judged broad on
        noise.  ``noise`` stands in for ``sigma`` where the volume has none.
        False when a shell is (nearly) unmeasured or there is no core excess.
        """
        center = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                  float(vol.l_axis[idx[2]]))
        a = self._active_shape_matrix(vol, center)
        if a is None:
            return False
        steps = np.abs(np.asarray(self._steps(vol)))
        # A/16: every radius × 4 (δᵀAδ ≤ 16), the far shell's outer edge
        ext = self._ellipsoid_bounding_radii(a / 16.0)
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = _window_axes(vol.h_axis[sl[0]] - center[0],
                                  vol.k_axis[sl[1]] - center[1],
                                  vol.l_axis[sl[2]] - center[2])
        quad = (a[0, 0] * hh * hh + a[1, 1] * kk * kk + a[2, 2] * ll * ll
                + 2.0 * a[0, 1] * hh * kk + 2.0 * a[0, 2] * hh * ll
                + 2.0 * a[1, 2] * kk * ll)
        win = vol.data[sl].astype(np.float64)
        ok = vol.mask[sl] & np.isfinite(win)
        sig = vol.sigma[sl].astype(np.float64)
        usable = np.isfinite(sig) & (sig > 0)
        sig = np.where(usable, sig, noise if np.isfinite(noise) else 0.0)
        aperture = max(float(self.significance_aperture), 1e-6)
        # core: δᵀAδ ≤ aperture² (the ellipsoid scaled by the aperture); a shell: lo² < δᵀAδ ≤ hi²
        core = ok & (quad <= aperture * aperture)
        loc = (idx[0] - sl[0].start, idx[1] - sl[1].start, idx[2] - sl[2].start)
        core[loc] = ok[loc]

        def shell(lo: float, hi: float) -> tuple[float, float] | None:
            m = ok & (quad > lo * lo) & (quad <= hi * hi)
            n = int(m.sum())
            if n < _SHELL_MIN_VOXELS:
                return None
            # Standard error of a median: √(π/2) σ/√n.
            return (float(median_1d(win[m])),
                    1.2533 * float(median_1d(sig[m])) / np.sqrt(n))

        near, far = shell(1.0, 2.0), shell(3.0, 4.0)
        n_core = int(core.sum())
        if near is None or far is None or n_core == 0:
            return False
        # c = the core's mean, with standard error √(Σσ²) / n
        c = float(win[core].mean())
        c_err = float(np.sqrt(np.sum(sig[core] ** 2))) / n_core
        excess = c - far[0]
        if not excess > 0:
            return False
        # frac = (near − far) / (c − far): the share of the core's excess that the 1×–2×
        # shell still holds
        frac = (near[0] - far[0]) / excess
        # its standard error, by propagation of the three errors:
        # σ_frac² = [σ_near² + ((1 − frac)·σ_far)² + (frac·σ_c)²] / (c − far)²
        err = float(np.sqrt(near[1] ** 2 + (far[1] * (1.0 - frac)) ** 2
                            + (frac * c_err) ** 2)) / excess
        return bool(frac - float(self.integer_max_shell_fraction) > 2.0 * err)  # type: ignore[arg-type]

    def _window_threshold(self, n_voxels: int) -> float:
        """``min_significance`` corrected for picking the brightest of
        *n_voxels*: the z whose one-sided tail is ``min_significance``'s
        divided by *n_voxels* (≈ 5.9 for 5σ and 125 voxels, 6.0 for 343).
        Without it a noise spike on a broad diffuse maximum, the brightest of
        a few hundred voxels, passes a 5σ test now and then."""
        from scipy.special import ndtr, ndtri

        z0 = float(self.min_significance)  # type: ignore[arg-type]
        # z = −Φ⁻¹(Φ(−z₀) / n): Φ = the standard normal CDF, z₀ = min_significance, n = n_voxels
        return float(-ndtri(ndtr(-z0) / max(int(n_voxels), 1)))

    def _integer_record(
        self,
        vol: HKLVolume,
        node: tuple[int, int, int],
        idx: tuple[int, int, int],
        peak: float,
        local_bg: float,
        z: float,
    ) -> _PeakPunch:
        """The punch record of an accepted integer-node peak at voxel *idx*,
        with its fitted centre and shape when those are optimised."""
        ph, pk, pl = idx
        center_hkl = (
            float(vol.h_axis[ph]),
            float(vol.k_axis[pk]),
            float(vol.l_axis[pl]),
        )
        shape_hkl = None
        fitted = False
        if self.integer_optimize_position or self.integer_optimize_shape:
            voxel = center_hkl
            center_hkl, shape_hkl = self._fit_integer_peak(vol, idx, local_bg)
            # The fit returns the voxel's own centre when it cannot measure the peak.
            fitted = center_hkl != voxel
            ph = int(np.argmin(np.abs(vol.h_axis - center_hkl[0])))
            pk = int(np.argmin(np.abs(vol.k_axis - center_hkl[1])))
            pl = int(np.argmin(np.abs(vol.l_axis - center_hkl[2])))
        return _PeakPunch(
            ih=ph, ik=pk, il=pl, intensity=peak,
            center_hkl=center_hkl, shape_hkl=shape_hkl,
            source_node_hkl=node, local_background=local_bg,
            significance=z, centre_fitted=fitted,
        )

    def _fit_integer_peak(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        local_bg: float,
    ) -> tuple[tuple[float, float, float], NDArray[np.float64] | None]:
        """Fit an integer-node peak's centre and tilted punch ellipsoid in Q.

        ``idx`` is the peak's brightest voxel.  The core moments are taken in a
        window ``max_radius_scale``× the resolution ellipsoid (see
        :meth:`_core_moments`), and the shape is built in Q, floored at the
        resolution ellipsoid at the fitted centre (see
        :meth:`_shape_from_q_covariance`).  Returns ``(center, shape)``;
        ``shape`` is ``None`` unless ``integer_optimize_shape``, and the centre
        is the voxel's when the peak cannot be measured.
        """
        voxel_hkl = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                     float(vol.l_axis[idx[2]]))
        a_voxel = self._active_shape_matrix(vol, voxel_hkl)
        if a_voxel is None:
            return voxel_hkl, None
        window = self._window_around(
            vol, idx, self._fit_ceiling(np.linalg.inv(a_voxel)))
        moments = self._core_moments(vol, idx, local_bg, window)
        if moments is None:
            return voxel_hkl, None
        mean, cov = moments
        center = (float(mean[0]), float(mean[1]), float(mean[2]))
        if not self.integer_optimize_shape:
            return center, None
        a_floor = self._active_shape_matrix(vol, center)
        if a_floor is None:
            return center, None
        floor = np.linalg.inv(a_floor)
        shape = self._shape_from_q_covariance(
            vol, cov, floor, self._fit_ceiling(floor),
            constrain=not self.integer_fit_unconstrained)
        return center, shape

    @staticmethod
    def _q_shell_thresholds(
        vol: HKLVolume,
        q_step: float,
        n_mad: float,
        min_intensity: float,
        min_shell_size: int = 20,
    ) -> tuple[NDArray[np.int32], NDArray[np.float64]]:
        """Robust per-|Q|-shell high-tail threshold arrays ``(bin_idx, thr)``."""
        bin_idx, med, scale, _ = BraggRemover._q_shell_stats(
            vol, q_step, min_shell_size)
        # per-shell threshold: median + n_mad·scale (scale = 1.4826·MAD), never below min_intensity
        thr = np.where(np.isfinite(med), med + n_mad * scale, np.inf)
        return bin_idx, np.maximum(thr, min_intensity)

    @staticmethod
    def _diffuse_scatter(scale: NDArray[np.float64], count: NDArray[np.int64]) -> float:
        """The diffuse scatter: the per-shell robust scatters' median, each shell
        weighted by its voxel count.  NaN when no shell was measured."""
        ok = np.isfinite(scale) & (count > 0)
        if not ok.any():
            return float("nan")
        s, w = scale[ok], count[ok].astype(np.float64)
        # weighted median: the smallest scatter at which the cumulative voxel count
        # reaches half the total
        order = np.argsort(s, kind="stable")
        cum = np.cumsum(w[order])
        return float(s[order][int(np.searchsorted(cum, 0.5 * cum[-1]))])

    @staticmethod
    def _q_shell_stats(
        vol: HKLVolume,
        q_step: float,
        min_shell_size: int = 20,
    ) -> tuple[NDArray[np.int32], NDArray[np.float64], NDArray[np.float64],
               NDArray[np.int64]]:
        """Per-|Q|-shell robust level and scatter of the valid voxels.

        Returns ``(bin_idx, median, scale, count)``: each voxel's shell index,
        and per shell the median, the robust scatter 1.4826·MAD (the standard
        deviation where the MAD is zero) and the voxel count.  Shells with
        fewer than *min_shell_size* voxels have a NaN median and scale.
        """
        valid = vol.mask & np.isfinite(vol.data)
        if not valid.any():
            return (np.zeros(vol.shape, dtype=np.int32), np.full(1, np.nan),
                    np.full(1, np.nan), np.zeros(1, dtype=np.int64))
        qs = float(q_step)
        # |Q| one H-slab at a time, for the valid range and then the bins: the
        # full float64 |Q| grid and its digitize/clip temporaries (~5 volumes
        # in all, the punch's peak in the browser's WASM heap) are never
        # resident.  Elementwise arithmetic and exact min/max, so the edges
        # and bins are identical to the whole-volume form.
        q_lo, q_hi = np.inf, -np.inf
        for lo in range(0, vol.shape[0], 16):
            v = valid[lo:lo + 16]
            if v.any():
                qv = q_magnitude_from_axes(vol.h_axis[lo:lo + 16], vol.k_axis,
                                           vol.l_axis, vol.ub_matrix)[v]
                q_lo, q_hi = min(q_lo, float(qv.min())), max(q_hi, float(qv.max()))
        edges = np.arange(q_lo, q_hi + qs, qs)
        nb = max(len(edges) - 1, 1)
        # int32 indices: the shell count is tiny, and the full-volume index
        # array is half the size of numpy's default int64.
        bin_idx = q_bin_indices(vol.h_axis, vol.k_axis, vol.l_axis,
                                vol.ub_matrix, edges)
        bin_idx -= 1
        np.clip(bin_idx, 0, nb - 1, out=bin_idx)

        # Per-shell robust threshold (median + n·MAD), computed once over the
        # sorted valid voxels so it is O(N log N), not O(N · n_bins).  Prompt
        # frees: each flattened array covers most of the volume, so dropping
        # each as soon as it is consumed keeps the peak low.
        flat_b = bin_idx[valid]
        # np.argsort(flat_b, kind="stable"): natively by radix (the same order);
        # low-memory mode (the browser) keeps numpy's sort, whose scratch is smaller
        order = (np.argsort(flat_b, kind="stable") if current_policy().lean_memory
                 else stable_argsort_small(flat_b))
        sb = flat_b[order]
        del flat_b
        sI = vol.data[valid][order]
        del order
        bounds = np.searchsorted(sb, np.arange(nb + 1))
        del sb
        meds = np.full(nb, np.nan)
        scales = np.full(nb, np.nan)
        counts = np.diff(bounds).astype(np.int64)
        for b in range(nb):
            # Threshold arithmetic in float64 regardless of storage precision
            # (astype is a no-op on float64 input): a float32 median/MAD would
            # shift the discrete peak-candidate set.
            seg = sI[bounds[b]:bounds[b + 1]].astype(np.float64, copy=False)
            if seg.size < min_shell_size:
                continue
            med = float(np.median(seg))
            mad = float(np.median(np.abs(seg - med)))
            meds[b] = med
            scales[b] = 1.4826 * mad if mad > 0 else (float(np.std(seg)) or 1.0)
        return bin_idx, meds, scales, counts

    def _detect_search(
        self, vol: HKLVolume, rejected: list[float] | None = None,
    ) -> list[_PeakPunch]:
        """Peaks found as sharp |Q|-shell outliers (mode-agnostic to hkl).

        Reuses the ring-removal insight: at a given |Q| the diffuse is the bulk
        and any Bragg / satellite reflection is a sharp high-tail outlier.  For
        each |Q| shell (width ``search_q_step``) the robust level (median) and
        scale (MAD) are measured over the valid voxels; a voxel is a peak
        candidate when it exceeds ``median + search_n_mad · 1.4826·MAD`` (and the
        floors, see ``search_floor_unit``).  Candidates are grouped into
        connected components and each component's brightest voxel is returned
        as a peak centre — so the shared ellipsoid punch removes the whole
        peak, not just its hottest voxel.
        """
        from scipy import ndimage

        self._search_report.clear()
        measured = vol.mask & np.isfinite(vol.data)
        protected = self._search_protected(vol)
        valid = measured if protected is None else measured & ~protected
        if not valid.any():
            return []
        bin_idx, med, scale, count = self._q_shell_stats(vol, self.search_q_step)
        # The floors in data units: as given, or as multiples of the diffuse
        # scatter (``search_floor_unit="scatter"``).
        unit = 1.0
        if self.search_floor_unit == "scatter":
            scatter = self._diffuse_scatter(scale, count)
            unit = scatter if np.isfinite(scatter) else 0.0
            self._search_report["diffuse_scatter"] = unit
        min_intensity = float(self.search_min_intensity) * unit
        min_prominence = float(self.search_min_prominence) * unit
        self._search_report["min_intensity"] = min_intensity
        self._search_report["min_prominence"] = min_prominence
        thr = np.maximum(
            np.where(np.isfinite(med), med + float(self.search_n_mad) * scale, np.inf),
            min_intensity)
        del med, scale, count

        # Slab-wise compare: elementwise (bit-identical to the whole-volume
        # form) and never materialises the full-volume thr[bin_idx] lookup.
        cand = np.empty(vol.shape, dtype=bool)
        for lo in range(0, vol.shape[0], 16):
            hi = min(vol.shape[0], lo + 16)
            cand[lo:hi] = valid[lo:hi] & (vol.data[lo:hi] > thr[bin_idx[lo:hi]])
        del bin_idx  # full-volume index array no longer needed
        if not cand.any():
            return []
        # One centre per peak *summit*: a candidate voxel that is a local maximum
        # (≥ its 3×3×3 neighbours).  This catches every peak even when several are
        # joined into one above-threshold blob (taking a single max per connected
        # component would miss all but the brightest — e.g. satellites at the
        # measured-volume edge that touch a residual arc).  The neighbours are
        # every measured voxel, protected ones included: a voxel beside a
        # brighter protected peak is that peak's flank, not a peak of its own.
        scored = np.where(measured, vol.data, -np.inf)
        del measured
        local_max = ndimage.maximum_filter(scored, size=3, mode="nearest")
        peaks = np.argwhere(cand & (scored >= local_max))
        del scored, local_max, cand  # free the full-volume temporaries
        if min_prominence > 0 and peaks.size:
            keep_peak = []
            nh, nk, nl = vol.shape
            for ih, ik, il in peaks:
                hs, he = max(0, ih - 1), min(nh, ih + 2)
                ks, ke = max(0, ik - 1), min(nk, ik + 2)
                ls, le = max(0, il - 1), min(nl, il + 2)
                w = vol.data[hs:he, ks:ke, ls:le]
                m = valid[hs:he, ks:ke, ls:le]
                if int(m.sum()) < 3:
                    keep_peak.append(False)
                    continue
                local_bg = float(median_1d(w[m]))
                keep_peak.append(
                    float(vol.data[ih, ik, il]) - local_bg >= min_prominence
                )
            peaks = peaks[np.asarray(keep_peak, dtype=bool)]
        out = []
        for ih, ik, il in peaks:
            idx = (int(ih), int(ik), int(il))
            bg = z = float("nan")
            if self.min_significance is not None:
                stats = self._window_stats(vol, idx)
                if stats is None:
                    continue
                bg, noise = stats
                z = self._peak_significance(vol, idx, bg, noise)
                if z < float(self.min_significance):
                    if rejected is not None:
                        rejected.append(float(vol.data[idx]))
                    continue
            out.append(_PeakPunch(
                ih=idx[0],
                ik=idx[1],
                il=idx[2],
                intensity=float(vol.data[idx]),
                center_hkl=(
                    float(vol.h_axis[idx[0]]),
                    float(vol.k_axis[idx[1]]),
                    float(vol.l_axis[idx[2]]),
                ),
                local_background=bg,
                significance=z,
                found_by="search",
            ))
        return out

    def _search_excluded_h_mask(self, vol: HKLVolume) -> NDArray[np.bool_]:
        """Return True for voxels the legacy H planes protect from the search.

        Two complementary mechanisms (combined), both using
        ``search_exclude_h_half_width``:
        - ``search_exclude_h_centers``: explicit H-plane centres.
        - ``search_exclude_h_fractions``: fractional parts mod 1 protected
          periodically across the whole range — e.g. ``(1/3, 2/3)`` shields
          every integer±1/3 plane.

        With ``symmetry_ops`` the planes equivalent to them are protected too.
        The planes are :func:`nebula3d.modulation.h_planes`, read through the
        module's one predicate.  The mask broadcasts to the volume's shape.
        """
        planes = h_planes(centres=self.search_exclude_h_centers,
                          fractions=self.search_exclude_h_fractions,
                          half_width=self.search_exclude_h_half_width,
                          symmetry=self._grid_symmetry(vol))
        if not planes:
            return np.zeros(vol.shape, dtype=bool)
        return protected_mask(planes, vol)

    def _search_protected(self, vol: HKLVolume) -> NDArray[np.bool_] | None:
        """The voxels the search leaves alone (:meth:`_search_excluded_mask`) as
        a view of the volume's shape, or None when nothing is protected; cached
        per grid, for the search and the punch of its peaks."""
        key = tuple((a.size, float(a[0]), float(a[-1]))
                    for a in (vol.h_axis, vol.k_axis, vol.l_axis))
        if key not in self._protected_cache:
            mask = self._search_excluded_mask(vol)
            self._protected_cache[key] = (np.broadcast_to(mask, vol.shape) if mask.any()
                                          else None)
        return self._protected_cache[key]

    def _search_excluded_mask(self, vol: HKLVolume) -> NDArray[np.bool_]:
        """Every voxel the search leaves alone: the legacy H planes
        (:meth:`_search_excluded_h_mask`) and the positions of the declared
        modulation (``search_protect``).  Broadcasts to the volume's shape."""
        out = self._search_excluded_h_mask(vol)
        if self.search_protect is not None:
            out = out | self.search_protect.mask(vol, self._grid_symmetry(vol), self.supercell)
        return out

    def _scale_factor(self, peak: float, ref: float) -> float:
        if not self.intensity_scale or not np.isfinite(peak) or ref <= 0:
            return 1.0
        # radius multiplier: (I / I_ref)^⅓ clipped to [1, max_radius_scale]
        return float(np.clip((peak / ref) ** (1.0 / 3.0), 1.0, self.max_radius_scale))

    def detect(self, vol: HKLVolume) -> Detection:
        """The punch's first step alone: the peaks it would punch, and what
        the detection reported (see :class:`Detection`)."""
        peaks, reference, footprint = self._detect(vol)
        rotation = self._rotation_report
        return Detection(
            peaks=peaks, reference=reference, footprint=footprint,
            node_report=dict(self._node_report), search_report=dict(self._search_report),
            turn=rotation.get("misorientation"),
            stretched=int(rotation.get("stretched", 0)),
            centred=int(rotation.get("centred", 0)))

    def punch(self, vol: HKLVolume, log: PunchLog | None = None) -> PunchResult:
        """The punch: its steps, written here once, and what each found.

        Detect the peaks; punch their centres; punch the direct beam; with
        ``symmetry_ops``, share every punch across its symmetry orbit; then
        round 2, the tail sweep (``tail_sweep``). *log* (:class:`PunchLog`)
        hears of each step as it ends. The punch is built on local windows
        around each detected peak, so the cost is ``n_peaks × small_window``
        rather than ``n_peaks × whole_volume``.
        """
        log = log if log is not None else PunchLog()
        found = self.detect(vol)
        log.detected(found)
        # No search peak's footprint takes a voxel its search left alone.
        keep = self._punch_centers(
            vol, np.ones(vol.shape, dtype=bool), found.peaks, reference=found.reference,
            protect=self._search_protected(vol))
        keep = self._punch_incident_beam(vol, keep)
        shared = None
        if self.symmetry_ops is not None:
            before = int((vol.mask & ~keep).sum())
            keep = self._symmetric_keep(vol, keep)
            shared = int((vol.mask & ~keep).sum()) - before
        log.round1(found, shared)
        # Round 2: the tails a turned UB leaves (tail_sweep); never on
        # symmetrised data, so the orbit sharing above is not undone.
        round1 = keep
        keep, sweep = self._sweep_tails(vol, keep, found.peaks, found.reference, found.turn)
        log.swept(sweep)
        return PunchResult(keep=keep, round1=round1, found=found, shared=shared, sweep=sweep,
                           profile_inputs=ProfileInputs.of(self, vol))

    def build_mask(self, vol: HKLVolume) -> NDArray[np.bool_]:
        """Return a keep-mask (True = valid, False = punched Bragg voxel):
        the keep-mask of :meth:`punch`."""
        return self.punch(vol).keep

    def _punch_centers(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        peaks: list[_PeakPunch],
        *,
        reference: float | None = None,
        protect: NDArray[np.bool_] | None = None,
    ) -> NDArray[np.bool_]:
        """Punch an anisotropic, intensity-scaled ellipsoid at each peak centre,
        in place on *keep* (local windows only).

        *reference* is the intensity-scaling reference (:meth:`_detect` returns
        it); ``None`` takes it from *peaks* alone.  *protect* (the volume's
        shape, :meth:`_search_protected`) is what no search peak's footprint
        takes; the integer pass's peaks are punched whole.
        """
        # The Q ellipsoid's HKL bounding box: the fallback where the punch
        # frame is undefined (a peak at the origin).
        r_base = self._fit_base_radii(vol)

        ref = (reference if reference is not None else self._scaling_reference(peaks)
               ) if self.intensity_scale else None
        # The H forms the guard applies to: the group's, the same at every peak.
        h_forms = self._h_forms(vol)

        for peak_rec in peaks:
            a, radii, phi_tail = self._final_punch(vol, peak_rec, ref, r_base)
            self._punch_one(
                vol, keep, (peak_rec.ih, peak_rec.ik, peak_rec.il), radii, phi_tail,
                center_hkl=peak_rec.center_hkl,
                h_guard=self._h_guard_for(peak_rec), shape_matrix=a,
                protect=protect if peak_rec.found_by == "search" else None,
                stretch_hkl=peak_rec.stretch_hkl, h_forms=h_forms)
        return keep

    def _final_punch(
        self,
        vol: HKLVolume,
        peak_rec: _PeakPunch,
        ref: float | None,
        r_base: tuple[float, float, float],
    ) -> tuple[NDArray[np.float64] | None, tuple[float, float, float], float]:
        """A peak's punch as :meth:`_punch_centers` makes it: its shape matrix
        (``None`` for the axis-aligned fallback), the HKL half-extents of its
        window, and the φ-tail of the fallback.  *ref* is the intensity
        scaling's reference (``None`` without scaling), *r_base* the base
        ellipsoid's HKL bounding box (:meth:`_fit_base_radii`)."""
        s = self._scale_factor(peak_rec.intensity, ref if ref is not None else 1.0)

        # (1) Profile-matched footprint (final as recorded), or the
        #     covariance fit (either frame): tilted ellipsoid with the
        #     φ-tail and margin folded into the matrix.
        if peak_rec.shape_hkl is not None:
            # the covariance fit's A / s²: every radius × s (the intensity scaling), and its
            # φ-tail (r.l.u.) × s too; a profile footprint is punched as recorded
            a = peak_rec.shape_hkl if peak_rec.profile_shape else self._inflate_for_frame(
                vol,
                self._fold_phi_tail(
                    vol, peak_rec.shape_hkl / (s * s), peak_rec.center_hkl,
                    max(0.0, float(self.phi_tail_hkl)) * s),
                self.margin)
            return a, self._ellipsoid_bounding_radii(a), 0.0

        # (2) No per-peak fit (search peaks, shape fit off, peaks too weak
        #     to measure): the base ellipsoid + Q-space margin + folded
        #     φ-tail.  ``_active_shape_matrix`` is per-peak in the spherical
        #     frame.
        _a = self._active_shape_matrix(
            vol, peak_rec.center_hkl, scale=s, margin_q=self.margin)
        if _a is not None:  # None only when the frame is undefined (origin)
            a = self._fold_phi_tail(
                vol, _a, peak_rec.center_hkl,
                max(0.0, float(self.phi_tail_hkl)) * s)
            return a, self._ellipsoid_bounding_radii(a), 0.0

        # (3) Frame undefined (origin): the base's HKL bounding box,
        #     axis-aligned, with the union φ-tail.
        rh_base, rk_base, rl_base = r_base
        mh, mk, ml = self._axis_hkl_margins_from_q_margin(vol, self.margin)
        radii = (
            rh_base * s + mh,
            rk_base * s + mk,
            rl_base * s + ml,
        )
        return None, radii, max(0.0, float(self.phi_tail_hkl)) * s

    def _incident_beam_base_shape(
        self, vol: HKLVolume
    ) -> NDArray[np.float64] | None:
        """HKL shape matrix of the fixed direct-beam punch (the fit floor)."""
        if self.incident_beam_q_radii is not None:
            radii_q = tuple(
                max(0.0, float(r) + max(0.0, float(self.incident_beam_q_margin)))
                for r in self.incident_beam_q_radii
            )
            if min(radii_q) <= 0:
                return None
            return self._shape_matrix_from_q_radii(vol, radii_q)  # type: ignore[arg-type]
        if self.incident_beam_ellipsoid_radii_hkl is not None:
            radii = tuple(max(0.0, float(r)) for r in self.incident_beam_ellipsoid_radii_hkl)
        elif self.incident_beam_sphere_radius_hkl is not None:
            r = max(0.0, float(self.incident_beam_sphere_radius_hkl))
            radii = (r, r, r)
        elif self.incident_beam_radii is None:
            m = self.incident_beam_margin
            radii = tuple(2.0 * r + m for r in self._fit_base_radii(vol))
        else:
            radii = tuple(float(r) + self.incident_beam_margin
                          for r in self.incident_beam_radii)
        if min(radii) <= 0:
            return None
        return np.diag([1.0 / (r * r) for r in radii])

    def _fit_incident_beam_shape(
        self, vol: HKLVolume
    ) -> NDArray[np.float64] | None:
        """Fit a tilted covariance ellipsoid to the direct-beam remnant.

        Returns an origin-centred HKL shape matrix ``A`` (``δᵀAδ ≤ 1``) built in
        Q from the core's second moments about the origin (see
        :meth:`_core_moments`, :meth:`_shape_from_q_covariance`).  It contains
        the fixed direct-beam punch and lies inside ``max_radius_scale``× it.
        ``None`` when the origin is unusable, so the caller falls back to the
        fixed punch.
        """
        center = self._incident_beam_center(vol)
        if center is None:
            return None
        base = self._incident_beam_base_shape(vol)
        if base is None:
            return None
        floor = np.linalg.inv(base)
        # radius matrix × max_radius_scale²: every radius × max_radius_scale
        ceiling = floor * float(self.max_radius_scale) ** 2
        window = self._window_around(vol, center, ceiling)
        sh, sk, sl = window
        win = vol.data[sh, sk, sl]
        valid = vol.mask[sh, sk, sl] & np.isfinite(win)
        if int(valid.sum()) < 6:
            return None
        local_bg = float(np.median(win[valid]))
        # The remnant's brightest voxel near the origin anchors the core.
        loc = np.unravel_index(int(np.argmax(np.where(valid, win, -np.inf))),
                               win.shape)
        idx = (sh.start + int(loc[0]), sk.start + int(loc[1]),
               sl.start + int(loc[2]))
        moments = self._core_moments(vol, idx, local_bg, window,
                                     about=(0.0, 0.0, 0.0))
        if moments is None:
            return None
        shape = self._shape_from_q_covariance(vol, moments[1], floor, ceiling)
        tail = max(0.0, float(self.incident_beam_phi_tail_hkl))
        if tail > 0:
            shape = self._fold_phi_tail(vol, shape, (0.0, 0.0, 0.0), tail)
        return shape

    def _punch_incident_beam(self, vol: HKLVolume, keep: NDArray[np.bool_]) -> NDArray[np.bool_]:
        if not self._punches_incident_beam():
            return keep
        if self.incident_beam_fit_covariance:
            shape = self._fit_incident_beam_shape(vol)
            if shape is not None:
                return self._punch_origin_shape_matrix(vol, keep, shape)
            # fit unavailable (masked origin / no excess) → fixed-radii fallback
        if self.incident_beam_q_radii is not None:
            radii_q = tuple(
                max(0.0, float(r) + max(0.0, float(self.incident_beam_q_margin)))
                for r in self.incident_beam_q_radii
            )
            if min(radii_q) <= 0:
                return keep
            shape = self._shape_matrix_from_q_radii(vol, radii_q)  # type: ignore[arg-type]
            return self._punch_origin_shape_matrix(vol, keep, shape)
        if self.incident_beam_ellipsoid_radii_hkl is not None:
            rh, rk, rl = (max(0.0, float(r))
                          for r in self.incident_beam_ellipsoid_radii_hkl)
            return self._punch_origin_ellipsoid(vol, keep, rh, rk, rl)
        if self.incident_beam_sphere_radius_hkl is not None:
            r = max(0.0, float(self.incident_beam_sphere_radius_hkl))
            return self._punch_origin_ellipsoid(vol, keep, r, r, r)
        center = self._incident_beam_center(vol)
        if center is None:
            return keep
        if self.incident_beam_radii is None:
            rh, rk, rl = self._fit_base_radii(vol)
            radii = (
                2.0 * rh + self.incident_beam_margin,
                2.0 * rk + self.incident_beam_margin,
                2.0 * rl + self.incident_beam_margin,
            )
        else:
            rh, rk, rl = (
                float(r) + self.incident_beam_margin for r in self.incident_beam_radii
            )
            radii = (rh, rk, rl)
        return self._punch_one(
            vol, keep, center, radii,
            max(0.0, float(self.incident_beam_phi_tail_hkl)),
        )

    def _punch_origin_shape_matrix(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        shape_matrix: NDArray[np.float64],
    ) -> NDArray[np.bool_]:
        """Punch an origin-centred ellipsoid described by ``δhklᵀAδhkl ≤ 1``."""
        ih = int(np.argmin(np.abs(vol.h_axis)))
        ik = int(np.argmin(np.abs(vol.k_axis)))
        il = int(np.argmin(np.abs(vol.l_axis)))
        radii = self._ellipsoid_bounding_radii(shape_matrix)
        return self._punch_one(
            vol,
            keep,
            (ih, ik, il),
            radii,
            0.0,
            center_hkl=(0.0, 0.0, 0.0),
            shape_matrix=shape_matrix,
        )

    def _punch_origin_ellipsoid(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        rh: float,
        rk: float,
        rl: float,
    ) -> NDArray[np.bool_]:
        """Punch an anisotropic HKL ellipsoid centred exactly at the origin."""
        if rh <= 0 or rk <= 0 or rl <= 0:
            return keep
        dh, dk, dl = self._steps(vol)
        nh, nk, nl = vol.shape
        ih = int(np.argmin(np.abs(vol.h_axis)))
        ik = int(np.argmin(np.abs(vol.k_axis)))
        il = int(np.argmin(np.abs(vol.l_axis)))
        wh = int(np.ceil(rh / abs(dh)))
        wk = int(np.ceil(rk / abs(dk)))
        wl = int(np.ceil(rl / abs(dl)))
        hs, he = max(0, ih - wh), min(nh, ih + wh + 1)
        ks, ke = max(0, ik - wk), min(nk, ik + wk + 1)
        ls, le = max(0, il - wl), min(nl, il + wl + 1)
        HH, KK, LL = _window_axes(vol.h_axis[hs:he], vol.k_axis[ks:ke], vol.l_axis[ls:le])
        ellipsoid = _ellipsoid_inside(HH, KK, LL, radii=(rh, rk, rl))
        keep[hs:he, ks:ke, ls:le] &= ~ellipsoid
        return keep

    def _punch_one(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        center: tuple[int, int, int],
        radii: tuple[float, float, float],
        phi_tail: float,
        center_hkl: tuple[float, float, float] | None = None,
        h_guard: tuple[tuple[float, float, float], float] | None = None,
        shape_matrix: NDArray[np.float64] | None = None,
        protect: NDArray[np.bool_] | None = None,
        stretch_hkl: tuple[float, float, float] | None = None,
        h_forms: Sequence[NDArray[np.int64]] | None = None,
    ) -> NDArray[np.bool_]:
        """Punch one ellipsoid, optionally stretched along the local K-L tangent.

        ``shape_matrix`` (Q-space mode) overrides the axis-aligned ``radii``
        ellipsoid with the general quadratic form ``δhklᵀ A δhkl ≤ 1``; ``radii``
        is then only the HKL bounding box used to size the local window, and the
        φ-tail is not added.  ``protect`` (the volume's shape) holds the voxels
        the punch leaves alone.  ``stretch_hkl`` (with ``shape_matrix``) sweeps
        the ellipsoid along ±that HKL vector
        (:func:`~nebula3d.analysis.misorientation.capsule_inside`): the
        rotation-aware round 1.  ``h_forms`` are :meth:`_h_forms`'s, for a
        caller that punches many peaks (computed here when not given).
        """
        dh, dk, dl = self._steps(vol)
        nh, nk, nl = vol.shape
        ih, ik, il = center
        rh, rk, rl = radii
        stretch = (None if stretch_hkl is None or shape_matrix is None
                   else np.asarray(stretch_hkl, dtype=np.float64))
        if stretch is not None:
            rh, rk, rl = rh + abs(stretch[0]), rk + abs(stretch[1]), rl + abs(stretch[2])
        if center_hkl is None:
            ch, ck, cl = float(vol.h_axis[ih]), float(vol.k_axis[ik]), float(vol.l_axis[il])
        else:
            ch, ck, cl = center_hkl
        radial_tangent = self._kl_ring_directions(vol, (ch, ck, cl))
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
        HH, KK, LL = _window_axes(vol.h_axis[hs:he], vol.k_axis[ks:ke], vol.l_axis[ls:le])
        dH, dK, dL = HH - ch, KK - ck, LL - cl
        if stretch is not None and shape_matrix is not None:
            punch = capsule_inside(dH, dK, dL, shape_matrix, stretch)
        elif shape_matrix is not None:
            punch = _ellipsoid_inside(dH, dK, dL, shape_matrix=shape_matrix)
        else:
            punch = _ellipsoid_inside(dH, dK, dL, radii=(rh, rk, rl))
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
        if h_guard is not None:
            node, half_width = h_guard
            for form in self._h_forms(vol) if h_forms is None else h_forms:
                offset: NDArray[np.float64] | float = 0.0
                # offset = f·(hkl − node), f = the H form (an integer row: H, or its image
                # under the symmetry); the punch keeps to |offset| ≤ half_width (r.l.u.)
                for c, grid, n0 in zip(form, (HH, KK, LL), node):
                    if c:
                        d = grid - n0
                        offset = offset + (d if c == 1 else float(c) * d)
                punch &= np.abs(offset) <= max(float(half_width), 0.0)
        if protect is not None:
            punch &= ~protect[hs:he, ks:ke, ls:le]
        keep[hs:he, ks:ke, ls:le] &= ~punch
        return keep

    @staticmethod
    def _kl_ring_directions(
        vol: HKLVolume,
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
        metric = vol.ub_matrix.T @ vol.ub_matrix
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

    def _measure_core(
        self, vol: HKLVolume, center_hkl: tuple[float, float, float],
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]] | None:
        """Core moments of the peak at ``center_hkl``, as the covariance fit takes them.

        Background (median) and brightest voxel come from the detection window
        (``detect_window_hkl`` / ``detect_window_q``) about the nearest voxel;
        the moments come from :meth:`_core_moments` in the fit's Å⁻¹-sized
        window.
        """
        nh, nk, nl = vol.shape
        ih = int(np.argmin(np.abs(vol.h_axis - center_hkl[0])))
        ik = int(np.argmin(np.abs(vol.k_axis - center_hkl[1])))
        il = int(np.argmin(np.abs(vol.l_axis - center_hkl[2])))
        wph, wpk, wpl = self._detect_half_widths(vol)
        hs, he = max(0, ih - wph), min(nh, ih + wph + 1)
        ks, ke = max(0, ik - wpk), min(nk, ik + wpk + 1)
        ls, le = max(0, il - wpl), min(nl, il + wpl + 1)

        win = vol.data[hs:he, ks:ke, ls:le]
        wval = vol.mask[hs:he, ks:ke, ls:le] & np.isfinite(win)
        if int(wval.sum()) < 3:
            return None
        local_bg = float(median_1d(win[wval]))
        loc = np.unravel_index(int(np.argmax(np.where(wval, win, -np.inf))),
                               win.shape)
        idx = (hs + int(loc[0]), ks + int(loc[1]), ls + int(loc[2]))
        a = self._active_shape_matrix(vol, center_hkl)
        if a is None:
            window = (slice(hs, he), slice(ks, ke), slice(ls, le))
        else:
            window = self._window_around(vol, idx, self._fit_ceiling(np.linalg.inv(a)))
        return self._core_moments(vol, idx, local_bg, window)

    def measure_peak_sigmas(
        self, vol: HKLVolume, center_hkl: tuple[float, float, float],
    ) -> tuple[float, float, float] | None:
        """Per-axis measured RMS width (rlu) of the peak around ``center_hkl``.

        A *diagnostic-only* measurement: it never touches the punch geometry.
        These are the square roots of the diagonal of
        :meth:`measure_peak_covariance` — the same core moments the covariance
        fit uses, corrected for the core cut, so for a Gaussian peak they are its
        σ.  Returns ``None`` when there is no measurable peak (too few valid
        voxels, or no positive excess), so callers can mark the peak as
        unmeasured rather than report a spurious width.

        Unlike the punch radii, this carries **no half-voxel pad and no floor** —
        it is the data width, so a histogram of it shows the true spread instead
        of piling resolution-limited peaks onto the pad constant.
        """
        return axis_sigmas(self.measure_peak_covariance(vol, center_hkl))

    def measure_peak_covariance(
        self, vol: HKLVolume, center_hkl: tuple[float, float, float],
    ) -> NDArray[np.float64] | None:
        """Full intensity-weighted HKL covariance (rlu²) of the peak.

        The covariance generalises :meth:`measure_peak_sigmas` (which returns only
        the axis-aligned marginals): it keeps the cross terms, so the measured peak
        shape can be **rotated into any frame** — e.g. projected onto the spherical
        (ρ̂, θ̂, φ̂) unit vectors for the spherical-frame width readout.  Same core,
        window and cut correction as the covariance fit; no pad/floor.  Returns
        ``None`` when the peak is unmeasurable.
        """
        moments = self._measure_core(vol, center_hkl)
        return None if moments is None else moments[1]

    def apply(self, vol: HKLVolume) -> HKLVolume:
        """Return a new volume with detected Bragg peaks masked out."""
        keep = self.build_mask(vol)
        return dataclasses.replace(vol, mask=vol.mask & keep)


def axis_sigmas(cov: NDArray[np.float64] | None) -> tuple[float, float, float] | None:
    """Per-axis RMS widths (r.l.u.) of a peak's measured covariance
    (:meth:`BraggRemover.measure_peak_covariance`): the square roots of its
    diagonal, a negative variance read as 0.  ``None`` for an unmeasured peak
    (``None``).  What :meth:`BraggRemover.measure_peak_sigmas` returns, for a
    caller that holds the covariance already."""
    if cov is None:
        return None
    return (float(np.sqrt(max(cov[0, 0], 0.0))),
            float(np.sqrt(max(cov[1, 1], 0.0))),
            float(np.sqrt(max(cov[2, 2], 0.0))))


def bragg_mask(
    vol: HKLVolume,
    punch_frame: str = "spherical",
    punch_spherical_radii: tuple[float, float, float] | None = (0.097, 0.072, 0.115),
    punch_q_radius: float | None = None,
    punch_q_radii: tuple[float, float, float] | None = None,
    min_intensity: float | None = None,
    min_prominence: float = 1.0,
    integer_n_mad: float | None = None,
    integer_q_step: float | None = None,
    integer_optimize_position: bool = False,
    integer_optimize_shape: bool = False,
    integer_fit_threshold_frac: float = 0.35,
    integer_fit_radius_n_sigma: float = 2.5,
    integer_fit_max_radius_hkl: tuple[float, float, float] | None = None,
    integer_h_guard_hkl: float | None = None,
    intensity_scale: bool = False,
    margin: float = 0.0,
    punch_incident_beam: bool = True,
    incident_beam_radii: tuple[float, float, float] | None = None,
    incident_beam_margin: float = 0.08,
    incident_beam_phi_tail_hkl: float = 0.0,
    incident_beam_q_radii: tuple[float, float, float] | None = None,
    incident_beam_q_margin: float = 0.0,
    incident_beam_ellipsoid_radii_hkl: tuple[float, float, float] | None = None,
    incident_beam_sphere_radius_hkl: float | None = None,
    force_origin: bool | None = None,
    phi_tail_hkl: float = 0.0,
    search_exclude_h_centers: tuple[float, ...] | None = None,
    search_exclude_h_half_width: float = 0.0,
) -> NDArray[np.bool_]:
    """Convenience wrapper.  Returns a keep-mask (True = valid)."""
    return BraggRemover(
        punch_frame=punch_frame,
        punch_spherical_radii=punch_spherical_radii,
        punch_q_radius=punch_q_radius,
        punch_q_radii=punch_q_radii,
        min_intensity=min_intensity,
        min_prominence=min_prominence,
        integer_n_mad=integer_n_mad,
        integer_q_step=integer_q_step,
        integer_optimize_position=integer_optimize_position,
        integer_optimize_shape=integer_optimize_shape,
        integer_fit_threshold_frac=integer_fit_threshold_frac,
        integer_fit_radius_n_sigma=integer_fit_radius_n_sigma,
        integer_fit_max_radius_hkl=integer_fit_max_radius_hkl,
        integer_h_guard_hkl=integer_h_guard_hkl,
        intensity_scale=intensity_scale,
        margin=margin,
        punch_incident_beam=punch_incident_beam,
        incident_beam_radii=incident_beam_radii,
        incident_beam_margin=incident_beam_margin,
        incident_beam_phi_tail_hkl=incident_beam_phi_tail_hkl,
        incident_beam_q_radii=incident_beam_q_radii,
        incident_beam_q_margin=incident_beam_q_margin,
        incident_beam_ellipsoid_radii_hkl=incident_beam_ellipsoid_radii_hkl,
        incident_beam_sphere_radius_hkl=incident_beam_sphere_radius_hkl,
        force_origin=force_origin,
        phi_tail_hkl=phi_tail_hkl,
        search_exclude_h_centers=search_exclude_h_centers,
        search_exclude_h_half_width=search_exclude_h_half_width,
    ).build_mask(vol)
