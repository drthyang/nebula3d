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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from nebula3d.analysis.footprint import (
    RESOLUTION_RADII_Q,
    Footprint,
    Footprints,
    Measured,
    Place,
    bounding_radii,
    ellipsoid_inside,
    grid_steps,
    shape_from_q_radii,
    spherical_frame,
    window_axes,
)
from nebula3d.analysis.misorientation import Misorientation, diagnose
from nebula3d.analysis.regrid_noise import ESTIMATED, PROPAGATED, RegridNoise
from nebula3d.analysis.skirt import Skirt
from nebula3d.analysis.tail_sweep import (
    SETTINGS as TAIL_SWEEP_SETTINGS,
)
from nebula3d.analysis.tail_sweep import (
    TailSweep,
    not_run,
    sweep_tails,
)
from nebula3d.core import HKLVolume, q_bin_indices, q_magnitude_from_axes
from nebula3d.modulation import Modulation, h_planes, protected_mask
from nebula3d.run_policy import current_policy
from nebula3d.symmetry import GridSymmetry
from nebula3d.utils.lean import median_1d
from nebula3d.utils.sorting import stable_argsort_small


@dataclass(frozen=True, slots=True)
class _PeakPunch:
    """Internal Bragg peak description used to build the punch mask.

    ``detect_peaks()`` keeps returning the historical ``(ih, ik, il, intensity)``
    tuples for callers/tests.  Internally we keep the richer fitted HKL centre
    and optional per-peak shape so integer-node detection can decide at the
    lattice node, recenter on the nearby maximum, and punch the fitted peak
    footprint rather than a one-size-fits-all voxel-centred ellipsoid.

    A punch holds one for every peak (thousands on a large volume), so the
    record has slots and no instance dictionary.
    """

    ih: int
    ik: int
    il: int
    intensity: float
    center_hkl: tuple[float, float, float]
    # The peak's own footprint (:mod:`nebula3d.analysis.footprint`): the
    # covariance fit's (not final: the punch scales it with the intensity
    # and adds the margin), or the profile-matched or own-width one (final,
    # margin included: punched as it is, without intensity scaling).
    # ``None`` punches the punch-frame ellipsoid.
    footprint: Footprint | None = None
    source_node_hkl: tuple[int, int, int] | None = None
    local_background: float = float("nan")
    # Integrated excess over the resolution aperture in standard errors (see
    # ``BraggRemover._peak_significance``); NaN when not computed.
    significance: float = float("nan")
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


@dataclass(frozen=True, eq=False)
class PunchResult:
    """The punch (:meth:`BraggRemover.punch`): the keep-mask (True = valid,
    False = punched) and what it found. ``round1`` is the keep-mask before
    round 2, the tail sweep (the same array when the sweep added nothing);
    ``shared`` the voxels the symmetry sharing punched beyond round 1's own,
    among the measured ones (None without a symmetry); ``sweep`` round 2's
    record; ``footprints`` the footprints the punch sized and cut by, which
    a record of the peaks reads them through."""

    keep: NDArray[np.bool_]
    round1: NDArray[np.bool_]
    found: Detection
    shared: int | None
    sweep: TailSweep
    footprints: Footprints


