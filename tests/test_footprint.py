# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The footprint module at its interface: bind, ``size``, ``cut``, ``carve``.

Every expectation here is a known answer worked out apart from the module: a
closed form written by hand for a cell where one exists (a cubic cell at
(2, 0, 0), where the spherical frame is the grid's own axes; a hexagonal cell
with γ* = 60°), or a brute-force count over every voxel of the grid from the
definition (``|UB·δ| ≤ r``, a minimum over sampled positions along a segment).
None compares the module with itself.

(a) a cubic cell: the node ellipsoid, the profile footprint and the own-width
    footprint are the closed-form ellipsoids;
(b) a hexagonal cell: equal radii give the Q-sphere in both frames, and the
    own-width footprint is the metric form (THY-113 P0-A), on a monoclinic
    cell too; on a right-angled cell it stays diagonal, bit for bit;
(c) a Gaussian peak of known width, height and noise: the reach, its clamps,
    the cap and the margin;
(d) cutting: the window, the capsule against the ellipsoid, the integer-H
    guard under a symmetry's H forms, and ``carve``'s order independence.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from nebula3d.analysis.bragg import BraggRemover, bragg_mask
from nebula3d.analysis.footprint import (
    RESOLUTION_RADII_Q,
    Footprint,
    Footprints,
    Measured,
    Place,
)
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PunchParams

A = 0.8  # |a*| (Å⁻¹) of the cubic cell, and of the hexagonal cell's a* and b*
C = 0.5  # |c*| (Å⁻¹) of the hexagonal cell
STEP = 0.05  # the grid's step along H, K and L (r.l.u.)
R_RHO, R_THETA, R_PHI = RESOLUTION_RADII_Q

CUBIC = A * np.eye(3)
# a* along x, b* at 60° to it in the x–y plane, c* along z
HEXAGONAL = np.array([[A, A / 2, 0.0], [0.0, A * np.sqrt(3.0) / 2, 0.0], [0.0, 0.0, C]])


def _settings(**changed: Any) -> SimpleNamespace:
    """The punch settings a binding reads, at the punch's defaults."""
    values: dict[str, Any] = dict(
        punch_frame="spherical", punch_spherical_radii=RESOLUTION_RADII_Q,
        punch_q_radius=None, punch_q_radii=None,
        intensity_scale=False, max_radius_scale=3.0, margin=0.0, phi_tail_hkl=0.0,
        profile_n_sigma=3.0, profile_max_radius_q=0.5,
        integer_fit_radius_n_sigma=2.5, integer_fit_max_radius_hkl=None,
        integer_fit_unconstrained=False, integer_h_guard_hkl=None)
    values.update(changed)
    return SimpleNamespace(**values)


def _volume(ub: np.ndarray, h: tuple[float, float] = (1.0, 3.0),
            k: tuple[float, float] = (-1.0, 1.0),
            l: tuple[float, float] = (-1.0, 1.0)) -> HKLVolume:
    n = tuple(int(round((hi - lo) / STEP)) + 1 for lo, hi in (h, k, l))
    return HKLVolume.from_arrays(np.zeros(n), h, k, l, ub_matrix=np.array(ub, dtype=np.float64))


def _voxel(vol: HKLVolume, at: tuple[float, float, float]) -> tuple[int, int, int]:
    return (int(np.argmin(np.abs(vol.h_axis - at[0]))), int(np.argmin(np.abs(vol.k_axis - at[1]))),
            int(np.argmin(np.abs(vol.l_axis - at[2]))))


def _place(vol: HKLVolume, at: tuple[float, float, float], **more: Any) -> Place:
    return Place(at, _voxel(vol, at), **more)


def _offsets(vol: HKLVolume, at: tuple[float, float, float]) -> np.ndarray:
    """(δh, δk, δl) of every voxel of the grid from *at*: shape (nh, nk, nl, 3)."""
    grids = np.meshgrid(vol.h_axis - at[0], vol.k_axis - at[1], vol.l_axis - at[2], indexing="ij")
    return np.stack(grids, axis=-1)


def _inside(quad: np.ndarray) -> np.ndarray:
    """``quad ≤ 1``, on a grid where no voxel sits on the surface (a voxel
    there could fall either way by a rounding error, in the module or here)."""
    assert float(np.abs(quad - 1.0).min()) > 1e-9
    assert (quad <= 1.0).any()
    return quad <= 1.0


def _punched(fp: Footprints, vol: HKLVolume, items: list, **more: Any) -> np.ndarray:
    keep = np.ones(vol.shape, dtype=bool)
    fp.carve(keep, items, **more)
    return ~keep


def _q_distance(shape: np.ndarray, ub: np.ndarray, direction: tuple[float, float, float]) -> float:
    """How far (Å⁻¹) the hole ``δᵀ·shape·δ ≤ 1`` reaches along the hkl
    *direction* d: δ = t·d meets the surface at t = 1/√(dᵀ·shape·d), a
    distance t·|UB·d| in Q."""
    d = np.asarray(direction, dtype=np.float64)
    return float(np.linalg.norm(ub @ d) / np.sqrt(d @ shape @ d))


class _Profile:
    """A learned profile that reaches fixed distances, and records what it was asked."""

    def __init__(self, distances: tuple[float, float, float]) -> None:
        self.distances = np.asarray(distances, dtype=np.float64)
        self.asked: list[tuple[float, float]] = []

    def radii(self, q_abs: float, level: float) -> np.ndarray:
        self.asked.append((q_abs, level))
        return self.distances


# ---------------------------------------------------------------------------
# The default radii: one home
# ---------------------------------------------------------------------------


def test_the_default_radii_are_the_ones_they_were():
    assert RESOLUTION_RADII_Q == (0.097, 0.072, 0.115)
    assert max(RESOLUTION_RADII_Q) == 0.115  # the largest: what the Laue check and the sensing take


def test_every_default_is_the_one_constant():
    assert BraggRemover().punch_spherical_radii is RESOLUTION_RADII_Q
    assert PunchParams().punch_spherical_radii is RESOLUTION_RADII_Q
    assert PunchParams().punch_q_radii is RESOLUTION_RADII_Q
    default = inspect.signature(bragg_mask).parameters["punch_spherical_radii"].default
    assert default is RESOLUTION_RADII_Q


def test_a_request_that_sets_one_radius_keeps_the_defaults_other_two():
    schemas = pytest.importorskip("nebula3d.server.schemas")  # needs the server's extras
    from nebula3d.server.params import build_params

    request = SimpleNamespace(flatten_enabled=True,
                              params=schemas.StageParamsIn(punch_spherical_radius_theta=0.05))
    assert build_params(request).punch.punch_spherical_radii == (0.097, 0.05, 0.115)
    # with no radii set on the punch, the same from the constant
    assert RESOLUTION_RADII_Q[1] == 0.072


def test_a_footprint_and_a_peak_record_carry_no_instance_dictionary():
    """A punch holds a footprint and a record for every peak: thousands on a
    large volume.  With slots each is its fields and nothing more."""
    from nebula3d.analysis.bragg import _PeakPunch

    peak = _PeakPunch(ih=0, ik=0, il=0, intensity=1.0, center_hkl=(0.0, 0.0, 0.0),
                      footprint=Footprint.fixed(np.eye(3)))
    for value in (peak, peak.footprint, Footprint.box((0.1, 0.1, 0.1)),
                  Measured(), Place((0.0, 0.0, 0.0), (0, 0, 0))):
        assert not hasattr(value, "__dict__"), type(value).__name__
    # the extent of a shape is worked out when asked, not kept
    assert peak.footprint.extent == (1.0, 1.0, 1.0)


