# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Known answers through the backfill's stage function, ``pipeline.backfill``.

The stage is called as ``run_pipeline`` calls it: the punch's output (the
punched voxels masked with their Bragg values and σ still in them, unmeasured
voxels 0, σ 0, masked, as the loader leaves them), the punch record attached
as ``_punched``, its :class:`~nebula3d.pipeline.BackfillParams` (the Laplace
fill, a gap band of 1 voxel by default, and of 2), a progress callback, and
the symmetry only when the input declares one.

The known answer: the default fill solves the discrete Laplace equation on
the 6-neighbour stencil (``analysis/bragg_fill._laplace_fill``) over each
hole and its gap band (the measured voxels within ``laplace_gap`` steps of
it), so a field whose discrete Laplacian is zero (a ramp, x·y, x² − y²,
x·y·z, x³ − 3x·y²) is its exact solution: the fill must give back the field
in every hole and in its band.  The band's measured voxels carry a Bragg tail
here, which only the band's rewrite removes.  The stencil leaves out the
neighbours that are unmeasured or past the box (no flux across them), so a
hole there keeps the field only where the field does not change across those
faces: a field independent of L for a hole on the l = 0 face and one under an
unmeasured slab (both faces normal to L), and a field even about the low face
of each axis for holes on the H, K and L faces of the box.  All holes stay
clear of the origin, whose blob the direct-beam fill takes.

The fill's σ is its block's boundary spread, floored at the median σ of the
measured voxels.  With a symmetry, the band is closed under the group and
every voxel the fill wrote is averaged over its orbit: on a symmetric field
the fill is still the field (mmm, and 6/mmm on hexagonal axes, whose 6-fold
does not map the index stencil onto itself), and on any symmetric field
equivalent voxels end equal.  Without one, as for an input that declares
none, each case also runs with small Laplace batches (several solves) and in
float32, the browser's precision.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable
from dataclasses import dataclass
from unittest import mock

import numpy as np
import pytest
from scipy import ndimage

from nebula3d import pipeline
from nebula3d.analysis.bragg_fill import backfill_bragg
from nebula3d.core import HKLVolume
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.utils import ub_from_lattice

#: The unit roundoff of float64.
U64 = 2.0 ** -53
#: The fields' unit: integers times 2⁻¹⁰ are exact in float64 and in float32
#: (every one here is below 2¹⁶ before the scaling), and so are the sums of up
#: to six of them that make the system's right-hand side.
S = 2.0 ** -10
#: The Laplace solver's stated stopping rule (``bragg_fill._pcg``): at most
#: MAXITER iterations, stopping at ‖r‖ ≤ RTOL·‖b‖.
RTOL = 1e-10
MAXITER = 10_000

#: What the punch leaves in a punched voxel: a Bragg peak's value and σ.
PEAK, PEAK_SIGMA = 50.0, 7.0
#: A Bragg tail on the measured voxels of the band, which the fill rewrites.
TAIL = 5.0
#: The measured voxels' σ: their median, the fill's σ floor.
SIGMA = 0.125
PRECISIONS = {"float64": np.float64, "float32": np.float32}
CROSS = ndimage.generate_binary_structure(3, 1)


