# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""One Bragg node's peak, measured from the volume alone.

The body of :func:`nebula3d.analysis.ub_refine.measure_centres`'s loop over
the nodes, and the windowed centroid it ends with.  A node reads the volume's
data and mask and what every node of a pass shares (its *frame*), and writes
nothing, so the nodes can be measured in any order, or in another process,
and gathered in the nodes' order.

**This file imports numpy and nothing else, the package included**, and a
frame is a plain ``dict`` of numpy arrays and floats: a worker process loads
the file by its path and runs the same code on the same operands without
importing the package.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import NDArray

#: What the nodes of one pass share (:func:`measure_node`): ``axes`` (the
#: three HKL axes, float64), ``start`` and ``step`` (their first value and
#: step), ``half`` (the box's reach along each HKL axis), ``ub_vol`` and
#: ``inv_vol`` (the volume's UB and its inverse), ``reach`` and ``width``
#: (Å⁻¹) and ``min_significance``.
Frame = dict[str, Any]


def measure_node(data: NDArray[np.floating], mask: NDArray[np.bool_], frame: Frame,
                 centre: NDArray[np.float64],
                 ) -> tuple[NDArray[np.float64], float, float] | None:
    """The peak of the node predicted at *centre* (the volume's HKL): its
    centre (the volume's HKL), its height over the local background and that
    height in robust noise sigmas; None where the node holds no peak that
    counts (see :func:`nebula3d.analysis.ub_refine.measure_centres`)."""
    axes, start, step, half = frame["axes"], frame["start"], frame["step"], frame["half"]
    ub_vol, inv_vol = frame["ub_vol"], frame["inv_vol"]
    reach, width = frame["reach"], frame["width"]
    lo = np.ceil((centre - half - start) / step - 1e-9).astype(int)
    hi = np.floor((centre + half - start) / step + 1e-9).astype(int) + 1
    box = (slice(int(lo[0]), int(hi[0])), slice(int(lo[1]), int(hi[1])),
           slice(int(lo[2]), int(hi[2])))
    sub = np.asarray(data[box], dtype=np.float64)
    coords = [axes[i][box[i]] - centre[i] for i in range(3)]
    # ΔQ = UB_vol·(hkl − predicted) for every voxel of the box (Å⁻¹); dist = |ΔQ|.
    qv = np.stack(np.meshgrid(*coords, indexing="ij"), axis=-1) @ ub_vol.T
    dist = np.linalg.norm(qv, axis=-1)
    measured = np.asarray(mask[box], dtype=bool) & np.isfinite(sub)
    inner = measured & (dist <= reach)
    shell = measured & (dist > reach) & (dist <= 2.0 * reach)
    if not inner.any() or int(shell.sum()) < 7:
        return None
    vals = sub[shell]
    bg = float(np.median(vals))
    # Robust σ of the shell: 1.4826·MAD (= σ for a normal distribution); z = excess / σ.
    noise = 1.4826 * float(np.median(np.abs(vals - bg)))
    top = np.unravel_index(int(np.argmax(np.where(inner, sub, -np.inf))), sub.shape)
    excess = float(sub[top]) - bg
    z = excess / noise if noise > 0 else (np.inf if excess > 0 else 0.0)
    if excess <= 0 or z < frame["min_significance"]:
        return None
    found = windowed_centre(qv[measured], sub[measured] - bg, qv[top], width, reach)
    if found is None:
        return None
    # Centre in the volume's HKL: predicted + UB_vol⁻¹·ΔQ_centre.
    return centre + inv_vol @ found, excess, z


def measure_run(arrays: dict[str, Any], run: tuple[Frame, NDArray[np.float64]],
                ) -> list[tuple[NDArray[np.float64], float, float] | None]:
    """A worker process's task (:class:`nebula3d.worker_pool.WorkerPool`): a
    run of nodes of one pass, each by :func:`measure_node`, in their order.
    *arrays* holds the volume's ``data`` and ``mask``; *run* the pass's frame
    and the nodes' predicted centres."""
    frame, centres = run
    data, mask = arrays["data"], arrays["mask"]
    return [measure_node(data, mask, frame, centre) for centre in centres]


def windowed_centre(q: NDArray[np.float64], excess: NDArray[np.float64],
                    start: NDArray[np.float64], width: float,
                    reach: float) -> NDArray[np.float64] | None:
    """The fixed point of the centroid of *excess* at *q* under a Gaussian
    window of σ *width* centred on it, from *start*; the window is cut at
    three σ.  None when the window's weight is not positive, or the centre
    moves more than *reach* from *start* or does not settle.

    Each round reads only the voxels within three σ and a margin of one σ of
    where the candidates were last gathered, gathering them again once the
    centre moves farther than the margin: the window never holds a voxel
    outside them, and they keep their order, so the result is the one a pass
    over every voxel of *q* gives, to the bit, in a fraction of the time (the
    node's box holds many times the window's voxels)."""
    x = np.asarray(start, dtype=np.float64).copy()
    margin = width
    gather = (3.0 * width + margin) ** 2 * (1.0 + 1e-6)

    def candidates(at: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        dc = q - at
        keep = np.sum(dc * dc, axis=1) <= gather
        return q[keep], excess[keep]

    at = x.copy()
    q_near, e_near = candidates(at)
    for _round in range(100):
        if float(np.linalg.norm(x - at)) > margin:
            at = x.copy()
            q_near, e_near = candidates(at)
        # One round: w_i = e_i·exp(−|d_i|² / (2σ²)) for |d_i| ≤ 3σ, d_i = q_i − x (e_i the
        # background-subtracted value, σ = width);  x ← x + Σ w_i·d_i / Σ w_i.
        d = q_near - x
        r2 = np.sum(d * d, axis=1)
        near = r2 <= 9.0 * width * width
        w = e_near[near] * np.exp(-r2[near] / (2.0 * width * width))
        total = float(w.sum())
        if total <= 0:
            return None
        shift = (w[:, None] * d[near]).sum(axis=0) / total
        x = x + shift
        if float(np.linalg.norm(x - start)) > reach:
            return None
        if float(np.linalg.norm(shift)) < 1e-6 * width:
            return x
    return None