def test_the_default_radii_are_typed_nowhere_else_in_the_package():
    """No number 0.097 or 0.072 in the package's code but in the footprint
    module (prose in docstrings and comments is not code)."""
    src = Path(__file__).resolve().parents[1] / "src" / "nebula3d"
    typed = [
        f"{path.relative_to(src)}:{node.lineno}"
        for path in sorted(src.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, float)
        and node.value in (0.097, 0.072)
    ]
    assert typed and all(where.startswith("analysis/footprint.py:") for where in typed), typed


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------


def test_a_settings_object_without_a_field_is_a_type_error_naming_it():
    settings = _settings()
    del settings.margin
    with pytest.raises(TypeError, match="'margin'"):
        Footprints(_volume(CUBIC), settings)


def test_an_override_of_no_setting_is_a_type_error():
    with pytest.raises(TypeError, match="'marginn'"):
        Footprints(_volume(CUBIC), _settings(), marginn=0.1)


def test_the_settings_are_read_once_and_an_override_replaces_a_field():
    vol, settings = _volume(CUBIC), _settings()
    fp = Footprints(vol, settings)
    wide = Footprints(vol, settings, punch_spherical_radii=(0.2, 0.2, 0.2))
    settings.punch_spherical_radii = (0.3, 0.3, 0.3)  # after binding: not read again
    np.testing.assert_allclose(fp.size((2.0, 0.0, 0.0)).extent,
                               (R_RHO / A, R_PHI / A, R_THETA / A), rtol=1e-12)
    np.testing.assert_allclose(wide.size((2.0, 0.0, 0.0)).extent, (0.25, 0.25, 0.25), rtol=1e-12)


def test_the_steps_are_the_grids_and_one_for_an_axis_of_one_voxel():
    vol = HKLVolume.from_arrays(np.zeros((5, 1, 3)), (0.0, 1.0), (0.0, 0.0), (2.0, 1.0),
                                ub_matrix=CUBIC.copy())
    assert Footprints(vol, _settings()).steps == pytest.approx((0.25, 1.0, -0.5))


# ---------------------------------------------------------------------------
# The spherical frame
# ---------------------------------------------------------------------------


def test_the_frame_on_a_cubic_cell_is_the_grids_axes():
    fp = Footprints(_volume(CUBIC), _settings())
    rho, theta, phi = fp.frame((2.0, 0.0, 0.0))
    # ρ̂ = Q̂ = x; φ̂ = ẑ × ρ̂ = z × x = y; θ̂ = φ̂ × ρ̂ = y × x = −z
    np.testing.assert_allclose(rho, (1.0, 0.0, 0.0), atol=1e-15)
    np.testing.assert_allclose(phi, (0.0, 1.0, 0.0), atol=1e-15)
    np.testing.assert_allclose(theta, (0.0, 0.0, -1.0), atol=1e-15)
    # On the pole (Q ∥ c*) the azimuth is taken from a*: φ̂ = x × z = −y, θ̂ = −y × z = −x
    rho, theta, phi = fp.frame((0.0, 0.0, 2.0))
    np.testing.assert_allclose(rho, (0.0, 0.0, 1.0), atol=1e-15)
    np.testing.assert_allclose(phi, (0.0, -1.0, 0.0), atol=1e-15)
    np.testing.assert_allclose(theta, (-1.0, 0.0, 0.0), atol=1e-15)
    assert fp.frame((0.0, 0.0, 0.0)) is None


def test_the_frame_is_read_only_and_follows_a_ub_changed_in_place():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    first = fp.frame((2.0, 0.0, 0.0))
    for axis in first:
        with pytest.raises(ValueError, match="read-only"):
            axis[0] = 5.0
    # a quarter turn about z, written into the same array: a* now along y
    vol.ub_matrix[:] = A * np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    np.testing.assert_allclose(fp.frame((2.0, 0.0, 0.0))[0], (0.0, 1.0, 0.0), atol=1e-15)
    # the frame handed out before is not rewritten
    np.testing.assert_allclose(first[0], (1.0, 0.0, 0.0), atol=1e-15)


# ---------------------------------------------------------------------------
# (a) A cubic cell: closed-form ellipsoids
# ---------------------------------------------------------------------------


def test_cubic_node_ellipsoid_is_the_closed_form():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at = (2.0, 0.0, 0.0)
    f = fp.size(at)
    # At (2, 0, 0): ρ̂ along H, φ̂ along K, θ̂ along L, each r.l.u. being |a*| Å⁻¹.
    extent = (R_RHO / A, R_PHI / A, R_THETA / A)
    assert (f.kind, f.final) == ("resolution", False)
    np.testing.assert_allclose(f.shape, np.diag([1.0 / r**2 for r in extent]),
                               rtol=1e-12, atol=1e-9)
    np.testing.assert_allclose(f.extent, extent, rtol=1e-12)
    assert fp.size((0.0, 0.0, 0.0)) is None  # no radial direction at the origin

    d = _offsets(vol, at)
    expected = _inside((d[..., 0] / extent[0]) ** 2 + (d[..., 1] / extent[1]) ** 2
                       + (d[..., 2] / extent[2]) ** 2)
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)
    # no footprint at all is the node ellipsoid too
    np.testing.assert_array_equal(_punched(fp, vol, [(None, _place(vol, at), False)]), expected)


def test_the_aperture_scales_every_radius_of_the_node_ellipsoid():
    fp = Footprints(_volume(CUBIC), _settings())
    np.testing.assert_allclose(fp.size((2.0, 0.0, 0.0), scale=0.5).extent,
                               (0.5 * R_RHO / A, 0.5 * R_PHI / A, 0.5 * R_THETA / A), rtol=1e-12)


def test_cubic_profile_footprint_is_the_closed_form():
    vol = _volume(CUBIC)
    at = (2.0, 0.0, 0.0)
    profile = _Profile((0.30, 0.05, 0.20))  # Å⁻¹ along ρ̂, θ̂, φ̂
    fp = Footprints(vol, _settings(profile_max_radius_q=0.25, margin=0.01))
    f = fp.size(at, Measured(amp=120.0, noise=2.0, profile=profile))
    # the tail meets 3 × the noise where the profile is 3·2/120; |Q| = 2·|a*|
    assert profile.asked == [(pytest.approx(2 * A), pytest.approx(0.05))]
    # ρ: 0.30 capped at 0.25; θ: 0.05 floored at the resolution's 0.072; φ: 0.20; each + 0.01
    radii_q = (0.25 + 0.01, R_THETA + 0.01, 0.20 + 0.01)  # ρ̂ (H), θ̂ (L), φ̂ (K)
    extent = (radii_q[0] / A, radii_q[2] / A, radii_q[1] / A)
    assert (f.kind, f.final) == ("profile", True)
    np.testing.assert_allclose(f.shape, np.diag([1.0 / r**2 for r in extent]),
                               rtol=1e-12, atol=1e-9)

    d = _offsets(vol, at)
    expected = _inside((d[..., 0] / extent[0]) ** 2 + (d[..., 1] / extent[1]) ** 2
                       + (d[..., 2] / extent[2]) ** 2)
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)


