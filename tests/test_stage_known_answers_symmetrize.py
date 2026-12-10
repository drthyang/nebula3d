# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Known answers through the symmetry average's stage function, ``pipeline.symmetrize``.

The stage is called as ``run_pipeline`` calls it: a loaded volume (finite
everywhere; unmeasured voxels 0, σ 0, masked, as the loader leaves them), its
:class:`~nebula3d.pipeline.SymmetryAverageParams`, the group
``symmetry_average_group`` gives for them, and a progress callback.  The input
has coverage gaps (random dropouts, a gap at one face of the box, whole orbits
never measured) and a deliberate asymmetry (a gradient along H, which no
operation of these classes keeps, plus noise).  Three Laue classes: m-3m (48
operations, which mix all three axes: the voxel-index path), 6/mmm on
hexagonal axes (H and K mixed, L on a step of its own: the L-row path), and
2/m (b unique) on a monoclinic cell whose three axes differ in step and
extent.  Each grid's extent is uneven, so some images of a voxel fall off it.

The known answer is the rule ``symmetry.symmetry_average`` documents: each
voxel is the equal-weight mean of the measured members (``mask`` True, value
finite) of its orbit, its distinct images on the grid; an orbit with no
measured member stays unmeasured (0, σ 0, masked); σ is the mean's,
√(Σσ²)/n over its n measured members, or √|mean| when σ was only estimated.
The expected volume comes from a deliberately naive reference written here,
which shares no code with ``nebula3d.symmetry``: its own group closure from
the class's generators, its own index map (each operation applied to every
voxel's (h, k, l), divided back onto the grid), and each voxel's orbit as the
distinct image indices, found by sorting.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from unittest import mock

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.core import HKLVolume
from nebula3d.symmetry import symmetry_average
from nebula3d.utils import ub_from_lattice

#: The unit roundoff of float64: a correctly rounded operation is off by at
#: most U64 relative.
U64 = 2.0 ** -53


@dataclass(frozen=True)
class Case:
    laue: str  # the preset the stage is given
    generators: str  # the same class's generators, for the naive reference
    other: str  # generators of another Laue class (the negative control)
    cell: tuple[float, float, float, float, float, float]
    # per axis: (first index, last index, step); the axis is index·step, so a
    # bin sits at 0, as the operations need
    axes: tuple[tuple[int, int, float], ...]
    seed: int
    order: int  # the class's order, from crystallography (not from the presets)

    def axis_values(self) -> tuple[np.ndarray, ...]:
        return tuple(np.arange(lo, hi + 1) * step for lo, hi, step in self.axes)


CASES = {
    "m-3m": Case("m-3m", "k,l,h; k,-h,l; -h,-k,-l", "k,-h,l; h,-k,-l; -h,-k,-l",
                 (4.0, 4.0, 4.0, 90.0, 90.0, 90.0),
                 ((-20, 20, 0.1), (-20, 20, 0.1), (-20, 15, 0.1)), seed=11, order=48),
    "6/mmm": Case("6/mmm", "h+k,-h,l; -k,-h,-l; -h,-k,-l", "h+k,-h,l; -h,-k,-l",
                  (3.5, 3.5, 5.0, 90.0, 90.0, 120.0),
                  ((-16, 20, 0.125), (-20, 16, 0.125), (-10, 12, 0.25)), seed=12, order=24),
    "2/m": Case("2/m (b unique)", "-h,k,-l; -h,-k,-l", "-h,-k,-l",
                (4.0, 5.0, 6.0, 90.0, 100.0, 90.0),
                ((-20, 22, 0.1), (-18, 20, 0.125), (-16, 14, 0.15)), seed=13, order=4),
}
PRECISIONS = {"float64": np.float64, "float32": np.float32}
#: The stage averages a slab of H planes at a time (symmetry_average's slab_voxels,
#: about a million voxels), and these grids fit in one.  "many-slabs" runs it with
#: slabs of 3000 voxels (one to three H planes), so orbits cross slab boundaries as
#: they do on a full-size volume.
SLABS = {"one-slab": None, "many-slabs": 3000}


