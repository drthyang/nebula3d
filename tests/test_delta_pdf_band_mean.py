# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A |Q| band cuts the data; it must not put a step at its own edge.

Outside the band nothing is transformed: the input there is ΔI = 0, as it is
outside a support.  The transform once set those voxels to I = 0 and then took
the mean over the whole box, so the zeros pulled the mean c down and the input
stepped by −c at the band edge.  A constant I(Q), which holds no correlation
at all, transformed into the band's own shape.
"""

from __future__ import annotations

import asyncio
import dataclasses
import sys
import types

import numpy as np
import pytest

import nebula3d
from nebula3d.analysis.delta_pdf import (
    _finish_forward,
    _prepare_forward,
    compute_delta_pdf,
    invert_delta_pdf,
)
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.io import load_delta_pdf, save_delta_pdf
from nebula3d.pipeline import (
    DeltaPdfParams,
    PipelineParams,
    consistency_reconstruction,
    delta_pdf,
    delta_pdf_settings_from_config,
    delta_pdf_transform_config,
    pdf_consistency_check,
    pipeline_paths,
    resume_plan,
    run_pipeline,
)
from nebula3d.utils import ub_from_lattice

N = 31
# Å⁻¹; the box faces are at 3 Å⁻¹, its corners at 5.2.  The edges fall between
# the grid's |Q| values (0.2·√n), so Q and −Q are always on the same side.
BAND = (0.83, 2.43)
LOW_PASS = (0.0, 2.05)  # the form the console's |Q| max takes


def _volume(data: np.ndarray, ub: np.ndarray | None = None) -> HKLVolume:
    axes = [np.linspace(-3.0, 3.0, s) for s in data.shape]
    return HKLVolume(
        data=data, sigma=np.zeros_like(data), mask=np.ones(data.shape, dtype=bool),
        h_axis=axes[0], k_axis=axes[1], l_axis=axes[2],
        ub_matrix=np.eye(3) if ub is None else ub,
    )


def _smooth(n: int = N) -> np.ndarray:
    """A smooth, centrosymmetric I(Q) > 0: a broad hump with a slow modulation."""
    ax = np.linspace(-3.0, 3.0, n)
    h, k, l_ = np.meshgrid(ax, ax, ax, indexing="ij")
    return (4.0 + 3.0 * np.exp(-(h * h + k * k + l_ * l_) / 8.0)
            + 0.5 * np.cos(2.0 * np.pi * 0.4 * h) * np.cos(2.0 * np.pi * 0.3 * k))


def _in_band(vol: HKLVolume, band: tuple[float, float]) -> np.ndarray:
    q = vol.q_magnitude()
    return (q >= band[0]) & (q <= band[1])


def _window(plan) -> np.ndarray:
    if plan.window_ellipsoid is not None:
        return np.stack(list(plan.window_ellipsoid.planes()))
    wh, wk, wl = plan.window_axes
    return wh[:, None, None] * wk[None, :, None] * wl[None, None, :]


@pytest.mark.parametrize("band", [BAND, LOW_PASS])
@pytest.mark.parametrize("apodization", ["gaussian", "hann", "none"])
def test_constant_intensity_in_a_band_transforms_to_nothing(apodization, band):
    """A flat I(Q) has ΔI = 0 inside the band and nothing outside it."""
    vol = _volume(np.full((N, N, N), 7.0))
    dp = compute_delta_pdf(vol, apodization=apodization, q_band=band)
    assert np.abs(dp.data).max() < 1e-9 * 7.0 * N**3


@pytest.mark.parametrize("band", [BAND, LOW_PASS])
@pytest.mark.parametrize("window_shape", ["separable", "ellipsoid"])
def test_the_mean_is_taken_over_the_band_and_no_step_is_left_at_its_edge(window_shape, band):
    vol = _volume(_smooth())
    inside = _in_band(vol, band)
    plan = _prepare_forward(vol, apodization="gaussian", q_band=band, window_shape=window_shape)
    w = _window(plan)
    expect = float((w * vol.data)[inside].sum() / w[inside].sum())
    assert plan.subtracted_mean == pytest.approx(expect, rel=1e-12)
    # the windowed input is w·(I − c) inside the band and exactly 0 outside it
    assert not plan.data[~inside].any()
    np.testing.assert_allclose(plan.data[inside], (w * (vol.data - expect))[inside],
                               rtol=1e-9, atol=1e-12)
    assert abs(float(plan.data.sum(dtype=np.float64))) < 1e-9 * float(np.abs(plan.data).sum())


@pytest.mark.parametrize("band", [BAND, LOW_PASS])
def test_a_constant_added_under_a_band_changes_nothing(band):
    """A constant in I(Q) may change the ΔPDF at r = 0 only; with the mean
    removed it changes nothing, band or no band."""
    data = _smooth()
    ref = compute_delta_pdf(_volume(data), q_band=band)
    got = compute_delta_pdf(_volume(data + 25.0), q_band=band)
    assert np.abs(got.data - ref.data).max() < 1e-9 * np.abs(ref.data).max()


def test_a_band_is_the_same_cut_as_a_support_under_one_window():
    """Under the same (separable) window, cutting with ``q_band`` and passing
    the band as the ``support`` are one transform: ΔI = 0 outside either."""
    vol = _volume(_smooth())
    inside = _in_band(vol, BAND)
    band = compute_delta_pdf(vol, q_band=BAND, window_shape="separable")
    supp = compute_delta_pdf(vol, support=inside, window_shape="separable")
    assert band.subtracted_mean == pytest.approx(supp.subtracted_mean, rel=1e-12)
    np.testing.assert_allclose(band.data, supp.data, rtol=1e-9,
                               atol=1e-9 * np.abs(supp.data).max())


def test_a_band_does_not_move_the_window():
    """The band cuts the data, not the coverage: the window stays the one the
    volume's own support fits (a band given as the support would shrink it)."""
    vol = _volume(_smooth(), ub_from_lattice(5.0, 6.0, 7.0))
    support = vol.q_magnitude() <= 0.5 * vol.q_magnitude().max()
    ref = compute_delta_pdf(vol, support=support)
    got = compute_delta_pdf(vol, support=support, q_band=(0.0, 1.2))
    assert ref.window_shape == got.window_shape == "ellipsoid"
    assert got.window_ellipsoid.scale == ref.window_ellipsoid.scale < 1.0
    assert got.window_open_weight == ref.window_open_weight


