# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Known answers through the backfill's stage function, ``pipeline.backfill``.

The stage is called as ``run_pipeline`` calls it: the punch's output (the
punched voxels masked with their Bragg values still in them, unmeasured
voxels 0, σ 0, masked, as the loader leaves them), the punch record attached
as ``_punched``, the default :class:`~nebula3d.pipeline.BackfillParams`
(the Laplace fill, a gap band of 1 voxel), a progress callback, and the
symmetry only when the input declares one.

The known answer: the default fill solves the discrete Laplace equation on
the 6-neighbour stencil (``analysis/bragg_fill._laplace_fill``), so a field
whose discrete Laplacian is zero (a ramp, x·y, x² − y², x·y·z, x³ − 3x·y²)
is its exact solution, and the fill must give back the field in every hole
and in the band around it.  The stencil leaves out the neighbours that are
unmeasured or past the box (no flux across them), so a hole touching the
box edge or unmeasured coverage keeps the field only where the field does
not change across those faces: that case uses a field independent of L, and
its edge and its unmeasured coverage are both faces normal to L.  Holes of
several sizes; one touching the l = 0 face of the box, one touching an
unmeasured slab that is open to the box faces (and so stays masked); all
clear of the origin, whose blob the direct-beam fill takes.

The symmetric case runs the stage with the symmetry (an mmm-symmetric field
and holes, ``GridSymmetry`` on the volume's grid, as ``input_symmetry``
gives it), in both memory modes: the fills averaged over each orbit are
still the field.  The other cases run without one, as for an input that
declares none.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.core import HKLVolume
from nebula3d.symmetry import GridSymmetry, laue_group

#: The unit roundoff of float64.
U64 = 2.0 ** -53
#: The fields' unit: integers times 2⁻¹⁰ are exact in float64, and so are the
#: sums of up to six of them that make the system's right-hand side.
S = 2.0 ** -10
#: The Laplace solver's stated stopping rule (``bragg_fill._pcg``): at most
#: MAXITER iterations, stopping at ‖r‖ ≤ RTOL·‖b‖.
RTOL = 1e-10
MAXITER = 10_000

#: A Bragg peak's value, left in a punched voxel by the punch.
PEAK = 50.0


@dataclass(frozen=True)
class Geometry:
    shape: tuple[int, int, int]
    origin: tuple[int, int, int]  # the index of the voxel at h = k = l = 0
    holes: tuple[tuple[slice, slice, slice], ...]  # boxes the punch took out
    unmeasured_from_l: int | None = None  # an unmeasured slab from this L index up


def _box(i: tuple[int, int], j: tuple[int, int], k: tuple[int, int]) -> tuple[slice, ...]:
    """The box of indices i[0]..i[1], j[0]..j[1], k[0]..k[1] (inclusive)."""
    return (slice(i[0], i[1] + 1), slice(j[0], j[1] + 1), slice(k[0], k[1] + 1))


GEOMETRIES = {
    # Every hole enclosed by measured voxels: Dirichlet on all its faces.
    "interior": Geometry(
        shape=(41, 45, 37), origin=(20, 22, 18),
        holes=(_box((5, 5), (6, 6), (6, 6)),  # a single voxel
               _box((4, 6), (30, 32), (25, 27)),  # 3³
               _box((28, 34), (6, 12), (24, 30)),  # 7³
               _box((30, 34), (30, 33), (5, 10)),  # 5 × 4 × 6
               _box((8, 13), (12, 14), (26, 29)))),  # 6 × 3 × 4
    # One hole on the l = 0 face of the box, one under an unmeasured slab at
    # the top of L that is open to the box faces; two enclosed.
    "edge-and-coverage": Geometry(
        shape=(41, 45, 37), origin=(20, 22, 18),
        holes=(_box((4, 8), (5, 9), (0, 3)),  # on the box edge
               _box((28, 33), (30, 35), (27, 31)),  # touching the unmeasured slab
               _box((30, 32), (6, 8), (8, 10)),  # 3³
               _box((6, 11), (32, 36), (12, 15))),  # 6 × 5 × 4
        unmeasured_from_l=32),
}


