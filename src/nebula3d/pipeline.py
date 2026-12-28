# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Library pipeline orchestration: raw .nxs/HKL volume → 3D-ΔPDF.

This is the in-process, testable home for the six-stage workflow that
``examples/run_pipeline.py`` previously drove by shelling out to per-stage example
scripts with environment-variable parameters, and the optional stage 0 before
it.  Each stage here calls the existing library primitives directly:

    0. symmetry_average → :func:`~nebula3d.symmetry.symmetry_average` (optional,
                  off by default: averages an unsymmetrized volume over its
                  Laue class, by the NeXus Viewer's rules)
    1. rings    → :class:`~nebula3d.preprocessing.PatchedRadialRingModel`
                  (+ :func:`~nebula3d.preprocessing.confirm_ring_shells_across_h`)
    2. punch    → :class:`~nebula3d.analysis.BraggRemover`
    3. backfill → :func:`~nebula3d.analysis.backfill_bragg`
    4. flatten  → :func:`~nebula3d.preprocessing.flatten_radial_background`
    5. pdf      → :func:`~nebula3d.analysis.compute_delta_pdf`
    6. pdf_check → :func:`pdf_consistency_check`

:func:`run_pipeline` chains the stages with the same on-disk file naming as the
original script, and reports progress through an optional callback so a server
(or CLI) can stream it.  It resumes from the outputs on disk: each output records
what it was made from (its input, the edge trim, the symmetry and its stage's
settings), and an output whose record no longer matches the run is made again,
with every output after it (:func:`resume_plan`).  Stage parameter defaults
mirror the validated ``cc_on`` presets.

The heavy diffraction maths is **not** reimplemented here — only the orchestration
and the per-stage glue (build the model/params, call it, write the output).
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import functools
import json
import os
import sys
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeAlias, cast, get_args

import numpy as np

import nebula3d
from nebula3d._ringplane import (
    _SLICE_CONFIGS,
    RingParams,
    RingWorkerContext,
    _assign_plane,
    _build_ring_model,
    _PlaneResult,
    _process_ring_plane,
    _SliceConfig,
    _take_plane,
)
from nebula3d.analysis import (
    BraggRemover,
    DeltaPDF,
    backfill_bragg,
    compute_delta_pdf,
    invert_delta_pdf,
)
from nebula3d.analysis.bragg import (
    _WIDTH_REFERENCE_MIN,
    Detection,
    PunchLog,
    axis_sigmas,
)
from nebula3d.analysis.delta_pdf import (
    Window,
    WindowShape,
    _q_max_from_axes,
    move_axes,
    real_space_radius,
    too_large_to_shape,
    unequal_axes_window_note,
)
from nebula3d.analysis.footprint import RESOLUTION_RADII_Q, Footprints
from nebula3d.analysis.regrid_noise import ESTIMATED, PROPAGATED, RegridNoise
from nebula3d.analysis.tail_sweep import TailSweep
from nebula3d.core import HKLVolume, sigma_note
from nebula3d.io.delta_pdf_file import load_delta_pdf, save_delta_pdf
from nebula3d.io.hkl_reader import _ASCII_SUFFIXES, text_mask_digest
from nebula3d.io.mantid_nxs import (
    NEBULA3D_GROUP,
    Compression,
    VolumeHeader,
    read_volume_header,
    working_compression,
)
from nebula3d.io.whole_file import whole_file
from nebula3d.modulation import (
    MIN_HITS,
    SHARP_RATIO,
    Bunching,
    Modulation,
    detect_commensurate,
)
from nebula3d.preprocessing import (
    GRID_TOO_COARSE,
    GlobalRingConfig,
    IsotropyConfig,
    PooledRingConfig,
    confirm_ring_shells_across_h,
    fit_global_rings,
    fit_pooled_rings,
    flatten_radial_background,
    grid_needs,
    trim_coverage_edge,
    write_global_ring_diagnostics,
)
from nebula3d.preprocessing.pooled_rings import SUMMARY_LEFT, left_shell_words, on_al_line
from nebula3d.preprocessing.radial_background import (
    _azimuthal_angle as _plane_azimuthal_angle,
)
from nebula3d.preprocessing.radial_background import (
    _offset_q_magnitude as _plane_offset_q_magnitude,
)
from nebula3d.run_policy import RunPolicy, current_policy, use_policy
from nebula3d.stages import STAGE, STAGE_TABLE
from nebula3d.stages import STAGES as _TABLE_STAGES
from nebula3d.stages import file_names as _file_names
from nebula3d.stages import stage_files as _stage_files
from nebula3d.stages import switched_on as _switched_on
from nebula3d.symmetry import (
    LAUE_PRESETS,
    METRIC_TOLERANCE,
    GridSymmetry,
    LaueGroup,
    check_uniform_axes,
    format_op,
    group_label,
    laue_group,
    metric_change,
    parse_symmetry_ops,
    point_group,
    read_symmetry_ops,
    symmetry_average,
)
from nebula3d.utils.reciprocal_space import (
    no_cell,
    reciprocal_axes_cubic,
    reciprocal_axes_orthogonal,
)

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from nebula3d.analysis.bragg import _BraggProfile

__all__ = [
    "SymmetryAverageParams",
    "SymmetryAverageError",
    "RingParams",
    "PunchParams",
    "BackfillParams",
    "FlattenParams",
    "DeltaPdfParams",
    "PipelineParams",
    "PipelinePaths",
    "STAGES",
    "StaleInputError",
    "default_modulation",
    "declared_group",
    "resolve_symmetry_average",
    "symmetry_average_group",
    "symmetrize",
    "read_symmetry_average",
    "remove_rings",
    "pooled_ring_config",
    "punch_bragg",
    "punch_bragg_output",
    "PunchOutput",
    "backfill",
    "flatten",
    "delta_pdf",
    "delta_pdf_transform_config",
    "delta_pdf_settings_from_config",
    "pdf_consistency_check",
    "consistency_reconstruction",
    "write_bragg_profile_json",
    "read_flatten_settings",
    "read_punch_record",
    "read_node_test_notice",
    "RING_GRID_REMEDY",
    "RING_GRID_REMEDY_ONE",
    "unconfirmed_rings_notice",
    "node_test_notice",
    "pipeline_paths",
    "read_stage_record",
    "resume_plan",
    "stage_record",
    "stage_staleness",
    "run_pipeline",
]

# ---------------------------------------------------------------------------
# Progress callback
# ---------------------------------------------------------------------------
# progress(stage, status, fraction, message)
#   stage    : one of STAGES ("rings", "punch", ...)
#   status   : "start" | "progress" | "done" | "skip" | "error"
#   fraction : 0..1 within the stage, or None when not measurable
#   message  : human-readable line (also suitable for a log stream)
Status = Literal["start", "progress", "done", "skip", "error"]
ProgressFn = Callable[[str, Status, float | None, str], None]

#: The stages, in the order a run takes them (:data:`nebula3d.stages.STAGE_TABLE`).
STAGES: tuple[str, ...] = _TABLE_STAGES


def _emit(progress: ProgressFn | None, stage: str, status: Status,
          fraction: float | None, message: str) -> None:
    if progress is not None:
        progress(stage, status, fraction, message)


def _q_at(vol: HKLVolume, hkl: tuple[float, float, float]) -> float:
    # |Q| = ‖UB · (h, k, l)ᵀ‖ in Å⁻¹ (hkl @ UBᵀ is the same product for a row vector)
    return float(np.linalg.norm(np.asarray(hkl, dtype=float) @ vol.ub_matrix.T))


def _principal_widths_from_shape(
    vol: HKLVolume,
    shape_hkl: np.ndarray,
) -> tuple[list[float], list[float], list[list[float]]]:
    """Return the ellipsoid's semi-widths in HKL and in Q, each sorted largest first.

    The HKL widths and their directions are the principal axes of the shape
    matrix in (h, k, l) components: the footprint as it is drawn on r.l.u.
    views, which rebuild A from them.  The Q widths are the ellipsoid's
    principal semi-axes in Q (Å⁻¹), those of ``A_Q = UB⁻ᵀ·A·UB⁻¹``.  The two
    sets of axes are the same only on a cubic cell, so the Q widths are not
    the lengths of the HKL directions, and the lists do not pair row by row.
    """
    # Shape matrix A (r.l.u.⁻²): the ellipsoid is δᵀ·A·δ = 1, δ = hkl − centre.  With
    # A = Σᵢ λᵢ · v̂ᵢ·v̂ᵢᵀ the semi-axis along v̂ᵢ is rᵢ = 1/√λᵢ (r.l.u.).  The v̂ᵢ are A's
    # eigenvectors in (h, k, l) components, orthonormal as plain 3-vectors.
    lam, vecs = np.linalg.eigh(shape_hkl)
    radii = 1.0 / np.sqrt(np.clip(lam, 1e-300, None))
    order = np.argsort(radii)[::-1]
    widths_hkl = [float(radii[i]) for i in order]
    directions = [np.asarray(vecs[:, i], dtype=float) for i in order]
    ub = np.asarray(vol.ub_matrix, dtype=np.float64)
    if reciprocal_axes_cubic(ub):
        # a* = b* = c* at right angles: Q = UB·δ is δ turned and scaled, the v̂ᵢ are the
        # principal axes in Q too, and each semi-axis is ‖UB · (rᵢ·v̂ᵢ)‖ = rᵢ · ‖UB·v̂ᵢ‖ (Å⁻¹).
        widths_q = [
            float(widths_hkl[i] * np.linalg.norm(ub @ directions[i]))
            for i in range(3)
        ]
    else:
        # δQ = UB·δ, so δᵀ·A·δ = δQᵀ·A_Q·δQ with A_Q = UB⁻ᵀ·A·UB⁻¹ (Å²): the semi-axes in Q
        # are 1/√μᵢ for its eigenvalues μᵢ.
        ub_inv = np.linalg.inv(ub)
        shape_q = ub_inv.T @ np.asarray(shape_hkl, dtype=np.float64) @ ub_inv
        mu = np.linalg.eigvalsh(0.5 * (shape_q + shape_q.T))
        widths_q = sorted((float(r) for r in 1.0 / np.sqrt(np.clip(mu, 1e-300, None))),
                          reverse=True)
    direction_rows = [directions[i].tolist() for i in range(3)]
    return widths_hkl, widths_q, direction_rows


def _axis_widths_from_shape(
    vol: HKLVolume,
    shape_hkl: np.ndarray,
) -> tuple[list[float], list[float]]:
    """Return ellipsoid half-widths along HKL grid axes and Cartesian Q axes.

    The covariance is the (pseudo-)inverse of the shape matrix; the Q-space
    covariance is the HKL covariance pushed through the UB matrix
    (``cov_q = UB · cov_hkl · UBᵀ``).  Both use ``pinv`` / a direct congruence so a
    degenerate peak shape (e.g. one extremely large measured width, giving a
    near-singular shape matrix) yields a finite width rather than raising
    ``LinAlgError: Singular matrix``.
    """
    cov_hkl = np.linalg.pinv(shape_hkl)
    # Σ = A⁺ (r.l.u.²).  Half-width along grid axis i = √(Σ_ii): how far the ellipsoid
    # δᵀ·A·δ = 1 reaches along that axis.
    widths_hkl = [
        float(np.sqrt(max(float(cov_hkl[i, i]), 0.0))) for i in range(3)
    ]
    cov_q = vol.ub_matrix @ cov_hkl @ vol.ub_matrix.T
    # along Cartesian Q axis i: √((UB·Σ·UBᵀ)_ii), in Å⁻¹
    widths_q = [
        float(np.sqrt(max(float(cov_q[i, i]), 0.0))) for i in range(3)
    ]
    return widths_hkl, widths_q


def _shape_from_radii(radii: tuple[float, float, float]) -> np.ndarray:
    # A = diag(1/r_h², 1/r_k², 1/r_l²): the axis-aligned ellipsoid
    # (δh/r_h)² + (δk/r_k)² + (δl/r_l)² = 1
    return np.diag([1.0 / (float(r) * float(r)) for r in radii])


def _widths_along_dirs(cov_q: np.ndarray, dirs: Sequence[np.ndarray]) -> list[float]:
    """RMS half-widths of a Q-space covariance projected onto unit directions.

    The width along unit vector ``û`` is ``sqrt(ûᵀ Σ_Q û)`` — used to express the
    fitted/measured peak shape along the local spherical frame (ρ̂, θ̂, φ̂)
    or the unit reciprocal vectors (a*, b*, c*).
    """
    return [float(np.sqrt(max(float(u @ cov_q @ u), 0.0))) for u in dirs]


def bragg_profile_from_records(
    vol: HKLVolume,
    remover: BraggRemover,
    peaks: Sequence,
    footprint: _BraggProfile | None = None,
    *,
    footprints: Footprints | None = None,
) -> dict:
    """Summarise detected Bragg peak ellipsoid widths for review charts.

    *footprint* is the learned Bragg profile of the profile-matched punch
    (``Detection.footprint``); it is recorded as ``footprint_profile``.
    *footprints* are the footprints the punch sized and cut the peaks by
    (``PunchResult.footprints``; those of *remover* on *vol* when not
    given): the record reads the node ellipsoid, the base ellipsoid's box
    and the spherical frame through them, and measures by them.
    """
    fp = footprints if footprints is not None else Footprints(vol, remover)
    base = fp.box_extent
    n_sigma = max(float(remover.integer_fit_radius_n_sigma), 0.0)
    steps = tuple(abs(s) for s in fp.steps)
    pad_hkl = tuple(0.5 * s for s in steps)  # half-voxel: the punch-width pad floor
    is_spherical = str(remover.punch_frame).lower() == "spherical"
    ub = vol.ub_matrix
    # Per-axis voxel Q-vectors for the half-voxel pad along û in either frame.
    voxel_q = [ub[:, j] * steps[j] for j in range(3)]
    # Every peak's core measured once, all at once: measure_peak_covariance at
    # each centre, bit for bit.
    measured = remover.measure_peak_covariances(
        vol, [tuple(peak.center_hkl) for peak in peaks], fp)
    rows = []
    for idx, peak in enumerate(peaks):
        if peak.footprint is not None:
            # The peak's own footprint: "tilted" (the covariance fit), "profile" or "own".
            shape = np.asarray(peak.footprint.shape, dtype=float)
            fit_kind = peak.footprint.kind
        elif is_spherical:
            # Fixed spherical punch: report the *real* per-peak ellipsoid so the
            # principal widths/directions follow Q̂ (ρ) and the two transverse axes.
            node = fp.size(tuple(peak.center_hkl))
            if node is not None and node.shape is not None:
                shape = node.shape
                fit_kind = "spherical"
            else:
                shape = _shape_from_radii(base)
                fit_kind = "axis_aligned"
        else:
            shape = _shape_from_radii(base)
            fit_kind = "axis_aligned"
        widths_hkl_principal, widths_q_principal, directions = (
            _principal_widths_from_shape(vol, shape)
        )
        widths_hkl, widths_q = _axis_widths_from_shape(vol, shape)
        # Measured (pad-free, floor-free) per-axis width from a local moment fit.
        # This is the *data* width that the width histogram should plot; the
        # ``width_*`` above are punch radii and pile resolution-limited peaks onto
        # the half-voxel pad / base floor.  ``None`` when the peak is unmeasurable.
        # The core is measured once: these widths are the covariance's
        # (measure_peak_sigmas), and the spherical frame below projects it.
        cov_hkl_meas = measured[idx]
        sigmas = axis_sigmas(cov_hkl_meas)
        if sigmas is not None:
            measured_width_hkl = [n_sigma * s for s in sigmas]
            measured_width_q = None
            resolution_limited = None
            if is_spherical:
                measured_radii: tuple[float, float, float] = (
                    max(measured_width_hkl[0], 1e-9),
                    max(measured_width_hkl[1], 1e-9),
                    max(measured_width_hkl[2], 1e-9),
                )
                _, measured_width_q = _axis_widths_from_shape(
                    vol, _shape_from_radii(measured_radii))
                # An axis is resolution-limited when its measured width falls below
                # the half-voxel pad — i.e. the punch radius there is set by the pad,
                # not the data.  Those are exactly the peaks that form the spike.
                resolution_limited = [
                    bool(mw < pad) for mw, pad in zip(measured_width_hkl, pad_hkl)
                ]
        else:
            measured_width_hkl = None
            measured_width_q = None
            resolution_limited = None

        # Report full extents in the requested directions, retaining covariance
        # tilt. HKL and principal fields above keep their existing definitions.
        frame = (fp.frame(tuple(peak.center_hkl)) if is_spherical else
                 [ub[:, j] / np.linalg.norm(ub[:, j]) for j in range(3)])
        if frame is not None:
            dirs = list(frame)
            cov_fit = np.linalg.pinv(shape)
            cov_q_fit = ub @ cov_fit @ ub.T
            widths_q = _widths_along_dirs(cov_q_fit, dirs)
            if cov_hkl_meas is not None:
                cov_q_meas = ub @ cov_hkl_meas @ ub.T
                measured_width_q = [
                    n_sigma * w for w in _widths_along_dirs(cov_q_meas, dirs)
                ]
                # half-voxel pad along û: ½ · √(Σⱼ (û·vⱼ)²), with vⱼ one voxel step along grid
                # axis j as a Q vector (Å⁻¹)
                pad_q = [
                    0.5 * float(np.sqrt(sum((u @ vq) ** 2 for vq in voxel_q)))
                    for u in dirs
                ]
                resolution_limited = [
                    bool(mw < pad) for mw, pad in zip(measured_width_q, pad_q)
                ]
            else:
                measured_width_q = None
                resolution_limited = None
        rows.append({
            "index": idx,
            "source_node_hkl": (
                list(peak.source_node_hkl) if peak.source_node_hkl is not None else None
            ),
            "center_hkl": [float(v) for v in peak.center_hkl],
            "q_abs": _q_at(vol, peak.center_hkl),
            "intensity": (
                float(peak.intensity) if np.isfinite(peak.intensity) else None
            ),
            "local_background": (
                float(peak.local_background)
                if np.isfinite(peak.local_background) else None
            ),
            "significance": (
                float(peak.significance)
                if np.isfinite(peak.significance) else None
            ),
            "width_hkl": widths_hkl,
            "width_q": widths_q,
            "measured_width_hkl": measured_width_hkl,
            "measured_width_q": measured_width_q,
            "resolution_limited": resolution_limited,
            "principal_width_hkl": widths_hkl_principal,
            "principal_width_q": widths_q_principal,
            "principal_directions_hkl": directions,
            "fit_kind": fit_kind,
            # Which pass found it: "integer" (the node test) or "search"; a
            # search peak with a source node is the Bragg peak of a node the
            # node test left to the search (BraggRemover._claim_left_nodes).
            "found_by": str(getattr(peak, "found_by", "integer")),
        })
    return {
        "schema_version": 1,
        **({"width_q_kind": "extent"} if not is_spherical else {}),
        # Per-axis Q-width frame: spherical (ρ, θ, φ) for the spherical punch, else
        # the reciprocal axes.  The web page colour-codes and labels from this.
        "width_labels": ["ρ", "θ", "φ"] if is_spherical else ["a*", "b*", "c*"],
        "hkl_width_labels": ["H", "K", "L"],
        "width_units": {"hkl": "r.l.u.", "q": "Å⁻¹"},
        "n_peaks": len(rows),
        # The integer-peak shape fit is the covariance fit (kept for readers
        # of profiles written when a diagonal "moment" fit was the default).
        "fit_covariance": bool(remover.integer_optimize_shape),
        "punch_frame": str(remover.punch_frame),
        "punch_footprint": str(remover.punch_footprint),
        # Whether the integer peaks' shape fit ran without its constraints (the
        # ellipsoid footprint's "drop fit constraints"): with the footprint,
        # what a reading of this record can cite of how the holes were cut.
        "fit_unconstrained": bool(remover.integer_fit_unconstrained),
        "footprint_profile": None if footprint is None else {
            "axes": ["ρ", "θ", "φ"],
            "q_centers": [float(v) for v in footprint.q_centers],
            "n_peaks": list(footprint.n_peaks),
            # Of those, the peaks the search found at nodes the node test left to it.
            "from_search": int(footprint.from_search),
            "distances_q": [float(v) for v in footprint.distances],
            "template": footprint.profiles.tolist(),
            "stacked": None if footprint.raw is None else footprint.raw.tolist(),
            "n_sigma": float(remover.profile_n_sigma),
        },
        "peaks": rows,
    }


def write_bragg_profile_json(profile: dict, out_path: Path) -> None:
    """Write the punch's record *profile* as JSON, compact: no indentation
    and no space after a separator.  The record holds a row for every
    punched peak, so on a large volume it is large, and the indentation was
    a large part of it.  The values are written as before (the same float
    text, key order and escapes), so the file parses to the same record."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(profile, separators=(",", ":")), encoding="utf-8")


#: The punch record in the punch artifact (int8, 1 = punched), so a backfill
#: resumed from disk still tells punch holes from unmeasured coverage.  It sits
#: in the file's NEBULA3D group (Mantid has no place for it); artifacts written
#: before the Mantid layout kept it as a bool ``/entry/punched``.
_PUNCHED_DATASET = f"/MDHistoWorkspace/{NEBULA3D_GROUP}/punched"
_LEGACY_PUNCHED_DATASET = "/entry/punched"


def _write_punched(path: Path, punched: np.ndarray,
                   round2: np.ndarray | None = None) -> None:
    """The punch record: 1 where round 1 punched, 2 where round 2 (the tail
    sweep, THY-60) did; any nonzero code is a punch hole to its readers."""
    import h5py

    shape = punched.shape
    with h5py.File(path, "a") as fh:
        ds = fh.create_dataset(
            _PUNCHED_DATASET, shape=shape, dtype=np.int8, chunks=(1, *shape[1:]),
            compression="gzip", compression_opts=1, shuffle=True)
        for i in range(shape[0]):  # slab by slab: no volume-sized int8 copy
            plane = punched[i].astype(np.int8)
            if round2 is not None:
                plane[round2[i]] = 2
            ds[i] = plane


#: The flatten's settings in its output: a JSON text attribute of the file's
#: NEBULA3D group (``FlattenParams`` as a dict), so a measurement of the floors
#: after it takes the run's own shells, percentile and fit range.
_FLATTEN_SETTINGS_GROUP = f"/MDHistoWorkspace/{NEBULA3D_GROUP}"
_FLATTEN_SETTINGS_ATTR = "flatten_settings"


def _write_flatten_settings(path: Path, params: FlattenParams) -> None:
    import h5py

    text = json.dumps(dataclasses.asdict(params), sort_keys=True)  # ASCII
    with h5py.File(path, "a") as fh:
        grp = fh.get(_FLATTEN_SETTINGS_GROUP)
        if isinstance(grp, h5py.Group):
            grp.attrs.create(_FLATTEN_SETTINGS_ATTR, text.encode("ascii"),
                             dtype=h5py.string_dtype("ascii"))


def read_flatten_settings(path: str | Path) -> dict[str, Any] | None:
    """The settings the flatten that wrote *path* ran with (the fields of
    :class:`FlattenParams`, ranges as lists), or None when the file records
    none: one the flatten did not write, or wrote before it recorded them."""
    import h5py

    try:
        with h5py.File(path, "r") as fh:
            grp = fh.get(_FLATTEN_SETTINGS_GROUP)
            raw = grp.attrs.get(_FLATTEN_SETTINGS_ATTR) if isinstance(grp, h5py.Group) else None
    except OSError:
        return None
    if raw is None:
        return None
    try:
        settings = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
    except ValueError:
        return None
    return settings if isinstance(settings, dict) else None


def _read_punched(path: Path) -> np.ndarray | None:
    """The punch record stored in *path* (either layout); None if it has none."""
    import h5py

    with h5py.File(path, "r") as fh:
        for name in (_PUNCHED_DATASET, _LEGACY_PUNCHED_DATASET):
            ds = fh.get(name)
            if ds is not None:
                out = np.empty(ds.shape, dtype=bool)
                for i in range(ds.shape[0]):
                    out[i] = ds[i] != 0
                return out
    return None


def read_punch_record(path: str | Path) -> np.ndarray | None:
    """The voxels the Bragg punch removed, as the punch stage records them in
    its output *path* (a bool volume, True = punched; read plane by plane, so
    no int8 copy of the volume), or None when the file records none (one the
    punch did not write, or wrote before it recorded its holes) or cannot be
    read.  The punched stage's mask is cleared on these voxels and on the
    never-measured ones alike; the record tells the two apart."""
    try:
        return _read_punched(Path(path))
    except OSError:
        return None


def read_node_test_notice(path: str | Path) -> str | None:
    """The notice the Bragg punch's record ends on where its node test could
    not resolve the nodes (``node_test.notice``, :func:`node_test_notice`),
    for the punch stage's output *path*: read from its record, the profile
    JSON beside it (``<stem>_profile.json``, :func:`pipeline_paths`), as the
    punch wrote it.  None where the record has none: no record (or one that
    cannot be read), a punch written before it recorded its node test, a node
    test that judged every node it examined, or one that left a few nodes to
    the search on a grid fine enough for it (the notice None: nodes at the
    edge of the measured volume)."""
    p = Path(path)
    try:
        record = json.loads(p.with_name(f"{p.stem}_profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    node_test = record.get("node_test") if isinstance(record, dict) else None
    notice = node_test.get("notice") if isinstance(node_test, dict) else None
    return notice if isinstance(notice, str) and notice else None


# ---------------------------------------------------------------------------
# Stage parameters (defaults mirror the validated cc_on presets)
# ---------------------------------------------------------------------------
# RingParams lives in nebula3d._ringplane (shared with the browser ring
# workers) and is re-exported here unchanged.


@dataclass
class PunchParams:
    """Bragg / satellite punch (``BraggRemover``).

    ``min_prominence`` defaults to 1.0 to match the original
    ``examples/punch_bragg_3d.py`` (which hardcodes it; its ``MIN_PROM`` env var
    was never read).
    """

    mode: str = "both"
    # How an integer node is judged to hold a Bragg peak.  "significance"
    # (default): its excess over its own background shell clears
    # min_significance standard errors (corrected for searching the window),
    # nothing else, so the test is the same for data of any intensity scale
    # (X-ray rates, neutron counts).  "floors": the absolute min_intensity /
    # min_prominence floors (data units) or the local-MAD catch, then the
    # gate — the default before 2026-10, whose floors only suit data on the
    # scale they were tuned on.
    integer_detect: str = "significance"
    # With "significance": a node whose excess is resolvably broader than a
    # Bragg peak is not one.  Over 0.15 of its core excess (above a 3–4×
    # resolution shell) is still there 1–2× out, by over 2 standard errors:
    # Bragg peaks keep a few per cent; broad superlattice / short-range-order
    # maxima keep far more, and punching their core would leave the skirt.
    # None turns the test off.
    integer_max_shell_fraction: float | None = 0.15
    # The "floors" node test only (with integer_n_mad and the
    # integer_local_* catch below).
    min_intensity: float = 0.8
    min_prominence: float = 1.0
    integer_n_mad: float | None = None
    integer_q_step: float | None = None
    integer_optimize_position: bool = True
    # Tilted ellipsoid fitted in Q, floored at the punch_frame ellipsoid.
    integer_optimize_shape: bool = True
    integer_fit_unconstrained: bool = False
    integer_fit_threshold_frac: float = 0.35
    integer_fit_radius_n_sigma: float = 2.5
    integer_fit_max_radius_hkl: tuple[float, float, float] | None = None
    # Integer punches stop this far (r.l.u.) from their node's H plane, so
    # satellite planes at fractional H (e.g. a q = 1/3 modulation) stay
    # unpunched.  None = off, for data without such planes: there the brightest
    # peaks can reach further along H, and the guard would leave their tails.
    # Under punch_footprint="tail" with no modulation declared it is off
    # whatever is set here (BraggRemover._bind).
    integer_h_guard_hkl: float | None = 0.12
    # The supercell the volume is indexed on, (n_h, n_k, n_l): integer-mode
    # Bragg nodes are the parent lattice's only (see BraggRemover).
    supercell: tuple[int, int, int] = (1, 1, 1)
    integer_local_prominence_n_mad: float | None = 8.0
    integer_local_min_prominence: float = 0.0
    # Noise-aware gate: every detection (integer node or search summit) must
    # carry an integrated excess of at least this many standard errors over
    # half the resolution ellipsoid, judged against the volume's sigma.  Without
    # it the search pass punches single-voxel noise wherever the noise exceeds
    # what its |Q| shell implies (the high-|Q| coverage edge).  With
    # integer_detect="significance" it is the whole integer-node test, so it
    # cannot be off there.  None = off.
    min_significance: float | None = 5.0
    significance_aperture: float = 0.5
    significance_noise: str = "sigma"
    # Detection window in Å⁻¹ (None = the BraggRemover default, 0.2 r.l.u. on
    # every axis).  Off: on measured data it adds many integer nodes, unvalidated.
    detect_window_q: float | None = None
    # "own" (default): each peak punched to its own width, a Gaussian of its
    # measured line-cut FWHM out to profile_n_sigma × the local noise (the
    # shared profile where a width cannot be measured).  On measured data it
    # punched markedly less of the broad diffuse maxima than the shared profile,
    # and left no more Bragg residue: the shared profile gives a sharp spike
    # on a broad maximum the wide punch of a Bragg peak of its height.
    # "profile": every peak shares the dataset's stacked Bragg profile along
    # (ρ̂, θ̂, φ̂), punched as far as its tail stays above profile_n_sigma × the
    # local noise (see BraggRemover).  "tail": the Tail-following hole, picked
    # per run: the "profile" hole with the integer-H guard off unless a
    # modulation is declared (then integer_h_guard_hkl as set).  "ellipsoid":
    # the fitted / base ellipsoid scaled by the cube root of the intensity.
    punch_footprint: str = "own"
    profile_n_sigma: float = 0.5
    profile_max_radius_q: float = 0.5
    search_n_mad: float = 4.0
    # The search floors, in units of search_floor_unit.  "scatter" (default):
    # multiples of the diffuse scatter (the voxel-weighted median over |Q|
    # shells of each shell's 1.4826·MAD), so they follow the data's scale.
    # The factor keeps the data-unit floor (0.8) these replaced on a measured
    # neutron volume.  "data": the volume's own intensity units, as before
    # 2026-10.
    search_floor_unit: str = "scatter"
    search_min_intensity: float = 27.0
    search_min_prominence: float = 27.0
    # Legacy: H planes the search leaves alone, as centres or as fractional
    # parts of H (each ± search_exclude_h_half_width), e.g. (0.3333, 0.6667).
    # What the search leaves alone is the sample's declared modulation,
    # PipelineParams.modulation, a fact about the sample beside its symmetry;
    # these still protect what they name, added to it.
    search_exclude_h_centers: tuple[float, ...] | None = None
    search_exclude_h_half_width: float = 0.08
    search_exclude_h_fractions: tuple[float, ...] | None = None
    # Search candidates broader than this × the Bragg width (any axis) are left
    # unpunched as short-range-order maxima; None punches them all.
    search_max_width_ratio: float | None = None
    margin: float = 0.02
    max_radius_scale: float = 2.0
    # K–L powder-ring φ-tail: superseded by the spherical frame's rφ (azimuthal)
    # axis, which orients the punch tangentially by construction.  Kept at 0 (off).
    phi_tail_hkl: float = 0.0
    incident_beam_radii: tuple[float, float, float] = (0.24, 0.24, 0.90)
    incident_beam_margin: float = 0.12
    incident_beam_phi_tail_hkl: float = 0.0
    incident_beam_q_radii: tuple[float, float, float] | None = (
        0.16, 0.30, 0.25,
    )
    incident_beam_q_margin: float = 0.0
    incident_beam_ellipsoid_radii_hkl: tuple[float, float, float] | None = (
        0.15, 0.50, 1.00,
    )
    incident_beam_sphere_radius_hkl: float | None = None
    incident_beam_fit_covariance: bool = False
    # Spherical-frame punch (default): the ellipsoid axes follow the *local*
    # spherical frame at each peak — (rρ, rθ, rφ) in Å⁻¹ with rρ radial (along Q̂),
    # rφ azimuthal (a*–b* ring tangent), rθ polar (c* pole).  It is the punch for
    # search peaks and the floor of the integer-peak covariance fit, which tilts
    # and grows it to follow each measured peak.  Set punch_frame="q" to use
    # the fixed a*/b*/c* radii (``punch_q_radii``).  Both are in Å⁻¹; fractional-HKL
    # radii were removed (cell-dependent, wrong along non-orthogonal axes).
    punch_frame: str = "spherical"
    punch_q_radius: float | None = None
    punch_q_radii: tuple[float, float, float] | None = RESOLUTION_RADII_Q
    # (rρ, rθ, rφ) Å⁻¹ — seeded from the q radii so the default punch volume is
    # comparable to the previous a*/b*/c* default.
    punch_spherical_radii: tuple[float, float, float] | None = RESOLUTION_RADII_Q
    # A UB turned in the upstream reduction (THY-60): the punch always fits
    # the rotation ω to its strong peaks' centres and records it
    # (nebula3d.analysis.misorientation).  tail_sweep ("off" | "auto" |
    # "on") is round 2: the tails left beside the holes along ±ω × q̂ are
    # added to them before the backfill (nebula3d.analysis.tail_sweep);
    # "auto" (default) only when ω is significant, explains the offsets and
    # is resolved on the grid, "on" whenever a rotation was fitted.
    # rotation_aware (off by default, the user's decision 2026-11-01) also
    # makes round 1 follow an active ω: each node's footprint swept along
    # ±½ω × q; it punches more diffuse at every node, where the sweep takes
    # only the tails it finds.  Neither touches symmetrised data, where a
    # turned UB shows as rings, not shifts.  The remedy is refining the UB in
    # the reduction.
    rotation_aware: bool = False
    tail_sweep: str = "auto"


@dataclass
class SymmetryAverageParams:
    """Stage 0 — symmetry averaging (:func:`symmetrize`), off by default.

    An unsymmetrized volume is averaged over its Laue class by the NeXus
    Viewer's rules (:func:`nebula3d.symmetry.symmetry_average`): every voxel
    takes the equal-weight mean of the measured voxels among its symmetry
    equivalents, so coverage gaps fill from their equivalents.  Its output
    declares the operations as the viewer's export does (``symmetry_ops``), and
    the stages after it treat equivalent voxels alike.
    """

    # The Laue class: a preset of nebula3d.symmetry.LAUE_PRESETS by name
    # ("6/mmm", "m-3m", "2/m (b unique)") or generators in the viewer's syntax
    # ("h+k,-h,l; -k,-h,-l; -h,-k,-l").  The sample's to declare: None is none
    # chosen, which the stage refuses unless the input is symmetrized already.
    laue: str | None = None
    # An input that declares a symmetry (a NeXus Viewer export) was averaged
    # already, and passes through unless this asks to average it again.
    reaverage: bool = False
    # Operations that change the cell's metric by more than 2 % are no
    # symmetries of the lattice, and the stage refuses them; this averages over
    # them anyway ("Proceed despite the metric change"), with a warning in the
    # log and in the stage's record.  The user's to set, never the Pilot's.
    allow_metric_change: bool = False


@dataclass
class BackfillParams:
    """Backfill of punched Bragg holes (``backfill_bragg``)."""

    # Fill from the diffuse *around* each hole, never a global |Q|-shell level:
    # "q_shell" is biased at every lattice node, which FTs into spurious ΔPDF
    # features at the lattice vectors.  "laplace" (default) continues the
    # surrounding diffuse smoothly, also across the long merged holes of the
    # profile-matched punch; "local" puts one flat value in each hole, a step
    # below its rim.  Judged on real data by bragg_qa.refill_test.  laplace
    # takes its boundary laplace_gap voxels out, past the Bragg tail left at
    # the punch edge, and replaces the voxels in between too.
    method: str = "laplace"
    local_radius: int = 2
    local_min_count: int = 8
    q_shell_step: float = 0.05
    q_shell_min_count: int = 20
    laplace_gap: int = 1
    # Never-measured voxels are filled only where measured data enclose them
    # ("enclosed"); unmeasured space reaching the box edge stays masked, read
    # as zero by the ΔPDF.  "all" also fills it (before 2026-10).
    unmeasured: str = "enclosed"


@dataclass
class FlattenParams:
    """Isotropic radial-background flatten (``flatten_radial_background``).

    The default subtracts a fitted ``const + c·F(Q)²`` pedestal (nuclear
    incoherent + single-ion paramagnetic scattering) with ``F`` the form factor
    of ``ion``.  The default ``ion=None`` fits a constant only; name the
    sample's magnetic ion (e.g. ``"Mn2+"``) to add the
    paramagnetic term.
    """

    estimator: str = "model"
    ion: str | None = None
    fit_q_range: tuple[float, float] | None = (0.8, 10.0)
    # Also fit b·Q² (an inelastic background rising with |Q|) in the model.
    q2_term: bool = False
    floor_percentile: float = 25.0
    q_step: float = 0.05
    smooth: float = 0.10
    snip_width: float = 0.3
    min_count: int = 20
    q_range: tuple[float, float] | None = None


@dataclass
class DeltaPdfParams:
    """3D-ΔPDF transform (``compute_delta_pdf``)."""

    apodization: str = "gaussian"
    gaussian_sigma: float = 0.4
    zero_pad: bool = True
    subtract_mean: bool = True
    # Full |Q| range by default (no crop) so the saved/display ΔPDF has the same
    # real-space resolution as the back-FFT consistency view, which always uses the
    # full range.  Real-space pixel size is fixed by the |Q| extent kept, not by
    # padding (see docs/algorithms/delta_pdf.md); cropping coarsens the grid.  Pass
    # a (h, k, l) tuple to band-limit (smaller files, trims the noisier outer |Q|).
    crop_hkl: tuple[float, float, float] | None = None
    q_band: tuple[float, float] | None = None
    # None = off; float = isotropic blur σ; (σ_H, σ_K, σ_L) = per-axis.
    subtract_smooth_bg: float | tuple[float, float, float] | None = None
    # "auto" | "separable" | "ellipsoid" — see compute_delta_pdf.  "auto" uses
    # the lattice-symmetric ellipsoid only where a separable window would
    # break the lattice's symmetry (hexagonal cells).
    window_shape: str = "auto"
    # Pass the input's mask as compute_delta_pdf's support: masked voxels are
    # ΔI = 0, and unmeasured space open to the box edge shrinks the window to
    # the coverage.  A no-op when the mask is all True (a fully filled volume).
    window_support: bool = True


def default_modulation() -> Modulation | None:
    """The modulation a run declares when the user declares none: none.

    Whether a sample has a modulation, and where, is the user's to declare
    (plan 4.15, P3): with none declared the punch's search leaves no position
    alone, and when its sharp peaks off the lattice bunch at one commensurate
    fraction the punch records it and the console asks the user. The planes
    the search protected before declarations, H = n ± 1/3 ± 0.08 r.l.u., are
    ``k = (1/3, 0, 0)`` declared in plane form, bit for bit
    (:mod:`nebula3d.modulation`).
    """
    return None


@dataclass
class PipelineParams:
    """All stage parameters plus the cleanup stages' on/off switches."""

    symmetry_average: SymmetryAverageParams = field(default_factory=SymmetryAverageParams)
    rings: RingParams = field(default_factory=RingParams)
    punch: PunchParams = field(default_factory=PunchParams)
    backfill: BackfillParams = field(default_factory=BackfillParams)
    flatten: FlattenParams = field(default_factory=FlattenParams)
    delta_pdf: DeltaPdfParams = field(default_factory=DeltaPdfParams)
    # The cleanup stages' switches (the web page's "Enable stage").  A stage
    # switched off is not run and passes its input through: the next stage
    # reads what came before it, never an output an earlier run left on disk,
    # and the switched-off stage's own output file is neither written nor
    # removed.  Unlike a stage merely left out of run_pipeline's `stages`, a
    # partial re-run, which reads that stage's output on disk.
    # Stage 0, the symmetry average, is the one off by default: whether a
    # volume may be averaged, and over which Laue class, is the user's call.
    symmetry_average_enabled: bool = False
    rings_enabled: bool = True
    punch_enabled: bool = True
    backfill_enabled: bool = True
    flatten_enabled: bool = True
    # Stage 6 — back-FFT round-trip consistency check (inverse-transform the
    # ΔPDF and compare to the diffuse data it came from); writes a metric JSON
    # and a comparison figure, no large volume.
    pdf_check_enabled: bool = True
    # Whether that check also renders its comparison PNG (matplotlib).  The
    # browser build turns this off: nothing there reads the figure, and
    # rendering it would drag matplotlib (~9 MB of wheels) into the Pyodide
    # boot.  Off, the stage is complete once the metric JSON exists.
    pdf_check_figure: bool = True
    # Storage precision of the volume arrays through the whole run.  "float64"
    # (the default) is bit-identical to the historical pipeline.  "float32"
    # halves peak memory (the browser build always uses it — see
    # nebula3d.webbridge); axes/UB, all 1-D profile fits/solves, and every
    # |Q|-derived decision stay float64 regardless, and every large reduction
    # uses an explicit float64 accumulator, so the float32 results agree with
    # float64 to well within measurement noise (tolerance-gated by
    # tests/test_float32_equivalence.py).
    precision: Literal["float64", "float32"] = "float64"
    # Voxel layers taken off the edge of the measured coverage when the raw
    # input is loaded (see nebula3d.preprocessing.trim_coverage_edge): voxels
    # next to unmeasured space are barely normalised and can be 10⁶× the
    # interior.  0 keeps them.
    edge_trim: int = 1
    # The Laue symmetry the input was symmetrised with.  "auto": the
    # operations the input file declares (the NeXus Viewer's export writes them
    # as symmetry_ops, see nebula3d.io.hkl_reader.declared_attrs), none if it
    # declares none; None: ignore them; or the
    # operations themselves, "h,k,l; -k,h+k,l; ...".  The coverage-edge trim,
    # the ring removal, the punch, the backfill and the flatten then treat
    # symmetry-equivalent voxels alike (see nebula3d.symmetry), so a
    # symmetrised input gives a symmetric ΔPDF.
    symmetry: str | None = "auto"
    # The sample's modulation, a fact about the sample like its symmetry: the
    # wave vector(s) k of its satellites, their order and form (the points
    # G ± m·k, or the planes through them), which the punch's search leaves
    # alone, at every position equivalent under the symmetry and on the parent
    # lattice of the punch's cell (nebula3d.modulation.Modulation; a string or
    # a mapping is read by Modulation.parse).  None declares none, the default
    # (default_modulation()): the search then leaves no position alone, and
    # the punch records whether its sharp peaks off the lattice bunch.
    modulation: Modulation | None = field(default_factory=default_modulation)

    def __post_init__(self) -> None:
        self.modulation = Modulation.parse(self.modulation)

    def np_dtype(self) -> type:
        return np.float64 if self.precision == "float64" else np.float32

    def stage_enabled(self, stage: str) -> bool:
        """Whether the run's settings switch *stage* on: a cleanup stage's
        switch (``symmetry_average_enabled``, ``rings_enabled`` …
        ``flatten_enabled``: :data:`nebula3d.stages.STAGE_TABLE`), True for
        the others."""
        own = STAGE.get(stage)
        return _switched_on(stage, self) if own is not None and own.cleanup else True


def input_symmetry(vol: HKLVolume, p: PipelineParams, input_path: str | Path, *,
                   fallback: str | Path | None = None,
                   progress: ProgressFn | None = None,
                   stage: str = "rings") -> GridSymmetry | None:
    """The symmetry of the run's input (``p.symmetry``) on *vol*'s grid.

    ``"auto"`` reads the operations *input_path* declares — the stage's own
    input: the raw input, or a stage output, which declares the symmetry its
    data carry (the symmetry average's output, and every stage after it that
    applied one) — else those *fallback* declares (the raw input, for stage
    outputs written before they declared it).  When they do not map the grid
    onto itself the run goes on without them and says so.  A file that is not
    there declares none, so a run resumed from processed files whose raw input
    is gone declares none.  ``None`` when there is no symmetry to apply.
    """
    if p.symmetry is None or str(p.symmetry).strip().lower() in {"", "none"}:
        return None
    auto = str(p.symmetry).strip().lower() == "auto"
    source = Path(input_path)
    if auto:
        ops = None
        for path in (input_path, fallback):
            if path is None or not Path(path).exists():
                continue
            ops = read_symmetry_ops(path)
            if ops is not None:
                source = Path(path)
                break
    else:
        ops = parse_symmetry_ops(str(p.symmetry))
    if ops is None:
        return None
    try:
        return GridSymmetry.for_volume(vol, ops)
    except ValueError as exc:
        if not auto:
            raise
        _emit(progress, stage, "progress", None,
              f"ignoring the symmetry {source.name} declares: {exc}")
        return None


def _declare_symmetry(path: Path, symmetry: GridSymmetry | None) -> None:
    """Declare in the output *path* the symmetry its data carry, as the NeXus
    Viewer's export does (``symmetry``, ``symmetry_ops``): a stage that applied
    one keeps the data symmetric, so the stages after it, and the viewers,
    read it there.  Nothing for no symmetry or the identity alone."""
    if symmetry is None or symmetry.order < 2:
        return
    _write_nebula3d_attrs(path, symmetry=group_label(symmetry.ops),
                          symmetry_ops="; ".join(format_op(m) for m in symmetry.ops))


def _write_nebula3d_attrs(path: Path, **values: str) -> None:
    """Text attributes of *path*'s NEBULA3D group (a volume :func:`nebula3d.save`
    wrote), scalar strings as Mantid writes them."""
    import h5py

    from nebula3d.io.mantid_nxs import _set_text_attrs

    with h5py.File(path, "a") as fh:
        grp = fh.get(_FLATTEN_SETTINGS_GROUP)
        if isinstance(grp, h5py.Group):
            _set_text_attrs(grp, **values)


# ---------------------------------------------------------------------------
# Stage records: what each output was made from (the resume rule)
# ---------------------------------------------------------------------------
#: Each cleanup stage's record in its output: a JSON text attribute of the
#: file's NEBULA3D group naming what the output was made from: the input it
#: read (``source_file``) and that input's identity (``source``: the raw
#: input's size and a sampled content digest, or a digest of the stage
#: output's own record), the edge trim when it read the raw input, the
#: symmetry setting, the stage's own settings, and the number of the stage's
#: calculation (``calculation``, :attr:`nebula3d.stages.Stage.calculation`).
#: A resumed run reuses an output only while its record is the one the run
#: would write now (:func:`resume_plan`), and it was written in the run's
#: storage precision; since each record holds a digest of its input's, a
#: changed edge trim, Laue class or calculation reaches every output after it.
#: The ΔPDF keeps the same digest of its input as a run log
#: (``source_record``), and its own number as another (``calculation``).
_STAGE_RECORD_ATTR = "stage_record"
#: The record's layout (not the stages' calculations, which are numbered
#: each on its own).
_STAGE_RECORD_VERSION = 1

#: Bytes read at each of three places in the raw input (start, middle, end)
#: for its content digest: a re-reduced or replaced file differs there, and a
#: copy of the same file does not, whatever its date.  Hashing the whole file
#: (hundreds of MB to GB) on every resume and settings change costs seconds.
_RAW_SAMPLE_BYTES = 1 << 20

#: The reason :func:`resume_plan` gives an output written before outputs
#: recorded what they were made from: it cannot be checked, so it is made again.
NO_RECORD_REASON = "it records no inputs (written by an earlier version)"


def _canonical(obj: Mapping[str, Any]) -> dict[str, Any]:
    """*obj* as JSON gives it back (tuples as lists, keys sorted), so a record
    made now compares equal to one read from a file."""
    out: dict[str, Any] = json.loads(json.dumps(obj, sort_keys=True, default=str))
    return out


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


_RAW_DIGESTS: dict[tuple[str | int, ...], str] = {}


def _raw_identity(path: Path) -> dict[str, Any] | None:
    """The raw input's identity: its size and a digest of its bytes at the
    start, middle and end (:data:`_RAW_SAMPLE_BYTES` each), or None when it
    cannot be read.  Not its date: copying a data folder re-dates it, and the
    browser's copy of it is dated when it was loaded."""
    try:
        version = _file_version(path)
        key: tuple[str | int, ...] = (str(path), *version)
        size = version[2]
        if key not in _RAW_DIGESTS:
            import hashlib

            h = hashlib.sha256(str(size).encode("ascii"))
            half = _RAW_SAMPLE_BYTES // 2
            with path.open("rb") as fh:
                for offset in sorted({0, max(0, size // 2 - half),
                                      max(0, size - _RAW_SAMPLE_BYTES)}):
                    fh.seek(offset)
                    h.update(fh.read(_RAW_SAMPLE_BYTES))
            _RAW_DIGESTS[key] = h.hexdigest()[:16]
        return {"size": size, "sample_sha256": _RAW_DIGESTS[key]}
    except OSError:
        return None


def _read_text_attr(path: Path, name: str) -> str | None:
    """A text attribute of *path*'s NEBULA3D group, or None."""
    import h5py

    try:
        with h5py.File(path, "r") as fh:
            grp = fh.get(_FLATTEN_SETTINGS_GROUP)
            raw = grp.attrs.get(name) if isinstance(grp, h5py.Group) else None
    except OSError:
        return None
    if raw is None:
        return None
    return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)


def read_stage_record(path: str | Path) -> dict[str, Any] | None:
    """What the stage that wrote the output *path* recorded it was made from
    (see :data:`_STAGE_RECORD_ATTR`), or None when it records nothing: a file
    no stage wrote, or one written before stages recorded their inputs."""
    text = _read_text_attr(Path(path), _STAGE_RECORD_ATTR)
    if text is None:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _output_identity(path: Path) -> dict[str, Any]:
    """A stage output's identity, as the stage after it records it: a digest
    of its own record, which changes whenever anything it was made from does;
    for an output that records nothing, its size and date."""
    text = _read_text_attr(path, _STAGE_RECORD_ATTR)
    if text is not None:
        return {"record": _digest(text)}
    try:
        st = path.stat()
    except OSError:
        return {}
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _symmetry_setting(p: PipelineParams) -> str | None:
    """The run's symmetry setting (``p.symmetry``) as a record holds it: None,
    ``"auto"`` (what the files declare: their records cover that), or the
    operations, written one way."""
    text = "" if p.symmetry is None else str(p.symmetry).strip()
    if text.lower() in {"", "none"}:
        return None
    if text.lower() == "auto":
        return "auto"
    try:
        return "; ".join(format_op(m) for m in parse_symmetry_ops(text))
    except ValueError:
        return text


def _stage_settings(stage: str, p: PipelineParams) -> dict[str, Any]:
    """The settings *stage*'s output depends on (``"symmetry_average"``,
    ``"rings"`` … ``"flatten"``)."""
    if stage == "symmetry_average":  # the closed group it averages over
        return {"ops": symmetry_average_group(p.symmetry_average).ops_text}
    own: dict[str, Any] = {"rings": p.rings, "punch": p.punch, "backfill": p.backfill,
                           "flatten": p.flatten}
    settings: dict[str, Any] = dataclasses.asdict(own[stage])
    if stage == "punch":
        modulation = Modulation.parse(p.modulation)
        settings["modulation"] = (None if modulation is None
                                  else dataclasses.asdict(modulation))
    return settings


#: The entry a record adds to a raw text input's identity when the file marks
#: voxels rejected that versions before took as measured: a digest of its last
#: column, read as the mask.  Those versions wrote no such entry, so their
#: results are made again; so are those made with another mask, which the
#: file's size and samples (:func:`_raw_identity`) can miss.  No other input
#: gets it: its records stay as they were.
_MASK_COLUMN = "mask_column"

_MASK_COLUMNS: dict[tuple[str | int, ...], str | None] = {}


def _file_version(path: Path) -> tuple[int, ...]:
    """What tells one version of the file *path* from another without reading
    it: the inode and the change time too, since a file put in this one's place
    can have its size and its date."""
    st = path.stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _mask_column(path: Path) -> str | None:
    """The digest of the mask column of the raw input *path*
    (:func:`nebula3d.io.hkl_reader.text_mask_digest`); None when it has none
    or cannot be read, which the load then reports."""
    try:
        key: tuple[str | int, ...] = (str(path), *_file_version(path))
        if key not in _MASK_COLUMNS:
            _MASK_COLUMNS[key] = text_mask_digest(path)
        return _MASK_COLUMNS[key]
    except (OSError, ValueError):
        return None


def _mask_reason(name: str) -> str:
    return f"{name} marks rejected voxels, and it was made with them taken as measured"


def _source_identity(src: Path, p: PipelineParams, paths: PipelinePaths) -> dict[str, Any]:
    """What a stage records of its input *src*: the raw input's identity,
    with the edge trim the load takes off it and :data:`_MASK_COLUMN`; or the
    stage output's."""
    if src == paths.input:
        identity: dict[str, Any] = {"raw": _raw_identity(src), "edge_trim": int(p.edge_trim)}
        if (mask := _mask_column(src)) is not None:
            identity[_MASK_COLUMN] = mask
        return identity
    return _output_identity(src)


def _without_mask_column(source: Mapping[str, Any]) -> dict[str, Any]:
    """*source* (:func:`_source_identity`) as versions recorded it that did
    not read a text file's mask."""
    return {k: v for k, v in source.items() if k != _MASK_COLUMN}


def stage_record(stage: str, p: PipelineParams, src: str | Path,
                 paths: PipelinePaths) -> dict[str, Any]:
    """The record *stage* writes into its output when it reads *src* with
    the settings *p* (:data:`_STAGE_RECORD_ATTR`)."""
    src = Path(src)
    record: dict[str, Any] = {
        "version": _STAGE_RECORD_VERSION,
        "stage": stage,
        "calculation": STAGE[stage].calculation,
        "source_file": src.name,
        "source": _source_identity(src, p, paths),
        "symmetry": _symmetry_setting(p),
        "settings": _stage_settings(stage, p),
    }
    if src == paths.input:
        record["edge_trim"] = int(p.edge_trim)
    if stage == "punch":
        # A regridded dataset: the punch counts the noise the regrid shares
        # between neighbouring voxels, by its σ's kind (only then recorded).
        noise = RegridNoise.read(paths.input)
        if noise is not None:
            record["regrid"] = noise.sigma
    return _canonical(record)


def _write_stage_record(path: Path, record: Mapping[str, Any]) -> None:
    _write_nebula3d_attrs(path, **{_STAGE_RECORD_ATTR: json.dumps(record, sort_keys=True)})


def _older_than(path: Path, src: Path) -> bool:
    """Whether *path* was written before *src* (False when either is not there)."""
    try:
        return path.stat().st_mtime < src.stat().st_mtime
    except OSError:
        return False


def _record_difference(recorded: Mapping[str, Any], expected: Mapping[str, Any],
                       src: Path) -> str | None:
    """Why the output's *recorded* inputs are not the *expected* ones (None
    when they are): the first thing that differs, in words.  The identity of
    an input that is not there (the raw input of a folder holding only the
    processed outputs) is not compared."""
    if recorded.get("version") != expected.get("version"):
        return "it was recorded by another version"
    if recorded.get("source_file") != expected.get("source_file"):
        return f"it was made from {recorded.get('source_file')}, not {expected.get('source_file')}"
    if recorded.get("edge_trim") != expected.get("edge_trim"):
        return (f"it was made with edge trim {recorded.get('edge_trim')}, "
                f"now {expected.get('edge_trim')}")
    if src.exists() and recorded.get("source") != expected.get("source"):
        if recorded.get("source") == _without_mask_column(expected.get("source") or {}):
            return _mask_reason(src.name)
        return f"{src.name} changed since it was made"
    if recorded.get("symmetry") != expected.get("symmetry"):
        return "it was made with another symmetry setting"
    if recorded.get("regrid") != expected.get("regrid"):
        if expected.get("regrid") and not recorded.get("regrid"):
            return ("its input is regridded, and the punch now counts the noise the regrid "
                    "shares between neighbouring voxels")
        return "it was made for another regrid of its input"
    if recorded.get("settings") != expected.get("settings"):
        was, now = recorded.get("settings") or {}, expected.get("settings") or {}
        changed = sorted(k for k in set(was) | set(now) if was.get(k) != now.get(k))
        if changed == ["ops"]:  # the symmetry average's closed group
            return "it was averaged over another Laue class"
        shown = ", ".join(changed[:3]) + (", …" if len(changed) > 3 else "")
        return f"it was made with other settings ({shown})"
    return None


def recorded_calculation(recorded: Mapping[str, Any]) -> int:
    """The number of the calculation a record says made its output: the first,
    1, for a record written before the numbers (THY-121)."""
    value = recorded.get("calculation", 1)
    return value if isinstance(value, int) and not isinstance(value, bool) else 1


def _output_ub(path: Path) -> np.ndarray | None:
    """The UB a stage output records, read from the file's metadata alone."""
    import h5py

    from nebula3d.io.mantid_nxs import nebula3d_group, read_ub_matrix

    try:
        with h5py.File(path, "r") as fh:
            root = fh.get("MDHistoWorkspace")
            if not isinstance(root, h5py.Group):
                return None
            return read_ub_matrix(root, nebula3d_group(root))
    except (OSError, KeyError, ValueError):
        return None


def _right_angled_cell(path: Path) -> bool:
    """Whether the stage output *path* is on a cell whose reciprocal axes meet
    at right angles (cubic, tetragonal, orthorhombic)."""
    ub = _output_ub(path)
    return ub is not None and reciprocal_axes_orthogonal(ub)


def _made_by_version(path: Path) -> tuple[int, ...] | None:
    """The package version a stage output records (``0.5.0`` → ``(0, 5, 0)``),
    or None when it records none that reads as one."""
    text = _read_text_attr(path, "version")
    if text is None:
        return None
    parts: list[int] = []
    for part in text.split("."):
        digits = "".join(c for c in part if c.isdigit()) if part[:1].isdigit() else ""
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def _right_angled_punch_since_215(path: Path) -> bool:
    """A punch made by number 1 that pull request 241 left as it was: on a
    right-angled cell (:func:`_right_angled_cell`) and written by 0.5.0 or
    later.  Before 0.5.0 (pull request 215) the punch recorded other peak
    widths on right-angled cells that are not cubic, so such a file is made
    again once; so is one whose version cannot be read."""
    made = _made_by_version(path)
    return made is not None and made >= (0, 5, 0) and _right_angled_cell(path)


def _turn_axis_kept(path: Path) -> bool:
    """A punch made by number 2 whose record (``<stem>_profile.json``) names no
    axis of a UB turn, or one along the turn: pull request 274 left it as it was.
    Read once per version of the record; one that does not read is made again.
    So is a punch with no record, or one older than the punch: the record was
    written last, so the run was stopped while the punch was half written."""
    record = path.with_name(f"{path.stem}_profile.json")
    try:
        return not _older_than(record, path) and _axis_along_turn(path, record,
                                                                  _file_version(record))
    except Exception:
        return False


@functools.lru_cache(maxsize=256)
def _axis_along_turn(path: Path, record: Path, _version: tuple[int, ...]) -> bool:
    """Whether [u v w] in the punch *path*'s *record*, if any, points as the turn
    does: the Cartesian ``axis`` n was always right, and (u, v, w) ∝ UBᵀ·n."""
    turn = json.loads(record.read_text(encoding="utf-8")).get("misorientation")
    if turn is None or turn.get("axis_uvw") is None:
        return True
    along = np.asarray(turn["axis"], dtype=np.float64) @ np.asarray(_output_ub(path))
    return bool(np.asarray(turn["axis_uvw"], dtype=np.float64) @ along > 0)


def _box_of(path: Path) -> tuple[tuple[NDArray[np.float64], ...], NDArray[np.float64]] | None:
    """The H, K and L axes and the UB of the volume file *path*, read from its
    header (a Mantid MDHistoWorkspace) or its ``/entry`` (the NeXus Viewer's
    layout), never its data; None when neither reads."""
    try:
        header = read_volume_header(path)
        return ((np.asarray(header.h_axis, dtype=np.float64),
                 np.asarray(header.k_axis, dtype=np.float64),
                 np.asarray(header.l_axis, dtype=np.float64)), header.ub_matrix)
    except Exception:
        pass
    try:
        import h5py

        from nebula3d.io.hkl_reader import load_ub_matrix

        with h5py.File(path, "r") as f:
            axes = tuple(np.array(f[f"entry/{n}_axis"], dtype=np.float64) for n in "hkl")
        return axes, load_ub_matrix(path)
    except Exception:
        return None


def _transformed_box(path: Path, source: Path | None, tapered: Collection[str]) -> tuple[
        tuple[NDArray[np.float64], ...], NDArray[np.float64]] | bool:
    """The H, K and L axes the ΔPDF *path* was transformed from and their UB:
    its input's axes cut by the recorded ``crop_hkl``, read from its input's
    header only (*source* when the caller has it, else the file its
    ``source_file`` names beside it).  True where its settings gave it no taper
    or a window shape not among *tapered*: the axes do not matter then.  False
    when they cannot be told so."""
    try:
        logs = load_delta_pdf(path, read_data=False).logs
        settings = delta_pdf_settings_from_config(str(logs.get("transform_config", "")))
    except Exception:
        return False
    if (settings.get("window_shape", "auto") not in tapered
            or settings.get("apodization", "gaussian") == "none"):
        return True
    if source is None:
        name = logs.get("source_file")
        source = path.parent / Path(str(name)).name if name else None
    box = None if source is None else _box_of(source)
    if box is None:
        return False
    axes, ub = box
    crop = settings.get("crop_hkl")
    if crop is not None:  # as the transform crops: |h| ≤ h_max on each axis
        kept = [np.where(np.abs(a) <= m)[0] for a, m in zip(axes, crop)]
        # The stamp holds 12 digits of h_max: a plane that close to it was in or out.
        unsure = any(((np.abs(a) != m) & np.isclose(np.abs(a), m, rtol=1e-11, atol=0)).any()
                     for a, m in zip(axes, crop))
        if unsure or any(k.size == 0 for k in kept):
            return False
        axes = tuple(a[k[0]:k[-1] + 1] for a, k in zip(axes, kept))
    return axes, ub


def _auto_window_kept(path: Path, source: Path | None = None) -> bool:
    """A ΔPDF made by number 1 that THY-113 P2-A left as it was.  That change
    made ``"auto"``'s window reach zero at the shortest reach of axes the
    lattice maps onto each other, on a box whose extents along them differ;
    it changed nothing else.  So a ΔPDF made with another window setting, or
    with no window, is kept; one made with ``"auto"`` is kept when its box has
    no such axes, whichever window it took (where the coverage ends inside the
    box an earlier ``"auto"`` could take the ellipsoid and this one the cut
    separable window)
    (:func:`~nebula3d.analysis.delta_pdf.unequal_axes_window_note`)."""
    box = _transformed_box(path, source, ("auto",))
    if isinstance(box, bool):
        return box
    (h, k, l_), ub = box
    return unequal_axes_window_note((h, k, l_), ub) is None


def _odd_box_kept(path: Path, source: Path | None = None) -> bool:
    """A ΔPDF whose window D-NEBULA3D-0034 did not move: no taper, the ellipsoid
    by setting, or an odd number of points along every axis.  On an even axis
    some of ``"auto"``'s are made again once with the same result, a hexagonal
    cell's for one."""
    box = _transformed_box(path, source, ("auto", "separable"))
    return box if isinstance(box, bool) else all(len(a) % 2 for a in box[0])


#: From this number on a ΔPDF without a cell records the operations its window
#: took (``window_symmetry``): with none recorded, it took none that move an axis.
WINDOW_RECORDED_SINCE = 4

#: Symmetry operations as HKL matrices, or None for none.
Operations: TypeAlias = "tuple[NDArray[np.int64], ...] | None"


def usable_operations(source: str | Path, *, window: bool = True
                      ) -> tuple[Operations, str | None]:
    """The symmetry operations *source* gives, the text of a ΔPDF's
    ``window_symmetry`` or the path of a volume file that declares them, and
    why they are not taken: they do not read, make no point group or, for the
    *window*, are :func:`~nebula3d.analysis.delta_pdf.too_large_to_shape` it
    (then None and the reason).  A run and the Q-R page take a stage output's so."""
    try:
        ops = (read_symmetry_ops(source) if isinstance(source, Path)
               else parse_symmetry_ops(source) if source else None)
        if ops is not None:
            point_group(ops)
            if window and (reason := too_large_to_shape(ops)) is not None:
                return None, reason
    except (ValueError, OSError) as exc:
        return None, str(exc)
    return ops, None


def shaping_operations(symmetry: GridSymmetry | None, p: PipelineParams, source: Path,
                       progress: ProgressFn | None = None) -> Operations:
    """The operations of *symmetry*, which the raw input *source* was taken with
    (:func:`input_symmetry`), for the window: None, and *progress* says why,
    when they are :func:`~nebula3d.analysis.delta_pdf.too_large_to_shape` it."""
    if symmetry is None:
        return None
    reason = too_large_to_shape(symmetry.ops)
    if reason is None:
        return symmetry.ops
    auto = str(p.symmetry).strip().lower() == "auto"
    _emit(progress, "pdf", "progress", None, IGNORED_OPERATIONS.format(
        name=source.name if auto else "the run's setting", reason=reason))
    return None


def window_operations(p: PipelineParams, vol: HKLVolume, src: Path, raw: Path, *,
                      progress: ProgressFn | None = None) -> Operations:
    """The symmetry operations declared for the ΔPDF's input *vol*, read from
    *src*, when it has no cell (the transform's ``symmetry_ops``); None with a
    cell, whose lattice the UB gives, and when none are declared.

    The *raw* input's are those the run took it with (:func:`input_symmetry`:
    none where its grid does not have what the file declares); a stage output
    declares those its data carry, and one whose operations are not usable
    (:func:`usable_operations`) is taken without them, which *progress* says."""
    if not no_cell(vol.ub_matrix):
        return None
    if src != raw:
        ops, reason = usable_operations(src)
        if reason is not None:
            _emit(progress, "pdf", "progress", None,
                  IGNORED_OPERATIONS.format(name=src.name, reason=reason))
        return ops
    return shaping_operations(input_symmetry(vol, p, src), p, src, progress)


#: Said by a run, and by the Q-R page, of operations it does not take.
IGNORED_OPERATIONS = "ignoring the symmetry {name} declares: {reason}"


def recorded_operations(path: Path) -> str:
    """The operations the ΔPDF *path* records its window took, the text of its
    log ``window_symmetry``; ``""`` for none.  A log that is not one text (a
    number, two values) gives words that read as no operation."""
    import h5py

    text = load_delta_pdf(path, read_data=False).logs.get("window_symmetry")
    if isinstance(text, str) and text:
        return text
    with h5py.File(path, "r") as f:
        there = "MDHistoWorkspace/experiment0/logs/window_symmetry" in f
    return "not one text" if there else ""


def records_operations(record: str, ops: Operations) -> bool:
    """Whether a ΔPDF without a cell with the *record* of its window's
    operations (:func:`recorded_operations`) took *ops*.  Those that move no
    axis are not recorded; a record that does not read is of other ones."""
    recorded, reason = usable_operations(record)

    def group(of: Operations) -> set[bytes]:
        if of is None or not move_axes(of):
            return set()
        return {m.tobytes() for m in point_group(of)}
    return reason is None and group(recorded) == group(ops)


def _operations_difference(pdf_path: Path, p: PipelineParams, source: Path,
                           raw: Path) -> str | None:
    """Why the window of the ΔPDF *pdf_path* is not the one of the operations
    its input *source* gives now (None when it is, with a cell, or when the
    input's header does not read).  Compared as they are, since a file can be
    changed and keep its date and its record.  A text file has no header, no
    cell and no operations of its own: the settings' are taken as given, for
    a grid that does not have them stops the run."""
    box = _box_of(source)
    text = source.suffix.lower() in _ASCII_SUFFIXES
    if not text and (box is None or not no_cell(box[1])):
        return None
    try:
        if box is None:
            given = str(p.symmetry or "none").strip()
            ops, _ = usable_operations("" if given.lower() in {"none", "auto"} else given)
        else:  # its operations are asked of the grid alone
            (h, k, l_ax), ub = box
            grid = VolumeHeader((h.size, k.size, l_ax.size), h, k, l_ax, ub,
                                sigma_estimated=False)
            ops = window_operations(p, cast(HKLVolume, grid), source, raw)
    except ValueError:  # the raw input's do not read: the run stops on them
        ops = None
    if records_operations(recorded_operations(pdf_path), ops):
        return None
    return f"it records other symmetry operations than {source.name} gives now"


def _in_angstrom(path: Path, _source: Path | None = None) -> bool:
    """A ΔPDF whose volume has a cell: its axes were, and are, in Å."""
    try:
        return load_delta_pdf(path, read_data=False).units == ("Å", "Å", "Å")
    except Exception:
        return False


def _backfill_without_nan(path: Path, _source: Path | None = None) -> bool:
    """A backfill made by number 1 that the fill of masked NaN left as it was:
    every voxel its mask calls measured holds a number.

    Number 1 skipped a masked voxel stored as NaN or infinity and marked it as
    measured, so the fault shows in its output: nothing after the fill (the
    symmetry sharing writes finite voxels only) replaces such a value, and the
    file stores it as it is, whatever the run's precision.  The direct-beam
    fill does replace it, with what number 2 writes there.  A file with none
    was therefore made as number 2 makes it.  The converse does not hold: NaN
    the raw input itself calls measured (an HDF5 file without a mask) stays,
    outside the punched holes, with either number, and looks the same here.
    Such a backfill is made again once, with the same result.  The values and
    the mask are read, a chunk's worth of planes at a time, once per version of
    the file; a file where either does not read is made again."""
    try:
        return not _nan_marked_measured(path, _file_version(path))
    except Exception:
        return False


@functools.lru_cache(maxsize=256)
def _nan_marked_measured(path: Path, _version: tuple[int, ...]) -> bool:
    """Whether the volume file *path*, in this version of it, holds a NaN or an
    infinity at a voxel its mask calls measured."""
    import h5py

    with h5py.File(path, "r") as fh:
        signal, mask = (fh[f"MDHistoWorkspace/data/{name}"] for name in ("signal", "mask"))
        step = signal.chunks[0] if signal.chunks else 1
        for lo in range(0, signal.shape[0], step):
            measured = mask[lo:lo + step] == 0
            if (measured & ~np.isfinite(signal[lo:lo + step])).any():
                return True
    return False


#: Raises of a stage's number that left some of its earlier outputs as they
#: were, bit for bit: (stage, the number raised to) → whether the output at a
#: path, made from the input at the second path when the caller knows it, is
#: one of them.  An output made by an earlier number stays valid when every
#: raise since passes its test (read from the files' metadata or the record
#: beside them, cheaply, but for the backfill's, which reads the values once);
#: else it is made again.  Each entry's claim is checked by the hashes of the
#: pull request that raised the number (:data:`nebula3d.stages.CALCULATION_HISTORY`).
_RAISES_THAT_KEPT: dict[tuple[str, int], Callable[[Path, Path | None], bool]] = {
    # Pull request 241 changed the own-width footprint on oblique cells only.
    # (Nor a punch made with another footprint than "own"; but no hashes were
    # taken of those, so on an oblique cell it is made again, once.)
    ("punch", 2): lambda out, _source: _right_angled_punch_since_215(out),
    # Pull request 274 turned the recorded axis of a UB turn round where it pointed
    # the opposite way: no voxel moved.
    ("punch", 3): lambda out, _source: _turn_axis_kept(out),
    # THY-113 P2-A changed the automatic window on unequally extended boxes only.
    ("pdf", 2): _auto_window_kept,
    # Only the axes of a volume without a cell changed: a, b, c in place of 2π Å.
    ("pdf", 3): _in_angstrom,
    # Only the window of a volume without a cell; which of them kept theirs is not asked.
    ("pdf", 4): _in_angstrom,
    # Only the separable taper along an even axis moved.
    ("pdf", 5): _odd_box_kept,
    # Masked voxels stored as NaN are filled: nothing else moved.
    ("backfill", 2): _backfill_without_nan,
}


def calculation_difference(stage: str, made: int, out: Path,
                           source: Path | None = None) -> str | None:
    """Why an output of *stage* made by its calculation number *made* is not
    the one this version makes (None when it is, or when every raise since
    left it as it was: :data:`_RAISES_THAT_KEPT`, given the output's input
    *source* when the caller knows it)."""
    now = STAGE[stage].calculation
    if made == now:
        return None
    name = STAGE[stage].log_name
    if made > now:
        return (f"it was made by a later version of the {name} (calculation {made}; "
                f"this version has {now})")
    if all(_RAISES_THAT_KEPT.get((stage, n), lambda _o, _s: False)(out, source)
           for n in range(made + 1, now + 1)):
        return None
    return f"the {name} has changed since it was made (calculation {made}, now {now})"


def stored_precision(path: Path) -> str:
    """The storage precision an output was written in (its NEBULA3D group's
    ``dtype``): float64 when it records none, as files did before."""
    text = _read_text_attr(path, "dtype")
    return text if text in ("float32", "float64") else "float64"


def precision_difference(path: Path, p: PipelineParams) -> str | None:
    """Why an output written in another storage precision than the run's is not
    the run's (None when it is the same)."""
    made = stored_precision(path)
    if made == p.precision:
        return None
    return f"it was computed in {made}, and this run computes in {p.precision}"


def stage_staleness(stage: str, p: PipelineParams, src: str | Path, out: str | Path,
                    paths: PipelinePaths) -> str | None:
    """Why the existing output *out* of the cleanup *stage* would not follow
    from its input *src* with the settings *p* (None when it does, and a
    resumed run reuses it).

    It does not when it records no inputs (:data:`NO_RECORD_REASON`), when it
    is older than a stage output it reads (made before that stage last ran),
    when its record differs from the one the stage would write now
    (:func:`stage_record`): another input, edge trim, symmetry or settings;
    when another number of the stage's calculation made it
    (:func:`calculation_difference`); or when it was written in another
    storage precision than the run's (:func:`precision_difference`).
    """
    src, out = Path(src), Path(out)
    recorded = read_stage_record(out)
    if recorded is None:
        return NO_RECORD_REASON
    if src != paths.input and _older_than(out, src):
        return f"it is older than {src.name}"
    expected = stage_record(stage, p, src, paths)
    if not paths.input.exists() and "regrid" in recorded:
        expected = {**expected, "regrid": recorded["regrid"]}  # no raw input to judge by
    return (_record_difference(recorded, expected, src)
            or calculation_difference(stage, recorded_calculation(recorded), out)
            or precision_difference(out, p))


def share_ring_removal(out: HKLVolume, input_mask: np.ndarray, symmetry: GridSymmetry, *,
                       progress: ProgressFn | None = None) -> None:
    """Make the ring stage's output as symmetric as its input, in place.

    The ring models work plane by plane in one stacking direction (sectors of
    0kl planes stacked along H, for the pooled model), which an operation that
    mixes the grid axes does not respect: on symmetrised hexagonal data the
    subtraction differed between equivalent voxels in the Al shells, enough
    to break the ΔPDF's six-fold symmetry visibly.  The voxels the
    stage masks (azimuthally under-sampled spokes) are closed under the group,
    and the ring-removed values averaged over each orbit
    (:meth:`GridSymmetry.orbit_mean`), the symmetric part of the subtraction.
    """
    dropped = input_mask & ~out.mask
    out.mask = out.mask & ~symmetry.orbit_any(dropped)
    n = symmetry.orbit_mean(out.data, out.mask & np.isfinite(out.data))
    _emit(progress, "rings", "progress", None,
          f"ring removal averaged over {symmetry.order} symmetry operations ({n:,} voxels)")


def finish_ring_stage(out: HKLVolume, input_mask: np.ndarray, p: PipelineParams,
                      src: str | Path, paths: PipelinePaths, *,
                      progress: ProgressFn | None = None) -> None:
    """Finish the ring stage: make its output *out* as symmetric as its input
    *src* (the symmetry it declares, or the raw input's: :func:`share_ring_removal`
    with *input_mask*, the input's mask), save it, declare its symmetry, record
    what it was made from (:func:`stage_record`), and write the ring
    diagnostics.  Shared by :func:`run_pipeline` and the browser's out-of-band
    ring stage (``nebula3d.webbridge.run_async``)."""
    symmetry = input_symmetry(out, p, src, fallback=paths.input, progress=progress,
                              stage="rings")
    if symmetry is not None:
        share_ring_removal(out, input_mask, symmetry, progress=progress)
    made_from = stage_record("rings", p, src, paths)
    ring_diagnostics = getattr(out, "_ring_diagnostics", None)
    with whole_file(paths.ringremoved, paths.ring_diagnostics_json) as part:
        nebula3d.save(out, part, compression=working_compression())
        _declare_symmetry(part, symmetry)
        _write_stage_record(part, made_from)
        if ring_diagnostics is not None:
            write_global_ring_diagnostics(ring_diagnostics,
                                          part.with_name(paths.ring_diagnostics_json.name))


def load_input(path: str | Path, p: PipelineParams, *,
               progress: ProgressFn | None = None, stage: str = "rings") -> HKLVolume:
    """Load the raw input in the run's precision and trim its coverage edge.

    With a declared symmetry (``p.symmetry``) the trim is shared across each
    symmetry orbit.
    """
    vol = nebula3d.load(path, dtype=p.np_dtype())
    symmetry = input_symmetry(vol, p, path, progress=progress, stage=stage)
    n = trim_coverage_edge(vol, p.edge_trim, symmetry=symmetry)
    if n:
        shared = ("" if symmetry is None else
                  f", shared across {symmetry.order} symmetry operations")
        _emit(progress, stage, "progress", None,
              f"trimmed {n:,} voxels at the edge of the measured coverage "
              f"(edge_trim={p.edge_trim}{shared})")
    return vol


# ---------------------------------------------------------------------------
# Stage 0 — symmetry average (optional)
# ---------------------------------------------------------------------------
class SymmetryAverageError(ValueError):
    """The symmetry average cannot run as asked: no Laue class, one the viewer
    would not read, operations that do not map the grid onto itself or are no
    symmetries of the cell.  The message says why and what to change."""


#: The symmetry average's record in its output: a JSON text attribute of the
#: file's NEBULA3D group (what was asked and what came of it), beside the
#: ``symmetry`` and ``symmetry_ops`` it declares (:func:`read_symmetry_average`).
_SYMMETRY_AVERAGE_ATTR = "symmetry_average"


def symmetry_average_group(params: SymmetryAverageParams) -> LaueGroup:
    """The Laue group the symmetry average averages over: *params*' Laue class,
    closed as the NeXus Viewer closes it (:func:`nebula3d.symmetry.laue_group`).

    :class:`SymmetryAverageError` without a Laue class, for one the viewer
    would not read, and for the identity alone (Laue class 1), which averages
    nothing.
    """
    if params.laue is None or not str(params.laue).strip():
        raise SymmetryAverageError(
            "The symmetry average needs the sample's Laue class: choose a preset such as "
            "6/mmm, or give generators such as h+k,-h,l; -k,-h,-l; -h,-k,-l.")
    try:
        group = laue_group(params.laue)
    except ValueError as exc:
        raise SymmetryAverageError(f"Laue class {params.laue!r}: {exc}") from exc
    if group.order < 2:
        raise SymmetryAverageError(
            "Laue class 1, the identity alone, averages nothing: choose the sample's Laue "
            "class, or switch the symmetry average off.")
    return group


def symmetrize(vol: HKLVolume, params: SymmetryAverageParams | None = None, *,
               progress: ProgressFn | None = None,
               group: LaueGroup | None = None) -> HKLVolume:
    """Average *vol* over its Laue class, **in place**, and return it.

    The NeXus Viewer's rules throughout (:func:`nebula3d.symmetry.symmetry_average`):
    the generators closed into a group, the operations exact on the grid, and
    every voxel the equal-weight mean of the measured voxels among its
    equivalents, an orbit with any measured voxel measured.  Refused
    (:class:`SymmetryAverageError`) when the axes are not uniform, an operation
    does not map the grid onto itself, or the operations change the cell's
    metric by more than :data:`~nebula3d.symmetry.METRIC_TOLERANCE` (2 %, the
    viewer's warning: they are then no symmetries of this lattice, and the
    average would pool voxels at different |Q|) — unless
    ``allow_metric_change`` asks to proceed anyway, which the log and the
    record (``metric_warning``) then say.  Without a UB (the identity,
    NEBULA3D's "unknown") the metric is not checked.  What was done is attached
    as ``vol._symmetry_average`` (the stage writes it into its output).
    """
    params = params or SymmetryAverageParams()
    group = group if group is not None else symmetry_average_group(params)
    _emit(progress, "symmetry_average", "start", 0.0,
          f"symmetry average over {group.label} ({group.order} operations)")
    try:
        check_uniform_axes(vol)
        sym = GridSymmetry.for_volume(vol, group.ops)
    except ValueError as exc:
        raise SymmetryAverageError(
            f"The {group.label} operations cannot average this volume: {exc}. They must send "
            "voxel centres onto voxel centres: equal steps along the axes an operation "
            "mixes (H and K for the hexagonal, trigonal and tetragonal classes, all three "
            "for the cubic ones) and a bin centred at 0 on each axis. Re-bin the volume, or "
            "choose a Laue class whose operations fit its grid.") from exc
    ub = np.asarray(vol.ub_matrix, dtype=np.float64)
    change = None if np.array_equal(ub, np.eye(3)) else metric_change(group.ops, ub)
    warning = None
    if change is not None and change > METRIC_TOLERANCE:
        if not params.allow_metric_change:
            raise SymmetryAverageError(
                f"The {group.label} operations change this cell's metric by up to "
                f"{100 * change:.0f}% (more than {100 * METRIC_TOLERANCE:g}%): they are not "
                "symmetries of this lattice, and averaging over them would pool voxels at "
                "different |Q|. Check the Laue class and its setting (the trigonal and "
                "hexagonal classes are on hexagonal axes), or, to average over them anyway, "
                "switch on \"Proceed despite the metric change\" (the symmetry average's "
                "Advanced settings).")
        warning = (f"the {group.label} operations change this cell's metric by up to "
                   f"{100 * change:.0f}% (more than {100 * METRIC_TOLERANCE:g}%): they are not "
                   "symmetries of this lattice, and voxels at different |Q| were pooled; "
                   "averaged anyway, as \"Proceed despite the metric change\" asked")
        _emit(progress, "symmetry_average", "progress", None, f"⚠ {warning}")
    stats = symmetry_average(vol, sym)
    grid = None if stats.index_maps is None else _grid_warning(vol, group, stats.index_maps)
    if grid is not None:
        _emit(progress, "symmetry_average", "progress", None, f"⚠ {grid}")
    record: dict[str, Any] = {
        "laue": group.label, "generators": group.generators, "order": group.order,
        "metric_change": change, "measured_before": stats.measured_before,
        "measured_after": stats.measured_after, "filled": stats.filled,
        "orbits": stats.orbits, "r_int": stats.r_int,
        "sigma_defaulted": stats.sigma_defaulted,
    }
    if warning is not None:
        record["metric_warning"] = warning[0].upper() + warning[1:] + "."
    if grid is not None:
        record["grid_warning"] = grid[0].upper() + grid[1:] + "."
    setattr(vol, "_symmetry_average", record)
    metric = ("metric not checked: no UB" if change is None
              else f"metric (UB) kept to {100 * change:.2f}%" if warning is None
              else f"⚠ metric (UB) changed by up to {100 * change:.0f}%, averaged anyway "
                   "as asked")
    agree = ("" if stats.r_int is None
             else f"; measured equivalents agreed to R_int = {stats.r_int:.3f}")
    _emit(progress, "symmetry_average", "done", 1.0,
          f"averaged over {group.label}: {group.order} operations, pooled with equal weight "
          f"({metric}); {stats.measured_before:,} measured voxels, {stats.filled:,} more "
          f"filled from their equivalents{agree}")
    return vol


def _grid_warning(vol: HKLVolume, group: LaueGroup, why: str) -> str:
    """The warning for a grid whose rounded index maps are no group (THY-132):
    the operations accepted it, but they do not carry its voxels onto each
    other consistently (*why*, :func:`nebula3d.symmetry.index_maps_not_a_group`).
    The average is taken anyway, slab by slab in order; the owner's decision
    of 2026-12-12 keeps accepting such grids.  The steps are named only where
    they differ along the axes the operations mix; equal steps alone do not
    make the maps a group, nor does a grid merely centred on Q = 0 (bins half
    a step off it are refused), so the advice asks for equal steps and a
    voxel centred at Q = 0 on each of those axes."""
    names = "HKL"
    mixed = sorted({i for m in group.ops for i in range(3) for j in range(3)
                    if i != j and m[i, j] != 0} | {j for m in group.ops for i in range(3)
                                                    for j in range(3) if i != j and m[i, j] != 0})
    axes = [np.asarray(a, dtype=np.float64) for a in (vol.h_axis, vol.k_axis, vol.l_axis)]
    steps = {i: abs(float(axes[i][-1]) - float(axes[i][0])) / (axes[i].size - 1)
             for i in mixed if axes[i].size > 1}
    along = " and ".join(names[i] for i in mixed) or "the axes the operations mix"
    differ = ""
    if len(steps) > 1 and max(steps.values()) - min(steps.values()) > 1e-12 * max(steps.values()):
        pct = 100.0 * (max(steps.values()) - min(steps.values())) / min(steps.values())
        shown = ", ".join(f"{names[i]} {v:.7g}" for i, v in steps.items())
        differ = (f"; its steps along {along} differ by "
                  f"{f'{pct:.0f}' if pct >= 10 else f'{pct:.2g}'} % ({shown} r.l.u.)")
    return (f"the {group.label} operations do not carry this grid's voxels onto each other "
            f"consistently: {why}{differ}. The average was taken anyway, slab by slab in "
            "order, but some voxels may be averaged with equivalents one or more voxels off, "
            "and some left unaveraged. To average exactly, re-bin the volume with equal steps "
            f"along {along} and a voxel centred at Q = 0 on each of them (an odd number of "
            "voxels, centred on 0)")


def _reused_grid_warning(path: Path, group: LaueGroup) -> str | None:
    """The warning (:func:`_grid_warning`) for a volume averaged already, from
    its axes alone (no data read): a symmetry average a run reuses (what the
    run that made it said, said again, for files made before the warning
    too), or an input that declares it was averaged (*group* then the
    operations it declares, with their name).  Either file layout (a Mantid
    MDHistoWorkspace header, the NeXus Viewer's ``/entry``).  None when the
    maps are a group, or the axes or the operations cannot be read."""
    from types import SimpleNamespace

    import h5py

    from nebula3d.io.mantid_nxs import read_volume_header
    from nebula3d.symmetry import index_maps_not_a_group

    try:
        axes: tuple[np.ndarray, ...]
        try:
            header = read_volume_header(path)
            axes = (header.h_axis, header.k_axis, header.l_axis)
        except (OSError, ValueError, KeyError):
            with h5py.File(path, "r") as f:
                axes = tuple(np.array(f[f"entry/{n}_axis"], dtype=np.float64) for n in "hkl")
        grid = SimpleNamespace(h_axis=axes[0], k_axis=axes[1], l_axis=axes[2],
                               shape=tuple(int(np.asarray(a).size) for a in axes))
        why = index_maps_not_a_group(GridSymmetry.for_volume(grid, group.ops))  # type: ignore[arg-type]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None if why is None else _grid_warning(grid, group, why)  # type: ignore[arg-type]


def _declared_grid_warning(path: Path) -> str | None:
    """:func:`_reused_grid_warning` for an input that declares the symmetry it
    was averaged over (its ``symmetry_ops`` and name); None when it declares
    none or they cannot be read."""
    from nebula3d.symmetry import _triplet

    declared = declared_group(path)
    try:
        ops = read_symmetry_ops(path)
    except (OSError, ValueError):
        return None
    if declared is None or not ops:
        return None
    group = LaueGroup(label=declared[0], generators="; ".join(_triplet(m) for m in ops),
                      ops=tuple(np.asarray(m, dtype=np.int64) for m in ops))
    return _reused_grid_warning(path, group)


def declared_group(path: str | Path) -> tuple[str, int] | None:
    """The name and order of the symmetry the file *path* declares it was
    averaged over (its ``symmetry`` and ``symmetry_ops``), or None when it
    declares none or is not there.  The identity alone (an unsymmetrized
    NeXus Viewer export declares ``h,k,l``) declares none."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        ops = read_symmetry_ops(path)
    except (OSError, ValueError):
        return None
    if ops is None or len(ops) < 2:
        return None
    import h5py

    from nebula3d.io.hkl_reader import declared_attrs

    raw: object = None
    try:
        with h5py.File(path, "r") as fh:
            attrs = declared_attrs(fh)
            raw = attrs.get("symmetry") if attrs is not None else None
    except OSError:
        raw = None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    label = str(raw).strip() if raw is not None else ""
    return (label or group_label(ops)), len(ops)


def resolve_symmetry_average(
    p: PipelineParams, input_path: str | Path,
) -> tuple[PipelineParams, str | None]:
    """The settings a run of *input_path* takes for the symmetry average.

    An input that declares a symmetry was averaged already (a NeXus Viewer
    export): unless ``reaverage`` asks for another average, the stage passes it
    through, as if switched off, and its declared symmetry applies to the
    stages after it.  Returns the settings (*p* itself when nothing changes)
    and the log line that says so (None when nothing changes).
    """
    if not p.symmetry_average_enabled or p.symmetry_average.reaverage:
        return p, None
    declared = declared_group(input_path)
    if declared is None:
        return p, None
    label, order = declared
    laue = p.symmetry_average.laue
    asked = (f"; switch on \"Average again\" to average it over {str(laue).strip()} as well"
             if laue and str(laue).strip() else "")
    notice = (f"{Path(input_path).name} declares {label} ({order} operations): it is "
              f"symmetrized already, so the symmetry average passes it through{asked}")
    return dataclasses.replace(p, symmetry_average_enabled=False), notice


def read_symmetry_average(path: str | Path) -> dict[str, Any] | None:
    """What the symmetry average that wrote *path* did (its record: the Laue
    class, the metric change, the voxels measured before and after, R_int, the
    input it read and the edge trim it took), or None when *path* records none."""
    import h5py

    try:
        with h5py.File(path, "r") as fh:
            grp = fh.get(_FLATTEN_SETTINGS_GROUP)
            raw = grp.attrs.get(_SYMMETRY_AVERAGE_ATTR) if isinstance(grp, h5py.Group) else None
    except OSError:
        return None
    if raw is None:
        return None
    try:
        record = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _symmetrized_staleness(p: PipelineParams, paths: PipelinePaths) -> str | None:
    """Why the symmetry average's existing output would not follow from the
    raw input with the settings *p* (None when it does): its record
    (:func:`stage_staleness`) names another input, edge trim, symmetry or
    Laue class, so an output made over another Laue class is made again
    rather than reused.  One made despite a metric change (its average's
    ``metric_warning``) does not follow for a run that does not allow one:
    that run refuses, as it would have made none."""
    reason = stage_staleness("symmetry_average", p, paths.input, paths.symmetrized, paths)
    if reason is not None:
        return reason
    averaged = read_symmetry_average(paths.symmetrized) or {}
    if averaged.get("metric_warning") and not p.symmetry_average.allow_metric_change:
        return "it was averaged despite a metric change, which this run does not allow"
    return None


def _write_symmetry_average(path: Path, group: LaueGroup, record: dict[str, Any]) -> None:
    """Declare in the stage's output the operations it averaged over, as the
    NeXus Viewer's export does (``symmetry``: the class's name or "custom";
    ``symmetry_ops``: the closed group; ``source_file``), and record what was
    done (``symmetry_average``, JSON)."""
    _write_nebula3d_attrs(path, symmetry=group.label, symmetry_ops=group.ops_text,
                          source_file=str(record.get("source_file", "")),
                          **{_SYMMETRY_AVERAGE_ATTR: json.dumps(record, sort_keys=True)})


# ---------------------------------------------------------------------------
# Stage 1 — powder-ring removal (per-slice driver)
# ---------------------------------------------------------------------------
# The pure per-plane unit of work (_process_ring_plane) and its helpers live in
# nebula3d._ringplane, shared verbatim with the browser ring workers; they are
# re-imported above.  Threads do not help (the per-patch fitting is
# Python-heavy and GIL-bound), so ``remove_rings`` distributes planes across a
# *process* pool on native CPython.  The worker function and its context must be
# module-level (picklable); the volume + coordinate grids are shipped once per
# worker through the initializer, and only a plane index crosses per task.


def _drop_sigma(vol: HKLVolume) -> HKLVolume:
    """Replace ``sigma`` with a zero-stride broadcast view, freeing a full array.

    Only the ring/backfill stages consult ``sigma``; the ΔPDF and back-FFT check
    do not.  Swapping in a broadcast zero (the same pattern ``invert_delta_pdf``
    already uses) lets the real per-voxel error array be reclaimed before those
    stages' FFT transients allocate — one volume-sized float64 saved at peak.
    """
    return dataclasses.replace(
        vol, sigma=np.broadcast_to(vol.data.dtype.type(0.0), vol.data.shape))


# Populated once per worker process by the pool initializer (so the volume and
# grids are pickled once per process, not once per plane).
_RING_CTX: dict[str, object] = {}


def _ring_worker_init(*ctx: object) -> None:
    keys = ("vol", "cfg", "p", "min_voxels", "q_range", "ring_centers",
            "ring_halfwidths", "ring_ceilings", "q_full", "phi_full", "policy")
    _RING_CTX.clear()
    _RING_CTX.update(zip(keys, ctx))


def _ring_worker_run(ip: int) -> _PlaneResult:
    # A worker process runs under the run's policy, sent with its work: a
    # spawned one would start from the environment's.
    c = _RING_CTX
    with use_policy(c["policy"]):  # type: ignore[arg-type]
        return _process_ring_plane(
            ip, c["vol"], c["cfg"], c["p"], c["min_voxels"], c["q_range"],  # type: ignore[arg-type]
            c["ring_centers"], c["ring_halfwidths"], c["ring_ceilings"],  # type: ignore[arg-type]
            c["q_full"], c["phi_full"],  # type: ignore[arg-type]
        )


def _ring_pool_context() -> tuple[Any, bool]:
    """Return ``(mp_context, is_fork)`` for the ring pool.

    ``fork`` is cheap — workers inherit the already-imported numpy/scipy and the
    volume via copy-on-write, so startup is near-instant — and is used on Linux
    (the typical server).  Elsewhere (macOS/Windows) fork is unsafe with native
    BLAS, so ``spawn`` is used, which re-imports and pickles and therefore has a
    much larger fixed startup cost (reflected in the parallel floor below).
    """
    import multiprocessing as mp

    if sys.platform.startswith("linux"):
        try:
            return mp.get_context("fork"), True
        except ValueError:
            pass
    return mp.get_context("spawn"), False


def _resolve_ring_workers(
    requested: int | None, n_planes: int, n_voxels: int, parallel_floor: int,
    is_fork: bool, policy: RunPolicy | None = None,
) -> int:
    """Choose the ring-removal worker-process count (1 = serial in-process).

    Serial when the run policy allows no processes (Pyodide/WASM has none) or
    when there are too few planes to bother.  In the **auto** case the pool is
    used only under a ``fork`` start method (Linux): fork shares the volume with
    workers copy-on-write, so startup is near-free and the win is real.  Under
    ``spawn`` (macOS/Windows) each worker re-imports scipy and receives a pickled
    copy of the whole volume — measured to cost *more* than the compute saved
    even for large volumes — so auto stays serial there.  An explicit count
    (the ``max_workers`` arg) is honoured on any platform, for callers who
    know their volume/RAM justify it, up to ``NEBULA3D_THREADS`` when that
    (or one of its old names, ``NEBULA3D_RING_THREADS`` and
    ``NEBULA3D_RING_WORKERS``) is set.  The auto path also skips volumes
    below *parallel_floor* voxels and caps workers so the per-worker volume
    copies (~5 volume-sized arrays: data, sigma, mask, |Q|, φ) stay within a
    memory budget.  ``NEBULA3D_THREADS`` caps the count either way; unset,
    the count is this rule's own.
    """
    policy = current_policy() if policy is None else policy
    if not policy.processes:          # Pyodide: no processes, no real threads
        return 1
    if n_planes < 4:                  # pool startup not worth it
        return 1

    explicit = requested is not None
    if requested is None:
        requested = os.cpu_count() or 1
    workers = max(1, int(requested))

    if not explicit:
        if not is_fork or n_voxels < parallel_floor:
            return 1
        bytes_per_worker = n_voxels * (8 + 8 + 1 + 8 + 8)  # data+sigma+mask+q+phi
        budget = 8_000_000_000  # ~8 GB across all worker copies (native server)
        mem_cap = max(1, budget // max(bytes_per_worker, 1))
        workers = min(workers, mem_cap)

    return policy.cap_workers(min(workers, n_planes))


@dataclass
class _RingStagePlan:
    """Everything the per-plane loop needs, computed once before it starts."""

    cfg: _SliceConfig
    q_range: tuple[float, float]
    axis_values: np.ndarray
    n: int
    ring_centers: np.ndarray | None
    ring_halfwidths: np.ndarray | None
    ring_ceilings: np.ndarray | None
    min_voxels: int
    dummy_model: Any


def _prepare_ring_stage(
    vol: HKLVolume, p: RingParams, progress: ProgressFn | None,
) -> _RingStagePlan:
    """Start emit + cross-stack shell confirmation + model probe (pre-loop).

    This is the only cross-plane part of the per-slice ring stage; everything
    after it is embarrassingly parallel.  Shared verbatim by the serial,
    process-pool, and async (browser worker pool) drivers.
    """
    cfg = _SLICE_CONFIGS[p.slice_axis.strip().upper()]
    q_range = (p.q_min, p.q_max)
    axis_values = getattr(vol, cfg.axis_attr)

    model_tag = (f"{p.ring_model}:{p.ring_radial_mode}"
                 if p.ring_model.strip().lower() == "parametric" else p.ring_model)
    _emit(progress, "rings", "start", 0.0,
          f"ring removal [{model_tag}]: {axis_values.size} {cfg.axis_name} "
          f"planes (plane={cfg.plane}, |Q| {q_range})")

    ring_centers = ring_halfwidths = ring_ceilings = None
    if p.confirm_rings:
        ring_centers, ring_halfwidths, ring_amps = confirm_ring_shells_across_h(
            vol, plane=cfg.plane, q_range=q_range)
        if p.ring_amp_cap > 0 and ring_amps.size:
            ring_ceilings = p.ring_amp_cap * ring_amps
        _emit(progress, "rings", "progress", 0.0,
              f"confirmed {ring_centers.size} ring shells across "
              f"{cfg.axis_name} (amp cap {p.ring_amp_cap}×)")

    dummy_model = _build_ring_model(p, cfg.plane, ring_centers, ring_halfwidths,
                                    ring_ceilings)
    return _RingStagePlan(
        cfg=cfg, q_range=q_range, axis_values=axis_values,
        n=int(axis_values.size), ring_centers=ring_centers,
        ring_halfwidths=ring_halfwidths, ring_ceilings=ring_ceilings,
        min_voxels=dummy_model.min_voxels_per_patch, dummy_model=dummy_model)


def _make_apply(
    res_data: np.ndarray, out_mask: np.ndarray, cfg: _SliceConfig, n: int,
    counters: dict[str, int], progress: ProgressFn | None, workers_label: str,
) -> Callable[[_PlaneResult], None]:
    """The order-independent plane-result applier (same for every driver)."""

    def _apply(result: _PlaneResult) -> None:
        ip, data_2d, mask_2d, skipped, err_msg = result
        _assign_plane(res_data, cfg, ip, data_2d)
        if mask_2d is not None:
            _assign_plane(out_mask, cfg, ip, mask_2d)
        if skipped:
            counters["skipped"] += 1
        if err_msg:
            _emit(progress, "rings", "progress", (counters["done"] + 1) / n,
                  f"{cfg.axis_name}[{ip}] fit failed ({err_msg}); left as-is")
        counters["done"] += 1
        if counters["done"] % 30 == 0 or counters["done"] == n:
            _emit(progress, "rings", "progress", counters["done"] / n,
                  f"{cfg.axis_name}[{counters['done']}/{n}] ({workers_label})")

    return _apply


class PlaneExecutor(Protocol):
    """A detached backend that can process ring planes out-of-process.

    The browser build implements this over a pool of Pyodide Web Workers
    (``webbridge._JsPlaneExecutor``); tests implement it in-process.  The
    executor must call ``apply_result`` for every plane it completes (any
    order — application is order-independent) and return the plane indices it
    could NOT complete for infrastructure reasons; the driver recomputes those
    in-process so a dying worker never changes the output.
    """

    def workers(self) -> int:
        """Number of ready workers (0 → the driver stays serial)."""
        ...

    async def run(
        self,
        context: RingWorkerContext,
        n_planes: int,
        get_task: Callable[[int], tuple[float, np.ndarray, np.ndarray]],
        apply_result: Callable[[_PlaneResult], None],
    ) -> list[int]:
        """Fan out planes; returns the ips that failed infrastructurally."""
        ...


#: Below this many planes the fan-out overhead beats the win.
_MIN_PARALLEL_PLANES = 8


def _ring_plane_axes(vol: HKLVolume, cfg: _SliceConfig) -> tuple[np.ndarray, np.ndarray]:
    """The two in-plane axes (volume order) for ``cfg``'s stack axis."""
    axes = {"h_axis": vol.h_axis, "k_axis": vol.k_axis, "l_axis": vol.l_axis}
    names = [a for a in ("h_axis", "k_axis", "l_axis") if a != cfg.axis_attr]
    return axes[names[0]], axes[names[1]]