def test_with_a_support_the_mean_is_over_the_supported_part_of_the_band():
    vol = _volume(_smooth())
    support = np.ones(vol.data.shape, dtype=bool)
    support[12:16, 14:18, 10:13] = False     # an enclosed hole, partly in the band
    kept = support & _in_band(vol, BAND)
    plan = _prepare_forward(vol, apodization="gaussian", q_band=BAND, support=support)
    w = _window(plan)
    expect = float((w * vol.data)[kept].sum() / w[kept].sum())
    assert plan.subtracted_mean == pytest.approx(expect, rel=1e-12)
    assert not plan.data[~kept].any()


@pytest.mark.parametrize("band", [BAND, LOW_PASS])
@pytest.mark.parametrize("apodization", ["gaussian", "hann", "none"])
def test_inverse_restores_the_data_in_the_band_and_nothing_outside_it(apodization, band):
    vol = _volume(_smooth())
    inside = _in_band(vol, band)
    dp = compute_delta_pdf(vol, apodization=apodization, q_band=band)
    rec = invert_delta_pdf(dp)
    assert rec.mask.any() and not (rec.mask & ~inside).any()
    np.testing.assert_allclose(rec.data[rec.mask], vol.data[rec.mask], rtol=1e-9)
    assert not rec.data[~rec.mask].any()


@pytest.mark.parametrize("band", [BAND, LOW_PASS, None])
@pytest.mark.parametrize("hole", [False, True])
@pytest.mark.parametrize("apodization", ["gaussian", "hann", "none"])
def test_the_windowed_inverse_is_the_forward_input_with_the_mean_put_back(apodization, hole, band):
    """Without deapodizing, the inverse is w·I where data were transformed
    (the support, inside the band) and 0 elsewhere, where 0 went in: the mean
    goes back as c·w on the voxels it was taken from, and on no others."""
    vol = _volume(_smooth())
    kept = np.ones(vol.data.shape, dtype=bool)
    if hole:
        kept[10:13, 14:17, 12:19] = False     # centrosymmetric about the centre voxel (15, 15, 15)
        kept &= kept[::-1, ::-1, ::-1]
    support = kept.copy() if hole else None
    if band is not None:
        kept &= _in_band(vol, band)
    dp = compute_delta_pdf(vol, apodization=apodization, q_band=band, support=support,
                           window_shape="separable")
    rec = invert_delta_pdf(dp, deapodize=False)
    wh, wk, wl = dp.window_axes
    w = wh[:, None, None] * wk[None, :, None] * wl[None, None, :]
    scale = float(np.abs(vol.data).max())
    np.testing.assert_allclose(rec.data[kept], (w * vol.data)[kept], rtol=1e-9, atol=1e-12 * scale)
    assert np.abs(rec.data[~kept]).max(initial=0.0) < 1e-12 * scale
    assert np.array_equal(rec.mask, kept)