@dataclass(frozen=True)
class Geometry:
    shape: tuple[int, int, int]
    origin: tuple[int, int, int]  # the index of the voxel at h = k = l = 0
    holes: tuple[tuple[slice, slice, slice], ...]  # boxes the punch took out
    unmeasured: tuple[slice, slice, slice] | None = None  # open to the box faces
    group: str | None = None  # the holes are closed under this Laue class
    ub: np.ndarray = dataclasses.field(default_factory=lambda: np.eye(3))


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
    # the top of L over part of H, open to the box faces; two enclosed.  The
    # l = 0 hole's neighbour one flat index back (the voxel at the top of the
    # previous L row) is measured.
    "edge-and-coverage": Geometry(
        shape=(41, 45, 37), origin=(20, 22, 18),
        holes=(_box((4, 8), (5, 9), (0, 3)),  # on the box edge
               _box((28, 33), (30, 35), (27, 31)),  # touching the unmeasured slab
               _box((30, 32), (6, 8), (8, 10)),  # 3³
               _box((6, 11), (32, 36), (12, 15))),  # 6 × 5 × 4
        unmeasured=(slice(20, None), slice(None), slice(32, None))),
    # One hole on the low face of each axis, one enclosed.
    "faces": Geometry(
        shape=(41, 45, 37), origin=(20, 22, 18),
        holes=(_box((0, 3), (8, 12), (10, 14)),  # on the h = 0 face
               _box((8, 12), (0, 3), (24, 28)),  # on the k = 0 face
               _box((28, 32), (30, 34), (0, 2)),  # on the l = 0 face
               _box((30, 33), (6, 9), (25, 28)))),  # enclosed
}
GAPS = (1, 2)


def _index(g: Geometry) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return tuple(np.meshgrid(*(np.arange(n) for n in g.shape), indexing="ij"))  # type: ignore[return-value]


def _offsets(g: Geometry) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Integer voxel offsets from the origin, along H, K and L."""
    i, j, k = _index(g)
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


def harmonic_even_at_faces(g: Geometry) -> np.ndarray:
    """(a² − b²) and (b² − c²) with a = i + ½, b = j + ½, c = k + ½: harmonic
    (Δa² = 2), and even about i = −½, j = −½ and k = −½, so unchanged across
    the low face of each axis.  a² − b² = (i² + i) − (j² + j), an integer."""
    i, j, k = _index(g)
    return S * (1500 + 3 * ((i * i + i) - (j * j + j))
                + 2 * ((j * j + j) - (k * k + k))).astype(np.float64)


def constant(g: Geometry) -> np.ndarray:
    return np.full(g.shape, 1.75)


def not_harmonic(g: Geometry) -> np.ndarray:
    """x² (its discrete Laplacian is 2): the negative control."""
    x, _, _ = _offsets(g)
    return S * (x * x).astype(np.float64)


HARMONIC: dict[str, Callable[[Geometry], np.ndarray]] = {
    "interior": harmonic_3d, "edge-and-coverage": harmonic_flat_in_l,
    "faces": harmonic_even_at_faces}


# ---------------------------------------------------------------------------
# The input, the stage, and what it must rewrite
# ---------------------------------------------------------------------------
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


def _closed(m: np.ndarray, g: Geometry) -> np.ndarray:
    """*m* with its images under *g*'s group, on the grid.  The grids here are
    centred on the origin with equal steps along the axes an operation mixes,
    so an operation M acts on the voxel offsets as M itself."""
    if g.group is None:
        return m
    out = m.copy()
    origin = np.array(g.origin)
    off = np.argwhere(m) - origin
    for op in laue_group(g.group).ops:
        img = off @ np.asarray(op).T + origin
        on = np.all((img >= 0) & (img < np.array(g.shape)), axis=1)
        out[tuple(img[on].T)] = True
    return out


def _masks(g: Geometry) -> tuple[np.ndarray, np.ndarray]:
    holes = np.zeros(g.shape, dtype=bool)
    for box in g.holes:
        holes[box] = True
    holes = _closed(holes, g)
    unmeasured = np.zeros(g.shape, dtype=bool)
    if g.unmeasured is not None:
        unmeasured[g.unmeasured] = True
    # every masked voxel clear of the direct-beam fill's search box (±2 voxels)
    o = g.origin
    assert not (holes | unmeasured)[o[0] - 2:o[0] + 3, o[1] - 2:o[1] + 3,
                                    o[2] - 2:o[2] + 3].any()
    return holes, unmeasured


def _band(holes: np.ndarray, measured: np.ndarray, gap: int, g: Geometry) -> np.ndarray:
    """The gap band the fill solves and rewrites with its holes: the measured
    voxels within *gap* 6-neighbour steps of a hole, closed under the group."""
    grown = holes.copy()
    for _ in range(gap):
        grown |= _neighbours(grown)
    return _closed(grown & measured & ~holes, g) & measured


def _punched_volume(g: Geometry, field: np.ndarray, band: np.ndarray,
                    dtype: type = np.float64) -> HKLVolume:
    """The punch's output for *field*: holes masked with a peak and its σ left
    in them, a tail on the band, the unmeasured voxels 0, σ 0, masked; the
    punch record attached."""
    holes, unmeasured = _masks(g)
    data = field.copy()
    data[holes] += PEAK
    data[band] += TAIL
    data[unmeasured] = 0.0
    sigma = np.full(g.shape, SIGMA)
    sigma[holes] = PEAK_SIGMA
    sigma[unmeasured] = 0.0
    axes = [(np.arange(n) - c) * 0.1 for n, c in zip(g.shape, g.origin)]
    vol = HKLVolume(data=data.astype(dtype), sigma=sigma.astype(dtype),
                    mask=~(holes | unmeasured), h_axis=axes[0], k_axis=axes[1],
                    l_axis=axes[2], ub_matrix=g.ub)
    setattr(vol, "_punched", holes.copy())  # as run_pipeline reattaches it
    return vol


def _run(vol: HKLVolume, params: pipeline.BackfillParams,
         symmetry: GridSymmetry | None = None, max_unknowns: int | None = None,
         ) -> tuple[HKLVolume, list[str]]:
    """``pipeline.backfill`` as ``run_pipeline`` calls it (with *max_unknowns*,
    its Laplace fill solves batches of at most that many unknowns)."""
    events: list[tuple] = []

    def progress(*a: object) -> None:
        events.append(a)

    fill = (backfill_bragg if max_unknowns is None
            else functools.partial(backfill_bragg, laplace_max_unknowns=max_unknowns))
    with mock.patch.object(pipeline, "backfill_bragg", fill):
        out = (pipeline.backfill(vol, params, progress=progress) if symmetry is None
               else pipeline.backfill(vol, params, progress=progress, symmetry=symmetry))
    return out, [str(e[3]) for e in events]


@dataclass
class Blocks:
    """The fill's independent blocks: each 6-connected region of unknowns."""

    labels: np.ndarray
    count: int
    longest: int  # the longest side of any block's bounding box
    sizes: np.ndarray


