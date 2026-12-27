# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The Q–R view transforms a raw input as the run did: its coverage edge trimmed.

With every cleanup stage off the ΔPDF is made from the raw input, whose load
trims the voxels at the edge of the measured region (``load_input``).  The
view reads it by that same load.  Its ΔPDF, its agreement numbers and the file
it saves are held here to a fresh run of the same raw file, to the bit, on
constructed volumes measured only inside a sphere, with the edge voxels as
they are and twenty times too high.

The tests call the functions the server and the browser bridge share, so that
they run in Pyodide too; one test, native only, holds the server's routes to
those functions.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

import nebula3d
from nebula3d import webbridge
from nebula3d.core import HKLVolume
from nebula3d.io import load_delta_pdf, save_delta_pdf
from nebula3d.pipeline import (
    DeltaPdfParams,
    PipelineParams,
    SymmetryAverageParams,
    pipeline_paths,
    recorded_edge_trim,
    run_pipeline,
)
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.server import consistency as cons
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import find_dataset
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


def _declare(path):
    from nebula3d.pipeline import _write_nebula3d_attrs

    _write_nebula3d_attrs(path, symmetry="6/mmm", symmetry_ops=SIX_MMM)


def _note(root):
    """The note the page shows: the one that comes with the volumes."""
    return cons.consistency_meta(_view(root), None, None)["settings"]["note"]


def _saved(root):
    return load_delta_pdf(cons.save_reconstruction(_view(root), None, None, root / "out"))


def _saved_logs(root):
    return _saved(root).logs


def _same_as_the_run(root, paths):
    """The view's ΔPDF, its agreement numbers and the file it saves are the run's."""
    run = load_delta_pdf(paths.delta_pdf)
    assert np.abs(run.data).max() > 0
    view = _view(root)
    assert view.path == paths.input
    np.testing.assert_array_equal(cons.reconstruction(view, None, None)["dpdf"].data, run.data)
    meta = cons.consistency_meta(view, None, None)
    check = json.loads(paths.pdf_check_json.read_text())
    for name in ("pearson_r", "normalized_rms", "pearson_r_even"):
        assert meta["metrics"][name] == check[name], name
    written = _saved(root)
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
# Runs without a backfilled or flattened volume: the page must offer them
# ---------------------------------------------------------------------------
#: The dataset listings of such runs, as the console gets them: the page's own
#: test (web/src/api/__tests__/roundTrip.test.ts) reads this file.
LISTINGS = (Path(__file__).resolve().parents[1]
            / "web" / "src" / "api" / "__tests__" / "roundTripListings.json")
RUNS = {
    "raw": {},
    "symmetrized": {"symmetry_average_enabled": True,
                    "symmetry_average": SymmetryAverageParams(laue="6/mmm")},
    "ringremoved": {"rings_enabled": True},
    "braggpunched": {"punch_enabled": True},
}


@pytest.mark.parametrize("source", RUNS)
def test_a_run_without_a_backfill_is_listed_with_its_input(tmp_path, source):
    paths = _run(tmp_path, _volume(), **RUNS[source])
    ds = find_dataset(ServerConfig(data_root=tmp_path), SLUG)
    listed = webbridge._dataset_dict(ds)["stages"]
    for stage in listed:
        stage["mtime"] = None  # when this test ran
    assert listed == json.loads(LISTINGS.read_text(encoding="utf-8"))[source]
    # And the server makes that run's round trip.
    view = _view(tmp_path)
    assert view.path == next(s.path for s in ds.stages if s.name == source)
    np.testing.assert_array_equal(cons.reconstruction(view, None, None)["dpdf"].data,
                                  load_delta_pdf(paths.delta_pdf).data)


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
    paths = _run(tmp_path, _lopsided())
    _declare(paths.input)
    plain = load_delta_pdf(paths.delta_pdf).data
    run_pipeline(paths.input, PipelineParams(**OFF), proc_dir=tmp_path / "processed", force=True)
    assert not np.array_equal(load_delta_pdf(paths.delta_pdf).data, plain)
    settings, _ = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None