def test_a_band_that_cuts_nothing_is_no_band():
    vol = _volume(_smooth())
    ref = compute_delta_pdf(vol)
    got = compute_delta_pdf(vol, q_band=(0.0, 6.0))
    assert np.array_equal(ref.data, got.data) and got.support is None
    assert got.subtracted_mean == ref.subtracted_mean


# ---------------------------------------------------------------------------
# What reads the band: the run, the Q–R round trip, the browser's engine
# ---------------------------------------------------------------------------
def _page(vol, p, band):
    """The Q–R page's round trip: the run's settings, the band given apart."""
    return consistency_reconstruction(vol, dataclasses.replace(p, q_band=None), q_band=band)


# A flat volume has no variance, so the page's Pearson r is 0/0 (NaN, with numpy's warning).
@pytest.mark.filterwarnings("ignore:invalid value encountered in divide:RuntimeWarning")
@pytest.mark.parametrize("band", [BAND, LOW_PASS])
def test_the_run_and_the_qr_page_make_nothing_of_a_flat_volume_in_a_band(band):
    vol = _volume(np.full((N, N, N), 7.0))
    inside = _in_band(vol, band)
    p = DeltaPdfParams(q_band=band)
    run, page = delta_pdf(vol, p), _page(vol, p, band)
    assert np.abs(run.data).max() < 1e-9 * 7.0 * N**3
    assert np.array_equal(page["dpdf"].data, run.data)
    # the round trip gives the band its 7.0 back and leaves the rest blank
    recon = page["recon"]
    assert recon.mask.any() and not recon.mask[~inside].any()
    np.testing.assert_allclose(recon.data[recon.mask], 7.0, rtol=1e-9)
    assert not recon.data[~recon.mask].any()


@pytest.mark.parametrize("settings", [{}, {"window_shape": "ellipsoid"}, {"apodization": "hann"}])
def test_the_round_trip_check_restores_the_band_with_the_bands_mean(settings):
    vol = _volume(_smooth())
    inside = _in_band(vol, BAND)
    p = DeltaPdfParams(q_band=BAND, **settings)
    dp = delta_pdf(vol, p)
    check = pdf_consistency_check(vol, dp, p)
    assert check["normalized_rms_even"] < 1e-9 and check["pearson_r_even"] == pytest.approx(1.0)
    assert check["normalized_rms"] < 1e-9     # the data are even: nothing is lost
    assert 0 < check["n_voxels"] <= int(inside.sum())
    page = _page(vol, p, BAND)
    assert page["metrics"].items() >= check.items()
    # the page's own inverse and the check's see the same reliable region
    assert np.array_equal(page["recon"].mask, invert_delta_pdf(dp).mask)


# The stamp a run of the default settings wrote before the fix, band or no band.
STAMP_BEFORE = ("apodize=gaussian;gaussian_sigma=0.4;zero_pad=1;subtract_mean=1;crop_hkl=;"
                "q_band={band};subtract_bg=;window_shape=auto;window_support=1")


def test_a_banded_run_is_stamped_with_the_bands_mean_and_no_other_run_is():
    assert delta_pdf_transform_config(DeltaPdfParams()) == STAMP_BEFORE.format(band="")
    banded = delta_pdf_transform_config(DeltaPdfParams(q_band=BAND))
    assert banded == STAMP_BEFORE.format(band="0.83,2.43") + ";band_mean=in_band"
    # the key is no setting: the stamp reads back as the run's settings
    assert DeltaPdfParams(**delta_pdf_settings_from_config(banded)) == DeltaPdfParams(q_band=BAND)


def _stamp_as_before_the_fix(paths, band: str) -> None:
    """Rewrite a run's ΔPDF file with the stamp a build before the fix gave it,
    then its check, as that build wrote them: the check after its ΔPDF (a
    check older than its ΔPDF is made again).  Both are written afresh: giving
    the ΔPDF back its old time by hand left it older than its input under
    Pyodide (the wasm32 job), which then remade it."""
    f = load_delta_pdf(paths.delta_pdf)
    save_delta_pdf(paths.delta_pdf, f.data, f.x_axis, f.y_axis, f.z_axis,
                   ub_matrix=f.ub_matrix,
                   logs={**f.logs, "transform_config": STAMP_BEFORE.format(band=band)})
    check = paths.pdf_check_json
    check.write_bytes(check.read_bytes())