def _blocks(unknown: np.ndarray) -> Blocks:
    labels, n = ndimage.label(unknown, structure=CROSS)
    boxes = ndimage.find_objects(labels)
    sizes = np.bincount(labels.ravel(), minlength=n + 1)[1:]
    return Blocks(labels=labels, count=n, sizes=sizes,
                  longest=max(s.stop - s.start for box in boxes for s in box))


# ---------------------------------------------------------------------------
# The tolerances, from the solver's stopping rule and the σ rule
# ---------------------------------------------------------------------------
def _fill_tol(field: np.ndarray, unknown: np.ndarray, dtype: type = np.float64) -> float:
    """How far the fill may lie from the field, at any voxel.

    The fill solves A·u = b over the m unknowns (the holes and their band):
    deg_i·u_i − Σ u_j = Σ y_k over voxel i's neighbours that are unknown (u_j)
    or measured (y_k); unmeasured and out-of-box neighbours are left out.  The
    field is harmonic for this operator and does not change across those left
    out, and its values (integers times 2⁻¹⁰) and every b_i are exact: the
    exact solution of the system the solver forms is the field.  The band's
    tails are unknowns, not data, so they do not enter it.  So the error
    e = u − f is the solver's alone: A·e = −r, r the true residual, and
    ‖e‖∞ ≤ ‖e‖₂ ≤ ‖r‖₂ / λ_min(A).

    - The solver stops at ‖r̃‖₂ ≤ RTOL·‖b‖₂ on its updated residual r̃, a batch
      at a time, and ‖b‖₂ ≤ 6·F·√m (each row sums ≤ 6 neighbours, F = max |f|).
    - r̃ drifts from r by about u·‖A‖₂·‖u‖₂ an iteration, with ‖A‖₂ ≤ 12
      (Gershgorin), ‖u‖₂ ≲ 2·F·√m and at most MAXITER iterations:
      ≤ 24·MAXITER·u·F·√m.
    - λ_min(A) ≥ λ_lb.  Each block (a hole and its band) lies in its bounding
      box, at most D voxels long on each axis (a box hole of side s and its
      band of gap g: s + 2g); its links to measured voxels are Dirichlet, and
      every link left out crosses one face of that box (the box edge, or the
      unmeasured slab over that whole face).  Extended by zero to the box, a
      vector keeps its quadratic form, so λ_min of the block is at least the
      box's with those faces: a sum over the axes of the 1-D minima,
      2(1 − cos(π/(d + 1))) with Dirichlet at both ends and
      2(1 − cos(π/(2d + 1))) with no flux at one.  The second is the smaller
      and falls with d: λ_lb = 3·2(1 − cos(π/(2D + 1))).

    So |u − f| ≤ (6·RTOL + 24·MAXITER·u)·F·√m / λ_lb.  In float32 the fill is
    then stored to the nearest float32: one float32 step at F more.
    """
    d = _blocks(unknown).longest
    lam = 3 * 2 * (1 - np.cos(np.pi / (2 * d + 1)))
    f = float(np.abs(field).max())
    tol = (6 * RTOL + 24 * MAXITER * U64) * f * np.sqrt(int(unknown.sum())) / lam
    if dtype == np.float32:
        tol += float(np.spacing(np.float32(f)))
    return tol


