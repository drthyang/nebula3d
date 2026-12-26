# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Dataset listing endpoints, and regridding a dataset into a new one."""

from __future__ import annotations

import gc
import ipaddress
import math
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from nebula3d.server import consistency as consistency_mod
from nebula3d.server import datasets as ds_mod
from nebula3d.server import deltapdf as dpdf_mod
from nebula3d.server import laue as laue_mod
from nebula3d.server import loaded as loaded_mod
from nebula3d.server import picker
from nebula3d.server import regrid as regrid_mod
from nebula3d.server import setaside as setaside_mod
from nebula3d.server import volumes as vol_mod
from nebula3d.server.config import ServerConfig
from nebula3d.server.deps import get_config
from nebula3d.server.schemas import (
    DataRootIn,
    DataRootOut,
    DatasetOut,
    LoadedOut,
    RawFileOut,
    RegridIn,
    RegridOut,
    StageStatusOut,
)

router = APIRouter(prefix="/api", tags=["datasets"])


def _data_root_out(cfg: ServerConfig) -> DataRootOut:
    return DataRootOut(
        data_root=str(cfg.data_root),
        raw_exists=cfg.raw_dir.is_dir(),
        processed_exists=cfg.processed_dir.is_dir(),
        # The folder's own datasets: a tuning run's view of one is no dataset of its own.
        n_datasets=sum(1 for d in ds_mod.discover_datasets(cfg) if d.artifacts is None),
        processed_dir=str(cfg.processed_dir),
        loose_volumes=loaded_mod.loose_volumes(cfg),
    )


def _switch_data_root(root: Path, request: Request) -> DataRootOut:
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"Folder does not exist: {root}")

    # Outputs set aside under the folder left (server.setaside) go with it.
    setaside_mod.sweep(request.app.state.config)
    cfg = ServerConfig(data_root=root)
    request.app.state.config = cfg
    _release_caches()
    return _data_root_out(cfg)


def _release_caches() -> None:
    """Let go of every volume and result kept in memory for the views."""
    vol_mod.release()
    dpdf_mod.clear_cache()
    consistency_mod.clear_cache()
    laue_mod.clear_cache()
    gc.collect()  # the arrays go back to the OS now, not at the next collection


def _choose_directory(initial: Path) -> Path | None:
    """Ask the server's desktop session for a folder path."""
    try:
        return picker.choose_directory(initial, "Choose nebula3d data folder")
    except picker.NoWindow as exc:
        raise HTTPException(501, f"No folder window can open here: {exc}. "
                                 "Paste the folder's full path instead.") from exc


def _choose_volume(initial: Path) -> Path | None:
    """Ask the server's desktop session for a volume file."""
    kinds = ", ".join(loaded_mod.SUFFIXES)
    try:
        return picker.choose_file(initial, f"Choose a volume ({kinds})", loaded_mod.SUFFIXES)
    except picker.NoWindow as exc:
        raise _no_file_window(str(exc)) from exc


def _no_file_window(why: str) -> HTTPException:
    return HTTPException(501, f"No file window can open here: {why}. Put the volume in the "
                              "raw/ folder of a data folder, and enter that folder below.")


def _same_computer(request: Request) -> bool:
    """Whether the page asking is open on the computer the server runs on."""
    if request.client is None:  # a local socket
        return True
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _require_page(request: Request) -> None:
    """Only the console's own page sends this header.  A page of another site
    that calls the server by its address cannot add it without the server's
    leave (CORS), which only pages served from the development server's port
    have.  It does not stop one that reaches the server under a name
    of its own (DNS rebinding): the Host header is not checked."""
    if request.headers.get("x-nebula3d-local") != "1":
        raise HTTPException(status_code=403, detail="Missing local request header")


@router.post("/release")
def release_caches() -> dict:
    """The console closed its volume: the server keeps none of it in memory.
    Nothing on disk changes; the next view loads what it needs again."""
    _release_caches()
    return {"released": True}


@router.get("/data-root", response_model=DataRootOut)
def get_data_root(cfg: ServerConfig = Depends(get_config)) -> DataRootOut:
    """Return the active data root scanned by the web server."""
    return _data_root_out(cfg)


@router.put("/data-root", response_model=DataRootOut)
def set_data_root(req: DataRootIn, request: Request) -> DataRootOut:
    """Switch the active data root for this running server process."""
    return _switch_data_root(Path(req.data_root), request)


@router.post("/data-root/browse", response_model=DataRootOut)
def browse_data_root(
    request: Request,
    cfg: ServerConfig = Depends(get_config),
) -> DataRootOut:
    """Open a trusted local folder picker and switch to the selected root."""
    _require_page(request)
    selected = _choose_directory(cfg.data_root)
    if selected is None:
        raise HTTPException(status_code=409, detail="Folder selection canceled")
    return _switch_data_root(selected, request)