async def remove_rings_async(
    vol: HKLVolume, params: RingParams | None = None, *,
    progress: ProgressFn | None = None,
    plane_executor: PlaneExecutor | None = None,
    sample: str | None = None,
) -> HKLVolume:
    """Async twin of :func:`remove_rings` for detached plane executors.

    Runs the identical per-plane computation (`_process_ring_plane` via the
    executor's workers), applies results through the identical
    order-independent applier, and recomputes any undelivered plane
    in-process — so the output is bit-identical to the serial driver by
    construction.  Falls back to :func:`remove_rings` entirely when the
    executor is absent/empty, the model is a global (whole-volume) one, or the
    stack is too small to be worth fanning out.
    """
    p = params or RingParams()
    per_plane = p.ring_model.strip().lower() in {"patched", "parametric"}
    n_planes = (int(getattr(vol, _SLICE_CONFIGS[p.slice_axis.strip().upper()]
                            .axis_attr).size) if per_plane else 0)
    k = plane_executor.workers() if plane_executor is not None else 0
    if (plane_executor is None or not per_plane or k < 1
            or n_planes < _MIN_PARALLEL_PLANES):
        return remove_rings(vol, p, progress=progress, sample=sample)

    plan = _prepare_ring_stage(vol, p, progress)
    cfg = plan.cfg
    res_data = np.empty_like(vol.data)
    out_mask = vol.mask.copy()
    counters = {"skipped": 0, "done": 0}
    _apply = _make_apply(res_data, out_mask, cfg, plan.n, counters, progress,
                         f"{k}-way")

    applied: set[int] = set()

    def apply_result(result: _PlaneResult) -> None:
        ip = result[0]
        if ip in applied:  # a confused executor must not double-count
            return
        applied.add(ip)
        _apply(result)

    def get_task(ip: int) -> tuple[float, np.ndarray, np.ndarray]:
        return (
            float(plan.axis_values[ip]),
            np.ascontiguousarray(_take_plane(vol.data, cfg, ip)),
            np.ascontiguousarray(_take_plane(vol.mask, cfg, ip)),
        )

    axis_a, axis_b = _ring_plane_axes(vol, cfg)
    context = RingWorkerContext(
        params=p, slice_axis=cfg.axis_name, q_range=plan.q_range,
        min_voxels=plan.min_voxels, axis_a=axis_a, axis_b=axis_b,
        ub_matrix=vol.ub_matrix, ring_centers=plan.ring_centers,
        ring_halfwidths=plan.ring_halfwidths, ring_ceilings=plan.ring_ceilings)

    # The workers never receive precomputed |Q|/φ grids: each plane recomputes
    # its own 2-D coordinates, documented bit-identical (the low-memory path).
    try:
        failed = list(await plane_executor.run(
            context, plan.n, get_task, apply_result))
    except Exception as exc:  # noqa: BLE001 - pool death must not sink the run
        _emit(progress, "rings", "progress", None,
              f"ring worker pool unavailable ({exc}); finishing serially")
        failed = []

    # Recompute every undelivered plane in-process (identical computation).
    for ip in range(plan.n):
        if ip not in applied:
            apply_result(_process_ring_plane(
                ip, vol, cfg, p, plan.min_voxels, plan.q_range,
                plan.ring_centers, plan.ring_halfwidths, plan.ring_ceilings,
                None, None))
    del failed  # superset of the recompute loop's misses; nothing else to do

    out_vol = dataclasses.replace(vol, data=res_data, mask=out_mask)
    _emit(progress, "rings", "done", 1.0,
          f"ring removal complete ({counters['skipped']} planes left unchanged)")
    return out_vol