def _offsets(g: Geometry) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Integer voxel offsets from the origin, along H, K and L."""
    i, j, k = np.meshgrid(*(np.arange(n) for n in g.shape), indexing="ij")
    return i - g.origin[0], j - g.origin[1], k - g.origin[2]


def harmonic_3d(g: Geometry) -> np.ndarray:
    """A ramp, x·y, y² − z², x·y·z and x³ − 3x·y²: each has a zero discrete
    Laplacian on the 6-neighbour stencil (Δx³ = 6x = Δ(3x·y²), Δy² = 2 = Δz²)."""
    x, y, z = _offsets(g)
    return S * (3000 + 7 * x - 5 * y + 11 * z + 3 * x * y + 2 * (y * y - z * z)
                + x * y * z + (x ** 3 - 3 * x * y * y)).astype(np.float64)


def harmonic_flat_in_l(g: Geometry) -> np.ndarray:
    """The same kind of field in H and K alone: harmonic, and unchanged across
    every face normal to L."""
    x, y, _ = _offsets(g)
    return S * (1000 + 7 * x - 5 * y + 3 * x * y + 2 * (x * x - y * y)
                + (x ** 3 - 3 * x * y * y)).astype(np.float64)


def constant(g: Geometry) -> np.ndarray:
    return np.full(g.shape, 1.75)


def not_harmonic(g: Geometry) -> np.ndarray:
    """x² (its discrete Laplacian is 2): the negative control."""
    x, _, _ = _offsets(g)
    return S * (x * x).astype(np.float64)


HARMONIC = {"interior": harmonic_3d, "edge-and-coverage": harmonic_flat_in_l}


# ---------------------------------------------------------------------------
# The input, the stage, and what may change
# ---------------------------------------------------------------------------
def _masks(g: Geometry) -> tuple[np.ndarray, np.ndarray]:
    holes = np.zeros(g.shape, dtype=bool)
    for box in g.holes:
        holes[box] = True
    unmeasured = np.zeros(g.shape, dtype=bool)
    if g.unmeasured_from_l is not None:
        unmeasured[:, :, g.unmeasured_from_l:] = True
    # every masked voxel clear of the direct-beam fill's search box (±2 voxels)
    o = g.origin
    assert not (holes | unmeasured)[o[0] - 2:o[0] + 3, o[1] - 2:o[1] + 3,
                                    o[2] - 2:o[2] + 3].any()
    return holes, unmeasured


def _punched_volume(g: Geometry, field: np.ndarray) -> HKLVolume:
    """The punch's output for *field*: holes masked with a peak left in them,
    the unmeasured slab 0, σ 0, masked; the punch record attached."""
    holes, unmeasured = _masks(g)
    data = np.where(holes, field + PEAK, field)
    data[unmeasured] = 0.0
    sigma = np.where(unmeasured, 0.0, 0.125)
    axes = [(np.arange(n) - c) * 0.1 for n, c in zip(g.shape, g.origin)]
    vol = HKLVolume(data=data, sigma=sigma, mask=~(holes | unmeasured),
                    h_axis=axes[0], k_axis=axes[1], l_axis=axes[2])
    setattr(vol, "_punched", holes.copy())  # as run_pipeline reattaches it
    return vol


def _run(vol: HKLVolume, symmetry: GridSymmetry | None = None,
         ) -> tuple[HKLVolume, list[str]]:
    """``pipeline.backfill`` as ``run_pipeline`` calls it."""
    events: list[tuple] = []

    def progress(*a: object) -> None:
        events.append(a)

    p = pipeline.BackfillParams()
    out = (pipeline.backfill(vol, p, progress=progress) if symmetry is None
           else pipeline.backfill(vol, p, progress=progress, symmetry=symmetry))
    return out, [str(e[3]) for e in events]


def _neighbours(m: np.ndarray) -> np.ndarray:
    """Voxels with a 6-neighbour in *m* (no wrap at the box faces)."""
    out = np.zeros_like(m)
    out[1:] |= m[:-1]
    out[:-1] |= m[1:]
    out[:, 1:] |= m[:, :-1]
    out[:, :-1] |= m[:, 1:]
    out[:, :, 1:] |= m[:, :, :-1]
    out[:, :, :-1] |= m[:, :, 1:]
    return out


def _band(holes: np.ndarray, vol: HKLVolume) -> np.ndarray:
    """The gap band the fill solves and writes with its holes (laplace_gap = 1):
    the measured voxels next to a hole."""
    return _neighbours(holes) & vol.mask & np.isfinite(vol.data) & ~holes


# ---------------------------------------------------------------------------
# The tolerance, from the solver's stopping rule
# ---------------------------------------------------------------------------
def _fill_tol(g: Geometry, field: np.ndarray, unknowns: int) -> float:
    """How far the fill may lie from the field, at any voxel.

    The fill solves A·u = b over the m unknowns (the holes and their band):
    deg_i·u_i − Σ u_j = Σ y_k over voxel i's neighbours that are unknown (u_j)
    or measured (y_k); unmeasured and out-of-box neighbours are left out.  The
    field is harmonic for this operator and does not change across those left
    out, and its values (integers times 2⁻¹⁰) and every b_i are exact in
    float64: the exact solution of the system the solver forms is the field.
    So the error e = u − f is the solver's alone: A·e = −r, r the true
    residual, and ‖e‖∞ ≤ ‖e‖₂ ≤ ‖r‖₂ / λ_min(A).

    - The solver stops at ‖r̃‖₂ ≤ RTOL·‖b‖₂ on its updated residual r̃, and
      ‖b‖₂ ≤ 6·F·√m (each row sums ≤ 6 neighbours, F = max |f|).
    - r̃ drifts from r by about u·‖A‖₂·‖u‖₂ an iteration, with ‖A‖₂ ≤ 12
      (Gershgorin), ‖u‖₂ ≲ 2·F·√m and at most MAXITER iterations:
      ≤ 24·MAXITER·u·F·√m.
    - λ_min(A) ≥ λ_lb.  Each block (a hole and its band) lies in a box at
      most D voxels long on each axis (D = the longest hole side + 2); its
      links to measured voxels are Dirichlet, and every link left out crosses
      one face of that box (the box edge, or the unmeasured slab over that
      whole face).  Extended by zero to the box, a vector keeps its quadratic
      form, so λ_min of the block is at least the box's with those faces:
      a sum over the axes of the 1-D minima, 2(1 − cos(π/(d + 1))) with
      Dirichlet at both ends and 2(1 − cos(π/(2d + 1))) with no flux at one.
      The second is the smaller and falls with d: λ_lb = 3·2(1 − cos(π/(2D + 1))).

    So |u − f| ≤ (6·RTOL + 24·MAXITER·u)·F·√m / λ_lb.
    """
    side = max(s.stop - s.start for box in g.holes for s in box)
    d = side + 2
    lam = 3 * 2 * (1 - np.cos(np.pi / (2 * d + 1)))
    f = float(np.abs(field).max())
    return (6 * RTOL + 24 * MAXITER * U64) * f * np.sqrt(unknowns) / lam


def _worst(actual: np.ndarray, expected: np.ndarray, tol: float) -> float:
    """The largest |actual − expected| / tol: ≤ 1 is a pass of the known answer."""
    return float(np.abs(actual - expected).max() / tol)


@dataclass
class Filled:
    vol_in: HKLVolume
    out: HKLVolume
    notes: list[str]
    holes: np.ndarray
    band: np.ndarray
    exterior: np.ndarray  # the unmeasured voxels open to the box faces
    tol: float


def _filled(name: str, field_of: Callable[[Geometry], np.ndarray]) -> Filled:
    g = GEOMETRIES[name]
    field = field_of(g)
    vol = _punched_volume(g, field)
    holes, unmeasured = _masks(g)
    band = _band(holes, vol)
    out, notes = _run(vol)
    return Filled(vol_in=vol, out=out, notes=notes, holes=holes, band=band,
                  exterior=unmeasured, tol=_fill_tol(g, field, int((holes | band).sum())))


each = pytest.mark.parametrize("name", list(GEOMETRIES))


# ---------------------------------------------------------------------------
# The known answers
# ---------------------------------------------------------------------------
@each
def test_the_fill_is_the_harmonic_field_in_every_hole_and_its_band(name):
    g = GEOMETRIES[name]
    field = HARMONIC[name](g)
    r = _filled(name, HARMONIC[name])
    assert not any("did not reach tolerance" in n for n in r.notes)
    for box in g.holes:
        hole = np.zeros(g.shape, dtype=bool)
        hole[box] = True
        here = hole | (_band(hole, r.vol_in))
        assert r.out.mask[hole].all()
        assert _worst(r.out.data[here], field[here], r.tol) <= 1.0, box
    # the measured band carried the field already; the holes carried a peak
    assert (r.vol_in.data[r.holes] == field[r.holes] + PEAK).all()


@each
def test_a_constant_field_is_refilled_to_its_constant(name):
    g = GEOMETRIES[name]
    r = _filled(name, constant)
    here = r.holes | r.band
    assert _worst(r.out.data[here], constant(g)[here], r.tol) <= 1.0


@each
def test_outside_the_holes_and_their_band_nothing_changes(name):
    """Data and σ bit for bit outside the holes and their band; the mask True
    everywhere but the unmeasured space open to the box faces, which stays
    masked with its data as it was."""
    r = _filled(name, HARMONIC[name])
    outside = ~(r.holes | r.band)
    assert r.out.data[outside].tobytes() == r.vol_in.data[outside].tobytes()
    assert r.out.sigma[outside].tobytes() == r.vol_in.sigma[outside].tobytes()
    np.testing.assert_array_equal(r.out.mask, ~r.exterior)
    if name == "edge-and-coverage":
        assert r.exterior.any() and (r.out.data[r.exterior] == 0).all()


# ---------------------------------------------------------------------------
# With the symmetry: an mmm-symmetric field and holes
# ---------------------------------------------------------------------------
SYMMETRIC = Geometry(
    shape=(41, 41, 37), origin=(20, 20, 18),
    holes=(_box((5, 7), (6, 8), (4, 6)),  # 3³, and its seven mirror images below
           _box((26, 30), (9, 12), (23, 28)),  # 5 × 4 × 6, likewise
           _box((18, 22), (4, 6), (5, 7))))  # 5 × 3 × 3 across the H mirror


def _mirrored(g: Geometry) -> Geometry:
    """*g* with every hole's images under mmm (each axis reversed about the origin)."""
    holes = list(g.holes)
    for box in g.holes:
        for flips in [(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)][1:]:
            img = []
            for s, n, o, flip in zip(box, g.shape, g.origin, flips):
                img.append(slice(2 * o - s.stop + 1, 2 * o - s.start + 1) if flip else s)
            holes.append(tuple(img))
    return Geometry(shape=g.shape, origin=g.origin, holes=tuple(holes))


