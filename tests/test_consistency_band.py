# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The Q–R page's ΔPDF at a |Q| band is the ΔPDF a run with that band makes.

The page once masked the voxels outside the band before the transform, which
took them out of the support: another mean and another window than the run's,
so *Save ΔPDF* and *Use in pipeline* gave two maps for one band.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
import types

import numpy as np
import pytest

import nebula3d
from nebula3d import webbridge
from nebula3d.demo import demo_volume
from nebula3d.io import load_delta_pdf
from nebula3d.pipeline import (
    DeltaPdfParams,
    PipelineParams,
    consistency_reconstruction,
    delta_pdf,
    pdf_consistency_check,
    pipeline_paths,
    run_pipeline,
)
from nebula3d.server import consistency as cons
from nebula3d.server.config import ServerConfig

BAND = (2.0, 6.5)
CLEAN = ("background", "sro", "tds", "rods")
STEM = "synthetic_band"
SLUG = "synthetic-band"


@pytest.fixture(autouse=True)
def _fresh_caches():
    cons.clear_cache()
    yield
    cons.clear_cache()


def _volume(gaps: bool = False):
    """The demo's diffuse scattering (faces at 6 Å⁻¹, corners at 10.4): every
    voxel measured, or with an enclosed hole and the corners past 9 Å⁻¹ not."""
    vol = demo_volume(33, components=CLEAN)
    if not gaps:
        return vol
    mask = vol.q_magnitude() <= 9.0
    mask[20:23, 17:20, 12:15] = False
    return dataclasses.replace(vol, data=np.where(mask, vol.data, np.nan), mask=mask)


def _page(vol, p, band):
    """The page's round trip: the run's settings, the band asked for apart
    (server.consistency.run_settings clears the run's)."""
    return consistency_reconstruction(vol, dataclasses.replace(p, q_band=None), q_band=band)


@pytest.mark.parametrize("gaps", [False, True])
@pytest.mark.parametrize("band", [
    BAND,
    (0.0, 5.0),   # cuts inside the faces
    (0.0, 11.0),  # cuts nothing
    (6.5, 9.0),   # starts past the faces: the page refused it (WindowSupportError)
])
@pytest.mark.parametrize("settings", [
    {},
    {"window_shape": "separable"},
    {"window_shape": "ellipsoid"},
    {"window_support": False},
    {"apodization": "hann", "zero_pad": False},
    {"apodization": "none", "subtract_mean": False},
    {"subtract_smooth_bg": 1.5},
    {"subtract_smooth_bg": (0.0, 1.5, 1.5), "window_support": False},
])
def test_the_pages_dpdf_is_the_runs_at_its_band(settings, band, gaps):
    vol, p = _volume(gaps), DeltaPdfParams(q_band=band, **settings)
    run, page = delta_pdf(vol, p), _page(vol, p, band)["dpdf"]
    assert np.array_equal(page.data, run.data)
    assert (page.window_shape, page.q_max, page.subtracted_mean, page.window_open_weight) == (
        run.window_shape, run.q_max, run.subtracted_mean, run.window_open_weight)
    for axis in ("x_axis", "y_axis", "z_axis"):
        assert np.array_equal(getattr(page, axis), getattr(run, axis))


@pytest.mark.parametrize("gaps", [False, True])
@pytest.mark.parametrize("settings", [{}, {"window_support": False}, {"subtract_smooth_bg": 1.5}])
def test_the_pages_metrics_are_the_runs_saved_check(settings, gaps):
    vol, p = _volume(gaps), DeltaPdfParams(q_band=BAND, **settings)
    check = pdf_consistency_check(vol, delta_pdf(vol, p), p)
    assert _page(vol, p, BAND)["metrics"].items() >= check.items()


def test_outside_the_band_the_panels_stay_empty():
    vol = _volume()
    out = _page(vol, DeltaPdfParams(subtract_smooth_bg=1.5), BAND)
    q = vol.q_magnitude()
    outside = (q < BAND[0]) | (q > BAND[1])
    assert not out["recon"].mask[outside].any() and not out["data"].data[outside].any()
    assert out["recon"].mask.any()
    assert np.array_equal(out["data"].data[~outside], vol.data[~outside])
    assert vol.mask.all()  # the cached input volume is left as it was


def _run(root, p):
    paths = pipeline_paths(root / "raw" / f"{STEM}.nxs", proc_dir=root / "processed")
    if not paths.input.exists():
        paths.input.parent.mkdir(parents=True)
        nebula3d.save(demo_volume(25), paths.input)
    run_pipeline(paths.input, PipelineParams(delta_pdf=p), proc_dir=root / "processed", force=True)
    return paths