def _fill_sigma(vol: HKLVolume, unknown: np.ndarray) -> tuple[np.ndarray, float, float]:
    """The fill's σ by its rule: per block, the spread √(E[y²] − E[y]²) of the
    measured values y across its links to measured voxels (a voxel linked to
    two unknowns counts twice), floored at the median σ of the measured
    voxels.  Returns that σ on the grid, the floor, and the tolerance:

    Both sides form E[y²] and E[y] from the same n ≤ N links in another
    order; each is off by at most (n + 1)·u·Y² resp. (n + 1)·u·Y, Y = max |y|,
    so the variance by 4(n + 1)·u·Y² on each side, 8(n + 1)·u·Y² between
    them, and since |√a − √b| ≤ √|a − b| the σ by √(8(N + 1)·u)·Y (the floor
    only lowers a difference).  In float32, one float32 step more.
    """
    valid = vol.mask & np.isfinite(vol.data)
    known = valid & ~unknown
    blocks = _blocks(unknown)
    n = blocks.count
    data = vol.data.astype(np.float64)
    links, s1, s2 = (np.zeros(n + 1) for _ in range(3))
    for axis in range(3):
        for step in (1, -1):
            src, dst = [slice(None)] * 3, [slice(None)] * 3
            src[axis] = slice(0, -1) if step == 1 else slice(1, None)
            dst[axis] = slice(1, None) if step == 1 else slice(0, -1)
            lab = blocks.labels[tuple(src)]
            link = (lab > 0) & known[tuple(dst)]
            y = data[tuple(dst)][link]
            links += np.bincount(lab[link], minlength=n + 1)
            s1 += np.bincount(lab[link], weights=y, minlength=n + 1)
            s2 += np.bincount(lab[link], weights=y * y, minlength=n + 1)
    mean = s1 / np.maximum(links, 1)
    spread = np.sqrt(np.maximum(s2 / np.maximum(links, 1) - mean * mean, 0.0))
    floor = float(np.median(vol.sigma[valid].astype(np.float64)))
    y_max = float(np.abs(data[known]).max())
    tol = np.sqrt(8 * (links.max() + 1) * U64) * y_max
    if vol.data.dtype == np.float32:
        tol += float(np.spacing(np.float32(max(floor, spread.max()))))
    return np.maximum(spread, floor)[blocks.labels], floor, tol