class PunchLog:
    """What :meth:`BraggRemover.punch` tells a caller as its steps end, for a
    run log: each method is called at that moment, between the steps. These
    say nothing; a caller's subclass says what it wants."""

    def skirt(self, lines: tuple[str, ...]) -> None:
        """The first integer stack's reading, for logging after its summary.

        These lines are deliberately separate from Detection and its records.
        """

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
        ``"tail"``: the Tail-following hole, a choice made per run: the
        ``"profile"`` hole with the integer-H guard off, so a peak with a
        skirt in every direction is followed along H too.  With a modulation
        declared (``search_protect``) the guard holds as it is set
        (``integer_h_guard_hkl``): the planes it protects stay unpunched.
        Nothing else differs from ``"profile"``.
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
    regrid_noise:
        How the volume's neighbouring voxels share noise when it was
        regridded (:class:`~nebula3d.analysis.regrid_noise.RegridNoise`, read
        from the regridded file's two UBs), or ``None``.  A regrid
        interpolates, so a sum over neighbouring voxels varies more than
        their σ added in quadrature says: the significance test and the
        width test take the variance of each aperture's and shell's sum from
        the regrid's own weights (with ``symmetry_ops``, the mean over the
        set's images).  Without it, as before.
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
    # polar tangent Q̂×φ̂ — rebuilt per peak (see ``footprint.spherical_frame``).
    # ``"q"`` uses one Q-sphere or fixed a*/b*/c* radii.  The covariance fit
    # floors at this ellipsoid and tilts with the measured peak.  The footprint
    # module (``nebula3d.analysis.footprint``) builds them all.
    punch_frame: str = "spherical"
    punch_q_radius: float | None = None  # isotropic, Å^-1  (A = g / ρ²)
    punch_q_radii: tuple[float, float, float] | None = None  # per a*,b*,c*, Å^-1
    punch_spherical_radii: tuple[float, float, float] | None = RESOLUTION_RADII_Q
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
    # A regridded volume's noise model: the tests' sums count the noise
    # neighbouring voxels share (see the class docstring).
    regrid_noise: RegridNoise | None = None
    _symmetry_cache: dict[tuple[object, ...], GridSymmetry] = dataclasses.field(
        default_factory=dict, init=False, repr=False, compare=False)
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
        if self.punch_footprint not in {"ellipsoid", "profile", "tail", "own"}:
            raise ValueError(
                f"punch_footprint={self.punch_footprint!r}: choose 'ellipsoid', "
                f"'profile', 'tail' or 'own'")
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

    def _shared_noise(self, vol: HKLVolume, sl: tuple[slice, ...],
                      where: NDArray[np.bool_], *, measured_sigma: bool = True) -> float:
        """The factor the variance of a sum over the voxels *where* (within the
        box *sl*) takes from the noise they share after a regrid
        (:meth:`RegridNoise.sum_factor`; with ``symmetry_ops``, over their
        images); 1 without :attr:`regrid_noise`.  The form follows the σ in
        hand: *measured_sigma* False, the per-voxel error is the data's own
        scatter, not the file's σ, so the propagated form applies whatever σ
        the file holds; a σ the loader estimated (√|I|,
        :attr:`HKLVolume.sigma_estimated`) is about the old voxels' σ, so the
        estimated form applies, whatever the file says."""
        noise = self.regrid_noise
        if noise is None:
            return 1.0
        kind = (PROPAGATED if not measured_sigma
                else ESTIMATED if vol.sigma_estimated else noise.sigma)
        if kind != noise.sigma:
            noise = dataclasses.replace(noise, sigma=kind)
        idx = np.argwhere(where) + np.array([s.start for s in sl])
        gs = self._grid_symmetry(vol)
        if gs is None:
            return noise.sum_factor(idx)
        return noise.sum_factor_over(idx, gs.index_ops, vol.shape)

    def _bind(self, vol: HKLVolume) -> Footprints:
        """The footprints of *vol*'s grid under these settings as they are
        now (:class:`~nebula3d.analysis.footprint.Footprints`): made once by
        :meth:`punch` and :meth:`detect` and handed to their steps.  The H
        forms of the guard (:meth:`_h_forms`) are made when the binding first
        cuts a guarded hole, once: a caller that only measures makes none.

        The Tail-following footprint (``punch_footprint="tail"``) is resolved
        here, once: with no modulation declared (``search_protect``) the
        binding has no integer-H guard, whatever ``integer_h_guard_hkl``
        holds; with one declared, the guard as set.  The settings themselves
        are not changed, so a record of them reads the same."""
        override: dict[str, object] = {}
        if self.punch_footprint == "tail" and self.search_protect is None:
            override["integer_h_guard_hkl"] = None
        return Footprints(vol, self, h_forms=lambda: self._h_forms(vol), **override)

    @staticmethod
    def _place(peak: _PeakPunch) -> Place:
        """Where *peak*'s footprint is cut: its centre and voxel, its
        intensity, round 1's stretch and the node its integer-H guard is about."""
        return Place(peak.center_hkl, (peak.ih, peak.ik, peak.il), peak.intensity,
                     peak.stretch_hkl, peak.source_node_hkl)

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

    # Twin: bragg_batch.core_moments, many peaks at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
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
        coords = window_axes(vol.h_axis[sh], vol.k_axis[sk], vol.l_axis[sl])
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

    def _detect_half_widths(self, vol: HKLVolume) -> tuple[int, int, int]:
        """Voxel half-widths of the detection window along H, K, L.

        ``detect_window_q`` (Å⁻¹) gives the bounding box of a Q-sphere, capped
        at 0.3 r.l.u. per axis — the window must stay in the node's own cell,
        where it cannot reach a neighbouring node's peak.  Otherwise
        ``detect_window_hkl`` is the half-width in r.l.u. along every axis.
        """
        steps = np.abs(np.asarray(grid_steps(vol)))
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

    # Twin: bragg_batch.node_test, step 3 (significance). Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _peak_significance(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        local_bg: float,
        noise: float,
        fp: Footprints | None = None,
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
        fp = fp if fp is not None else self._bind(vol)
        aperture = fp.size(center, scale=max(float(self.significance_aperture), 1e-6))
        if aperture is None:
            return float("inf")
        a = aperture.shape
        steps = np.abs(np.asarray(fp.steps))
        ext = aperture.extent
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = window_axes(vol.h_axis[sl[0]] - center[0],
                                 vol.k_axis[sl[1]] - center[1],
                                 vol.l_axis[sl[2]] - center[2])
        inside = ellipsoid_inside(hh, kk, ll, shape_matrix=a)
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
        if self.regrid_noise is not None:  # the noise a regrid's neighbours share
            var *= self._shared_noise(vol, sl, use,
                                      measured_sigma=self.significance_noise == "sigma")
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
        *, skirt_log: Callable[[tuple[str, ...]], None] | None = None,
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
        qvox = np.linalg.norm(ub, axis=0) * np.abs(np.asarray(grid_steps(vol)))
        skirt = (None if skirt_log is None else
                 Skirt(ub, float(qvox.max()), float(self.profile_max_radius_q)))

        def read_skirt(profile: _BraggProfile | None, which: NDArray[np.int64]) -> None:
            if skirt is not None and skirt_log is not None:
                def scatter() -> float:
                    _, _, scale, count = self._q_shell_stats(vol, self.search_q_step)
                    return self._diffuse_scatter(scale, count)

                same_hole = False
                if self.punch_footprint == "profile":
                    guard = self._bind(vol).settings.integer_h_guard_hkl
                    tail_guard = dataclasses.replace(self, punch_footprint="tail")._bind(
                        vol).settings.integer_h_guard_hkl
                    # Zero is a slab here, not off. An infinite slab trims nothing.
                    same_hole = (guard == tail_guard or
                                 (guard in (None, np.inf) and tail_guard in (None, np.inf)))
                skirt_log(skirt.finish(profile, which, scatter).lines(
                    self.punch_footprint, same_hole=same_hole))

        rmax = max(float(self.profile_max_radius_q), float(qvox.max()))
        half = tuple(int(h) for h in np.ceil(rmax / qvox))
        step = 0.5 * float(qvox.min())
        edges = np.arange(0.0, rmax + step, step)
        n_d = edges.size - 1
        rc = max(0.03, 0.75 * float(qvox.max()))  # cylinder radius
        if not peaks:
            read_skirt(None, np.empty(0, dtype=np.int64))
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
            frame = spherical_frame(ub, (float(c[0]), float(c[1]), float(c[2])))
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
            if skirt is not None:
                node = (np.rint(c) if p.source_node_hkl is None else
                        np.asarray(p.source_node_hkl, dtype=float))
                skirt.sample(c, node, np.column_stack(frame), loc, own, vals, bg, amp, rc)
        n_bins = min(int(self.profile_q_bins), len(samples) // min_per_bin)
        if n_bins < 1:
            read_skirt(None, np.empty(0, dtype=np.int64))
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
        profile = _BraggProfile(q_centers=q_centers, distances=dist, profiles=profiles,
                                n_peaks=tuple(counts), raw=raw, from_search=from_search)
        read_skirt(profile, which)
        return profile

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
        reference: NDArray[np.float64] | None = None, *, fp: Footprints | None = None,
    ) -> list[_PeakPunch]:
        """The final footprint of each peak, by ``punch_footprint``.

        ``"own"``: each peak punched to its own width, its line-cut FWHM along
        H, K and L against *reference*, the Bragg width (a voxel without
        one); a peak whose width cannot be measured on every axis keeps the
        profile footprint.  Otherwise (``"profile"`` and ``"tail"``) the
        profile-matched footprint, when a *profile* was learned.  What is
        measured is here; the footprint it gives is :meth:`Footprints.size
        <nebula3d.analysis.footprint.Footprints.size>`'s.
        """
        own = self.punch_footprint == "own"
        if not own and profile is None:
            return peaks
        if own and reference is None:
            reference = np.array([
                abs(float(a[1] - a[0])) if len(a) > 1 else 0.0
                for a in (vol.h_axis, vol.k_axis, vol.l_axis)])
        fp = fp if fp is not None else self._bind(vol)
        return [self._with_footprint(vol, fp, p, profile, reference if own else None)
                for p in peaks]

    def _with_footprint(
        self, vol: HKLVolume, fp: Footprints, rec: _PeakPunch,
        profile: _BraggProfile | None, reference: NDArray[np.float64] | None,
    ) -> _PeakPunch:
        """*rec* with its final footprint: by its own width when *reference*
        is given and the width is measured on every axis, else by *profile*;
        unchanged when neither gives one (no profile, or the origin, where the
        profile's frame is undefined)."""
        idx = (rec.ih, rec.ik, rec.il)
        fwhm = None if reference is None else self._line_fwhm(vol, idx, interpolate=True)
        if profile is None and (fwhm is None or not np.all(np.isfinite(fwhm))):
            return rec
        bg = rec.local_background
        if not np.isfinite(bg):
            stats = self._window_stats(vol, idx)
            bg = stats[0] if stats is not None else float("nan")
        amp = float(rec.intensity) - float(bg)
        noise = self._window_noise(vol, idx)
        footprint = fp.size(rec.center_hkl, Measured(
            amp=amp, noise=noise, fwhm=fwhm, reference=reference, profile=profile))
        return rec if footprint is None else dataclasses.replace(rec, footprint=footprint)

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
        self, vol: HKLVolume, fp: Footprints | None = None,
        *, skirt_log: Callable[[tuple[str, ...]], None] | None = None,
    ) -> tuple[list[_PeakPunch], float, _BraggProfile | None]:
        """Detected peaks, the intensity-scaling reference, and the learned profile.

        The reference is the median intensity of every candidate, the ones the
        ``min_significance`` gate rejected included (see
        :meth:`_scaling_reference`).  With ``punch_footprint="profile"`` (and
        ``"tail"``, the same hole without the integer-H guard: :meth:`_bind`) the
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
        learn = self.punch_footprint in {"profile", "tail", "own"}
        profile: _BraggProfile | None = None
        fp = fp if fp is not None else self._bind(vol)
        # This detection's reports only: a pass it does not run reports nothing.
        self._node_report.clear()
        self._search_report.clear()
        self._rotation_report.clear()
        if self.mode == "integer":
            peaks = self._detect_integer(vol, rejected, fp=fp)
            turn = self._diagnose_rotation(vol, peaks)
            if learn:
                profile = self._learn_profile(vol, peaks, skirt_log=skirt_log)
                peaks = self._footprints(vol, peaks, profile, self._bragg_width(vol, peaks),
                                         fp=fp)
            peaks = self._stretch(vol, peaks, turn)
        elif self.mode in {"auto", "search"}:
            peaks = self._detect_search(vol, rejected, fp=fp)
            self._diagnose_rotation(vol, [])
            if learn:
                profile = self._learn_profile(vol, peaks)
                peaks = self._footprints(vol, peaks, profile, fp=fp)
        elif self.mode == "both":
            # Sequential: punch the integer Bragg first, then search on the
            # residual.  With the strong integer peaks already masked out, the
            # per-|Q|-shell statistics are no longer inflated by them, so the
            # off-integer satellites stand out as clean outliers.
            found = self._detect_integer(vol, rejected, fp=fp)
            # The nodes the node test could not judge, left to the search.
            left: list[tuple[int, int, int]] = list(self._node_report.get("nodes", []))
            reference = self._bragg_width(vol, found) if learn else None
            # A turned UB, read off the node test's peaks: with rotation_aware
            # and the rotation active, the integer punches follow it before
            # the search reads their residual.
            turn = self._diagnose_rotation(vol, found)
            integer = found
            if learn:
                profile = self._learn_profile(vol, found, skirt_log=skirt_log)
                integer = self._footprints(vol, found, profile, reference, fp=fp)
            integer = self._stretch(vol, integer, turn)
            keep = np.ones(vol.shape, dtype=bool)
            self._carve(keep, integer, fp,
                        reference=self._scaling_reference(integer, rejected))
            keep = self._symmetric_keep(vol, keep)
            residual = dataclasses.replace(vol, mask=vol.mask & keep)
            # The residual has the volume's grid and UB: the same footprints.
            search = self._claim_left_nodes(vol, self._sharp_only(
                vol, residual, self._detect_search(residual, rejected, fp=fp), integer), left)
            claimed = [p for p in search if p.source_node_hkl is not None]
            if learn and claimed:
                # The search's Bragg peaks at the left nodes are Bragg peaks
                # like the node test's: the profile is learned from both.
                profile = self._learn_profile(vol, found + claimed)
                integer = self._stretch(
                    vol, self._footprints(vol, found, profile, reference, fp=fp), turn)
            if learn:
                search = self._footprints(vol, search, profile, reference, fp=fp)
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

    def _sweep_tails(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        peaks: list[_PeakPunch],
        finals: list[Footprint],
        turn: Misorientation | None,
        fp: Footprints | None = None,
    ) -> tuple[NDArray[np.bool_], TailSweep]:
        """Round 2 (``tail_sweep``) on the round-1 *keep*, along the *turn*
        the detection diagnosed: the keep-mask with the tails added to the
        holes, and the sweep's record.  *finals* are the footprints round 1
        cut at *peaks*.  Runs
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
            # The Bragg nodes' round-1 holes that have a shape matrix (not the
            # box of a peak where the frame is undefined).
            holes = [(final, self._place(p)) for p, final in zip(peaks, finals, strict=True)
                     if p.source_node_hkl is not None and final.shape is not None]
            sweep = sweep_tails(
                vol, keep, fp if fp is not None else self._bind(vol), holes, turn.vector(),
                z_gate=float(self.min_significance) if self.min_significance is not None else 5.0,
                setting=setting, protect=self._search_protected(vol))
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
        self, vol: HKLVolume, rejected: list[float] | None = None, *,
        fp: Footprints | None = None,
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

        The significance test runs for all nodes at once
        (:func:`nebula3d.analysis.bragg_batch.node_test`: the same records and
        report, bit for bit); every other call, and the nodes that one hands
        back, run :meth:`_detect_integer_per_node`, one node at a time.  So
        does a regridded volume (:attr:`regrid_noise`): only the
        node-at-a-time functions take each sum's variance from the regrid's
        weights (:meth:`_shared_noise`).
        """
        from nebula3d.analysis import bragg_batch

        if bragg_batch.covers(self, vol):
            return bragg_batch.node_test(self, vol, fp if fp is not None else self._bind(vol))
        return self._detect_integer_per_node(vol, rejected, fp=fp)

    # Twin: bragg_batch.node_test, all nodes at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _detect_integer_per_node(
        self, vol: HKLVolume, rejected: list[float] | None = None, *,
        fp: Footprints | None = None, nodes: list[tuple[int, int, int]] | None = None,
    ) -> list[_PeakPunch]:
        """:meth:`_detect_integer` one node at a time: the reference the node
        test for all nodes at once is held to, and its fallback.  *nodes* are
        the nodes to examine (every node of :meth:`enumerate_bragg` when
        None); a node's verdict does not depend on the others."""
        nodes = self.enumerate_bragg(vol) if nodes is None else nodes
        nh, nk, nl = vol.shape
        data, valid = vol.data, (vol.mask & np.isfinite(vol.data))
        by_significance = self.integer_detect == "significance"
        self._node_report.clear()
        fp = fp if fp is not None else self._bind(vol)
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
            for h, k, l in nodes:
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
        for h, k, l in nodes:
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
                shell = self._background_shell(vol, (ph, pk, pl), fp)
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
                    vol, (ph, pk, pl), local_bg if shell_bg is None else shell_bg, noise, fp)
                if not z >= self._window_threshold(int(wval.sum())):
                    continue
                if (self.integer_max_shell_fraction is not None
                        and self._broader_than_bragg(vol, (ph, pk, pl), noise, fp)):
                    continue
                out.append(self._integer_record(
                    vol, (h, k, l), (ph, pk, pl), peak, local_bg, z, fp))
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
                z = self._peak_significance(vol, (ph, pk, pl), local_bg, noise, fp)
                if z < float(self.min_significance):
                    if rejected is not None:
                        rejected.append(peak)
                    continue
            out.append(self._integer_record(
                vol, (h, k, l), (ph, pk, pl), peak, local_bg, z, fp))
        if by_significance:
            self._node_report.update(
                examined=examined, under_floor=len(under_floor), nodes=under_floor,
                min_voxels=_SHELL_MIN_VOXELS, voxel_q=self.voxel_edge_q(vol),
                needs_q=self.node_test_limit(vol, fp), left_to_search=leave_to_search)
        return out

    # Twin: bragg_batch.node_test, step 2 (shell_of). Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _background_shell(
        self, vol: HKLVolume, idx: tuple[int, int, int], fp: Footprints | None = None,
    ) -> NDArray[np.float64] | None:
        """The measured voxels between 1× and 2× the resolution ellipsoid around
        voxel *idx*: the peak's own background, as in a peak-integration
        annulus, whose median the node test takes when they are
        ``_SHELL_MIN_VOXELS`` or more (see :meth:`_detect_integer`).  Their
        values, as many as the grid, the box and the mask leave; ``None`` at
        the origin, where the frame is undefined."""
        center = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                  float(vol.l_axis[idx[2]]))
        fp = fp if fp is not None else self._bind(vol)
        node = fp.size(center)
        if node is None:
            return None
        a = node.shape
        assert a is not None  # a node ellipsoid has its shape
        steps = np.abs(np.asarray(fp.steps))
        # A/4 is the ellipsoid with every radius doubled: δᵀ(A/4)δ ≤ 1 ⇔ δᵀAδ ≤ 4,
        # the shell's outer edge
        ext = bounding_radii(a / 4.0)
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = window_axes(vol.h_axis[sl[0]] - center[0],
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
        steps = np.abs(np.asarray(grid_steps(vol), dtype=np.float64))
        det = abs(float(np.linalg.det(np.asarray(vol.ub_matrix, dtype=np.float64))))
        return float((det * float(np.prod(steps))) ** (1.0 / 3.0))

    def node_test_limit(self, vol: HKLVolume, fp: Footprints | None = None) -> float:
        """The largest voxel (Å⁻¹, :meth:`voxel_edge_q`) whose grid gives the
        node test's background shell ``_SHELL_MIN_VOXELS`` voxels, on average
        over the directions of Q.

        The shell runs from 1× to 2× the resolution ellipsoid R (the punch
        frame's node ellipsoid): (2³ − 1) times R's Q-volume
        V_R, which is (4π/3)·rρ·rθ·rφ in the spherical frame.  It holds
        ``_SHELL_MIN_VOXELS`` voxels when a voxel's Q-volume is at most
        7·V_R / ``_SHELL_MIN_VOXELS``: (7π/6)·rρ·rθ·rφ for 8, so a cubic
        voxel of 0.143 Å⁻¹ at the default R (0.097, 0.072, 0.115) Å⁻¹, about
        2·r_min.  V_R is the same at every node (R turns with Q, its volume
        does not); the count about a node varies with the direction, a few
        voxels either way near the limit, which the test checks at each node
        (:meth:`_detect_integer`).
        """
        fp = fp if fp is not None else self._bind(vol)
        node = fp.size((1.0, 0.0, 0.0))
        if node is None:  # never off the origin: the frame is defined at (1, 0, 0)
            raise ValueError("the punch ellipsoid is undefined for this UB matrix")
        a = node.shape
        assert a is not None  # a node ellipsoid has its shape
        det_ub = abs(float(np.linalg.det(np.asarray(vol.ub_matrix, dtype=np.float64))))
        # R's Q-volume: (4π/3)/√det A in H, K, L, times |det UB| into Q.
        v_r = 4.0 / 3.0 * np.pi * det_ub / float(np.sqrt(np.linalg.det(a)))
        return float(((2.0 ** 3 - 1.0) * v_r / _SHELL_MIN_VOXELS) ** (1.0 / 3.0))

    # Twin: bragg_batch._broader_than_bragg, many nodes at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _broader_than_bragg(
        self, vol: HKLVolume, idx: tuple[int, int, int], noise: float,
        fp: Footprints | None = None,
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
        fp = fp if fp is not None else self._bind(vol)
        node = fp.size(center)
        if node is None:
            return False
        a = node.shape
        assert a is not None  # a node ellipsoid has its shape
        steps = np.abs(np.asarray(fp.steps))
        # A/16: every radius × 4 (δᵀAδ ≤ 16), the far shell's outer edge
        ext = bounding_radii(a / 16.0)
        half = tuple(int(np.floor(e / s + 1e-9)) for e, s in zip(ext, steps))
        sl = self._box(vol, idx, half)  # type: ignore[arg-type]
        hh, kk, ll = window_axes(vol.h_axis[sl[0]] - center[0],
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
            # Standard error of a median: √(π/2) σ/√n; after a regrid, times the
            # root of the factor its voxels' shared noise gives a mean over them.
            se = 1.2533 * float(median_1d(sig[m])) / np.sqrt(n)
            if self.regrid_noise is not None:
                se *= float(np.sqrt(self._shared_noise(vol, sl, m)))
            return float(median_1d(win[m])), se

        near, far = shell(1.0, 2.0), shell(3.0, 4.0)
        n_core = int(core.sum())
        if near is None or far is None or n_core == 0:
            return False
        # c = the core's mean, with standard error √(Σσ²) / n
        c = float(win[core].mean())
        c_var = float(np.sum(sig[core] ** 2))
        if self.regrid_noise is not None:  # the noise a regrid's neighbours share
            c_var *= self._shared_noise(vol, sl, core)
        c_err = float(np.sqrt(c_var)) / n_core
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
        fp: Footprints | None = None,
        *,
        fit: tuple[tuple[float, float, float], Footprint | None] | None = None,
    ) -> _PeakPunch:
        """The punch record of an accepted integer-node peak at voxel *idx*,
        with its fitted centre and shape when those are optimised.  *fit* is
        :meth:`_fit_integer_peak`'s result made beforehand (the node test makes
        them for all kept nodes at once); made here when None."""
        ph, pk, pl = idx
        center_hkl = (
            float(vol.h_axis[ph]),
            float(vol.k_axis[pk]),
            float(vol.l_axis[pl]),
        )
        footprint = None
        fitted = False
        if self.integer_optimize_position or self.integer_optimize_shape:
            voxel = center_hkl
            center_hkl, footprint = fit if fit is not None else self._fit_integer_peak(
                vol, idx, local_bg, fp if fp is not None else self._bind(vol))
            # The fit returns the voxel's own centre when it cannot measure the peak.
            fitted = center_hkl != voxel
            ph = int(np.argmin(np.abs(vol.h_axis - center_hkl[0])))
            pk = int(np.argmin(np.abs(vol.k_axis - center_hkl[1])))
            pl = int(np.argmin(np.abs(vol.l_axis - center_hkl[2])))
        return _PeakPunch(
            ih=ph, ik=pk, il=pl, intensity=peak,
            center_hkl=center_hkl, footprint=footprint,
            source_node_hkl=node, local_background=local_bg,
            significance=z, centre_fitted=fitted,
        )

    # Twin: bragg_batch._fits_of_kept, all kept nodes at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _fit_integer_peak(
        self,
        vol: HKLVolume,
        idx: tuple[int, int, int],
        local_bg: float,
        fp: Footprints,
    ) -> tuple[tuple[float, float, float], Footprint | None]:
        """Fit an integer-node peak's centre and tilted punch ellipsoid in Q.

        ``idx`` is the peak's brightest voxel.  The core moments are taken in a
        window ``max_radius_scale``× the resolution ellipsoid (see
        :meth:`_core_moments`), and the footprint is the covariance's, built
        in Q and floored at the resolution ellipsoid at the fitted centre
        (:meth:`Footprints.size <nebula3d.analysis.footprint.Footprints.size>`).
        Returns ``(center, footprint)``; the footprint is ``None`` unless
        ``integer_optimize_shape``, and the centre is the voxel's when the
        peak cannot be measured.
        """
        voxel_hkl = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]),
                     float(vol.l_axis[idx[2]]))
        ceiling = fp.ceiling(voxel_hkl)
        if ceiling is None:
            return voxel_hkl, None
        window = fp.window(idx, ceiling)
        moments = self._core_moments(vol, idx, local_bg, window)
        if moments is None:
            return voxel_hkl, None
        mean, cov = moments
        center = (float(mean[0]), float(mean[1]), float(mean[2]))
        if not self.integer_optimize_shape:
            return center, None
        return center, fp.size(center, Measured(cov=cov))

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
        self, vol: HKLVolume, rejected: list[float] | None = None, *,
        fp: Footprints | None = None,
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
        fp = fp if fp is not None else self._bind(vol)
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
                z = self._peak_significance(vol, idx, bg, noise, fp)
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

    def search_excluded_h(self, vol: HKLVolume) -> NDArray[np.bool_]:
        """The voxels the legacy H planes (``search_exclude_h_*``) keep from
        the search: a mask that broadcasts to the volume's shape, for a record
        of what the search was left to read."""
        return self._search_excluded_h_mask(vol)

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

    def detect(self, vol: HKLVolume, fp: Footprints | None = None, *,
               skirt_log: Callable[[tuple[str, ...]], None] | None = None) -> Detection:
        """The punch's first step alone: the peaks it would punch, and what
        the detection reported (see :class:`Detection`).  *fp* are the
        footprints of *vol* under these settings (bound here when not given)."""
        peaks, reference, footprint = self._detect(vol, fp, skirt_log=skirt_log)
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
        skirt_log = None if log is None else log.skirt
        log = log if log is not None else PunchLog()
        # The footprints of this grid under these settings, bound once.
        fp = self._bind(vol)
        found = self.detect(vol, fp, skirt_log=skirt_log)
        log.detected(found)
        # No search peak's footprint takes a voxel its search left alone.
        keep = np.ones(vol.shape, dtype=bool)
        finals = self._carve(keep, found.peaks, fp, reference=found.reference,
                             protect=self._search_protected(vol))
        keep = self._punch_incident_beam(vol, keep, fp)
        shared = None
        if self.symmetry_ops is not None:
            before = int((vol.mask & ~keep).sum())
            keep = self._symmetric_keep(vol, keep)
            shared = int((vol.mask & ~keep).sum()) - before
        log.round1(found, shared)
        # Round 2: the tails a turned UB leaves (tail_sweep); never on
        # symmetrised data, so the orbit sharing above is not undone.
        round1 = keep
        keep, sweep = self._sweep_tails(vol, keep, found.peaks, finals, found.turn, fp)
        log.swept(sweep)
        return PunchResult(keep=keep, round1=round1, found=found, shared=shared, sweep=sweep,
                           footprints=fp)

    def build_mask(self, vol: HKLVolume) -> NDArray[np.bool_]:
        """Return a keep-mask (True = valid, False = punched Bragg voxel):
        the keep-mask of :meth:`punch`."""
        return self.punch(vol).keep

    def _carve(
        self,
        keep: NDArray[np.bool_],
        peaks: list[_PeakPunch],
        fp: Footprints,
        *,
        reference: float | None = None,
        protect: NDArray[np.bool_] | None = None,
    ) -> list[Footprint]:
        """Punch each peak's footprint out of *keep*, in place (local windows
        only): its own, or the punch-frame ellipsoid, scaled with the
        intensity (:meth:`Footprints.carve
        <nebula3d.analysis.footprint.Footprints.carve>`).  Returns the final
        footprints, one per peak.

        *reference* is the intensity-scaling reference (:meth:`_detect` returns
        it); ``None`` takes it from *peaks* alone.  *protect* (the volume's
        shape, :meth:`_search_protected`) is what no search peak's footprint
        takes; the integer pass's peaks are punched whole.
        """
        # The base ellipsoid's box, the fallback where the punch frame is undefined
        # (a peak at the origin): asked for first, as always, so unusable radii
        # raise here whatever the peaks.
        _ = fp.box_extent
        ref = (reference if reference is not None else self._scaling_reference(peaks)
               ) if self.intensity_scale else None
        return fp.carve(
            keep, ((p.footprint, self._place(p), p.found_by == "search") for p in peaks),
            reference=ref, protect=protect)

    def _incident_beam_base_shape(
        self, vol: HKLVolume, fp: Footprints,
    ) -> NDArray[np.float64] | None:
        """HKL shape matrix of the fixed direct-beam punch (the fit floor)."""
        if self.incident_beam_q_radii is not None:
            radii_q = tuple(
                max(0.0, float(r) + max(0.0, float(self.incident_beam_q_margin)))
                for r in self.incident_beam_q_radii
            )
            if min(radii_q) <= 0:
                return None
            return shape_from_q_radii(vol.ub_matrix, radii_q)  # type: ignore[arg-type]
        if self.incident_beam_ellipsoid_radii_hkl is not None:
            radii = tuple(max(0.0, float(r)) for r in self.incident_beam_ellipsoid_radii_hkl)
        elif self.incident_beam_sphere_radius_hkl is not None:
            r = max(0.0, float(self.incident_beam_sphere_radius_hkl))
            radii = (r, r, r)
        elif self.incident_beam_radii is None:
            m = self.incident_beam_margin
            radii = tuple(2.0 * r + m for r in fp.box_extent)
        else:
            radii = tuple(float(r) + self.incident_beam_margin
                          for r in self.incident_beam_radii)
        if min(radii) <= 0:
            return None
        return np.diag([1.0 / (r * r) for r in radii])

    def _fit_incident_beam(
        self, vol: HKLVolume, fp: Footprints,
    ) -> tuple[Footprints, Footprint] | None:
        """Fit a tilted covariance ellipsoid to the direct-beam remnant.

        The footprint is origin-centred, built in Q from the core's second
        moments about the origin (see :meth:`_core_moments`).  It contains the
        fixed direct-beam punch and lies inside ``max_radius_scale``× it.  It
        comes with the footprints it is cut by: the direct beam's own, with
        its φ-tail (``incident_beam_phi_tail_hkl``), no margin and no
        intensity scale.  ``None`` when the origin is unusable, so the caller
        falls back to the fixed punch.
        """
        center = self._incident_beam_center(vol)
        if center is None:
            return None
        base = self._incident_beam_base_shape(vol, fp)
        if base is None:
            return None
        floor = np.linalg.inv(base)
        # radius matrix × max_radius_scale²: every radius × max_radius_scale
        ceiling = floor * float(self.max_radius_scale) ** 2
        window = fp.window(center, ceiling)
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
        beam = Footprints(vol, self, margin=0.0, intensity_scale=False,
                          phi_tail_hkl=self.incident_beam_phi_tail_hkl)
        footprint = beam.size((0.0, 0.0, 0.0), Measured(
            cov=moments[1], floor=floor, ceiling=ceiling, constrain=True))
        return None if footprint is None else (beam, footprint)

    def _punch_incident_beam(
        self, vol: HKLVolume, keep: NDArray[np.bool_], fp: Footprints | None = None,
    ) -> NDArray[np.bool_]:
        if not self._punches_incident_beam():
            return keep
        fp = fp if fp is not None else self._bind(vol)
        if self.incident_beam_fit_covariance:
            fitted = self._fit_incident_beam(vol, fp)
            if fitted is not None:
                beam, footprint = fitted
                return self._punch_origin(vol, keep, beam, footprint)
            # fit unavailable (masked origin / no excess) → fixed-radii fallback
        if self.incident_beam_q_radii is not None:
            radii_q = tuple(
                max(0.0, float(r) + max(0.0, float(self.incident_beam_q_margin)))
                for r in self.incident_beam_q_radii
            )
            if min(radii_q) <= 0:
                return keep
            shape = shape_from_q_radii(vol.ub_matrix, radii_q)  # type: ignore[arg-type]
            return self._punch_origin(vol, keep, fp, Footprint.fixed(shape))
        if self.incident_beam_ellipsoid_radii_hkl is not None:
            rh, rk, rl = (max(0.0, float(r))
                          for r in self.incident_beam_ellipsoid_radii_hkl)
            return self._punch_origin_ellipsoid(vol, keep, fp, rh, rk, rl)
        if self.incident_beam_sphere_radius_hkl is not None:
            r = max(0.0, float(self.incident_beam_sphere_radius_hkl))
            return self._punch_origin_ellipsoid(vol, keep, fp, r, r, r)
        center = self._incident_beam_center(vol)
        if center is None:
            return keep
        if self.incident_beam_radii is None:
            rh, rk, rl = fp.box_extent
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
        # About the centre of the voxel nearest the origin, with the beam's φ-tail.
        ih, ik, il = center
        at = (float(vol.h_axis[ih]), float(vol.k_axis[ik]), float(vol.l_axis[il]))
        tail = max(0.0, float(self.incident_beam_phi_tail_hkl))
        fp.carve(keep, [(Footprint.box(radii, tail), Place(at, center), False)])
        return keep

    @staticmethod
    def _punch_origin(
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        fp: Footprints,
        footprint: Footprint,
    ) -> NDArray[np.bool_]:
        """Punch *footprint* centred exactly at the origin, by *fp*."""
        ih = int(np.argmin(np.abs(vol.h_axis)))
        ik = int(np.argmin(np.abs(vol.k_axis)))
        il = int(np.argmin(np.abs(vol.l_axis)))
        fp.carve(keep, [(footprint, Place((0.0, 0.0, 0.0), (ih, ik, il)), False)])
        return keep

    def _punch_origin_ellipsoid(
        self,
        vol: HKLVolume,
        keep: NDArray[np.bool_],
        fp: Footprints,
        rh: float,
        rk: float,
        rl: float,
    ) -> NDArray[np.bool_]:
        """Punch an anisotropic HKL ellipsoid centred exactly at the origin."""
        if rh <= 0 or rk <= 0 or rl <= 0:
            return keep
        return self._punch_origin(vol, keep, fp, Footprint.box((rh, rk, rl)))

    # Twin: bragg_batch.peak_covariances, many peaks at once. Keep the two in step
    # (tests/test_punch_batched.py holds them equal, bit for bit).
    def _measure_core(
        self, vol: HKLVolume, center_hkl: tuple[float, float, float],
        fp: Footprints | None = None,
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
        fp = fp if fp is not None else self._bind(vol)
        ceiling = fp.ceiling(center_hkl)
        if ceiling is None:
            window = (slice(hs, he), slice(ks, ke), slice(ls, le))
        else:
            window = fp.window(idx, ceiling)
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
        fp: Footprints | None = None,
    ) -> NDArray[np.float64] | None:
        """Full intensity-weighted HKL covariance (rlu²) of the peak.

        The covariance generalises :meth:`measure_peak_sigmas` (which returns only
        the axis-aligned marginals): it keeps the cross terms, so the measured peak
        shape can be **rotated into any frame** — e.g. projected onto the spherical
        (ρ̂, θ̂, φ̂) unit vectors for the spherical-frame width readout.  Same core,
        window and cut correction as the covariance fit; no pad/floor.  Returns
        ``None`` when the peak is unmeasurable.  *fp* are the footprints of
        *vol* under these settings, for a caller that measures many peaks
        (bound here when not given).
        """
        moments = self._measure_core(vol, center_hkl, fp)
        return None if moments is None else moments[1]

    def measure_peak_covariances(
        self, vol: HKLVolume, centres: Sequence[tuple[float, float, float]],
        fp: Footprints | None = None,
    ) -> list[NDArray[np.float64] | None]:
        """:meth:`measure_peak_covariance` at every centre, in their order:
        all at once (:func:`nebula3d.analysis.bragg_batch.peak_covariances`,
        the same covariances bit for bit), for the punch's record of its peaks."""
        from nebula3d.analysis import bragg_batch

        fp = fp if fp is not None else self._bind(vol)
        return bragg_batch.peak_covariances(self, vol, centres, fp)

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
    punch_spherical_radii: tuple[float, float, float] | None = RESOLUTION_RADII_Q,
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