#: The two ways to have the ring candidates the pooled ring removal could not
#: confirm on its grid subtracted, as its notice ends
#: (:func:`unconfirmed_rings_notice`): for more than one candidate, and for one
#: (``RING_GRID_REMEDY_ONE``). The console tags both as a remedy
#: (web/src/llm/verdicts/rules.ts, written the same, which a test holds), so
#: the validation's arm C reads the notice without it.
RING_GRID_REMEDY = ("Use a finer grid, or, from the Python API, set pooled_confirm_rings=False "
                    "to subtract every candidate, the crystal's own shells included.")
RING_GRID_REMEDY_ONE = ("Use a finer grid, or, from the Python API, set pooled_confirm_rings=False "
                        "to subtract it, even if it is the crystal's own shell.")


def unconfirmed_rings_notice(count: int, needs: str) -> str:
    """What the pooled ring removal says of the *count* shells it detected and
    could not confirm as powder rings on its grid, which it does not subtract:
    ring candidates, which may be powder rings or the crystal's own scattering;
    the grid's need (*needs*, from :func:`~nebula3d.preprocessing.ring_isotropy.
    grid_needs`); then :data:`RING_GRID_REMEDY`, or :data:`RING_GRID_REMEDY_ONE`
    for one. Out loud, in the run log and the stage's diagnostics (the
    manager's condition, on the user's delegation, 2026-10-19, for subtracting
    no unconfirmed ring)."""
    found, remedy = (
        ("1 ring candidate (a shell that may be a powder ring or the crystal's own scattering)",
         RING_GRID_REMEDY_ONE) if count == 1 else
        (f"{count} ring candidates (shells that may be powder rings or the crystal's own "
         f"scattering)", RING_GRID_REMEDY))
    return (f"{found} detected but not confirmed at this grid (needs ≥ {needs}); "
            f"not subtracted. {remedy}")