def test_profile_floor_beats_a_cap_below_it_and_no_excess_asks_for_the_whole_profile():
    vol = _volume(CUBIC)
    profile = _Profile((0.30, 0.05, 0.20))
    fp = Footprints(vol, _settings(profile_max_radius_q=0.05))
    f = fp.size((2.0, 0.0, 0.0), Measured(amp=0.0, noise=2.0, profile=profile))
    assert profile.asked[0][1] == np.inf  # no excess: the level no profile reaches
    # the cap is never under the largest resolution radius: 0.30 → 0.115, 0.05 → 0.072, 0.20 → 0.115
    np.testing.assert_allclose(f.extent, (R_PHI / A, R_PHI / A, R_THETA / A), rtol=1e-12)
    # no frame at the origin: no profile footprint
    assert fp.size((0.0, 0.0, 0.0), Measured(amp=120.0, noise=2.0, profile=profile)) is None


def test_cubic_own_width_footprint_is_the_closed_form():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at = (2.0, 0.0, 0.0)
    fwhm = np.array([0.11, 0.21, 0.32])
    # The level is 3 × 2 = 6, and the excess 16 × it: a Gaussian of full width w at half
    # maximum falls to 1/16 at a distance w (to 1/2 at w/2, and each doubling of the
    # distance squares the factor: 1/2 → 1/16).
    f = fp.size(at, Measured(amp=96.0, noise=2.0, fwhm=fwhm, reference=np.full(3, 0.05)))
    assert (f.kind, f.final) == ("own", True)
    np.testing.assert_allclose(f.shape, np.diag(1.0 / fwhm**2), rtol=1e-12)
    np.testing.assert_allclose(f.extent, fwhm, rtol=1e-12)

    d = _offsets(vol, at)
    expected = _inside((d[..., 0] / 0.11) ** 2 + (d[..., 1] / 0.21) ** 2 + (d[..., 2] / 0.32) ** 2)
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)


def test_a_final_footprint_is_cut_as_it_is():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings(intensity_scale=True, margin=0.03, phi_tail_hkl=0.1))
    at = (2.0, 0.0, 0.0)
    f = fp.size(at, Measured(amp=96.0, noise=2.0, fwhm=np.array([0.11, 0.21, 0.32]),
                             reference=np.full(3, 0.05)))
    cut = fp.cut(f, _place(vol, at, intensity=800.0), reference=100.0)
    assert cut.footprint is f  # no intensity scale, tail or second margin
    again = fp.cut(cut.footprint, _place(vol, at, intensity=800.0), reference=100.0)
    assert again.box == cut.box
    np.testing.assert_array_equal(again.body, cut.body)


# ---------------------------------------------------------------------------
# (b) A hexagonal cell
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("frame", [
    dict(punch_spherical_radii=(0.173, 0.173, 0.173)),
    dict(punch_frame="q", punch_q_radius=0.173),
    dict(punch_frame="q", punch_q_radii=(0.173, 0.173, 0.173)),
])
def test_hexagonal_equal_radii_are_the_q_sphere_in_both_frames(frame):
    r = 0.173  # no voxel of the grid is at this distance from the centre
    vol = _volume(HEXAGONAL, h=(0.0, 2.0), k=(-1.0, 1.0), l=(0.0, 2.0))
    fp = Footprints(vol, _settings(**frame))
    at = (1.0, 0.0, 1.0)
    f = fp.size(at)
    # G* = UBᵀ·UB by hand: a*·a* = b*·b* = A², a*·b* = A²·cos 60°, c*·c* = C²
    metric = np.array([[A * A, A * A / 2, 0.0], [A * A / 2, A * A, 0.0], [0.0, 0.0, C * C]])
    np.testing.assert_allclose(f.shape, metric / r**2, rtol=1e-12, atol=1e-9)
    # The sphere's bounding box along H is wider than r/|a*|: the plane of constant H that
    # touches it is r from the centre along its normal, which is at 30° to a*.
    assert f.extent[0] == pytest.approx(r / (A * np.sin(np.radians(60.0))), rel=1e-12)
    assert f.extent[0] == pytest.approx(1.1547 * r / A, rel=1e-4)
    assert f.extent[2] == pytest.approx(r / C, rel=1e-12)

    # Brute force: δQ = δh·a* + δk·b* + δl·c* written out, |δQ| ≤ r.
    d = _offsets(vol, at)
    qx = A * d[..., 0] + A / 2 * d[..., 1]
    qy = A * np.sqrt(3.0) / 2 * d[..., 1]
    qz = C * d[..., 2]
    expected = _inside((qx * qx + qy * qy + qz * qz) / r**2)
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)


def _hexagonal_own_width() -> tuple[np.ndarray, float]:
    """An own-width footprint on the hexagonal cell whose widths along a* and
    b* are the same in Q, and that width as a radius r (Å⁻¹)."""
    vol = _volume(HEXAGONAL, h=(0.0, 2.0), k=(-1.0, 1.0), l=(0.0, 2.0))
    fwhm = np.array([0.2, 0.2, 0.3])  # r.l.u.; |a*| = |b*|, so 0.2·A Å⁻¹ along each
    f = Footprints(vol, _settings()).size(
        (1.0, 0.0, 1.0), Measured(amp=96.0, noise=2.0, fwhm=fwhm, reference=np.full(3, 0.05)))
    return f.shape, 0.2 * A


def test_hexagonal_own_width_is_the_metric_form():
    """THY-113 P0-A: on an oblique cell the own-width footprint reaches each
    axis's radius in the reciprocal metric, ``A_ij = G*_ij / (R_i·R_j)`` with
    ``R_i`` the radius along axis i in Å⁻¹, the form ``punch_q_radii`` sizes
    its hole by.  Here the radii are (0.2, 0.2, 0.3) r.l.u., the widths
    themselves (amp / level = 16, and σ·√(2·ln 16) is the FWHM), so
    R = (0.2·A, 0.2·A, 0.3·C) Å⁻¹, with G* by hand as above.  Before the fix
    the shape was diag(1/0.2², 1/0.2², 1/0.3²), which on this cell reached
    r·√(3/2) along a* + b* and r/√2 along a* − b*."""
    shape, r = _hexagonal_own_width()
    metric = np.array([[A * A, A * A / 2, 0.0], [A * A / 2, A * A, 0.0], [0.0, 0.0, C * C]])
    radii_q = np.array([0.2 * A, 0.2 * A, 0.3 * C])
    np.testing.assert_allclose(shape, metric / np.outer(radii_q, radii_q), rtol=1e-12, atol=1e-12)
    # written out: [[1/0.2², cos 60°/0.2², 0], [cos 60°/0.2², 1/0.2², 0], [0, 0, 1/0.3²]]
    np.testing.assert_allclose(shape, [[25.0, 12.5, 0.0], [12.5, 25.0, 0.0], [0.0, 0.0, 1 / 0.09]],
                               rtol=1e-12, atol=1e-12)
    assert _q_distance(shape, HEXAGONAL, (1, 0, 0)) == pytest.approx(r, rel=1e-12)
    assert _q_distance(shape, HEXAGONAL, (0, 1, 0)) == pytest.approx(r, rel=1e-12)
    assert _q_distance(shape, HEXAGONAL, (0, 0, 1)) == pytest.approx(0.3 * C, rel=1e-12)


