# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The Bragg punch's node test and peak records, many nodes at once.

Two steps of the punch read a small window of the volume per lattice node or
per peak and spend their time in the Python around many small numpy calls:

- the **node test** (:meth:`BraggRemover._detect_integer` with
  ``integer_detect="significance"``): a window per node, then, gate after
  gate, the background shell, the significance and the width test, and the
  record of each node kept, with its core fit and fitted footprint;
- the **peak records** (:func:`nebula3d.pipeline.bragg_profile_from_records`):
  one core fit per punched peak (:meth:`BraggRemover.measure_peak_covariance`).

Here each step is one numpy call over the windows of many nodes, with the
same results, bit for bit.  The functions for one node at a time stay in
:mod:`nebula3d.analysis.bragg` (``_detect_integer_per_node``,
``_fit_integer_peak``, ``measure_peak_covariance``): they are the reference
these are tested against, and they take every call this module does not
cover and the nodes it hands back (below).

The node test keeps the gates of ``_detect_integer_per_node`` in their order;
each is applied to every node still standing before the next is computed:

1. the window about every node: its measured voxels, the brightest and where
   it is, the median and the robust σ (1.4826·MAD);
2. the background shell about the brightest voxel (1 < δᵀAδ ≤ 4), its count
   and median;
3. the significance over the aperture, against the threshold for the window;
4. the width test (core, 1× to 2× shell, 3× to 4× shell);
5. the record of each kept node: its core fit and fitted footprint made here
   for all kept nodes at once, the record itself by ``_integer_record``.

Why the bits stay
-----------------
- **Elementwise arithmetic and comparisons** (the quadratic form δᵀAδ, the
  excess, σ²): each voxel has the same operands in the same order whether
  the array holds one box or many.
- **Maximum, median, counts** are values of the data, whatever order they are
  found in. One partition per stack finds every median (:func:`group_medians`).
  A box cut by the grid's edge keeps its full size with the voxels beyond the
  edge marked unmeasured, which changes none of these, and a selection keeps
  the box's own (C) order, as ``win[mask]`` does. Its half-widths are clipped
  to n − 1 along an axis of n voxels first (:func:`clipped_widths`), which
  leaves the cut box as it was, so a box is laid out at most 2·n − 1 voxels
  along an axis and under twice its cut window.
- **Floating-point errors and warnings as the node-at-a-time functions give
  them**: those functions skip some arithmetic (a window of under 3 measured
  voxels, a node without an excess, a core they reject) and take some in
  Python floats, which never raise; this module takes it for many rows at
  once, in numpy. So a node or peak whose window or box holds a finite value
  out of :data:`SAFE_MIN` to :data:`SAFE_MAX` (data; σ where the significance
  or the width test uses it; every voxel of a fit window, all of which enter
  its excess) is handed back before any arithmetic on it, and within the
  bounds nothing here can overflow or underflow (the reasons beside the
  bounds). On such values the node-at-a-time functions run as they always
  have, errors and warnings included. Besides, as those functions do: a
  median takes the mean of the middle two only for a run of even length, the
  window's robust σ only where there is an excess, and a core's moments only
  for the cores they measure.
- **Zeros of both signs** are the exception: −0.0 and 0.0 compare equal, so
  which of them is a maximum or a middle value is the sort's choice. A node
  whose window has a zero maximum or median, or whose background shell has a
  zero median, while it holds a −0.0 is handed back (below); so is a peak
  record whose window median is such a zero. The other medians (the core
  fit's noise, the width test's shells) enter only a comparison or the width
  test's yes/no, where the sign of a zero changes nothing.
- **Sums** depend on the order of adding, and numpy's order depends on the
  length. A sum over the voxels a box selects takes them in the box's order,
  the selections of one length stacked and each row summed by numpy
  (:func:`group_sums`); a sum over a whole window (the core fit) stacks the
  windows at their exact size. Never padded.
- **Connected regions** (the core of a fit): one ``ndimage.label`` call for a
  stack, the windows laid end to end with an empty plane between two. A
  region is a set, not arithmetic.
- **3×3 matrix work** (the node ellipsoid, its inverse and box, the fit's
  ceiling, the fitted footprint) goes through BLAS and LAPACK. Called on a
  stack, numpy hands them one matrix at a time, as one call per node does;
  numpy does not promise the same bits, so every stacked call checks up to
  :data:`PROBE` of its nodes, spread evenly, against one call per node of
  the binding's own method, and if a bit differs this call and the rest of
  the node test (or of the records) go one node at a time
  (:class:`StackedSizes`).
- **A library call on one number** (the threshold for the brightest of n
  voxels, a square by ``**``) is called as before, once per distinct value or
  per node.