def pooled_ring_config(p: RingParams) -> PooledRingConfig:
    """The pooled ring model's configuration from the run's ring settings: what
    the ring stage fits with (``ring_model="pooled"``), and what the pre-run
    ring survey (:func:`nebula3d.preprocessing.ring_survey.survey_rings`)
    detects with, so the two find the same shells."""
    cfg = _SLICE_CONFIGS[p.slice_axis.strip().upper()]
    return PooledRingConfig(
        plane=cfg.plane,
        q_min=p.q_min,
        q_max=p.q_max,
        q_step=p.q_step,
        n_sectors=p.pooled_sectors,
        pool_deg=p.pooled_window_deg,
        pool_sectors=p.pooled_neighbor_sectors,
        max_fwhm=p.ring_width,
        min_snr=p.pooled_min_snr,
        envelope_scale=p.pooled_envelope_scale,
        amp_cap=p.pooled_amp_cap,
        confirm_rings=p.pooled_confirm_rings,
        isotropy=IsotropyConfig(direction_share=p.pooled_ring_direction_share,
                                height_share=p.pooled_ring_height_share),
    )


def _remove_rings_pooled(vol: HKLVolume, p: RingParams,
                         progress: ProgressFn | None, sample: str | None = None) -> HKLVolume:
    """The ``ring_model="pooled"`` stage: whole-volume, two passes over the stack.
    ``sample``, the input's file name, is for the phase match's hints only."""
    cfg = _SLICE_CONFIGS[p.slice_axis.strip().upper()]
    _emit(progress, "rings", "start", 0.0,
          f"ring removal [pooled]: {vol.data.shape[cfg.axis_dim]} {cfg.axis_name} "
          f"planes (plane={cfg.plane}, |Q| {(p.q_min, p.q_max)}, "
          f"{p.pooled_sectors} sectors, ±{p.pooled_window_deg}° stack pooling)")

    def _progress(fraction: float, message: str) -> None:
        _emit(progress, "rings", "progress", fraction, message)

    pooled = pooled_ring_config(p)
    isotropy = pooled.isotropy
    result = fit_pooled_rings(vol, pooled, progress=_progress, sample=sample)
    out = result.cleaned
    # Attached transiently (as global_v2 does) so run_pipeline writes the sidecar.
    setattr(out, "_ring_diagnostics", result.diagnostics)
    d = result.diagnostics
    listed = d.get("rejected_shells")
    rejected_shells: list[Any] = listed if isinstance(listed, list) else []
    # The shells the test could not judge (a grid too coarse, no clean flank)
    # are kept too, but they are not shown to be the crystal's own.
    unjudged = [s for s in rejected_shells if (s.get("isotropy") or {}).get("not_judged")]
    reason = [str(s["isotropy"]["not_judged"]) for s in unjudged]
    # Those the grid left unjudged are rings it detected and could not confirm:
    # not subtracted, which the log says out loud, with what the grid needs and
    # the two ways out, and the diagnostics record (G1).
    at_grid = [s for s, w in zip(unjudged, reason) if w.startswith(GRID_TOO_COARSE)]
    other = [w for w in reason if not w.startswith(GRID_TOO_COARSE)]
    rejected = len(rejected_shells) - len(unjudged)
    # The judged shells left on an Al line (a doublet's member that does not
    # rise on its own) are no scattering of the crystal: named by the record's
    # code, as the Pilot and the ring record name them. The others are counted,
    # as before (their codes can differ between the native and the browser
    # run where a criterion sits on its limit).
    judged = [s for s in rejected_shells if not (s.get("isotropy") or {}).get("not_judged")]
    named = sorted(((s, w) for s in judged
                    if on_al_line(s) and (w := left_shell_words(s)) is not None),
                   key=lambda sw: float(sw[0]["q_center"]))
    own = rejected - len(named)
    not_rings = ("the crystal's own scattering, kept" if not named else "; ".join(
        ([f"{own} the crystal's own scattering, kept"] if own else [])
        + [f"{w}, left" for _s, w in named[:SUMMARY_LEFT]]
        + ([f"{len(named) - SUMMARY_LEFT} more left"] if len(named) > SUMMARY_LEFT else [])))
    why = "; ".join(dict.fromkeys(other))  # each reason once, in the shells' order
    notice = ""
    if at_grid:
        needs = grid_needs(vol, isotropy)
        notice = unconfirmed_rings_notice(len(at_grid), needs)
        d["unconfirmed_at_grid"] = {
            "count": len(at_grid), "needs": needs, "notice": notice,
            "q_centers": [round(float(s["q_center"]), 4) for s in at_grid]}
    _emit(progress, "rings", "done", 1.0,
          f"pooled ring removal {d['status']}: {len(d['shells'])} shells "  # type: ignore[arg-type]
          + (f"confirmed as rings, {rejected} not ({not_rings}) "
             + (f"and {len(other)} not judged ({why}; kept) " if other else "")
             if p.pooled_confirm_rings else "")
          + f"(of {d['n_planes_fitted']}/{d['n_planes']} planes fitted), removed "
          f"{100.0 * float(d['removed_fraction']):.3g}% of |I|"  # type: ignore[arg-type]
          + (f". ⚠ {notice}" if notice else ""))
    return out