def test_hexagonal_own_width_of_equal_q_widths_is_round_in_the_plane():
    shape, r = _hexagonal_own_width()
    assert _q_distance(shape, HEXAGONAL, (1, 1, 0)) == pytest.approx(r, rel=1e-9)
    assert _q_distance(shape, HEXAGONAL, (1, -1, 0)) == pytest.approx(r, rel=1e-9)


# A monoclinic cell, b unique, β = 120°: a* and c* at 60°, |a*| = |c*| = A, |b*| = C.
# a* along x, b* along y, c* in the x–z plane.
MONOCLINIC = np.array([[A, 0.0, A / 2], [0.0, C, 0.0], [0.0, 0.0, A * np.sqrt(3.0) / 2]])


@pytest.mark.parametrize("cell", ["hexagonal", "monoclinic"])
def test_own_width_punch_on_an_oblique_cell_is_the_q_ellipsoid_voxel_by_voxel(cell):
    """The own-width hole an oblique cell's punch cuts, against every voxel of
    the grid judged from the definition.  Radii (r_h, r_k, r_l) = the widths
    (0.213, 0.187, 0.317) r.l.u. (amp / level = 16, as above; off the grid's
    0.05 steps, so no voxel sits on the surface) reach rᵢ·|a*ᵢ| Å⁻¹ along
    each axis, and a voxel at offset δ is inside when ``|Σᵢ (δᵢ/rᵢ)·êᵢ| ≤ 1``,
    êᵢ the unit reciprocal axes, here written out with the cell's angles by
    hand (60° in its oblique plane, 90° elsewhere)."""
    ub = HEXAGONAL if cell == "hexagonal" else MONOCLINIC
    vol = _volume(ub, h=(0.0, 2.0), k=(-1.0, 1.0), l=(0.0, 2.0))
    at = (1.0, 0.0, 1.0)
    fwhm = np.array([0.213, 0.187, 0.317])
    fp = Footprints(vol, _settings())
    f = fp.size(at, Measured(amp=96.0, noise=2.0, fwhm=fwhm, reference=np.full(3, 0.05)))
    assert f.kind == "own"
    u = _offsets(vol, at) / fwhm  # δᵢ / rᵢ
    if cell == "hexagonal":
        # ê_a = (1, 0, 0), ê_b = (cos 60°, sin 60°, 0), ê_c = (0, 0, 1)
        x, y, z = u[..., 0] + 0.5 * u[..., 1], np.sqrt(3.0) / 2 * u[..., 1], u[..., 2]
    else:
        # ê_a = (1, 0, 0), ê_b = (0, 1, 0), ê_c = (cos 60°, 0, sin 60°)
        x, y, z = u[..., 0] + 0.5 * u[..., 2], u[..., 1], np.sqrt(3.0) / 2 * u[..., 2]
    expected = _inside(x * x + y * y + z * z)
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)


def test_own_width_on_a_right_angled_cell_is_diagonal_bit_for_bit():
    """Where the reciprocal axes meet at right angles (orthorhombic, three
    lengths) the own-width shape is diag(1/r²) computed as it always was: the
    metric form is the same matrix up to a rounding error, and the fix must
    not move a bit there.  amp < level, so each radius is half its width,
    exactly, and no margin."""
    vol = _volume(np.diag([A, 0.6, C]))
    fwhm = np.array([0.13, 0.21, 0.34])
    f = Footprints(vol, _settings()).size(
        (2.0, 0.0, 0.0), Measured(amp=5.0, noise=2.0, fwhm=fwhm, reference=np.full(3, 0.05)))
    assert np.array_equal(f.shape, np.diag(1.0 / (0.5 * fwhm) ** 2))


# ---------------------------------------------------------------------------
# (c) A Gaussian peak of known width, height and noise
# ---------------------------------------------------------------------------


def _own_radius(fwhm: float, amp: float, noise: float, **settings: Any) -> float:
    """The own-width footprint's radius (r.l.u.) on the cubic cell, the same width on every axis."""
    fp = Footprints(_volume(CUBIC), _settings(**settings))
    f = fp.size((2.0, 0.0, 0.0), Measured(amp=amp, noise=noise, fwhm=np.full(3, fwhm),
                                          reference=np.full(3, 0.01)))
    np.testing.assert_allclose(f.shape, np.eye(3) * f.shape[0, 0], rtol=1e-12)
    return float(1.0 / np.sqrt(f.shape[0, 0]))


def test_own_width_reach_is_where_the_gaussian_meets_the_noise_level():
    fwhm, amp, noise = 0.22, 500.0, 4.0
    level = 3.0 * noise
    # The Gaussian of that FWHM, sampled: σ from its half maximum, checked on the samples.
    sigma = fwhm / (2.0 * np.sqrt(2.0 * np.log(2.0)))
    x = np.arange(0.0, 1.0, 1e-6)
    peak = amp * np.exp(-0.5 * (x / sigma) ** 2)
    assert x[np.argmax(peak < amp / 2)] == pytest.approx(fwhm / 2, abs=2e-6)
    crossing = float(x[np.argmax(peak < level)])
    assert 0.24 < crossing < 0.27  # past half the width, inside the cap (0.5/A = 0.625)
    assert _own_radius(fwhm, amp, noise) == pytest.approx(crossing, abs=2e-6)


def test_own_width_clamps_cap_and_margin():
    half = 0.11
    # no excess over the level, or little: never under half the width
    assert _own_radius(0.22, 12.0, 4.0) == pytest.approx(half, rel=1e-12)  # amp = level
    assert _own_radius(0.22, 5.0, 4.0) == pytest.approx(half, rel=1e-12)  # amp < level
    assert _own_radius(0.22, 18.0, 4.0) == pytest.approx(half, rel=1e-12)  # 1.5 × level: 0.38·w
    # no usable noise: half the width
    assert _own_radius(0.22, 500.0, 0.0) == pytest.approx(half, rel=1e-12)
    assert _own_radius(0.22, 500.0, float("nan")) == pytest.approx(half, rel=1e-12)
    # A wide and very bright peak: the cap, 0.5 Å⁻¹ = 0.5/|a*| r.l.u.  (Width 0.4: σ = 0.17,
    # and 1e9 over a level of 12 is reached at 6.0 σ = 1.03, past the cap's 0.625.)
    assert _own_radius(0.4, 1e9, 4.0) == pytest.approx(0.5 / A, rel=1e-12)
    assert _own_radius(0.4, 1e9, 4.0, profile_max_radius_q=0.3) == pytest.approx(0.3 / A, rel=1e-12)
    # the margin (Å⁻¹) is added after the cap, and a negative one is none
    assert _own_radius(0.4, 1e9, 4.0, margin=0.04) == pytest.approx((0.5 + 0.04) / A, rel=1e-12)
    assert _own_radius(0.22, 12.0, 4.0, margin=0.04) == pytest.approx(half + 0.04 / A, rel=1e-12)
    assert _own_radius(0.22, 12.0, 4.0, margin=-1.0) == pytest.approx(half, rel=1e-12)
    # a peak wider than twice the cap keeps half its width: the cap does not cut under it
    assert _own_radius(1.6, 1e9, 4.0) == pytest.approx(0.8, rel=1e-12)
    assert _own_radius(1.6, 12.0, 4.0, margin=0.04) == pytest.approx(0.8 + 0.04 / A, rel=1e-12)