def _worst(actual: np.ndarray, expected: np.ndarray, tol: float) -> float:
    """The largest |actual − expected| / tol: ≤ 1 is a pass of the known answer."""
    return float(np.abs(np.asarray(actual, dtype=np.float64) - expected).max() / tol)


@dataclass
class Filled:
    geometry: Geometry
    field: np.ndarray
    vol_in: HKLVolume
    out: HKLVolume
    notes: list[str]
    holes: np.ndarray
    band: np.ndarray
    exterior: np.ndarray  # the unmeasured voxels open to the box faces
    batch: int | None  # the largest Laplace batch, when the fill had to split
    tol: float

    @property
    def unknown(self) -> np.ndarray:
        return self.holes | self.band


def _filled(name: str, field_of: Callable[[Geometry], np.ndarray], gap: int = 1,
            batches: str = "one", precision: str = "float64") -> Filled:
    g, dtype = GEOMETRIES[name], PRECISIONS[precision]
    field = field_of(g)
    holes, unmeasured = _masks(g)
    band = _band(holes, ~(holes | unmeasured), gap, g)
    vol = _punched_volume(g, field, band, dtype)
    vol_in = HKLVolume(data=vol.data.copy(), sigma=vol.sigma.copy(), mask=vol.mask.copy(),
                       h_axis=vol.h_axis, k_axis=vol.k_axis, l_axis=vol.l_axis)
    blocks = _blocks(holes | band)
    assert blocks.count == len(g.holes)  # each hole and its band one block
    # "many": batches of the largest block, so every block fits one and there are several
    batch = int(blocks.sizes.max()) if batches == "many" else None
    out, notes = _run(vol, pipeline.BackfillParams(laplace_gap=gap), max_unknowns=batch)
    return Filled(geometry=g, field=field, vol_in=vol_in, out=out, notes=notes, holes=holes,
                  band=band, exterior=unmeasured, batch=batch,
                  tol=_fill_tol(field, holes | band, dtype))


each = pytest.mark.parametrize("name", list(GEOMETRIES))
gaps = pytest.mark.parametrize("gap", GAPS)
both = pytest.mark.parametrize("precision", list(PRECISIONS))


# ---------------------------------------------------------------------------
# The known answers
# ---------------------------------------------------------------------------
def test_the_backfill_defaults_these_tests_describe():
    p = pipeline.BackfillParams()
    assert (p.method, p.laplace_gap, p.unmeasured) == ("laplace", 1, "enclosed")


@each
@gaps
@pytest.mark.parametrize("batches", ["one", "many"])
@both
def test_the_fill_is_the_harmonic_field_in_every_hole_and_its_band(name, gap, batches,
                                                                   precision):
    r = _filled(name, HARMONIC[name], gap, batches, precision)
    assert not any("did not reach tolerance" in n or "larger than" in n for n in r.notes)
    if r.batch is not None:
        assert int(r.unknown.sum()) > r.batch  # several solves
    # the input carried a peak in the holes and a tail on the band
    assert (r.vol_in.data[r.holes] == (r.field + PEAK).astype(r.vol_in.data.dtype)[r.holes]).all()
    assert (r.vol_in.data[r.band] == (r.field + TAIL).astype(r.vol_in.data.dtype)[r.band]).all()
    measured = r.vol_in.mask
    for box in r.geometry.holes:
        hole = np.zeros(r.geometry.shape, dtype=bool)
        hole[box] = True
        here = hole | _band(hole, measured, gap, r.geometry)
        assert r.out.mask[hole].all()
        assert _worst(r.out.data[here], r.field[here], r.tol) <= 1.0, box


