# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The window on axes with an even number of points (D-NEBULA3D-0034).

The transform takes index n // 2 as Q = 0, so an even axis has one plane more
below it than above.  The separable taper ran from face to face, centred half a
step below Q = 0: mirror-symmetric data gave a ΔPDF that was not.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis.delta_pdf import _window_axes, compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.pipeline import DeltaPdfParams, PipelineParams, resume_plan, run_pipeline
from nebula3d.server.config import ServerConfig
from nebula3d.server.consistency import consistency_meta, view_input
from nebula3d.utils import ub_from_lattice

ORTHORHOMBIC = ub_from_lattice(4.0, 4.6, 5.3, 90.0, 90.0, 90.0)


def _volume(shape: tuple[int, int, int], step: float = 0.2) -> HKLVolume:
    """Data even along each axis: a product of cosines on a pedestal."""
    ax = [(np.arange(n) - n // 2) * step for n in shape]
    c = [1 + 0.4 * np.cos(2 * np.pi * a) for a in ax]
    data = 5 * c[0][:, None, None] * c[1][None, :, None] * c[2][None, None, :]
    return HKLVolume(data=data, sigma=np.ones(shape), mask=np.ones(shape, dtype=bool),
                     h_axis=ax[0], k_axis=ax[1], l_axis=ax[2], ub_matrix=ORTHORHOMBIC)


def _mirror_break(d: np.ndarray) -> float:
    """The largest |f(x) − f(−x)| along each axis, over the largest |f|."""
    worst = 0.0
    for axis, n in enumerate(d.shape):
        a = np.moveaxis(d, axis, 0)[1 - n % 2:]  # an even length has one plane more below 0
        worst = max(worst, float(np.abs(a - a[::-1]).max()))
    return worst / float(np.abs(d).max())


@pytest.mark.parametrize("window_shape", ["auto", "separable"])
@pytest.mark.parametrize("apodization", ["gaussian", "hann"])
@pytest.mark.parametrize("shape", [(20, 24, 30), (20, 21, 24)])
def test_mirror_symmetric_data_give_a_mirror_symmetric_delta_pdf(shape, apodization, window_shape):
    dpdf = compute_delta_pdf(_volume(shape), apodization=apodization, window_shape=window_shape)
    assert _mirror_break(dpdf.data) < 1e-12


@pytest.mark.parametrize("kind", ["gaussian", "hann", "none"])
def test_the_taper_is_even_about_q0_and_ends_where_both_sides_do(kind):
    for n in (2, 4, 20, 41):
        w = _window_axes((n, 1, 41), kind, 0.4)[0]
        half = (n - 1) // 2
        assert w[n // 2] == 1.0
        np.testing.assert_allclose(w[n // 2:], w[n // 2::-1][:half + 1], atol=1e-15)
        if kind == "none":
            assert (w == 1.0).all()
        elif n > 2:
            assert w[-1] == pytest.approx(0, abs=1e-15) and w[0] == pytest.approx(0, abs=1e-15)


def test_the_check_reads_no_odd_part_on_even_axes():
    p = DeltaPdfParams()
    vol = _volume((20, 24, 30))
    m = pipeline.pdf_consistency_check(vol, pipeline.delta_pdf(vol, p), p)
    assert m["odd_share"] < 1e-12 and m["pearson_r"] > 1 - 1e-9


@pytest.mark.parametrize("n, more, kept", [
    (32, {}, False),
    (33, {}, True),
    *(((33, 33, 33)[:i] + (32,) + (33, 33, 33)[i + 1:], {}, False) for i in range(3)),
    # 12 · 0.1 is 1.2000000000000002, recorded as 1.2: it kept 24 planes, the record says 23.
    ((24, 25, 25), {"crop_hkl": (12 * 0.1, 2.0, 2.0)}, False),
    (32, {"crop_hkl": (1.5, 1.5, 1.5)}, True),  # cut to an odd number of points
    (32, {"crop_hkl": (9.0, 9.0, 9.0)}, False),
    (32, {"window_shape": "separable"}, False),
    (32, {"apodization": "none"}, True),
    (32, {"window_shape": "ellipsoid"}, True),
])
def test_only_a_delta_pdf_the_window_moved_is_made_again(tmp_path, monkeypatch, n, more, kept):
    cfg = ServerConfig(data_root=tmp_path)
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir()
    shape = n if isinstance(n, tuple) else (n, n, n)
    nebula3d.save(_volume(shape, 0.1 if shape[0] == 24 else 0.125), raw)
    params = PipelineParams(pdf_check_figure=False, rings_enabled=False, punch_enabled=False,
                            backfill_enabled=False,
                            delta_pdf=DeltaPdfParams(**more))
    with monkeypatch.context() as old:
        old.setitem(pipeline.STAGE, "pdf", dataclasses.replace(stages.STAGE["pdf"], calculation=4))
        paths = run_pipeline(raw, params, proc_dir=cfg.processed_dir)
    if more.get("apodization") == "none" or more.get("window_shape") == "ellipsoid":
        assert pipeline._odd_box_kept(paths.delta_pdf, tmp_path / "gone.h5")
    plan = resume_plan(raw, params, proc_dir=cfg.processed_dir)
    assert plan == {} if kept else "calculation 4, now 5" in plan["pdf"]
    settings = consistency_meta(view_input(cfg, "synthetic"), None, None)["settings"]
    assert settings["source"] == "run"
    warning = (f"This page uses a newer transform than the one that made {paths.delta_pdf.name}, "
               "so run the 3D-ΔPDF again.")
    assert settings["note"] == (None if kept else warning)