def remove_rings(vol: HKLVolume, params: RingParams | None = None, *,
                 progress: ProgressFn | None = None,
                 max_workers: int | None = None,
                 sample: str | None = None) -> HKLVolume:
    """Subtract powder rings from every plane along the stack axis independently.

    ``ring_model="pooled"`` runs the whole-volume stack-pooled sector model
    (:func:`~nebula3d.preprocessing.fit_pooled_rings`) and ``"global_v2"`` the
    sample-only global fitter; the rest of this docstring describes the
    per-plane models.

    Ports the validated per-slice driver of ``examples/remove_rings_3d.py``:
    optionally confirm the real |Q| shells across the stack axis (so a
    Bragg-fed phantom on one plane washes out), cap each shell's per-plane
    amplitude, then fit and subtract ``PatchedRadialRingModel`` per plane.

    Planes are independent, so they are fitted in parallel across a process pool
    on native CPython (``max_workers`` sets the count; ``None`` auto-scales to
    the CPU count within a memory budget; ``NEBULA3D_THREADS``, or one of its
    old names, caps either, the explicit count included).  The
    run degrades to a serial in-process loop where processes are unavailable
    (Pyodide/WASM) or a pool cannot start — the per-plane result is identical
    either way.
    """
    p = params or RingParams()
    if p.ring_model.strip().lower() == "pooled":
        return _remove_rings_pooled(vol, p, progress, sample)
    if p.ring_model.strip().lower() in {"global", "global_v2", "sample_only"}:
        _emit(progress, "rings", "start", 0.0,
              f"sample-only global 3D ring inference (material={p.global_material}, "
              f"subtraction={p.global_subtraction}, |Q| {(p.q_min, p.q_max)})")
        result = fit_global_rings(vol, GlobalRingConfig(
            q_min=p.q_min,
            q_max=p.q_max,
            q_step=p.q_step,
            max_fwhm=p.ring_width,
            min_snr=p.global_min_snr,
            material=p.global_material,  # type: ignore[arg-type]
            angular_lmax=p.global_angular_lmax,
            angular_ridge=p.texture_ridge,
            subtraction=p.global_subtraction,  # type: ignore[arg-type]
            confidence_z=p.global_confidence_z,
        ))
        out = result.cleaned
        # HKLVolume intentionally remains a lean interchange type. Attach the
        # small diagnostics transiently so run_pipeline can write a JSON sidecar.
        setattr(out, "_ring_diagnostics", result.diagnostics.to_dict())
        _emit(progress, "rings", "done", 1.0,
              f"global ring inference {result.diagnostics.status}: "
              f"{result.diagnostics.n_fitted_shells} shells, "
              f"removed {100.0 * result.diagnostics.removed_energy_fraction:.3g}% "
              f"of |I|")
        return out

    plan = _prepare_ring_stage(vol, p, progress)
    cfg, q_range = plan.cfg, plan.q_range
    ring_centers = plan.ring_centers
    ring_halfwidths = plan.ring_halfwidths
    ring_ceilings = plan.ring_ceilings
    min_voxels = plan.min_voxels
    dummy_model = plan.dummy_model
    axis_values = plan.axis_values

    # Per-voxel |Q| and azimuth depend only on the plane geometry (axes + UB),
    # not on the data or mask, so they are identical on every fit/subtract of a
    # given plane.  Compute them once for the whole volume here and hand each
    # plane its slice, instead of letting fit(), subtract() and the sampling
    # mask each rebuild the meshgrid (previously ~5 redundant rebuilds/plane).
    # Uses the model's own plane/offsets so the values are bit-for-bit what the
    # per-call path would have produced.
    #
    # These two full-volume float64 grids stay resident for the whole stage.
    # In low-memory mode (the Pyodide heap) that is ~2 volumes we cannot afford,
    # so we skip them and let each plane recompute its own (2-D) coordinates —
    # identical values, a little more CPU, ~2 volumes less peak.
    policy = current_policy()
    low_mem = policy.lean_memory
    if low_mem:
        q_full = phi_full = None
    else:
        q_full = _plane_offset_q_magnitude(
            vol, dummy_model.plane, dummy_model.center_offset,
            dummy_model.center_offset_h_slope)
        phi_full = _plane_azimuthal_angle(
            vol, dummy_model.plane, dummy_model.center_offset,
            dummy_model.center_offset_h_slope)

    res_data = np.empty_like(vol.data)
    out_mask = vol.mask.copy()
    n = int(axis_values.size)
    worker_args = (vol, cfg, p, min_voxels, q_range, ring_centers,
                   ring_halfwidths, ring_ceilings, q_full, phi_full)
    mp_context, is_fork = _ring_pool_context()
    # fork shares the volume copy-on-write (near-free); auto-parallel engages
    # above this floor.  spawn's per-worker re-import + volume pickle makes auto
    # a net loss, so it stays serial there unless explicitly overridden.
    parallel_floor = 2_000_000
    n_workers = 1 if low_mem else _resolve_ring_workers(
        max_workers, n, int(vol.data.size), parallel_floor, is_fork, policy)

    counters = {"skipped": 0, "done": 0}
    _apply = _make_apply(
        res_data, out_mask, cfg, n, counters, progress,
        "serial" if n_workers == 1 else f"{n_workers}-way")

    ran_parallel = False
    if n_workers > 1:
        # fork: publish the volume + grids to a parent-process global so the
        # forked workers inherit them copy-on-write (no per-worker pickle) — the
        # task only carries a plane index.  spawn: no shared memory, so hand them
        # over through the pickled ``initargs`` initializer instead.
        try:
            if is_fork:
                _ring_worker_init(*worker_args, policy)
                pool = concurrent.futures.ProcessPoolExecutor(
                    max_workers=n_workers, mp_context=mp_context)
            else:
                pool = concurrent.futures.ProcessPoolExecutor(
                    max_workers=n_workers, mp_context=mp_context,
                    initializer=_ring_worker_init, initargs=(*worker_args, policy))
            with pool as executor:
                futures = {executor.submit(_ring_worker_run, ip): ip
                           for ip in range(n)}
                for future in concurrent.futures.as_completed(list(futures)):
                    # Drop the future (and the plane result it retains) as soon
                    # as it is consumed — otherwise every completed plane stays
                    # referenced until the pool closes, ~1 extra volume total.
                    del futures[future]
                    _apply(future.result())
            ran_parallel = True
        except (OSError, ValueError, ImportError, RuntimeError,
                AssertionError) as exc:
            # No usable process pool (sandbox, WASM, broken worker, or a
            # daemonic parent that forbids children) — reset and fall back to a
            # serial in-process run, which produces identical output.
            _emit(progress, "rings", "progress", None,
                  f"process pool unavailable ({exc}); running serially")
            out_mask = vol.mask.copy()
            counters["skipped"] = counters["done"] = 0
        finally:
            _RING_CTX.clear()  # don't retain the volume in the parent global

    if not ran_parallel:
        for ip in range(n):
            _apply(_process_ring_plane(ip, *worker_args))

    out_vol = dataclasses.replace(vol, data=res_data, mask=out_mask)
    _emit(progress, "rings", "done", 1.0,
          f"ring removal complete ({counters['skipped']} planes left unchanged)")
    return out_vol


# ---------------------------------------------------------------------------
# Stage 2 — Bragg / satellite punch
# ---------------------------------------------------------------------------
def node_test_notice(count: int, examined: int, voxel: float, needs: float, *,
                     left_to_search: bool = True) -> str:
    """What the Bragg punch says of the *count* nodes, of the *examined*, whose
    background shell held fewer measured voxels than its node test's median
    needs, on a grid too coarse for that shell: a voxel of *voxel* Å⁻¹ where the
    shell needs one of *needs* Å⁻¹ or less
    (:meth:`~nebula3d.analysis.bragg.BraggRemover.node_test_limit`). With
    ``mode="both"`` (*left_to_search*) the test did not judge them and left
    them to the search pass, whose peak in a node's window is that node's
    Bragg peak; one the search cannot see may remain (below its floors, or in
    a |Q| shell too thin for it, as at the box's far corners, where they are
    strong). With ``mode="integer"`` it judged them against their window's
    median, provisionally. It opens with
    :data:`~nebula3d.preprocessing.ring_isotropy.GRID_TOO_COARSE` and ends on
    the remedy. Out loud, in the run log and the punch's record (the
    manager's decision, on the user's delegation, 2026-10-19: the review's G2).
    """
    one = count == 1
    nodes = f"{count} of {examined} node{'' if examined == 1 else 's'} {'was' if one else 'were'}"
    what = (f"{nodes} not judged and {'was' if one else 'were'} left to the search pass; "
            "Bragg peaks the search cannot see may remain" if left_to_search else
            f"{nodes} judged provisionally, against {'its' if one else 'their'} window's "
            "median; diffuse maxima at nodes may be punched")
    return (f"{GRID_TOO_COARSE} for the Bragg punch's node test: a voxel is {voxel:.3g} Å⁻¹; "
            f"its background shell needs ≤ {needs:.3g} Å⁻¹. {what}. Use a finer grid.")


def _node_test_record(report: dict[str, Any]) -> dict[str, Any] | None:
    """The punch's record of the nodes its node test could not judge (the
    detection's ``Detection.node_report``), or None when it judged every
    node it examined. The ⚠ notice (:func:`node_test_notice`) where the grid is too
    coarse for the background shell (a voxel over the limit); else ``notice``
    is None, the nodes being few, at the edge of the measured volume or in the
    directions the grid samples thinnest just under the limit."""
    under = int(report.get("under_floor", 0))
    if not under:
        return None
    voxel, needs = float(report["voxel_q"]), float(report["needs_q"])
    left = bool(report["left_to_search"])
    examined = int(report["examined"])
    return {
        "examined": examined, "under_floor": under, "min_voxels": int(report["min_voxels"]),
        "voxel_q": round(voxel, 4), "needs_q": round(needs, 4), "left_to_search": left,
        "notice": (node_test_notice(under, examined, voxel, needs, left_to_search=left)
                   if voxel > needs else None),
    }


def bragg_remover(p: PunchParams) -> BraggRemover:
    """The :class:`BraggRemover` the punch stage runs for *p*."""
    return BraggRemover(
        mode=p.mode, integer_detect=p.integer_detect,
        integer_max_shell_fraction=p.integer_max_shell_fraction,
        min_intensity=p.min_intensity,
        min_prominence=p.min_prominence,
        integer_n_mad=p.integer_n_mad, integer_q_step=p.integer_q_step,
        integer_optimize_position=p.integer_optimize_position,
        integer_optimize_shape=p.integer_optimize_shape,
        integer_fit_unconstrained=p.integer_fit_unconstrained,
        integer_fit_threshold_frac=p.integer_fit_threshold_frac,
        integer_fit_radius_n_sigma=p.integer_fit_radius_n_sigma,
        integer_fit_max_radius_hkl=p.integer_fit_max_radius_hkl,
        integer_h_guard_hkl=p.integer_h_guard_hkl,
        supercell=p.supercell,
        integer_local_prominence_n_mad=p.integer_local_prominence_n_mad,
        integer_local_min_prominence=p.integer_local_min_prominence,
        min_significance=p.min_significance,
        significance_aperture=p.significance_aperture,
        significance_noise=p.significance_noise,
        detect_window_q=p.detect_window_q,
        punch_footprint=p.punch_footprint,
        profile_n_sigma=p.profile_n_sigma,
        profile_max_radius_q=p.profile_max_radius_q,
        intensity_scale=True, max_radius_scale=p.max_radius_scale, margin=p.margin,
        punch_incident_beam=True, incident_beam_radii=p.incident_beam_radii,
        incident_beam_margin=p.incident_beam_margin,
        incident_beam_phi_tail_hkl=p.incident_beam_phi_tail_hkl,
        incident_beam_q_radii=p.incident_beam_q_radii,
        incident_beam_q_margin=p.incident_beam_q_margin,
        incident_beam_ellipsoid_radii_hkl=p.incident_beam_ellipsoid_radii_hkl,
        incident_beam_sphere_radius_hkl=p.incident_beam_sphere_radius_hkl,
        incident_beam_fit_covariance=p.incident_beam_fit_covariance,
        phi_tail_hkl=p.phi_tail_hkl,
        search_n_mad=p.search_n_mad, search_min_intensity=p.search_min_intensity,
        search_min_prominence=p.search_min_prominence,
        search_floor_unit=p.search_floor_unit,
        search_exclude_h_centers=p.search_exclude_h_centers,
        search_exclude_h_half_width=p.search_exclude_h_half_width,
        search_exclude_h_fractions=p.search_exclude_h_fractions,
        search_max_width_ratio=p.search_max_width_ratio,
        punch_frame=p.punch_frame, punch_q_radius=p.punch_q_radius,
        punch_q_radii=p.punch_q_radii,
        punch_spherical_radii=p.punch_spherical_radii,
        rotation_aware=p.rotation_aware, tail_sweep=p.tail_sweep,
    )


def _sharp_off_lattice(rows: Sequence[Mapping[str, Any]]) -> list[tuple[float, float, float]]:
    """The centres of the search's peaks off the lattice that are as sharp as
    Bragg peaks: no wider than ``SHARP_RATIO`` × the median width of the peaks
    at the nodes on every axis (``measured_width_hkl`` of the punch's record).
    A peak whose width was not measured is left out; with fewer than
    ``_WIDTH_REFERENCE_MIN`` measured peaks at the nodes there is no Bragg
    width to compare with, and none is."""
    nodes = [r["measured_width_hkl"] for r in rows
             if r.get("source_node_hkl") is not None and r.get("measured_width_hkl") is not None]
    if len(nodes) < _WIDTH_REFERENCE_MIN:
        return []
    limit = SHARP_RATIO * np.median(np.asarray(nodes, dtype=np.float64), axis=0)
    out = []
    for r in rows:
        width = r.get("measured_width_hkl")
        if r.get("found_by") != "search" or r.get("source_node_hkl") is not None or width is None:
            continue
        if bool(np.all(np.asarray(width, dtype=np.float64) <= limit)):
            x, y, z = (float(v) for v in r["center_hkl"])
            out.append((x, y, z))
    return out


def _off_lattice_bunching(vol: HKLVolume, remover: BraggRemover,
                          rows: Sequence[Mapping[str, Any]], symmetry: GridSymmetry | None,
                          modulation: Modulation | None) -> Bunching | None:
    """Whether the search's sharp peaks off the lattice bunch at one
    commensurate fraction (:func:`nebula3d.modulation.detect_commensurate`):
    on the measured voxels the legacy H planes leave to the search, each
    orbit once, outside the declared modulation's positions."""
    peaks = _sharp_off_lattice(rows)
    if len(peaks) < MIN_HITS:
        return None
    eligible = vol.mask & np.isfinite(vol.data) & ~remover.search_excluded_h(vol)
    return detect_commensurate(peaks, (vol.h_axis, vol.k_axis, vol.l_axis), symmetry,
                               modulation, cell=remover.supercell, eligible=eligible)


def _modulation_record(p: PunchParams, modulation: Modulation | None,
                       symmetry: GridSymmetry | None,
                       bunching: Bunching | None) -> dict[str, Any]:
    """The punch's record of what its search left alone and what it found:
    the declared modulation, the cell and symmetry it was applied on, the
    legacy H planes (``search_exclude_h_*``; None when they name none), and
    the bunching the run measured (None when there was none)."""
    half = max(float(p.search_exclude_h_half_width), 0.0)
    named = p.search_exclude_h_centers or p.search_exclude_h_fractions
    return {
        "declared": None if modulation is None else modulation.to_json(),
        "cell": [int(n) for n in p.supercell],
        "symmetry_ops": (None if symmetry is None
                         else [np.asarray(m, dtype=int).tolist() for m in symmetry.ops]),
        "legacy": None if not named or half <= 0 else {
            "h_centers": (None if not p.search_exclude_h_centers
                          else [float(c) for c in p.search_exclude_h_centers]),
            "h_fractions": (None if not p.search_exclude_h_fractions
                            else [float(f) for f in p.search_exclude_h_fractions]),
            "half_width": half,
        },
        "bunching": None if bunching is None else bunching.to_json(),
    }


class _PunchLog(PunchLog):
    """The punch stage's run log: the lines it writes as each of the punch's
    steps ends (:class:`~nebula3d.analysis.bragg.PunchLog`)."""

    def __init__(self, progress: ProgressFn | None, p: PunchParams,
                 symmetry: GridSymmetry | None, modulation: Modulation | None = None) -> None:
        self.progress, self.p, self.symmetry = progress, p, symmetry
        self.modulation = modulation
        self._skirt_lines: tuple[str, ...] = ()

    def skirt(self, lines: tuple[str, ...]) -> None:
        self._skirt_lines = lines

    def _say(self, message: str) -> None:
        _emit(self.progress, "punch", "progress", None, message)

    def detected(self, found: Detection) -> None:
        p, peak_records, footprint = self.p, found.peaks, found.footprint
        n_integer = sum(r.found_by == "integer" for r in peak_records)
        # The search's Bragg peaks at the nodes the node test left to it (G2).
        n_claimed = sum(r.found_by == "search" and r.source_node_hkl is not None
                        for r in peak_records)
        from_search = 0 if footprint is None else int(footprint.from_search)
        learned = (f", {from_search} of them the search's at nodes the node test left to it"
                   if from_search else "")
        # The nodes whose background shell the grid (or the mask) left under the
        # node test's floor: not judged, or judged provisionally (G2).
        node_test = _node_test_record(found.node_report)
        if p.mode in {"integer", "both"}:
            width = ("" if p.integer_max_shell_fraction is None else
                     f", no broader than a Bragg peak (shell fraction "
                     f"≤ {p.integer_max_shell_fraction:g})")
            test = (f"excess over its shell ≥ {p.min_significance:g}σ after the "
                    f"window search{width}, no intensity floor"
                    if p.integer_detect == "significance" else "intensity floors")
            tally = ""
            if node_test is not None:
                shell = (f"fewer than {node_test['min_voxels']} measured voxels in the "
                         f"background shell")
                tally = (f"; {node_test['under_floor']} of {node_test['examined']} nodes "
                         + (f"not judged ({shell}), left to the search pass"
                            if node_test["left_to_search"] else
                            f"judged provisionally, against the window's median ({shell})"))
            self._say(f"integer nodes ({test}): {n_integer} peaks{tally}")
        floors_used = found.search_report  # what the search pass used
        if "min_intensity" in floors_used:
            floors = (f"{floors_used['min_intensity']:.4g} intensity, "
                      f"{floors_used['min_prominence']:.4g} prominence")
            if "diffuse_scatter" in floors_used:
                floors = (f"{p.search_min_intensity:g} / {p.search_min_prominence:g} × "
                          f"diffuse scatter {floors_used['diffuse_scatter']:.4g} = {floors}")
            broad = floors_used.get("broad_kept")
            self._say(f"search floors {floors}: {len(peak_records) - n_integer} peaks"
                      + (f", {n_claimed} of them the Bragg peaks of nodes the node test "
                         "left to it" if n_claimed else "")
                      + (f" ({broad} broader than {p.search_max_width_ratio:g} × the Bragg "
                         "width left as diffuse)" if broad else ""))
        if p.punch_footprint == "profile":
            self._say(
                f"profile-matched punch: Bragg profile learned from "
                f"{sum(footprint.n_peaks)} peaks in {len(footprint.n_peaks)} |Q| range(s)"
                f"{learned}"
                if footprint is not None else
                "profile-matched punch: too few bright peaks to learn the Bragg "
                "profile; every peak gets the ellipsoid punch")
        elif p.punch_footprint == "own":
            own = sum(1 for r in peak_records
                      if r.footprint is not None and r.footprint.kind == "own")
            self._say(
                f"own-width punch: {own:,} of {len(peak_records):,} peaks punched to their "
                f"own measured width, the rest to the "
                + (f"shared Bragg profile (learned from {sum(footprint.n_peaks)} peaks"
                   f"{learned})" if footprint is not None and from_search else
                   "shared Bragg profile" if footprint is not None else "ellipsoid"))
        elif p.punch_footprint == "tail":
            guard = ("off" if p.integer_h_guard_hkl is None else
                     f"±{p.integer_h_guard_hkl:g} r.l.u.")
            guard = (f"{guard} (modulation declared)" if self.modulation is not None else
                     "off (no modulation declared)")
            self._say(
                f"tail-following punch: Bragg profile learned from "
                f"{sum(footprint.n_peaks)} peaks in {len(footprint.n_peaks)} |Q| range(s)"
                f"; H guard {guard}"
                if footprint is not None else
                "tail-following punch: too few bright peaks to learn the Bragg "
                "profile; every peak gets the ellipsoid punch")
        for line in self._skirt_lines:
            self._say(line)
        self._skirt_lines = ()

    def round1(self, found: Detection, shared: int | None) -> None:
        if self.symmetry is not None and shared is not None:
            self._say(f"punch shared across {self.symmetry.order} symmetry operations: "
                      f"{shared:,} more voxels punched "
                      f"at positions equivalent to punched ones")
        # A UB turned in the reduction (THY-60): the diagnosis, and round 1's
        # rotation-aware punches; round 2, the tail sweep, comes next.
        turn = found.turn
        if turn is not None and turn.status != "no_peaks":
            self._say(turn.describe())
        if found.stretched:
            centred = found.centred
            self._say(f"rotation-aware round 1: {found.stretched:,} node punches swept along "
                      f"±ω × q" + (f", {centred:,} of them centred where the rotation puts "
                                   "the node (centre not fitted)" if centred else ""))

    def swept(self, sweep: TailSweep) -> None:
        if sweep.ran or self.p.tail_sweep == "on":
            self._say(sweep.describe())


@dataclasses.dataclass(frozen=True, eq=False)
class PunchOutput:
    """What the punch stage hands on (:func:`punch_bragg_output`).

    ``volume`` is the punched volume (its mask cleared on the holes);
    ``punched`` the punch record, the measured voxels the punch removed (the
    rest of the mask is unmeasured coverage); ``round2`` those of them round
    2, the tail sweep, removed (None when it removed none); ``profile`` the
    record of the punched peaks, ``bragg_profile.json``. ``punched`` and
    ``profile`` are None only for a punch that records nothing.
    """

    volume: HKLVolume
    punched: np.ndarray | None
    round2: np.ndarray | None
    profile: dict[str, Any] | None


def regrid_noise_words(noise: RegridNoise) -> str:
    """The punch's log line for a regridded input (:class:`RegridNoise`)."""
    if noise.sigma == PROPAGATED:
        sigma = "its σ is each voxel's propagated σ"
    elif noise.sigma == ESTIMATED:
        sigma = ("no σ came with its data, so its σ is estimated from them (√|I|, about the "
                 "σ before the regrid), which the tests allow for")
    else:
        sigma = ("its σ is the interpolated σ earlier versions wrote (too large for one "
                 "voxel, about right for a sum over many), which the tests allow for")
    return ("the input is regridded: its neighbouring voxels share noise, so the significance "
            "and width tests take the variance of each sum from the regrid's own weights "
            f"(read from its two UBs); {sigma}")


def punch_bragg(vol: HKLVolume, params: PunchParams | None = None, *,
                progress: ProgressFn | None = None,
                symmetry: GridSymmetry | None = None,
                modulation: Modulation | None = None,
                regrid_noise: RegridNoise | None = None) -> HKLVolume:
    """Detect and punch Bragg/satellite peaks; return the masked volume
    (:func:`punch_bragg_output`'s ``volume``).

    The volume also carries the punch's record as the attributes
    ``_punched``, ``_punched_round2`` and ``_bragg_profile`` (the fields of
    :class:`PunchOutput`), for the callers that read them there: the
    backfill's default (:func:`backfill`), the example scripts and tests.
    :func:`run_pipeline` reads :class:`PunchOutput` instead.
    """
    out = punch_bragg_output(vol, params, progress=progress, symmetry=symmetry,
                             modulation=modulation, regrid_noise=regrid_noise)
    setattr(out.volume, "_bragg_profile", out.profile)
    setattr(out.volume, "_punched", out.punched)
    setattr(out.volume, "_punched_round2", out.round2)
    return out.volume


def punch_bragg_output(vol: HKLVolume, params: PunchParams | None = None, *,
                       progress: ProgressFn | None = None,
                       symmetry: GridSymmetry | None = None,
                       modulation: Modulation | None = None,
                       regrid_noise: RegridNoise | None = None) -> PunchOutput:
    """Detect and punch Bragg/satellite peaks: the masked volume and the
    punch's record (:class:`PunchOutput`).

    With the *symmetry* the data were symmetrised with, every punch decision
    is shared across the symmetry orbit (``BraggRemover.symmetry_ops``).
    *modulation* is the sample's (``PipelineParams.modulation``): the search
    leaves its satellites, or the planes through them, alone
    (``BraggRemover.search_protect``). Without one the search leaves alone
    only the legacy H planes *params* name. The punch records both, and
    whether its sharp peaks off the lattice bunch at one commensurate
    fraction, as a modulation it was not told of would make them
    (``profile["modulation"]``); a line in its log says so when they do.
    With the *regrid_noise* of a regridded input (:class:`RegridNoise`, read
    from its two UBs), the significance and width tests count the noise
    neighbouring voxels share (``BraggRemover.regrid_noise``); the log says
    so, and the record holds its σ's kind (``profile["regrid_noise"]``).
    The punch itself is :meth:`BraggRemover.punch`; its log lines are written
    as its steps end (:class:`_PunchLog`).
    """
    p = params or PunchParams()
    constraints = ", fit constraints dropped" if p.integer_fit_unconstrained else ""
    _emit(progress, "punch", "start", None,
          f"Bragg punch (mode={p.mode}, footprint={p.punch_footprint}{constraints})")
    if p.min_significance is not None and p.significance_noise == "sigma":
        note = sigma_note(vol)
        if note is not None:
            _emit(progress, "punch", "progress", None, f"⚠ {note}")
    remover = bragg_remover(p)
    if symmetry is not None:
        remover = dataclasses.replace(remover, symmetry_ops=symmetry.ops)
    if modulation is not None:
        remover = dataclasses.replace(remover, search_protect=modulation)
    if regrid_noise is not None:
        remover = dataclasses.replace(remover, regrid_noise=regrid_noise)
        _emit(progress, "punch", "progress", None, regrid_noise_words(regrid_noise))
    result = remover.punch(vol, _PunchLog(progress, p, symmetry, modulation))
    found, sweep = result.found, result.sweep
    peak_records = found.peaks
    node_test = _node_test_record(found.node_report)
    turn = found.turn
    profile = bragg_profile_from_records(vol, remover, peak_records, found.footprint,
                                         footprints=result.footprints)
    profile["misorientation"] = None if turn is None else turn.to_json()
    if turn is not None:
        profile["misorientation"]["round1"] = {
            "rotation_aware": bool(p.rotation_aware),
            "stretched": found.stretched,
            "centred": found.centred}
    profile["tail_sweep"] = sweep.to_json(vol)
    if regrid_noise is not None:  # recorded only for a regridded input
        profile["regrid_noise"] = regrid_noise.sigma
    # Sharp peaks off the lattice bunched at one commensurate fraction: what a
    # modulation the sample did not declare would leave. Measured and
    # recorded; whether the sample has one is the user's to say.
    bunching = _off_lattice_bunching(vol, remover, profile["peaks"],
                                     symmetry, modulation)
    profile["modulation"] = _modulation_record(p, modulation, symmetry, bunching)
    if bunching is not None:
        _emit(progress, "punch", "progress", None, bunching.describe())
    notice = None
    if node_test is not None:
        # The punch's record of it, for as long as the output it describes.
        profile["node_test"] = node_test
        notice = node_test["notice"]
    keep = result.keep
    punched = vol.mask & np.isfinite(vol.data) & ~keep
    out_vol = dataclasses.replace(vol, mask=vol.mask & keep)
    _emit(progress, "punch", "done", 1.0,
          f"detected {len(peak_records)} peaks; punched {int(punched.sum()):,} voxels"
          + (f" ({sweep.added.size:,} of them by the tail sweep)" if sweep.added.size else "")
          + (f". ⚠ {notice}" if notice else ""))
    # Which masked voxels are punch holes (the rest are unmeasured coverage):
    # the backfill fills each hole from its own surroundings with it, round
    # 1's and round 2's alike, once. Round 2's voxels are recorded apart
    # (code 2 in the punch record).
    return PunchOutput(volume=out_vol, punched=punched,
                       round2=None if not sweep.added.size else punched & result.round1,
                       profile=profile)


