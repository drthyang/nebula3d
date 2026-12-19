# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Map a curated pipeline-run request onto the validated stage defaults.

This is the FastAPI-free home of :func:`build_params` so that both the API
router (:mod:`nebula3d.server.routers.pipeline`) and the in-browser bridge
(:mod:`nebula3d.webbridge`, under Pyodide) can share one request → ``PipelineParams``
translation.  It raises :class:`ValueError` on invalid bands; the router wraps
that into an HTTP 400.

The request object is duck-typed: it only needs a ``flatten_enabled`` attribute
and a ``params`` attribute whose fields default to ``None`` when unset (both the
Pydantic ``PipelineRunRequest`` and a plain namespace built from a JSON dict
satisfy this), so this module imports neither FastAPI nor Pydantic at runtime.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from nebula3d.analysis.footprint import RESOLUTION_RADII_Q
from nebula3d.modulation import Modulation
from nebula3d.pipeline import PipelineParams, symmetry_average_group

if TYPE_CHECKING:
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn


def _apply_modulation(p: PipelineParams, sp: StageParamsIn) -> None:
    """The sample's modulation (``modulation``), or the legacy protected H
    planes as they were read before declarations, in place on *p*.

    A request names one or the other. Without a ``modulation`` the legacy
    fields say what the search leaves alone, as before:
    ``punch_search_protect_h`` protects those H fractions in place of the
    declared default ([] protects none), and ``punch_search_protect_half_width``
    sets the half width of whichever protects (0 protects none). The default
    declares none (:func:`nebula3d.pipeline.default_modulation`), so a half
    width alone protects nothing, and a request that names neither protects
    nothing.
    """
    legacy_h, legacy_w = sp.punch_search_protect_h, sp.punch_search_protect_half_width
    if sp.modulation is not None:
        if legacy_h is not None or legacy_w is not None:
            raise ValueError("declare the modulation, or give the legacy punch_search_protect_h "
                             "and punch_search_protect_half_width, not both")
        p.modulation = Modulation.parse(sp.modulation)
        return
    if legacy_w is not None:
        if legacy_w < 0:
            raise ValueError("punch_search_protect_half_width must not be negative")
        p.punch = dataclasses.replace(p.punch, search_exclude_h_half_width=legacy_w)
        if p.modulation is not None:
            p.modulation = (None if legacy_w == 0
                            else dataclasses.replace(p.modulation, half_width=legacy_w))
    if legacy_h is not None:
        fractions = tuple(float(f) for f in legacy_h)
        if any(not 0.0 <= f < 1.0 for f in fractions):
            raise ValueError("punch_search_protect_h takes fractions in [0, 1)")
        p.punch = dataclasses.replace(p.punch, search_exclude_h_fractions=fractions or None)
        p.modulation = None  # the fractions name the protected planes in full