def test_own_width_is_at_least_the_reference_width_and_per_axis_in_q():
    # |a*| = |b*| = 0.8, |c*| = 0.4: the cap and the margin are longer in r.l.u. along L
    vol = _volume(np.diag([A, A, 0.4]))
    fp = Footprints(vol, _settings(margin=0.04))
    fwhm, reference = np.array([0.10, 0.50, 0.10]), np.full(3, 0.4)
    f = fp.size((2.0, 0.0, 0.0), Measured(amp=12.0, noise=4.0, fwhm=fwhm, reference=reference))
    # widths max(fwhm, reference) = (0.4, 0.5, 0.4); amp = level, so half of each, plus the margin
    np.testing.assert_allclose(f.extent, (0.2 + 0.04 / A, 0.25 + 0.04 / A, 0.2 + 0.04 / 0.4),
                               rtol=1e-12)
    # Bright enough to pass the cap on every axis (1e30 over 12: 11.5 σ = 1.96 r.l.u. for a
    # width of 0.4, past 0.5/0.4 = 1.25 along L): the cap and the margin, per axis.
    bright = fp.size((2.0, 0.0, 0.0), Measured(amp=1e30, noise=4.0, fwhm=fwhm, reference=reference))
    np.testing.assert_allclose(bright.extent, (0.54 / A, 0.54 / A, 0.54 / 0.4), rtol=1e-12)


def test_a_width_not_measured_on_every_axis_takes_the_next_rule():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    unmeasured = np.array([0.11, np.nan, 0.32])
    profile = _Profile((0.30, 0.05, 0.20))
    # a width measured on every axis comes first: the profile and the covariance are not read
    own = fp.size((2.0, 0.0, 0.0), Measured(
        amp=96.0, noise=2.0, fwhm=np.array([0.11, 0.21, 0.32]), reference=np.full(3, 0.05),
        profile=profile, cov=np.diag(np.square((0.06, 0.07, 0.05)))))
    assert own.kind == "own" and profile.asked == []
    # the profile comes before the covariance
    both = fp.size((2.0, 0.0, 0.0), Measured(amp=96.0, noise=2.0, profile=profile,
                                             cov=np.diag(np.square((0.06, 0.07, 0.05)))))
    assert both.kind == "profile"
    f = fp.size((2.0, 0.0, 0.0), Measured(amp=96.0, noise=2.0, fwhm=unmeasured,
                                          reference=np.full(3, 0.05), profile=profile))
    assert f.kind == "profile"
    assert fp.size((2.0, 0.0, 0.0), Measured(amp=96.0, noise=2.0, fwhm=unmeasured,
                                             reference=np.full(3, 0.05))) is None
    assert fp.size((2.0, 0.0, 0.0), Measured()) is None  # nothing measured: no rule applies


# ---------------------------------------------------------------------------
# The covariance footprint
# ---------------------------------------------------------------------------

# The node ellipsoid at (2, 0, 0) on the cubic cell, along H, K, L (r.l.u.): the floor.
FLOOR = np.array([R_RHO / A, R_PHI / A, R_THETA / A])


def _tilted_radii(sigmas: tuple[float, float, float], measured: dict | None = None,
                  **settings: Any) -> np.ndarray:
    """Half-extents along H, K, L of the covariance footprint of a peak whose
    covariance is diagonal, σ = *sigmas* (r.l.u.), on the cubic cell at (2, 0, 0)."""
    fp = Footprints(_volume(CUBIC), _settings(**settings))
    f = fp.size((2.0, 0.0, 0.0), Measured(cov=np.diag(np.square(sigmas)), **(measured or {})))
    assert (f.kind, f.final) == ("tilted", False)
    np.testing.assert_allclose(f.shape, np.diag(np.diag(f.shape)), atol=1e-6)  # no tilt
    return 1.0 / np.sqrt(np.diag(f.shape))


def test_covariance_footprint_between_floor_and_ceiling_is_unchanged():
    # 2.5 σ plus half a voxel (0.025 r.l.u.) along each axis; floor < each < 3 × floor
    np.testing.assert_allclose(_tilted_radii((0.06, 0.07, 0.05)), (0.175, 0.2, 0.15), rtol=1e-9)


def test_covariance_footprint_is_clipped_to_the_floor_and_the_ceiling():
    np.testing.assert_allclose(_tilted_radii((1e-4, 2e-4, 3e-4)), FLOOR, rtol=1e-9)
    np.testing.assert_allclose(_tilted_radii((1.0, 1.5, 2.0)), 3.0 * FLOOR, rtol=1e-9)
    # each principal axis on its own: under the floor, over the ceiling, between
    np.testing.assert_allclose(_tilted_radii((1e-4, 1.5, 0.05)),
                               (FLOOR[0], 3.0 * FLOOR[1], 0.15), rtol=1e-9)
    np.testing.assert_allclose(_tilted_radii((1.0, 1.5, 2.0), max_radius_scale=2.0),
                               2.0 * FLOOR, rtol=1e-9)
    np.testing.assert_allclose(
        _tilted_radii((1.0, 1.5, 2.0), integer_fit_max_radius_hkl=(0.2, 0.25, 0.3)),
        (0.2, 0.25, 0.3), rtol=1e-9)


def test_covariance_footprint_unconstrained_is_the_measured_one():
    raw = (2.5e-4 + 0.025, 3.75 + 0.025, 0.15)
    np.testing.assert_allclose(_tilted_radii((1e-4, 1.5, 0.05), {"constrain": False}), raw,
                               rtol=1e-9)
    np.testing.assert_allclose(
        _tilted_radii((1e-4, 1.5, 0.05), integer_fit_unconstrained=True), raw, rtol=1e-9)
    # the measurement's own word wins over the settings'
    np.testing.assert_allclose(
        _tilted_radii((1e-4, 1.5, 0.05), {"constrain": True}, integer_fit_unconstrained=True),
        (FLOOR[0], 3.0 * FLOOR[1], 0.15), rtol=1e-9)
    np.testing.assert_allclose(
        _tilted_radii((0.06, 0.07, 0.05), integer_fit_radius_n_sigma=2.0),
        (0.145, 0.165, 0.125), rtol=1e-9)


def test_covariance_footprint_does_not_depend_on_how_the_crystal_is_turned():
    # A rigid rotation of Q leaves a hole described in hkl where it was.
    cov = np.array([[0.004, 0.001, -0.0005], [0.001, 0.006, 0.002], [-0.0005, 0.002, 0.003]])
    angle = np.radians(37.0)
    turn_z = np.array([[np.cos(angle), -np.sin(angle), 0.0], [np.sin(angle), np.cos(angle), 0.0],
                       [0.0, 0.0, 1.0]])
    turn_x = np.array([[1.0, 0.0, 0.0], [0.0, np.cos(1.1), -np.sin(1.1)],
                       [0.0, np.sin(1.1), np.cos(1.1)]])
    settings = _settings(punch_frame="q", punch_q_radius=0.12)
    shapes = [Footprints(_volume(ub), settings).size((2.0, 0.0, 0.0), Measured(cov=cov)).shape
              for ub in (HEXAGONAL, turn_x @ turn_z @ HEXAGONAL)]
    np.testing.assert_allclose(shapes[1], shapes[0], rtol=1e-9, atol=1e-9)


