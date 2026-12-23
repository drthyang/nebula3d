# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Pipeline execution endpoints: run, stream progress (SSE), cancel."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from nebula3d.pipeline import STAGES
from nebula3d.server import setaside, tuning
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import Dataset, find_dataset, stale_outputs
from nebula3d.server.deps import get_config
from nebula3d.server.jobs import JobManager
from nebula3d.server.loaded import link_target
from nebula3d.server.params import build_params
from nebula3d.server.schemas import (
    JobOut,
    PipelineRunRequest,
    SetAsideDiscardIn,
    SetAsideDiscardOut,
    SetAsideIn,
    SetAsideOut,
    SetAsideRestoreOut,
    StaleOutputsIn,
    StaleOutputsOut,
)

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])

# build_params is re-exported (kept importable from this router for back-compat);
# it lives in nebula3d.server.params so the FastAPI-free in-browser bridge can reuse
# it.  Invalid-band errors surface as ValueError there and become HTTP 400 here.
__all__ = ["router", "build_params"]


def _jobs(request: Request) -> JobManager:
    return request.app.state.jobs  # type: ignore[no-any-return]


@router.post("/run", response_model=JobOut)
def run(req: PipelineRunRequest, request: Request,
        cfg: ServerConfig = Depends(get_config)) -> JobOut:
    ds = find_dataset(cfg, req.dataset_id)
    if ds is None:
        raise HTTPException(404, f"unknown dataset {req.dataset_id!r}")
    if not ds.raw_path.exists():
        moved = link_target(ds.raw_path)
        why = f" ({moved} is not there any more)" if moved else ""
        raise HTTPException(400, f"raw input not found for {req.dataset_id!r}{why}; "
                                 "cannot run the pipeline")
    if req.force_from is not None and req.force_from not in STAGES:
        raise HTTPException(400, f"force_from must be one of {STAGES}")
    if req.stages is not None:
        bad = [s for s in req.stages if s not in STAGES]
        if bad:
            raise HTTPException(400, f"unknown stages {bad}; choose from {STAGES}")
    try:
        params = build_params(req)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    stages = tuple(req.stages) if req.stages is not None else STAGES
    proc_dir, inputs, force = cfg.processed_dir, None, req.force
    if req.tuning is not None:
        # A trial computes its own stage only, into its own folder; trial 1
        # is taken from the stage's existing output when that is what it
        # would compute (tuning.reuse_existing_output), and the run then
        # finds it there.
        try:
            stage, _ = tuning.parse_trial(req.tuning.trial)
            if set(stages) - set(tuning.TRIAL_PIPELINE_STAGES[stage]):
                raise ValueError(f"a {stage} trial runs only "
                                 f"{tuning.TRIAL_PIPELINE_STAGES[stage]}")
            trial_run = tuning.load_run(cfg, req.tuning.run_id)
            if trial_run is not None and trial_run.dataset_id != ds.id.split(tuning.VIEW_SEP)[0]:
                raise ValueError(f"run {trial_run.id} belongs to {trial_run.dataset_id!r}")
            target_run, proc_dir, inputs = tuning.trial_target(
                cfg, req.tuning.run_id, req.tuning.trial)
            force = not tuning.reuse_existing_output(
                cfg, target_run, req.tuning.trial, params, inputs)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    job = _jobs(request).start(
        ds.raw_path, params, proc_dir=proc_dir, stages=stages,
        force=force, force_from=req.force_from, inputs=inputs)
    return JobOut(**job.snapshot())


@router.post("/stale", response_model=StaleOutputsOut)
def stale(req: StaleOutputsIn, cfg: ServerConfig = Depends(get_config)) -> StaleOutputsOut:
    """The outputs a run with the Configure page's settings would make again,
    and why: those whose record no longer matches (another input, edge trim,
    symmetry or settings), and those after them."""
    ds = find_dataset(cfg, req.dataset_id)
    if ds is None:
        raise HTTPException(404, f"unknown dataset {req.dataset_id!r}")
    try:
        params = build_params(req)  # type: ignore[arg-type]  # duck-typed: no force/stages
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return StaleOutputsOut(stale=stale_outputs(cfg, ds, params))


