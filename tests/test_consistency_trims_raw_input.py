# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The Q–R view transforms a raw input as the run did: its coverage edge trimmed.

With every cleanup stage off the ΔPDF is made from the raw input, whose load
trims the voxels at the edge of the measured region (``load_input``).  The
view, its agreement numbers and the ΔPDF it saves are held here to a fresh run
of the same file, to the bit, on constructed volumes measured only inside a
sphere, with the edge voxels as they are and twenty times too high.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

import nebula3d
from nebula3d.core import HKLVolume
from nebula3d.io import load_delta_pdf, save_delta_pdf
from nebula3d.pipeline import DeltaPdfParams, PipelineParams, pipeline_paths, run_pipeline
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.server import consistency as cons
from nebula3d.server.app import create_app
from nebula3d.server.config import ServerConfig
from nebula3d.symmetry import LAUE_PRESETS, laue_group

STEM = "synthetic_trim"
SLUG = "synthetic-trim"
OFF = dict(rings_enabled=False, punch_enabled=False, backfill_enabled=False,
           flatten_enabled=False)
#: Real-space cells (a, b, c, γ).
CELLS = {"hexagonal": (4.0, 4.0, 6.0, 120.0), "cubic": (4.0, 4.0, 4.0, 90.0),
         "orthorhombic": (4.0, 5.0, 6.5, 90.0)}
SHAPES = ("auto", "ellipsoid", "separable")
SIX_MMM = laue_group("6/mmm").ops_text


def _ub(cell):
    a, b, c, gamma = CELLS[cell]
    g = np.radians(gamma)
    real = np.array([[a, 0, 0], [b * np.cos(g), b * np.sin(g), 0], [0, 0, c]])
    return 2 * np.pi * np.linalg.inv(real)


def _volume(cell="hexagonal", *, bright=1.0, complete=False):
    """Noise on a ±2 box, measured out to 0.85 of its nearest face; the voxels
    at that edge *bright* times too high."""
    from scipy import ndimage

    data = 1.0 + np.random.default_rng(3).normal(0.0, 0.2, (17, 17, 17))
    vol = HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2), ub_matrix=_ub(cell))
    if complete:
        return vol
    q = vol.q_magnitude()
    faces = min(q[0].min(), q[:, 0].min(), q[:, :, 0].min())
    measured = q <= 0.85 * faces
    edge = measured & ndimage.binary_dilation(~measured, np.ones((3, 3, 3), dtype=bool))
    vol.data[edge] *= bright
    vol.mask &= measured
    vol.data[~measured] = 0.0
    vol.sigma[~measured] = 0.0
    return vol


def _run(root, vol, *, shape="auto", **params):
    paths = pipeline_paths(root / "raw" / f"{STEM}.nxs", proc_dir=root / "processed")
    paths.input.parent.mkdir(parents=True, exist_ok=True)
    nebula3d.save(vol, paths.input)
    p = PipelineParams(delta_pdf=DeltaPdfParams(window_shape=shape), **{**OFF, **params})
    run_pipeline(paths.input, p, proc_dir=root / "processed", force=True)
    return paths


def _view(root):
    view = cons.view_input(ServerConfig(data_root=root), SLUG)
    assert view is not None
    return view


def _same_as_the_run(root, paths):
    """The view's ΔPDF, its agreement numbers and the file it saves are the run's."""
    run = load_delta_pdf(paths.delta_pdf)
    assert np.abs(run.data).max() > 0
    view = _view(root)
    assert view.path == paths.input
    np.testing.assert_array_equal(cons.reconstruction(view, None, None)["dpdf"].data, run.data)
    client = TestClient(create_app(ServerConfig(data_root=root)))
    meta = client.get(f"/api/consistency/{SLUG}/meta").json()
    check = json.loads(paths.pdf_check_json.read_text())
    for name in ("pearson_r", "normalized_rms", "pearson_r_even"):
        assert meta["metrics"][name] == check[name], name
    saved = client.post(f"/api/consistency/{SLUG}/save").json()
    written = load_delta_pdf(saved["path"])
    np.testing.assert_array_equal(written.data, run.data)
    assert written.logs["window_scale"] == run.logs["window_scale"]
    return meta["settings"], written


@pytest.fixture(autouse=True)
def _fresh_caches():
    cons.clear_cache()
    yield
    cons.clear_cache()


@pytest.mark.parametrize("bright", [1.0, 20.0])
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("cell", CELLS)
def test_the_view_of_a_raw_input_is_the_run(tmp_path, cell, shape, bright):
    paths = _run(tmp_path, _volume(cell, bright=bright), shape=shape)
    settings, written = _same_as_the_run(tmp_path, paths)
    assert settings["source"] == "run" and settings["note"] is None
    # A file saved from the page says that its input was trimmed.
    assert int(written.logs["edge_trim"]) == 1


@pytest.mark.parametrize("trim", [0, 2])
def test_the_view_takes_the_trim_the_run_recorded(tmp_path, trim):
    paths = _run(tmp_path, _volume(bright=20.0), edge_trim=trim)
    settings, written = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None and int(written.logs["edge_trim"]) == trim