# ---------------------------------------------------------------------------
# The naive reference
# ---------------------------------------------------------------------------
def _matrix(op: str) -> np.ndarray:
    """``"h+k,-h,l"`` → the integer matrix M with M·(h, k, l) = (h+k, −h, l)."""
    rows = []
    for expr in op.split(","):
        row = [0, 0, 0]
        for sign, name in re.findall(r"([+-]?)([hkl])", expr.replace(" ", "")):
            row["hkl".index(name)] += -1 if sign == "-" else 1
        rows.append(row)
    return np.array(rows, dtype=np.int64)


def _group(generators: str) -> list[np.ndarray]:
    """The group the generators generate: products of generators with members,
    added until nothing new appears."""
    gens = [_matrix(g) for g in generators.split(";")]
    group = [np.eye(3, dtype=np.int64)]
    grown = True
    while grown:
        grown = False
        for a in list(group):
            for g in gens:
                p = g @ a
                if not any(np.array_equal(p, b) for b in group):
                    group.append(p)
                    grown = True
    return group


def _orbits(axes: tuple[np.ndarray, ...], ops: list[np.ndarray]) -> np.ndarray:
    """Each voxel's orbit, one row per voxel in C order: the flat indices of its
    distinct images on the grid, the rest of the row −1."""
    shape = tuple(a.size for a in axes)
    grid = np.meshgrid(*axes, indexing="ij")
    hkl = np.stack([g.ravel() for g in grid])  # (3, voxels)
    start = np.array([a[0] for a in axes])
    step = np.array([(a[-1] - a[0]) / (a.size - 1) for a in axes])
    images = []
    for m in ops:
        x = (m @ hkl - start[:, None]) / step[:, None]  # the image's fractional index
        idx = np.rint(x)
        assert np.abs(x - idx).max() < 1e-6  # the operation maps the grid onto itself
        idx = idx.astype(np.intp)
        on = np.all((idx >= 0) & (idx < np.array(shape)[:, None]), axis=0)
        flat = np.full(idx.shape[1], -1, dtype=np.intp)
        flat[on] = np.ravel_multi_index(tuple(idx[:, on]), shape)
        images.append(flat)
    rows = np.sort(np.stack(images, axis=1), axis=1)
    # an image reached by several operations (a voxel on a symmetry element) counts once
    rows[:, 1:][rows[:, 1:] == rows[:, :-1]] = -1
    return rows


@dataclass
class Expected:
    mean: np.ndarray  # float64, the orbit's mean of its measured members (0 where none)
    has: np.ndarray  # the orbit has a measured member
    big: np.ndarray  # the largest |value| among those members (0 where none)
    sigma: np.ndarray  # float64, the mean's σ by the documented rule
    members: np.ndarray  # how many measured members (distinct voxels) the orbit has
    rep: np.ndarray  # the voxel is its orbit's member with the smallest flat index


def _expected(vol: HKLVolume, rows: np.ndarray) -> Expected:
    """The documented rule, voxel by voxel, from each voxel's orbit."""
    shape = vol.data.shape
    value = vol.data.ravel().astype(np.float64)
    measured = (vol.mask & np.isfinite(vol.data)).ravel()
    on = rows >= 0
    safe = np.where(on, rows, 0)
    use = on & measured[safe]
    vals = np.where(use, value[safe], 0.0)
    n = use.sum(axis=1)
    has = n > 0
    mean = np.zeros(n.shape)
    mean[has] = vals.sum(axis=1)[has] / n[has]
    big = np.abs(vals).max(axis=1)
    if vol.sigma_estimated:
        # √|I| of the mean as stored, as the loader estimates σ
        stored = mean.astype(vol.data.dtype).astype(np.float64)
        sigma = np.sqrt(np.abs(stored))
    else:
        s2 = np.where(use, np.square(vol.sigma.ravel().astype(np.float64)[safe]), 0.0)
        sigma = np.zeros(n.shape)
        sigma[has] = np.sqrt(s2.sum(axis=1)[has]) / n[has]
    sigma[~has] = 0.0
    first = np.where(on, rows, rows.size).min(axis=1)
    rep = first == np.arange(rows.shape[0])
    return Expected(mean=mean.reshape(shape), has=has.reshape(shape), big=big.reshape(shape),
                    sigma=sigma.reshape(shape), members=n.reshape(shape),
                    rep=rep.reshape(shape))