def build_params(req: PipelineRunRequest) -> PipelineParams:
    """Apply the curated request overrides onto the validated defaults."""
    p = PipelineParams(flatten_enabled=req.flatten_enabled)
    sp = req.params

    # The stages' switches: a stage switched off passes its input through.
    if sp.symmetry_average_enabled is not None:
        p.symmetry_average_enabled = bool(sp.symmetry_average_enabled)
    if sp.symmetry_average_laue is not None:
        laue = str(sp.symmetry_average_laue).strip()
        p.symmetry_average = dataclasses.replace(p.symmetry_average, laue=laue or None)
    if sp.symmetry_average_reaverage is not None:
        p.symmetry_average = dataclasses.replace(
            p.symmetry_average, reaverage=bool(sp.symmetry_average_reaverage))
    if sp.symmetry_average_allow_metric_change is not None:
        p.symmetry_average = dataclasses.replace(
            p.symmetry_average,
            allow_metric_change=bool(sp.symmetry_average_allow_metric_change))
    if p.symmetry_average_enabled and p.symmetry_average.laue:
        # A Laue class the viewer would not read fails now, before any work
        # (one left blank may still be right: an input symmetrized already).
        symmetry_average_group(p.symmetry_average)
    if sp.rings_enabled is not None:
        p.rings_enabled = bool(sp.rings_enabled)
    if sp.punch_enabled is not None:
        p.punch_enabled = bool(sp.punch_enabled)
    if sp.backfill_enabled is not None:
        p.backfill_enabled = bool(sp.backfill_enabled)
    if sp.edge_trim is not None:
        # Voxel layers off the raw coverage edge: the NeXus Viewer's "Edge
        # erosion r", whose field takes 0 to 10 (the page offers 0 to 3).
        trim = float(sp.edge_trim)
        if trim != int(trim) or not 0 <= trim <= 10:
            raise ValueError(f"edge_trim takes 0 to 10 voxel layers, not {sp.edge_trim!r}")
        p.edge_trim = int(trim)
    if sp.rings_n_patches is not None:
        p.rings = dataclasses.replace(p.rings, n_patches=sp.rings_n_patches)
    if sp.rings_n_fourier is not None:
        p.rings = dataclasses.replace(p.rings, n_fourier=sp.rings_n_fourier)
    if sp.rings_slice_axis is not None:
        p.rings = dataclasses.replace(p.rings, slice_axis=sp.rings_slice_axis)
    if sp.rings_model is not None:
        p.rings = dataclasses.replace(p.rings, ring_model=sp.rings_model)
    if sp.rings_ring_width is not None:
        p.rings = dataclasses.replace(p.rings, ring_width=sp.rings_ring_width)
    if sp.rings_radial_mode is not None:
        p.rings = dataclasses.replace(p.rings, ring_radial_mode=sp.rings_radial_mode)
    if sp.rings_global_material is not None:
        p.rings = dataclasses.replace(
            p.rings, global_material=sp.rings_global_material)
    if sp.rings_global_subtraction is not None:
        p.rings = dataclasses.replace(
            p.rings, global_subtraction=sp.rings_global_subtraction)
    if sp.rings_global_confidence_z is not None:
        p.rings = dataclasses.replace(
            p.rings, global_confidence_z=sp.rings_global_confidence_z)
    if sp.rings_global_angular_lmax is not None:
        p.rings = dataclasses.replace(
            p.rings, global_angular_lmax=sp.rings_global_angular_lmax)
    if sp.rings_global_min_snr is not None:
        p.rings = dataclasses.replace(
            p.rings, global_min_snr=sp.rings_global_min_snr)
    if sp.rings_pooled_sectors is not None:
        p.rings = dataclasses.replace(p.rings, pooled_sectors=sp.rings_pooled_sectors)
    if sp.rings_pooled_window_deg is not None:
        p.rings = dataclasses.replace(
            p.rings, pooled_window_deg=sp.rings_pooled_window_deg)
    if sp.punch_min_intensity is not None:
        p.punch = dataclasses.replace(p.punch, min_intensity=sp.punch_min_intensity)
    if sp.punch_min_significance is not None:
        if sp.punch_min_significance > 0:
            p.punch = dataclasses.replace(
                p.punch, min_significance=sp.punch_min_significance)
        else:
            # Gate off: integer nodes need another test, the intensity floors.
            p.punch = dataclasses.replace(
                p.punch, min_significance=None, integer_detect="floors")
    if sp.punch_footprint is not None:
        p.punch = dataclasses.replace(p.punch, punch_footprint=sp.punch_footprint)
    if sp.punch_profile_n_sigma is not None:
        p.punch = dataclasses.replace(p.punch, profile_n_sigma=sp.punch_profile_n_sigma)
    if sp.punch_search_n_mad is not None:
        p.punch = dataclasses.replace(p.punch, search_n_mad=sp.punch_search_n_mad)
    if sp.punch_search_floor is not None:
        if sp.punch_search_floor <= 0:
            raise ValueError("punch_search_floor must be positive")
        p.punch = dataclasses.replace(
            p.punch, search_min_intensity=sp.punch_search_floor,
            search_min_prominence=sp.punch_search_floor)
    _apply_modulation(p, sp)
    if sp.punch_search_max_width_ratio is not None:
        # 0 switches the width test off; a ratio below 1 would leave even
        # Bragg-sharp candidates.
        ratio = sp.punch_search_max_width_ratio
        if ratio != 0 and ratio < 1:
            raise ValueError("punch_search_max_width_ratio must be 0 (off) or at least 1")
        p.punch = dataclasses.replace(p.punch, search_max_width_ratio=ratio or None)
    if sp.punch_rotation_aware is not None:
        p.punch = dataclasses.replace(p.punch, rotation_aware=bool(sp.punch_rotation_aware))
    if sp.punch_tail_sweep is not None:
        from nebula3d.analysis.tail_sweep import SETTINGS as TAIL_SWEEP

        if sp.punch_tail_sweep not in TAIL_SWEEP:
            raise ValueError(f"punch_tail_sweep must be one of {', '.join(TAIL_SWEEP)}")
        p.punch = dataclasses.replace(p.punch, tail_sweep=sp.punch_tail_sweep)
    if sp.punch_mode is not None:
        p.punch = dataclasses.replace(p.punch, mode=sp.punch_mode)
    if any(v is not None for v in
           (sp.punch_supercell_h, sp.punch_supercell_k, sp.punch_supercell_l)):
        cell = p.punch.supercell
        p.punch = dataclasses.replace(p.punch, supercell=(
            sp.punch_supercell_h if sp.punch_supercell_h is not None else cell[0],
            sp.punch_supercell_k if sp.punch_supercell_k is not None else cell[1],
            sp.punch_supercell_l if sp.punch_supercell_l is not None else cell[2],
        ))
    if sp.punch_h_guard is not None:
        p.punch = dataclasses.replace(
            p.punch, integer_h_guard_hkl=(sp.punch_h_guard
                                          if sp.punch_h_guard > 0 else None))
    if sp.punch_margin is not None:
        p.punch = dataclasses.replace(p.punch, margin=sp.punch_margin)
    if sp.punch_phi_tail_hkl is not None:
        p.punch = dataclasses.replace(p.punch, phi_tail_hkl=sp.punch_phi_tail_hkl)
    if sp.punch_frame is not None:
        p.punch = dataclasses.replace(p.punch, punch_frame=sp.punch_frame)
    if sp.punch_q_radius is not None:
        p.punch = dataclasses.replace(p.punch, punch_q_radius=sp.punch_q_radius)
    if any(v is not None for v in
           (sp.punch_q_radius_a, sp.punch_q_radius_b, sp.punch_q_radius_c)):
        cur = p.punch.punch_q_radii or (0.1, 0.1, 0.1)
        p.punch = dataclasses.replace(p.punch, punch_q_radii=(
            sp.punch_q_radius_a if sp.punch_q_radius_a is not None else cur[0],
            sp.punch_q_radius_b if sp.punch_q_radius_b is not None else cur[1],
            sp.punch_q_radius_c if sp.punch_q_radius_c is not None else cur[2],
        ))
    if any(v is not None for v in
           (sp.punch_spherical_radius_rho, sp.punch_spherical_radius_theta,
            sp.punch_spherical_radius_phi)):
        cur = p.punch.punch_spherical_radii or RESOLUTION_RADII_Q
        p.punch = dataclasses.replace(p.punch, punch_spherical_radii=(
            sp.punch_spherical_radius_rho
            if sp.punch_spherical_radius_rho is not None else cur[0],
            sp.punch_spherical_radius_theta
            if sp.punch_spherical_radius_theta is not None else cur[1],
            sp.punch_spherical_radius_phi
            if sp.punch_spherical_radius_phi is not None else cur[2],
        ))
    if any(v is not None for v in
           (sp.incident_beam_q_radius_a, sp.incident_beam_q_radius_b,
            sp.incident_beam_q_radius_c)):
        cur = p.punch.incident_beam_q_radii or (0.16, 0.30, 0.25)
        p.punch = dataclasses.replace(p.punch, incident_beam_q_radii=(
            sp.incident_beam_q_radius_a
            if sp.incident_beam_q_radius_a is not None else cur[0],
            sp.incident_beam_q_radius_b
            if sp.incident_beam_q_radius_b is not None else cur[1],
            sp.incident_beam_q_radius_c
            if sp.incident_beam_q_radius_c is not None else cur[2],
        ))
    if sp.incident_beam_q_margin is not None:
        p.punch = dataclasses.replace(
            p.punch, incident_beam_q_margin=sp.incident_beam_q_margin)
    if any(v is not None for v in
           (sp.incident_beam_radius_h, sp.incident_beam_radius_k,
            sp.incident_beam_radius_l)):
        cur = p.punch.incident_beam_ellipsoid_radii_hkl or p.punch.incident_beam_radii
        p.punch = dataclasses.replace(p.punch, incident_beam_ellipsoid_radii_hkl=(
            sp.incident_beam_radius_h if sp.incident_beam_radius_h is not None else cur[0],
            sp.incident_beam_radius_k if sp.incident_beam_radius_k is not None else cur[1],
            sp.incident_beam_radius_l if sp.incident_beam_radius_l is not None else cur[2],
        ))
    if sp.incident_beam_margin is not None:
        p.punch = dataclasses.replace(p.punch, incident_beam_margin=sp.incident_beam_margin)
    if sp.punch_fit_unconstrained is not None:
        p.punch = dataclasses.replace(
            p.punch, integer_fit_unconstrained=sp.punch_fit_unconstrained)
    if sp.incident_beam_fit_covariance is not None:
        p.punch = dataclasses.replace(
            p.punch, incident_beam_fit_covariance=sp.incident_beam_fit_covariance)
    if sp.backfill_method is not None:
        p.backfill = dataclasses.replace(p.backfill, method=sp.backfill_method)
    if sp.flatten_estimator is not None:
        p.flatten = dataclasses.replace(p.flatten, estimator=sp.flatten_estimator)
    if sp.flatten_floor_percentile is not None:
        p.flatten = dataclasses.replace(
            p.flatten, floor_percentile=sp.flatten_floor_percentile)
    if sp.flatten_q2 is not None:
        p.flatten = dataclasses.replace(p.flatten, q2_term=bool(sp.flatten_q2))
    if sp.flatten_fit_q_max is not None:
        lo = p.flatten.fit_q_range[0] if p.flatten.fit_q_range else 0.0
        if not sp.flatten_fit_q_max > lo:
            raise ValueError(f"flatten_fit_q_max must exceed the fit range's start ({lo:g} Å⁻¹)")
        p.flatten = dataclasses.replace(p.flatten, fit_q_range=(lo, sp.flatten_fit_q_max))
    if sp.flatten_ion is not None:
        p.flatten = dataclasses.replace(
            p.flatten, ion=None if sp.flatten_ion.strip().lower() in ("", "none")
            else sp.flatten_ion)

    dp_kw: dict = {}
    if sp.pdf_apodization is not None:
        dp_kw["apodization"] = sp.pdf_apodization
    if sp.pdf_window_shape is not None:
        if sp.pdf_window_shape not in ("auto", "separable", "ellipsoid"):
            raise ValueError("pdf_window_shape must be auto, separable or ellipsoid")
        dp_kw["window_shape"] = sp.pdf_window_shape
    if sp.pdf_window_support is not None:
        dp_kw["window_support"] = sp.pdf_window_support
    if sp.pdf_gaussian_sigma is not None:
        dp_kw["gaussian_sigma"] = sp.pdf_gaussian_sigma
    if any(v is not None for v in (sp.pdf_crop_h, sp.pdf_crop_k, sp.pdf_crop_l)):
        cur = p.delta_pdf.crop_hkl or (4.0, 8.0, 15.0)
        dp_kw["crop_hkl"] = (
            sp.pdf_crop_h if sp.pdf_crop_h is not None else cur[0],
            sp.pdf_crop_k if sp.pdf_crop_k is not None else cur[1],
            sp.pdf_crop_l if sp.pdf_crop_l is not None else cur[2],
        )
    if sp.pdf_q_min is not None or sp.pdf_q_max is not None:
        qmin = sp.pdf_q_min if sp.pdf_q_min is not None else 0.0
        if sp.pdf_q_max is None:
            raise ValueError("pdf_q_max is required when setting a |Q| band")
        if sp.pdf_q_max <= qmin:
            raise ValueError("pdf_q_max must be greater than pdf_q_min")
        dp_kw["q_band"] = (qmin, sp.pdf_q_max)
    if dp_kw:
        p.delta_pdf = dataclasses.replace(p.delta_pdf, **dp_kw)
    return p