REORDERED = "; ".join(SIX_MMM.split("; ")[::-1])  # the digest search does not find it


def _unknown(paths):
    return cons.TRIM_SYMMETRY_UNKNOWN.format(name=paths.delta_pdf.name, input=paths.input.name)


def test_an_unknown_symmetry_is_said(tmp_path):
    paths = _run(tmp_path, _lopsided(), symmetry=REORDERED)
    view = _view(tmp_path)
    assert view.edge_trim == 1 and view.settings["source"] == "run"
    assert _note(tmp_path) == _unknown(paths)


def test_an_unknown_symmetry_falls_back_to_the_declared_one(tmp_path):
    """As a default run would: the operations the file declares, not none."""
    paths = _run(tmp_path, _lopsided())
    _declare(paths.input)
    run_pipeline(paths.input, PipelineParams(**OFF, symmetry=REORDERED),
                 proc_dir=tmp_path / "processed", force=True)
    settings, _ = _same_as_the_run(tmp_path, paths)
    assert settings["note"] == _unknown(paths)


def test_a_raw_input_replaced_since_is_said(tmp_path):
    paths = _run(tmp_path, _volume())
    nebula3d.save(_volume(bright=2.0), paths.input)
    assert _note(tmp_path) == _unknown(paths)


def _forget(paths, *names):
    old = load_delta_pdf(paths.delta_pdf)
    logs = {k: v for k, v in old.logs.items() if k not in names}
    save_delta_pdf(paths.delta_pdf, old.data, old.x_axis, old.y_axis, old.z_axis,
                   ub_matrix=_ub("hexagonal"), logs=logs)


def _forget_the_trim(paths):
    _forget(paths, "edge_trim")


def test_a_record_without_an_edge_trim_is_said(tmp_path):
    paths = _run(tmp_path, _volume())
    _forget_the_trim(paths)
    assert _view(tmp_path).edge_trim is None
    assert _note(tmp_path) == cons.TRIM_UNRECORDED.format(name=paths.delta_pdf.name)


# ---------------------------------------------------------------------------
# The doubt: only where something can differ, and in the saved file too
# ---------------------------------------------------------------------------
def test_without_an_edge_an_unknown_symmetry_or_trim_changes_nothing(tmp_path):
    paths = _run(tmp_path, _volume(complete=True), symmetry=REORDERED)
    settings, written = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None and "window_note" not in written.logs
    _forget_the_trim(paths)
    settings, written = _same_as_the_run(tmp_path, paths)
    assert settings["note"] is None and "window_note" not in written.logs


def test_a_complete_input_replaced_since_is_said(tmp_path):
    paths = _run(tmp_path, _volume(complete=True))
    vol = _volume(complete=True)
    vol.data[3, 4, 5] += 1.0
    nebula3d.save(vol, paths.input)
    said = cons.INPUT_CHANGED.format(name=paths.delta_pdf.name, input=paths.input.name)
    assert _note(tmp_path) == said
    assert _saved_logs(tmp_path)["window_note"].endswith(said)


def _date_after(path, other):
    """Date *path* five seconds after *other*; its contents stay."""
    late = other.stat().st_mtime + 5
    os.utime(path, (late, late))


@pytest.mark.parametrize("complete", [False, True], ids=["edge", "complete"])
@pytest.mark.parametrize("case", ["trim 0", "trim 1", "trim not recorded"])
def test_an_input_newer_than_the_delta_pdf_is_said(tmp_path, case, complete):
    """Whatever the trim, and also when the record's digest, which samples the
    file, finds nothing changed."""
    paths = _run(tmp_path, _volume(complete=complete), edge_trim=0 if case == "trim 0" else 1)
    if case == "trim not recorded":
        _forget_the_trim(paths)
    before = _note(tmp_path)
    assert (before is None) is (complete or case != "trim not recorded")
    _date_after(paths.input, paths.delta_pdf)
    said = cons.INPUT_CHANGED.format(name=paths.delta_pdf.name, input=paths.input.name)
    assert _note(tmp_path) == "; ".join(filter(None, (before, said)))
    assert _saved_logs(tmp_path)["window_note"].endswith(said)


