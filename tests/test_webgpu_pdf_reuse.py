"""The browser's WebGPU ΔPDF path reuses and recomputes as a run does.

``webbridge._run_pdf_stages_gpu`` computes the ΔPDF and its check with the
GPU's FFT core after the CPU stages ran.  What it computes and what it reuses
is held here, scenario by scenario, with a numpy stand-in for the GPU: a ΔPDF
it made is current for it, one the CPU made (another transform stamp) is made
again, a forced one is made again, and the check follows the ΔPDF, its own
JSON and Force.  The log lines it writes are the console's.
"""

from __future__ import annotations

import asyncio
import os
import sys
import types

import numpy as np
import pytest

from nebula3d import webbridge
from nebula3d.pipeline import STAGES, pipeline_paths
from nebula3d.server.params import build_params


class _Proxy:
    def __init__(self, arr):
        self.arr = arr

    def destroy(self):
        pass


class _FakeGpu:
    """numpy stand-in for web/src/gpu/deltaPdf.ts."""

    async def forwardDpdf(self, dp, op, shape, padded, lo):  # noqa: N802 - JS API
        x = np.pad(dp.arr.astype(np.float64),
                   [(lo_i, n - s - lo_i) for s, n, lo_i in zip(shape, padded, lo)])
        op.arr[...] = np.fft.fftshift(np.fft.fftn(np.fft.ifftshift(x)).real)
        return True

    async def inverseDpdf(self, dp, op, padded, crop_lo, out_shape):  # noqa: N802
        x = np.fft.fftshift(np.fft.ifftn(np.fft.ifftshift(dp.arr.astype(np.float64))).real)
        op.arr[...] = x[tuple(slice(c, c + n) for c, n in zip(crop_lo, out_shape))]
        return True


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """The bridge on a 25³ demo whose cleanup stages ran on the CPU."""
    ffi = types.ModuleType("pyodide.ffi")
    ffi.create_proxy, ffi.to_js = _Proxy, lambda x: x
    monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide"))
    monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)
    webbridge.setup(workdir=str(tmp_path))
    webbridge.make_demo_input(n=25)
    webbridge.run("symmetry_average,rings,punch,backfill,flatten", "{}",
                  flatten_enabled=True)
    raw = next((tmp_path / "raw").glob("*.nxs"))
    return pipeline_paths(raw, proc_dir=tmp_path / "processed")


def _gpu(*, stages=("pdf", "pdf_check"), force=False, force_from=None, check=True):
    """One call of the GPU path as run_async makes it: its events, and
    whether it served the stages."""
    params = build_params(webbridge._make_request("{}", True))
    # As run_async sets a run (float32, the precision the GPU core computes in,
    # which it requires), and no figure as in the browser.
    webbridge._browser_settings(params, "{}", run=True)
    params.pdf_check_figure = False  # as in the browser
    params.pdf_check_enabled = check
    events: list[tuple] = []
    done = asyncio.run(webbridge._run_pdf_stages_gpu(
        params, tuple(stages), force, force_from, lambda *a: events.append(a), _FakeGpu()))
    return done, [e for e in events if e[1] in ("skip", "start") or "stale" in e[3]]


def _cpu(stages="pdf,pdf_check"):
    webbridge.run(stages, "{}", flatten_enabled=True)


def _lines(paths):
    pdf, check = paths.delta_pdf.name, paths.pdf_check_json.name
    return {
        "pdf current": ("pdf", "skip", None, f"{pdf} is current"),
        "pdf stale": ("pdf", "progress", None, f"{pdf} stale — recomputing"),
        "pdf start": ("pdf", "start", None, "3D-ΔPDF FFT (apodize=gaussian) [WebGPU]"),
        "check exists": ("pdf_check", "skip", None, f"{check} exists"),
        "check start": ("pdf_check", "start", None,
                        "back-FFT round-trip consistency check [WebGPU]"),
        "check off": ("pdf_check", "skip", None, "consistency check disabled"),
    }


def _seen(events, lines):
    return [name for e in events for name, line in lines.items() if e == line]


def test_a_dpdf_the_gpu_made_is_current_for_it(bridge):
    lines = _lines(bridge)
    done, events = _gpu()  # none yet: made, with no stale line
    assert done and _seen(events, lines) == ["pdf start", "check start"]
    done, events = _gpu()
    assert done and _seen(events, lines) == ["pdf current", "check exists"]
    done, events = _gpu(stages=("pdf",))
    assert done and _seen(events, lines) == ["pdf current"]
    done, events = _gpu(check=False)
    assert done and _seen(events, lines) == ["pdf current", "check off"]