# ---------------------------------------------------------------------------
# Tolerances, from first principles
# ---------------------------------------------------------------------------
def _mean_tol(exp: Expected, order: int, dtype: type) -> np.ndarray:
    """How far the stage's mean may lie from the reference's, voxel by voxel.

    Both sum the same values in float64 in different orders.  The stage adds
    K = stab·n terms (each distinct member once per operation that maps the
    orbit's representative onto it; K ≤ the group's order) and divides by K;
    the reference adds the n distinct members and divides by n.  Recursive
    summation of K terms is off by at most (K − 1)·u·Σ|v| ≤ (K − 1)·u·K·M, M
    the largest |value| among the members, so the mean by (K − 1)·u·M, plus u·M
    for the division: K·u·M for the stage, n·u·M for the reference, and
    (K + n)·u·M ≤ 2·order·u·M between them; 2·u·M more covers the second-order
    terms.  In float32 each side's mean is then rounded to float32: two values
    δ apart round to values at most δ + one float32 spacing apart.
    """
    tol = (2 * order + 2) * U64 * exp.big
    if dtype == np.float32:
        tol = tol + np.spacing(exp.big.astype(np.float32)).astype(np.float64)
    return tol


def _sigma_tol(exp: Expected, mean_tol: np.ndarray, order: int, dtype: type,
               estimated: bool) -> np.ndarray:
    """How far the stage's σ may lie from the reference's.

    Measured σ: both sum σ² (each square rounded, relative u) over K resp. n
    positive terms, relative error ≤ K·u resp. n·u, take the square root
    (halves it, + u) and divide by an integer (+ u): relative (K + n)/2·u + 4·u
    ≤ (order + 4)·u between them.  Estimated σ = √|mean|: |√a − √b| =
    |a − b|/(√a + √b) ≤ mean_tol/√|mean| (the means here are ≥ 1), + 2·u·σ for
    the roots.  In float32, one float32 spacing more for the stored σ.
    """
    if estimated:
        with np.errstate(divide="ignore", invalid="ignore"):
            tol = np.where(exp.has, mean_tol / np.sqrt(np.abs(exp.mean)), 0.0)
        tol = tol + 2 * U64 * exp.sigma
    else:
        tol = (order + 4) * U64 * exp.sigma
    if dtype == np.float32:
        tol = tol + np.spacing(exp.sigma.astype(np.float32)).astype(np.float64)
    return tol


def _worst(actual: np.ndarray, expected: np.ndarray, tol: np.ndarray) -> float:
    """The largest |actual − expected| / tol over the voxels (0 where equal):
    ≤ 1 is a pass of the known answer."""
    diff = np.abs(np.asarray(actual, dtype=np.float64) - expected)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(diff == 0, 0.0, diff / tol)
    return float(ratio.max())


# ---------------------------------------------------------------------------
# The input, and the stage run as run_pipeline runs it
# ---------------------------------------------------------------------------
def _volume(case: Case, dtype: type, data: np.ndarray, measured: np.ndarray,
            sigma: np.ndarray | None) -> HKLVolume:
    """A volume as the loader leaves it: unmeasured voxels 0, σ 0, masked."""
    data = np.where(measured, data, 0.0).astype(dtype)
    if sigma is None:  # no σ with the data: the loader's √|I|
        sig, estimated = np.sqrt(np.abs(data)), True
    else:
        sig, estimated = np.where(measured, sigma, 0.0).astype(dtype), False
    h, k, l_ = case.axis_values()
    return HKLVolume(data=data, sigma=sig, mask=measured.copy(), h_axis=h, k_axis=k,
                     l_axis=l_, ub_matrix=ub_from_lattice(*case.cell),
                     sigma_estimated=estimated)


@functools.cache
def _orbit_rows(name: str, generators: str) -> np.ndarray:
    return _orbits(CASES[name].axis_values(), _group(generators))