def harmonic_mmm(g: Geometry) -> np.ndarray:
    """x² − y² and y² − z²: harmonic, and even in x, y and z."""
    x, y, z = _offsets(g)
    return S * (2000 + 3 * (x * x - y * y) + 5 * (y * y - z * z)).astype(np.float64)


@pytest.mark.parametrize("memory", ["native", "low-memory"])
def test_with_the_symmetry_the_fill_is_still_the_field(memory, monkeypatch):
    """The stage closes the band under the group and averages every voxel it
    wrote over its orbit; on a symmetric field each member was filled with
    the field to the tolerance, so their mean is too (with rounding, ≤ 8·u·F
    more for a mean of up to 8 values)."""
    if memory == "low-memory":
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    g = _mirrored(SYMMETRIC)
    field = harmonic_mmm(g)
    vol = _punched_volume(g, field)
    symmetry = GridSymmetry.for_volume(vol, laue_group("mmm").ops)
    holes, _ = _masks(g)
    assert np.array_equal(holes, holes[::-1]) and np.array_equal(holes, holes[:, ::-1])
    assert np.array_equal(holes, holes[:, :, ::-1])  # the holes are mmm-symmetric
    band = _band(holes, vol)
    before = (vol.data.copy(), vol.sigma.copy())
    out, notes = _run(vol, symmetry)
    assert any("averaged over 8 symmetry operations" in n for n in notes)
    here = holes | band
    tol = _fill_tol(g, field, int(here.sum())) + 8 * U64 * float(np.abs(field).max())
    assert _worst(out.data[here], field[here], tol) <= 1.0
    assert out.data[~here].tobytes() == before[0][~here].tobytes()
    assert out.sigma[~here].tobytes() == before[1][~here].tobytes()
    assert out.mask.all()


# ---------------------------------------------------------------------------
# Negative control: the comparison can fail
# ---------------------------------------------------------------------------
@each
def test_the_comparison_rejects_a_field_that_is_not_harmonic(name):
    """x² is no solution of the fill's equation: the fill in the holes is not
    x², and the known-answer comparison fails on it."""
    g = GEOMETRIES[name]
    r = _filled(name, not_harmonic)
    here = r.holes | r.band
    assert _worst(r.out.data[here], not_harmonic(g)[here], r.tol) > 1.0