def test_a_dpdf_the_cpu_made_is_made_again_by_the_gpu(bridge):
    lines = _lines(bridge)
    _cpu()
    done, events = _gpu()
    assert done and _seen(events, lines) == ["pdf stale", "pdf start", "check start"]


def test_force_makes_it_again_and_says_when_it_was_stale(bridge):
    lines = _lines(bridge)
    _gpu()
    done, events = _gpu(force=True)  # current: no stale line
    assert done and _seen(events, lines) == ["pdf start", "check start"]
    _cpu()
    done, events = _gpu(force=True)  # the CPU's: stale, and said so
    assert done and _seen(events, lines) == ["pdf stale", "pdf start", "check start"]
    done, events = _gpu(force_from="pdf")
    assert done and _seen(events, lines) == ["pdf start", "check start"]


def test_the_check_follows_its_json_and_force(bridge):
    lines = _lines(bridge)
    _gpu()
    done, events = _gpu(force_from="pdf_check")
    assert done and _seen(events, lines) == ["pdf current", "check start"]
    bridge.pdf_check_json.unlink()
    done, events = _gpu()
    assert done and _seen(events, lines) == ["pdf current", "check start"]
    done, events = _gpu(stages=("pdf_check",))
    assert done and _seen(events, lines) == ["check exists"]
    # A figure is the native run's, never the browser's: its absence is no gap.
    assert not bridge.pdf_check_png.exists()


def test_the_stages_before_it_do_not_decide_for_it(bridge):
    """run_async hands the GPU path every stage of the run, the CPU stages
    included, once they ran.  Their state is the CPU run's to decide: an
    upstream output newer than the stage after it (the punch's input here)
    does not make the GPU path compute the ΔPDF or the check again."""
    lines = _lines(bridge)
    _gpu()
    os.utime(bridge.ringremoved)  # newer than the punched volume made from it
    done, events = _gpu(stages=STAGES)
    assert done and _seen(events, lines) == ["pdf current", "check exists"]


@pytest.mark.parametrize("declared", [False, True])
def test_without_a_cell_the_gpu_takes_the_cpu_path_s_window(bridge, declared):
    """A box that reaches less far along K, its UB the identity: the whole box
    without declared operations, and the CPU's window with them."""
    import dataclasses

    import nebula3d
    from nebula3d.analysis.delta_pdf import compute_delta_pdf
    from nebula3d.io import load_delta_pdf
    from nebula3d.pipeline import _declare_symmetry
    from nebula3d.symmetry import GridSymmetry, laue_group

    vol = nebula3d.load(bridge.flattened)
    mid = slice(vol.shape[1] // 2 - 7, vol.shape[1] // 2 + 8)
    cut = dataclasses.replace(
        vol, data=vol.data[:, mid], sigma=vol.sigma[:, mid], mask=vol.mask[:, mid],
        k_axis=vol.k_axis[mid], ub_matrix=np.eye(3))
    nebula3d.save(cut, bridge.flattened, compression=None)
    if declared:
        _declare_symmetry(bridge.flattened, GridSymmetry.for_volume(cut, laue_group("4/mmm").ops))
    assert _gpu(force=True)[0]
    gpu = load_delta_pdf(bridge.delta_pdf)
    assert ("window_note" in gpu.logs) == ("window_symmetry" in gpu.logs) == declared
    assert gpu.logs["calculation"] == 5
    dpdf = webbridge._cons.reconstruction(
        webbridge._view_input(webbridge._ds.discover_datasets(webbridge._require_cfg())[0].id),
        None, None)["dpdf"]
    assert (dpdf.window_note is not None) == declared
    # The same ΔPDF: the CPU's transform in double precision, the GPU's input
    # in single; on this box both pad to the same grid
    # (elsewhere the GPU's core may take a larger one).
    cpu = compute_delta_pdf(
        nebula3d.load(bridge.flattened),
        symmetry_ops=laue_group("4/mmm").ops if declared else None)
    top = np.abs(cpu.data).max()
    assert gpu.data.shape == cpu.data.shape and top > 0
    for ours, theirs in zip((gpu.x_axis, gpu.y_axis, gpu.z_axis),
                            (cpu.x_axis, cpu.y_axis, cpu.z_axis)):
        np.testing.assert_allclose(ours, theirs, atol=1e-9)
    np.testing.assert_allclose(gpu.data, cpu.data, atol=1e-6 * top, rtol=0)
