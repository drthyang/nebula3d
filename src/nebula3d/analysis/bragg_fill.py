# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Backfill Bragg-punched holes — step 5 of the further analysis pipeline.

A punched hole must be filled with the diffuse intensity *surrounding* it (the
3D-ΔPDF "punch-and-fill" convention: NXRefine's Laplace/Matérn fill, Mantid
``DeltaPDF3D``'s convolution fill, KAREN), not with a global background level.
Every punch sits on a reciprocal-lattice node, so a fill rule that is biased at
the nodes repeats that bias on the lattice, and its Fourier transform lands as
spurious ΔPDF features at the lattice vectors — exactly where the real
correlations are.  The |Q|-shell median (``method="q_shell"``) is biased this
way: pair correlations at lattice-vector separations peak or dip *at* the nodes,
and a whole-shell median averages that away.

``method="laplace"`` (default) solves the discrete Laplace equation in each hole
so the fill continues the surrounding diffuse smoothly, with no step at the
edge; ``method="local"`` fills each hole with the median of its own local
shell.

The fill interpolates; it never extrapolates.  Voxels that were never measured
are filled only where measured data enclose them (the direct-beam shadow, a
dead voxel).  Unmeasured space that reaches the edge of the box — the region
past the coverage, or a gap where the coverage edge meets a box face — stays
masked: nothing measured lies beyond it, so any value there would be
invented, and the ΔPDF reads it as zero, which its window tapers.
Generic image inpainting (total variation, symmetry copies) was removed: it has
no model of diffuse scattering — TV assumes a piecewise-constant image and
leaves staircase artefacts — and every symmetry copy of a punched Bragg node is
itself punched.
"""

from __future__ import annotations

import dataclasses
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal, cast

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage, sparse

from nebula3d.analysis.footprint import grid_steps
from nebula3d.core import HKLVolume, q_magnitude_from_axes
from nebula3d.run_policy import current_policy, units_in_order
from nebula3d.utils.counting import bincount
from nebula3d.utils.sorting import stable_argsort_small

if TYPE_CHECKING:
    from nebula3d.symmetry import GridSymmetry

BraggFillMethod = Literal["local", "q_shell", "laplace"]
UnmeasuredFill = Literal["enclosed", "all"]

_FACE_NEIGHBOURS = ndimage.generate_binary_structure(3, 1)

#: Most unknowns one ``method="laplace"`` solve holds.  Caps the solver's
#: working set (~200 B per unknown, so ≲0.4 GB) however many voxels are masked,
#: which keeps the browser build inside its 4 GB WASM heap.  It is also the
#: largest single region the Laplace fill solves: a real Bragg punch plus its
#: gap band is ~10²–10⁵ voxels, so a connected region past this is an
#: unmeasured coverage gap, which gets the ``local`` shell-median fill instead.
#: The direct-beam fill applies the same cap to its region's bounding box.
LAPLACE_MAX_UNKNOWNS = 2_000_000


def backfill_bragg(
    vol: HKLVolume,
    method: BraggFillMethod = "laplace",
    local_radius: int = 2,
    local_min_count: int = 8,
    q_shell_step: float = 0.05,
    q_shell_min_count: int = 20,
    laplace_gap: int = 1,
    direct_beam_fill: bool = True,
    direct_beam_q_gap: float = 0.05,
    direct_beam_q_width: float = 0.15,
    laplace_max_unknowns: int = LAPLACE_MAX_UNKNOWNS,
    report: Callable[[str], None] | None = None,
    punched: NDArray[np.bool_] | None = None,
    unmeasured: UnmeasuredFill = "enclosed",
    symmetry: GridSymmetry | None = None,
) -> HKLVolume:
    """Fill Bragg-punched voxels in *vol*.

    ``method="local"`` fills each connected punched region with the median of
    nearby valid voxels in a dilated shell around that region — the diffuse
    level right next to that Bragg peak.  It is robust to Bragg tails that leak
    past the punch edge, but the fill is flat, so it leaves a small step at the
    hole edge, and a merged hole gets a single value.

    ``method="laplace"`` (default) fills the holes with the harmonic interpolant of the
    surrounding valid data (discrete Laplace equation, 6-neighbour stencil —
    the Laplace fill of NXRefine's punch-and-fill).  The fill follows the local
    diffuse gradient smoothly into the hole.  Because it honours its boundary
    exactly, Bragg tails just outside the punch would pull it up, so the
    boundary values are taken ``laplace_gap`` voxels *outside* the punch: that
    band is solved together with the hole and written too.  Its measured values
    hold the tail the boundary skips; kept, they would ring a fill that never
    saw them, so every bright node would show a rim brighter than its fill.
    The fill meets measured data only at its boundary, with no step.  The
    holes are solved in batches of at most ``laplace_max_unknowns`` unknowns,
    so memory stays bounded; a single masked region larger than that (an
    unmeasured coverage gap, not a Bragg punch) gets the ``local`` fill
    instead.

    ``method="q_shell"`` fills ordinary Bragg components from the robust radial
    background level at the same ``|Q|`` as each punched voxel.  Kept for
    comparison only: a whole-shell median ignores the diffuse structure at the
    lattice nodes, and that node-periodic bias Fourier-transforms into spurious
    ΔPDF features at the lattice vectors (see the module docstring).
    Components whose ``|Q|`` bins are too sparsely sampled fall back to the
    local-shell median.

    A negative halo can bias a local estimate beside the **direct beam**.
    All three methods fill the origin hole and a band of measured voxels
    from the median of an outer ``|Q|`` shell.  The band extends
    ``direct_beam_q_gap`` in Q from the hole and includes at least the next
    voxel across each face.  If the shell has too few samples, the selected
    method handles the hole.

    Parameters
    ----------
    vol:
        Volume after Bragg punching (``vol.mask`` marks valid voxels).
    method:
        ``"laplace"`` (default), ``"local"`` or ``"q_shell"``.
    local_radius:
        Number of binary-dilation iterations used to form the local shell around
        each punched component.
    local_min_count:
        Minimum valid shell voxels required before using the local shell median.
        Components with fewer fall back to the global valid-data median.
    q_shell_step:
        Radial ``|Q|`` bin width (Å⁻¹) for ``method="q_shell"``.
    q_shell_min_count:
        Minimum valid samples in a radial bin before it can be used for
        ``method="q_shell"``.
    laplace_gap:
        For ``method="laplace"``: how many voxels outside an ordinary
        punch the Dirichlet boundary sits (default 1); the fill replaces the voxels in
        between too.  0 uses the voxels adjacent to the hole and changes only
        the punched ones — best when the punch fully clears the Bragg tails.
    direct_beam_fill:
        If True (default), fill the origin hole and its band from the
        ``|Q|``-just-outside diffuse background instead of the generic dilated shell.
    direct_beam_q_gap:
        Distance in Q from any hole voxel to include in the band (default
        0.05 Å⁻¹), with at least the next voxel across each face.  The
        sampling shell starts this distance beyond the hole's largest ``|Q|``.
    direct_beam_q_width:
        Å⁻¹ thickness of the ``|Q|`` shell sampled for the direct-beam fill.
    laplace_max_unknowns:
        For ``method="laplace"``: most unknowns per CG solve, and the largest
        connected region Laplace-filled (see :data:`LAPLACE_MAX_UNKNOWNS`).
    report:
        Receives notes about the fill (oversized regions, CG not converging)
        and the number of measured voxels replaced beside the direct beam.
        When it is None, only problems raise a ``RuntimeWarning``.
    punched:
        For ``local``, ``q_shell`` and ``laplace``: the voxels the Bragg punch
        removed (the punch stage records them).  Each punched hole is then
        filled only from the measured voxels around it, and unmeasured coverage
        (masked but not punched) is filled afterwards, separately, with its
        local shell median.  ``None``: every masked voxel is a hole, so a hole
        that touches unmeasured coverage merges with it and the whole region
        gets one fill value — on a volume with large coverage gaps, most of
        the punched voxels.
    symmetry:
        The Laue symmetry used to symmetrise the data.  The direct-beam
        band and the Laplace gap band include all symmetry equivalents
        (:meth:`GridSymmetry.orbit_any`).  A hexagonal rotation can map
        a face neighbour to a diagonal.
    unmeasured:
        Which never-measured voxels (masked, not punched) are filled.
        ``"enclosed"`` (default): only those enclosed by measured data — the
        direct-beam shadow, dead voxels — i.e. in a region of unmeasured
        voxels (26-connected) that does not reach a face of the box.  The
        regions that do reach one (the space past the coverage, a gap where
        the coverage edge meets a box face) stay masked, with their data
        unchanged: no measured data lie beyond them, so a fill would be
        extrapolation.  ``"all"``: fill them too, with their local shell
        median — the behaviour before 2026-10, kept for comparison.  Without
        *punched* every masked voxel counts as unmeasured, so a hole that
        touches an open region is part of it and stays masked too.

    Returns
    -------
    HKLVolume with the holes filled and ``mask`` True on every voxel except
    the unmeasured ones left masked (none with ``unmeasured="all"``).
    """
    if unmeasured not in ("enclosed", "all"):
        raise ValueError(
            f"Unknown unmeasured={unmeasured!r}; choose 'enclosed' or 'all'")
    exterior: NDArray[np.bool_] | None = None
    if unmeasured == "enclosed":
        exterior = _open_unmeasured(vol, punched)
        n_open = int(np.count_nonzero(exterior))
        if not n_open:
            exterior = None  # nothing open: no volume-sized mask through the fill
        elif report is not None:
            report(f"{n_open:,} unmeasured voxels reach the edge of the box "
                   f"(outside the measured support): left masked, not filled")
    if method == "laplace":
        return _laplace_fill(
            vol, gap=laplace_gap, direct_beam_fill=direct_beam_fill,
            db_q_gap=direct_beam_q_gap, db_q_width=direct_beam_q_width,
            db_min_count=local_min_count, local_radius=local_radius,
            max_unknowns=laplace_max_unknowns, report=report, punched=punched,
            exterior=exterior, symmetry=symmetry,
        )
    if method in {"local", "q_shell"}:
        return _local_background_fill(
            vol, radius=local_radius, min_count=local_min_count,
            q_shell_fill=(method == "q_shell"), q_shell_step=q_shell_step,
            q_shell_min_count=q_shell_min_count,
            direct_beam_fill=direct_beam_fill,
            db_q_gap=direct_beam_q_gap, db_q_width=direct_beam_q_width,
            punched=punched, exterior=exterior, report=report, symmetry=symmetry,
        )
    raise ValueError(
        f"Unknown backfill method {method!r}; choose 'local', 'laplace' or 'q_shell'")


def _open_unmeasured(
    vol: HKLVolume, punched: NDArray[np.bool_] | None,
) -> NDArray[np.bool_]:
    """The unmeasured voxels in regions that reach a face of the box.

    Unmeasured = masked and not punched (every masked voxel without
    *punched*).  Its 26-connected regions that touch a face are open: the
    coverage ends there, not the box.  A region enclosed by measured (or
    punched) voxels is a hole in the support and is filled like a punch.
    """
    unmeasured = ~vol.mask
    if punched is not None:
        unmeasured &= ~punched
    if not unmeasured.any():
        return unmeasured
    labels, n = ndimage.label(unmeasured, structure=np.ones((3, 3, 3), dtype=bool))
    del unmeasured
    is_open = np.zeros(n + 1, dtype=bool)
    for axis in range(3):
        for end in (0, labels.shape[axis] - 1):
            is_open[np.take(labels, end, axis=axis)] = True
    is_open[0] = False
    out = np.empty(vol.shape, dtype=bool)
    # Plane by plane: the lookup casts its index to intp, which for the whole
    # int32 label volume would be an 8 B/voxel temporary.
    for i in range(out.shape[0]):
        out[i] = is_open[labels[i]]
    return out


def _local_background_fill(
    vol: HKLVolume,
    radius: int = 2,
    min_count: int = 8,
    q_shell_fill: bool = False,
    q_shell_step: float = 0.05,
    q_shell_min_count: int = 20,
    direct_beam_fill: bool = True,
    db_q_gap: float = 0.05,
    db_q_width: float = 0.15,
    punched: NDArray[np.bool_] | None = None,
    exterior: NDArray[np.bool_] | None = None,
    report: Callable[[str], None] | None = None,
    symmetry: GridSymmetry | None = None,
) -> HKLVolume:
    """Fill each punched connected component from its local valid shell.

    *exterior*: unmeasured voxels to leave masked (see :func:`_open_unmeasured`).
    """
    holes = ~vol.mask  # whatever is stored under the mask: zero, the peak, NaN
    if exterior is not None:
        holes &= ~exterior
    if not holes.any():
        return dataclasses.replace(vol, mask=_out_mask(vol, exterior))

    valid = vol.mask & np.isfinite(vol.data)
    # Fill-value statistics in float64 regardless of storage precision
    # (astype is a no-op on float64 input).
    global_vals = vol.data[valid].astype(np.float64, copy=False)
    n_valid = global_vals.size
    global_fill = float(np.median(global_vals)) if n_valid else 0.0
    del global_vals  # compressed copy of most of the volume
    global_sigma = (float(np.median(vol.sigma[valid].astype(np.float64,
                                                            copy=False)))
                    if n_valid else 1.0)
    q_lookup = (
        _radial_background_lookup(vol, valid, q_step=q_shell_step,
                                  min_count=q_shell_min_count)
        if q_shell_fill else None
    )
    # Copy for the fill AFTER building the |Q| lookup: the lookup transiently
    # needs several volume-sized arrays, and allocating the output copies
    # first would stack the two peaks.
    data = vol.data.copy()
    sigma = vol.sigma.copy()

    # Remove the direct beam from the holes still to fill.
    if direct_beam_fill:
        holes &= ~_fill_direct_beam(
            vol, data, sigma, holes, valid, global_sigma,
            q_gap=db_q_gap, q_width=db_q_width, min_count=min_count,
            exterior=exterior, report=report, symmetry=symmetry,
        )

    # With the punch record, punched holes and unmeasured coverage are filled
    # as separate components: a hole never joins the coverage it touches.
    for part in ((holes,) if punched is None
                 else (holes & punched, holes & ~punched)):
        _shell_fill_components(
            data, sigma, part, valid, radius=radius,
            min_count=min_count, global_fill=global_fill,
            global_sigma=global_sigma, q_lookup=q_lookup,
        )
    return dataclasses.replace(vol, data=data, sigma=sigma,
                               mask=_out_mask(vol, exterior))


def _out_mask(vol: HKLVolume, exterior: NDArray[np.bool_] | None) -> NDArray[np.bool_]:
    """The filled volume's mask: everything but the unmeasured voxels left open."""
    return np.ones(vol.shape, dtype=bool) if exterior is None else ~exterior


def _shell_fill_components(
    data: NDArray,
    sigma: NDArray,
    targets: NDArray[np.bool_],
    valid: NDArray[np.bool_],
    *,
    radius: int,
    min_count: int,
    global_fill: float,
    global_sigma: float,
    q_lookup: _QShellLookup | None = None,
) -> None:
    """Fill each connected component of *targets* in place, from its valid shell.

    The ``local`` fill (and ``q_shell``'s per-component fallback): the median
    of the valid voxels in a ``radius``-voxel dilated shell around the
    component, or the global median when that shell is too sparse.
    """
    labels, _ = ndimage.label(targets, structure=np.ones((3, 3, 3), dtype=bool))
    objects = ndimage.find_objects(labels)
    structure = np.ones((3, 3, 3), dtype=bool)
    pad = max(int(radius) + 1, 1)

    for lbl, obj in enumerate(objects, start=1):
        if obj is None:
            continue
        slices = []
        for s, n in zip(obj, data.shape):
            slices.append(slice(max(0, s.start - pad), min(n, s.stop + pad)))
        region = cast(tuple[slice, slice, slice], tuple(slices))
        comp = labels[region] == lbl
        data_region = data[region]
        sigma_region = sigma[region]
        filled_by_q = False
        if q_lookup is not None:
            q_fill, q_sig = _q_shell_component_values(q_lookup, region, comp)
            if q_fill is not None and q_sig is not None:
                data_region[comp] = q_fill
                sigma_region[comp] = np.maximum(q_sig, global_sigma)
                filled_by_q = True
        if not filled_by_q:
            shell = ndimage.binary_dilation(
                comp, structure=structure, iterations=max(int(radius), 1)
            ) & ~comp
            shell_valid = shell & valid[region]
            if int(shell_valid.sum()) >= min_count:
                vals = data[region][shell_valid].astype(np.float64, copy=False)
                fill_val = float(np.median(vals))
                fill_sig = float(np.std(vals)) if vals.size > 1 else global_sigma
            else:
                fill_val = global_fill
                fill_sig = global_sigma

            data_region[comp] = fill_val
            sigma_region[comp] = max(fill_sig, global_sigma)
        data[region] = data_region
        sigma[region] = sigma_region


def _laplace_fill(
    vol: HKLVolume,
    gap: int = 1,
    direct_beam_fill: bool = True,
    db_q_gap: float = 0.05,
    db_q_width: float = 0.15,
    db_min_count: int = 8,
    local_radius: int = 2,
    max_unknowns: int = LAPLACE_MAX_UNKNOWNS,
    report: Callable[[str], None] | None = None,
    punched: NDArray[np.bool_] | None = None,
    exterior: NDArray[np.bool_] | None = None,
    symmetry: GridSymmetry | None = None,
) -> HKLVolume:
    """Fill every punched hole with the harmonic interpolant of its surroundings.

    Each unknown voxel satisfies ``deg·u_i − Σ u_j = Σ y_k`` over its
    in-volume 6-neighbours, where ``u_j`` are other unknowns and ``y_k`` known
    valid voxels (Dirichlet).  Neighbours that are neither (unmeasured voxels)
    are dropped from the stencil (Neumann).  Separate holes are independent
    blocks of this block-diagonal SPD system: whole blocks are packed into
    batches of at most ``max_unknowns`` unknowns, and each batch is solved by
    Jacobi-preconditioned CG.  The solver's memory is therefore bounded by the
    batch, not by how many voxels were punched.

    The batches are independent units
    (:func:`~nebula3d.run_policy.units_in_order`): a batch reads its own
    unknowns and the measured voxels around them, which no batch writes, and
    returns its fill, which the loop writes in the batches' order.  Natively
    they run on threads (:func:`_batch_threads`), each with a neighbour map
    of its own over its span of the volume, so the solver's memory is bounded
    by that many batches; with one
    thread (lean memory, so the browser, and ``NEBULA3D_THREADS=1``) in turn,
    on this thread.

    A single block larger than ``max_unknowns`` is not a Bragg punch but an
    unmeasured region (the loader zeroes and masks those, so they arrive here
    as holes); its holes get the ``local`` shell-median fill instead.  With
    *punched* the unknowns are the punched voxels and their gap band only:
    unmeasured coverage is a Neumann boundary of every hole it touches, and
    gets the ``local`` fill afterwards.  Voxels in *exterior* are never
    filled and stay masked (see :func:`_open_unmeasured`).
    """
    holes = ~vol.mask  # whatever is stored under the mask: zero, the peak, NaN
    if exterior is not None:
        holes &= ~exterior
    if not holes.any():
        return dataclasses.replace(vol, mask=_out_mask(vol, exterior))

    valid = vol.mask & np.isfinite(vol.data)
    global_vals = vol.data[valid].astype(np.float64, copy=False)
    global_fill = float(np.median(global_vals)) if global_vals.size else 0.0
    global_sigma = (float(np.median(vol.sigma[valid].astype(np.float64,
                                                            copy=False)))
                    if global_vals.size else 1.0)
    del global_vals
    data = vol.data.copy()
    sigma = vol.sigma.copy()

    resolved: NDArray[np.bool_] = np.zeros(vol.shape, dtype=bool)
    if direct_beam_fill:
        resolved = _fill_direct_beam(
            vol, data, sigma, holes, valid, global_sigma,
            q_gap=db_q_gap, q_width=db_q_width, min_count=db_min_count,
            exterior=exterior, report=report, symmetry=symmetry,
        )
    remaining = holes & ~resolved
    del holes
    coverage = None
    if punched is not None:
        coverage = remaining & ~punched
        remaining &= punched
    out_mask = _out_mask(vol, exterior)

    def fill_coverage() -> HKLVolume:
        if coverage is not None and coverage.any():
            _shell_fill_components(
                data, sigma, coverage, valid, radius=local_radius,
                min_count=db_min_count, global_fill=global_fill,
                global_sigma=global_sigma,
            )
        return dataclasses.replace(vol, data=data, sigma=sigma, mask=out_mask)

    if not remaining.any():
        return fill_coverage()

    # Unknowns = the holes plus a ``gap``-voxel band of valid data around them;
    # the band is solved (so the boundary sits past any Bragg tail) and
    # written, so the fill meets the kept data at its boundary.
    unknown = remaining.copy()
    if gap > 0:
        band = (ndimage.binary_dilation(remaining, structure=_FACE_NEIGHBOURS, iterations=int(gap))
                & valid & ~resolved)
        if symmetry is not None:
            band = symmetry.orbit_any(band) & valid & ~resolved
        unknown |= band
        del band
    known = (valid & ~unknown).reshape(-1)
    # The stencil's connected blocks are the 6-connected components of the
    # unknowns; labels come out in raster order of each block's first voxel.
    labels, n_comp = ndimage.label(unknown, structure=_FACE_NEIGHBOURS)
    del unknown
    idx = np.flatnonzero(labels)  # sorted → searchsorted neighbour lookup
    comp = labels.reshape(-1)[idx] - 1
    del labels
    sizes = bincount(comp, minlength=n_comp)

    oversized = sizes > max_unknowns
    if oversized.any():
        drop = oversized[comp]
        big = np.zeros(data.size, dtype=bool)
        big[idx[drop]] = True
        # Shrink the unknown lists before the shell fill: on a volume that is
        # mostly unmeasured coverage they are ~10 B/voxel, all of it dropped.
        keep = ~drop
        idx, comp = idx[keep], comp[keep]
        del drop, keep
        big = big.reshape(vol.shape) & remaining
        _shell_fill_components(
            data, sigma, big, valid, radius=local_radius,
            min_count=db_min_count, global_fill=global_fill,
            global_sigma=global_sigma,
        )
        what = ("" if punched is not None
                else " — unmeasured coverage, not Bragg punches")
        _note(report, (
            f"laplace backfill: {int(oversized.sum())} masked region(s) larger "
            f"than {max_unknowns:,} voxels ({int(big.sum()):,} voxels in "
            f"all{what}) filled with their local shell median instead"))
        del big
        sizes[oversized] = 0

    flat = data.reshape(-1)
    sigma_flat = sigma.reshape(-1)
    todo = remaining.reshape(-1)
    cum = np.cumsum(sizes)
    all_converged = True
    # The batches: whole blocks greedily packed in label order, each the range
    # of block ids [lo, hi). A range of oversized blocks alone (their sizes
    # are 0 now) has no unknowns: it is no batch.
    ranges: list[tuple[int, int]] = []
    lo = 0
    while lo < n_comp:
        base = int(cum[lo - 1]) if lo else 0
        hi = max(int(np.searchsorted(cum, base + max_unknowns, side="right")),
                 lo + 1)
        if int(cum[hi - 1]) > base:
            ranges.append((lo, hi))
        lo = hi
    # Each batch is a unit of its own (run_policy.units_in_order): it reads its
    # unknowns and the measured voxels next to them (`known`, which no batch
    # writes; an unknown's unknown neighbours are in its block, so in its
    # batch), and the loop writes its fill, in the batches' order. Natively,
    # each voxel's position among its batch's unknowns is read from a map (4 B
    # a voxel, -1 off the batch) instead of searched for: the same positions,
    # so the same system. Lean memory (the browser) searches. On one thread the
    # batches take turns with one map of the volume; on threads each batch's
    # solve makes its own, over the span of flat indices its neighbours lie in
    # (about a batch's share of the volume, since blocks are labelled in scan
    # order), so no map is shared.
    threads = _batch_threads(len(ranges))
    mapped = not current_policy().lean_memory and max_unknowns <= np.iinfo(np.int32).max
    shared = np.full(flat.size, -1, dtype=np.int32) if mapped and threads == 1 else None

    def solve_batch(block_ids: tuple[int, int]) -> _SolvedBatch:
        """The batch of blocks ``lo`` to ``hi``: its unknowns and their solve
        (:func:`_laplace_solve_batch`). Reads the unknowns' lists, `known`
        and `flat` at its measured voxels; on one thread it sets its
        positions in the shared map and clears them after, else it writes
        nothing (its solve makes a map of its own)."""
        lo, hi = block_ids
        sel = (comp >= lo) & (comp < hi)
        b_idx = idx[sel]
        b_comp = comp[sel]
        del sel
        if shared is not None:
            shared[b_idx] = np.arange(b_idx.size, dtype=np.int32)
        if mapped and shared is None:  # on threads: the solve makes its own map
            u, u_sig, solved, converged = _laplace_solve_batch(
                b_idx, b_comp, flat, known, vol.shape, global_fill, own_map=True)
        else:
            u, u_sig, solved, converged = _laplace_solve_batch(
                b_idx, b_comp, flat, known, vol.shape, global_fill, shared)
        if shared is not None:
            shared[b_idx] = -1  # the map holds one batch at a time
        return b_idx, u, u_sig, solved, converged

    with units_in_order(solve_batch, ranges, threads) as done:
        for _block_ids, batch in done:
            b_idx, u, u_sig, solved, converged = batch
            all_converged &= converged
            # A hole with no measured boundary gets the global median, which must
            # not overwrite the measured band around it.
            write = todo[b_idx] | solved
            flat[b_idx[write]] = u[write]
            sigma_flat[b_idx[write]] = np.maximum(u_sig[write], global_sigma)
            del batch, b_idx, u, u_sig, solved, write  # before the next batch's
    shared = None  # the map goes before the coverage fill
    if not all_converged:
        _note(report, "laplace backfill: CG did not reach tolerance")
    return fill_coverage()


#: A batch of :func:`_laplace_fill` with its solve: its unknowns (sorted flat
#: indices), then what :func:`_laplace_solve_batch` returns for them.
_SolvedBatch = tuple[NDArray[np.intp], NDArray[np.float64], NDArray[np.float64],
                     NDArray[np.bool_], bool]


def _span_map(idx: NDArray[np.intp], reach: int, size: int) -> tuple[NDArray[np.int32], int]:
    """A batch's own neighbour map: for the flat indices from ``idx[0] - reach``
    to ``idx[-1] + reach`` (within ``0`` and *size*), the position of each of
    *idx* (sorted) among them, -1 at every other one; and the first of those
    indices, which the map's index 0 stands for.  Every neighbour a batch's
    search reaches is in that span, when *reach* is the largest stride."""
    start = max(int(idx[0]) - reach, 0)
    stop = min(int(idx[-1]) + reach + 1, size)
    where = np.full(stop - start, -1, dtype=np.int32)
    where[idx - start] = np.arange(idx.size, dtype=np.int32)
    return where, start


def _batch_threads(n_batches: int) -> int:
    """Threads for the Laplace fill's ``n_batches`` batches
    (:func:`_laplace_fill`), as the run policy gives a routine of that many
    units: one in lean memory (the browser, whose Pyodide has none) and with
    ``NEBULA3D_THREADS=1`` (the serial loop), else up to ``NEBULA3D_THREADS``
    (default 8) and the CPUs
    (:meth:`~nebula3d.run_policy.RunPolicy.threads_for`)."""
    return current_policy().threads_for(n_batches)


def _laplace_solve_batch(
    idx: NDArray[np.intp],
    comp: NDArray[np.integer],
    flat: NDArray,
    known: NDArray[np.bool_],
    shape: tuple[int, ...],
    global_fill: float,
    where: NDArray[np.int32] | None = None,
    *,
    own_map: bool = False,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.bool_], bool]:
    """Solve the Laplace blocks of one batch.

    Returns ``(u, sigma, solved, converged)``; ``solved`` is False in blocks
    with no measured neighbour, whose ``u`` is *global_fill*.  *idx* are the
    batch's unknowns as sorted flat indices and *comp* their block ids — whole
    blocks only, so every unknown neighbour is in the batch.  *where*, if
    given, maps each flat index to its position in *idx* and every other one
    to -1; with *own_map* the batch makes such a map itself, over the span of
    flat indices its neighbours lie in (:func:`_span_map`), and frees it once
    the neighbours are found, before the solve; with neither, each
    neighbour's position is searched for in *idx*.  The positions, so the
    system, are the same either way.
    """
    m = idx.size
    itype = np.int32 if 7 * m < np.iinfo(np.int32).max else np.int64
    # flat index = h·(nk·nl) + k·nl + l; the coordinate along an axis is
    # (index // stride) mod n
    strides = (shape[1] * shape[2], shape[2], 1)
    start = 0  # the flat index the map's first element stands for
    if own_map:
        where, start = _span_map(idx, strides[0], flat.size)
    deg = np.zeros(m)
    rhs = np.zeros(m)
    rhs_sq = np.zeros(m)
    n_links = np.zeros(m)
    # nbr[axis, side]: batch position of the unknown neighbour, -1 if none.
    nbr = np.full((3, 2, m), -1, dtype=itype)
    for axis in range(3):
        coord = (idx // strides[axis]) % shape[axis]
        for side, step in enumerate((-1, 1)):
            inside = coord > 0 if step < 0 else coord < shape[axis] - 1
            src = np.flatnonzero(inside)
            nb = idx[src] + step * strides[axis]
            if where is None:
                pos = np.minimum(np.searchsorted(idx, nb), m - 1)
                is_u = idx[pos] == nb
            else:  # the same positions where nb is an unknown, -1 elsewhere
                pos = where[nb - start] if start else where[nb]
                is_u = pos >= 0
            is_k = ~is_u & known[nb]
            # row i of the system deg_i·u_i − Σ u_j = Σ y_k: deg_i counts the unknown (u_j)
            # and the known (y_k) 6-neighbours of voxel i, rhs_i = Σ y_k; Σ y_k² and the
            # number of known links give the boundary's spread below
            y = flat[nb[is_k]].astype(np.float64, copy=False)
            # each src appears once per direction, so fancy += is exact
            deg[src[is_u | is_k]] += 1.0
            ks = src[is_k]
            rhs[ks] += y
            rhs_sq[ks] += y * y
            n_links[ks] += 1.0
            nbr[axis, side, src[is_u]] = pos[is_u]
        del coord
    # Before the solve: the last direction's lists, and the map (freed here
    # when it is the batch's own: this is its only reference).
    del inside, src, nb, pos, is_u, is_k, y, ks, where

    # Per connected hole: the Dirichlet data's mean seeds CG, its spread sets
    # sigma.  A hole with no measured neighbour at all ("orphan", e.g. walled
    # in by unmeasured voxels) has a singular block — give it the global median.
    lc = comp - comp.min()  # a batch holds a contiguous range of block ids
    k = int(lc.max()) + 1
    c_links = bincount(lc, weights=n_links, minlength=k)
    c_n = np.maximum(c_links, 1.0)
    # per block, over its links to known neighbours: mean = Σy / n,
    # variance = Σy² / n − mean², σ = √variance
    c_mean = bincount(lc, weights=rhs, minlength=k) / c_n
    c_var = bincount(lc, weights=rhs_sq, minlength=k) / c_n - c_mean ** 2
    c_sig = np.sqrt(np.maximum(c_var, 0.0))
    del rhs_sq, n_links
    solvable = c_links[lc] > 0

    # Laplacian as CSR, built in place (no COO / adjacency intermediates).
    # Entries go in ascending column order — neighbours at −stride₀, −stride₁,
    # −1, the diagonal, then +1, +stride₁, +stride₀ — the canonical layout.
    has = nbr >= 0
    indptr: NDArray[np.signedinteger] = np.zeros(m + 1, dtype=itype)
    np.cumsum(has.sum(axis=(0, 1), dtype=itype) + 1, out=indptr[1:])
    indices = np.empty(int(indptr[-1]), dtype=itype)
    vals = np.empty(indices.size)
    head = indptr[:-1].copy()  # next free slot of each row
    for slot in ((0, 0), (1, 0), (2, 0), None, (2, 1), (1, 1), (0, 1)):
        if slot is None:
            indices[head] = np.arange(m, dtype=itype)
            vals[head] = deg
            head += 1
            continue
        rows = np.flatnonzero(has[slot])
        at = head[rows]
        indices[at] = nbr[slot][rows]
        vals[at] = -1.0
        head[rows] += 1
    del has, nbr, head
    lap = sparse.csr_matrix((vals, indices, indptr), shape=(m, m))

    u = np.full(m, global_fill)
    converged = True
    if not solvable.all():  # rare — skip the sub-matrix copies otherwise
        lap = lap[solvable][:, solvable]
    if solvable.any():
        # Jacobi preconditioner M⁻¹ = diag(1 / deg); CG starts from each block's boundary mean
        u[solvable], converged = _pcg(lap, rhs[solvable], c_mean[lc[solvable]],
                                      1.0 / deg[solvable])
    return u, c_sig[lc], solvable, converged


def _note(report: Callable[[str], None] | None, message: str) -> None:
    """Send a backfill note to *report* (the pipeline log), else warn."""
    if report is not None:
        report(message)
    else:
        warnings.warn(message, RuntimeWarning, stacklevel=3)


def _pcg(
    a: sparse.csr_matrix,
    b: NDArray[np.float64],
    x0: NDArray[np.float64],
    dinv: NDArray[np.float64],
    rtol: float = 1e-10,
    maxiter: int = 10_000,
) -> tuple[NDArray[np.float64], bool]:
    """Jacobi-preconditioned conjugate gradient for the SPD Laplace system.

    Hand-rolled rather than ``scipy.sparse.linalg.cg`` because that function's
    tolerance keyword changed (``tol`` → ``rtol``) inside our scipy>=1.10 range.
    """
    x = x0.copy()
    # preconditioned CG for A·x = b, M⁻¹ = diag(dinv): r = b − A·x, z = M⁻¹·r, p = z;
    # each step α = rᵀz / pᵀA·p, x += α·p, r −= α·A·p, z = M⁻¹·r,
    # β = rᵀz (new) / rᵀz (old), p = z + β·p; stops when |r| ≤ rtol·|b|
    r = b - a @ x
    z = dinv * r
    p = z.copy()
    rz = float(r @ z)
    tol = rtol * (float(np.linalg.norm(b)) or 1.0)
    for _ in range(maxiter):
        if float(np.linalg.norm(r)) <= tol:
            return x, True
        ap = a @ p
        alpha = rz / float(p @ ap)
        x += alpha * p
        r -= alpha * ap
        z = dinv * r
        rz_new = float(r @ z)
        p = z + (rz_new / rz) * p
        rz = rz_new
    return x, float(np.linalg.norm(r)) <= tol


@dataclasses.dataclass(frozen=True)
class _QShellLookup:
    """Precomputed robust radial background used by ``method="q_shell"``.

    Holds only the (int32) shell index per voxel plus the tiny per-shell
    tables — not the full-volume float64 |Q| array, which is transient in
    :func:`_radial_background_lookup`.
    """

    bin_idx: NDArray[np.int32]
    levels: NDArray[np.float64]
    sigmas: NDArray[np.float64]
    counts: NDArray[np.int_]


def _radial_background_lookup(
    vol: HKLVolume,
    valid: NDArray[np.bool_],
    q_step: float,
    min_count: int,
) -> _QShellLookup:
    """Build per-|Q| robust background levels from currently valid voxels."""
    q = vol.q_magnitude()
    if not valid.any():
        zeros = np.zeros(1, dtype=float)
        return _QShellLookup(
            bin_idx=np.zeros(vol.shape, dtype=np.int32),
            levels=zeros,
            sigmas=zeros,
            counts=np.zeros(1, dtype=int),
        )
    qs = max(float(q_step), 1e-12)
    qv = q[valid]
    edges = np.arange(float(qv.min()), float(qv.max()) + qs, qs)
    del qv  # only its range was needed
    nb = max(len(edges) - 1, 1)
    # int32 indices: the shell count is tiny, and the full-volume index array
    # is half the size of numpy's default int64.
    bin_idx = np.clip(np.digitize(q, edges) - 1, 0, nb - 1).astype(
        np.int32, copy=False)
    del q  # full-volume float64 no longer needed

    # Sorted-segment scan with prompt frees: the flattened arrays cover most of
    # the volume each, so dropping each one as soon as it is consumed keeps the
    # peak at ~2 simultaneous copies instead of 5.
    flat_b = bin_idx[valid]
    # np.argsort(flat_b, kind="stable"): natively by radix (the same order);
    # low-memory mode (the browser) keeps numpy's sort, whose scratch is smaller
    order = (np.argsort(flat_b, kind="stable") if current_policy().lean_memory
             else stable_argsort_small(flat_b))
    sb = flat_b[order]
    del flat_b
    si = vol.data[valid][order]
    del order
    bounds = np.searchsorted(sb, np.arange(nb + 1))
    del sb
    levels = np.full(nb, np.nan)
    sigmas = np.full(nb, np.nan)
    counts = np.zeros(nb, dtype=int)
    for b in range(nb):
        # Shell statistics in float64 regardless of storage precision
        # (astype is a no-op on float64 input).
        seg = si[bounds[b]:bounds[b + 1]].astype(np.float64, copy=False)
        counts[b] = int(seg.size)
        if seg.size < min_count:
            continue
        levels[b] = float(np.median(seg))
        sigmas[b] = float(np.std(seg)) if seg.size > 1 else 0.0
    return _QShellLookup(bin_idx=bin_idx, levels=levels, sigmas=sigmas, counts=counts)


def _q_shell_component_values(
    lookup: _QShellLookup,
    region: tuple[slice, slice, slice],
    comp: NDArray[np.bool_],
) -> tuple[NDArray[np.float64] | None, NDArray[np.float64] | None]:
    """Return per-voxel radial background values for a punched component."""
    bins = lookup.bin_idx[region][comp]
    if bins.size == 0:
        return None, None
    vals = lookup.levels[bins]
    sig = lookup.sigmas[bins]
    if np.isfinite(vals).sum() < bins.size:
        return None, None
    sig = np.where(np.isfinite(sig), sig, 0.0)
    return vals.astype(float, copy=False), sig.astype(float, copy=False)


def _fill_direct_beam(
    vol: HKLVolume,
    data: NDArray,
    sigma: NDArray,
    holes: NDArray[np.bool_],
    valid: NDArray[np.bool_],
    global_sigma: float,
    q_gap: float,
    q_width: float,
    min_count: int,
    exterior: NDArray[np.bool_] | None = None,
    report: Callable[[str], None] | None = None,
    symmetry: GridSymmetry | None = None,
) -> NDArray[np.bool_]:
    """Fill the origin (direct-beam) region from the |Q|-just-outside background.

    The beam region is the origin-connected blob of *punched holes* **and**
    *originally-unmeasured* voxels (the direct beam casts a detector shadow at
    |Q|≈0 that reads as unmeasured, not as a punched hole).  Both are filled so
    the centre is not left as a pit.  The blob is capped at the first ``|Q|`` gap
    after the step from zero, so a punch that bridges toward a low-|Q| Bragg
    node (e.g. ``(0,0,2)``) does not drag that node into the beam region.  The fill
    value is the median diffuse level in a thin shell just outside that ``|Q|`` edge.
    Measured voxels within ``q_gap`` in Q and at least the next voxel across
    each face take the same value, as do their symmetry equivalents.

    Returns a boolean mask of the voxels resolved here (empty if no direct-beam
    region is found, the region is too large to be a beam, or no clean outside
    shell is available — the caller's generic per-component fill then handles
    those holes instead).  Voxels in *exterior* (unmeasured space open to the
    box edge) are never part of the beam region: a shadow that reaches the box
    edge is not enclosed by data, so it stays unfilled.
    """
    resolved = np.zeros(vol.shape, dtype=bool)
    nh, nk, nl = vol.shape

    ih = int(np.argmin(np.abs(vol.h_axis)))
    ik = int(np.argmin(np.abs(vol.k_axis)))
    il = int(np.argmin(np.abs(vol.l_axis)))

    # The direct beam is punched holes ∪ the unmeasured detector shadow at |Q|≈0.
    labels, _ = ndimage.label(holes, structure=np.ones((3, 3, 3), dtype=bool))
    lbl = int(labels[ih, ik, il])
    if lbl == 0:
        box = (slice(max(0, ih - 2), min(nh, ih + 3)),
               slice(max(0, ik - 2), min(nk, ik + 3)),
               slice(max(0, il - 2), min(nl, il + 3)))
        nz = labels[box][labels[box] > 0]
        if nz.size == 0:
            return resolved  # no direct-beam region → generic fill handles all
        lbl = int(bincount(nz).argmax())

    obj = ndimage.find_objects(labels, max_label=lbl)[lbl - 1]
    if obj is None:
        return resolved
    # A direct beam is compact (~10³ voxels, a few-thousand-voxel box on real
    # data).  An origin blob whose box is past the cap is unmeasured coverage
    # that reaches the origin (e.g. a TOPAZ cube, ~70 % unmeasured): no beam
    # fill — the generic fill takes it — and no volume-sized |Q| work on a box
    # that spans the whole volume, which overflowed the browser's WASM heap.
    if np.prod([s.stop - s.start for s in obj]) > LAPLACE_MAX_UNKNOWNS:
        return resolved
    pad = 6  # room for the outside |Q| shell beyond the beam edge
    region = cast(
        tuple[slice, slice, slice],
        tuple(slice(max(0, s.start - pad), min(n, s.stop + pad)) for s, n in zip(obj, vol.shape)),
    )

    comp_box = labels[region] == lbl
    del labels
    q_box = _q_in_region(vol, region)

    # Outer |Q| edge of the beam = the first gap in the component's sorted |Q|.
    # Everything past that gap (a bridged Bragg node) is excluded from the beam.
    # The gap threshold adapts to the local |Q| sampling so it is not fooled by
    # the coarse spacing of a sparsely-sampled grid.
    qc = np.sort(q_box[comp_box])
    q_beam = float(qc[-1])
    if qc.size > 1:
        dqs = np.diff(qc)
        pos = dqs[dqs > 1e-9]
        step = float(np.median(pos)) if pos.size else 0.0
        # a gap: a jump in the sorted |Q| larger than max(q_gap, 5 × the median
        # non-zero spacing) (Å⁻¹).  The step from zero is never a gap.
        brk = np.where((dqs > max(q_gap, 5.0 * step)) & (qc[:-1] > 1e-9))[0]
        if brk.size:
            q_beam = float(qc[brk[0]])
    # Start with the actual beam footprint — the connected punched holes plus the
    # unmeasured central shadow they enclose — capped at the |Q| gap.
    # ``binary_fill_holes`` adds the enclosed interior (the central detector
    # shadow, which ``punch_only`` flips to a "valid" 0 so it is neither a hole nor
    # in the component); capping by ``q_beam`` drops a bridged Bragg node.
    # NB: do NOT fill the whole |Q| ball ``q_box <= q_beam`` — the lattice is very
    # anisotropic, so a ball isotropic in Å⁻¹ bleeds many rlu along the fine axis
    # and across H into the origin column of neighbouring planes (e.g. the H=0.333
    # diffuse).  The component is confined to small |H| (~0.15 rlu punch).
    # The measured band must follow that footprint even on its short sides.
    solid_box = ndimage.binary_fill_holes(comp_box) & (q_box <= q_beam)
    if exterior is not None:
        # fill_holes judges enclosure inside this box only, and 6-connected
        solid_box &= ~exterior[region]

    valid_box = valid[region]
    # the sampling shell: q_beam + q_gap < |Q| ≤ q_beam + q_gap + q_width (Å⁻¹)
    shell = valid_box & (q_box > q_beam + q_gap) & (q_box <= q_beam + q_gap + q_width)
    if int(shell.sum()) < min_count:
        return resolved  # no clean outside shell → fall back to generic fill

    vals = data[region][shell].astype(np.float64, copy=False)
    fill_val = float(np.median(vals))
    fill_sig = float(np.std(vals)) if vals.size > 1 else global_sigma

    resolved[region] = solid_box
    # A nearby punch gets its usual fill. Only a hole enclosing the origin gets a band.
    if resolved[ih, ik, il]:
        # A fine axis can need more room than the shell.  Each row of the
        # inverse maps a Q displacement to a voxel offset along that axis.
        matrix = vol.ub_matrix * grid_steps(vol)
        reach = (q_gap + 1e-9) * np.linalg.norm(np.linalg.inv(matrix), axis=1)
        radii = np.clip(reach, 1, vol.shape).astype(int)
        dh, dk, dl = (np.arange(-r, r + 1, dtype=float) for r in radii)
        footprint = q_magnitude_from_axes(dh, dk, dl, matrix) <= q_gap + 1e-9
        # Include at least the next voxel across each face, even on a coarse axis.
        centre = tuple(slice(r - 1, r + 2) for r in radii)
        footprint[centre] |= _FACE_NEIGHBOURS
        window = tuple(slice(max(0, s.start - r), min(n, s.stop + r))
                       for s, r, n in zip(obj, radii, vol.shape))
        resolved[window] |= ndimage.binary_dilation(resolved[window], footprint) & valid[window]
        if symmetry is not None:
            resolved |= symmetry.orbit_any(resolved) & valid
        if report is not None:
            report(f"direct beam: filled the hole and {valid[resolved].sum():,} measured voxels "
                   f"from the outer shell (within {q_gap:g} 1/A in Q, at least the next voxel)")

    data[resolved] = fill_val
    sigma[resolved] = max(fill_sig, global_sigma)
    return resolved


def _q_in_region(vol: HKLVolume, region: tuple[slice, slice, slice]) -> NDArray:
    """|Q| (Å⁻¹) for a sub-box, built from the axes (cheap — no full-grid pass)."""
    return q_magnitude_from_axes(
        vol.h_axis[region[0]], vol.k_axis[region[1]], vol.l_axis[region[2]],
        vol.ub_matrix,
    )