@pytest.mark.parametrize("band, text", [((2.0, 6.5), "2,6.5"), (None, "")])
def test_only_a_banded_dpdf_from_before_the_fix_reads_as_stale(tmp_path, band, text):
    proc = tmp_path / "processed"
    paths = pipeline_paths(tmp_path / "raw" / "synthetic.nxs", proc_dir=proc)
    paths.input.parent.mkdir(parents=True)
    nebula3d.save(demo_volume(25), paths.input)
    p = PipelineParams(delta_pdf=DeltaPdfParams(q_band=band))
    run_pipeline(paths.input, p, proc_dir=proc, force=True)
    assert resume_plan(paths.input, p, proc_dir=proc) == {}
    made = load_delta_pdf(paths.delta_pdf).data

    _stamp_as_before_the_fix(paths, text)
    plan = resume_plan(paths.input, p, proc_dir=proc)
    if band is None:
        # no band: what an older build made is what this one makes, and stays current
        assert plan == {}
        return
    assert plan["pdf"] == "it was made with other ΔPDF settings"
    assert "pdf_check" in plan and "flatten" not in plan
    # a plain run remakes it (and only it), and nothing is stale after
    run_pipeline(paths.input, p, proc_dir=proc)
    assert resume_plan(paths.input, p, proc_dir=proc) == {}
    again = load_delta_pdf(paths.delta_pdf)
    assert again.logs["transform_config"].endswith(";band_mean=in_band")
    assert np.array_equal(again.data, made)


class _Proxy:
    def __init__(self, arr):
        self.arr = arr

    def destroy(self):
        pass


class _FakeGpu:
    """numpy stand-in for web/src/gpu/deltaPdf.ts (as in test_delta_pdf_window):
    the GPU swaps the FFT core only, so the band and the mean are Python's."""

    async def forwardDpdf(self, dp, op, shape, padded, lo):  # noqa: N802 - JS API
        pad = [(lo_i, p - s - lo_i) for s, p, lo_i in zip(shape, padded, lo)]
        x = np.pad(dp.arr.astype(np.float64), pad)
        op.arr[...] = np.fft.fftshift(np.fft.fftn(np.fft.ifftshift(x)).real)
        return True

    async def inverseDpdf(self, dp, op, padded, crop_lo, out_shape):  # noqa: N802
        x = np.fft.fftshift(np.fft.ifftn(np.fft.ifftshift(dp.arr.astype(np.float64))).real)
        sl = tuple(slice(c, c + n) for c, n in zip(crop_lo, out_shape))
        op.arr[...] = x[sl]
        return True


@pytest.mark.parametrize("band", [BAND, LOW_PASS])
def test_the_browser_engine_takes_the_same_band_mean(monkeypatch, band):
    from nebula3d import webbridge

    ffi = types.ModuleType("pyodide.ffi")
    ffi.create_proxy = _Proxy
    ffi.to_js = lambda x: x
    monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide"))
    monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)
    gpu = _FakeGpu()

    def forward(vol):
        plan = _prepare_forward(vol, apodization="gaussian", q_band=band,
                                fast_len=webbridge._five_smooth)
        return _finish_forward(plan, asyncio.run(webbridge._gpu_forward(gpu, plan)))

    flat = forward(_volume(np.full((N, N, N), 7.0, dtype=np.float32)))
    assert np.abs(flat.data).max() < 1e-5 * 7.0 * N**3      # float32 core

    data = _smooth().astype(np.float32)
    vol = _volume(data)
    inside = _in_band(vol, band)
    cpu = compute_delta_pdf(vol, apodization="gaussian", q_band=band)
    dp = forward(vol)
    assert dp.subtracted_mean == cpu.subtracted_mean
    assert dp.data.shape == cpu.data.shape == (32, 32, 32)
    np.testing.assert_allclose(dp.data, cpu.data, atol=1e-4 * np.abs(cpu.data).max())

    rec = asyncio.run(webbridge._gpu_inverse(gpu, dp))
    assert rec.mask.any() and not (rec.mask & ~inside).any()
    assert np.abs(rec.data[rec.mask] - data[rec.mask]).max() < 1e-4 * float(np.abs(data).max())
    assert not rec.data[~rec.mask].any()