@each
@gaps
def test_a_constant_field_is_refilled_to_its_constant(name, gap):
    r = _filled(name, constant, gap)
    assert _worst(r.out.data[r.unknown], r.field[r.unknown], r.tol) <= 1.0


@each
@gaps
def test_outside_the_holes_and_their_band_nothing_changes(name, gap):
    """Data and σ bit for bit outside the holes and their band; the mask True
    everywhere but the unmeasured space open to the box faces, which stays
    masked with its data as it was."""
    r = _filled(name, HARMONIC[name], gap)
    outside = ~r.unknown
    assert r.out.data[outside].tobytes() == r.vol_in.data[outside].tobytes()
    assert r.out.sigma[outside].tobytes() == r.vol_in.sigma[outside].tobytes()
    np.testing.assert_array_equal(r.out.mask, ~r.exterior)
    if r.exterior.any():
        assert (r.out.data[r.exterior] == 0).all()


@each
@gaps
@both
@pytest.mark.parametrize("field_of", [HARMONIC, None], ids=["harmonic", "constant"])
def test_the_fill_sigma_is_its_boundary_spread_floored_at_the_median_sigma(name, gap,
                                                                          precision, field_of):
    r = _filled(name, constant if field_of is None else field_of[name], gap,
                precision=precision)
    expected, floor, tol = _fill_sigma(r.vol_in, r.unknown)
    assert floor == SIGMA
    here = r.unknown
    if field_of is None:
        assert (expected[here] == floor).all()  # a constant's boundary has no spread
    else:
        assert (expected[here] > floor).any()  # some blocks' spread is above the floor
    assert _worst(r.out.sigma[here], expected[here], tol) <= 1.0


# ---------------------------------------------------------------------------
# With the symmetry
# ---------------------------------------------------------------------------
SYMMETRIC = {
    # mmm maps the index stencil onto itself; the 6-fold of 6/mmm does not.
    "mmm": Geometry(
        shape=(41, 41, 37), origin=(20, 20, 18), group="mmm",
        holes=(_box((5, 7), (6, 8), (4, 6)),  # 3³, and its seven mirror images
               _box((26, 30), (9, 12), (23, 28)),  # 5 × 4 × 6, likewise
               _box((18, 22), (4, 6), (5, 7)))),  # 5 × 3 × 3 across the H mirror
    "6/mmm": Geometry(
        shape=(41, 41, 31), origin=(20, 20, 15), group="6/mmm",
        ub=ub_from_lattice(4.0, 4.0, 6.0, 90.0, 90.0, 120.0),
        holes=(_box((28, 30), (22, 24), (18, 20)),  # 3³ at offsets (8..10, 2..4, 3..5)
               _box((23, 24), (29, 31), (5, 7)))),  # 2 × 3 × 3 at (3..4, 9..11, −10..−8)
}


def harmonic_invariant(g: Geometry) -> np.ndarray:
    """Harmonic and invariant under the class: x² − y² and y² − z² (each even in
    x, y and z) for mmm; x² + x·y + y² − 2z² (the hexagonal metric's form, whose
    discrete Laplacian is 4 − 4) for 6/mmm."""
    x, y, z = _offsets(g)
    if g.group == "mmm":
        return S * (2000 + 3 * (x * x - y * y) + 5 * (y * y - z * z)).astype(np.float64)
    return S * (2000 + 3 * (x * x + x * y + y * y - 2 * z * z)).astype(np.float64)


