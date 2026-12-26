# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Real-space 3D-ΔPDF metadata and orthoslice endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from nebula3d.io.delta_pdf_file import DeltaPdfUnitsError
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import StageStatus, resolve_volume, symmetry_declared_by
from nebula3d.server.deltapdf import (
    DPDF_PLANES,
    dpdf_correlation_lengths,
    dpdf_features,
    dpdf_meta,
    dpdf_pair_signal_envelope,
    dpdf_pair_signal_etag,
    dpdf_slice_envelope,
)
from nebula3d.server.deps import etag_matches, get_config
from nebula3d.server.schemas import (
    CorrelationLengthsIn,
    CorrelationLengthsOut,
    DeltaPdfMetaOut,
    DpdfFeaturesOut,
    LatticeOut,
    PairSignalIn,
)

router = APIRouter(prefix="/api/deltapdf", tags=["deltapdf"])


def _resolve_dpdf(cfg: ServerConfig, volume_id: str) -> StageStatus:
    stage = resolve_volume(cfg, volume_id)
    if stage is None:
        raise HTTPException(404, f"unknown volume id {volume_id!r}")
    if not stage.path.exists():
        raise HTTPException(404, f"ΔPDF not found for {volume_id!r}")
    if stage.kind != "delta_pdf":
        raise HTTPException(400, f"{volume_id!r} is not a ΔPDF volume")
    return stage


@router.get("/{volume_id}/meta", response_model=DeltaPdfMetaOut)
def meta(volume_id: str, cfg: ServerConfig = Depends(get_config)) -> DeltaPdfMetaOut:
    stage = _resolve_dpdf(cfg, volume_id)
    m = dpdf_meta(stage.path)
    return DeltaPdfMetaOut(
        id=volume_id, shape=m["shape"], x_range=m["x_range"], y_range=m["y_range"],
        z_range=m["z_range"], lattice=LatticeOut(**m["lattice"]),
        length_unit=m["length_unit"], q_max=m["q_max"], planes=m["planes"],
        window_shape=m["window_shape"], window_scale=m["window_scale"],
        window_open_weight=m["window_open_weight"],
    )


@router.get("/{volume_id}/slice")
def slice_(
    volume_id: str,
    plane: str = Query("yz"),
    value: float = Query(0.0),
    cfg: ServerConfig = Depends(get_config),
) -> Response:
    stage = _resolve_dpdf(cfg, volume_id)
    if plane not in DPDF_PLANES:
        raise HTTPException(400, f"unknown plane {plane!r}; choose one of {DPDF_PLANES}")
    body = dpdf_slice_envelope(stage.path, plane=plane, value=value)
    return Response(content=body, media_type="application/octet-stream")


@router.get("/{volume_id}/features", response_model=DpdfFeaturesOut)
def features(
    volume_id: str,
    min_sigma: float = Query(5.0, gt=0, le=1e6),
    limit: int = Query(12, ge=1, le=60),
    cfg: ServerConfig = Depends(get_config),
) -> DpdfFeaturesOut:
    """The ΔPDF's strongest extrema outside the origin's disk, grouped by the
    point group its data were symmetrised with (declared by the volume it was
    made from, or the dataset's raw file), else by sign, length and size (see
    analysis.dpdf_features)."""
    stage = _resolve_dpdf(cfg, volume_id)
    return DpdfFeaturesOut(id=volume_id, **dpdf_features(
        stage.path, min_sigma, limit, declared_by=symmetry_declared_by(cfg, volume_id)))


@router.post("/{volume_id}/pair-signal")
def pair_signal(
    volume_id: str,
    body: PairSignalIn,
    request: Request,
    cfg: ServerConfig = Depends(get_config),
) -> Response:
    """The ΔPDF at each of a structure's pair vectors, in robust σ, for the
    page's structure overlay (the binary answer is described at
    :func:`~nebula3d.server.deltapdf.dpdf_pair_signal_envelope`).

    One request covers a structure in a volume: every vector inside it, so
    the page asks once and moves its cuts without asking again. It carries an
    ETag for the request and the file: asked again with it in If-None-Match,
    it answers 304 without reading the volume."""
    stage = _resolve_dpdf(cfg, volume_id)
    try:
        tag = dpdf_pair_signal_etag(stage.path, body.diffs, body.lat)
        headers = {"ETag": tag, "Cache-Control": "no-cache"}
        if etag_matches(request, tag):
            return Response(status_code=304, headers=headers)
        out = dpdf_pair_signal_envelope(stage.path, body.diffs, body.lat)
    except DeltaPdfUnitsError:
        raise  # the file's fault, not the request's: app.py answers 422
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(content=out, media_type="application/octet-stream", headers=headers)


@router.post("/{volume_id}/correlation-lengths", response_model=CorrelationLengthsOut)
def correlation_lengths(
    volume_id: str,
    body: CorrelationLengthsIn,
    cfg: ServerConfig = Depends(get_config),
) -> CorrelationLengthsOut:
    """How far the ΔPDF's correlations reach: the decay of its features at
    lattice translations, fitted (analysis.correlation_length;
    :func:`~nebula3d.server.deltapdf.dpdf_correlation_lengths` describes the
    answer). The vectors are grouped by the point group the data were
    symmetrised with, as the feature list's are. Too few features to fit is an
    answer (``refused``), not an error."""
    stage = _resolve_dpdf(cfg, volume_id)
    try:
        out = dpdf_correlation_lengths(stage.path, body.model_dump(exclude_none=True),
                                       declared_by=symmetry_declared_by(cfg, volume_id))
    except DeltaPdfUnitsError:
        raise  # the file's fault, not the request's: app.py answers 422
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return CorrelationLengthsOut(id=volume_id, **out)