def _replace_unseen(path, other):
    """Put *other* in *path*'s place at the same date, and at the same size
    unless it is larger (an HDF5 file may end in unused bytes)."""
    old = path.stat()
    if other.stat().st_size < old.st_size:
        os.truncate(other, old.st_size)
    os.replace(other, path)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    # Pyodide's file system rounds the date it is given, below a millisecond.
    assert abs(path.stat().st_mtime_ns - old.st_mtime_ns) < 1_000_000


@pytest.mark.parametrize("trim", [0, 1])
def test_an_input_replaced_at_the_same_date_is_read_again(tmp_path, trim):
    """The page's cache tells two files apart by more than their date."""
    paths = _run(tmp_path, _volume(), edge_trim=trim)
    shown = cons.reconstruction(_view(tmp_path), None, None)["dpdf"].data.copy()
    vol = _volume()
    vol.data[8, 8, 8] += 50.0
    other = tmp_path / "other.nxs"
    nebula3d.save(vol, other)
    _replace_unseen(paths.input, other)
    again = cons.reconstruction(_view(tmp_path), None, None)["dpdf"].data
    assert np.abs(again - shown).max() > 1.0


def test_a_raw_input_replaced_at_the_same_size_and_date_is_said(tmp_path):
    """The digest kept from the file before is not taken for the new one's."""
    paths = _run(tmp_path, _volume(bright=2.0))
    assert _note(tmp_path) is None
    size, other = paths.input.stat().st_size, tmp_path / "other.nxs"
    nebula3d.save(_volume(), other)
    _replace_unseen(paths.input, other)
    assert paths.input.stat().st_size == size
    assert _note(tmp_path) == _unknown(paths)


def test_a_delta_pdf_replaced_at_the_same_size_and_date_is_read_again(tmp_path):
    """The trim is the new ΔPDF's, on the page and in the file it saves."""
    paths = _run(tmp_path, _volume(bright=20.0))
    _same_as_the_run(tmp_path, paths)
    first, one = paths.delta_pdf.stat(), tmp_path / "one.h5"
    shutil.copy2(paths.delta_pdf, one)
    run_pipeline(paths.input, PipelineParams(**OFF, edge_trim=2),
                 proc_dir=tmp_path / "processed", force=True)
    two = tmp_path / "two.h5"
    shutil.copy2(paths.delta_pdf, two)
    os.replace(one, paths.delta_pdf)
    os.utime(paths.delta_pdf, ns=(first.st_atime_ns, first.st_mtime_ns))
    cons.clear_cache()
    assert _view(tmp_path).edge_trim == 1
    size = paths.delta_pdf.stat().st_size
    _replace_unseen(paths.delta_pdf, two)
    assert paths.delta_pdf.stat().st_size == size
    _same_as_the_run(tmp_path, paths)


def test_the_listing_reads_a_replaced_delta_pdf_again(tmp_path):
    """The input the dataset listing names is the new ΔPDF's."""
    paths = _run(tmp_path, _volume(), flatten_enabled=True)

    def source():
        ds = find_dataset(ServerConfig(data_root=tmp_path), SLUG)
        listed = webbridge._dataset_dict(ds)["stages"]
        return next(s["source"] for s in listed if s["name"] == "delta_pdf")

    other = tmp_path / "other.h5"
    old = load_delta_pdf(paths.delta_pdf)
    save_delta_pdf(other, old.data, old.x_axis, old.y_axis, old.z_axis,
                   ub_matrix=_ub("hexagonal"), logs={**old.logs, "source_file": paths.input.name})
    # As both dates read back: Pyodide's file system rounds them.
    os.utime(paths.delta_pdf, (1_700_000_000, 1_700_000_000))
    assert source() == "flattened"
    _replace_unseen(paths.delta_pdf, other)
    assert source() == "raw"


def test_a_complete_input_replaced_by_one_with_an_edge(tmp_path):
    """The run left nothing out then: the note must not say that it did."""
    paths = _run(tmp_path, _volume(complete=True))
    nebula3d.save(_volume(), paths.input)
    note = _note(tmp_path)
    assert note == _unknown(paths)
    assert "may have changed" in note and "the run left out" not in note