def _symmetric_run(group: str, field_of: Callable[[Geometry], np.ndarray],
                   ) -> tuple[Geometry, np.ndarray, np.ndarray, np.ndarray, HKLVolume,
                              HKLVolume, list[str]]:
    g = SYMMETRIC[group]
    field = field_of(g)
    holes, unmeasured = _masks(g)
    measured = ~(holes | unmeasured)
    band = _band(holes, measured, 1, g)
    vol = _punched_volume(g, field, band)
    before = HKLVolume(data=vol.data.copy(), sigma=vol.sigma.copy(), mask=vol.mask.copy(),
                       h_axis=vol.h_axis, k_axis=vol.k_axis, l_axis=vol.l_axis)
    symmetry = GridSymmetry.for_volume(vol, laue_group(group).ops)
    out, notes = _run(vol, pipeline.BackfillParams(), symmetry=symmetry)
    return g, field, holes, band, before, out, notes


memory = pytest.mark.parametrize("memory", ["native", "low-memory"])


@pytest.mark.parametrize("group", list(SYMMETRIC))
@memory
def test_with_the_symmetry_the_fill_is_still_the_field(group, memory, monkeypatch):
    """The stage closes the band under the group and averages every voxel it
    wrote over its orbit.  On a symmetric harmonic field each member was
    filled with the field to the tolerance, so their mean is too, with the
    mean's rounding: (2·order + 2)·u·F (the sum of up to `order` values in two
    orders, as in the symmetry average's known answer)."""
    if memory == "low-memory":
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    g, field, holes, band, before, out, notes = _symmetric_run(group, harmonic_invariant)
    order = laue_group(group).order
    assert np.array_equal(_closed(holes, g), holes)
    if group == "6/mmm":
        plain = _band(holes, before.mask, 1, Geometry(g.shape, g.origin, ()))
        assert (band & ~plain).any()  # the closure adds to the stencil's band
    assert any(f"averaged over {order} symmetry operations" in n for n in notes)
    here = holes | band
    f = float(np.abs(field).max())
    tol = _fill_tol(field, here) + (2 * order + 2) * U64 * f
    assert _worst(out.data[here], field[here], tol) <= 1.0
    assert out.data[~here].tobytes() == before.data[~here].tobytes()
    assert out.sigma[~here].tobytes() == before.sigma[~here].tobytes()
    assert out.mask.all()


@memory
def test_with_the_symmetry_equivalent_voxels_end_equal(memory, monkeypatch):
    """6/mmm on a symmetric field that is not harmonic: the index stencil fills
    equivalent holes differently, and the orbit average makes them equal.
    out(g·x) = out(x) for every operation g with g·x on the grid, to the
    mean's rounding, (2·order + 2)·u·max |out|."""
    if memory == "low-memory":
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")

    def invariant_not_harmonic(g: Geometry) -> np.ndarray:
        x, y, z = _offsets(g)  # Δ = 12 + 10
        return S * (2000 + 3 * (x * x + x * y + y * y) + 5 * z * z).astype(np.float64)

    g, _, _, _, _, out, _ = _symmetric_run("6/mmm", invariant_not_harmonic)
    group = laue_group("6/mmm")
    origin, shape = np.array(g.origin), np.array(g.shape)
    off = np.stack([a.ravel() for a in _offsets(g)])  # (3, voxels)
    worst = 0.0
    for op in group.ops:
        img = np.asarray(op) @ off + origin[:, None]
        on = np.all((img >= 0) & (img < shape[:, None]), axis=0)
        a = out.data.ravel()[on]
        b = out.data[tuple(img[:, on])]
        worst = max(worst, float(np.abs(a - b).max()))
    assert worst <= (2 * group.order + 2) * U64 * float(np.abs(out.data).max())


# ---------------------------------------------------------------------------
# Negative control: the comparison can fail
# ---------------------------------------------------------------------------
@each
def test_the_comparison_rejects_a_field_that_is_not_harmonic(name):
    """x² is no solution of the fill's equation: the fill in the holes is not
    x², and the known-answer comparison fails on it."""
    r = _filled(name, not_harmonic)
    assert _worst(r.out.data[r.unknown], r.field[r.unknown], r.tol) > 1.0
