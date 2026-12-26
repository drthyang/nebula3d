# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Back-FFT consistency endpoints: |Q|-band-limited ΔPDF round trip + slices."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from nebula3d.server.config import ServerConfig
from nebula3d.server.consistency import (
    PANELS,
    consistency_meta,
    consistency_slice_envelope,
    save_reconstruction,
    saved_check,
    view_input,
    view_settings,
)
from nebula3d.server.deps import get_config
from nebula3d.server.volumes import PLANES

router = APIRouter(prefix="/api/consistency", tags=["consistency"])


def _band(val_min: float | None, val_max: float | None) -> tuple[float, float] | None:
    """Assemble the band limits; None when neither bound is set (full data)."""
    if val_min is None and val_max is None:
        return None
    lo = 0.0 if val_min is None else float(val_min)
    hi = float("inf") if val_max is None else float(val_max)
    if hi <= lo:
        raise HTTPException(400, f"max limit ({hi}) must exceed min limit ({lo})")
    return (lo, hi)


@router.get("/{dataset_id}/meta")
def meta(
    dataset_id: str,
    q_min: float | None = Query(None),
    q_max: float | None = Query(None),
    r_min: float | None = Query(None),
    r_max: float | None = Query(None),
    cfg: ServerConfig = Depends(get_config),
) -> dict:
    view = view_input(cfg, dataset_id)
    if view is None:
        raise HTTPException(
            404, f"no flattened/backfilled volume for {dataset_id!r}; "
                 "run the pipeline first")
    return consistency_meta(view, _band(q_min, q_max), _band(r_min, r_max))


@router.get("/{dataset_id}/settings")
def settings(dataset_id: str, cfg: ServerConfig = Depends(get_config)) -> dict:
    """What the round trip would transform and how, with the run's own crop
    and |Q| band: no volume read and no FFT, so a doubt about a raw input's
    trim is in ``meta``'s settings only
    (:func:`nebula3d.server.consistency.view_settings`)."""
    out = view_settings(cfg, dataset_id)
    if out is None:
        raise HTTPException(
            404, f"no flattened/backfilled volume for {dataset_id!r}; "
                 "run the pipeline first")
    return out


@router.get("/{dataset_id}/check")
def check(dataset_id: str, cfg: ServerConfig = Depends(get_config)) -> dict:
    """The pipeline's saved back-FFT check metrics (a file read, no FFT)."""
    out = saved_check(cfg, dataset_id)
    if out is None:
        raise HTTPException(404, f"unknown dataset id {dataset_id!r}")
    return out


@router.get("/{dataset_id}/slice")
def slice_(
    dataset_id: str,
    panel: str = Query("data"),
    plane: str = Query("kl"),
    value: float = Query(0.0),
    q_min: float | None = Query(None),
    q_max: float | None = Query(None),
    r_min: float | None = Query(None),
    r_max: float | None = Query(None),
    cfg: ServerConfig = Depends(get_config),
) -> Response:
    if panel not in PANELS:
        raise HTTPException(400, f"unknown panel {panel!r}; choose one of {PANELS}")
    # Note: PLANES are reciprocal, but if panel is dpdf, plane will be real-space (xy, yz, zx)
    # We bypass the PLANES check for dpdf.
    if panel != "dpdf" and plane not in PLANES:
        raise HTTPException(400, f"unknown plane {plane!r}; choose one of {PLANES}")
    view = view_input(cfg, dataset_id)
    if view is None:
        raise HTTPException(404, f"no flattened/backfilled volume for {dataset_id!r}")
    body = consistency_slice_envelope(
        view, _band(q_min, q_max), _band(r_min, r_max), panel, plane, value)
    return Response(content=body, media_type="application/octet-stream")


@router.post("/{dataset_id}/save")
def save(
    dataset_id: str,
    q_min: float | None = Query(None),
    q_max: float | None = Query(None),
    r_min: float | None = Query(None),
    r_max: float | None = Query(None),
    cfg: ServerConfig = Depends(get_config),
) -> dict:
    """Save the current band-limited 3D-ΔPDF (final processed file) to disk."""
    view = view_input(cfg, dataset_id)
    if view is None:
        raise HTTPException(
            404, f"no flattened/backfilled volume for {dataset_id!r}; "
                 "run the pipeline first")
    out = save_reconstruction(
        view, _band(q_min, q_max), _band(r_min, r_max), cfg.processed_dir)
    return {"saved": True, "path": str(out), "filename": out.name}