@pytest.mark.parametrize("unrecorded", [False, True])
def test_a_saved_file_carries_the_doubt(tmp_path, unrecorded):
    paths = _run(tmp_path, _lopsided(), symmetry=REORDERED)
    if unrecorded:
        _forget_the_trim(paths)
    note = _note(tmp_path)
    logs = _saved_logs(tmp_path)
    assert note and logs["window_note"].endswith(note)
    assert ("edge_trim" in logs) is not unrecorded


def test_a_saved_file_keeps_the_windows_own_note_too(tmp_path):
    _run(tmp_path, _lopsided(), symmetry=REORDERED)
    res = cons.reconstruction(_view(tmp_path), None, None)
    res["dpdf"].window_note = "the window's own"
    said = _saved_logs(tmp_path)["window_note"]
    assert said.startswith("the window's own; ") and said.endswith(_note(tmp_path))
    assert res["dpdf"].window_note == "the window's own"  # the cached one as it was


def test_the_page_keeps_its_other_notes_too(tmp_path):
    paths = _run(tmp_path, _volume())
    _forget(paths, "edge_trim", "transform_config")
    other = _view(tmp_path).settings["note"]
    assert "records no transform settings" in other
    assert _note(tmp_path) == f"{other}; {cons.TRIM_UNRECORDED.format(name=paths.delta_pdf.name)}"


def test_a_nan_the_mask_calls_measured_makes_an_edge(tmp_path):
    """The trim takes such a voxel for unmeasured, so it could have differed."""
    paths = _run(tmp_path, _volume(complete=True))
    _forget_the_trim(paths)
    assert _note(tmp_path) is None
    view = _view(tmp_path)
    vol = cons._input_as_the_run(view)
    vol.data[8, 8, 8] = np.nan
    assert vol.mask.all()
    cons.clear_cache()
    assert _note(tmp_path) == cons.TRIM_UNRECORDED.format(name=paths.delta_pdf.name)


@pytest.mark.parametrize("logged, trim", [
    (0.0, 0), (1.0, 1), ("2", 2), (1.5, None), ("0.5", None), (-1, None),
    (float("nan"), None), (float("inf"), None), ("one", None), (None, None)])
def test_only_a_whole_number_of_layers_is_a_recorded_trim(logged, trim):
    assert recorded_edge_trim({"edge_trim": logged}) == trim


# ---------------------------------------------------------------------------
# What is read, and how often
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("trim", [0, 1])
@pytest.mark.parametrize("lean", [False, True], ids=["native", "lean"])
def test_a_float32_run_of_a_float64_file_is_reproduced(tmp_path, lean, trim):
    """Every browser run: the raw file is read in the run's precision, not in
    the one it is stored in."""
    from nebula3d.server.volumes import load_volume

    paths = _run(tmp_path, _lopsided(), precision="float32", edge_trim=trim)
    assert load_volume(paths.input).data.dtype == np.float64
    with use_policy(RunPolicy(lean_memory=lean)):
        settings, written = _same_as_the_run(tmp_path, paths)
        res = cons.reconstruction(_view(tmp_path), None, None)
    assert res["data"].data.dtype == res["dpdf"].data.dtype == np.float32
    assert written.data.dtype == np.float32 and settings["note"] is None


def test_the_precision_of_a_re_run_is_followed(tmp_path):
    paths = _run(tmp_path, _volume(), precision="float32")
    _same_as_the_run(tmp_path, paths)
    run_pipeline(paths.input, PipelineParams(**OFF), proc_dir=tmp_path / "processed", force=True)
    _same_as_the_run(tmp_path, paths)
    assert cons.reconstruction(_view(tmp_path), None, None)["dpdf"].data.dtype == np.float64