def _raw(case: Case, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Data with an asymmetry, and coverage with gaps, σ: an unsymmetrized volume."""
    rng = np.random.default_rng(case.seed)
    h, k, l_ = case.axis_values()
    shape = (h.size, k.size, l_.size)
    ramp = (h - h.min()) / (h.max() - h.min())
    data = 1.0 + 0.4 * ramp[:, None, None] + 0.2 * rng.random(shape)
    measured = rng.random(shape) > 0.25  # dropouts
    measured[:, :, :3] = False  # a coverage gap at one face
    seeds = np.flatnonzero(rng.random(measured.size) < 0.03)
    lost = rows[seeds]
    measured.ravel()[lost[lost >= 0]] = False  # whole orbits never measured
    sigma = rng.uniform(0.02, 0.05, shape)
    return data, measured, sigma


def _run(vol: HKLVolume, laue: str, slab_voxels: int | None = None,
         ) -> tuple[HKLVolume, list[tuple]]:
    """``pipeline.symmetrize`` as ``run_pipeline`` calls it (with *slab_voxels*,
    its average goes slabs of that many voxels at a time)."""
    params = pipeline.SymmetryAverageParams(laue=laue)
    group = pipeline.symmetry_average_group(params)
    events: list[tuple] = []
    average = (symmetry_average if slab_voxels is None
               else functools.partial(symmetry_average, slab_voxels=slab_voxels))
    with mock.patch.object(pipeline, "symmetry_average", average):
        out = pipeline.symmetrize(vol, params, progress=lambda *a: events.append(a),
                                  group=group)
    return out, events


@dataclass
class Run:
    case: Case
    dtype: type
    vol_in: HKLVolume  # a copy of the input (the stage averages in place)
    out: HKLVolume
    exp: Expected
    order: int
    rows: np.ndarray


def _volume_copy(vol: HKLVolume) -> HKLVolume:
    return HKLVolume(data=vol.data.copy(), sigma=vol.sigma.copy(), mask=vol.mask.copy(),
                     h_axis=vol.h_axis, k_axis=vol.k_axis, l_axis=vol.l_axis,
                     ub_matrix=vol.ub_matrix, sigma_estimated=vol.sigma_estimated)


@functools.cache
def _case_run(name: str, precision: str, estimated: bool = False,
              slabs: str = "one-slab") -> Run:
    case, dtype = CASES[name], PRECISIONS[precision]
    rows = _orbit_rows(name, case.generators)
    data, measured, sigma = _raw(case, rows)
    vol = _volume(case, dtype, data, measured, None if estimated else sigma)
    vol_in = _volume_copy(vol)
    if SLABS[slabs] is not None:
        assert vol.data.size >= 10 * SLABS[slabs]  # many slabs indeed
    out, _events = _run(vol, case.laue, SLABS[slabs])
    return Run(case=case, dtype=dtype, vol_in=vol_in, out=out, exp=_expected(vol_in, rows),
               order=len(_group(case.generators)), rows=rows)


both = pytest.mark.parametrize("precision", list(PRECISIONS))
each = pytest.mark.parametrize("name", list(CASES))
slabbed = pytest.mark.parametrize("slabs", list(SLABS))


# ---------------------------------------------------------------------------
# The known answers
# ---------------------------------------------------------------------------
@each
def test_the_stage_averages_over_the_classes_group(name):
    case = CASES[name]
    group = pipeline.symmetry_average_group(pipeline.SymmetryAverageParams(laue=case.laue))
    ours = {tuple(m.ravel()) for m in _group(case.generators)}
    # The generators here are the presets' text; the order is the class's own
    # (48, 24, 4), so a preset that generated another class would show.
    assert len(ours) == case.order
    assert {tuple(np.asarray(m).ravel()) for m in group.ops} == ours
    assert group.order == len(ours)


@each
@both
@slabbed
def test_each_voxel_is_the_mean_of_the_measured_members_of_its_orbit(name, precision, slabs):
    r = _case_run(name, precision, slabs=slabs)
    assert r.out.data.dtype == r.dtype
    assert r.exp.has.any() and (~r.exp.has).any()
    assert (r.exp.members >= 2).any()  # some orbits pool several measured voxels
    tol = _mean_tol(r.exp, r.order, r.dtype)
    assert _worst(r.out.data, r.exp.mean, tol) <= 1.0
    # an orbit with a measured member is measured, everywhere on it
    np.testing.assert_array_equal(r.out.mask, r.exp.has)


@each
@both
@slabbed
def test_an_orbit_with_no_measured_member_stays_unmeasured(name, precision, slabs):
    r = _case_run(name, precision, slabs=slabs)
    never = ~r.exp.has
    assert never.sum() > 0
    assert not r.out.mask[never].any()
    assert (r.out.data[never] == 0).all() and (r.out.sigma[never] == 0).all()


@each
@both
@pytest.mark.parametrize("estimated", [False, True], ids=["measured-sigma", "estimated-sigma"])
@slabbed
def test_sigma_is_the_means_by_the_documented_rule(name, precision, estimated, slabs):
    r = _case_run(name, precision, estimated, slabs)
    assert r.vol_in.sigma_estimated is estimated
    mean_tol = _mean_tol(r.exp, r.order, r.dtype)
    tol = _sigma_tol(r.exp, mean_tol, r.order, r.dtype, estimated)
    assert r.out.sigma.dtype == r.dtype
    assert _worst(r.out.sigma, r.exp.sigma, tol) <= 1.0


@each
@slabbed
def test_the_record_counts_what_was_averaged(name, slabs):
    """The stage's record (what ``run_pipeline`` writes into its output):
    the voxels pooled, the voxels measured after, the orbits averaged, and
    R_int = Σ|I − ⟨I⟩| / Σ|I| over the measured members of the orbits measured
    at least twice."""
    r = _case_run(name, "float64", slabs=slabs)
    rec = getattr(r.out, "_symmetry_average")
    before = int((r.vol_in.mask & np.isfinite(r.vol_in.data)).sum())
    after = int(r.exp.has.sum())
    assert rec["order"] == r.order
    assert (rec["measured_before"], rec["measured_after"]) == (before, after)
    assert rec["filled"] == after - before > 0
    assert rec["orbits"] == int((r.exp.rep & r.exp.has).sum())
    # R_int: N measured members, each term |I − ⟨I⟩| carries the mean's error
    # (mean_tol); both sums are of N positive terms, each off by ≤ N·u relative
    # on either side: |ΔR|/R ≤ 4·N·u + Σ mean_tol / Σ|I − ⟨I⟩|.
    pooled = r.vol_in.mask & (r.exp.members >= 2)
    value = r.vol_in.data[pooled].astype(np.float64)
    dev = np.abs(value - r.exp.mean[pooled])
    r_int = dev.sum() / np.abs(value).sum()
    n = int(pooled.sum())
    rel = 4 * n * U64 + _mean_tol(r.exp, r.order, r.dtype)[pooled].sum() / dev.sum()
    assert abs(rec["r_int"] - r_int) <= rel * r_int


@each
@both
@slabbed
def test_a_symmetric_input_comes_back_unchanged(name, precision, slabs):
    """Each orbit's members equal (the reference's own average of a fully
    measured volume, the same float at every member) and whole orbits left
    unmeasured: the stage gives back the values, to the mean's tolerance, and
    the coverage, exactly."""
    case, dtype = CASES[name], PRECISIONS[precision]
    rows = _orbit_rows(name, case.generators)
    data, measured, sigma = _raw(case, rows)
    full = _volume(case, np.float64, data, np.ones_like(measured), sigma)
    symmetric = _expected(full, rows).mean.astype(dtype)
    gaps = _expected(_volume(case, np.float64, data, measured, sigma), rows).has
    vol = _volume(case, dtype, symmetric, gaps, sigma)
    before = _volume_copy(vol)
    exp = _expected(before, rows)
    flat = before.data.ravel()
    members = flat[np.where(rows >= 0, rows, 0)]
    assert ((members == flat[:, None]) | (rows < 0)).all()  # symmetric indeed
    out, _ = _run(vol, case.laue, SLABS[slabs])
    assert _worst(out.data, before.data, _mean_tol(exp, len(_group(case.generators)),
                                                   dtype)) <= 1.0
    np.testing.assert_array_equal(out.mask, before.mask)


# ---------------------------------------------------------------------------
# Negative controls: the comparison can fail
# ---------------------------------------------------------------------------
@each
def test_the_comparison_rejects_another_classes_average(name):
    """The expected volume of another Laue class (a subgroup, or a supergroup's
    proper subgroup), computed by the same reference on the same input, is not
    the stage's output: the known-answer comparison fails on it."""
    r = _case_run(name, "float64")
    other_rows = _orbits(r.case.axis_values(), _group(r.case.other))
    other = _expected(r.vol_in, other_rows)
    tol = _mean_tol(other, len(_group(r.case.other)), r.dtype)
    assert _worst(r.out.data, other.mean, tol) > 1.0
    # and the input itself, unaveraged, fails it too
    assert _worst(r.vol_in.data, r.exp.mean, _mean_tol(r.exp, r.order, r.dtype)) > 1.0