# ---------------------------------------------------------------------------
# Stage 3 — backfill punched holes
# ---------------------------------------------------------------------------
def backfill(vol: HKLVolume, params: BackfillParams | None = None, *,
             progress: ProgressFn | None = None,
             punched: np.ndarray | None = None,
             symmetry: GridSymmetry | None = None) -> HKLVolume:
    """Fill punched Bragg holes; return the volume for the FFT.

    *punched* (default: the record :func:`punch_bragg` attaches to its volume;
    :func:`run_pipeline` hands it on explicitly) marks the punch holes, so
    each is filled from its own surroundings and never merges with
    unmeasured coverage; see :func:`backfill_bragg`.  Unmeasured space that
    reaches the box edge stays masked (``params.unmeasured``).

    With the *symmetry* the data were symmetrised with, the Laplace fill's gap
    band is closed under the group, and every voxel the fill wrote (the holes
    and their band) is averaged over its symmetry orbit
    (:meth:`GridSymmetry.orbit_mean`): the fill is solved on an index-space
    stencil, which an operation that mixes the grid axes (the hexagonal
    6-fold) does not map onto itself, so equivalent peaks were filled — and
    their Bragg tails replaced — differently.
    """
    p = params or BackfillParams()
    if punched is None:
        punched = getattr(vol, "_punched", None)
    _emit(progress, "backfill", "start", None, f"backfill (method={p.method})")
    # the symmetry goes only to a backfill that takes it
    sym_kw: dict[str, Any] = {"symmetry": symmetry} if symmetry is not None else {}
    filled = backfill_bragg(
        vol, method=p.method,  # type: ignore[arg-type]
        local_radius=p.local_radius, local_min_count=p.local_min_count,
        q_shell_step=p.q_shell_step, q_shell_min_count=p.q_shell_min_count,
        laplace_gap=p.laplace_gap,
        # fill notes go to the run log; without one they stay warnings
        report=(None if progress is None else
                lambda msg: _emit(progress, "backfill", "progress", None, msg)),
        punched=punched,
        unmeasured=p.unmeasured,  # type: ignore[arg-type]
        **sym_kw,
    )
    if symmetry is not None and symmetry.order > 1:
        measured = vol.mask & np.isfinite(vol.data)
        written = (filled.mask & np.isfinite(filled.data)
                   & (~measured | (filled.data != vol.data)))
        n = symmetry.orbit_mean(filled.data, written)
        _emit(progress, "backfill", "progress", None,
              f"fills averaged over {symmetry.order} symmetry operations "
              f"({n:,} voxels)")
    _emit(progress, "backfill", "done", 1.0, "backfill complete")
    return filled


# ---------------------------------------------------------------------------
# Stage 4 — radial-background flatten (the explicit background remover)
# ---------------------------------------------------------------------------
def flatten(vol: HKLVolume, params: FlattenParams | None = None, *,
            progress: ProgressFn | None = None) -> HKLVolume:
    """Subtract the smooth isotropic radial pedestal; return the flattened volume."""
    p = params or FlattenParams()
    model = (f", ion={p.ion}" + (", + b·Q²" if p.q2_term else "")
             if p.estimator == "model" else "")
    _emit(progress, "flatten", "start", None,
          f"radial-background flatten (estimator={p.estimator}{model})")
    res = flatten_radial_background(
        vol, q_step=p.q_step, estimator=p.estimator,
        floor_percentile=p.floor_percentile, snip_width=p.snip_width,
        smooth=p.smooth, min_count=p.min_count, q_range=p.q_range,
        ion=p.ion, fit_q_range=p.fit_q_range, q2_term=p.q2_term,
    )
    if res.model_coef is not None:
        const, c = res.model_coef
        # A constant fit's R² is 0 up to rounding, of either sign: no −0.000.
        r2 = (f", R² {round(res.model_r2, 3) + 0.0:.3f}"
              if res.model_r2 is not None else "")
        q2 = (f" + {res.model_q2:.4g}·Q²"
              + (f" (held past {res.model_q2_cap:g} Å⁻¹)" if res.model_q2_cap is not None else "")
              if res.model_q2 is not None else "")
        detail = f"const {const:.4g} + {c:.4g}·F(Q)²{q2}{r2}"
    else:
        detail = (f"bg max {float(np.nanmax(res.bg_curve)):.4g}"
                  if res.bg_curve.size else "no valid voxels")
    _emit(progress, "flatten", "done", 1.0, f"flatten complete ({detail})")
    return res.volume


# ---------------------------------------------------------------------------
# Stage 5 — 3D-ΔPDF transform
# ---------------------------------------------------------------------------
def delta_pdf(vol: HKLVolume, params: DeltaPdfParams | None = None, *,
              progress: ProgressFn | None = None,
              symmetry_ops: Sequence[NDArray[np.int64]] | None = None) -> DeltaPDF:
    """Compute the 3D-ΔPDF (FFT) from the cleaned diffuse volume.
    *symmetry_ops*: the operations declared for a volume without a cell
    (:func:`window_operations`)."""
    p = params or DeltaPdfParams()
    _emit(progress, "pdf", "start", None, f"3D-ΔPDF FFT (apodize={p.apodization})")
    dpdf = compute_delta_pdf(
        vol, apodization=p.apodization,  # type: ignore[arg-type]
        gaussian_sigma=p.gaussian_sigma,
        zero_pad=p.zero_pad, subtract_mean=p.subtract_mean,
        real_space_angstrom=True, crop_hkl=p.crop_hkl, q_band=p.q_band,
        subtract_smooth_bg=p.subtract_smooth_bg,
        window_shape=p.window_shape,  # type: ignore[arg-type]
        support=vol.mask if p.window_support else None,
        symmetry_ops=symmetry_ops,
    )
    if dpdf.window_note:  # why "auto" did not reach as far as the box (THY-113 P2-A)
        _emit(progress, "pdf", "progress", None, dpdf.window_note)
    _emit(progress, "pdf", "done", 1.0,
          f"ΔPDF complete (|Q|max {dpdf.q_max:.2f} Å⁻¹, shape {dpdf.data.shape})")
    return dpdf


def _param_string(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, tuple):
        return ",".join(f"{float(v):.12g}" for v in value)
    return f"{float(value):.12g}"  # type: ignore[arg-type]


#: Ends the stamp of a run with a |Q| band, since the band's mean is taken
#: inside the band (2026-12-06, docs/reports/2026-12-06_dpdf_band_mean.md).  A
#: banded ΔPDF made before carries the old mean's step at its band edge and no
#: such key, so it no longer matches and reads as stale.  A run without a band
#: computes what it always did and keeps its stamp.
_BAND_MEAN_STAMP = "band_mean=in_band"

#: Ends the stamp of a run with ``subtract_smooth_bg``, since the background is
#: the blur normalised over the voxels that hold data (2026-12-21): before, the
#: unmeasured voxels were averaged in as zeros.  A ΔPDF made with the old blur
#: has no such key, so it no longer matches and reads as stale (it differs
#: only where some voxels hold no data, but the stamp cannot tell).  A run
#: without the option computes what it always did and keeps its stamp.
_SMOOTH_BG_STAMP = "smooth_bg=normalised"


def delta_pdf_transform_config(p: DeltaPdfParams) -> str:
    """Build the stable ``transform_config`` stamp used by the stale-ΔPDF guard.

    Matches the string written by ``examples/delta_pdf.py`` so caches written by
    either path are interchangeable.  With a ``q_band`` it ends with
    :data:`_BAND_MEAN_STAMP`, and with ``subtract_smooth_bg`` with
    :data:`_SMOOTH_BG_STAMP`, which name how the transform treats the band and
    the background and are no settings.
    """
    return ";".join((
        f"apodize={p.apodization}",
        f"gaussian_sigma={p.gaussian_sigma:.12g}",
        f"zero_pad={int(p.zero_pad)}",
        f"subtract_mean={int(p.subtract_mean)}",
        f"crop_hkl={_param_string(p.crop_hkl)}",
        f"q_band={_param_string(p.q_band)}",
        f"subtract_bg={_param_string(p.subtract_smooth_bg)}",
        f"window_shape={p.window_shape}",
        f"window_support={int(p.window_support)}",
        *((_BAND_MEAN_STAMP,) if p.q_band is not None else ()),
        *((_SMOOTH_BG_STAMP,) if p.subtract_smooth_bg else ()),
    ))


def _config_flag(text: str) -> bool:
    if text not in ("0", "1"):
        raise ValueError(f"expected 0 or 1, got {text!r}")
    return text == "1"


def _config_floats(*sizes: int) -> Callable[[str], tuple[float, ...] | None]:
    def read(text: str) -> tuple[float, ...] | None:
        if not text:
            return None
        values = tuple(float(v) for v in text.split(","))
        if len(values) not in sizes:
            raise ValueError(f"expected {' or '.join(map(str, sizes))} values, "
                             f"got {len(values)}")
        return values
    return read


def _config_bg(text: str) -> float | tuple[float, ...] | None:
    values = _config_floats(1, 3)(text)
    return values[0] if values is not None and len(values) == 1 else values


def _config_choice(choices: tuple[str, ...]) -> Callable[[str], str]:
    def read(text: str) -> str:
        if text not in choices:
            raise ValueError(f"expected one of {choices}, got {text!r}")
        return text
    return read


#: Each ``transform_config`` key, the DeltaPdfParams field it records, and how
#: its text reads back (the inverse of :func:`delta_pdf_transform_config`).
_CONFIG_FIELDS: dict[str, tuple[str, Callable[[str], Any]]] = {
    "apodize": ("apodization", _config_choice(get_args(Window))),
    "gaussian_sigma": ("gaussian_sigma", float),
    "zero_pad": ("zero_pad", _config_flag),
    "subtract_mean": ("subtract_mean", _config_flag),
    "crop_hkl": ("crop_hkl", _config_floats(3)),
    "q_band": ("q_band", _config_floats(2)),
    "subtract_bg": ("subtract_smooth_bg", _config_bg),
    "window_shape": ("window_shape", _config_choice(get_args(WindowShape))),
    "window_support": ("window_support", _config_flag),
}


def delta_pdf_settings_from_config(config: str) -> dict[str, Any]:
    """The :class:`DeltaPdfParams` fields a ``transform_config`` stamp records.

    The inverse of :func:`delta_pdf_transform_config`: the ΔPDF stage writes
    the stamp into the ΔPDF's provenance, so this is the transform the run
    made it with.  Returns only the fields the stamp holds, by field name
    (``DeltaPdfParams(**fields)`` gives the rest their defaults): a stamp
    written before a setting existed lacks it, and the example scripts' stamps
    lack ``q_band``, ``window_shape`` and ``window_support``.  Keys it does not
    know are ignored (the browser's WebGPU path appends ``fft=…``, a banded
    run ``band_mean=…``, a run with the smooth background ``smooth_bg=…``).  Raises
    ValueError on a value that does not read back.
    """
    fields: dict[str, Any] = {}
    for part in config.split(";"):
        key, sep, text = part.partition("=")
        if not sep or key.strip() not in _CONFIG_FIELDS:
            continue
        name, read = _CONFIG_FIELDS[key.strip()]
        try:
            fields[name] = read(text.strip())
        except ValueError as exc:
            raise ValueError(f"transform_config {key.strip()}={text!r}: {exc}") from exc
    return fields