def _own_dataset(cfg: ServerConfig, dataset_id: str) -> Dataset:
    """The dataset *dataset_id*, its own ``processed/`` outputs (no tuning view)."""
    ds = find_dataset(cfg, dataset_id)
    if ds is None or ds.artifacts is not None:
        raise HTTPException(404, f"unknown dataset {dataset_id!r}")
    return ds


@router.post("/set-aside", response_model=SetAsideOut)
def set_aside(req: SetAsideIn, request: Request,
              cfg: ServerConfig = Depends(get_config)) -> SetAsideOut:
    """Set aside the dataset's outputs from a stage on, before a run that may
    be put back (auto mode's fix; :mod:`nebula3d.server.setaside`).  Nothing
    is set aside while a run is writing them, or when the disk is short."""
    ds = _own_dataset(cfg, req.dataset_id)
    if _jobs(request).running():
        setaside.discard(cfg, ds.id)
        return SetAsideOut(set_aside=False, reason="a pipeline run is in progress")
    try:
        out = setaside.set_aside(cfg, ds.id, ds.raw_path, req.from_stage)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return SetAsideOut(**out.as_dict())  # type: ignore[arg-type]


@router.post("/set-aside/restore", response_model=SetAsideRestoreOut)
def set_aside_restore(req: StaleOutputsIn, request: Request,
                      cfg: ServerConfig = Depends(get_config)) -> SetAsideRestoreOut:
    """Put back what was set aside, for the settings given: restored only
    when a run with them would then compute nothing.  What was set aside is
    gone afterwards, whatever the answer."""
    ds = _own_dataset(cfg, req.dataset_id)
    if _jobs(request).running():
        setaside.discard(cfg, ds.id)
        return SetAsideRestoreOut(restored=False, reason="a pipeline run is in progress")
    try:
        params = build_params(req)  # type: ignore[arg-type]  # duck-typed: no force/stages
    except ValueError as exc:
        setaside.discard(cfg, ds.id)
        raise HTTPException(400, str(exc)) from exc
    out = setaside.restore(cfg, ds.id, ds.raw_path, params)
    return SetAsideRestoreOut(**out.as_dict())  # type: ignore[arg-type]


@router.post("/set-aside/discard", response_model=SetAsideDiscardOut)
def set_aside_discard(req: SetAsideDiscardIn,
                      cfg: ServerConfig = Depends(get_config)) -> SetAsideDiscardOut:
    """Delete what was set aside for the dataset (the fix was kept, or the
    run ended)."""
    ds = _own_dataset(cfg, req.dataset_id)
    return SetAsideDiscardOut(discarded=setaside.discard(cfg, ds.id))


@router.get("/jobs/{jid}", response_model=JobOut)
def job_status(jid: str, request: Request) -> JobOut:
    job = _jobs(request).get(jid)
    if job is None:
        raise HTTPException(404, f"unknown job {jid!r}")
    return JobOut(**job.snapshot())


@router.get("/jobs/{jid}/events")
async def job_events(jid: str, request: Request) -> StreamingResponse:
    job = _jobs(request).get(jid)
    if job is None:
        raise HTTPException(404, f"unknown job {jid!r}")

    async def stream() -> AsyncIterator[str]:
        idx = 0
        while True:
            events, status = job.events_since(idx)
            for ev in events:
                yield f"data: {json.dumps(ev)}\n\n"
            idx += len(events)
            if status != "running":
                end: dict = {"type": status}
                error = job.snapshot()["error"]
                if error:
                    end["message"] = error  # why it failed, for the page's log
                yield f"data: {json.dumps(end)}\n\n"
                break
            if await request.is_disconnected():
                break
            await asyncio.sleep(0.3)

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.post("/jobs/{jid}/cancel", response_model=JobOut)
def job_cancel(jid: str, request: Request) -> JobOut:
    jobs = _jobs(request)
    job = jobs.get(jid)
    if job is None:
        raise HTTPException(404, f"unknown job {jid!r}")
    jobs.cancel(jid)
    return JobOut(**job.snapshot())