def test_covariance_footprint_at_the_origin_needs_its_own_floor():
    vol = _volume(CUBIC, h=(-1.0, 1.0))
    fp = Footprints(vol, _settings())
    cov = np.diag(np.square((1e-4, 1.5, 0.05)))
    assert fp.size((0.0, 0.0, 0.0), Measured(cov=cov)) is None  # no node ellipsoid there
    floor, ceiling = np.diag(np.square((0.1, 0.1, 0.1))), np.diag(np.square((0.3, 0.3, 0.3)))
    f = fp.size((0.0, 0.0, 0.0), Measured(cov=cov, floor=floor, ceiling=ceiling, constrain=True))
    np.testing.assert_allclose(f.extent, (0.1, 0.3, 0.15), rtol=1e-9)


def test_the_ceiling_and_the_window_it_gives():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    ceiling = fp.ceiling((2.0, 0.0, 0.0))
    np.testing.assert_allclose(ceiling, np.diag(np.square(3.0 * FLOOR)), rtol=1e-12, atol=1e-15)
    assert fp.ceiling((0.0, 0.0, 0.0)) is None
    np.testing.assert_allclose(
        Footprints(vol, _settings(integer_fit_max_radius_hkl=(0.2, 0.25, 0.3))).ceiling(
            (2.0, 0.0, 0.0)), np.diag(np.square((0.2, 0.25, 0.3))), rtol=1e-12)
    # 3 × floor = (0.364, 0.431, 0.27) r.l.u. = 7.3, 8.6, 5.4 voxels: 8, 9, 6 and one more
    assert fp.window((20, 20, 20), ceiling) == (slice(11, 30), slice(10, 31), slice(13, 28))
    assert fp.window((2, 38, 20), ceiling) == (slice(0, 12), slice(28, 41), slice(13, 28))


# ---------------------------------------------------------------------------
# Finishing: intensity scale, margin, φ-tail
# ---------------------------------------------------------------------------

TILTED = np.diag(1.0 / np.square((0.2, 0.25, 0.15)))  # axes along H, K, L, for a closed form


def _finished(at: tuple[float, float, float], footprint: Footprint | None,
              intensity: float = float("nan"), reference: float | None = None,
              **settings: Any) -> Footprint:
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings(**settings))
    return fp.cut(footprint, _place(vol, at, intensity=intensity), reference=reference).footprint


@pytest.mark.parametrize(("intensity", "reference", "factor"), [
    (800.0, 100.0, 2.0),  # ∛8
    (2700.0, 100.0, 3.0),  # ∛27, the clamp's edge
    (1e6, 100.0, 3.0),  # ∛10⁴ ≈ 21.5, clamped at max_radius_scale
    (50.0, 100.0, 1.0),  # under the reference: never smaller
    (float("nan"), 100.0, 1.0),  # no intensity (every node punched): no scaling
])
def test_intensity_scales_every_radius_by_its_cube_root(intensity, reference, factor):
    at = (2.0, 0.0, 0.0)
    node = _finished(at, None, intensity, reference, intensity_scale=True)
    assert (node.kind, node.final) == ("resolution", True)
    np.testing.assert_allclose(node.extent, factor * FLOOR, rtol=1e-9)
    tilted = _finished(at, Footprint("tilted", TILTED, False), intensity, reference,
                       intensity_scale=True)
    assert (tilted.kind, tilted.final) == ("tilted", True)
    np.testing.assert_allclose(tilted.extent, factor * np.array([0.2, 0.25, 0.15]), rtol=1e-9)


def test_without_the_setting_intensity_scales_nothing():
    for reference in (100.0, None):
        np.testing.assert_allclose(_finished((2.0, 0.0, 0.0), None, 800.0, reference).extent,
                                   FLOOR, rtol=1e-12)


def test_the_intensity_scale_without_its_reference_raises():
    with pytest.raises(ValueError, match="scaling reference"):
        _finished((2.0, 0.0, 0.0), None, 800.0, None, intensity_scale=True)
    # a final footprint is not scaled, so it needs none
    f = Footprint.fixed(TILTED)
    assert _finished((2.0, 0.0, 0.0), f, 800.0, None, intensity_scale=True) is f


def test_the_margin_adds_to_every_radius_in_q():
    at, m = (2.0, 0.0, 0.0), 0.02
    np.testing.assert_allclose(_finished(at, None, margin=m).extent, FLOOR + m / A, rtol=1e-9)
    np.testing.assert_allclose(_finished(at, Footprint("tilted", TILTED, False), margin=m).extent,
                               np.array([0.2, 0.25, 0.15]) + m / A, rtol=1e-9)
    # after the intensity scale, not scaled with it
    np.testing.assert_allclose(
        _finished(at, None, 800.0, 100.0, margin=m, intensity_scale=True).extent,
        2.0 * FLOOR + m / A, rtol=1e-9)
    np.testing.assert_allclose(_finished(at, None, margin=-1.0).extent, FLOOR, rtol=1e-12)


def test_the_tail_grows_only_the_ring_tangent():
    # At (2, 1, 0) on the cubic cell the K–L ring's radial direction is K and its tangent L.
    at, t = (2.0, 1.0, 0.0), 0.06
    f = _finished(at, Footprint("tilted", TILTED, False), phi_tail_hkl=t)
    np.testing.assert_allclose(f.shape, np.diag(1.0 / np.square((0.2, 0.25, 0.15 + t))),
                               rtol=1e-9, atol=1e-9)
    # with the intensity scale the tail is scaled too
    f = _finished(at, Footprint("tilted", TILTED, False), 800.0, 100.0, phi_tail_hkl=t,
                  intensity_scale=True)
    np.testing.assert_allclose(f.extent, (0.4, 0.5, 0.3 + 2.0 * t), rtol=1e-9)
    # At (2, 0, 1) the tangent is K.
    f = _finished((2.0, 0.0, 1.0), Footprint("tilted", TILTED, False), phi_tail_hkl=t)
    np.testing.assert_allclose(f.extent, (0.2, 0.25 + t, 0.15), rtol=1e-9)


def test_where_the_frame_is_undefined_the_footprint_is_the_base_ellipsoids_box():
    vol = _volume(CUBIC, h=(-1.0, 1.0))
    at = (0.0, 0.0, 0.0)
    fp = Footprints(vol, _settings(margin=0.02, intensity_scale=True))
    # The base ellipsoid is the node ellipsoid at (1, 0, 0): along H, K, L as at (2, 0, 0).
    np.testing.assert_allclose(fp.box_extent, FLOOR, rtol=1e-12)
    cut = fp.cut(None, _place(vol, at, intensity=800.0), reference=100.0)
    f = cut.footprint
    assert (f.kind, f.shape, f.final) == ("box", None, True)
    extent = 2.0 * FLOOR + 0.02 / A
    np.testing.assert_allclose(f.extent, extent, rtol=1e-12)
    d = _offsets(vol, at)
    expected = _inside((d[..., 0] / extent[0]) ** 2 + (d[..., 1] / extent[1]) ** 2
                       + (d[..., 2] / extent[2]) ** 2)
    np.testing.assert_array_equal(
        _punched(fp, vol, [(None, _place(vol, at, intensity=800.0), False)], reference=100.0),
        expected)