The window's own numbers (maximum, median, MAD) are taken in the volume's
storage precision, as the node-at-a-time function takes them (single
precision in the browser's build), everything after in double precision.

Hand-backs: the nodes above whose zeros could take either sign, a node
without a frame (the origin), and a node whose window or box holds a value
out of the safe bounds go to ``_detect_integer_per_node``, run on those
nodes alone (a node's verdict does not depend on the other nodes); a peak
record so marked is measured by ``measure_peak_covariance``. A node whose Q
lies along c\\* (its frame is built another way) or whose frame is not finite,
and any punch frame but the spherical one, get their node ellipsoid and
fitted footprint from the binding (``Footprints.size``) one at a time, stacked
with the rest. A call this module does not cover (another test than the
significance, another dtype or layout, or a regridded volume, whose punch
takes each sum's variance from the regrid's own weights,
``BraggRemover.regrid_noise``, which the sums here know nothing of) goes to
the node-at-a-time function whole.

Threads and memory: boxes of one size are stacked, at most :data:`CHUNK`
voxels a unit (:data:`LEAN_CHUNK` in lean memory, the browser's path), and
more only where one box is larger. A unit
reads its own boxes and writes nothing, so the units run on the run's threads
(``run_policy.units_in_order``) with the same results on any number of them;
lean memory, ``NEBULA3D_THREADS=1`` and the browser run them in turn.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

import numpy as np
from numpy.typing import NDArray

from nebula3d.analysis import bragg
from nebula3d.analysis.footprint import Footprint, Footprints, Measured, bounding_radii
from nebula3d.core import HKLVolume
from nebula3d.run_policy import current_policy, units_in_order

F64 = NDArray[np.float64]
I64 = NDArray[np.int64]
Bool = NDArray[np.bool_]
_T = TypeVar("_T")
_R = TypeVar("_R")

#: Voxels one unit works on at a time natively: it holds about 54 B a voxel
#: of working memory (7 MiB), and up to ``NEBULA3D_THREADS`` units run at once.
CHUNK = 1 << 17
#: The same in lean memory (the browser's path), where units run in turn.
LEAN_CHUNK = 1 << 16
#: Nodes on which a stacked 3×3 routine is checked against one call per node.
PROBE = 48

#: The magnitudes the many-at-once steps take: a node or peak whose window or
#: box holds a finite value (data; σ where it is used) of magnitude above
#: SAFE_MAX or below SAFE_MIN (zero aside) is handed back (:func:`extreme_rows`).
#: Within them no sum, difference, product, square or quotient these steps
#: take can overflow or underflow, in float64 or in float32 (the browser's
#: storage), so no floating-point error or warning can come from a step the
#: node-at-a-time functions skip, or take in Python floats:
#:
#: - float32 (the windows' medians and MADs): a + b and a − b are at most
#:   2·10³⁰ (the largest float32 is 3.4·10³⁸); a non-zero difference is at
#:   least ulp(10⁻³⁰) ≈ 1.2·10⁻³⁷, above the smallest normal float32, 1.2·10⁻³⁸;
#: - float64: σ² and noise² lie within 10⁻⁹² and 10⁶² (a non-zero difference
#:   of two values is at least 10⁻⁴⁶, a non-zero sum of such at least 10⁻⁶²);
#:   a sum over a box of up to 2⁴⁰ voxels stays under 10⁷⁵; z = excess / √var
#:   is at most 2⁴¹·10³⁰ / 10⁻⁴⁶ ≈ 10⁸⁹, and a non-zero one at least
#:   10⁻⁶² / 10³⁷ ≈ 10⁻⁹⁹; all far from 1.8·10³⁰⁸ and 2.2·10⁻³⁰⁸.
#:
#: Measured data are counts or intensities far inside these bounds, so on
#: them nothing is handed back (none on the demo).
SAFE_MAX = 1e30
SAFE_MIN = 1e-30

#: Says, at debug level only, when a stacked 3×3 routine's sample differed and
#: a call went one node at a time. The package configures no logging, so the
#: line reaches nothing (no run log, no tool result) unless a developer turns
#: debug logging on.
_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Kernels: many runs of values in one call
# ---------------------------------------------------------------------------


# Twin of np.median / np.nanmedian / utils.lean.median_1d of one run: keep the two in step.
def group_medians(values: NDArray[Any], counts: NDArray[np.intp]) -> NDArray[Any]:
    """``np.median`` of each run of *values*: run i is the next ``counts[i]``
    of them, none a NaN or an infinity. NaN for an empty run. In the values'
    own precision, as ``np.median`` of single-precision values is.

    A median is the middle value, or the mean of the middle two: the same
    numbers however they are found (a zero's sign aside: the callers hand
    those back). Each run is laid in a row between −inf on its left and +inf
    on its right so that its middle falls on the row's middle, and one
    partition finds every row's.
    """
    groups = counts.size
    if groups == 0:
        return np.empty(0, dtype=values.dtype)
    longest = int(counts.max())
    width = max(2, longest + longest % 2)     # even: the middle two are at width/2 − 1, width/2
    if int(counts.min()) == width:                     # every run fills its row
        rows = values.reshape(groups, width).copy()
    else:
        left = (width - counts) // 2
        rows = np.where(np.arange(width)[None, :] < left[:, None],
                        -np.inf, np.inf).astype(values.dtype)
        starts = np.cumsum(counts) - counts
        rows.reshape(-1)[np.arange(values.size)
                         + np.repeat(np.arange(groups) * width + left - starts, counts)] = values
    rows.partition((width // 2 - 1, width // 2), axis=1)
    low, high = rows[:, width // 2 - 1], rows[:, width // 2]
    # np.median: the middle one, or (a + b) / 2 of the middle two. Only the runs
    # of even length take the mean, as np.median does: no other arithmetic, so
    # no warning or floating-point error it would not raise.
    out = low.copy()
    even = np.flatnonzero((counts % 2 == 0) & (counts > 0))
    out[even] = (low[even] + high[even]) / 2.0
    out[counts == 0] = np.nan
    return out


# Twin of the sum of one 1-D selection in the node-at-a-time functions: keep the two in step.
def group_sums(values: F64, counts: NDArray[np.intp]) -> F64:
    """``run.sum()`` of each run of *values* (run i is the next ``counts[i]``),
    in numpy's own order of adding for a 1-D array of that length: the runs of
    one length are stacked and each row summed by numpy. 0.0 for an empty run."""
    out = np.zeros(counts.size)
    starts = np.cumsum(counts) - counts
    for n in np.unique(counts).tolist():
        if n == 0:
            continue
        rows = np.flatnonzero(counts == n)
        block = np.ascontiguousarray(values[starts[rows][:, None] + np.arange(n)[None, :]])
        out[rows] = block.sum(axis=1)
    return out


def has_negative_zero(values: NDArray[Any], counts: NDArray[np.intp], rows: I64) -> Bool:
    """For each of *rows*: whether its run of *values* holds a −0.0."""
    starts = np.cumsum(counts) - counts
    out = np.zeros(rows.size, dtype=bool)
    for j, r in enumerate(rows.tolist()):
        run = values[starts[r]:starts[r] + counts[r]]
        out[j] = bool(np.any((run == 0) & np.signbit(run)))
    return out


def zero_with_either_sign(values: NDArray[Any], counts: NDArray[np.intp],
                          medians: NDArray[Any], also: Bool | None = None) -> Bool:
    """The runs whose median (or *also*) is a zero while they hold a −0.0:
    zeros of both signs compare equal, so which of them is the middle one, or
    the largest, is the sort's to pick. These are handed back."""
    suspect = (medians == 0) if also is None else ((medians == 0) | also)
    out = np.zeros(counts.size, dtype=bool)
    rows = np.flatnonzero(suspect & (counts > 0))
    if rows.size:
        out[rows] = has_negative_zero(values, counts, rows)
    return out


# Twin of footprint.ellipsoid_inside and the quad of BraggRemover._background_shell and
# _broader_than_bragg: keep the two in step.
def quadratic_form(a: F64, dh: F64, dk: F64, dl: F64) -> F64:
    """δᵀAδ over each box: *a* is (n, 3, 3), the offsets (n, H), (n, K), (n, L);
    the result (n, H, K, L). Written as ``footprint.ellipsoid_inside`` writes
    it, term for term, so each voxel's value has the same bits."""
    a00, a11, a22 = (a[:, i, i][:, None, None, None] for i in range(3))
    a01, a02, a12 = (a[:, i, j][:, None, None, None] for i, j in ((0, 1), (0, 2), (1, 2)))
    hh, kk, ll = dh[:, :, None, None], dk[:, None, :, None], dl[:, None, None, :]
    quad: F64 = (a00 * hh * hh + a11 * kk * kk + a22 * ll * ll
                 + 2.0 * a01 * hh * kk + 2.0 * a02 * hh * ll + 2.0 * a12 * kk * ll)
    return quad


def extreme_rows(values: NDArray[Any], chosen: Bool) -> Bool:
    """For each row (n, ...): whether its *chosen* values hold a finite one of
    magnitude above :data:`SAFE_MAX`, or a non-zero one below :data:`SAFE_MIN`.
    Comparisons of finite numbers only: no floating-point flag is raised."""
    n = values.shape[0]
    finite = chosen & np.isfinite(values)
    size = np.abs(np.where(finite, values, 0.0).astype(np.float64, copy=False))
    per_row = int(np.prod(values.shape[1:]))
    out = ((size > SAFE_MAX) | ((size > 0) & (size < SAFE_MIN))).reshape(n, per_row).any(axis=1)
    return np.asarray(out, dtype=bool)


def nearest(axis: F64, values: I64) -> I64:
    """``int(np.argmin(np.abs(axis - v)))`` for every v."""
    distinct, inverse = np.unique(values, return_inverse=True)
    at: I64 = np.abs(axis[None, :] - distinct[:, None]).argmin(axis=1)
    return at[inverse.reshape(-1)]


def _in_order(unit: Callable[[_T], _R], items: Sequence[_T]) -> Iterator[_R]:
    """``unit(item)`` for every item, in the items' order, on the run's threads
    (``run_policy.units_in_order``; a unit reads its own boxes and writes
    nothing, so the results are the same on any number of threads)."""
    with units_in_order(unit, items, current_policy().threads_for(len(items))) as done:
        for _, result in done:
            yield result


def _chunk() -> int:
    """Voxels a unit works on at a time: :data:`CHUNK`, :data:`LEAN_CHUNK` in lean memory."""
    return LEAN_CHUNK if current_policy().lean_memory else CHUNK


def _parts(rows: I64, keys: I64, *, halves: bool) -> list[tuple[I64, I64]]:
    """*rows* grouped by their *keys* ((n, 3): a box's half-widths in voxels
    with *halves*, else a window's exact extent), at most :func:`_chunk`
    voxels a part: ``(rows, key)`` pairs, the units of a step."""
    out: list[tuple[I64, I64]] = []
    if not len(rows):
        return out
    distinct, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    chunk = _chunk()
    for g, key in enumerate(distinct):
        members = rows[inverse == g]
        voxels = int(np.prod(2 * key + 1)) if halves else int(np.prod(key))
        step = max(1, chunk // max(voxels, 1))
        out.extend((members[i:i + step], key) for i in range(0, members.size, step))
    return out


# ---------------------------------------------------------------------------
# The node ellipsoid and the fitted footprint at many centres (3×3 stacks)
# ---------------------------------------------------------------------------


def _dot_rows(x: F64) -> F64:
    """``v.dot(v)`` for every row v: the BLAS dot product, one row at a time."""
    out: F64 = np.matmul(x[:, None, :], x[:, :, None])[:, 0, 0]
    return out


def _cross_rows(a: F64, b: F64) -> F64:
    """``utils.lean.cross3(a, b)`` for every row: products and differences only."""
    a0, a1, a2 = a[..., 0], a[..., 1], a[..., 2]
    b0, b1, b2 = b[..., 0], b[..., 1], b[..., 2]
    return np.stack([a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0], axis=-1)


def _t(a: F64) -> F64:
    """Each matrix of a stack transposed (a view, as ``a.T`` is of one)."""
    return np.swapaxes(a, -1, -2)


def node_shapes_one_by_one(fp: Footprints, centres: F64, scale: float) -> tuple[F64, Bool]:
    """``fp.size(centre, scale=scale).shape`` for every centre, and where it is defined."""
    shapes = np.zeros((len(centres), 3, 3))
    defined = np.zeros(len(centres), dtype=bool)
    for i, c in enumerate(centres.tolist()):
        node = fp.size((c[0], c[1], c[2]), scale=scale)
        if node is not None and node.shape is not None:
            shapes[i], defined[i] = node.shape, True
    return shapes, defined


# Twin of footprint.spherical_frame and Footprints._spherical_shape_matrix: keep the two in step.
def node_shapes_stacked(fp: Footprints, centres: F64, scale: float) -> tuple[F64, Bool] | None:
    """:func:`node_shapes_one_by_one` with every routine called on the stack:
    ``footprint.spherical_frame`` and ``Footprints._spherical_shape_matrix``,
    line for line. ``None`` when the frame is not the spherical one. A centre
    whose Q lies along c* (its azimuth is built another way) or whose frame is
    not finite is sized by the binding itself."""
    s = fp.settings
    if str(s.punch_frame).lower() != "spherical" or s.punch_spherical_radii is None:
        return None
    radii = tuple(float(r) * max(0.0, float(scale)) + 0.0 for r in s.punch_spherical_radii)
    if min(radii) <= 0:
        return None
    ub = fp.ub
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        q = np.matmul(ub, centres[:, :, None])[:, :, 0]            # Q = UB·hkl
        nq = np.sqrt(_dot_rows(q))                                 # |Q| = √(Q·Q)
        defined = (nq > 0) & np.isfinite(nq)
        rho = q / nq[:, None]                                      # ρ̂ = Q/|Q|
        z = ub[:, 2] / max(float(np.linalg.norm(ub[:, 2])), 1e-300)  # unit c*
        phi = _cross_rows(z, rho)                                  # ẑ × ρ̂
        npn = np.sqrt(_dot_rows(phi))
        phi_hat = phi / npn[:, None]
        theta = _cross_rows(phi_hat, rho)                          # θ̂ = φ̂ × ρ̂
        plain = (defined & (npn >= 1e-8) & np.isfinite(phi).all(axis=1)
                 & np.isfinite(theta).all(axis=1))
        r_mat = np.stack([rho, theta, phi_hat], axis=2)            # columns ρ̂, θ̂, φ̂
        d = np.diag([1.0 / r**2 for r in radii])
        # A_Q = R·diag(1/r²)·Rᵀ, then A = UBᵀ·A_Q·UB
        a_q = r_mat @ d @ _t(r_mat)
        shapes = np.asarray(ub.T @ a_q @ ub, dtype=np.float64)
    other = np.flatnonzero(defined & ~plain)
    if other.size:
        shapes[other], defined[other] = node_shapes_one_by_one(fp, centres[other], scale)
    shapes[~defined] = 0.0
    return np.ascontiguousarray(shapes), defined


def half_boxes_one_by_one(shapes: F64, steps: F64, grid_shape: tuple[int, ...]) -> I64:
    """The half-widths, in voxels, of the box about each ellipsoid δᵀAδ ≤ 1, as
    the node-at-a-time function takes them: ``floor(bounding_radii(A) / step + 1e-9)``,
    at most n − 1 along an axis of n voxels (:func:`clipped_widths`)."""
    out = np.empty((len(shapes), 3), dtype=np.int64)
    for i, a in enumerate(shapes):
        out[i] = clipped_widths([int(np.floor(e / s + 1e-9))
                                 for e, s in zip(bounding_radii(a), steps)], grid_shape)
    return out


def clipped_widths(widths: Sequence[int], grid_shape: Sequence[int]) -> I64:
    """Half-widths in voxels (Python ints, any size) clipped to n − 1 along an
    axis of n voxels, then int64. A box of half-width w about a voxel of the
    grid, cut at its edges, is the whole axis once w ≥ n − 1, so the cut box is
    the node-at-a-time function's (which cuts Python ints, of any size), and
    the box laid out here, 2·w + 1 voxels, is at most 2·n − 1 along the axis
    and under twice the cut box (which holds at least min(n, w + 1) voxels)."""
    return np.array([min(int(w), int(n) - 1) for w, n in zip(widths, grid_shape)],
                    dtype=np.int64)


# Twin of footprint.bounding_radii and the node-at-a-time boxes' floor(e / s + 1e-9):
# keep the two in step.
def half_boxes_stacked(shapes: F64, steps: F64, grid_shape: tuple[int, ...]) -> I64 | None:
    """:func:`half_boxes_one_by_one` with the inverse taken on the stack, the
    widths clipped as there before they become int64. None where a width is
    not finite: one at a time, :func:`int` then raises on it as the
    node-at-a-time function does."""
    inv = np.linalg.inv(shapes)
    ext = np.sqrt(np.maximum(np.diagonal(inv, axis1=1, axis2=2), 0.0))
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        reach = np.floor(ext / steps[None, :] + 1e-9)
    if not np.isfinite(reach).all():
        return None
    most = np.array(grid_shape, dtype=np.float64)[None, :] - 1.0
    return np.minimum(reach, most).astype(np.int64)


# Twin of footprint.clip_ellipsoid: keep the two in step.
def _clip_stacked(m: F64, ref: F64, *, upper: bool) -> F64:
    """``footprint.clip_ellipsoid(m, ref, upper=upper)`` on stacks, line for line."""
    w, v = np.linalg.eigh(ref)
    w = np.clip(w, np.finfo(np.float64).tiny, None)
    # ref^½ = V·diag(√w)·Vᵀ and ref^−½ = V·diag(1/√w)·Vᵀ
    half = (v * np.sqrt(w)[:, None, :]) @ _t(v)
    ihalf = (v / np.sqrt(w)[:, None, :]) @ _t(v)
    # m where ref is the unit sphere; its squared principal radii clipped at 1
    lam, u = np.linalg.eigh(ihalf @ m @ ihalf)
    lam = np.minimum(lam, 1.0) if upper else np.maximum(lam, 1.0)
    out = half @ ((u * lam[:, None, :]) @ _t(u)) @ half
    return np.asarray(0.5 * (out + _t(out)), dtype=np.float64)


def fitted_shapes_one_by_one(fp: Footprints, centres: F64, cov: F64) -> tuple[F64, Bool]:
    """``fp.size(centre, Measured(cov=cov)).shape`` for every peak, and where
    there is one (the node ellipsoid, its floor, is defined)."""
    shapes = np.zeros((len(centres), 3, 3))
    defined = np.zeros(len(centres), dtype=bool)
    for i, c in enumerate(centres.tolist()):
        found = fp.size((c[0], c[1], c[2]), Measured(cov=cov[i]))
        if found is not None and found.shape is not None:
            shapes[i], defined[i] = found.shape, True
    return shapes, defined


# Twin of Footprints._tilted and Footprints._shape_from_q_covariance: keep the two in step.
def fitted_shapes_stacked(fp: Footprints, centres: F64, cov: F64) -> tuple[F64, Bool] | None:
    """:func:`fitted_shapes_one_by_one` with every routine on the stack:
    ``Footprints._tilted`` and ``_shape_from_q_covariance``, line for line.
    ``None`` when the frame is not the spherical one."""
    s = fp.settings
    floors = node_shapes_stacked(fp, centres, 1.0)      # the node ellipsoid at the fitted centre
    if floors is None:
        return None
    a_floor, defined = floors
    shapes = np.zeros((len(centres), 3, 3))
    rows = np.flatnonzero(defined)
    if not rows.size:
        return shapes, defined
    ub = fp.ub
    floor = np.linalg.inv(a_floor[rows])
    if s.integer_fit_max_radius_hkl is not None:
        ceiling = np.broadcast_to(
            np.diag([float(r) ** 2 for r in s.integer_fit_max_radius_hkl]), floor.shape)
    else:
        ceiling = floor * float(s.max_radius_scale) ** 2
    n_sigma = max(float(s.integer_fit_radius_n_sigma), 0.0)
    # principal axes of Σ_Q = UB·C·UBᵀ; each radius n_σ·√λ plus half a voxel along it
    lam, u = np.linalg.eigh(ub @ cov[rows] @ ub.T)
    voxel_q = ub * np.abs(np.asarray(fp.steps))
    pad = 0.5 * np.sqrt(((_t(u) @ voxel_q) ** 2).sum(axis=2))
    r = n_sigma * np.sqrt(np.clip(lam, 0.0, None)) + pad
    r = np.maximum(r, np.finfo(np.float64).eps)
    m_q = (u * (r**2)[:, None, :]) @ _t(u)
    if not s.integer_fit_unconstrained:
        m_q = _clip_stacked(m_q, ub @ ceiling @ ub.T, upper=True)
        m_q = _clip_stacked(m_q, ub @ floor @ ub.T, upper=False)
    a = ub.T @ np.linalg.inv(m_q) @ ub
    shapes[rows] = np.asarray(0.5 * (a + _t(a)), dtype=np.float64)
    return shapes, defined


class StackedSizes:
    """The binding's 3×3 sizing for many centres of one call: on stacks while a
    sample of every stacked call has the bits of one call per node, else one
    node at a time (from the first call whose sample differs, for the rest of
    the call this belongs to)."""

    def __init__(self, fp: Footprints, grid_shape: tuple[int, ...]) -> None:
        self.fp = fp
        self.grid_shape = tuple(int(n) for n in grid_shape)
        self.steps = np.abs(np.asarray(fp.steps, dtype=np.float64))
        self.stacked = True
        self.probes = 0

    def _sample(self, n: int) -> I64:
        """Up to :data:`PROBE` of *n* rows, spread evenly, first and last among them."""
        return np.unique(np.linspace(0, n - 1, min(n, PROBE)).astype(np.int64))

    def _agrees(self, got: tuple[F64, Bool], want: tuple[F64, Bool], rows: I64) -> bool:
        self.probes += rows.size
        return (got[0][rows].tobytes() == want[0].tobytes()
                and bool(np.array_equal(got[1][rows], want[1])))

    def _one_at_a_time(self, routine: str) -> None:
        """From now on, one node at a time: *routine*'s stacked sample differed."""
        self.stacked = False
        _log.debug("bragg_batch: the stacked %s differed from one call per node on its "
                   "sample; this call and the rest of its step go one node at a time", routine)

    def node_shapes(self, centres: F64, scale: float = 1.0) -> tuple[F64, Bool]:
        """``fp.size(centre, scale=scale).shape`` for every centre (the node
        ellipsoid), and where it is defined."""
        if self.stacked and len(centres):
            got = node_shapes_stacked(self.fp, centres, scale)
            if got is not None:
                rows = self._sample(len(centres))
                if self._agrees(got, node_shapes_one_by_one(self.fp, centres[rows], scale), rows):
                    return got
                self._one_at_a_time("node ellipsoid")
        return node_shapes_one_by_one(self.fp, centres, scale)

    def half_boxes(self, shapes: F64) -> I64:
        """The half-widths in voxels of the box about each ellipsoid."""
        if self.stacked and len(shapes):
            got = half_boxes_stacked(shapes, self.steps, self.grid_shape)
            if got is not None:
                rows = self._sample(len(shapes))
                self.probes += rows.size
                one = half_boxes_one_by_one(shapes[rows], self.steps, self.grid_shape)
                if np.array_equal(got[rows], one):
                    return got
                self._one_at_a_time("box half-widths")
        return half_boxes_one_by_one(shapes, self.steps, self.grid_shape)

    # Twin of Footprints.ceiling and Footprints._fit_ceiling: keep the two in step.
    def ceilings(self, centres: F64) -> tuple[F64, Bool]:
        """``fp.ceiling(centre)`` for every centre (the radius matrix a fitted
        footprint may not exceed), and where it is defined."""
        fp = self.fp
        if self.stacked and len(centres) and fp.settings.integer_fit_max_radius_hkl is None:
            shapes, defined = self.node_shapes(centres)
            if self.stacked:
                got = np.zeros_like(shapes)
                # the node ellipsoid's radius matrix A⁻¹, times max_radius_scale²
                got[defined] = (np.linalg.inv(shapes[defined])
                                * float(fp.settings.max_radius_scale) ** 2)
                rows = self._sample(len(centres))
                if self._agrees((got, defined), self._ceilings_one_by_one(centres[rows]), rows):
                    return got, defined
                self._one_at_a_time("fit ceiling")
        return self._ceilings_one_by_one(centres)

    def _ceilings_one_by_one(self, centres: F64) -> tuple[F64, Bool]:
        out = np.zeros((len(centres), 3, 3))
        defined = np.zeros(len(centres), dtype=bool)
        for i, c in enumerate(centres.tolist()):
            radius = self.fp.ceiling((c[0], c[1], c[2]))
            if radius is not None:
                out[i], defined[i] = radius, True
        return out, defined

    def fitted_shapes(self, centres: F64, cov: F64) -> tuple[F64, Bool]:
        """``fp.size(centre, Measured(cov=cov)).shape`` for every peak (the
        fitted footprint), and where there is one."""
        if self.stacked and len(centres):
            with np.errstate(all="ignore"):
                try:
                    got = fitted_shapes_stacked(self.fp, centres, cov)
                except np.linalg.LinAlgError:     # one at a time raises at its node, as before
                    got = None
            if got is not None:
                rows = self._sample(len(centres))
                if self._agrees(got, fitted_shapes_one_by_one(self.fp, centres[rows], cov[rows]),
                                rows):
                    return got
                self._one_at_a_time("fitted footprint")
        return fitted_shapes_one_by_one(self.fp, centres, cov)


# ---------------------------------------------------------------------------
# Boxes about many voxels
# ---------------------------------------------------------------------------


class _Grid:
    """The volume as the boxes read it: flat views of its arrays and its axes."""

    def __init__(self, vol: HKLVolume) -> None:
        self.shape = vol.shape
        self.axes = (vol.h_axis, vol.k_axis, vol.l_axis)
        self.data = vol.data.reshape(-1)
        self.sigma = vol.sigma.reshape(-1)
        self.mask = vol.mask.reshape(-1)


class _Box:
    """A stack of boxes of one size about ``voxels`` (n, 3), ``half`` voxels
    either side of each, cut at the grid's edge.

    A cut box keeps its full size here with the voxels beyond the edge marked
    unmeasured, which changes no count, median or selection: a box's voxels
    are in C order, the cut window's order with the outside ones left out.
    *half* is clipped to the grid (:func:`clipped_widths`), so a box is at
    most 2·n − 1 voxels along an axis of n.
    """

    def __init__(self, grid: _Grid, voxels: I64, half: I64) -> None:
        self.grid = grid
        self.n = len(voxels)
        self.dims = tuple(int(2 * w + 1) for w in half)
        self.centre = tuple(int(w) for w in half)        # the voxel's place in its box
        nh, nk, nl = grid.shape
        index: list[I64] = []
        inside: list[Bool] = []
        for ax in range(3):
            i = voxels[:, ax][:, None] + np.arange(-half[ax], half[ax] + 1)[None, :]
            inside.append((i >= 0) & (i < grid.shape[ax]))
            index.append(np.clip(i, 0, grid.shape[ax] - 1))
        self.index = index
        self._inside: Bool | None = None
        if not all(bool(i.all()) for i in inside):
            self._inside = (inside[0][:, :, None, None] & inside[1][:, None, :, None]
                            & inside[2][:, None, None, :])
        # the voxels' flat indices, in 32 bits where the grid allows
        kind: np.dtype[Any] = np.dtype(np.int32 if nh * nk * nl < 2**31 else np.int64)
        self.flat: NDArray[Any] = ((index[0] * (nk * nl)).astype(kind)[:, :, None, None]
                     + (index[1] * nl).astype(kind)[:, None, :, None]
                     + index[2].astype(kind)[:, None, None, :])
        self._data: NDArray[Any] | None = None

    @property
    def data(self) -> NDArray[Any]:
        """The boxes' intensities, in the volume's storage precision."""
        if self._data is None:
            self._data = self.grid.data[self.flat]
        return self._data

    def offsets(self, centres: F64) -> tuple[F64, F64, F64]:
        """Each box's H, K and L coordinates less its centre's: (n, H), (n, K), (n, L)."""
        dh, dk, dl = (self.grid.axes[ax][self.index[ax]] - centres[:, ax][:, None]
                      for ax in range(3))
        return dh, dk, dl

    def measured(self) -> Bool:
        """The voxels of each box that are on the grid, unmasked and finite."""
        ok: Bool = self.grid.mask[self.flat] & np.isfinite(self.data)
        return ok if self._inside is None else ok & self._inside

    def counts(self, chosen: Bool) -> NDArray[np.intp]:
        """How many voxels of each box *chosen* holds."""
        return np.count_nonzero(chosen.reshape(self.n, -1), axis=1)

    def at_centre(self, array: NDArray[Any]) -> NDArray[Any]:
        """Each box's value at its own voxel (a view)."""
        return array[:, self.centre[0], self.centre[1], self.centre[2]]

    def values(self, chosen: Bool) -> F64:
        """The intensities of the chosen voxels in double precision, box after
        box, each box's in its own order (as ``win[chosen]`` gives them)."""
        return self.data[chosen].astype(np.float64, copy=False)

    def errors(self, chosen: Bool) -> F64:
        """The errors (σ) of the chosen voxels, likewise."""
        return self.grid.sigma[self.flat[chosen]].astype(np.float64, copy=False)


def _flat_windows(grid: _Grid, lo: I64, dims: I64) -> tuple[NDArray[Any], list[I64]]:
    """The flat indices of windows of exact size *dims* from corners *lo*
    (n, 3), as (n, dH, dK, dL), and each window's indices along H, K, L."""
    nh, nk, nl = grid.shape
    index = [lo[:, ax][:, None] + np.arange(int(dims[ax]))[None, :] for ax in range(3)]
    flat = ((index[0] * (nk * nl))[:, :, None, None]
            + (index[1] * nl)[:, None, :, None] + index[2][:, None, None, :])
    return flat, index


# ---------------------------------------------------------------------------
# The node test
# ---------------------------------------------------------------------------


def covers(remover: bragg.BraggRemover, vol: HKLVolume) -> bool:
    """Whether :func:`node_test` takes this call: the significance test, on a
    volume of float64 or float32 data and σ and a boolean mask, C-ordered,
    with float64 axes, and no regrid to allow for.

    A remover told of a regrid (``BraggRemover.regrid_noise``) takes the
    variance of each aperture's and shell's sum from the regrid's own weights
    (:meth:`~nebula3d.analysis.regrid_noise.RegridNoise.sum_factor`, one set
    of voxels at a time); the sums here add σ² as if the voxels were
    independent.  Such a call goes to the node-at-a-time functions whole,
    where the factor is applied (tests/test_punch_after_regrid.py).
    """
    return (remover.integer_detect == "significance"
            and remover.regrid_noise is None
            and vol.data.ndim == 3
            and vol.data.shape == vol.sigma.shape == vol.mask.shape
            and vol.data.dtype in (np.float64, np.float32)
            and vol.sigma.dtype in (np.float64, np.float32)
            and vol.mask.dtype == np.bool_
            and all(a.flags.c_contiguous for a in (vol.data, vol.sigma, vol.mask))
            and _float64_axes(vol))


def _float64_axes(vol: HKLVolume) -> bool:
    """Whether the volume's H, K and L axes are 1-D float64, as every loader
    makes them. With float32 axes the node-at-a-time functions find a node's
    or a centre's nearest voxel in float32 (an array less a Python float), and
    the many-at-once ones would in float64: another voxel at a midpoint."""
    return all(a.ndim == 1 and a.dtype == np.float64
               for a in (vol.h_axis, vol.k_axis, vol.l_axis))


# Twin of BraggRemover._detect_integer_per_node: keep the two in step.
def node_test(remover: bragg.BraggRemover, vol: HKLVolume, fp: Footprints, *,
              stats: dict[str, Any] | None = None) -> list[bragg._PeakPunch]:
    """``BraggRemover._detect_integer`` (``integer_detect="significance"``) for
    all nodes at once, with the same records and the same ``_node_report``
    (this module's docstring). *fp* are the footprints of *vol* under the
    remover's settings. *stats*, when given, is filled with what the call did
    (for the tests)."""
    min_voxels = bragg._SHELL_MIN_VOXELS      # read at the call, as the function does
    remover._node_report.clear()
    leave_to_search = remover.mode == "both"
    nodes = remover.enumerate_bragg(vol)
    total = len(nodes)
    grid = _Grid(vol)
    sizes = StackedSizes(fp, vol.shape)
    node = np.array(nodes, dtype=np.int64).reshape(-1, 3)

    # 1. The window about every node: how many measured voxels, the brightest
    #    and where, the median, and the robust σ (1.4826·MAD).
    at = np.stack([nearest(axis, node[:, ax]) for ax, axis in enumerate(grid.axes)], axis=1)
    half = np.broadcast_to(clipped_widths(remover._detect_half_widths(vol), vol.shape),
                           (total, 3))
    count = np.zeros(total, dtype=np.int64)
    peak = np.full(total, np.nan)
    local_bg = np.full(total, np.nan)
    noise = np.full(total, np.nan)
    voxel = np.zeros((total, 3), dtype=np.int64)
    back = np.zeros(total, dtype=bool)                  # handed back

    # Twin of the window lines of BraggRemover._detect_integer_per_node (nanmax,
    # nanmedian, nanargmax): keep the two in step.
    def window(part: tuple[I64, I64]) -> tuple[Any, ...]:
        rows, size = part
        box = _Box(grid, at[rows], size)
        ok = box.measured().reshape(box.n, -1)
        # A window holding a value outside the safe bounds is handed back
        # before any arithmetic: none is done on it here.
        extreme = extreme_rows(box.data.reshape(box.n, -1), ok)
        ok &= ~extreme[:, None]
        n = np.count_nonzero(ok, axis=1)
        win = np.where(ok, box.data.reshape(box.n, -1), -np.inf)
        where = win.argmax(axis=1)                      # the first of the brightest, in C order
        top = win[np.arange(box.n), where]
        off = np.stack(np.unravel_index(where, box.dims), axis=1) - np.array(box.centre)
        values = win[ok]
        med = group_medians(values, n)
        # The robust σ only where the node-at-a-time function takes it: a window
        # of 3 or more measured voxels with an excess (peak − median > 0).
        # Elsewhere it would be arithmetic that function never does. NaN where
        # not taken.
        with np.errstate(invalid="ignore"):     # empty windows: −inf − NaN
            excess = (n >= 3) & (top.astype(np.float64) - med.astype(np.float64) > 0)
        taken = np.repeat(excess, n)
        spread_of = np.where(excess, n, 0)
        mad = group_medians(np.abs(values[taken] - np.repeat(med, n)[taken]), spread_of)
        zero = zero_with_either_sign(values, n, med, also=top == 0) & (n >= 3)
        spread = mad.astype(np.float64) * 1.4826
        return (rows, n, top, med, spread,
                at[rows] + np.where((n > 0)[:, None], off, 0), zero | extreme)

    every = np.arange(total)
    for rows, n, top, med, spread, where, zero in _in_order(window,
                                                            _parts(every, half, halves=True)):
        count[rows], peak[rows], local_bg[rows], noise[rows] = n, top, med, spread
        voxel[rows], back[rows] = where, zero

    # A node is examined when its window holds 3 measured voxels; a window
    # whose maximum is its median holds no excess at all.
    examined = (count >= 3) & ~back
    with np.errstate(invalid="ignore"):
        alive = examined & (peak - local_bg > 0)
    centre = np.stack([axis[voxel[:, ax]] for ax, axis in enumerate(grid.axes)], axis=1)

    # 2. The background shell: the measured voxels between 1× and 2× the node
    #    ellipsoid about the brightest voxel (1 < δᵀAδ ≤ 4). Its median is the
    #    background when it holds _SHELL_MIN_VOXELS or more. Under that floor
    #    the test cannot judge the node: with mode="both" it is left to the
    #    search, else judged against the window's median.
    idx = np.flatnonzero(alive)
    with_excess = int(idx.size)
    shape1 = np.zeros((total, 3, 3))
    shape1[idx], defined = sizes.node_shapes(centre[idx])
    back[idx[~defined]] = True                          # no frame (the origin)
    alive[idx[~defined]] = False
    idx = idx[defined]
    shell_n = np.zeros(total, dtype=np.int64)
    shell_bg = np.full(total, np.nan)

    # Twin of BraggRemover._background_shell: keep the two in step.
    def shell_of(part: tuple[I64, I64]) -> tuple[Any, ...]:
        rows, size = part
        box = _Box(grid, voxel[rows], size)
        measured = box.measured()
        extreme = extreme_rows(box.data, measured)          # handed back, no arithmetic
        quad = quadratic_form(shape1[rows], *box.offsets(centre[rows]))
        shell = (quad > 1.0) & (quad <= 4.0) & measured
        n = box.counts(shell)
        enough = (n >= min_voxels) & ~extreme
        values = box.values(shell & enough[:, None, None, None])
        used = np.where(enough, n, 0)
        med = group_medians(values, used)
        return rows, n, med, zero_with_either_sign(values, used, med) | extreme

    # A/4 is the ellipsoid with every radius doubled: the shell's outer edge
    shell_half = sizes.half_boxes(shape1[idx] / 4.0)
    for rows, n, med, zero in _in_order(shell_of, _parts(idx, shell_half, halves=True)):
        shell_n[rows], shell_bg[rows], back[rows] = n, med, zero
    alive &= ~back
    examined &= ~back
    under_floor = alive & (shell_n < min_voxels)
    if leave_to_search:
        alive &= ~under_floor
    background = np.where(shell_n >= min_voxels, shell_bg, local_bg)

    # 3. The significance: z = Σ(I − background) / √Σσ² over the measured
    #    voxels inside the node ellipsoid scaled by the aperture, the voxel
    #    itself always counted; the window's σ stands in where the volume has
    #    none. Kept when z reaches the threshold for the brightest of the
    #    window's voxels.
    idx = np.flatnonzero(alive)
    z = np.full(total, np.nan)
    aperture = max(float(remover.significance_aperture), 1e-6)
    shape_a = np.zeros((total, 3, 3))
    shape_a[idx], defined = sizes.node_shapes(centre[idx], aperture)
    z[idx[~defined]] = np.inf                           # not reached: handed back above
    idx = idx[defined]
    noise2 = np.zeros(total)
    noise2[idx] = [float(x) ** 2 if np.isfinite(x) else 0.0 for x in noise[idx].tolist()]
    by_sigma = remover.significance_noise == "sigma"

    # Twin of BraggRemover._peak_significance: keep the two in step.
    def significance(part: tuple[I64, I64]) -> tuple[Any, ...]:
        rows, size = part
        box = _Box(grid, voxel[rows], size)
        measured = box.measured()
        extreme = extreme_rows(box.data, measured)          # handed back, no arithmetic
        if by_sigma:
            extreme |= extreme_rows(box.grid.sigma[box.flat], measured)
        inside = quadratic_form(shape_a[rows], *box.offsets(centre[rows])) <= 1.0
        box.at_centre(inside)[:] = True
        use = inside & measured & ~extreme[:, None, None, None]
        n = box.counts(use)
        excess = group_sums(box.values(use) - np.repeat(background[rows], n), n)
        if by_sigma:
            sigma = box.errors(use)
            with np.errstate(invalid="ignore"):
                usable = np.isfinite(sigma) & (sigma > 0)
            var = group_sums(np.where(usable, sigma * sigma, np.repeat(noise2[rows], n)), n)
        else:
            var = noise2[rows] * n
        with np.errstate(invalid="ignore", divide="ignore"):   # var ≤ 0 is not divided by
            zz = np.where(var <= 0, np.inf, excess / np.sqrt(var))
        return rows, np.where(n == 0, -np.inf, zz), extreme

    aperture_half = sizes.half_boxes(shape_a[idx])
    for rows, zz, extreme in _in_order(significance, _parts(idx, aperture_half, halves=True)):
        z[rows], back[rows] = zz, back[rows] | extreme
    alive &= ~back
    idx = np.flatnonzero(alive)
    threshold = {int(n): remover._window_threshold(int(n)) for n in np.unique(count[idx])}
    with np.errstate(invalid="ignore"):
        alive[idx] = z[idx] >= np.array([threshold[int(n)] for n in count[idx].tolist()],
                                        dtype=np.float64)
    significant = int(np.count_nonzero(alive))

    # 4. The width test: a node whose excess is resolvably broader than a
    #    Bragg peak is not one.
    if remover.integer_max_shell_fraction is not None:
        idx = np.flatnonzero(alive)
        broader, extreme = _broader_than_bragg(remover, grid, sizes, voxel[idx], centre[idx],
                                               shape1[idx], noise[idx], aperture, min_voxels)
        alive[idx] = ~broader & ~extreme
        back[idx] |= extreme

    # 5. The nodes handed back, by the node-at-a-time function on those nodes
    #    alone; the record of every kept node, its fit made here for all of
    #    them at once; both in the nodes' order.
    kept: dict[int, bragg._PeakPunch] = {}
    # a node handed back at any step is the node-at-a-time function's alone
    floor = set(np.flatnonzero(under_floor & ~back).tolist())
    n_examined = int(np.count_nonzero(examined & ~back))
    alive &= ~back
    handed = np.flatnonzero(back)
    if handed.size:
        place = {nodes[i]: int(i) for i in handed.tolist()}
        records = remover._detect_integer_per_node(vol, None, fp=fp, nodes=list(place))
        report = dict(remover._node_report)
        for record in records:
            assert record.source_node_hkl is not None   # a node's record names its node
            kept[place[record.source_node_hkl]] = record
        floor.update(place[n] for n in report.get("nodes", []))
        n_examined += int(report.get("examined", 0))
    rows = np.flatnonzero(alive)
    fits = _fits_of_kept(remover, vol, grid, sizes, voxel[rows], centre[rows], local_bg[rows])
    for j, i in enumerate(rows.tolist()):
        kept[i] = remover._integer_record(
            vol, nodes[i], (int(voxel[i, 0]), int(voxel[i, 1]), int(voxel[i, 2])),
            float(peak[i]), float(local_bg[i]), float(z[i]), fp, fit=fits[j])
    under = [nodes[i] for i in sorted(floor)]
    remover._node_report.clear()
    remover._node_report.update(
        examined=n_examined, under_floor=len(under), nodes=under,
        min_voxels=min_voxels, voxel_q=remover.voxel_edge_q(vol),
        needs_q=remover.node_test_limit(vol, fp), left_to_search=leave_to_search)
    if stats is not None:
        stats.update(nodes=total, with_excess=with_excess, significant=significant,
                     kept=len(kept), examined=n_examined, under_floor=len(under),
                     handed_back=int(handed.size), stacked=sizes.stacked,
                     probes=sizes.probes, fitted_here=sum(f is not None for f in fits))
    return [kept[i] for i in sorted(kept)]


# Twin of BraggRemover._broader_than_bragg: keep the two in step.
def _broader_than_bragg(remover: bragg.BraggRemover, grid: _Grid, sizes: StackedSizes,
                        voxel: I64, centre: F64, shape: F64, noise: F64, aperture: float,
                        min_voxels: int) -> tuple[Bool, Bool]:
    """``BraggRemover._broader_than_bragg`` at every voxel, and the voxels
    whose box holds a value outside the safe bounds (handed back).

    Against the median of a far shell (3× to 4× the node ellipsoid), the share
    of the core's excess that the 1× to 2× shell still holds; broader when that
    share exceeds ``integer_max_shell_fraction`` by more than two standard
    errors. Not broader when a shell holds under _SHELL_MIN_VOXELS measured
    voxels or the core has no excess.
    """
    out = np.zeros(len(voxel), dtype=bool)
    fill = np.where(np.isfinite(noise), noise, 0.0)     # stands in for σ where the volume has none
    max_fraction = float(remover.integer_max_shell_fraction)  # type: ignore[arg-type]

    def judge(part: tuple[I64, I64]) -> tuple[I64, Bool, Bool]:
        rows, size = part
        box = _Box(grid, voxel[rows], size)
        quad = quadratic_form(shape[rows], *box.offsets(centre[rows]))
        ok = box.measured()
        # handed back, no arithmetic on their values: data or σ out of the safe bounds
        extreme = extreme_rows(box.data, ok) | extreme_rows(box.grid.sigma[box.flat], ok)
        ok = ok & ~extreme[:, None, None, None]
        # core: δᵀAδ ≤ aperture², the voxel itself counted when measured; a shell: lo² < δᵀAδ ≤ hi²
        core = ok & (quad <= aperture * aperture)
        box.at_centre(core)[:] = box.at_centre(ok)
        near = ok & (quad > 1.0 * 1.0) & (quad <= 2.0 * 2.0)
        far = ok & (quad > 3.0 * 3.0) & (quad <= 4.0 * 4.0)
        n_near, n_far, n_core = box.counts(near), box.counts(far), box.counts(core)
        judged = (n_near >= min_voxels) & (n_far >= min_voxels) & (n_core > 0)
        verdict = np.zeros(box.n, dtype=bool)
        if not judged.any():
            return rows, verdict, extreme
        keep = judged[:, None, None, None]
        stat = []
        for chosen, n in ((near, n_near), (far, n_far), (core, n_core)):
            chosen = chosen & keep
            n = np.where(judged, n, 0)
            sigma = box.errors(chosen)
            with np.errstate(invalid="ignore"):
                usable = np.isfinite(sigma) & (sigma > 0)
            stat.append((box.values(chosen), np.where(usable, sigma, np.repeat(fill[rows], n)), n))
        # a shell: its median, and the standard error of a median, √(π/2)·σ/√n
        v, s, n = stat[0]
        near_med, near_err = group_medians(v, n), 1.2533 * group_medians(s, n) / np.sqrt(n_near)
        v, s, n = stat[1]
        far_med, far_err = group_medians(v, n), 1.2533 * group_medians(s, n) / np.sqrt(n_far)
        # the core: its mean c, with standard error √(Σσ²) / n
        v, s, n = stat[2]
        with np.errstate(invalid="ignore", divide="ignore"):
            c_all = group_sums(v, n) / n_core
            c_err_all = np.sqrt(group_sums(s ** 2, n)) / n_core
        for j in np.flatnonzero(judged).tolist():
            c, c_err = float(c_all[j]), float(c_err_all[j])
            near0, far0 = float(near_med[j]), float(far_med[j])
            excess = c - far0
            if not excess > 0:
                continue
            # frac = (near − far) / (c − far), and its standard error by propagation:
            # σ_frac² = [σ_near² + ((1 − frac)·σ_far)² + (frac·σ_c)²] / (c − far)²
            frac = (near0 - far0) / excess
            err = float(np.sqrt(near_err[j] ** 2 + (far_err[j] * (1.0 - frac)) ** 2
                                + (frac * c_err) ** 2)) / excess
            verdict[j] = bool(frac - max_fraction > 2.0 * err)
        return rows, verdict, extreme

    # A/16: every radius × 4, the far shell's outer edge
    every = np.arange(len(voxel))
    far_half = sizes.half_boxes(shape / 16.0)
    handed = np.zeros(len(voxel), dtype=bool)
    for rows, verdict, extreme in _in_order(judge, _parts(every, far_half, halves=True)):
        out[rows], handed[rows] = verdict, extreme
    return out, handed


# ---------------------------------------------------------------------------
# Core fits of many peaks
# ---------------------------------------------------------------------------


# Twin of BraggRemover._core_moments: keep the two in step.
def core_moments(remover: bragg.BraggRemover, vol: HKLVolume, grid: _Grid, voxel: I64,
                 local_bg: F64, lo: I64, hi: I64) -> tuple[Bool, F64, F64, Bool]:
    """``remover._core_moments(vol, voxel[i], local_bg[i], window i)`` for every
    i, the window ``lo[i]`` to ``hi[i]`` (exclusive) along H, K, L. Returns
    where a fit exists, the centroids (n, 3), the covariances (n, 3, 3), and
    the windows handed back (a value out of the safe bounds), which the
    caller measures one at a time.

    The rules are ``_core_moments``', in its order: the core is the region
    connected to the voxel whose excess over the background is at least
    ``integer_fit_threshold_frac`` of the voxel's; none when the cut is within
    the window's noise, the core has under 3 voxels or no positive weight.
    The windows of one size are stacked, at their exact size: every sum runs
    over a whole window in its own (C) order, as numpy adds one window.
    """
    from scipy import ndimage

    from nebula3d.analysis.bragg import _core_variance_fraction

    total = len(voxel)
    ok = np.zeros(total, dtype=bool)
    mean = np.zeros((total, 3))
    cov = np.zeros((total, 3, 3))
    if total == 0:
        return ok, mean, cov, np.zeros(0, dtype=bool)
    frac = max(0.0, float(remover.integer_fit_threshold_frac))
    n_mad = max(0.0, float(remover.integer_fit_noise_n_mad))
    kappa = _core_variance_fraction(frac)
    full = (np.ones((3, 3, 3), dtype=bool))

    def fit(part: tuple[I64, I64]) -> tuple[I64, F64, F64, I64]:
        rows, dims = part
        size = int(np.prod(dims))                       # voxels a window
        flat, index = _flat_windows(grid, lo[rows], dims)
        win = grid.data[flat].astype(np.float64, copy=False)
        # win − background runs over every voxel of a window (measured or not),
        # so a window holding any finite value out of the safe bounds is handed
        # back before any arithmetic, and the rest worked on alone
        extreme = extreme_rows(win, np.ones(win.shape, dtype=bool))
        rows, flat, win = rows[~extreme], flat[~extreme], win[~extreme]
        index = [i[~extreme] for i in index]
        n = rows.size
        good = grid.mask[flat] & np.isfinite(win)
        loc = (np.arange(n), *(voxel[rows, ax] - lo[rows, ax] for ax in range(3)))
        count = np.count_nonzero(good.reshape(n, size), axis=1)
        alive = good[loc] & (count >= 3)
        excess = np.where(good, win - local_bg[rows][:, None, None, None], 0.0)
        peak_excess = excess[loc]
        with np.errstate(invalid="ignore"):
            alive &= np.isfinite(peak_excess) & (peak_excess > 0)
        # The cut must clear the noise: 1.4826·MAD of the window's measured voxels.
        values = win[good]
        med = group_medians(values, count)
        noise = 1.4826 * group_medians(np.abs(values - np.repeat(med, count)), count)
        cut = frac * peak_excess
        with np.errstate(invalid="ignore"):
            alive &= ~(cut < n_mad * noise)
            above = good & (excess >= cut[:, None, None, None]) & alive[:, None, None, None]
        # The region connected to the voxel (26 neighbours), the windows laid
        # one after another with an empty plane between two.
        laid = np.zeros((n, int(dims[0]) + 1, int(dims[1]), int(dims[2])), dtype=bool)
        laid[:, :int(dims[0])] = above
        labels, _ = ndimage.label(laid.reshape(-1, int(dims[1]), int(dims[2])), structure=full)
        labels = labels.reshape(laid.shape)[:, :int(dims[0])]
        core = labels == labels[loc][:, None, None, None]
        alive &= np.count_nonzero(core.reshape(n, size), axis=1) >= 3
        # The weights' sum and the moments only for the cores the node-at-a-time
        # function goes on to measure (each a sum over its own row: the same bits).
        a = np.flatnonzero(alive)
        weights = np.where(core[a], excess[a], 0.0)
        wsum = weights.reshape(a.size, size).sum(axis=1)
        a, weights, wsum = a[wsum > 0], weights[wsum > 0], wsum[wsum > 0]
        # centroid = Σw·x / Σw and Cᵢⱼ = Σw·dᵢ·dⱼ / Σw over the core, d = x − centroid,
        # every Σ over a whole window in its own (C) order; C then divided by κ
        m = a.size
        dh, dk, dl = (int(x) for x in dims)
        shapes = ((m, dh, 1, 1), (m, 1, dk, 1), (m, 1, 1, dl))
        coords = [grid.axes[ax][index[ax][a]].reshape(shapes[ax]) for ax in range(3)]
        centre = [(weights * c).reshape(m, size).sum(axis=1) / wsum for c in coords]
        d = [c - o[:, None, None, None] for c, o in zip(coords, centre)]
        c2 = np.empty((m, 3, 3))
        for i in range(3):
            wd = weights * d[i]
            for j in range(i, 3):
                c2[:, i, j] = c2[:, j, i] = (wd * d[j]).reshape(m, size).sum(axis=1) / wsum
        c2 = c2 / kappa
        return rows[a], np.stack(centre, axis=1).reshape(m, 3), c2, part[0][extreme]

    handed = np.zeros(total, dtype=bool)
    for keep, centroid, covariance, extreme in _in_order(fit, _parts(np.arange(total), hi - lo,
                                                                     halves=False)):
        handed[extreme] = True
        ok[keep], mean[keep], cov[keep] = True, centroid, covariance
    return ok, mean, cov, handed


# Twin of Footprints.window: keep the two in step.
def _windows(sizes: StackedSizes, shape: tuple[int, int, int], voxel: I64,
             radius: F64) -> tuple[I64, I64, Bool]:
    """``fp.window(voxel[i], radius[i])`` for every i, as ``lo`` and ``hi``
    (exclusive), and where it could be made here (a radius whose half-extent
    is not finite is left to the binding, which raises on it as before)."""
    with np.errstate(invalid="ignore"):
        half = np.sqrt(np.clip(np.diagonal(radius, axis1=1, axis2=2), 0.0, None))
        reach = half / sizes.steps[None, :]
        made = np.asarray(np.isfinite(reach).all(axis=1), dtype=bool)
        # ceil(reach) + 1 voxels either side, at most n + 1 (the whole axis from
        # any voxel), clipped before it becomes int64
        most = np.array(shape, dtype=np.float64)[None, :]
        w = np.minimum(np.ceil(np.where(made[:, None], reach, 0.0)), most).astype(np.int64) + 1
    lo = np.maximum(0, voxel - w)
    hi = np.minimum(np.array(shape, dtype=np.int64)[None, :], voxel + w + 1)
    return lo, hi, made


#: What ``BraggRemover._fit_integer_peak`` returns: the peak's centre and footprint.
Fit = tuple[tuple[float, float, float], Footprint | None]


# Twin of BraggRemover._fit_integer_peak: keep the two in step.
def _fits_of_kept(remover: bragg.BraggRemover, vol: HKLVolume, grid: _Grid,
                  sizes: StackedSizes, voxel: I64, centre: F64,
                  local_bg: F64) -> list[Fit | None]:
    """``remover._fit_integer_peak(vol, voxel[i], local_bg[i], fp)`` for every
    kept node, made at once: its centre and footprint, or None where the
    record is to make it itself. None for every node when the records make
    no fit."""
    total = len(voxel)
    if not (remover.integer_optimize_position or remover.integer_optimize_shape) or not total:
        return [None] * total
    # The fit's window: the ceiling at the voxel (the node ellipsoid × max_radius_scale)
    radius, has_ceiling = sizes.ceilings(centre)
    lo, hi, made = _windows(sizes, vol.shape, voxel, radius)
    rows = np.flatnonzero(has_ceiling & made)
    ok, mean, cov, extreme = core_moments(remover, vol, grid, voxel[rows], local_bg[rows],
                                          lo[rows], hi[rows])
    rows_back = set(rows[extreme].tolist())     # fitted by _fit_integer_peak itself
    shapes, has_shape = np.zeros((len(rows), 3, 3)), np.zeros(len(rows), dtype=bool)
    if remover.integer_optimize_shape and ok.any():
        fitted = np.flatnonzero(ok)
        shapes[fitted], has_shape[fitted] = sizes.fitted_shapes(mean[fitted], cov[fitted])
    out: list[Fit | None] = [None] * total
    for i in np.flatnonzero(~has_ceiling).tolist():
        # no frame at the voxel: the record keeps the voxel's own centre
        out[i] = ((float(centre[i, 0]), float(centre[i, 1]), float(centre[i, 2])), None)
    for j, i in enumerate(rows.tolist()):
        if i in rows_back:
            continue
        voxel_hkl = (float(centre[i, 0]), float(centre[i, 1]), float(centre[i, 2]))
        if not ok[j]:
            out[i] = (voxel_hkl, None)          # no measurable core: the voxel's centre
            continue
        fitted_centre = (float(mean[j, 0]), float(mean[j, 1]), float(mean[j, 2]))
        footprint = None
        if remover.integer_optimize_shape and has_shape[j]:
            footprint = Footprint("tilted", shapes[j].copy(), False)
        out[i] = (fitted_centre, footprint)
    return out


# Twin of BraggRemover._measure_core and measure_peak_covariance: keep the two in step.
def peak_covariances(remover: bragg.BraggRemover, vol: HKLVolume,
                     centres: Sequence[tuple[float, float, float]],
                     fp: Footprints, *, stats: dict[str, Any] | None = None) -> list[F64 | None]:
    """``remover.measure_peak_covariance(vol, centre, fp)`` for every centre,
    made at once.

    The background (median) and the brightest voxel come from the detection
    window about the nearest voxel; the fit from the window sized by the
    ceiling at the centre, or the detection window where that is undefined. A
    window whose median is a zero while it holds a −0.0 is measured by the
    function itself. On a volume :func:`covers_records` does not take, every
    centre is."""
    total = len(centres)
    if total == 0:
        return []
    if not covers_records(vol):
        return [remover.measure_peak_covariance(vol, c, fp) for c in centres]
    grid = _Grid(vol)
    sizes = StackedSizes(fp, vol.shape)
    at_hkl = np.array([[float(v) for v in c] for c in centres], dtype=np.float64)
    at = np.zeros((total, 3), dtype=np.int64)
    for start in range(0, total, 2048):                 # (2048 × an axis) at a time
        block = slice(start, start + 2048)
        for ax, axis in enumerate(grid.axes):
            # int(np.argmin(np.abs(axis − c))) for every centre c
            at[block, ax] = np.abs(axis[None, :] - at_hkl[block, ax][:, None]).argmin(axis=1)
    w = clipped_widths(remover._detect_half_widths(vol), vol.shape)
    lo = np.maximum(0, at - w[None, :])
    hi = np.minimum(np.array(vol.shape, dtype=np.int64)[None, :], at + w[None, :] + 1)
    measured = np.zeros(total, dtype=bool)
    back = np.zeros(total, dtype=bool)
    local_bg = np.zeros(total)
    voxel = np.zeros((total, 3), dtype=np.int64)

    def window(part: tuple[I64, I64]) -> tuple[Any, ...]:
        rows, dims = part
        n = rows.size
        flat, _ = _flat_windows(grid, lo[rows], dims)
        win = grid.data[flat].reshape(n, -1)
        good = grid.mask[flat].reshape(n, -1) & np.isfinite(win)
        extreme = extreme_rows(win, good)               # handed back, no arithmetic
        good &= ~extreme[:, None]
        count = np.count_nonzero(good, axis=1)
        values = win[good]
        med = group_medians(values, count)
        where = np.where(good, win, -np.inf).argmax(axis=1)
        return (rows, count >= 3, med,
                lo[rows] + np.stack(np.unravel_index(where, tuple(int(x) for x in dims)), axis=1),
                (zero_with_either_sign(values, count, med) & (count >= 3)) | extreme)

    parts = _parts(np.arange(total), hi - lo, halves=False)
    for rows, enough, med, brightest, zero in _in_order(window, parts):
        measured[rows], local_bg[rows], voxel[rows], back[rows] = enough, med, brightest, zero
    radius, has_ceiling = sizes.ceilings(at_hkl)
    lo2, hi2, made = _windows(sizes, vol.shape, voxel, radius)
    # Where the ceiling is undefined (the origin) the fit's window is the detection window.
    lo2[~has_ceiling], hi2[~has_ceiling] = lo[~has_ceiling], hi[~has_ceiling]
    back |= measured & has_ceiling & ~made
    rows = np.flatnonzero(measured & ~back)
    ok, _, cov, extreme = core_moments(remover, vol, grid, voxel[rows], local_bg[rows],
                                       lo2[rows], hi2[rows])
    back[rows[extreme]] = True
    out: list[F64 | None] = [None] * total
    for j, i in enumerate(rows.tolist()):
        if ok[j] and not back[i]:
            out[i] = cov[j].copy()
    for i in np.flatnonzero(back).tolist():
        out[i] = remover.measure_peak_covariance(vol, centres[i], fp)
    if stats is not None:
        stats.update(peaks=total, handed_back=int(np.count_nonzero(back)))
    return out


def covers_records(vol: HKLVolume) -> bool:
    """Whether :func:`peak_covariances` measures on this volume itself: float64
    or float32 data and a boolean mask, C-ordered, three dimensions, float64 axes."""
    return (vol.data.ndim == 3 and vol.data.shape == vol.mask.shape
            and vol.data.dtype in (np.float64, np.float32) and vol.mask.dtype == np.bool_
            and vol.data.flags.c_contiguous and vol.mask.flags.c_contiguous
            and _float64_axes(vol))