def test_a_complete_volume_is_viewed_as_it_is(tmp_path):
    paths = _run(tmp_path, _volume(complete=True))
    settings, _ = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None


def test_the_trim_changes_no_volume_other_pages_read(tmp_path):
    from nebula3d.server.volumes import load_volume

    paths = _run(tmp_path, _volume(bright=20.0))
    before = load_volume(paths.input)
    data, mask = before.data.copy(), before.mask.copy()
    cons.reconstruction(_view(tmp_path), None, None)
    np.testing.assert_array_equal(before.data, data)
    np.testing.assert_array_equal(before.mask, mask)


def test_a_stage_output_is_not_trimmed_again(tmp_path):
    # The flatten on: the ΔPDF is made from its output, which has an edge too.
    paths = _run(tmp_path, _volume(), flatten_enabled=True)
    view = _view(tmp_path)
    assert view.path == paths.flattened and view.edge_trim is None
    run = load_delta_pdf(paths.delta_pdf)
    np.testing.assert_array_equal(cons.reconstruction(view, None, None)["dpdf"].data, run.data)
    out = cons.save_reconstruction(view, None, None, tmp_path / "out")
    assert "edge_trim" not in load_delta_pdf(out).logs
    assert view.settings["note"] is None


# ---------------------------------------------------------------------------
# The symmetry the run shared its trim across
# ---------------------------------------------------------------------------
def _lopsided():
    """Unmeasured on one side only: 6/mmm carries that edge to the others."""
    vol = _volume(bright=20.0)
    vol.mask[12:, 6:9, :] = False
    vol.data[~vol.mask] = 0.0
    return vol


@pytest.mark.parametrize("typed", [SIX_MMM, dict(LAUE_PRESETS)["6/mmm"], None],
                         ids=["list", "generators", "none"])
def test_the_views_trim_is_shared_as_the_runs_was(tmp_path, typed):
    paths = _run(tmp_path, _lopsided(), symmetry=typed)
    settings, _ = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None


def test_the_symmetry_a_file_declares_is_followed(tmp_path):
    from nebula3d.pipeline import _write_nebula3d_attrs

    paths = _run(tmp_path, _lopsided())
    _write_nebula3d_attrs(paths.input, symmetry="6/mmm", symmetry_ops=SIX_MMM)
    plain = load_delta_pdf(paths.delta_pdf).data
    run_pipeline(paths.input, PipelineParams(**OFF), proc_dir=tmp_path / "processed", force=True)
    assert not np.array_equal(load_delta_pdf(paths.delta_pdf).data, plain)
    settings, _ = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None


def test_an_unknown_symmetry_is_said(tmp_path):
    reordered = "; ".join(SIX_MMM.split("; ")[::-1])
    paths = _run(tmp_path, _lopsided(), symmetry=reordered)
    view = _view(tmp_path)
    assert view.edge_trim == 1 and view.symmetry is None  # trimmed, not shared
    assert view.settings["source"] == "run"
    assert view.settings["note"] == cons.TRIM_SYMMETRY_UNKNOWN.format(
        name=paths.delta_pdf.name, input=paths.input.name)


def test_a_raw_input_replaced_since_is_said(tmp_path):
    paths = _run(tmp_path, _volume())
    nebula3d.save(_volume(bright=2.0), paths.input)
    assert _view(tmp_path).settings["note"] == cons.TRIM_SYMMETRY_UNKNOWN.format(
        name=paths.delta_pdf.name, input=paths.input.name)


def test_a_record_without_an_edge_trim_is_said(tmp_path):
    paths = _run(tmp_path, _volume())
    old = load_delta_pdf(paths.delta_pdf)
    logs = {k: v for k, v in old.logs.items() if k != "edge_trim"}
    save_delta_pdf(paths.delta_pdf, old.data, old.x_axis, old.y_axis, old.z_axis,
                   ub_matrix=_ub("hexagonal"), logs=logs)
    view = _view(tmp_path)
    assert view.edge_trim is None
    assert view.settings["note"] == cons.TRIM_UNRECORDED.format(name=paths.delta_pdf.name)


def test_the_view_follows_a_re_run_with_another_trim(tmp_path):
    # The same raw file: only the record's trim tells the two views apart.
    paths = _run(tmp_path, _volume(bright=20.0))
    _same_as_the_run(tmp_path, paths)
    p = PipelineParams(**OFF, edge_trim=2)
    run_pipeline(paths.input, p, proc_dir=tmp_path / "processed", force=True)
    _same_as_the_run(tmp_path, paths)


def test_in_lean_memory_the_view_is_the_same(tmp_path):
    """The browser's path: the file is read, not copied from the cache."""
    paths = _run(tmp_path, _lopsided(), symmetry=SIX_MMM)
    run = load_delta_pdf(paths.delta_pdf).data
    with use_policy(RunPolicy(lean_memory=True)):
        view = cons.reconstruction(_view(tmp_path), None, None)["dpdf"].data
    np.testing.assert_array_equal(view, run)