def test_a_box_with_a_tail_is_the_union_with_the_ring_tangent_ellipsoid():
    # At (2, 1, 0): radial K, tangent L.  The second ellipsoid has the box's radii along H
    # and the radial direction and the L radius + the tail along the tangent.
    vol = _volume(CUBIC, k=(0.0, 2.0))
    fp = Footprints(vol, _settings())
    at = (2.0, 1.0, 0.0)
    f = Footprint.box((0.11, 0.11, 0.11), tail=0.1)
    assert (f.kind, f.final, f.extent, f.tail) == ("box", True, (0.11, 0.11, 0.11), 0.1)
    d = _offsets(vol, at)
    ball = _inside((d[..., 0] ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2) / 0.11**2)
    long = _inside((d[..., 0] / 0.11) ** 2 + (d[..., 1] / 0.11) ** 2 + (d[..., 2] / 0.21) ** 2)
    assert (long & ~ball).any()
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), ball | long)


# ---------------------------------------------------------------------------
# (d) Cutting
# ---------------------------------------------------------------------------

# A tilted hole: principal radii 0.30, 0.18 and 0.12 r.l.u. along three orthogonal
# directions that are none of the grid's axes.
_AXES = np.array([[2.0, 1.0, 0.0], [-1.0, 2.0, 1.0], [1.0, -2.0, 5.0]])
_AXES = _AXES / np.linalg.norm(_AXES, axis=1)[:, None]
SLANTED = sum(np.outer(v, v) / r**2 for v, r in zip(_AXES, (0.30, 0.18, 0.12)))


def _quadratic(d: np.ndarray, shape: np.ndarray) -> np.ndarray:
    return np.einsum("...i,ij,...j->...", d, shape, d)


def _swept_quadratic(d: np.ndarray, shape: np.ndarray, segment: np.ndarray) -> np.ndarray:
    """min over t ∈ [−1, 1] of (δ − t·s)ᵀ·A·(δ − t·s), by trying 801 values of t."""
    best = np.full(d.shape[:-1], np.inf)
    for t in np.linspace(-1.0, 1.0, 801):
        best = np.minimum(best, _quadratic(d - t * segment, shape))
    return best


def test_the_window_holds_the_whole_hole():
    assert np.allclose(_AXES @ _AXES.T, np.eye(3), atol=1e-12)  # the directions are orthogonal
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at = (2.02, -0.01, 0.03)  # off the voxel centres
    f = Footprint.fixed(SLANTED)
    assert (f.kind, f.final) == ("tilted", True)
    cut = fp.cut(f, _place(vol, at))
    expected = _inside(_quadratic(_offsets(vol, at), SLANTED))  # over the whole grid
    np.testing.assert_array_equal(_punched(fp, vol, [(f, _place(vol, at), False)]), expected)
    np.testing.assert_array_equal(cut.body, expected[cut.box])
    assert cut.guard is None
    np.testing.assert_array_equal(cut.taken, cut.body)


def test_the_window_is_the_bounding_box_in_voxels_and_stops_at_the_grids_edge():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    f = Footprint.box((0.21, 0.16, 0.11))  # 4.2, 3.2 and 2.2 voxels: 5, 4 and 3
    assert fp.cut(f, Place((2.0, 0.0, 0.0), (20, 20, 20))).box == (
        slice(15, 26), slice(16, 25), slice(17, 24))
    assert fp.cut(f, Place((1.0, 1.0, 0.0), (0, 40, 20))).box == (
        slice(0, 6), slice(36, 41), slice(17, 24))


def test_a_stretched_footprint_is_the_capsule():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at, stretch = (2.02, -0.01, 0.03), (0.15, -0.10, 0.05)
    f = Footprint.fixed(SLANTED)
    swept = _swept_quadratic(_offsets(vol, at), SLANTED, np.asarray(stretch))
    punched = _punched(fp, vol, [(f, _place(vol, at, stretch=stretch), False)])
    # Sampling t overestimates the minimum by under 1e-4 here: judge the voxels clear of
    # the surface.
    clear = np.abs(swept - 1.0) > 1e-3
    assert (swept[clear] <= 1.0).sum() > 100 and clear.mean() > 0.99
    np.testing.assert_array_equal(punched[clear], (swept <= 1.0)[clear])
    # It holds the hole at the centre and at both ends of the segment, and more than the hole.
    d = _offsets(vol, at)
    for t in (-1.0, 0.0, 1.0):
        end = _quadratic(d - t * np.asarray(stretch), SLANTED) <= 1.0 - 1e-9
        assert punched[end].all()
    assert punched.sum() > _punched(fp, vol, [(f, _place(vol, at), False)]).sum()
    # A box has no capsule: it is cut unstretched.
    box = Footprint.box((0.21, 0.16, 0.11))
    np.testing.assert_array_equal(
        _punched(fp, vol, [(box, _place(vol, at, stretch=stretch), False)]),
        _punched(fp, vol, [(box, _place(vol, at), False)]))


def test_the_sweeps_region_and_round_ones_hole_on_its_window():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at, segment = (2.0, 0.0, 0.0), np.array([0.12, 0.0, -0.07])
    radii = np.array([0.21, 0.16, 0.11])
    f = Footprint.fixed(np.diag(1.0 / radii**2))
    region = fp.cut(f, _place(vol, at), pad=3, segment=segment)
    # half-widths: radius + |segment| = 0.33, 0.16, 0.18 r.l.u. = 6.6, 3.2, 3.6 voxels:
    # 7, 4, 4, and the pad of 3
    assert region.box == (slice(10, 31), slice(13, 28), slice(13, 28))
    assert region.footprint is f
    d = _offsets(vol, at)[region.box]
    swept = _swept_quadratic(d, f.shape, segment)
    clear = np.abs(swept - 1.0) > 1e-3
    np.testing.assert_array_equal(region.body[clear], (swept <= 1.0)[clear])

    # Round 1's own hole on that window: the ellipsoid, or the capsule it was stretched to.
    own = fp.cut(f, _place(vol, at), box=region.box)
    assert own.box == region.box
    np.testing.assert_array_equal(own.body, _inside(_quadratic(d, f.shape)))
    stretch = (0.05, 0.02, 0.0)
    stretched = fp.cut(f, _place(vol, at, stretch=stretch), box=region.box)
    swept1 = _swept_quadratic(d, f.shape, np.asarray(stretch))
    clear1 = np.abs(swept1 - 1.0) > 1e-3
    np.testing.assert_array_equal(stretched.body[clear1], (swept1 <= 1.0)[clear1])

    with pytest.raises(ValueError, match="box footprint"):
        fp.cut(Footprint.box((0.2, 0.2, 0.2)), _place(vol, at), pad=3, segment=segment)


