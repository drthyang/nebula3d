# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""Read-only Bragg skirt measurements. Nothing here sizes a punch or is recorded.

The learner lends each accepted peak's existing voxel samples to ``sample``;
only twelve means and their exclusion flags survive that call. ``finish``
reads the completed raw stack and, lazily, the untouched volume's scatter.
Failures of this optional reading become log text, never failures of a run.

A hint needs all six side medians from the same bright subset as total.
Each side needs 20 peaks. Growth as |Q|² or faster gives no steady hint;
growth as |Q| can. An even halo just above 3 may give no hint.
A skirt still standing beyond 0.4 Å⁻¹ reads low: the peak's own background
is taken there (beyond 80% of the profile reach).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import nnls

if TYPE_CHECKING:
    from nebula3d.analysis.bragg import _BraggProfile

D, FAR = 0.25, 0.40
FAILURE = "the numerical reading could not be completed"


@dataclass(frozen=True)
class Reading:
    steady: float = 0.0
    total: float = 0.0
    far: float | None = None
    bright: int = 0
    counted: int = 0
    stacked: int = 0
    excluded: bool = False
    reason: str | None = None

    weakest: float | None = None
    all_sides: bool = False
    reach: float = 0.5

    def lines(self, footprint: str, *, same_hole: bool = False) -> tuple[str, ...]:
        if self.reason is not None:
            return (f"skirt reading: not read ({self.reason})",)
        # Decisions use exactly the displayed decimal, including at a boundary.
        def printed(value: float) -> float:
            return float(f"{value:.1f}") or 0.0

        steady, total = printed(self.steady), printed(self.total)
        weakest = None if self.weakest is None else printed(self.weakest)
        far_value = None if self.far is None else printed(self.far)
        far = "not read" if far_value is None else f"{far_value:.1f}"
        lines = [
            f"skirt reading, 0.25 Å⁻¹ from the {self.bright} brightest peaks, "
            f"× the diffuse scatter: steady {steady:.1f} · all of the halo "
            f"{total:.1f} · 0.40 Å⁻¹ out {far} "
            f"({self.counted} of {self.stacked} peaks read)"
            + (" (sides that reach a neighbouring node left out)" if self.excluded else "")]
        if steady >= 3 and footprint != "tail":
            if self.all_sides and weakest is not None and weakest >= 3:
                lines.append(
                    "a steady skirt in every direction (3 or more × the diffuse scatter). "
                    "Tail-following would cut the same hole here" if same_hole else
                    "hint: a steady skirt in every direction (3 or more × the diffuse scatter). "
                    "The Tail-following footprint follows it; this hole leaves it as a rim. "
                    "Nothing was switched: the choice is yours")
            elif weakest is not None and weakest < 3:
                lines.append(
                    "no hint: at least one side of the peaks carries little of it "
                    f"(weakest side {weakest:.1f} × the diffuse scatter)")
            else:
                lines.append("no hint: at least one side of the peaks could not be read")
        if steady < 3 and total >= 3:
            lines.append(
                "no hint: the steady part is under 3. The rest may grow with |Q|, "
                "as thermal diffuse and some instrument tails do; this reading cannot "
                "tell them apart")
        if far_value is not None and far_value >= 10:
            lines.append(
                f"the skirt is still {self.far:.0f} × the diffuse scatter 0.40 Å⁻¹ out; "
                f"the Tail-following hole reaches {self.reach:g} Å⁻¹ at most")
        if footprint == "tail" and steady < 3:
            lines.append(f"the steady skirt reads under 3 ({steady:.1f}). "
                         "On sharp peaks the own-width hole cuts less diffuse")
        return tuple(lines)


@dataclass(frozen=True)
class PeakSides:
    q: float
    amp: float
    values: NDArray[np.float64]  # distance, axis, side (+, -); NaN = unmeasured
    excluded: NDArray[np.bool_]


def growth_split(amp: NDArray[np.float64], q: NDArray[np.float64],
                 x: NDArray[np.float64]) -> float:
    """Steady coefficient of the best non-negative two-term growth fit.

    Scale each column for conditioning, without changing the objective.
    Ascending exponents and strict improvement keep the smallest n on ties.
    """
    best, steady = np.inf, 0.0
    for n in (2, 2.5, 3, 3.5, 4, 4.5, 5):
        design = np.column_stack((amp, amp * q**n))
        scales = np.linalg.norm(design, axis=0)
        coef, residual = nnls(design / scales, x)
        if residual < best:
            best, steady = residual, float(coef[0] / scales[0])
    return steady


def nearer_node(ub: NDArray[np.float64], point: NDArray[np.float64]) -> bool:
    """Is an integer lattice node nearer *point* than the origin?

    ``point`` is relative to the peak's own integer node, in Cartesian Q.
    Bound the sphere through that node in fractional coordinates using the
    inverse basis' row norms. This includes every possible closer node even
    for oblique cells, extinct nodes, and nodes outside the measured volume.
    Rounding fractional coordinates alone is not a nearest-node test.
    """
    inv = np.linalg.inv(ub)
    radius2 = float(point @ point)
    radius = float(np.sqrt(radius2))
    center = inv @ point
    reach = np.linalg.norm(inv, axis=1) * radius
    low, high = np.ceil(center - reach).astype(int), np.floor(center + reach).astype(int)
    for node in product(*(range(int(a), int(b) + 1) for a, b in zip(low, high))):
        if node == (0, 0, 0):
            continue
        delta = point - ub @ np.asarray(node)
        if float(delta @ delta) < radius2:
            return True
    return False