def _loaded_out(cfg: ServerConfig, got: loaded_mod.Loaded) -> LoadedOut:
    return LoadedOut(dataset_id=got.dataset_id, raw_name=got.raw_path.name,
                     loaded_from=loaded_mod.link_target(got.raw_path),
                     processed_dir=str(cfg.processed_dir),
                     renamed_because=got.renamed_because)


@router.post("/load/browse", response_model=LoadedOut)
def browse_volume(request: Request) -> LoadedOut:
    """Load volume…: open a file window on this computer and make the volume
    picked there a dataset of the data folder, by a link in raw/ (see
    server.loaded).  The path comes from that window, never from the request.
    No dataset in the answer when the user cancels; 501, saying why, where no
    window can open."""
    _require_page(request)
    if not _same_computer(request):
        raise _no_file_window("it would open on the computer that runs the server, "
                              "not on this one")
    state = request.app.state
    selected = _choose_volume(getattr(state, "volume_folder", state.config.data_root))
    if selected is None:
        return LoadedOut()
    state.volume_folder = selected.parent  # where the next window opens
    cfg = state.config  # as it is now: the window can stay open for long
    try:
        return _loaded_out(cfg, loaded_mod.load_volume(cfg, selected))
    except loaded_mod.LoadRefused as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/load/demo", response_model=LoadedOut)
def load_demo(request: Request, cfg: ServerConfig = Depends(get_config)) -> LoadedOut:
    """Use demo: the synthetic volume as a dataset of the data folder, written
    to its raw/ the first time.  Only for a page open on the computer that
    runs the server: it writes about 45 MB there."""
    _require_page(request)
    if not _same_computer(request):
        raise HTTPException(403, "Use demo writes the demo volume (about 45 MB) to the data "
                                 "folder of the computer that runs the server, so only a page "
                                 "open on that computer can ask for it.")
    try:
        return _loaded_out(cfg, loaded_mod.load_demo(cfg))
    except loaded_mod.LoadRefused as exc:
        raise HTTPException(422, str(exc)) from exc


def _dataset_out(ds: ds_mod.Dataset) -> DatasetOut:
    stages = [
        StageStatusOut(name=s.name, exists=s.exists, kind=s.kind,
                       volume_id=f"{ds.id}.{s.name}",
                       mtime=ds_mod.output_mtime(s),
                       source=ds_mod.output_source(ds, s))
        for s in ds.stages
    ]
    raw = ds_mod.raw_file_stat(ds.raw_path)
    return DatasetOut(
        id=ds.id, temperature=ds.temperature, raw_name=ds.raw_name,
        stem=ds.stem, stages=stages,
        raw_file=RawFileOut(size=raw[0], mtime=raw[1]) if raw else None,
        loaded_from=loaded_mod.link_target(ds.raw_path),
    )


@router.get("/datasets", response_model=list[DatasetOut])
def list_datasets(cfg: ServerConfig = Depends(get_config)) -> list[DatasetOut]:
    """List datasets grouped by raw input, with per-stage output status."""
    return [_dataset_out(ds) for ds in ds_mod.discover_datasets(cfg)]


@router.get("/datasets/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: str, cfg: ServerConfig = Depends(get_config)) -> DatasetOut:
    """One dataset — including a tuning view (``<id>~tune~<run>[~<trial>]``)."""
    ds = ds_mod.find_dataset(cfg, dataset_id)
    if ds is None:
        raise HTTPException(404, f"unknown dataset id {dataset_id!r}")
    return _dataset_out(ds)


@router.post("/datasets/{dataset_id}/regrid", response_model=RegridOut,
             response_model_exclude_unset=True)
def regrid_dataset(dataset_id: str, req: RegridIn,
                   cfg: ServerConfig = Depends(get_config)) -> RegridOut:
    """Regrid the dataset's raw volume onto its refined UB (the UB check's
    fit), as a new dataset beside it; never overwriting a file.  A refusal
    (the target exists, the fit cannot turn the UB, nothing to symmetrise
    with) is a 200 with ``written`` false and ``refusal`` saying why."""
    if len(req.cell) != 3 or min(req.cell) < 1:
        raise HTTPException(400, f"cell must be three positive integers, not {req.cell!r}")
    if req.q_max is not None and not (math.isfinite(req.q_max) and req.q_max > 0):
        raise HTTPException(400, f"q_max must be positive, not {req.q_max!r}")
    if ds_mod.find_dataset(cfg, dataset_id) is None:
        raise HTTPException(404, f"unknown dataset id {dataset_id!r}")
    cell = (req.cell[0], req.cell[1], req.cell[2])
    try:
        out = regrid_mod.regrid_dataset_out(cfg, dataset_id, cell, req.q_max, req.symmetrise)
    except FileNotFoundError as exc:  # no raw volume
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:  # too few peaks to fit
        raise HTTPException(422, str(exc)) from exc
    return RegridOut(**out)