def test_the_unstretched_hole_is_the_same_voxels_as_the_punch_cut():
    """The punch cuts an unstretched hole with the ellipsoid kernel, the sweep
    reads it with the capsule kernel and a zero segment (kept apart in the
    module): both are the voxels of the quadratic form."""
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    at = (2.02, -0.01, 0.03)
    f = Footprint.fixed(SLANTED)
    punch = fp.cut(f, _place(vol, at))
    sweep = fp.cut(f, _place(vol, at), box=punch.box)
    expected = _inside(_quadratic(_offsets(vol, at), SLANTED))[punch.box]
    np.testing.assert_array_equal(punch.body, expected)
    np.testing.assert_array_equal(sweep.body, expected)


H_ONLY = (np.array([1, 0, 0]),)
# H, K and H + K: the planes a sixfold axis along c makes of the integer-H planes
SIXFOLD = (np.array([1, 0, 0]), np.array([0, 1, 0]), np.array([1, 1, 0]))


@pytest.mark.parametrize("forms", [H_ONLY, SIXFOLD])
def test_the_h_guard_keeps_the_cut_in_its_slabs(forms):
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings(integer_h_guard_hkl=0.12), h_forms=forms)
    at = node = (2.0, 0.0, 0.0)
    f = Footprint.box((0.42, 0.42, 0.42))
    place = _place(vol, at, node=node)
    punched = _punched(fp, vol, [(f, place, False)])

    d = _offsets(vol, at)
    h, k = np.meshgrid(vol.h_axis, vol.k_axis, indexing="ij")
    slab = np.abs(h - 2.0) <= 0.12
    if len(forms) == 3:
        slab = slab & (np.abs(k) <= 0.12) & (np.abs(h + k - 2.0) <= 0.12)
    expected = _inside((d[..., 0] ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2) / 0.42**2) \
        & slab[:, :, None]
    np.testing.assert_array_equal(punched, expected)

    def at_hkl(h: float, k: float, l: float) -> bool:
        return bool(punched[_voxel(vol, (h, k, l))])

    assert at_hkl(2.10, 0.0, 0.0)  # two voxels from the plane: inside the slab
    assert not at_hkl(2.15, 0.0, 0.0)  # three voxels, 0.15 > 0.12: kept, though inside the hole
    # (2.10, 0.10, 0): |H − 2| and |K| are inside, |H + K − 2| = 0.20 is not
    assert at_hkl(2.10, 0.10, 0.0) is (len(forms) == 1)

    cut = fp.cut(f, place)
    np.testing.assert_array_equal(cut.taken, expected[cut.box])
    assert cut.body.sum() > cut.taken.sum()  # the body is the whole hole


def test_no_guard_without_a_node_or_without_the_setting():
    vol = _volume(CUBIC)
    at = (2.0, 0.0, 0.0)
    f = Footprint.box((0.42, 0.42, 0.42))
    whole = _inside(np.square(_offsets(vol, at)).sum(axis=-1) / 0.42**2)
    guarded = Footprints(vol, _settings(integer_h_guard_hkl=0.12))
    np.testing.assert_array_equal(_punched(guarded, vol, [(f, _place(vol, at), False)]), whole)
    unguarded = Footprints(vol, _settings())
    np.testing.assert_array_equal(
        _punched(unguarded, vol, [(f, _place(vol, at, node=at), False)]), whole)


def test_carve_only_clears_and_does_not_depend_on_the_order():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings(integer_h_guard_hkl=0.12, intensity_scale=True, margin=0.01))
    rng = np.random.default_rng(7)
    start = rng.random(vol.shape) < 0.7
    protect = rng.random(vol.shape) < 0.3
    items = [
        (None, _place(vol, (2.0, 0.0, 0.0), intensity=300.0, node=(2.0, 0.0, 0.0)), False),
        (Footprint.fixed(SLANTED), _place(vol, (2.1, 0.1, 0.0), stretch=(0.1, 0.0, 0.05)), True),
        (Footprint("tilted", TILTED, False), _place(vol, (2.2, -0.1, 0.1), intensity=900.0), False),
        (Footprint.box((0.3, 0.2, 0.1), tail=0.05), _place(vol, (1.9, 0.2, -0.2)), True),
        (None, _place(vol, (1.05, 0.95, -0.9), intensity=50.0), True),  # at the grid's corner
    ]
    keep = start.copy()
    finals = fp.carve(keep, items, reference=100.0, protect=protect)
    assert [f.final for f in finals] == [True] * 5
    assert finals[1] is items[1][0] and finals[3] is items[3][0]
    assert not (keep & ~start).any()  # nothing set
    assert (start & ~keep).sum() > 1000  # and something cleared
    for order in ([4, 3, 2, 1, 0], [2, 0, 4, 1, 3]):
        shuffled = start.copy()
        fp.carve(shuffled, [items[i] for i in order], reference=100.0, protect=protect)
        np.testing.assert_array_equal(shuffled, keep)
    # one at a time, on masks of their own: the union of the cuts
    union = np.zeros(vol.shape, dtype=bool)
    for item in items:
        union |= _punched(fp, vol, [item], reference=100.0, protect=protect)
    np.testing.assert_array_equal(keep, start & ~union)


def test_protect_spares_only_the_protected_items_voxels():
    vol = _volume(CUBIC)
    fp = Footprints(vol, _settings())
    f = Footprint.box((0.21, 0.21, 0.21))
    here, there = _place(vol, (1.5, 0.0, 0.0)), _place(vol, (2.5, 0.0, 0.0))
    protect = np.zeros(vol.shape, dtype=bool)
    protect[:, 20, :] = True  # the K = 0 plane, through both holes
    punched = _punched(fp, vol, [(f, here, True), (f, there, False)], protect=protect)
    whole_here = _punched(fp, vol, [(f, here, False)])
    whole_there = _punched(fp, vol, [(f, there, False)])
    assert (whole_here & protect).any() and (whole_there & protect).any()
    np.testing.assert_array_equal(punched, (whole_here & ~protect) | whole_there)
    # without a protect mask a protected item is cut whole
    np.testing.assert_array_equal(_punched(fp, vol, [(f, here, True)]), whole_here)


# ---------------------------------------------------------------------------
# Errors: today's, with today's messages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("settings", "message"), [
    (dict(punch_spherical_radii=None), 'punch_frame="spherical" requires punch_spherical_radii'),
    (dict(punch_spherical_radii=(0.1, 0.0, 0.1)), "spherical radii must be positive"),
    (dict(punch_frame="q"), 'punch_frame="q" requires punch_q_radius or punch_q_radii'),
    (dict(punch_frame="q", punch_q_radius=0.0), "punch_q_radius must be positive"),
    (dict(punch_frame="q", punch_q_radii=(0.1, -0.1, 0.1)), "Q-space radii must be positive"),
])
def test_unusable_radii_raise_as_before(settings, message):
    fp = Footprints(_volume(CUBIC), _settings(**settings))
    with pytest.raises(ValueError, match=message):
        fp.size((2.0, 0.0, 0.0))


def test_an_own_width_without_its_reference_is_a_type_error():
    fp = Footprints(_volume(CUBIC), _settings())
    with pytest.raises(TypeError, match="reference"):
        fp.size((2.0, 0.0, 0.0), Measured(amp=96.0, noise=2.0, fwhm=np.full(3, 0.2)))
