# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Refining the UB matrix from where the Bragg peaks sit.

A UB slightly off puts each Bragg peak beside its node: a rotation error by
the angle times |Q| across Q (0.17 Å⁻¹ at 10 Å⁻¹ for 1°), a cell error by
the relative error times |Q| along it.  :func:`measure_centres` finds each
node's peak and its centre; :func:`fit_ub` finds the UB that puts the centres
back on their nodes; :func:`refine_ub` does both from the low-|Q| peaks
outward, since far out a peak can sit too far from its node to be found
before a first fit has moved the search.  The fits:

- ``"orientation"``: a rotation of the lattice, the cell kept (Kabsch's
  solution of Wahba's problem);
- ``"lattice"``: the cell, with the parameters the symmetry operations leave
  free (a and c for a hexagonal cell), the orientation kept;
- ``"both"``: the rotation and the cell together;
- ``"symmetric"``: the changes UB·D that commute with the operations
  (M·D = D·M for each): the scales of the hk plane and of l for 6/mmm, and
  without operations any change at all, the free nine-parameter UB.

Symmetrising hides what does not commute with the operations.  A rotation
turns each node's orbit partners by the rotation's conjugates, so the node
holds a ring centred on itself (its centroid inward by about half the squared
angle, 1.5e-4 of |Q| for 1°), and the orientation can only be refined from
unsymmetrised data; :func:`symmetry_break` tells the two apart.  What commutes
survives: a cell error that keeps the symmetry moves the equivalent nodes
alike, and the symmetrised peaks stay sharp, as far off their nodes as before.
A symmetrised volume takes the ``"symmetric"`` fit, in its own HKL, where the
symmetrising was done: the other fits work in Q, and through a UB whose cell
lacks the symmetry (a free refinement's, off by a few parts in a thousand)
they would read the averaging itself as a distortion.

:func:`regrid` resamples a volume onto a refined UB's HKL grid, which puts
the peaks on their nodes; symmetrising afterwards stacks the copies instead
of spreading them into rings.  :func:`check_ub` refines a volume the way the
app's UB check does, and :mod:`nebula3d.analysis.ub_regrid` regrids a dataset
onto its result as a new file.
"""

from __future__ import annotations

import contextlib
import dataclasses
import itertools
import math
import sys
import warnings
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from nebula3d.analysis._ub_nodes import Frame, measure_node
from nebula3d.analysis._ub_nodes import windowed_centre as _windowed_centre  # noqa: F401
from nebula3d.core import HKLVolume
from nebula3d.symmetry import GridSymmetry, _group_closure

if TYPE_CHECKING:
    from nebula3d.worker_pool import WorkerPool

FITS = ("orientation", "lattice", "both", "symmetric")

#: A volume differing from its images under the operations by less than this
#: (relative RMS, :func:`symmetry_break`) counts as symmetrised.
SYMMETRISED = 1e-4

#: The centring window's σ, in voxels (the cube root of a voxel's volume in Q).
#: A window narrower than the peak's sampling lets the voxel grid pull the
#: centre; one and a half voxels keeps the error of a peak 0.6 voxel wide (σ)
#: under 0.01 voxel.
WINDOW_VOXELS = 1.5

#: A turn of the UB under this (degrees) is within the fit's own noise: the UB
#: check's rule, which the app applies as ``UB_TURN`` (``UB_TURNED`` in
#: web/src/llm/verdicts/rules.ts reports a UB turned by this much or more,
#: under any fit but the symmetric one, on a volume not symmetrised).
#: Regridding onto a turn below it would only resample the data.
UB_TURN = 0.05

#: Distances from the nodes below this (Å⁻¹) are never rejected as outliers.
_RESIDUAL_FLOOR = 1e-4

#: The size gate of the worker processes (:func:`node_workers`): the voxels
#: the last pass's nodes read between them (nodes × the voxels of a node's
#: box, :func:`node_work`) from which a refinement measures its nodes on
#: worker processes.  About 1.7 s of the serial check at the demo crystal's
#: rate: it reads 9.6 million at 401 × 401 × 301 (0.66 s for the three
#: passes) and 1.4 million at 161³ (0.13 s), and stays serial at any size.
WORKERS_MIN_WORK = 25_000_000
#: The most worker processes a refinement starts, whatever the thread
#: setting: each holds memory of its own while it works (about 30 MiB), and
#: the server's UB check runs beside the Laue comparison's threads, inside
#: the memory ceiling of the server's preflight.  Beside that comparison,
#: which takes longer, more workers do not end the two any sooner.
NODE_WORKERS_MAX = 4
#: The same where the thread setting is above 8 (``NEBULA3D_THREADS``; the
#: default is at most 8): the Laue comparison beside the check then runs on
#: more threads and holds more memory of its own, and one worker fewer keeps
#: the two inside the preflight's memory ceiling.
NODE_WORKERS_MAX_ABOVE_8_THREADS = 3
#: The nodes a worker process measures in one task.
NODE_RUN = 32
#: The node's own code, which a worker process loads by its path.
_KERNEL = Path(__file__).with_name("_ub_nodes.py")

_TWO_PI = 2.0 * np.pi

Ops = tuple[NDArray[np.int64], ...]
Cell = tuple[float, float, float, float, float, float]


@dataclass(frozen=True)
class Centres:
    """The Bragg peaks :func:`measure_centres` found, one row per node."""

    nodes: NDArray[np.int64]  # (n, 3) the nodes
    hkl: NDArray[np.float64]  # (n, 3) the peaks' centres, in the volume's HKL
    excess: NDArray[np.float64]  # (n,) the peak's height over the local background
    significance: NDArray[np.float64]  # (n,) that height in robust local noise sigmas
    n_searched: int  # nodes searched: in the |Q| range, their shell inside the box


@dataclass(frozen=True)
class UBFit:
    """A refined UB, and how close it brings the peaks to their nodes."""

    ub: NDArray[np.float64]  # the refined UB (Q = UB·hkl, 2π included)
    ub_start: NDArray[np.float64]  # the UB the centres were measured with
    fit: str  # one of FITS
    transform: NDArray[np.float64]  # UB_start⁻¹·UB: node h sits at transform·h in the start HKL
    rotation: NDArray[np.float64]  # the orientation's change, a rotation in Q
    angle_deg: float  # its angle
    axis_uvw: NDArray[np.float64]  # its axis as a real-space direction, largest |component| 1
    cell_start: Cell  # a, b, c (Å), α, β, γ (°) of ub_start
    cell: Cell  # ... of the refined UB
    used: NDArray[np.bool_]  # the centres the fit kept
    residual: NDArray[np.float64]  # |Q_centre − UB·node| per centre, refined UB (Å⁻¹)
    rms_start: float  # RMS of that distance over the centres kept, with ub_start
    rms: float  # ... with the refined UB
    origin_shift: NDArray[np.float64] | None = None  # fitted beside the UB (refined r.l.u.)

    @property
    def n_used(self) -> int:
        return int(self.used.sum())

    @property
    def n_rejected(self) -> int:
        return int((~self.used).sum())


@dataclass(frozen=True)
class RefinePass:
    """One pass of :func:`refine_ub`: the peaks out to ``q_max`` and the fit."""

    q_max: float
    n_found: int
    n_used: int
    rms_start: float
    rms: float
    angle_deg: float


@dataclass(frozen=True)
class RadialOffset:
    """The peaks' median offset along Q from their nodes, relative to |Q|, in
    one |Q| band and one direction class (see :func:`radial_offsets`)."""

    q_lo: float
    q_hi: float
    direction: str  # "in-plane", "oblique" or "near the third axis"
    n: int
    before: float  # with the start UB
    after: float  # with the refined UB


@dataclass(frozen=True)
class Refinement:
    """:func:`refine_ub`'s result: the last pass's fit and centres, every pass,
    and how far the volume is from symmetric under the operations given."""

    fit: UBFit
    centres: Centres
    passes: tuple[RefinePass, ...]
    symmetry_break: float | None  # None without operations


@dataclass(frozen=True)
class UBCheck:
    """:func:`check_ub`'s result: the fit it chose, the volume's
    :func:`symmetry_break` before the edge trim, the voxels the trim took, and
    the refinement."""

    fit: str
    symmetry_break: float | None  # None without operations, or where they miss the grid
    trimmed: int
    refinement: Refinement


def cell_parameters(ub: NDArray[np.floating]) -> Cell:
    """a, b, c (Å) and α, β, γ (°) of the cell *ub* describes (2π included)."""
    ub = np.asarray(ub, dtype=np.float64)
    # Direct metric G = (2π)²·(UBᵀ·UB)⁻¹ (Å²), G_ij = a_i·a_j:  a = √G₁₁, b = √G₂₂, c = √G₃₃,
    # cos α = G₂₃ / (b·c), cos β = G₁₃ / (a·c), cos γ = G₁₂ / (a·b).
    g = _TWO_PI ** 2 * np.linalg.inv(ub.T @ ub)
    a, b, c = (float(x) for x in np.sqrt(np.diag(g)))

    def angle(cos_num: float, x: float, y: float) -> float:
        return float(np.degrees(np.arccos(np.clip(cos_num / (x * y), -1.0, 1.0))))

    return (a, b, c, angle(float(g[1, 2]), b, c), angle(float(g[0, 2]), a, c),
            angle(float(g[0, 1]), a, b))


def symmetry_break(vol: HKLVolume, ops: Ops, *, n_sample: int = 200_000,
                   seed: int = 0) -> float:
    """How far *vol* is from symmetric under *ops*: the RMS difference between
    measured voxels and their measured images, relative to the voxels' RMS.

    Taken over *n_sample* random voxels, so a full volume costs little.  A
    symmetrised volume gives rounding error (below :data:`SYMMETRISED`); a
    measured one, its noise and whatever breaks the symmetry.  NaN when no
    voxel and image are both measured.  Raises ``ValueError`` when *ops* do
    not map the grid onto itself (see :meth:`GridSymmetry.for_volume`).
    """
    sym = GridSymmetry.for_volume(vol, ops)
    shape = np.asarray(vol.shape)
    valid = np.asarray(vol.mask, dtype=bool) & np.isfinite(vol.data)
    rng = np.random.default_rng(seed)
    idx = np.stack(np.unravel_index(rng.integers(0, vol.data.size, n_sample), vol.shape),
                   axis=1)
    idx = idx[valid[idx[:, 0], idx[:, 1], idx[:, 2]]]
    own = np.asarray(vol.data[idx[:, 0], idx[:, 1], idx[:, 2]], dtype=np.float64)
    diff2 = total2 = 0.0
    for r, t in sym.index_ops[1:]:
        # Image voxel index = R·i + t.  Result: √( Σ(I − I′)² / ΣI² ) over the voxel–image pairs
        # both measured, I′ the value at the image.
        img = idx @ r.T + t
        both = np.all((img >= 0) & (img < shape), axis=1)
        both[both] = valid[img[both, 0], img[both, 1], img[both, 2]]
        other = np.asarray(vol.data[img[both, 0], img[both, 1], img[both, 2]],
                           dtype=np.float64)
        diff2 += float(np.sum((own[both] - other) ** 2))
        total2 += float(np.sum(own[both] ** 2))
    return float(np.sqrt(diff2 / total2)) if total2 > 0 else float("nan")


def _pass(
    vol: HKLVolume, ub: NDArray[np.floating] | None, cell: tuple[int, int, int], q_min: float,
    q_max: float | None, reach: float, min_significance: float,
) -> tuple[Frame, NDArray[np.int64], NDArray[np.float64]]:
    """What the nodes of one pass of :func:`measure_centres` share (their
    frame), the nodes to search, and where *ub* predicts each in the volume's
    HKL."""
    if reach <= 0:
        raise ValueError("reach must be positive")
    ub_vol = np.asarray(vol.ub_matrix, dtype=np.float64)
    ub_pred = ub_vol if ub is None else np.asarray(ub, dtype=np.float64)
    inv_vol = np.linalg.inv(ub_vol)
    to_vol = inv_vol @ ub_pred  # node → where it is predicted, in the volume's HKL
    axes = [np.asarray(a, dtype=np.float64) for a in (vol.h_axis, vol.k_axis, vol.l_axis)]
    start = np.array([a[0] for a in axes])
    step = np.array([(a[-1] - a[0]) / (a.size - 1) if a.size > 1 else 1.0 for a in axes])
    stop = np.array([a[-1] for a in axes])
    # σ_window (Å⁻¹) = WINDOW_VOXELS·|det(UB·diag(Δh, Δk, Δl))|^⅓: the cube root of a voxel's
    # volume in Q.  half_i = outer·‖row i of UB⁻¹‖ is the largest |Δhkl_i| (r.l.u.) on a
    # Q-sphere of radius outer (Å⁻¹), since Δhkl = UB⁻¹·ΔQ.
    width = WINDOW_VOXELS * abs(float(np.linalg.det(ub_vol * step[None, :]))) ** (1 / 3)
    outer = max(2.0 * reach, reach + 3.0 * width)  # the box's reach from the prediction
    half = outer * np.linalg.norm(inv_vol, axis=1)  # ... along each HKL axis

    # Candidate nodes: every multiple of the cell whose prediction can fall in the box.
    corners = np.array(np.meshgrid(*zip(start, stop), indexing="ij")).reshape(3, -1).T
    # Node coordinates of the box corners: node = to_vol⁻¹·hkl (to_vol = UB_vol⁻¹·UB_pred).
    g_corners = corners @ np.linalg.inv(to_vol).T
    ranges = [np.arange(int(np.ceil(g_corners[:, i].min() / cell[i])) * cell[i],
                        int(np.floor(g_corners[:, i].max() / cell[i])) * cell[i] + 1, cell[i])
              for i in range(3)]
    nodes = np.array(np.meshgrid(*ranges, indexing="ij")).reshape(3, -1).T
    # Predicted position in the volume's HKL = to_vol·node;  |Q_node| = ‖UB_pred·node‖ (Å⁻¹).
    predicted = nodes @ to_vol.T
    q_node = np.linalg.norm(nodes @ ub_pred.T, axis=1)
    keep = (np.all((predicted - half >= start) & (predicted + half <= stop), axis=1)
            & (q_node > 0) & (q_node >= q_min)
            & (q_node <= (np.inf if q_max is None else q_max)))
    nodes, predicted = nodes[keep], predicted[keep]

    frame: Frame = {"axes": axes, "start": start, "step": step, "half": half, "ub_vol": ub_vol,
                    "inv_vol": inv_vol, "reach": reach, "width": width,
                    "min_significance": min_significance}
    return frame, nodes, predicted


def node_work(vol: HKLVolume, *, cell: tuple[int, int, int] = (1, 1, 1), q_min: float = 0.0,
              q_max: float | None = None, reach: float = 0.25) -> tuple[int, int]:
    """The nodes a pass of :func:`measure_centres` searches out to *q_max*,
    and the voxels it reads for them: the nodes times the voxels of a node's
    box.  The second is the measure of the size gate
    (:data:`WORKERS_MIN_WORK`); both from the volume's own UB."""
    frame, nodes, _predicted = _pass(vol, None, cell, q_min, q_max, reach, 0.0)
    box = np.floor(2.0 * frame["half"] / frame["step"]) + 1.0
    return len(nodes), int(len(nodes) * float(np.prod(box)))


class NodeWorkers:
    """The worker processes of one refinement (:func:`node_workers`), or none."""

    def __init__(self, pool: WorkerPool | None = None) -> None:
        self._pool = pool

    @property
    def count(self) -> int:
        """The worker processes measuring now (0: the serial loop)."""
        return 0 if self._pool is None else self._pool.workers

    def measure(self, frame: Frame, predicted: NDArray[np.float64]) -> list[Any] | None:
        """:func:`~nebula3d.analysis._ub_nodes.measure_node` for each node
        predicted at *predicted*, in their order, by the workers; None when
        there are none, or when they failed: they are ended, this and every
        later pass is the serial loop's (the same code, the same answer), and
        a ``RuntimeWarning`` says so."""
        if self._pool is None:
            return None
        from nebula3d.worker_pool import PoolFailed  # here: the serial loop imports no pool

        runs = [(frame, predicted[k:k + NODE_RUN]) for k in range(0, len(predicted), NODE_RUN)]
        try:
            return [got for run in self._pool.map(runs) for got in run]
        except PoolFailed as exc:
            self._pool = None
            warnings.warn("UB refinement: the worker processes ended "
                          f"({str(exc).strip().splitlines()[-1]}); the nodes are measured "
                          "serially instead, with the same result", RuntimeWarning, stacklevel=2)
            return None


@contextlib.contextmanager
def node_workers(vol: HKLVolume, *, cell: tuple[int, int, int] = (1, 1, 1), q_min: float = 0.0,
                 q_max: float | None = None, reach: float = 0.25) -> Iterator[NodeWorkers]:
    """Worker processes that measure nodes of *vol* for the block
    (:class:`nebula3d.worker_pool.WorkerPool`), or none: the serial loop.
    The arguments are the refinement's, *q_max* its widest pass's.

    Processes only where all of these hold; else none, and nothing starts:

    - the run policy allows them (:func:`nebula3d.worker_pool.worker_count`):
      not in the browser, not in lean memory, not on one thread
      (``NEBULA3D_THREADS=1`` is the serial run), not inside another unit;
    - *vol*'s data and mask are in shared memory already
      (:func:`nebula3d.shared_block.shared_copy`), so the workers map them
      and no copy is made for them.  The server's checks hold their trimmed
      copy so (:func:`nebula3d.server.volumes.trimmed_volume`); a volume
      loaded any other way is measured serially;
    - the widest pass reads at least :data:`WORKERS_MIN_WORK` voxels
      (:func:`node_work`): a small volume stays serial.

    As many as the policy's threads, at most :data:`NODE_WORKERS_MAX`
    (:data:`NODE_WORKERS_MAX_ABOVE_8_THREADS` where the thread setting is
    above 8, :func:`node_workers_max`) and one for each run of
    :data:`NODE_RUN` nodes.  They are ended when the
    block is left, however it is left.
    """
    pool = None
    if _may_use_workers(vol):
        from nebula3d.worker_pool import PoolUnavailable, WorkerPool, worker_count

        nodes, work = node_work(vol, cell=cell, q_min=q_min, q_max=q_max, reach=reach)
        count = (worker_count(-(-nodes // NODE_RUN), cap=node_workers_max())
                 if work >= WORKERS_MIN_WORK else 0)
        if count:
            try:
                pool = WorkerPool(count, _KERNEL, "measure_run",
                                  {"data": vol.data, "mask": vol.mask})
            except PoolUnavailable as exc:
                warnings.warn("UB refinement: no worker processes "
                              f"({str(exc).strip().splitlines()[-1]}); the nodes are measured "
                              "serially", RuntimeWarning, stacklevel=2)
    try:
        yield NodeWorkers(pool)
    finally:
        if pool is not None:
            pool.close()


def node_workers_max() -> int:
    """The most worker processes a refinement starts under the policy in
    force: :data:`NODE_WORKERS_MAX`, or
    :data:`NODE_WORKERS_MAX_ABOVE_8_THREADS` where its thread setting is
    above 8."""
    from nebula3d.run_policy import current_policy

    if current_policy().thread_budget > 8:
        return NODE_WORKERS_MAX_ABOVE_8_THREADS
    return NODE_WORKERS_MAX


def _policy_allows_workers() -> bool:
    from nebula3d.run_policy import current_policy

    policy = current_policy()
    return policy.processes and policy.threads_for(2) >= 2


def _may_use_workers(vol: HKLVolume) -> bool:
    """Whether the policy allows worker processes at all and *vol*'s data and
    mask are in shared memory (the two cheap conditions of
    :func:`node_workers`)."""
    if not _policy_allows_workers():
        return False
    # An array is in shared memory only if shared_block made it: where nothing has imported
    # that module, none is, and the serial path does not import it to find out.
    shared_block = sys.modules.get("nebula3d.shared_block")
    if shared_block is None:
        return False
    return (shared_block.handle(vol.data) is not None
            and shared_block.handle(vol.mask) is not None)


def _node_work_at_most(vol: HKLVolume) -> int:
    """An upper bound of ``node_work(vol)[1]``, from the axes' ends alone:
    no node is listed, so the cost does not grow with the volume's extent.

    With the volume's own UB a node is predicted at its own HKL, and
    :func:`_pass` keeps it where its box lies inside the axes: along each
    axis, the integers from ``start + half`` to ``stop - half``.  Their
    counts multiply, less the origin, which the pass drops.  The ends are
    taken a little wide (the rounding of the predictions), and the origin is
    dropped only where it is inside by as much: so the bound is the measure
    itself unless an end falls on an integer, where it may count a layer of
    nodes more.
    The box's size is :func:`_pass`'s, by the same arithmetic.  0 where the
    axes do not ascend or a number is not finite: the pass keeps no node
    there.
    """
    reach = 0.25  # node_work's, and the refinement's default
    ub_vol = np.asarray(vol.ub_matrix, dtype=np.float64)
    inv_vol = np.linalg.inv(ub_vol)
    axes = [np.asarray(a, dtype=np.float64) for a in (vol.h_axis, vol.k_axis, vol.l_axis)]
    start = np.array([a[0] for a in axes])
    step = np.array([(a[-1] - a[0]) / (a.size - 1) if a.size > 1 else 1.0 for a in axes])
    stop = np.array([a[-1] for a in axes])
    width = WINDOW_VOXELS * abs(float(np.linalg.det(ub_vol * step[None, :]))) ** (1 / 3)
    outer = max(2.0 * reach, reach + 3.0 * width)
    half = outer * np.linalg.norm(inv_vol, axis=1)
    if not (np.isfinite([start, stop, step, half]).all() and (step > 0).all()):
        return 0
    slack = 1e-6 * (1.0 + float(np.abs([start, stop]).max()))
    nodes = 1
    for lo, hi in zip(start + half, stop - half):
        nodes *= max(0, math.floor(hi + slack) - math.ceil(lo - slack) + 1)
    if ((start + half <= -slack) & (stop - half >= slack)).all():
        nodes -= 1  # the origin
    box = np.floor(2.0 * half / step) + 1.0
    return int(nodes * float(np.prod(box)))


def wants_shared(vol: HKLVolume) -> bool:
    """Whether a copy of *vol* made for a UB check belongs in shared memory
    (:func:`nebula3d.shared_block.shared_copy`): where the policy allows
    worker processes and a check of the volume could pass the size gate, by
    its widest search (every node, out to the box's corner).  A small volume,
    the browser, lean memory and one thread say no, and the copy is an
    ordinary one.

    The answer is from the axes' ends (:func:`_node_work_at_most`), without
    listing the nodes: the gate's own measure (:func:`node_work`) except
    where an axis's end falls on a node's box to within rounding, where it
    may say yes for a volume just under the gate (a shared copy and no
    pool: the same values).  Never raises: a volume whose nodes cannot be
    counted (no usable UB, an empty axis) says no, since the copy is also
    made for other checks.
    """
    try:
        return _policy_allows_workers() and _node_work_at_most(vol) >= WORKERS_MIN_WORK
    except Exception:  # noqa: BLE001 - whatever the volume, the copy is made: an ordinary one
        return False


def measure_centres(
    vol: HKLVolume,
    *,
    ub: NDArray[np.floating] | None = None,
    cell: tuple[int, int, int] = (1, 1, 1),
    q_min: float = 0.0,
    q_max: float | None = None,
    reach: float = 0.25,
    min_significance: float = 10.0,
    workers: NodeWorkers | None = None,
) -> Centres:
    """Each Bragg node's peak and its centre.

    The nodes are the integer HKL that are multiples of *cell* (``(2, 2, 2)``
    for a volume indexed on a doubled cell whose odd nodes hold no Bragg
    peaks), with |Q| between *q_min* and *q_max*.  Each node's peak is the
    brightest measured voxel within *reach* (Å⁻¹) of where *ub* puts the node
    (the volume's own UB by default); the shell out to twice *reach* gives
    the local background and noise (median and 1.4826·MAD).  The peak counts
    when it stands *min_significance* noise sigmas above the background, and
    the box must hold the shell and the centring window.

    The centre is a windowed centroid (SExtractor's windowed positions): the
    background-subtracted centroid under a Gaussian window, isotropic in Q and
    :data:`WINDOW_VOXELS` voxels wide, moved onto the centroid until it stops
    moving.  A centroid of the voxels above a threshold exaggerates a peak's
    offset from the voxel it peaks in (by a third, on a peak a voxel or two
    wide), and the offsets grow steadily across the lattice when the cell is
    off, so the fit would inherit the error; the window's does not.

    Each node is measured from the volume alone.  With *workers*
    (:func:`node_workers`) the nodes are measured on its worker processes,
    by the same code, and gathered in the nodes' order: the same result.
    """
    frame, nodes, predicted = _pass(vol, ub, cell, q_min, q_max, reach, min_significance)
    # Each node from the volume alone (_ub_nodes.measure_node), on the worker processes when
    # the refinement has them (the same code, gathered in the nodes' order), else here.
    gathered = workers.measure(frame, predicted) if workers is not None else None
    measured: Iterable[Any] = gathered if gathered is not None else (
        measure_node(vol.data, vol.mask, frame, centre) for centre in predicted)
    found_nodes, found_hkl, found_excess, found_z = [], [], [], []
    for node, got in zip(nodes, measured):
        if got is None:
            continue
        found_nodes.append(node)
        found_hkl.append(got[0])
        found_excess.append(got[1])
        found_z.append(got[2])
    return Centres(
        nodes=np.array(found_nodes, dtype=np.int64).reshape(-1, 3),
        hkl=np.array(found_hkl, dtype=np.float64).reshape(-1, 3),
        excess=np.array(found_excess, dtype=np.float64),
        significance=np.array(found_z, dtype=np.float64),
        n_searched=len(nodes),
    )


def fit_ub(
    centres_hkl: NDArray[np.floating],
    nodes: NDArray[np.integer],
    ub: NDArray[np.floating],
    *,
    fit: str = "orientation",
    ops: Ops | None = None,
    weights: NDArray[np.floating] | None = None,
    reject: float = 3.0,
    keep_within: float = _RESIDUAL_FLOOR,
    origin: bool = False,
) -> UBFit:
    """The UB that best puts the peak centres on their nodes.

    *centres_hkl* are measured in the HKL of *ub*, so each lies at
    Q = UB·centre; the fit minimises Σ w·|Q − UB′·node|² over the UB′ that
    *fit* allows (see the module docstring).  The cell keeps the metric *ops*
    leave invariant, triclinic without them; the ``"symmetric"`` fit is a
    linear least-squares fit of D.  A centre farther from its node
    than *reject* times the median distance, and than *keep_within* (Å⁻¹), is
    left out and the fit repeated, up to five times: a peak taken for the
    wrong node, or ring residue.  (*keep_within* keeps a model that misses
    some directions by a little from dropping them as outliers.)  With *origin*
    the fit also moves every peak by one vector, a shifted HKL origin; the
    result's residuals stay the distances from the nodes, shift and all.
    """
    if fit not in FITS:
        raise ValueError(f"fit must be one of {FITS}, not {fit!r}")
    ub0 = np.asarray(ub, dtype=np.float64)
    h = np.asarray(nodes, dtype=np.float64).reshape(-1, 3)
    # Q_i = UB₀·centre_i (Å⁻¹), the measured peak positions.
    q = np.asarray(centres_hkl, dtype=np.float64).reshape(-1, 3) @ ub0.T
    w = np.ones(len(h)) if weights is None else np.asarray(weights, dtype=np.float64)
    group = _group(ops)
    basis = _commutant(group) if fit == "symmetric" else _metric_basis(group)
    n_params = (len(basis) if fit == "symmetric"
                else (0 if fit == "lattice" else 3) + (0 if fit == "orientation" else len(basis)))
    need = max(3, n_params)
    if len(h) < need:
        raise ValueError(f"{len(h)} peak centres: the {fit} fit needs at least {need}")

    def solve(sel: NDArray[np.bool_]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        # The vector t that minimises Σ w·|Q − UB′·h − t|² for a given UB′ is the mean of
        # Q − UB′·h, so with it UB′ is the fit of the centres and nodes less their means.
        dq, dh = (x - np.average(x[sel], axis=0, weights=w[sel]) if origin else x for x in (q, h))
        new = _solve(fit, dq[sel], dh[sel], w[sel], ub0, group, basis)
        # Residual per centre: |Q_i − UB′·h_i − t| (Å⁻¹), h_i the node.
        return new, np.linalg.norm(dq - dh @ new.T, axis=1)

    used = np.ones(len(h), dtype=bool)
    for _round in range(5):
        ub_fit, residual = solve(used)
        # Kept: residual ≤ max(reject·median(residual of the kept), keep_within).
        kept = residual <= max(reject * float(np.median(residual[used])), keep_within)
        if int(kept.sum()) < need or np.array_equal(kept, used):
            break
        used = kept
    else:
        ub_fit, residual = solve(used)

    # Change of orientation R = U′·U₀ᵀ (U from UB = U·B).  Its axis n (unit vector in Q) as
    # a real-space direction [uvw]: n = u·a + v·b + w·c with a_i·a*_j = 2π·δ_ij, so
    # (u, v, w) = UB₀ᵀ·n / 2π, then scaled to largest |component| 1, its sign kept: the angle is
    # positive, so the axis carries the sense of the turn.
    rotation = _orientation(ub_fit) @ _orientation(ub0).T
    angle, axis = _angle_axis(rotation)
    uvw = ub0.T @ axis / _TWO_PI
    if np.abs(uvw).max() > 0:
        uvw = uvw / np.abs(uvw).max()
    residual = np.linalg.norm(q - h @ ub_fit.T, axis=1)
    start_residual = np.linalg.norm(q - h @ ub0.T, axis=1)
    return UBFit(
        ub=ub_fit, ub_start=ub0, fit=fit, transform=np.linalg.inv(ub0) @ ub_fit,
        rotation=rotation, angle_deg=angle,
        axis_uvw=uvw, cell_start=cell_parameters(ub0), cell=cell_parameters(ub_fit),
        used=used, residual=residual,
        rms_start=float(np.sqrt(np.mean(start_residual[used] ** 2))),
        rms=float(np.sqrt(np.mean(residual[used] ** 2))),
        origin_shift=(np.linalg.solve(ub_fit, np.average((q - h @ ub_fit.T)[used], axis=0,
                                                         weights=w[used])) if origin else None),
    )


#: A shift of the HKL origin is fitted beside the UB from this many peaks, ...
ORIGIN_MIN_PEAKS = 10
#: ... when it explains at least this share of what the freest UB leaves.  Measured on
#: constructed crystals: |Q| errors, a second grain and errors along one axis reach
#: 0.6 on coverage to one side, shifts well above the peaks' scatter 0.8 to 1.  From
#: ten peaks on, scatter alone does so once in 80 000 (an F test, 3 and 18 degrees).
ORIGIN_EXPLAINS = 0.75


def _shows_origin(h: NDArray[np.float64], q: NDArray[np.float64]) -> bool:
    """Whether the peaks *q* of the nodes *h* clearly show one common shift.

    Weighed against a UB with all nine numbers free, so that a cell the declared
    operations do not allow is no shift, and against that UB with an error that
    grows with |Q|, which to one side of the origin looks like one.  Nodes in one
    or two planes cannot tell a shift across them from another cell.
    """
    planes = (len(np.unique(h @ d)) for d in np.ndindex(3, 3, 3) if d > (1, 1, 1)
              for d in [np.array(d) - 1])
    if len(h) < ORIGIN_MIN_PEAKS or min(planes) < 3:
        return False

    def beyond_ub(y: NDArray[np.float64]) -> NDArray[np.float64]:  # what no linear map of h gives
        return np.asarray(y - h @ np.linalg.lstsq(h, y, rcond=None)[0])

    rest, one, grows = (beyond_ub(y) for y in (
        q, np.ones((len(h), 1)), (q ** 2).sum(axis=1, keepdims=True) * q))
    left = float((rest ** 2).sum())
    if left < 1e-12 * len(h):  # Å⁻²: rounding, no offset
        return False
    shift = float(((one * rest).sum(axis=0) ** 2).sum() / (one ** 2).sum())
    radial = float((grows * rest).sum() ** 2 / (grows ** 2).sum())
    return bool(shift >= ORIGIN_EXPLAINS * left and shift > radial)


#: |Q| bands (Å⁻¹) for :func:`radial_offsets`.
OFFSET_BANDS = ((0.0, 4.0), (4.0, 8.0), (8.0, 12.0), (12.0, 16.0), (16.0, float("inf")))

#: Direction classes for :func:`radial_offsets`: cos² of a node's angle from
#: the third reciprocal axis (c* for a hexagonal or tetragonal cell).
OFFSET_DIRECTIONS = (("in-plane", 0.0, 0.05), ("oblique", 0.05, 0.7),
                     ("near the third axis", 0.7, 1.0 + 1e-9))


def auto_fit(vol: HKLVolume, ops: Ops | None) -> tuple[str, float | None]:
    """The fit a UB check takes, and the volume's :func:`symmetry_break`:
    ``"symmetric"`` on a volume symmetrised under *ops*, else ``"both"`` (the
    cell constrained by *ops*, triclinic without them).

    Operations that do not map *vol*'s grid onto itself (borrowed from an
    export binned otherwise, say) cannot show whether it is symmetrised: the
    fit is ``"both"``, the operations constraining the cell only, and the break
    is ``None``."""
    broken = _grid_break(vol, ops)
    return ("symmetric" if broken is not None and broken < SYMMETRISED else "both"), broken


def _grid_break(vol: HKLVolume, ops: Ops | None) -> float | None:
    """:func:`symmetry_break`, or ``None`` without *ops* or where they do not map
    *vol*'s grid onto itself: then there is nothing to judge on that grid, and
    the operations constrain the cell alone."""
    if ops is None:
        return None
    try:
        return symmetry_break(vol, ops)
    except ValueError:
        return None


def radial_offsets(fit: UBFit, centres: Centres, *, min_peaks: int = 3) -> list[RadialOffset]:
    """The peaks' offset along Q from their nodes relative to |Q| (median), per
    |Q| band (:data:`OFFSET_BANDS`) and direction (:data:`OFFSET_DIRECTIONS`),
    with the start UB and the refined one, over the centres the fit kept.

    A UB maps HKL to Q linearly, so a UB error gives a relative offset that
    depends on direction but is the same at every |Q| along it: one that
    changes with |Q| is not a UB error, and refining the UB only averages it.
    Classes with fewer than *min_peaks* peaks are left out.
    """
    # Q_obs = UB_start·centre;  ĉ* = third column of the refined UB, normalised.
    q_obs = centres.hkl @ fit.ub_start.T
    axis = fit.ub[:, 2] / np.linalg.norm(fit.ub[:, 2])
    rel, cos2, qn = {}, None, None
    for key, ub in (("before", fit.ub_start), ("after", fit.ub)):
        q_node = centres.nodes @ ub.T
        norm = np.linalg.norm(q_node, axis=1)
        # Relative radial offset: (Q_obs − Q_node)·Q_node / |Q_node|², with Q_node = UB·node.
        rel[key] = np.sum((q_obs - q_node) * q_node, axis=1) / norm ** 2
        if key == "after":
            # cos² of the angle between Q_node and ĉ*: (Q_node·ĉ* / |Q_node|)².
            qn, cos2 = norm, (q_node @ axis / norm) ** 2
    assert qn is not None and cos2 is not None
    out = []
    for lo, hi in OFFSET_BANDS:
        for name, a, b in OFFSET_DIRECTIONS:
            sel = fit.used & (qn >= lo) & (qn < hi) & (cos2 >= a) & (cos2 < b)
            if int(sel.sum()) >= min_peaks:
                out.append(RadialOffset(q_lo=lo, q_hi=hi, direction=name, n=int(sel.sum()),
                                        before=float(np.median(rel["before"][sel])),
                                        after=float(np.median(rel["after"][sel]))))
    return out


@dataclass(frozen=True)
class MeanOffset:
    """The peak centres' mean offset from their nodes, in r.l.u. (see
    :func:`mean_offset`)."""

    before: tuple[float, float, float]  # in the HKL of the start UB
    after: tuple[float, float, float]  # in the HKL of the refined UB
    standard_error: tuple[float, float, float]  # of ``before``, from the centres' scatter
    n: int


def mean_offset(fit: UBFit, centres: Centres) -> MeanOffset:
    """The mean of (centre − node) in r.l.u. over the centres the fit kept,
    with the start UB and with the refined one.

    A UB error maps node h to T·h, a linear offset (T − I)·h that averages to
    zero over a centrosymmetric set of nodes (h and −h both measured), and the
    refined UB removes it whatever the set. A shifted HKL origin adds the same
    vector to every centre: over such a set it is the mean, before the fit and
    after it. On coverage to one side a UB takes up part of it, unless the
    shift was fitted beside the UB (``UBFit.origin_shift``): the mean after
    the fit is then the whole shift.
    """
    used = fit.used
    before = centres.hkl[used] - centres.nodes[used]
    # The same centres in the refined UB's HKL: Q = UB_start·c = UB·c'.
    to_refined = np.linalg.inv(fit.ub) @ fit.ub_start
    after = centres.hkl[used] @ to_refined.T - centres.nodes[used]
    n = int(used.sum())
    # Standard error of the mean: s / √n per component (s the sample standard deviation).
    se = (before.std(axis=0, ddof=1) / np.sqrt(n)) if n > 1 else np.full(3, np.nan)

    def vec(v: NDArray[np.float64]) -> tuple[float, float, float]:
        return (float(v[0]), float(v[1]), float(v[2]))

    return MeanOffset(before=vec(before.mean(axis=0)), after=vec(after.mean(axis=0)),
                      standard_error=vec(se), n=n)


def refine_ub(
    vol: HKLVolume,
    *,
    fit: str = "orientation",
    ops: Ops | None = None,
    cell: tuple[int, int, int] = (1, 1, 1),
    q_min: float = 0.0,
    q_max: float | None = None,
    reach: float = 0.25,
    min_significance: float = 10.0,
    passes: int = 3,
    reject: float = 3.0,
) -> Refinement:
    """Measure the Bragg peaks' centres and fit the UB, from low |Q| outward.

    Pass *i* of *passes* measures the nodes out to (i + 1)/*passes* of the
    |Q| limit (*q_max*, or the box's farthest corner) where the previous
    pass's UB predicts them, and fits again; the first pass searches around
    the volume's own UB.  Every fit is reported against the volume's UB, and
    keeps every centre within half a voxel of its node (``keep_within``).

    *ops* constrain the fit (see :func:`fit_ub`) and are checked against the
    data: a volume symmetrised under them takes only the ``"symmetric"`` fit
    (see the module docstring), and any other raises ``ValueError``. Operations
    that do not map the grid onto itself are not checked; they constrain the
    cell only.  The
    other arguments are :func:`measure_centres`'s and :func:`fit_ub`'s.  The
    last fit also moves every peak by one vector where they clearly show a
    shifted origin (:func:`_shows_origin`), and is then one more entry of the
    passes.
    """
    from nebula3d.analysis.coverage import box_extent_q

    if fit not in FITS:
        raise ValueError(f"fit must be one of {FITS}, not {fit!r}")
    if passes < 1:
        raise ValueError("passes must be at least 1")
    broken = _grid_break(vol, ops)
    if fit != "symmetric" and broken is not None and broken < SYMMETRISED:
        raise ValueError(
            f"this volume is symmetrised under the {len(_group(ops))} operations given "
            f"(it differs from its images by {broken:.1e}): it shows only the UB changes "
            "that commute with them, and a misorientation as rings around the nodes rather "
            "than shifts.  Fit 'symmetric' on it, and the orientation on the unsymmetrised "
            "volume.")
    top = box_extent_q(vol)[1] if q_max is None else float(q_max)
    ub = np.asarray(vol.ub_matrix, dtype=np.float64)
    step = np.array([(float(a[-1]) - float(a[0])) / (a.size - 1) if a.size > 1 else 1.0
                     for a in (vol.h_axis, vol.k_axis, vol.l_axis)])
    # Half a voxel in Q (Å⁻¹): ½·|det(UB·diag(Δh, Δk, Δl))|^⅓.
    half_voxel = 0.5 * abs(float(np.linalg.det(ub * step[None, :]))) ** (1 / 3)
    history: list[RefinePass] = []
    result: UBFit | None = None
    centres: Centres | None = None
    # One set of worker processes for the passes, where the volume is large enough and
    # shared (node_workers); else, and whenever they fail, the serial loop.
    with node_workers(vol, cell=cell, q_min=q_min, q_max=top, reach=reach) as workers:
        for i in range(passes):
            limit = top * (i + 1) / passes
            centres = measure_centres(vol, ub=ub, cell=cell, q_min=q_min, q_max=limit,
                                      reach=reach, min_significance=min_significance,
                                      workers=workers)
            result = fit_ub(centres.hkl, centres.nodes, vol.ub_matrix, fit=fit, ops=ops,
                            reject=reject, keep_within=half_voxel)
            ub = result.ub
            history.append(RefinePass(q_max=limit, n_found=len(centres.nodes),
                                      n_used=result.n_used, rms_start=result.rms_start,
                                      rms=result.rms, angle_deg=result.angle_deg))
    assert result is not None and centres is not None
    # Last, a shifted origin: on coverage to one side the UB alone takes it for a turn or
    # another cell.  Not in the passes: few peaks do not tell the two apart.
    if fit != "symmetric":
        shifted = fit_ub(centres.hkl, centres.nodes, vol.ub_matrix, fit=fit, ops=ops,
                         reject=reject, keep_within=half_voxel, origin=True)
        if _shows_origin(centres.nodes[shifted.used].astype(np.float64),
                         centres.hkl[shifted.used] @ shifted.ub_start.T):
            result = shifted
            history.append(dataclasses.replace(
                history[-1], n_used=result.n_used, rms_start=result.rms_start, rms=result.rms,
                angle_deg=result.angle_deg))
    return Refinement(fit=result, centres=centres, passes=tuple(history),
                      symmetry_break=broken)


def check_ub(vol: HKLVolume, ops: Ops | None, *, cell: tuple[int, int, int] = (1, 1, 1),
             q_max: float | None = None, edge_trim: int = 1,
             trimmed: Callable[[GridSymmetry | None], tuple[HKLVolume, int]] | None = None,
             ) -> UBCheck:
    """Refine *vol*'s UB the way the app's UB check does.

    The fit is :func:`auto_fit`'s: only the changes that commute with *ops* on
    a volume symmetrised under them, else the rotation and the cell together
    (the cell constrained by *ops*, triclinic without them).  The coverage
    edge is trimmed first, *edge_trim* voxel layers (the pipeline's
    ``edge_trim`` default is one), **in place**, shared across the orbits on a
    symmetrised volume: its voxels can sit orders of magnitude above the
    interior and pass for peaks (see
    :func:`nebula3d.preprocessing.sampling.trim_coverage_edge`).  *cell* and
    *q_max* are :func:`refine_ub`'s, which raises ``ValueError`` when too few
    peaks are found to fit.

    With *trimmed*, *vol* is only read: the fit is chosen on it, and
    ``trimmed(symmetry)`` gives the volume to refine on, *vol* with its edge
    trimmed already (*edge_trim* layers, shared across the orbits of
    *symmetry*, which is None on a volume not symmetrised), and how many
    voxels the trim took.  The server hands its cached volume so, and the
    trimmed one it shares with the other checks
    (:func:`nebula3d.server.volumes.trimmed_volume`).
    """
    from nebula3d.preprocessing.sampling import trim_coverage_edge

    fit, broken = auto_fit(vol, ops)
    sym = GridSymmetry.for_volume(vol, ops) if ops is not None and fit == "symmetric" else None
    if trimmed is None:
        n_trimmed = trim_coverage_edge(vol, edge_trim, symmetry=sym)
    else:
        vol, n_trimmed = trimmed(sym)
    r = refine_ub(vol, fit=fit, ops=ops, cell=cell, q_max=q_max)
    return UBCheck(fit=fit, symmetry_break=broken, trimmed=n_trimmed, refinement=r)


def _index_map(vol: HKLVolume, ub: NDArray[np.floating]
               ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The affine map from a voxel index of *vol* regridded onto *ub* to the
    (fractional) index of *vol* it samples: i ↦ matrix·i + offset."""
    # The same map the punch reads back from a regridded file's two UBs
    # (nebula3d.analysis.regrid_noise), so the two cannot part.
    from nebula3d.analysis.regrid_noise import index_map

    return index_map((vol.h_axis, vol.k_axis, vol.l_axis), vol.ub_matrix, ub)


def outside_grid(vol: HKLVolume, ub: NDArray[np.floating], *,
                 chunk: int = 8) -> NDArray[np.bool_]:
    """The voxels of *vol* regridded onto *ub* (:func:`regrid`) that sample
    beyond *vol*'s grid: their Q lies outside the old box, so nothing was
    measured there and :func:`regrid` leaves them unmeasured.  A turn of the
    UB moves the grid's far corners the most, by the angle times their |Q|.
    Worked through *chunk* H planes at a time."""
    matrix, offset = _index_map(vol, ub)
    shape = vol.shape
    k = np.arange(shape[1], dtype=np.float64)[None, :, None]
    m = np.arange(shape[2], dtype=np.float64)[None, None, :]
    out = np.zeros(shape, dtype=bool)
    for j0 in range(0, int(shape[0]), max(1, chunk)):
        j1 = min(int(shape[0]), j0 + max(1, chunk))
        j = np.arange(j0, j1, dtype=np.float64)[:, None, None]
        for d in range(3):
            src = matrix[d, 0] * j + matrix[d, 1] * k + matrix[d, 2] * m + offset[d]
            out[j0:j1] |= (src < 0.0) | (src > shape[d] - 1)
    return out


def _propagated_variance(variance: NDArray[np.float64], matrix: NDArray[np.float64],
                         offset: NDArray[np.float64],
                         out_shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """Σ w²·σ² at each output voxel, the variance of the trilinear Σ w·I that
    :func:`regrid` gives it from independent errors: *variance* is σ² on the
    input sub-box, zero where the data are not used, and output voxel i sits
    at input index matrix·i + *offset* (the affine map the data are resampled
    with).  Worked one output plane at a time."""
    n = variance.shape
    out = np.zeros(out_shape, dtype=np.float64)
    k = np.arange(out_shape[1], dtype=np.float64)[:, None]
    m = np.arange(out_shape[2], dtype=np.float64)[None, :]
    for j in range(out_shape[0]):
        # Input index of each voxel of output plane j, its lower corner and fraction:
        # x = matrix·(j, k, m) + offset,  x₀ = ⌊x⌋,  t = x − x₀ ∈ [0, 1).
        x = [matrix[d, 0] * j + matrix[d, 1] * k + matrix[d, 2] * m + offset[d]
             for d in range(3)]
        lower = [np.floor(c) for c in x]
        frac = [c - f for c, f in zip(x, lower)]
        base = [f.astype(np.intp) for f in lower]
        plane = out[j]
        # The eight corners x₀ + b, b ∈ {0, 1}³: trilinear weight w = Π_d (t_d if b_d else
        # 1 − t_d); a corner outside the sub-box adds nothing (the data take it as zero).
        for corner in itertools.product((0, 1), repeat=3):
            w = np.ones_like(plane)
            inside = np.ones(plane.shape, dtype=bool)
            idx = []
            for d in range(3):
                w = w * (frac[d] if corner[d] else 1.0 - frac[d])
                i = base[d] + corner[d]
                inside &= (i >= 0) & (i < n[d])
                idx.append(np.clip(i, 0, n[d] - 1))
            plane += np.where(inside, w * w * variance[idx[0], idx[1], idx[2]], 0.0)
    return out


def _chunks(shape: NDArray[np.integer], matrix: NDArray[np.float64],
            offset: NDArray[np.float64], chunk: int
            ) -> Iterator[tuple[int, int, tuple[slice, ...], NDArray[np.float64],
                                tuple[int, int, int]]]:
    """:func:`regrid`'s output chunks of *chunk* H planes over a grid of
    *shape* resampled by the affine map *matrix*, *offset*
    (:func:`_index_map`'s): for each, its first plane and the one past its
    last, the input sub-box it samples, the map's offset from the chunk's own
    index into that sub-box, and its output shape.  A chunk whose sub-box is
    empty is left out: the regrid leaves it unmeasured."""
    for j0 in range(0, int(shape[0]), max(1, chunk)):
        j1 = min(int(shape[0]), j0 + max(1, chunk))
        corners = np.array([[j, k, m] for j in (j0, j1 - 1) for k in (0, shape[1] - 1)
                            for m in (0, shape[2] - 1)], dtype=np.float64)
        src = corners @ matrix.T + offset
        lo = np.clip(np.floor(src.min(axis=0)).astype(int) - 1, 0, shape)
        hi = np.clip(np.ceil(src.max(axis=0)).astype(int) + 2, 0, shape)
        if np.any(hi <= lo):
            continue
        box = tuple(slice(int(a), int(b)) for a, b in zip(lo, hi))
        # The chunk's output index starts at (j0, 0, 0) and the input sub-box at lo:
        # i_sub = matrix·i_chunk + [matrix·(j0, 0, 0) + offset − lo].
        local_offset = matrix @ np.array([j0, 0.0, 0.0]) + offset - lo
        out_shape = (j1 - j0, int(shape[1]), int(shape[2]))
        yield j0, j1, box, local_offset, out_shape


def _resample(values: NDArray[np.float64], matrix: NDArray[np.float64],
              local_offset: NDArray[np.float64], out_shape: tuple[int, int, int]
              ) -> NDArray[np.float64]:
    """*values* (an input sub-box) resampled trilinearly onto the chunk of
    *out_shape* whose index i samples it at matrix·i + *local_offset*; a
    sample beyond the sub-box reads zero."""
    from scipy import ndimage

    return np.asarray(ndimage.affine_transform(
        values, matrix, offset=local_offset, output_shape=out_shape,
        order=1, mode="constant", cval=0.0, prefilter=False))


def _measured(valid: NDArray[np.bool_], matrix: NDArray[np.float64],
              local_offset: NDArray[np.float64], out_shape: tuple[int, int, int]
              ) -> NDArray[np.bool_]:
    """The regrid's rule for a measured new voxel: the trilinear weight of
    the measured old voxels (*valid*, over the input sub-box) it samples is
    1, so every one of them is measured and lies in the sub-box."""
    weight = _resample(valid.astype(np.float64), matrix, local_offset, out_shape)
    return np.asarray(weight >= 1.0 - 1e-6)


def measurable_box(shape: Sequence[int], matrix: NDArray[np.float64],
                   offset: NDArray[np.float64], *, chunk: int = 8) -> NDArray[np.bool_]:
    """The voxels :func:`regrid` measures of a volume of *shape* that fills its
    box (every voxel measured and finite), resampled by the affine map
    *matrix*, *offset* (:func:`_index_map`'s): the regrid's own acceptance of
    each voxel's samples, by the same chunks, offsets and interpolation, so
    a sample on the box's face is taken or left exactly as the regrid takes
    or leaves it.  The punch's model of the noise a regrid shares reads it
    (:meth:`~nebula3d.analysis.regrid_noise.RegridNoise.measurable`)."""
    dims = np.array(shape)
    out = np.zeros(tuple(int(d) for d in dims), dtype=bool)
    for j0, j1, box, local_offset, out_shape in _chunks(dims, matrix, offset, chunk):
        valid = np.ones(tuple(b.stop - b.start for b in box), dtype=bool)
        out[j0:j1] = _measured(valid, matrix, local_offset, out_shape)
    return out


def regrid(vol: HKLVolume, ub: NDArray[np.floating], *, chunk: int = 8) -> HKLVolume:
    """*vol* resampled onto the HKL grid of *ub*.

    The new volume's voxel at h holds what *vol* measured at the same Q, at
    UB_vol⁻¹·UB·h in *vol*'s HKL, interpolated trilinearly: no ringing beside
    sharp peaks and no negative lobes, but a peak a voxel wide loses height
    and gains width where its centre falls between voxels.  A voxel counts as
    measured when every voxel it is interpolated from does; the others are left
    as the loader leaves unmeasured space, masked with data and σ zero.

    σ is each voxel's propagated σ, √(Σ w²σ²) over the neighbours and weights
    w its data are interpolated from, the σ of Σ w·I when the neighbours'
    errors are independent.  Interpolating averages their noise, so σ falls
    where a voxel lies between the old ones (to 1/√8 of theirs at the centre
    of a cell of eight equal σ) and is theirs at a node.  It is a σ per voxel
    only: neighbouring new voxels share old ones, so their errors are
    correlated, and a sum or a mean over a region of them varies more than
    their σ added in quadrature says (for a region many voxels across, as if
    each voxel had about the old σ, Σ w·σ).  The new volume's σ is that
    propagated σ whatever *vol*'s was, so it is not flagged as estimated from
    its own data (``sigma_estimated`` False) even when *vol*'s was: the
    punch's model of the shared noise reads the flag to choose its form.
    (:func:`~nebula3d.analysis.ub_regrid.regrid_dataset` writes no σ for a
    volume whose σ was only estimated, and the loader estimates it again.)
    Same axes and dtype; the UB becomes *ub*.  Worked through *chunk* H
    planes at a time, each from the input sub-box it needs
    (:func:`_chunks`, :func:`_resample`, :func:`_measured`; the voxels it
    measures of a volume that fills its box, :func:`measurable_box`).

    Trim the coverage edge first (:func:`nebula3d.preprocessing.sampling.
    trim_coverage_edge`): its voxels, barely covered by the detectors, can sit
    orders of magnitude above the interior, and interpolation and symmetrising
    carry them inward, where no later trim reaches them.
    """
    ub_new = np.asarray(ub, dtype=np.float64)
    axes = [np.asarray(a, dtype=np.float64) for a in (vol.h_axis, vol.k_axis, vol.l_axis)]
    shape = np.array(vol.shape)
    matrix, offset = _index_map(vol, ub_new)

    dtype = vol.data.dtype
    data = np.zeros(vol.shape, dtype=dtype)
    sigma = np.zeros(vol.shape, dtype=vol.sigma.dtype)
    mask = np.zeros(vol.shape, dtype=bool)
    for j0, j1, box, local_offset, out_shape in _chunks(shape, matrix, offset, chunk):
        sub = np.asarray(vol.data[box], dtype=np.float64)
        valid = np.asarray(vol.mask[box], dtype=bool) & np.isfinite(sub)
        sub_sigma = np.asarray(vol.sigma[box], dtype=np.float64)
        valid &= np.isfinite(sub_sigma)
        # Trilinear weight of the measured neighbours; 1 only when all eight are measured.
        ok = _measured(valid, matrix, local_offset, out_shape)
        value = _resample(np.where(valid, sub, 0.0), matrix, local_offset, out_shape)
        var = _propagated_variance(np.where(valid, sub_sigma * sub_sigma, 0.0),
                                   matrix, local_offset, out_shape)
        data[j0:j1] = np.where(ok, value, 0.0).astype(dtype)
        sigma[j0:j1] = np.where(ok, np.sqrt(var), 0.0).astype(vol.sigma.dtype)
        mask[j0:j1] = ok
    return HKLVolume(data=data, sigma=sigma, mask=mask, h_axis=axes[0].copy(),
                     k_axis=axes[1].copy(), l_axis=axes[2].copy(), ub_matrix=ub_new,
                     instrument=vol.instrument, sigma_estimated=False)


def _group(ops: Ops | None) -> Ops:
    """The group *ops* generate; the identity alone without them."""
    if not ops:
        return (np.eye(3, dtype=np.int64),)
    return _group_closure(tuple(np.asarray(m, dtype=np.int64) for m in ops))


def _average(g: NDArray[np.float64], group: Ops) -> NDArray[np.float64]:
    """The metric *g* averaged over *group*: Mᵀ·g·M is how an operation M
    acting on HKL sees it, so the average is the nearest invariant metric."""
    return np.asarray(sum(m.T @ g @ m for m in group), dtype=np.float64) / len(group)


def _metric_basis(group: Ops) -> NDArray[np.float64]:
    """An orthonormal basis (k, 3, 3) of the metrics *group* leaves invariant:
    6 for a triclinic cell, 2 for a hexagonal one, 1 for a cubic one."""
    pairs = ((0, 0), (1, 1), (2, 2), (0, 1), (0, 2), (1, 2))
    images = []
    for i, j in pairs:
        e = np.zeros((3, 3))
        e[i, j] = e[j, i] = 1.0
        images.append(_average(e, group).ravel())
    _u, s, vt = np.linalg.svd(np.array(images))
    k = int(np.sum(s > 1e-9 * s[0]))
    return vt[:k].reshape(k, 3, 3)


def _commutant(group: Ops) -> NDArray[np.float64]:
    """An orthonormal basis (k, 3, 3) of the matrices D with M·D = D·M for
    every M in *group*: 9 for the identity alone, 2 for 6/mmm, 1 for m-3m."""
    eye = np.eye(3)
    # Row-major vec: vec(M·D) = (M ⊗ I)·vec(D), vec(D·M) = (I ⊗ Mᵀ)·vec(D).
    # M·D − D·M = 0 for every M: the commutant is the null space of the stacked
    # (M ⊗ I − I ⊗ Mᵀ), read off the SVD's right singular vectors beyond the rank.
    a = np.vstack([np.kron(m, eye) - np.kron(eye, m.T) for m in group])
    _u, s, vt = np.linalg.svd(a)
    rank = int(np.sum(s > 1e-9 * max(float(s[0]), 1.0)))
    return vt[rank:].reshape(-1, 3, 3)


def _orientation(ub: NDArray[np.float64]) -> NDArray[np.float64]:
    """U of UB = U·B, B upper triangular with a positive diagonal (Busing &
    Levy's B, the cell alone)."""
    # G* = UBᵀ·UB = Bᵀ·B (Cholesky: G* = L·Lᵀ, B = Lᵀ);  U = UB·B⁻¹ is then orthogonal.
    b = np.linalg.cholesky(ub.T @ ub).T
    return np.asarray(ub @ np.linalg.inv(b), dtype=np.float64)


def _kabsch(a: NDArray[np.float64], b: NDArray[np.float64],
            w: NDArray[np.float64]) -> NDArray[np.float64]:
    """The proper rotation R minimising Σ w·|a − R·b|²."""
    # Kabsch: H = Σ w_i·b_i·a_iᵀ = U·S·Vᵀ;  R = V·diag(1, 1, d)·Uᵀ, d = sign det(V·Uᵀ)
    # (d = −1 flips the weakest axis so that det R = +1).
    u, _s, vt = np.linalg.svd((b * w[:, None]).T @ a)
    d = float(np.sign(np.linalg.det(vt.T @ u.T))) or 1.0
    return np.asarray(vt.T @ np.diag([1.0, 1.0, d]) @ u.T, dtype=np.float64)


def _angle_axis(r: NDArray[np.float64]) -> tuple[float, NDArray[np.float64]]:
    """The angle (°) and unit axis of rotation *r*; a zero axis for no rotation."""
    # θ = arccos((tr R − 1) / 2);  axis ∝ (R₃₂ − R₂₃, R₁₃ − R₃₁, R₂₁ − R₁₂) = 2·sin θ·n.
    angle = float(np.degrees(np.arccos(np.clip((np.trace(r) - 1.0) / 2.0, -1.0, 1.0))))
    v = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    n = float(np.linalg.norm(v))
    return angle, (v / n if n > 1e-12 else np.zeros(3))


def _solve(fit: str, q: NDArray[np.float64], h: NDArray[np.float64], w: NDArray[np.float64],
           ub0: NDArray[np.float64], group: Ops,
           basis: NDArray[np.float64]) -> NDArray[np.float64]:
    """The UB of the kind *fit* allows closest to Q ≈ UB·h, from *ub0*;
    *basis* is the commutant for ``"symmetric"``, else the invariant metrics."""
    if fit == "orientation":
        # UB′ = R·UB₀, R the rotation minimising Σ w·|Q − R·UB₀·h|².
        return _kabsch(q, h @ ub0.T, w) @ ub0
    if fit == "symmetric":  # Q = UB0·D·h, linear in D's coordinates
        # D = Σ_e c_e·E_e over the commutant's basis E_e; column e of the design matrix is
        # UB₀·E_e·h stacked over the peaks; weighted least squares (rows × √w) for c;
        # UB′ = UB₀·D.
        sw = np.repeat(np.sqrt(w), 3)
        design = np.stack([(h @ (ub0 @ e).T).ravel() for e in basis], axis=1)
        coef, *_ = np.linalg.lstsq(design * sw[:, None], q.ravel() * sw, rcond=None)
        return np.asarray(ub0 @ np.tensordot(coef, basis, axes=1), dtype=np.float64)
    from scipy.optimize import least_squares
    from scipy.spatial.transform import Rotation

    u0 = _orientation(ub0)
    # Start: p₀ = coordinates of the group-averaged reciprocal metric ⟨Mᵀ·G*·M⟩,
    # G* = UB₀ᵀ·UB₀, on the basis of invariant metrics.
    p0 = basis.reshape(len(basis), 9) @ _average(ub0.T @ ub0, group).ravel()
    rotate = fit == "both"
    sw = np.sqrt(w)[:, None]

    def model(x: NDArray[np.float64]) -> NDArray[np.float64]:
        omega, p = (x[:3], x[3:]) if rotate else (np.zeros(3), x)
        # Model: UB(ω, p) = Rot(ω)·U₀·B(p), with G*(p) = Σ_e p_e·E_e = Bᵀ·B (B upper
        # triangular) and Rot(ω) the rotation by |ω| rad about ω (ω = 0 in the lattice fit).
        b = np.linalg.cholesky(np.tensordot(p, basis, axes=1)).T
        return np.asarray(Rotation.from_rotvec(omega).as_matrix() @ u0 @ b,
                          dtype=np.float64)

    def residuals(x: NDArray[np.float64]) -> NDArray[np.float64]:
        try:
            m = model(x)
        except np.linalg.LinAlgError:  # not a metric: no cell
            return np.full(q.size, 1e3)
        # Residuals √w·(UB·h − Q), three per peak (Å⁻¹).
        return np.asarray((sw * (h @ m.T - q)).ravel(), dtype=np.float64)

    x0 = np.concatenate([np.zeros(3), p0]) if rotate else p0
    out = least_squares(residuals, x0, x_scale="jac", xtol=1e-12, ftol=1e-12, gtol=1e-12)
    return model(out.x)
