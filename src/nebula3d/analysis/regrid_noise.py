# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The noise neighbouring voxels share after a regrid.

:func:`nebula3d.analysis.ub_refine.regrid` gives each new voxel ``I′ = Σ w·I``
over eight measured voxels of the old grid, trilinearly.  Neighbouring new
voxels share old ones, so their errors are correlated: a sum over a region of
them varies more than their σ added in quadrature says.  The punch's tests sum
over apertures and shells (``BraggRemover._peak_significance``,
``_broader_than_bragg``); without this they read peaks in pure noise.

The weights follow from the two UBs a regridded file records
(``regrid_ub_start``, the UB its data were measured on, and ``regrid_ub``, its
own) and its axes, which the regrid keeps: no data beyond the file's own.
:meth:`RegridNoise.sum_factor` gives, for a set of new voxels,

    F = Var(Σ I′) / Σ σ′²  =  Σ_c (Σ_o w_oc)²  /  Σ_o s_o,

the old voxels' errors independent and of one σ around the set, with
``s_o = Σ_c w_oc²`` where the file's σ is each voxel's propagated σ (this
version, ``regrid_sigma = "propagated"``) and ``s_o = (Σ_c w_oc)² = 1`` where it
is the interpolated Σ w·σ of earlier versions (no marker) or an estimate from
the regridded data themselves (``regrid_sigma = "estimated"``: no σ came with
the data, the file has none, and the loader takes √|I′|, which for counts is
about the old voxels' σ, not the propagated one).  ``Var(Σ I′) = F · Σ σ′²``
is then exact wherever σ is even across the set; a set many voxels across
tends to F ≈ 1 / mean(Σ_c w²) for the first and to ≈ 1 for the others.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from nebula3d.utils.counting import bincount

#: The regridded file's attribute that says what its σ is (``regrid_dataset``
#: writes it): each voxel's propagated σ, √(Σ w²σ²), or, when no σ came with
#: the data, none (the loader estimates √|I′| again).  A regridded file
#: without it holds the interpolated σ, Σ w·σ, of the versions before.
SIGMA_ATTR = "regrid_sigma"
PROPAGATED = "propagated"
INTERPOLATED = "interpolated"
ESTIMATED = "estimated"


def index_map(axes: Sequence[NDArray[np.floating]], ub_from: NDArray[np.floating],
              ub_to: NDArray[np.floating]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The affine map from a voxel index of the grid *axes* regridded from UB
    *ub_from* onto UB *ub_to* to the (fractional) index of the old grid it
    samples: ``i ↦ matrix·i + offset`` (:func:`~nebula3d.analysis.ub_refine.regrid`'s)."""
    ax = [np.asarray(a, dtype=np.float64) for a in axes]
    start = np.array([a[0] for a in ax])
    step = np.array([(a[-1] - a[0]) / (a.size - 1) if a.size > 1 else 1.0 for a in ax])
    # Same Q: UB_vol·h_in = UB·h_out, so h_in = T·h_out with T = UB_vol⁻¹·UB.  With
    # h = a₀ + S·i (a₀ the first bin, S = diag(steps)): i_in = S⁻¹·T·S·i_out + S⁻¹·(T − I)·a₀.
    t = np.linalg.inv(np.asarray(ub_from, dtype=np.float64)) @ np.asarray(ub_to, np.float64)
    matrix = t * step[None, :] / step[:, None]  # S⁻¹·T·S: output index → input index
    offset = ((t - np.eye(3)) @ start) / step  # S⁻¹·(T − I)·a₀
    return matrix, offset


@dataclass(frozen=True)
class RegridNoise:
    """A regridded volume's map back to the grid its data were measured on,
    and what its σ is (:data:`PROPAGATED`, :data:`INTERPOLATED` or
    :data:`ESTIMATED`)."""

    matrix: NDArray[np.float64]
    offset: NDArray[np.float64]
    sigma: str = PROPAGATED
    #: The voxels the regrid measures of a volume that fills its box, by the
    #: grid's shape (:meth:`measurable`), made once and shared by the copies
    #: :func:`dataclasses.replace` makes for another σ kind.
    boxes: dict[tuple[int, ...], NDArray[np.bool_]] = field(
        default_factory=dict, repr=False, compare=False)

    @staticmethod
    def recorded_ub(path: str | Path) -> NDArray[np.float64]:
        """``regrid_ub`` of the regridded file *path*."""
        import h5py

        with h5py.File(path, "r") as f:
            return np.asarray(f["entry"].attrs["regrid_ub"], dtype=np.float64)

    @classmethod
    def read(cls, path: str | Path) -> RegridNoise | None:
        """The noise model of the regridded file *path*, from its ``/entry``
        (``regrid_ub_start``, ``regrid_ub``, the axes, ``regrid_sigma``), or
        None when it records no regrid, or cannot be read."""
        import h5py

        try:
            with h5py.File(path, "r") as f:
                if "entry" not in f:
                    return None
                entry = f["entry"]
                attrs = entry.attrs
                if "regrid_ub_start" not in attrs or "regrid_ub" not in attrs:
                    return None
                ub_from = np.asarray(attrs["regrid_ub_start"], dtype=np.float64)
                ub_to = np.asarray(attrs["regrid_ub"], dtype=np.float64)
                axes = [np.asarray(entry[f"{n}_axis"], dtype=np.float64) for n in "hkl"]
                kind = attrs.get(SIGMA_ATTR, INTERPOLATED)
        except (OSError, KeyError, ValueError):
            return None
        if isinstance(kind, bytes):
            kind = kind.decode("utf-8", "replace")
        matrix, offset = index_map(axes, ub_from, ub_to)
        kind = str(kind)
        return cls(matrix=matrix, offset=offset,
                   sigma=kind if kind in (PROPAGATED, ESTIMATED) else INTERPOLATED)

    def measurable(self, points: NDArray[np.float64], shape: Sequence[int]
                   ) -> NDArray[np.bool_]:
        """Whether the regrid measured a new voxel at each of *points*
        ``(m, 3)``, integer indices of a grid of *shape* (the regrid keeps
        the axes), where the old volume filled its box: the regrid's own
        acceptance of the voxel's samples, all its old voxels in the old grid
        (:func:`~nebula3d.analysis.ub_refine.measurable_box`, the regrid's
        chunks, offsets and interpolation, so a sample on the box's face is
        taken or left as the regrid took or left it).  There it is the
        regridded volume's mask, voxel for voxel (the turn loses the box's
        corners); a hole inside the old coverage, or its trimmed edge, is
        not seen.  The box is made once per shape (:attr:`boxes`)."""
        key = tuple(int(d) for d in shape)
        box = self.boxes.get(key)
        if box is None:
            from nebula3d.analysis.ub_refine import measurable_box

            box = self.boxes[key] = measurable_box(key, self.matrix, self.offset)
        i = np.rint(np.asarray(points, dtype=np.float64)).astype(np.intp).reshape(-1, 3)
        inside = np.all((i >= 0) & (i < np.asarray(key)), axis=1)
        out = np.zeros(i.shape[0], dtype=bool)
        out[inside] = box[i[inside, 0], i[inside, 1], i[inside, 2]]
        return out

    def _corners(self, points: NDArray[np.float64]
                 ) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
        """The old voxels each new voxel at *points* ``(m, 3)`` is interpolated
        from, and their trilinear weights: keys ``(8, m, 3)``, weights ``(8, m)``."""
        x = points @ self.matrix.T + self.offset
        base = np.floor(x)
        frac = x - base
        lower = base.astype(np.int64)
        keys = []
        weights = []
        for corner in itertools.product((0, 1), repeat=3):
            w = np.ones(points.shape[0])
            for d in range(3):
                w = w * (frac[:, d] if corner[d] else 1.0 - frac[:, d])
            keys.append(lower + np.array(corner))
            weights.append(w)
        return np.stack(keys), np.stack(weights)

    def _own(self, weights: NDArray[np.float64]) -> NDArray[np.float64]:
        """Each new voxel's σ′², in units of the old σ²: Σ_c w² (propagated) or
        (Σ_c w)² (interpolated, and estimated from the data: √|Σ w·I| is about
        the old σ for counts)."""
        if self.sigma == PROPAGATED:
            return np.asarray((weights * weights).sum(axis=0))
        return np.asarray(weights.sum(axis=0) ** 2)

    @staticmethod
    def _shared(keys: NDArray[np.int64], weights: NDArray[np.float64]) -> float:
        """Σ_c (Σ_o w_oc)²: the old voxels' weights summed over the new ones."""
        _, inverse = np.unique(keys.reshape(-1, 3), axis=0, return_inverse=True)
        shared = bincount(inverse.ravel(), weights=weights.ravel())
        return float((shared * shared).sum())

    def sum_factor(self, idx: NDArray[np.integer]) -> float:
        """``Var(Σ I′) / Σ σ′²`` over the new voxels at indices *idx*, shape
        ``(n, 3)``: the factor the variance of their sum takes from the old
        voxels they share (the module docstring).  1 for one voxel of
        propagated σ, and for none."""
        points = np.asarray(idx, dtype=np.float64).reshape(-1, 3)
        if points.shape[0] == 0:
            return 1.0
        keys, weights = self._corners(points)
        own = float(self._own(weights).sum())
        return self._shared(keys, weights) / own if own > 0 else 1.0

    def sum_factor_over(self, idx: NDArray[np.integer],
                        images: Sequence[tuple[NDArray[np.integer], NDArray[np.integer]]],
                        shape: Sequence[int]) -> float:
        """:meth:`sum_factor` for data symmetrised after the regrid with the
        index maps *images* (``(R, t)``, ``i′ = R·i + t``) on a grid of
        *shape*, by the symmetry average: each voxel o the mean of its
        distinct measured images D_o, its σ ``√(Σ σ′²) / |D_o|``.  A sum over
        the set is then Σ_v c_v·I′_v with ``c_v = Σ 1/|D_o|`` over the o whose
        images include v, so its variance is ``Σ_c (Σ_v c_v w_vc)²`` old σ²,
        exact for one old σ, near a symmetry element too, where an orbit's
        images fall in the set together.  An image counts when it is on the
        grid and the regrid measured it where the old volume filled its box
        (:meth:`measurable`, the regrid's own rule), which is the images the
        average used wherever it did; an image lost to a hole inside the old
        coverage, or to its trimmed edge, is counted all the same, since the
        file does not record the mask before the average.  An orbit the rule
        leaves without an image counts all its images on the grid.  Where an
        image counted was not used, the factor is off either way for a
        measured σ (0.87 to 1.36 of the exact variance on an 11³ volume with
        5 % of its voxels unmeasured, a reviewer's measurement; 1.07 to 1.16
        on larger ones).

        A σ estimated from the averaged data (√|mean|, :data:`ESTIMATED`) is
        about one old σ for every voxel, whatever its images' number, so its
        own denominator would be one old σ² per voxel of the set: right only
        when the images counted are the images used, and under it by their
        ratio where they are not (false Bragg peaks on noise, a regridded
        volume without σ averaged over a group with gaps in the coverage).
        Until the mask before the average is recorded, the estimated kind
        takes the cautious form: the averaged σ's own denominator, the
        propagated form's, which is never above one old σ² per voxel, so the
        predicted variance is at least the exact one over the images counted
        and several times it on the cases measured (the node significance
        spreads 0.3 to 0.5 on pure noise, so the punch is conservative
        there)."""
        idx = np.asarray(idx, dtype=np.int64).reshape(-1, 3)
        if idx.shape[0] == 0:
            return 1.0
        dims = np.asarray(shape, dtype=np.int64)
        owner, flat, used = [], [], []
        for r, t in images:
            moved = idx @ np.asarray(r, dtype=np.int64).T + np.asarray(t, dtype=np.int64)
            inside = np.all((moved >= 0) & (moved < dims), axis=1)
            owner.append(np.flatnonzero(inside))
            flat.append(np.ravel_multi_index(moved[inside].T, tuple(int(d) for d in dims)))
            used.append(self.measurable(moved[inside].astype(np.float64), shape))
        pairs, first = np.unique(np.stack([np.concatenate(owner), np.concatenate(flat)], axis=1),
                                 axis=0, return_index=True)  # (o, v), each distinct image once
        used_pair = np.concatenate(used)[first]
        has = bincount(pairs[used_pair, 0], minlength=idx.shape[0]) > 0
        pairs = pairs[used_pair | ~has[pairs[:, 0]]]
        size = bincount(pairs[:, 0], minlength=idx.shape[0]).astype(np.float64)
        voxels, which = np.unique(pairs[:, 1], return_inverse=True)
        coeff = bincount(which, weights=1.0 / size[pairs[:, 0]])  # c_v
        points = np.stack(np.unravel_index(voxels, tuple(int(d) for d in dims)),
                          axis=1).astype(np.float64)
        keys, weights = self._corners(points)
        if self.sigma == ESTIMATED:
            # The cautious form (the docstring): the averaged σ's own
            # denominator, Σ_c w² per image, not the one old σ² per voxel
            # that √|mean| is, until the mask before the average is known.
            own_v = np.asarray((weights * weights).sum(axis=0))
        else:
            own_v = self._own(weights)  # σ′² of each image, in old σ²
        own = float((own_v[which] / size[pairs[:, 0]] ** 2).sum())  # Σ_o σ_o²
        return self._shared(keys, weights * coeff) / own if own > 0 else 1.0