def write_delta_pdf_h5(dpdf: DeltaPDF, vol: HKLVolume, p: DeltaPdfParams,
                       source_name: str, out_path: Path,
                       r_band: tuple[float, float] | None = None,
                       transform_config: str | None = None, *,
                       source_record: str | None = None,
                       edge_trim: int | None = None,
                       compression: Compression = "gzip") -> None:
    """Write the ΔPDF as a Mantid MDHistoWorkspace NeXus file.

    The layout of :func:`nebula3d.io.save_delta_pdf` (read back by
    :func:`nebula3d.io.load_delta_pdf`): data + x/y/z axes, the source
    volume's UB and unit cell in the oriented lattice (unit-cell gridlines,
    and each section drawn at its real angle), and the provenance as run logs
    — the same values ``examples/delta_pdf.py`` writes.  A run's ΔPDF also
    records its input's identity (*source_record*, :func:`_pdf_source_record`)
    and, made from the raw input, the *edge_trim* its load took, so a resumed
    run tells when it no longer follows from them.  *compression*: a run
    writes its working ΔPDF with :func:`~nebula3d.io.mantid_nxs.working_compression`
    (no filter on a disk, LZF in the browser); a ΔPDF saved for the user keeps
    the default, gzip: the smaller file, and one every HDF5 reader decodes.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_delta_pdf(
        out_path, dpdf.data, dpdf.x_axis, dpdf.y_axis, dpdf.z_axis,
        ub_matrix=vol.ub_matrix,
        logs={
            "q_max": float(dpdf.q_max),
            "apodization": str(dpdf.apodization),
            "window_shape": dpdf.window_shape,  # resolved: separable | ellipsoid
            "window_scale": (dpdf.window_ellipsoid.scale
                             if dpdf.window_ellipsoid is not None else 1.0),
            # why "auto" took the ellipsoid on a box of unequal axes (THY-113 P2-A)
            **({"window_note": str(note)}
               if (note := getattr(dpdf, "window_note", None)) else {}),
            **({"window_symmetry": str(declared)}
               if (declared := getattr(dpdf, "window_symmetry", None)) else {}),
            **({"window_open_weight": float(open_weight)}
               if (open_weight := getattr(dpdf, "window_open_weight", None)) is not None
               else {}),
            "source_file": source_name,
            "crop_hkl": _param_string(p.crop_hkl),
            "q_band": _param_string(p.q_band),
            "r_band": _param_string(r_band),
            "subtract_smooth_bg": _param_string(p.subtract_smooth_bg),
            "gaussian_sigma": float(p.gaussian_sigma),
            "zero_pad": int(p.zero_pad),
            "subtract_mean": int(p.subtract_mean),
            "transform_config": (transform_config if transform_config is not None
                                 else delta_pdf_transform_config(p)),
            **({"source_record": source_record} if source_record is not None else {}),
            **({"edge_trim": int(edge_trim)} if edge_trim is not None else {}),
            # the number of the ΔPDF's calculation (THY-121; none recorded: 1)
            "calculation": STAGE["pdf"].calculation,
        },
        compression=compression)


def _crop_hkl(vol: HKLVolume, crop_hkl: tuple[float, float, float] | None
              ) -> HKLVolume:
    """Symmetric ±crop_hkl crop of *vol* (matches ``compute_delta_pdf``)."""
    if crop_hkl is None:
        return vol
    h_max, k_max, l_max = crop_hkl
    ih = np.where(np.abs(vol.h_axis) <= h_max)[0]
    ik = np.where(np.abs(vol.k_axis) <= k_max)[0]
    il = np.where(np.abs(vol.l_axis) <= l_max)[0]
    sl = (slice(ih[0], ih[-1] + 1), slice(ik[0], ik[-1] + 1),
          slice(il[0], il[-1] + 1))
    return dataclasses.replace(
        vol, data=vol.data[sl], sigma=vol.sigma[sl], mask=vol.mask[sl],
        h_axis=vol.h_axis[ih[0]:ih[-1] + 1], k_axis=vol.k_axis[ik[0]:ik[-1] + 1],
        l_axis=vol.l_axis[il[0]:il[-1] + 1])


_CHECK_H_VALUES: tuple[float, ...] = (0.0, 1.0 / 3.0, 1.0)


def _plane_provider(
    x: np.ndarray | Callable[[int], np.ndarray],
) -> Callable[[int], np.ndarray]:
    """Uniform per-H-plane accessor for an ndarray or a plane callable."""
    if callable(x):
        return x
    return lambda i: x[i]


def _consistency_metrics(
    rec: np.ndarray,
    data: np.ndarray | Callable[[int], np.ndarray],
    region: np.ndarray | Callable[[int], np.ndarray],
    h_axis: np.ndarray, h_values: Sequence[float],
) -> tuple[dict, list]:
    """Pearson r + normalised RMS over *region*, plus per-H-plane r and figure rows.

    ``data`` and ``region`` may be full volumes or per-plane callables
    (``ih -> 2-D array``): the metrics stream plane-by-plane, so the
    memory-critical callers never materialise volume-sized temporaries (the
    previous ``np.corrcoef``/``np.mean`` implementation stacked ~4 compressed
    copies of the region on top of the back-FFT peak).  All reductions
    accumulate in float64 via ``np.dot`` (pairwise summation); the global
    scalars agree with ``np.corrcoef`` to ~1e-13 relative (summation order),
    and the per-plane r values are computed with ``np.corrcoef`` exactly as
    before.
    """
    data_at = _plane_provider(data)
    region_at = _plane_provider(region)

    def _r(a: np.ndarray, b: np.ndarray, m: np.ndarray) -> float:
        a, b = a[m], b[m]
        return float(np.corrcoef(a, b)[0, 1]) if a.size > 1 else float("nan")

    # Two-pass streaming statistics: means first, then centred second moments —
    # immune to the catastrophic cancellation a raw-moments single pass risks.
    n_planes = rec.shape[0]
    n_tot = 0
    sum_a = 0.0
    sum_b = 0.0
    for i in range(n_planes):
        m = region_at(i)
        if not m.any():
            continue
        a = rec[i][m]
        b = data_at(i)[m]
        n_tot += int(a.size)
        sum_a += float(a.sum(dtype=np.float64))
        sum_b += float(b.sum(dtype=np.float64))

    if n_tot > 0:
        mean_a = sum_a / n_tot
        mean_b = sum_b / n_tot
        # a = back-FFT, b = data, over the N voxels of the region:
        #   Pearson r = S_ab / √(S_aa · S_bb),  S_xy = Σ (x − x̄)·(y − ȳ)
        #   RMS = √(Σ (a − b)² / N);  normalised RMS = RMS / √(Σ b² / N)  (b's mean not removed)
        s_aa = s_bb = s_ab = s_dd = s_bb_raw = 0.0
        for i in range(n_planes):
            m = region_at(i)
            if not m.any():
                continue
            a = rec[i][m].astype(np.float64, copy=False)
            b = data_at(i)[m].astype(np.float64, copy=False)
            da = a - mean_a
            db = b - mean_b
            s_aa += float(np.dot(da, da))
            s_bb += float(np.dot(db, db))
            s_ab += float(np.dot(da, db))
            d = a - b
            s_dd += float(np.dot(d, d))
            s_bb_raw += float(np.dot(b, b))
        rms = float(np.sqrt(s_dd / n_tot))
        denom = float(np.sqrt(s_bb_raw / n_tot)) or 1.0
        # Clip like np.corrcoef does: on a (near-)perfect round trip the raw
        # quotient can round to 1 + O(1e-16), and the metric is bounded.
        pearson = (min(1.0, max(-1.0, s_ab / np.sqrt(s_aa * s_bb)))
                   if n_tot > 1 and s_aa > 0.0 and s_bb > 0.0 else float("nan"))
    else:
        rms = 0.0
        denom = 1.0
        pearson = float("nan")

    per_plane: dict[str, float] = {}
    rows = []
    for hv in h_values:
        ih = int(np.argmin(np.abs(h_axis - hv)))
        h_actual = float(h_axis[ih])
        d_ih = data_at(ih)
        m_ih = region_at(ih)
        r_plane = _r(rec[ih], d_ih, m_ih)
        per_plane[f"{h_actual:+.3f}"] = r_plane
        rows.append((h_actual, d_ih, rec[ih], m_ih, r_plane))
    metrics = {
        "pearson_r": float(pearson),
        "normalized_rms": rms / denom,
        "rms": rms,
        "n_voxels": n_tot,
        "per_plane_r": per_plane,
    }
    return metrics, rows


def _mirror_index(n: int, i: int) -> int | None:
    """The index of −Q along an axis of *n* voxels whose Q = 0 sits at n//2
    (the transform's origin, :func:`~nebula3d.analysis.delta_pdf.check_fft_origin`),
    or None where −Q is off the grid (index 0 of an even axis)."""
    # Q = 0 sits at index n//2, so −Q of index i is at j with j − n//2 = −(i − n//2)
    j = 2 * (n // 2) - i
    return j if 0 <= j < n else None


def _mirror_plane(a: np.ndarray, fill: float | bool) -> np.ndarray:
    """A 2-D plane at (−k, −l) about the transform's origin, *fill* where −Q is off the grid."""
    out = np.full_like(a, fill)
    nk, nl = a.shape
    k0 = 1 - nk % 2  # an even axis has no mirror for index 0
    l0 = 1 - nl % 2
    # index j maps to 2·(n//2) − j: reversing [k0, n) does exactly that.
    out[k0:, l0:] = a[k0:, l0:][::-1, ::-1]
    return out


def _even_part_metrics(
    rec: np.ndarray,
    data: np.ndarray | Callable[[int], np.ndarray],
    region: np.ndarray | Callable[[int], np.ndarray],
    window_axes: tuple[np.ndarray, ...] | None = None,
    mean: float = 0.0,
) -> dict:
    """The round trip against the data's even part under Q → −Q.

    The forward transform keeps the real part of the Fourier transform, which
    is the transform of the data's even part E(Q) = ½(I(Q) + I(−Q)) about the
    grid's origin: the back-FFT reproduces E, never the odd part. On
    unsymmetrised data the odd part is mostly counting noise, so r against the
    data measures that noise (r² ≈ 1 − the odd share), and a sound transform
    reads r ≈ 0.99 on the dev cases (docs/pilot-review.md, finding 3). Against
    E, over the voxels where both Q and −Q are in *region*, a sound transform
    gives r = 1 to rounding; a crop, a band or a transform fault lowers it.

    The transform takes the even part of the *windowed* data, w·(I − c), and
    the inverse divides the window out. With a window even about the origin
    that is E itself, and every window is.  With *window_axes* and the
    subtracted *mean* c, E is taken as c + ½(w·(I − c) + w′·(I′ − c))/w, primes
    at −Q, which is E wherever w′ = w.

    Returns ``pearson_r_even`` and ``normalized_rms_even`` (as
    :func:`_consistency_metrics` defines them, with E for the data),
    ``odd_share`` (the share of the data's variance there that is odd, which
    no real transform can keep) and ``n_voxels_even``.
    """
    data_at = _plane_provider(data)
    region_at = _plane_provider(region)
    n_h = rec.shape[0]

    def planes() -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        for i in range(n_h):
            j = _mirror_index(n_h, i)
            if j is None:
                continue
            m = region_at(i) & _mirror_plane(region_at(j), False)
            if not m.any():
                continue
            d = data_at(i)
            d_m = _mirror_plane(data_at(j), 0.0)
            if window_axes is None:
                e = 0.5 * (d + d_m)
            else:
                wh, wk, wl = window_axes
                w_kl = np.outer(wk, wl)
                w_i = wh[i] * w_kl
                w_m = wh[j] * _mirror_plane(w_kl, 0.0)
                m &= w_i > 0.0
                safe = np.where(m, w_i, 1.0)
                e = mean + 0.5 * ((d - mean) * w_i + (d_m - mean) * w_m) / safe
            yield (rec[i][m].astype(np.float64, copy=False), e[m].astype(np.float64, copy=False),
                   d[m].astype(np.float64, copy=False))

    n = 0
    sum_a = sum_e = sum_d = 0.0
    for a, e, d in planes():
        n += int(a.size)
        sum_a += float(a.sum())
        sum_e += float(e.sum())
        sum_d += float(d.sum())
    if n < 2:
        return {"pearson_r_even": float("nan"), "normalized_rms_even": float("nan"),
                "odd_share": float("nan"), "n_voxels_even": n}
    mean_a, mean_e, mean_d = sum_a / n, sum_e / n, sum_d / n
    # a = back-FFT, e = the even part E, d = data, over the n voxels with Q and −Q in the region:
    #   r_even = S_ae / √(S_aa · S_ee),  S_xy = Σ (x − x̄)·(y − ȳ)
    #   normalised RMS = √(Σ (a − e)² / n) / √(Σ e² / n)
    #   odd share = Σ (d − e)² / Σ (d − d̄)²
    s_aa = s_ee = s_ae = s_diff = s_ee_raw = s_odd = s_dd = 0.0
    for a, e, d in planes():
        da, de = a - mean_a, e - mean_e
        s_aa += float(np.dot(da, da))
        s_ee += float(np.dot(de, de))
        s_ae += float(np.dot(da, de))
        r = a - e
        s_diff += float(np.dot(r, r))
        s_ee_raw += float(np.dot(e, e))
        o = d - e
        s_odd += float(np.dot(o, o))
        dd = d - mean_d
        s_dd += float(np.dot(dd, dd))
    pearson = (min(1.0, max(-1.0, s_ae / np.sqrt(s_aa * s_ee)))
               if s_aa > 0.0 and s_ee > 0.0 else float("nan"))
    return {
        "pearson_r_even": float(pearson),
        "normalized_rms_even": float(np.sqrt(s_diff / n) / (np.sqrt(s_ee_raw / n) or 1.0)),
        "odd_share": float(s_odd / s_dd) if s_dd > 0.0 else float("nan"),
        "n_voxels_even": n,
    }


def pdf_consistency_check(
    vol: HKLVolume,
    dpdf: DeltaPDF,
    p: DeltaPdfParams,
    *,
    h_values: Sequence[float] = _CHECK_H_VALUES,
    figure_path: Path | None = None,
    consume_dpdf: bool = False,
    recon: HKLVolume | None = None,
) -> dict:
    """Back-FFT round-trip check: inverse-transform *dpdf* and compare to *vol*.

    Inverse-transforms the ΔPDF back to reciprocal space
    (:func:`~nebula3d.analysis.invert_delta_pdf`) and measures how well it
    reproduces the cleaned diffuse data it was built from (cropped to the
    transform window).  Returns a metrics dict — Pearson ``r`` and normalised
    RMS residual over the reliably-recovered region, plus per-H-plane ``r`` —
    and, when *figure_path* is given, writes a ``data | back-FFT | residual``
    comparison PNG.  A faithful ΔPDF gives ``r ≈ 1`` against the data's even
    part under Q → −Q (``pearson_r_even``, :func:`_even_part_metrics`), the part
    the real transform keeps; against the data itself r is limited by the odd
    part (``odd_share``), which on unsymmetrised data is mostly counting noise.
    A gross mismatch flags a transform bug or an over-aggressive ``crop_hkl`` /
    apodization.

    ``consume_dpdf=True`` releases ``dpdf.data`` during the inversion (this
    check never reads it afterwards) — the memory-critical in-browser pipeline
    passes it so the padded ΔPDF does not sit under the inverse FFT's complex
    transient.
    """
    if recon is None:
        recon = invert_delta_pdf(dpdf, deapodize=True, consume=consume_dpdf)
    data_vol = _crop_hkl(vol, p.crop_hkl)

    # Per-plane providers instead of volume-sized temporaries.  The zero-filled
    # comparison data (equivalent to masked_data() without the full NaN-filled
    # copy — masked_data() is NaN exactly where ~mask) is built one 2-D plane at
    # a time inside the streaming metrics, and the comparison region is exactly
    # recon.mask (& the |Q| band): the zero-fill makes every data voxel finite,
    # so the old ``recon.mask & isfinite(data)`` reduces to ``recon.mask``.
    def _data_plane(i: int) -> np.ndarray:
        d = data_vol.data[i]
        return np.where(data_vol.mask[i] & np.isfinite(d), d, 0.0)

    if p.q_band is not None:
        band = _band_limit_q(data_vol, p.q_band)[1]

        def _region_plane(i: int) -> np.ndarray:
            return recon.mask[i] & band[i]
    else:
        def _region_plane(i: int) -> np.ndarray:
            return recon.mask[i]

    metrics, rows = _consistency_metrics(
        recon.data, _data_plane, _region_plane, recon.h_axis, h_values)
    metrics.update(_even_part_metrics(recon.data, _data_plane, _region_plane,
                                      dpdf.window_axes, dpdf.subtracted_mean))
    metrics["crop_hkl"] = list(p.crop_hkl) if p.crop_hkl else None
    metrics["q_band"] = list(p.q_band) if p.q_band else None
    metrics["apodization"] = p.apodization
    if figure_path is not None:
        _write_consistency_figure(rows, Path(figure_path))
    return metrics


def _band_limit_q(
    vol: HKLVolume, q_band: tuple[float, float],
    q_mag: np.ndarray | None = None,
) -> tuple[HKLVolume, np.ndarray]:
    """Mask voxels outside the spherical |Q| shell [qmin, qmax] (Å⁻¹).

    ``q_mag`` (Å⁻¹, voxel |Q|) may be supplied to reuse an already-computed
    magnitude grid — recomputing it rebuilds a full meshgrid + UB matmul.
    """
    qmin, qmax = q_band
    if q_mag is None:
        q_mag = vol.q_magnitude()
    in_band = (q_mag >= qmin) & (q_mag <= qmax)
    return dataclasses.replace(vol, mask=vol.mask & in_band), in_band


def consistency_reconstruction(
    vol: HKLVolume,
    p: DeltaPdfParams,
    *,
    q_band: tuple[float, float] | None = None,
    r_band: tuple[float, float] | None = None,
    h_values: Sequence[float] = _CHECK_H_VALUES,
    symmetry_ops: Sequence[NDArray[np.int64]] | None = None,
) -> dict:
    """Band-limit (optional) → ΔPDF → inverse-FFT → compare; return sliceable volumes.

    Powers the interactive consistency view.  When *q_band* is given, keeps only
    the spherical |Q| shell ``[qmin, qmax]`` (Å⁻¹) of the diffuse data before the
    forward+inverse round trip, so the caller can see which ΔPDF features and how
    much signal come from low- vs high-|Q| data.  The band is the transform's own
    (``compute_delta_pdf(q_band=…)``, as :func:`delta_pdf` makes it), so ``dpdf``
    is the ΔPDF a run with ``DeltaPdfParams.q_band = q_band`` makes, bit for bit.
    Returns reciprocal-space
    ``HKLVolume``s (``recon``, ``data``) on the cropped grid — ready for
    :func:`nebula3d.visualization.extract_slice` — plus the metrics dict.  The
    residual panel is derived per-slice by the server layer (``data − recon``),
    not materialised here.
    """
    vol_c = _crop_hkl(vol, p.crop_hkl)
    # sigma is never read on this path (the round trip uses data + mask only, and
    # the returned "data" panel gets a broadcast-zero sigma below), so drop it —
    # one fewer volume-sized array resident through the forward+inverse FFT.
    if current_policy().lean_memory:
        vol_c = _drop_sigma(vol_c)
    in_band = np.ones(vol_c.data.shape, dtype=bool)
    # The full per-voxel |Q| grid is only needed to build the band mask.  When no
    # |Q| band is requested, skip it entirely and get the q_data_max scalar from
    # the 8 box corners (exact — |Q| is convex), avoiding a ~48M-voxel meshgrid.
    if q_band is not None:
        q_mag_c = vol_c.q_magnitude()
        in_band = _band_limit_q(vol_c, q_band, q_mag=q_mag_c)[1]
        q_data_max = float(q_mag_c.max())
        del q_mag_c  # free the full |Q| grid before the FFTs allocate
    else:
        q_data_max = _q_max_from_axes(
            vol_c.h_axis, vol_c.k_axis, vol_c.l_axis, vol_c.ub_matrix)
    # The pipeline's own transform (delta_pdf).  The band goes to it and is not
    # put into the volume's mask: masked voxels leave the support, which fits
    # the window to the band and blurs the smooth background from the cut
    # volume.  The run does neither; it takes the mean over the band, and so
    # does this, the transform's band being the run's.
    dpdf = delta_pdf(vol_c, dataclasses.replace(p, crop_hkl=None, q_band=q_band),
                     symmetry_ops=symmetry_ops)

    # max R for the UI scale — farthest real-space corner (Å).  |r| is convex
    # in the oblique (x, y, z), so its maximum over the box is at a corner.
    angles = dpdf.cell_angles
    ends = [np.array([ax[0], ax[-1]]) for ax in (dpdf.x_axis, dpdf.y_axis, dpdf.z_axis)]
    r_data_max = float(real_space_radius(
        ends[0][:, None, None], ends[1][None, :, None], ends[2][None, None, :],
        angles).max())

    if r_band is not None:
        rmin, rmax = r_band
        # True |r| from the separable oblique axes — one volume-sized array,
        # no X/Y/Z meshgrids.
        R = real_space_radius(dpdf.x_axis[:, None, None], dpdf.y_axis[None, :, None],
                              dpdf.z_axis[None, None, :], angles)
        r_mask = (R >= rmin) & (R <= rmax)
        dpdf.data = np.where(r_mask, dpdf.data, 0.0)

    recon = invert_delta_pdf(dpdf, deapodize=True)
    if q_band is not None:
        # Nothing was transformed outside it: left blank.  The inverse's mask
        # already is (the ΔPDF's support holds the band); this states it here.
        recon.mask &= in_band
    # isfinite(masked_data()) without the full NaN-filled copy (see
    # pdf_consistency_check): masked_data is NaN where ~mask.
    data = np.where(vol_c.mask & in_band & np.isfinite(vol_c.data), vol_c.data, 0.0)
    region = recon.mask & np.isfinite(data) & in_band
    metrics, _rows = _consistency_metrics(
        recon.data, data, region, recon.h_axis, h_values)
    metrics.update(_even_part_metrics(recon.data, data, region,
                                      dpdf.window_axes, dpdf.subtracted_mean))
    metrics["q_data_max"] = q_data_max
    metrics["q_band"] = list(q_band) if q_band else None
    metrics["r_data_max"] = r_data_max
    metrics["r_band"] = list(r_band) if r_band else None
    metrics["crop_hkl"] = list(p.crop_hkl) if p.crop_hkl else None
    metrics["apodization"] = p.apodization

    # sigma/mask of the "data" panel are never read numerically by the viewer
    # (it slices .data), so use zero-stride broadcast views instead of two more
    # full volume-sized arrays.
    zero_sigma = np.broadcast_to(recon.data.dtype.type(0.0), recon.data.shape)
    all_valid = np.broadcast_to(True, recon.data.shape)
    data_vol = dataclasses.replace(vol_c, data=data, sigma=zero_sigma, mask=all_valid)
    # No materialised residual volume: the viewer's residual panel is computed
    # per 2-D slice as data − recon by the server layer (identical values —
    # slicing is nearest-plane, and recon's NaN masking survives subtraction),
    # saving one full volume in every cached reconstruction.
    return {"metrics": metrics, "recon": recon, "data": data_vol, "dpdf": dpdf}


def _write_consistency_figure(rows: list, out_png: Path) -> None:
    """data | back-FFT | residual panels per H plane (lazy matplotlib)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = len(rows)
    fig, axes = plt.subplots(n, 3, figsize=(13, 4 * n), squeeze=False)
    titles = ["data  I(Q)", "back-FFT  IFFT[ΔPDF]", "residual (data − recon)"]
    for r, (hv, d2, r2, m2, rho) in enumerate(rows):
        finite = d2[np.isfinite(d2)]
        vmax = float(np.nanpercentile(finite, 99)) if finite.size else 1.0
        rscale = float(np.nanpercentile(np.abs(d2[m2]), 99)) if m2.any() else 1.0
        panels = [(d2, "magma", 0.0, vmax), (r2, "magma", 0.0, vmax),
                  (d2 - r2, "RdBu_r", -rscale, rscale)]
        for c, (panel, cmap, vmin, vmx) in enumerate(panels):
            ax = axes[r][c]
            ax.imshow(panel.T, origin="lower", cmap=cmap, vmin=vmin, vmax=vmx,
                      aspect="auto")
            extra = f"  r={rho:.4f}" if c == 1 else ""
            ax.set_title(f"H={hv:+.3f}  {titles[c]}{extra}", fontsize=9)
            ax.set_xticks([])
            ax.set_yticks([])
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=110)
    plt.close(fig)


#: The cleanup stages, in order: each reads the output of the last one before
#: it that the run's settings switch on (PipelineParams.stage_enabled).  The
#: symmetry average comes first, and is off by default.
_CLEANUP_STAGES: tuple[str, ...] = tuple(s.name for s in STAGE_TABLE if s.cleanup)

#: Each stage's name in the run's log.
_STAGE_NAMES: dict[str, str] = {s.name: s.log_name for s in STAGE_TABLE}

#: What a cleanup stage switched off leaves undone.
_LEFT_UNDONE: dict[str, str] = {s.name: s.left_undone for s in STAGE_TABLE
                                if s.left_undone is not None}


def _disabled_notice(stage: str) -> str:
    """The "skip" line of a stage the run's settings switch off: what a
    cleanup stage leaves undone, or the check's."""
    undone = _LEFT_UNDONE.get(stage)
    return f"{_STAGE_NAMES[stage]} disabled" + ("" if undone is None else f" ({undone})")


def _stage_names(stages: Sequence[str]) -> str:
    """``"ring removal and Bragg punch"``: the stages' log names as a list."""
    names = [_STAGE_NAMES[s] for s in stages]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _passed_through_notice(p: PipelineParams, stage: str, src: Path) -> str | None:
    """The log line of *stage* (a cleanup stage or ``"pdf"``) naming the
    volume *src* it reads when the stages right before it are switched off
    (None when they are not), so the log says which one it took."""
    upto = (_CLEANUP_STAGES.index(stage)
            if stage in _CLEANUP_STAGES else len(_CLEANUP_STAGES))
    off: list[str] = []
    for prev in reversed(_CLEANUP_STAGES[:upto]):
        # The symmetry average is off by default: no news when it is.
        if p.stage_enabled(prev) or STAGE[prev].optional:
            break
        off.insert(0, prev)
    if not off:
        return None
    if stage == "pdf":  # the flatten is among them: no background removed
        return (f"{_stage_names(off)} disabled: the ΔPDF transforms "
                f"{Path(src).name}, with no background removed")
    return f"{_stage_names(off)} disabled: the {_STAGE_NAMES[stage]} reads {Path(src).name}"


def _pdf_source_record(src: Path, p: PipelineParams, paths: PipelinePaths, *,
                       mask_column: bool = True) -> str:
    """The ΔPDF's record of its input *src* (its ``source_record`` log): a
    digest of the input's identity as a cleanup stage records it
    (:func:`stage_record`), with the symmetry setting when it is the raw input,
    whose load trims the coverage edge across symmetry orbits.  Without
    *mask_column*: as versions recorded it that did not read a text file's mask."""
    source = _source_identity(src, p, paths)
    identity: dict[str, Any] = {
        "source": source if mask_column else _without_mask_column(source)}
    if src == paths.input:
        identity["symmetry"] = _symmetry_setting(p)
    return _digest(json.dumps(_canonical(identity), sort_keys=True))


def recorded_edge_trim(logs: Mapping[str, Any]) -> int | None:
    """The edge trim the *logs* of a ΔPDF made from the raw input record, in
    voxel layers (a number written to the file reads back as a float); None
    when they hold none, or no whole number of layers."""
    try:
        trim = float(logs["edge_trim"])
    except (KeyError, TypeError, ValueError):
        return None
    return int(trim) if trim >= 0 and trim.is_integer() else None


@functools.lru_cache(maxsize=1)
def _symmetry_settings_tried() -> tuple[str | None, ...]:
    """The symmetry settings :func:`recorded_trim_symmetry` tries: ``"auto"``
    (the default), none, and each Laue class as its list of operations and as
    its generators."""
    classes = [text for name, gens in LAUE_PRESETS if name != "1"
               for text in (laue_group(name).ops_text, gens)]
    return ("auto", None, *classes)


def recorded_trim_symmetry(source_record: str, src: str | Path,
                           edge_trim: int) -> tuple[bool, str | None]:
    """The symmetry setting of the run whose ΔPDF, made from the raw input
    *src* with *edge_trim*, holds *source_record*: whether it was found, and
    the setting (``PipelineParams.symmetry``).

    The record is a digest (:func:`_pdf_source_record`), so the settings a run
    is likely to have had are tried (:func:`_symmetry_settings_tried`).  Not
    found: operations written another way, or a raw input that changed since;
    the setting is then the default, ``"auto"``.
    """
    paths = pipeline_paths(src)
    for symmetry in _symmetry_settings_tried():
        p = PipelineParams(edge_trim=edge_trim, symmetry=symmetry)
        if _pdf_source_record(paths.input, p, paths) == source_record:
            return True, symmetry
    return False, "auto"


def _pdf_staleness(pdf_path: Path, expected_src: str, expected_config: str,
                   src_path: Path | None = None, *,
                   expected_record: str | None = None,
                   maskless_record: str | None = None,
                   edge_trim: int | None = None,
                   precision: str | None = None) -> str | None:
    """Why the existing ΔPDF *pdf_path* would not follow from its input (None
    when it does): made from another file than *expected_src*, or with
    another *expected_config* (its provenance only — the ΔPDF array is not
    read; either file layout); older than its input *src_path* (made from
    what the input held before a stage upstream last ran, the ΔPDF switched
    off then); or, given the *expected_record* of its input
    (:func:`_pdf_source_record`), recording another one, or none;
    *maskless_record* is the one of a version that took the voxels the input
    rejects as measured.  The raw input's *edge_trim*, when it transforms the
    raw input, names an edge trim that changed.  An input that is not there is
    not compared.  Given the run's *precision*, it is also made by this
    version's number of the ΔPDF's calculation (its ``calculation`` log; none
    recorded: 1) and stored in that precision."""
    if not pdf_path.exists():
        return "it is missing"
    try:
        if src_path is not None and pdf_path.stat().st_mtime < src_path.stat().st_mtime:
            return f"it is older than {src_path.name}"
    except OSError:
        pass  # the input is not there to compare with: the provenance decides
    try:
        logs = load_delta_pdf(pdf_path, read_data=False).logs
    except Exception:
        return "its file cannot be read"
    if logs.get("source_file", "") != expected_src:
        made_from = logs.get("source_file", "") or "another file"
        return f"it was made from {made_from}, not {expected_src}"
    if logs.get("transform_config", "") != expected_config:
        return "it was made with other ΔPDF settings"
    if precision is not None:
        # What the ΔPDF records of itself, whether or not its input is there:
        # the number of its calculation (none recorded, or none readable: 1) and
        # the precision its file records (its data's dtype, the run's precision).
        made = logs.get("calculation", 1)
        try:
            made = int(made)  # type: ignore[call-overload]
        except (TypeError, ValueError, OverflowError):
            made = 1
        made_in = stored_precision(pdf_path)
        reason = calculation_difference("pdf", made, pdf_path, src_path) or (
            None if made_in == precision
            else f"it was computed in {made_in}, and this run computes in {precision}")
        if reason is not None:
            return reason
    if expected_record is None:
        return None
    if not logs.get("source_record"):
        return NO_RECORD_REASON
    if src_path is not None and not src_path.exists():
        return None
    if str(logs.get("source_record")) == maskless_record != expected_record:
        return _mask_reason(src_path.name if src_path is not None else expected_src)
    if edge_trim is not None and str(logs.get("edge_trim", "")) != str(edge_trim):
        return f"it was made with edge trim {logs.get('edge_trim', 'unrecorded')}, now {edge_trim}"
    if str(logs.get("source_record")) != expected_record:
        name = src_path.name if src_path is not None else expected_src
        return f"{name} changed since it was made"
    return None


def _pdf_is_current(pdf_path: Path, expected_src: str, expected_config: str,
                    src_path: Path | None = None, *,
                    expected_record: str | None = None,
                    edge_trim: int | None = None) -> bool:
    """Whether the ΔPDF *pdf_path* follows from its input (:func:`_pdf_staleness`)."""
    return _pdf_staleness(pdf_path, expected_src, expected_config, src_path,
                          expected_record=expected_record, edge_trim=edge_trim) is None


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
@dataclass
class PipelinePaths:
    """Chained on-disk artifacts for one input volume (names match run_pipeline)."""

    input: Path
    # The symmetry average's output (stage 0, off by default).
    symmetrized: Path
    ringremoved: Path
    ring_diagnostics_json: Path
    braggpunched: Path
    bragg_profile_json: Path
    backfilled: Path
    flattened: Path
    delta_pdf: Path
    # The volume the ΔPDF transforms: the output of the last cleanup stage
    # switched on (flattened with the flatten on, else backfilled, …), the raw
    # input with all of them off.
    pdf_input: Path
    pdf_check_json: Path
    pdf_check_png: Path


def pipeline_paths(input_path: str | Path, *, proc_dir: str | Path | None = None,
                   flatten_enabled: bool = True, rings_enabled: bool = True,
                   punch_enabled: bool = True,
                   backfill_enabled: bool = True,
                   symmetry_average_enabled: bool = False) -> PipelinePaths:
    """Resolve the chained output paths for ``input_path``.

    Names match ``examples/run_pipeline.py`` exactly so the viewers and the
    multi-volume auto-detection find the same ``*_delta_pdf.h5`` files.  They
    do not depend on the stages' switches (``*_enabled``, as in
    :class:`PipelineParams`), which name ``pdf_input`` only.
    """
    inp = Path(input_path)
    proc = Path(proc_dir) if proc_dir is not None else Path("data/processed")
    # Each stage's files, named as the stage table says (nebula3d.stages).
    files = {name: proc / file for name, file in _file_names(inp.stem).items()}
    switched_on = {"symmetry_average": symmetry_average_enabled, "rings": rings_enabled,
                   "punch": punch_enabled, "backfill": backfill_enabled,
                   "flatten": flatten_enabled}
    last_on = next((s for s in reversed(_CLEANUP_STAGES) if switched_on[s]), None)
    return PipelinePaths(
        input=inp, **files,
        pdf_input=inp if last_on is None else files[_output_field(last_on)],
    )


def _output_field(stage: str) -> str:
    """The :class:`PipelinePaths` field of the output *stage* writes (the
    volume a cleanup stage hands on, the ΔPDF)."""
    out = STAGE[stage].output
    if out is None:
        raise ValueError(f"the {stage} stage writes no output of its own")
    return out.field


def _output_of(stage: str, paths: PipelinePaths) -> Path:
    """The output *stage* writes, in *paths*."""
    return getattr(paths, _output_field(stage))


def _run_paths(input_path: str | Path, p: PipelineParams, *,
               proc_dir: str | Path | None = None) -> PipelinePaths:
    """:func:`pipeline_paths` with the stages' switches of *p*."""
    return pipeline_paths(input_path, proc_dir=proc_dir,
                          symmetry_average_enabled=p.symmetry_average_enabled,
                          rings_enabled=p.rings_enabled,
                          punch_enabled=p.punch_enabled,
                          backfill_enabled=p.backfill_enabled,
                          flatten_enabled=p.flatten_enabled)


def _stage_input(stage: str, p: PipelineParams, paths: PipelinePaths,
                 selected: Collection[str],
                 inputs: Mapping[str, Path] | None = None) -> Path:
    """The volume *stage* (a cleanup stage, ``"pdf"`` or ``"pdf_check"``)
    reads in a run of the *selected* stages with the settings *p*.

    The output of the last stage before it that *p* switches on: the file this
    run writes when that stage is selected, else the one on disk, from *inputs*
    where it names it (a tuning trial reads its run's); where it is not there
    the run is refused (:data:`INPUT_MISSING`).  Else the raw input.
    """
    upto = (_CLEANUP_STAGES.index(stage)
            if stage in _CLEANUP_STAGES else len(_CLEANUP_STAGES))
    for prev in reversed(_CLEANUP_STAGES[:upto]):
        if p.stage_enabled(prev):
            out = _output_of(prev, paths)
            return out if inputs is None or prev in selected else inputs.get(prev, out)
    return paths.input


#: :func:`resume_plan`'s reasons for a stage computed whatever its output holds.
FORCED_REASON = "forced"
MISSING_REASON = "no output yet"


def _forced(stage: str, force: bool, force_from: str | None) -> bool:
    """Whether a run with *force* or *force_from* computes *stage* whatever
    its output holds: every stage with *force*, *force_from* and every stage
    after it with that (a name that is no stage forces none)."""
    if force:
        return True
    return (force_from is not None and force_from in STAGES
            and STAGES.index(stage) >= STAGES.index(force_from))


def _pdf_reason(p: PipelineParams, paths: PipelinePaths, pdf_input: Path,
                configs: Collection[str]) -> str | None:
    """Why the ΔPDF on disk would not follow from *pdf_input* with the run's
    settings (None when it does, made with one of the transform *configs*)."""
    raw = pdf_input == paths.input
    record = _pdf_source_record(pdf_input, p, paths)
    maskless = _pdf_source_record(pdf_input, p, paths, mask_column=False)
    reasons = [_pdf_staleness(paths.delta_pdf, pdf_input.name, config, pdf_input,
                              expected_record=record, maskless_record=maskless,
                              edge_trim=int(p.edge_trim) if raw else None,
                              precision=p.precision)
               for config in configs]
    if None not in reasons:
        return reasons[0]
    return _operations_difference(paths.delta_pdf, p, pdf_input, paths.input)


def resume_plan(
    input_path: str | Path,
    params: PipelineParams | None = None,
    *,
    proc_dir: str | Path | None = None,
    stages: Sequence[str] = STAGES,
    force: bool = False,
    force_from: str | None = None,
    inputs: Mapping[str, Path] | None = None,
    pdf_configs: Collection[str] | None = None,
) -> dict[str, str]:
    """Which stages :func:`run_pipeline` computes with these arguments, and why.

    The single source of truth for the resume rule, shared by
    ``run_pipeline`` itself (every stage, the check included), by the
    browser's out-of-band ring stage (:func:`ring_stage_pending`) and its
    WebGPU ΔPDF (``nebula3d.webbridge``), and by the Configure page's stage
    track, which shows the outputs a run would make again.  Each stage it computes
    maps to the reason: :data:`FORCED_REASON`, :data:`MISSING_REASON`, or
    why its output on disk no longer follows from its input and settings:
    its record says it was made from another input, edge trim, symmetry or
    settings, or it records nothing (:func:`stage_staleness`,
    :func:`_pdf_staleness`), or the stage before it is computed again, so
    its input changes.  A stage it reuses, or does not run, is left out.

    *pdf_configs*: the ΔPDF transform configs a ΔPDF on disk may carry and
    follow (default: the run's own, :func:`delta_pdf_transform_config`); the
    browser's WebGPU ΔPDF stamps its own as well.
    """
    p = params or PipelineParams()
    p, _ = resolve_symmetry_average(p, input_path)
    selected = [s for s in STAGES if s in set(stages)]
    paths = _run_paths(input_path, p, proc_dir=proc_dir)
    made_by = {_output_of(stage, paths): stage for stage in _CLEANUP_STAGES}
    plan: dict[str, str] = {}

    def forced(stage: str) -> bool:
        return _forced(stage, force, force_from)

    def input_made_again(src: Path) -> str | None:
        up = made_by.get(src)
        return (f"its input {src.name} is made again first"
                if up is not None and up in plan else None)

    for stage in _CLEANUP_STAGES:
        if stage not in selected or not p.stage_enabled(stage):
            continue
        out = _output_of(stage, paths)
        if forced(stage):
            plan[stage] = FORCED_REASON
            continue
        if not out.exists():
            plan[stage] = MISSING_REASON
            continue
        src = _stage_input(stage, p, paths, selected, inputs)
        reason = input_made_again(src)
        if reason is None:
            try:
                reason = (_symmetrized_staleness(p, paths)
                          if STAGE[stage].record == "stage+average"
                          else stage_staleness(stage, p, src, out, paths))
            except SymmetryAverageError:
                continue  # no Laue class to average over: the run refuses first
        if reason is not None:
            plan[stage] = reason

    if "pdf" in selected:
        pdf_input = _stage_input("pdf", p, paths, selected, inputs)
        if forced("pdf"):
            plan["pdf"] = FORCED_REASON
        elif not paths.delta_pdf.exists():
            plan["pdf"] = MISSING_REASON
        else:
            configs = (pdf_configs if pdf_configs is not None
                       else (delta_pdf_transform_config(p.delta_pdf),))
            reason = input_made_again(pdf_input) or _pdf_reason(p, paths, pdf_input, configs)
            if reason is not None:
                plan["pdf"] = reason
    if "pdf_check" in selected and p.pdf_check_enabled:
        if forced("pdf_check"):
            plan["pdf_check"] = FORCED_REASON
        elif "pdf" in plan:
            plan["pdf_check"] = f"its input {paths.delta_pdf.name} is made again first"
        elif not all(getattr(paths, f).exists() for f in _stage_files("pdf_check", p)):
            plan["pdf_check"] = MISSING_REASON
        elif (reason := check_staleness(paths.pdf_check_json, paths.delta_pdf)) is not None:
            plan["pdf_check"] = reason
    # One check, whatever the reason each stage runs: every saved output the run
    # reads and does not make again, through the outputs it was made from, back
    # to the raw input, must be this version's (number, precision, a record).
    refused, _unchecked = _out_of_date_reads(p, paths, plan, selected, inputs)
    if refused is not None:
        stage, reason = refused
        plan[stage] = reason
    return plan


#: The start of the reason :func:`resume_plan` gives the first stage of a run
#: that would read a saved output it does not make again, and that output, or
#: one it was made from, is out of date (another number of its stage's
#: calculation, another precision, or its own input made again since);
#: :func:`run_pipeline` refuses such a run (:class:`StaleInputError`).
INPUT_OUT_OF_DATE = "its input is out of date"
#: ... and where that output is not there.
INPUT_MISSING = "its input is missing"
_REFUSED = (INPUT_OUT_OF_DATE, INPUT_MISSING)


def _stage_of_file(path: Path) -> str | None:
    """The stage whose output (or side file) *path* is, by the end of its name
    (the stage table's names extend the one before's); None for another file."""
    names = _file_names("")
    ends = sorted(((names[f.field], s.name) for s in STAGE_TABLE for f in s.files),
                  key=lambda end: -len(end[0]))
    for end, stage in ends:
        if path.name.endswith(end) and path.name != end:
            return stage
    return None


def _made_from(recorded: object, source: Path, *, pdf: bool) -> bool | None:
    """Whether the output that recorded *recorded* of its input (a stage
    record's ``source``; the ΔPDF's ``source_record`` with *pdf*) was made
    from the stage output that lies at *source* now: the identity a resumed
    run compares (:func:`_source_identity`).  None when it cannot be told:
    nothing was recorded, or the file at *source* records nothing (it was
    known by its size and date, and a copy has another date)."""
    if not recorded or _read_text_attr(source, _STAGE_RECORD_ATTR) is None:
        return None
    now: object = _output_identity(source)
    if pdf:
        now = _digest(json.dumps(_canonical({"source": now}), sort_keys=True))
    return bool(recorded == now)


def _out_of_date_from(start: Path, raw: Path, p: PipelineParams,
                      pdf_input: tuple[Path, Path] | None = None,
                      inputs: Mapping[str, Path] | None = None,
                      ) -> tuple[tuple[str, Path, str] | None, Path | None]:
    """The earliest output out of date among *start* and the outputs it was
    made from, back to the raw input *raw* (its stage, the file, why); None
    when every one is this version's.

    Each file's record names its source (``source_file``; the ΔPDF's run log
    alike), which lies in the file's own folder or is one of the run's
    *inputs* (a tuning trial's: a chosen flatten in the tuning run, its
    backfill in ``processed/``): the one it was made from, by the identity it
    recorded (:func:`_made_from`).  A file is out of date when another number
    of its stage's calculation made it, when it was written in another
    precision than the run's, or when the output it was made from has been
    made again since (none that lies there is the one).  A stage output that records nothing (one an
    earlier version wrote, or one put there by hand) cannot be checked: the
    walk stops there and returns it as the second value, read as it is.  The
    raw input is never judged: what the user gives as the input is the input,
    whatever it records.  The walk stops at a source that is not there:
    nothing earlier can be read.  *pdf_input*, (the run's ΔPDF, its input),
    is the input that ΔPDF is judged against, wherever it lies (a tuning
    trial's, a raw input in another folder)."""
    found: tuple[str, Path, str] | None = None
    unchecked: Path | None = None
    seen: set[Path] = set()
    current: Path | None = start
    while current is not None and current not in seen:
        seen.add(current)
        if current == raw or current.name == raw.name or not current.exists():
            break
        record = read_stage_record(current)
        source: object = None
        made_from: object = None
        stage: object = None
        if record is not None:
            stage = record.get("stage")
            if isinstance(stage, str) and stage in STAGE:
                why = (calculation_difference(stage, recorded_calculation(record), current)
                       or precision_difference(current, p))
                if why is not None:
                    found = (stage, current, why)
            source, made_from = record.get("source_file"), record.get("source")
        elif _stage_of_file(current) == "pdf":
            stage = "pdf"
            of = pdf_input[1] if pdf_input and pdf_input[0] == current else None
            why = _pdf_own_difference(current, p, of) or (
                _operations_difference(current, p, of, raw) if of is not None else None)
            if why is not None:
                found = ("pdf", current, why)
            try:
                logs = load_delta_pdf(current, read_data=False).logs
                source, made_from = logs.get("source_file"), logs.get("source_record")
            except Exception:
                source = None
        else:
            if _stage_of_file(current) is not None:
                unchecked = current
            break  # nothing recorded: neither checked, nor followed further
        if not isinstance(source, str) or not source or source == raw.name:
            break
        there = [f for f in dict.fromkeys((*(inputs or {}).values(), current.parent / source))
                 if f.name == source and f.exists()]
        if not there:
            break
        is_it = [_made_from(made_from, f, pdf=stage == "pdf") for f in there]
        if True in is_it:
            current = there[is_it.index(True)]
        elif None in is_it:
            current = there[is_it.index(None)]
        else:
            if isinstance(stage, str) and stage in STAGE:
                found = (stage, current, f"{source} changed since it was made")
            current = there[0]
    return found, unchecked


def _out_of_date_reads(p: PipelineParams, paths: PipelinePaths, plan: Mapping[str, str],
                       selected: Collection[str], inputs: Mapping[str, Path] | None
                       ) -> tuple[tuple[str, str] | None, list[Path]]:
    """The first stage of the run whose input is not there, or that reads, or
    keeps, a saved output it does not make again and that is out of date, or
    made from one that is (:func:`_out_of_date_from`), with the reason to
    refuse; None when there is none.  Decided from the files themselves: a
    stage *plan* makes again reads its input (the check also the ΔPDF); a
    selected stage it reuses keeps its output on disk as the run's result.
    The second value: the stage outputs read that record nothing, which
    cannot be checked (:func:`_out_of_date_from`)."""
    unchecked: list[Path] = []
    # The ΔPDF on disk is judged against the input it reads, wherever that is.
    pdf_in = _stage_input("pdf", p, paths, selected, inputs)
    made_again = {_output_of(stage, paths) for stage in _CLEANUP_STAGES if stage in plan}
    if "pdf" in plan:
        made_again.add(paths.delta_pdf)
    for stage in STAGES:
        if stage not in selected or not _switched_on(stage, p):
            continue
        source = _stage_input(stage, p, paths, selected, inputs)
        if not (source in made_again or source == paths.input or source.exists()):
            name = STAGE[_stage_of_file(source) or stage].log_name
            return (stage, (f"{INPUT_MISSING}: the {name} is switched on but has no output "
                            f"({source.name}), and this run does not make it: run from the "
                            f"{name}, or switch it off")), unchecked
        if stage in plan:
            reads = [paths.delta_pdf, source] if stage == "pdf_check" else [source]
        elif stage == "pdf_check":
            reads = [paths.delta_pdf]  # the check kept describes the ΔPDF on disk
        else:
            reads = [paths.delta_pdf if stage == "pdf" else _output_of(stage, paths)]
        for src in reads:
            if src in made_again or src == paths.input:
                continue
            found, blank = _out_of_date_from(
                src, paths.input, p, (paths.delta_pdf, pdf_in), inputs)
            if blank is not None and blank not in unchecked:
                unchecked.append(blank)
            if found is None:
                continue
            old_stage, old, why = found
            name = STAGE[old_stage].log_name
            via = "" if old == src else f", made from {old.name}"
            return (stage, (f"{INPUT_OUT_OF_DATE}: it reads {src.name}{via}: {why}; this run "
                            f"does not make the {name} again: run from the {name}")), unchecked
    return None, unchecked


def _pdf_own_difference(pdf_path: Path, p: PipelineParams,
                        source: Path | None = None) -> str | None:
    """Why the ΔPDF on disk was not made by this version's calculation in the
    run's precision (None when it was), from what it records of itself, and
    its input *source* when the caller knows it (:func:`calculation_difference`)."""
    try:
        logs = load_delta_pdf(pdf_path, read_data=False).logs
    except Exception:
        return "its file cannot be read"
    try:
        made = int(logs.get("calculation", 1))  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):
        made = 1
    made_in = stored_precision(pdf_path)
    return calculation_difference("pdf", made, pdf_path, source) or (
        None if made_in == p.precision
        else f"it was computed in {made_in}, and this run computes in {p.precision}")