def test_saving_what_is_shown_reads_no_volume(tmp_path, monkeypatch):
    from nebula3d.server import volumes

    _run(tmp_path, _volume())
    volumes.release()
    with use_policy(RunPolicy(lean_memory=True)):
        cons.reconstruction(_view(tmp_path), None, None)

        def refuse(*args, **kwargs):
            raise AssertionError("the save read a volume")

        monkeypatch.setattr(nebula3d, "load", refuse)
        out = cons.save_reconstruction(_view(tmp_path), None, None, tmp_path / "out")
    np.testing.assert_allclose(load_delta_pdf(out).ub_matrix, _ub("hexagonal"), atol=1e-12)


def test_the_symmetry_is_searched_once_per_version_of_the_files(tmp_path, monkeypatch):
    paths = _run(tmp_path, _volume(), symmetry=REORDERED)
    calls = []
    search = cons.recorded_trim_symmetry
    monkeypatch.setattr(cons, "recorded_trim_symmetry",
                        lambda *a: calls.append(a) or search(*a))
    for _ in range(3):
        _view(tmp_path)
    assert len(calls) == 1
    run_pipeline(paths.input, PipelineParams(**OFF), proc_dir=tmp_path / "processed", force=True)
    assert _view(tmp_path).symmetry == "auto" and _view(tmp_path).doubt is None
    assert len(calls) == 2
    nebula3d.save(_volume(bright=2.0), paths.input)
    assert _view(tmp_path).doubt is not None
    assert len(calls) == 3


def test_the_settings_alone_say_nothing_of_the_trim(tmp_path):
    """They read no volume, so they cannot tell whether a voxel was left out."""
    paths = _run(tmp_path, _lopsided(), symmetry=REORDERED)
    settings = cons.view_settings(ServerConfig(data_root=tmp_path), SLUG)
    assert settings["note"] is None and settings["source"] == "run"
    assert cons.consistency_meta(_view(tmp_path), None, None)["settings"] == {
        **settings, "note": _unknown(paths)}


def test_the_servers_routes_give_the_same(tmp_path):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    paths = _run(tmp_path, _lopsided(), symmetry=REORDERED, precision="float32")
    cfg = ServerConfig(data_root=tmp_path)
    client = TestClient(create_app(cfg))
    for route, answer in (("settings", cons.view_settings(cfg, SLUG)),
                          ("meta", cons.consistency_meta(_view(tmp_path), None, None))):
        served = client.get(f"/api/consistency/{SLUG}/{route}").json()
        # JSON has no NaN (the r of a plane with nothing measured): null there.
        assert served == json.loads(json.dumps(cons._finite(answer))), route
    assert served["settings"]["note"] == _unknown(paths)
    written = load_delta_pdf(client.post(f"/api/consistency/{SLUG}/save").json()["path"])
    direct = _saved(tmp_path)
    np.testing.assert_array_equal(written.data, direct.data)
    assert written.logs == direct.logs and written.logs["window_note"].endswith(_unknown(paths))


def test_the_view_follows_a_re_run_with_another_trim(tmp_path):
    # The same raw file: only the record's trim tells the two views apart.
    paths = _run(tmp_path, _volume(bright=20.0))
    _same_as_the_run(tmp_path, paths)
    p = PipelineParams(**OFF, edge_trim=2)
    run_pipeline(paths.input, p, proc_dir=tmp_path / "processed", force=True)
    _same_as_the_run(tmp_path, paths)


def test_the_view_follows_a_re_run_with_another_symmetry(tmp_path):
    paths = _run(tmp_path, _lopsided(), symmetry=SIX_MMM)
    shared = load_delta_pdf(paths.delta_pdf).data
    _same_as_the_run(tmp_path, paths)
    run_pipeline(paths.input, PipelineParams(**OFF), proc_dir=tmp_path / "processed", force=True)
    assert not np.array_equal(load_delta_pdf(paths.delta_pdf).data, shared)
    _same_as_the_run(tmp_path, paths)


def test_in_lean_memory_the_view_is_the_same(tmp_path):
    """The browser's policy."""
    paths = _run(tmp_path, _lopsided(), symmetry=SIX_MMM)
    run = load_delta_pdf(paths.delta_pdf).data
    with use_policy(RunPolicy(lean_memory=True)):
        view = cons.reconstruction(_view(tmp_path), None, None)["dpdf"].data
    np.testing.assert_array_equal(view, run)