class Skirt:
    def __init__(self, ub: NDArray[np.float64], step: float, radius: float) -> None:
        self.ub, self.step, self.radius = ub, step, radius
        self.samples: list[PeakSides] = []
        self.failed = False

    def sample(self, center: NDArray[np.float64], node: NDArray[np.float64],
               frame: NDArray[np.float64], loc: NDArray[np.float64],
               own: NDArray[np.bool_], vals: NDArray[np.float64], bg: float,
               amp: float, cylinder: float) -> None:
        """Borrow arrays for this call only; never write into them."""
        try:
            values = np.full((2, 3, 2), np.nan)
            excluded = np.zeros((2, 3, 2), bool)
            offset = self.ub @ (center - node)
            for k in range(3):
                perp = np.sqrt(np.sum(np.delete(loc, k, axis=1) ** 2, axis=1))
                cylinder_voxels = own & (perp < cylinder)
                for j, d in enumerate((D, FAR)):
                    for side, sign in enumerate((1, -1)):
                        excluded[j, k, side] = nearer_node(
                            self.ub, offset + sign * d * frame[:, k])
                        sel = (cylinder_voxels & (sign * loc[:, k] > 0)
                               & (np.abs(np.abs(loc[:, k]) - d) < 0.5 * self.step))
                        if sel.any():
                            values[j, k, side] = float(np.mean(vals[sel] - bg))
            self.samples.append(PeakSides(float(np.linalg.norm(self.ub @ center)),
                                          amp, values, excluded))
        except Exception:
            # The computation is optional; cancellation (BaseException) still propagates.
            self.failed = True

    def finish(self, profile: _BraggProfile | None, which: NDArray[np.int64],
               scatter: Callable[[], float]) -> Reading:
        try:
            return self._finish(profile, which, scatter)
        except Exception:
            return Reading(reason=FAILURE)

    def _finish(self, profile: _BraggProfile | None, which: NDArray[np.int64],
                scatter: Callable[[], float]) -> Reading:
        from nebula3d.analysis.bragg import _gaussian_core_width

        if self.failed:
            return Reading(reason=FAILURE)
        n = len(self.samples)
        if n < 20:
            return Reading(reason=f"{n} bright peaks, 20 needed")
        if self.step > 0.1:
            return Reading(reason="grid coarser than 0.1 Å⁻¹")
        # The reach check precedes width/side checks, which cannot be trusted
        # when the stack does not cover both reading points and its background.
        if self.radius < 0.5:
            return Reading(reason="the profile reach is less than 0.5 Å⁻¹")
        assert profile is not None and profile.raw is not None
        widths = np.array([max(_gaussian_core_width(profile.distances, p) for p in b)
                           for b in profile.raw]) * (2 * np.sqrt(2 * np.log(2)))
        narrow = D >= 2 * widths[which]
        if narrow.sum() < 20:
            return Reading(reason="the peaks are wider than half the reading distance")
        vals = np.array([p.values for p in self.samples])
        excluded = np.array([p.excluded for p in self.samples])
        measured = np.isfinite(vals)
        usable = measured & ~excluded

        def means(selection: NDArray[np.bool_]) -> NDArray[np.float64]:
            # Avoid empty-slice warnings, preserve negative (noise) readings.
            groups = []
            for axes in (slice(0, 1), slice(1, 3)):
                mask = selection[:, :, axes, :]
                count = mask.sum(axis=(2, 3))
                total = np.where(mask, vals[:, :, axes, :], 0).sum(axis=(2, 3))
                groups.append(np.divide(total, count, out=np.full(total.shape, np.nan),
                                        where=count > 0))
            return np.stack(groups, axis=-1)  # peak, distance, R/A

        sides = means(usable)
        counted = narrow & np.isfinite(sides[:, 0]).all(axis=1)
        if counted.sum() < 20:
            # Treat an excluded point as potentially available here: the
            # stack's ownership mask may already have removed its voxels.
            # This also catches a lone measured side lost to the node test.
            available = measured[:, 0] | excluded[:, 0]
            before_exclusion = available[:, 0].any(axis=1) & available[:, 1:].any(axis=(1, 2))
            if np.count_nonzero(narrow & before_exclusion) >= 20:
                return Reading(reason="a neighbouring node is too close: "
                               "the reading point lies nearer to it")
            return Reading(reason=f"{int(counted.sum())} bright peaks, 20 needed")
        q = np.array([p.q for p in self.samples])[counted]
        lo, hi = np.percentile(q, [10, 90])
        if hi / lo < 1.5:
            return Reading(reason="the peaks span too little |Q|")
        scale = scatter()
        if not np.isfinite(scale) or scale <= 0:
            return Reading(reason="the diffuse scatter is zero or not finite")
        amp = np.array([p.amp for p in self.samples])[counted]
        data = sides[counted]
        bright = data[:100]
        steady = min(growth_split(amp, q, data[:, 0, k]) for k in range(2))
        steady *= float(np.median(amp[:100])) / scale
        total = float(np.min(np.median(bright[:, 0], axis=0))) / scale
        far_values = [b[np.isfinite(b)] for b in bright[:, 1].T]
        far = (min(float(np.median(b)) for b in far_values) / scale
               if all(b.size for b in far_values) else None)
        if not np.isfinite([steady, total]).all() or (far is not None and not np.isfinite(far)):
            return Reading(reason=FAILURE)
        # Keep the six sides separate; a strong side cannot stand in for a weak one.
        near, read = vals[counted][:100, 0], usable[counted][:100, 0]
        medians = [float(np.median(near[:, k, side][read[:, k, side]])) / scale
                   for k in range(3) for side in range(2)
                   if np.count_nonzero(read[:, k, side]) >= 20]
        return Reading(steady, total, far, len(bright), len(data), n,
                       bool(excluded[counted].any()),
                       weakest=min(medians) if medians else None,
                       all_sides=len(medians) == 6, reach=self.radius)