def test_saving_what_the_page_shows_gives_the_runs_file(tmp_path):
    """Through the server: Save ΔPDF at the run's band holds the run's ΔPDF,
    and the page's metrics are its saved check's."""
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    paths = _run(tmp_path, DeltaPdfParams(q_band=BAND))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    query = {"q_min": BAND[0], "q_max": BAND[1]}
    meta = client.get(f"/api/consistency/{SLUG}/meta", params=query).json()
    check = json.loads(paths.pdf_check_json.read_text())
    assert tuple(meta["settings"]["run_q_band"]) == BAND
    for key in ("pearson_r", "normalized_rms", "rms", "n_voxels", "pearson_r_even"):
        assert meta["metrics"][key] == pytest.approx(check[key], abs=1e-12), key

    view = cons.view_input(ServerConfig(data_root=tmp_path), SLUG)
    saved = load_delta_pdf(cons.save_reconstruction(view, BAND, None, tmp_path / "out"))
    run = load_delta_pdf(paths.delta_pdf)
    assert np.array_equal(saved.data, run.data)
    assert saved.logs["transform_config"] == run.logs["transform_config"]
    assert saved.logs["q_max"] == run.logs["q_max"]


# ---------------------------------------------------------------------------
# The browser: float32 throughout, the run's ΔPDF from the CPU or the GPU
# ---------------------------------------------------------------------------
class _Proxy:
    def __init__(self, arr):
        self.arr = arr

    def destroy(self):
        pass


class _FakeGpu:
    """numpy stand-in for web/src/gpu/deltaPdf.ts (as in test_delta_pdf_window)."""

    async def forwardDpdf(self, dp, op, shape, padded, lo):  # noqa: N802 - JS API
        x = np.pad(dp.arr.astype(np.float64),
                   [(lo_i, n - s - lo_i) for s, n, lo_i in zip(shape, padded, lo)])
        op.arr[...] = np.fft.fftshift(np.fft.fftn(np.fft.ifftshift(x)).real)
        return True

    async def inverseDpdf(self, dp, op, padded, crop_lo, out_shape):  # noqa: N802
        x = np.fft.fftshift(np.fft.ifftn(np.fft.ifftshift(dp.arr.astype(np.float64))).real)
        op.arr[...] = x[tuple(slice(c, c + n) for c, n in zip(crop_lo, out_shape))]
        return True


@pytest.mark.parametrize("gpu", [False, True])
def test_in_the_browser_the_pages_dpdf_is_the_runs(tmp_path, monkeypatch, gpu):
    """25 voxels an axis: both FFTs pad to 25, so the two grids are one.  The
    page's round trip is the CPU's in either case."""
    ffi = types.ModuleType("pyodide.ffi")
    ffi.create_proxy, ffi.to_js = _Proxy, lambda x: x
    monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide"))
    monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)

    webbridge.setup(workdir=str(tmp_path))
    slug = webbridge.make_demo_input(n=25)
    params = json.dumps({"pdf_q_min": BAND[0], "pdf_q_max": BAND[1]})
    webbridge.run("rings,punch,backfill,flatten" if gpu else "", params,
                  flatten_enabled=True, force=True)
    if gpu:
        from nebula3d.server.params import build_params
        gpu_params = build_params(webbridge._make_request(params, True))
        # as run_async sets it: the browser's float32, in which the stages above ran
        webbridge._browser_settings(gpu_params, params, run=True)
        done = asyncio.run(webbridge._run_pdf_stages_gpu(
            gpu_params, ("pdf", "pdf_check"), True, None, None, _FakeGpu()))
        assert done
    run = load_delta_pdf(next((tmp_path / "processed").glob("*_delta_pdf.h5")))
    assert ("gpu" in run.logs["transform_config"].lower()) is gpu

    meta = json.loads(webbridge.consistency_meta_json(slug, *BAND, None, None))
    check = json.loads(webbridge.consistency_check_json(slug))["metrics"]
    assert tuple(meta["settings"]["run_q_band"]) == tuple(check["q_band"]) == BAND
    view = cons.view_input(webbridge._require_cfg(), slug)
    page = cons.reconstruction(view, BAND, None)["dpdf"]
    scale = float(np.abs(run.data).max())
    np.testing.assert_allclose(page.data, run.data, rtol=0, atol=1e-5 * scale if gpu else 0)
    assert meta["metrics"]["pearson_r"] == pytest.approx(check["pearson_r"],
                                                         abs=1e-5 if gpu else 1e-9)