class StaleInputError(ValueError):
    """A run reads an output it does not make again, and that output is out of
    date: another number of its stage's calculation, or another precision,
    made it, or the output it was made from has been made again since
    (:data:`INPUT_OUT_OF_DATE`); or it is not there (:data:`INPUT_MISSING`).
    Run from that stage."""


def refuse_out_of_date_inputs(plan: Mapping[str, str]) -> None:
    """Refuse the run of *plan* (:func:`resume_plan`'s) when a stage it runs
    reads an output it does not make again and that is out of date
    (:class:`StaleInputError`, naming the stage and the output): what it
    would make would build on a result this version no longer computes."""
    refused = [f"{_STAGE_NAMES.get(stage, stage)}: {reason}"
               for stage, reason in plan.items() if reason.startswith(_REFUSED)]
    if refused:
        raise StaleInputError("; ".join(refused))


def ring_stage_pending(
    input_path: str | Path,
    params: PipelineParams | None = None,
    *,
    proc_dir: str | Path | None = None,
    stages: Sequence[str] = STAGES,
    force: bool = False,
    force_from: str | None = None,
    inputs: Mapping[str, Path] | None = None,
) -> bool:
    """Would :func:`run_pipeline` (re)compute the ring stage with these args?

    The stage-1 resume gate of callers that run the ring stage out-of-band
    (the browser's ``webbridge.run_async`` fan-out), from :func:`resume_plan`,
    the rule ``run_pipeline`` itself follows — so resume/force semantics can
    never drift between the two.
    """
    p = params or PipelineParams()
    if "rings" not in set(stages) or not p.rings_enabled:
        return False
    plan = resume_plan(input_path, p, proc_dir=proc_dir, stages=stages,
                       force=force, force_from=force_from, inputs=inputs)
    refuse_out_of_date_inputs(plan)
    return "rings" in plan


# ---------------------------------------------------------------------------
# The stages' steps: what each one computes and writes when a run makes its
# output again (run_pipeline decides which, from resume_plan, in the order of
# the stage table)
# ---------------------------------------------------------------------------
@dataclass
class _Run:
    """One :func:`run_pipeline` call, as its stages' steps share it."""

    p: PipelineParams
    paths: PipelinePaths
    selected: Sequence[str]
    inputs: Mapping[str, Path] | None
    progress: ProgressFn | None
    #: The volume the ΔPDF transforms, and the check compares with.
    pdf_input: Path
    #: The closed group the symmetry average averages over.
    group: LaueGroup | None = None
    #: In-memory pass-through between consecutive stages (see run_pipeline),
    #: with the punch record when the punch handed it on.
    carry: HKLVolume | None = None
    carry_path: Path | None = None
    carry_punched: np.ndarray | None = None
    #: The ΔPDF computed in this run and its input volume, for the check.
    dpdf: DeltaPDF | None = None
    pdf_vol: HKLVolume | None = None

    def source(self, stage: str) -> Path:
        """The stage's input, and a log line naming it when stages right
        before it are switched off."""
        src = _stage_input(stage, self.p, self.paths, self.selected, self.inputs)
        notice = _passed_through_notice(self.p, stage, src)
        if notice is not None:
            _emit(self.progress, stage, "progress", None, notice)
        return src

    def load(self, src: Path, stage: str) -> HKLVolume:
        """The volume *src*: the one the stage before handed on when it is
        that one, else read from disk (the raw input with its coverage edge
        trimmed)."""
        return self.load_with_record(src, stage)[0]

    def load_with_record(self, src: Path,
                         stage: str) -> tuple[HKLVolume, np.ndarray | None]:
        """The volume *src* (as :meth:`load`) and the punch record handed on
        with it: None when the stage before handed on none, or *src* was
        read from disk."""
        carried = self.carry is not None and self.carry_path == src
        vol, punched = (self.carry, self.carry_punched) if carried else (None, None)
        # consume (or drop a stale carry)
        self.carry, self.carry_path, self.carry_punched = None, None, None
        if vol is not None:
            return vol, punched
        if src == self.paths.input:  # the raw input: trim its coverage edge
            return load_input(src, self.p, progress=self.progress, stage=stage), None
        return nebula3d.load(src, dtype=self.p.np_dtype()), None

    def hand_on(self, out: HKLVolume, path: Path,
                punched: np.ndarray | None = None) -> None:
        """Hand the output *out*, saved to *path*, on to the next stage, with
        the punch record *punched* when the punch made it."""
        self.carry, self.carry_path, self.carry_punched = out, path, punched


def _symmetry_average_step(run: _Run) -> None:
    """Stage 0: the raw input averaged over its Laue class."""
    p, paths, progress, group = run.p, run.paths, run.progress, run.group
    if group is None:
        raise RuntimeError("the symmetry average runs with no group to average over")
    # The raw input's coverage edge is trimmed before the average, so
    # its barely normalised voxels are pooled into no orbit.
    vol = load_input(paths.input, p, progress=progress, stage="symmetry_average")
    out = symmetrize(vol, p.symmetry_average, progress=progress, group=group)
    averaged = dict(getattr(out, "_symmetry_average", {}),
                    source_file=paths.input.name, edge_trim=int(p.edge_trim))
    made_from = stage_record("symmetry_average", p, paths.input, paths)
    with whole_file(paths.symmetrized) as part:
        nebula3d.save(out, part, compression=working_compression())
        _write_symmetry_average(part, group, averaged)
        _write_stage_record(part, made_from)
    run.hand_on(out, paths.symmetrized)


def _rings_step(run: _Run) -> None:
    """Stage 1: the powder rings removed."""
    p, paths, progress = run.p, run.paths, run.progress
    src = run.source("rings")
    vol = run.load(src, "rings")
    out = remove_rings(vol, p.rings, progress=progress, sample=paths.input.name)
    finish_ring_stage(out, vol.mask, p, src, paths, progress=progress)
    run.hand_on(out, paths.ringremoved)


def _punch_step(run: _Run) -> None:
    """Stage 2: the Bragg peaks punched."""
    p, paths, progress = run.p, run.paths, run.progress
    src = run.source("punch")
    made_from = stage_record("punch", p, src, paths)
    vol = run.load(src, "punch")
    symmetry = input_symmetry(vol, p, src, fallback=paths.input,
                              progress=progress, stage="punch")
    # The sample's facts, beside the stage's settings: its symmetry
    # and its modulation (each only when there is one).
    facts: dict[str, Any] = {}
    if symmetry is not None:
        facts["symmetry"] = symmetry
    modulation = Modulation.parse(p.modulation)
    if modulation is not None:
        facts["modulation"] = modulation
    noise = RegridNoise.read(paths.input)  # a regridded dataset: its two UBs
    if noise is not None:
        facts["regrid_noise"] = noise
    out = punch_bragg_output(vol, p.punch, progress=progress, **facts)
    with whole_file(paths.braggpunched, paths.bragg_profile_json) as part:
        nebula3d.save(out.volume, part, compression=working_compression())
        _declare_symmetry(part, symmetry)
        if out.punched is not None:
            _write_punched(part, out.punched, out.round2)
        _write_stage_record(part, made_from)
        if out.profile is not None:
            write_bragg_profile_json(out.profile, part.with_name(paths.bragg_profile_json.name))
    # The backfill fills each punch hole from its own surroundings: the
    # record goes with the volume.
    run.hand_on(out.volume, paths.braggpunched, punched=out.punched)


def _backfill_step(run: _Run) -> None:
    """Stage 3: the punched voxels filled."""
    p, paths, progress = run.p, run.paths, run.progress
    src = run.source("backfill")
    made_from = stage_record("backfill", p, src, paths)
    vol, record = run.load_with_record(src, "backfill")
    # A volume reloaded from disk came without the punch record the punch
    # handed on; read it back from the punch artifact (by name: it may
    # come from another directory, see `inputs`).
    if record is None and src.name == paths.braggpunched.name:
        record = _read_punched(src)
        if record is None:
            _emit(progress, "backfill", "progress", None,
                  f"{src.name} has no punch record (written by an older "
                  f"version): holes that touch unmeasured coverage are "
                  f"filled together with it — re-run the punch to "
                  f"fill each hole from its own surroundings")
    symmetry = input_symmetry(vol, p, src, fallback=paths.input,
                              progress=progress, stage="backfill")
    out = (backfill(vol, p.backfill, progress=progress, punched=record) if symmetry is None
           else backfill(vol, p.backfill, progress=progress, punched=record,
                         symmetry=symmetry))
    del record
    with whole_file(paths.backfilled) as part:
        nebula3d.save(out, part, compression=working_compression())
        _declare_symmetry(part, symmetry)
        _write_stage_record(part, made_from)
    run.hand_on(out, paths.backfilled)


def _flatten_step(run: _Run) -> None:
    """Stage 4: the background flattened."""
    p, paths, progress = run.p, run.paths, run.progress
    src = run.source("flatten")
    made_from = stage_record("flatten", p, src, paths)
    vol = run.load(src, "flatten")
    out = flatten(vol, p.flatten, progress=progress)
    symmetry = input_symmetry(out, p, src, fallback=paths.input,
                              progress=progress, stage="flatten")
    if symmetry is not None:
        # The pedestal is a function of |Q| from the refined UB, which
        # is not exactly symmetric (|a*| and |b*| differ slightly, γ* ≠ 60°):
        # equivalent voxels lost slightly different amounts.
        n = symmetry.orbit_mean(out.data, out.mask & np.isfinite(out.data))
        _emit(progress, "flatten", "progress", None,
              f"flatten averaged over {symmetry.order} symmetry operations "
              f"({n:,} voxels)")
    with whole_file(paths.flattened) as part:
        nebula3d.save(out, part, compression=working_compression())
        _write_flatten_settings(part, p.flatten)
        _declare_symmetry(part, symmetry)
        _write_stage_record(part, made_from)
    run.hand_on(out, paths.flattened)


def write_pdf_stage(dpdf: DeltaPDF, vol: HKLVolume, p: PipelineParams, src: Path,
                    paths: PipelinePaths, *, source_record: str,
                    transform_config: str | None = None) -> None:
    """Write the ΔPDF stage's output: *dpdf*, transformed from the volume
    *vol* read from *src*, with its record of that input (*source_record*,
    :func:`_pdf_source_record`), the edge trim when *src* is the raw input,
    and the transform's stamp (*transform_config*, default the run's own).
    Shared by :func:`run_pipeline` and the browser's WebGPU path
    (``nebula3d.webbridge``)."""
    with whole_file(paths.delta_pdf) as part:
        write_delta_pdf_h5(dpdf, vol, p.delta_pdf, src.name, part,
                           transform_config=transform_config,
                           source_record=source_record,
                           edge_trim=int(p.edge_trim) if src == paths.input else None,
                           compression=working_compression())


#: The key of the check's JSON that holds the number of its calculation
#: (THY-121); it is no metric, and :func:`check_metrics` leaves it out.
CHECK_CALCULATION_KEY = "calculation"


def write_check_stage(metrics: Mapping[str, Any], paths: PipelinePaths) -> None:
    """Write the check stage's metrics (its JSON; the figure is drawn by
    :func:`pdf_consistency_check`), with the number of its calculation
    (:data:`CHECK_CALCULATION_KEY`).  Shared by :func:`run_pipeline` and the
    browser's WebGPU path."""
    paths.pdf_check_json.parent.mkdir(parents=True, exist_ok=True)
    paths.pdf_check_json.write_text(json.dumps(
        {**metrics, CHECK_CALCULATION_KEY: STAGE["pdf_check"].calculation}, indent=2))


def check_metrics(saved: Mapping[str, Any]) -> dict[str, Any]:
    """The metrics of a check's JSON as read back: without the number of its
    calculation, which is no metric."""
    return {k: v for k, v in saved.items() if k != CHECK_CALCULATION_KEY}


def check_staleness(path: Path, delta_pdf: Path | None = None) -> str | None:
    """Why the check's JSON at *path* does not hold what this version computes
    for the ΔPDF *delta_pdf* (None when it does): it cannot be read, it is
    older than the ΔPDF (written before the ΔPDF was made again), or another
    number of the check's calculation made it (none recorded: 1)."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "its file cannot be read"
    if not isinstance(saved, dict):
        return "its file cannot be read"
    if delta_pdf is not None and _older_than(path, delta_pdf):
        return f"it is older than {delta_pdf.name}"
    made = saved.get(CHECK_CALCULATION_KEY, 1)
    if not isinstance(made, int) or isinstance(made, bool):
        made = 1
    return calculation_difference("pdf_check", made, path)


def _pdf_step(run: _Run) -> None:
    """Stage 5: the 3D-ΔPDF of the cleaned volume."""
    p, paths, progress, pdf_input = run.p, run.paths, run.progress, run.pdf_input
    source_record = _pdf_source_record(pdf_input, p, paths)
    notice = _passed_through_notice(p, "pdf", pdf_input)
    if notice is not None:
        _emit(progress, "pdf", "progress", None, notice)
    run.pdf_vol = run.load(pdf_input, "pdf")
    run.dpdf = delta_pdf(run.pdf_vol, p.delta_pdf, progress=progress,
                         symmetry_ops=window_operations(p, run.pdf_vol, pdf_input, paths.input,
                                                        progress=progress))
    write_pdf_stage(run.dpdf, run.pdf_vol, p, pdf_input, paths, source_record=source_record)
    # sigma is unused by the ΔPDF and the back-FFT check that follow;
    # free it so it does not sit under the check's inverse-FFT transient.
    if current_policy().lean_memory:
        run.pdf_vol = _drop_sigma(run.pdf_vol)


def _pdf_check_step(run: _Run) -> None:
    """Stage 6: the back-FFT round-trip consistency check."""
    p, paths, progress = run.p, run.paths, run.progress
    _emit(progress, "pdf_check", "start", None,
          "back-FFT round-trip consistency check")
    if run.pdf_vol is None:
        run.pdf_vol = run.load(run.pdf_input, "pdf_check")
        if current_policy().lean_memory:
            run.pdf_vol = _drop_sigma(run.pdf_vol)
    if run.dpdf is None:
        run.dpdf = delta_pdf(
            run.pdf_vol, p.delta_pdf,
            symmetry_ops=window_operations(p, run.pdf_vol, run.pdf_input, paths.input))
    # consume_dpdf: the ΔPDF is already saved to disk (pdf stage), and
    # nothing after the check reads it — releasing its padded
    # volume during the inverse FFT lowers this stage's peak, which
    # matters in the browser's capped WASM heap.
    metrics = pdf_consistency_check(
        run.pdf_vol, run.dpdf, p.delta_pdf,
        figure_path=paths.pdf_check_png if p.pdf_check_figure else None,
        consume_dpdf=True)
    write_check_stage(metrics, paths)
    even = metrics.get("pearson_r_even")
    _emit(progress, "pdf_check", "done", 1.0,
          f"back-FFT vs data: r={metrics['pearson_r']:.5f}, "
          f"normalised RMS={metrics['normalized_rms']:.3e}"
          + (f"; vs the data's even part, which the transform keeps: r={even:.5f}"
             if even is not None else ""))


#: Each stage's step, by name (every stage of the table has one).
_STAGE_STEPS: dict[str, Callable[[_Run], None]] = {
    "symmetry_average": _symmetry_average_step,
    "rings": _rings_step,
    "punch": _punch_step,
    "backfill": _backfill_step,
    "flatten": _flatten_step,
    "pdf": _pdf_step,
    "pdf_check": _pdf_check_step,
}


def run_pipeline(
    input_path: str | Path,
    params: PipelineParams | None = None,
    *,
    proc_dir: str | Path | None = None,
    stages: Sequence[str] = STAGES,
    force: bool = False,
    force_from: str | None = None,
    progress: ProgressFn | None = None,
    carry_in: tuple[Path, HKLVolume] | None = None,
    inputs: Mapping[str, Path] | None = None,
    policy: RunPolicy | None = None,
) -> PipelinePaths:
    """Run the full pipeline, resuming from existing outputs.

    Parameters
    ----------
    input_path:
        Raw ``.nxs`` (or nebula3d ``.h5``) input volume.
    params:
        Stage parameters; defaults to the validated ``cc_on`` presets.
    proc_dir:
        Directory for the chained ``.h5`` outputs (default ``data/processed``).
    stages:
        Subset of :data:`STAGES` to run in this call (always in canonical
        order).  A cleanup stage left out is a partial re-run: the stages
        after it read its output on disk (or from *inputs*).  A stage the
        params switch off (``rings_enabled``, ``punch_enabled``,
        ``backfill_enabled``, ``flatten_enabled``) is not run even when
        listed, and passes its input through: the next stage reads what came
        before it, never an output an earlier run left; its own output file
        is neither written nor removed.
    force:
        Recompute every selected stage even if its output exists.
    force_from:
        Recompute from this stage onward (one of :data:`STAGES`).
    progress:
        Optional ``progress(stage, status, fraction, message)`` callback.
    carry_in:
        ``(artifact_path, volume)`` — a stage output that was just computed
        out-of-band (e.g. the browser's parallel ring stage) and already saved
        to ``artifact_path``.  Seeds the in-memory pass-through so the next
        stage consumes the volume directly instead of re-reading the
        compressed HDF5 (bit-identical either way; the reload is lossless).
    inputs:
        Where to read an upstream cleanup stage's output (``"rings"``,
        ``"punch"``, ``"backfill"``, ``"flatten"`` → path) when that stage is
        not run in this call, instead of from ``proc_dir``, where one the
        mapping leaves out is read.  Lets a run write its outputs to one
        directory while reading its inputs from others — a tuning trial
        writes into its own folder and never touches the processed outputs it
        builds on.
    policy:
        How the run trades memory, sampling, file size and cores
        (:class:`~nebula3d.run_policy.RunPolicy`), held for the whole run:
        every stage reads this one.  Default: the one in effect where the run
        is called (:func:`~nebula3d.run_policy.use_policy`), else the
        environment's (:meth:`~nebula3d.run_policy.RunPolicy.from_environment`),
        read once, when the run starts.

    Returns
    -------
    PipelinePaths
        The resolved artifact paths (whether freshly computed or pre-existing).
    """
    with use_policy(policy):
        p = params or PipelineParams()
        if force_from is not None and force_from not in STAGES:
            raise ValueError(f"force_from={force_from!r}; choose one of {STAGES}")
        # An input symmetrized already passes the symmetry average through.
        p, symmetry_notice = resolve_symmetry_average(p, input_path)

        selected = [s for s in STAGES if s in set(stages)]
        paths = _run_paths(input_path, p, proc_dir=proc_dir)
        paths.delta_pdf.parent.mkdir(parents=True, exist_ok=True)

        run = _Run(p, paths, selected, inputs, progress,
                   pdf_input=_stage_input("pdf", p, paths, selected, inputs))
        # What this run computes, and why (resume_plan): forced, missing, or an
        # output that no longer follows from its input and settings; the check
        # also when the ΔPDF is made again.  The rest is reused.
        plan = resume_plan(input_path, p, proc_dir=proc_dir, stages=stages,
                           force=force, force_from=force_from, inputs=inputs)
        refuse_out_of_date_inputs(plan)
        # Saved outputs the run reads that record nothing cannot be checked
        # (THY-121): read as they are, and said so.
        for blank in _out_of_date_reads(p, paths, plan, selected, inputs)[1]:
            _emit(progress, _stage_of_file(blank) or "pipeline", "progress", None,
                  f"{blank.name} records nothing, so which version made it cannot be "
                  "checked: it is read as it is")

        def stale_notice(stage: str, path: Path) -> None:
            # The log line of an output computed again because it is stale, as the
            # ΔPDF's has read since before the validation froze (docs/evals.md,
            # "The freeze"); why it is stale is on the Configure page's stage track.
            reason = plan.get(stage)
            if reason is not None and reason not in (FORCED_REASON, MISSING_REASON):
                _emit(progress, stage, "progress", None, f"{path.name} stale — recomputing")

        # In-memory pass-through between consecutive stages: each stage's output is
        # still saved to disk (same artifacts, resume behaviour unchanged), but when
        # the next stage's input is exactly the volume just computed, hand it over
        # in memory instead of re-reading the compressed HDF5.  Residency is the
        # same as the reload it replaces (one input volume alive during the stage),
        # so the browser memory gate is unaffected; the loaded copy would have been
        # bit-identical (lossless HDF5 round-trip), so results are unchanged.
        if carry_in is not None:
            run.hand_on(carry_in[1], Path(carry_in[0]))

        # A symmetry average with no Laue class to average over refuses the run
        # here, before any stage runs or is skipped.
        if "symmetry_average" in selected and p.stage_enabled("symmetry_average"):
            run.group = symmetry_average_group(p.symmetry_average)

        # The stages in the table's order: each one selected is skipped when
        # switched off, reused when its output follows, else computed.
        for stage in STAGE_TABLE:
            if stage.name not in selected:
                continue
            if not _switched_on(stage.name, p):
                # A stage off by default says nothing when it is off (the
                # symmetry average: only when the input is symmetrized already).
                notice = symmetry_notice if stage.optional else _disabled_notice(stage.name)
                if notice is not None:
                    _emit(progress, stage.name, "skip", None, notice)
                if stage.name == "symmetry_average" and symmetry_notice is not None:
                    # Averaged already: its grid's warning, from what it declares (THY-132).
                    grid = _declared_grid_warning(paths.input)
                    if grid is not None:
                        _emit(progress, stage.name, "progress", None, f"⚠ {grid}")
                continue
            if stage.name not in plan:
                _emit(progress, stage.name, "skip", None,
                      f"{getattr(paths, stage.main_file.field).name} {stage.reused}")
                if stage.name == "symmetry_average" and run.group is not None:
                    # Reused: its grid's warning, said again (THY-132).
                    grid = _reused_grid_warning(paths.symmetrized, run.group)
                    if grid is not None:
                        _emit(progress, stage.name, "progress", None, f"⚠ {grid}")
                continue
            if stage.output is not None:
                stale_notice(stage.name, getattr(paths, stage.output.field))
            _STAGE_STEPS[stage.name](run)

        return paths
