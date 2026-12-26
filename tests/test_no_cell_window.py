# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The ΔPDF's window on a volume that records no unit cell.

Its UB is the identity, which the window read as a cubic lattice: a box that
reaches unequally far was cut at its shortest side.  Without a cell the only
symmetry is r ≡ −r.

The independent answer: the window written out from its definition, and the
transform as a plain cosine sum over the voxels.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis import delta_pdf as mod
from nebula3d.analysis.delta_pdf import _apodization_window, compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.io import load_delta_pdf
from nebula3d.pipeline import DeltaPdfParams, PipelineParams, resume_plan, run_pipeline
from nebula3d.symmetry import laue_group
from nebula3d.utils import ub_from_lattice

UNEQUAL, EQUAL = (4.0, 2.0, 5.0), (4.0, 4.0, 4.0)
STEP, SIGMA = 0.2, 0.4
NO_CELL = np.eye(3)
TETRAGONAL = laue_group("4/mmm").ops
DECLARED = laue_group("4/mmm").ops_text


def _axes(half):
    return tuple(np.linspace(-m, m, round(2 * m / STEP) + 1) for m in half)


def _volume(half, ub=NO_CELL):
    """10 + cos 2π(h + k + l): one correlation, at a + b + c."""
    h, k, l_ax = np.meshgrid(*_axes(half), indexing="ij")
    data = 10.0 + np.cos(2 * np.pi * (h + k + l_ax))
    return HKLVolume.from_arrays(data, *((-m, m) for m in half),
                                 sigma=np.ones_like(data), ub_matrix=np.array(ub))


def _taper(x):
    """The Gaussian of σ = 0.4 of the reach, shifted to zero at the reach."""
    edge = np.exp(-0.5 / SIGMA**2)
    return np.where(np.abs(x) < 1, (np.exp(-0.5 * (x / SIGMA) ** 2) - edge) / (1 - edge), 0.0)


def _window(half, shape):
    x = np.meshgrid(*(a / m for a, m in zip(_axes(half), half)), indexing="ij")
    if shape == "ellipsoid":
        return _taper(np.sqrt(sum(c * c for c in x)))
    return _taper(x[0]) * _taper(x[1]) * _taper(x[2])


def _width(got, axis):
    """Full width at half height of the peak at a + b + c along *axis*."""
    axes = (got.x_axis, got.y_axis, got.z_axis)
    at = [int(np.argmin(np.abs(a - 1.0))) for a in axes]
    x = axes[axis]
    near = [slice(i, i + 1) for i in at]
    near[axis] = slice(None)
    y = got.data[tuple(near)].ravel()
    top = at[axis] - 2 + int(np.argmax(y[at[axis] - 2:at[axis] + 3]))
    half = y[top] / 2
    hi = next(i for i in range(top, len(y)) if y[i] < half)
    lo = next(i for i in range(top, -1, -1) if y[i] < half)
    return (np.interp(half, [y[hi], y[hi - 1]], [x[hi], x[hi - 1]])
            - np.interp(half, [y[lo], y[lo + 1]], [x[lo], x[lo + 1]]))


@pytest.mark.parametrize("shape", ["auto", "ellipsoid"])
def test_the_transform_is_the_one_of_the_whole_box(shape):
    vol = _volume(UNEQUAL)
    got = compute_delta_pdf(vol, window_shape=shape)
    w = _window(UNEQUAL, shape)
    weighted = w * (vol.data - (w * vol.data).sum() / w.sum())
    h, k, l_ax = np.meshgrid(*_axes(UNEQUAL), indexing="ij")
    axes = (got.x_axis, got.y_axis, got.z_axis)
    near = [int(np.argmin(np.abs(a - 1.0))) for a in axes]
    for step in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 2), (-1, 1, -1), (4, -3, 2)):
        i, j, m = (n + s for n, s in zip(near, step))
        phase = 2 * np.pi * (h * axes[0][i] + k * axes[1][j] + l_ax * axes[2][m])
        want = float((weighted * np.cos(phase)).sum())
        assert got.data[i, j, m] == pytest.approx(want, abs=1e-9 * w.sum())
    assert got.window_note is None and got.window_symmetry is None


@pytest.mark.parametrize(("shape", "widths"), [
    ("auto", (0.275, 0.528, 0.211)),        # were 0.521, 0.528, 0.514
    ("ellipsoid", (0.291, 0.564, 0.226)),   # were 0.560, 0.568, 0.554
])
def test_the_peak_is_as_narrow_as_each_side_of_the_box_allows(shape, widths):
    got = compute_delta_pdf(_volume(UNEQUAL), window_shape=shape)
    assert [_width(got, i) for i in range(3)] == pytest.approx(widths, abs=0.002)


def test_every_plane_inside_the_box_has_weight():
    window, ell = _apodization_window("auto", "gaussian", SIGMA, _axes(UNEQUAL), NO_CELL)
    assert ell is None and [int((w > 0).sum()) for w in window] == [39, 19, 49]
    _, ell = _apodization_window("ellipsoid", "gaussian", SIGMA, _axes(UNEQUAL), NO_CELL)
    np.testing.assert_allclose(ell.form, np.diag([1 / m**2 for m in UNEQUAL]), atol=1e-12)


@pytest.mark.parametrize("shape", ["auto", "ellipsoid"])
def test_a_box_that_reaches_equally_far_keeps_every_bit(shape):
    vol = _volume(EQUAL)
    new = compute_delta_pdf(vol, window_shape=shape)
    declared = compute_delta_pdf(vol, window_shape=shape, symmetry_ops=TETRAGONAL)
    assert np.array_equal(new.data, declared.data)  # the cubic window, as before


@pytest.mark.parametrize("shape", ["auto", "ellipsoid", "separable"])
def test_declared_operations_leave_the_window_as_it_was(shape, monkeypatch):
    vol = _volume(UNEQUAL)
    got = compute_delta_pdf(vol, window_shape=shape, symmetry_ops=TETRAGONAL)
    before = _before(monkeypatch, lambda: compute_delta_pdf(vol, window_shape=shape))
    assert np.array_equal(got.data, before.data) and got.window_note == before.window_note
    assert got.window_symmetry.startswith("h,k,l; ")


@pytest.mark.parametrize("laue", ["-1", "2/m (b unique)", "2/m (c unique)", "mmm"])
@pytest.mark.parametrize("shape", ["auto", "ellipsoid"])
def test_operations_that_only_turn_axes_round_leave_the_whole_box(shape, laue):
    vol = _volume(UNEQUAL)
    plain, declared = (compute_delta_pdf(vol, window_shape=shape, symmetry_ops=ops)
                       for ops in (None, laue_group(laue).ops))
    assert np.array_equal(plain.data, declared.data)
    assert declared.window_note is None and declared.window_symmetry is None


@pytest.mark.parametrize("laue", ["4/m", "4/mmm", "-3m1", "6/mmm", "m-3m"])
def test_operations_that_swap_or_mix_axes_leave_the_window_as_it_was(laue, monkeypatch):
    vol = _volume(UNEQUAL)
    got = compute_delta_pdf(vol, symmetry_ops=laue_group(laue).ops)
    before = _before(monkeypatch, lambda: compute_delta_pdf(vol))
    assert np.array_equal(got.data, before.data) and got.window_symmetry


def test_with_a_cell_declared_operations_are_not_read():
    vol = _volume(UNEQUAL, ub_from_lattice(4, 4, 6, 90, 90, 90))
    plain, declared = (compute_delta_pdf(vol, symmetry_ops=ops)
                       for ops in (None, laue_group("6/mmm").ops))
    assert np.array_equal(plain.data, declared.data)
    assert plain.window_note == declared.window_note and "along H" in plain.window_note
    assert declared.window_symmetry is None


# ---------------------------------------------------------------------------
# ΔPDFs made before: the calculation's number
# ---------------------------------------------------------------------------
OFF = dict(rings_enabled=False, punch_enabled=False, backfill_enabled=False)


def _before(monkeypatch, make):
    """What *make* made with number 3: the identity a cubic lattice, and no
    record of declared operations."""
    write = pipeline.write_delta_pdf_h5
    with monkeypatch.context() as m:
        m.setattr(mod, "no_cell", lambda ub: False)
        m.setattr(mod, "_finish_forward", _in_cells(mod._finish_forward))
        m.setattr(pipeline, "write_delta_pdf_h5", write)
        m.setitem(stages.STAGE, "pdf",
                  dataclasses.replace(stages.STAGE["pdf"], calculation=3))
        return make()


def _in_cells(finish):
    def run(plan, data):
        return finish(dataclasses.replace(plan, real_space_angstrom=False), data)
    return run


def _raw(tmp_path, half=UNEQUAL, ub=NO_CELL):
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir(parents=True)
    nebula3d.save(_volume(half, ub), raw, compression=None)
    return raw


def _params(flatten=True, symmetry="none", **pdf):
    return PipelineParams(**OFF, flatten_enabled=flatten, symmetry=symmetry, edge_trim=0,
                          delta_pdf=DeltaPdfParams(**pdf))


def _logs(paths):
    return load_delta_pdf(paths.delta_pdf, read_data=False).logs


def _reason(raw, p, proc):
    paths = pipeline.pipeline_paths(raw, proc_dir=proc, flatten_enabled=p.flatten_enabled,
                                    rings_enabled=False, punch_enabled=False,
                                    backfill_enabled=False)
    return pipeline._pdf_own_difference(paths.delta_pdf, p, paths.pdf_input)


def _settles(raw, p, proc):
    """The ΔPDF in *proc* is this version's, and the one a fresh run makes.
    (Asked of its calculation alone: one made from the raw input is made again
    at every run for its edge trim, read back as 0.0 and compared with 0.)"""
    assert _reason(raw, p, proc) is None
    fresh = run_pipeline(raw, p, proc_dir=proc.parent / "fresh")
    kept = pipeline.pipeline_paths(raw, proc_dir=proc).delta_pdf
    assert np.array_equal(load_delta_pdf(kept).data, load_delta_pdf(fresh.delta_pdf).data)


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize("shape", ["auto", "ellipsoid"])
def test_a_delta_pdf_this_moves_is_made_again_once(tmp_path, monkeypatch, shape, flatten):
    raw, p, proc = _raw(tmp_path), _params(flatten, window_shape=shape), tmp_path / "p"
    paths = _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=proc))
    assert _logs(paths)["calculation"] == 3
    assert resume_plan(raw, p, proc_dir=proc)["pdf"] == (
        "the ΔPDF has changed since it was made (calculation 3, now 4)")
    run_pipeline(raw, p, proc_dir=proc)
    assert _logs(paths)["calculation"] == 4 and "window_symmetry" not in _logs(paths)
    _settles(raw, p, proc)


@pytest.mark.parametrize(("half", "ub", "pdf"), [
    (EQUAL, NO_CELL, {}),
    (EQUAL, NO_CELL, {"window_shape": "ellipsoid"}),
    (UNEQUAL, NO_CELL, {"crop_hkl": (2.0, 2.0, 2.0)}),
    (UNEQUAL, NO_CELL, {"window_shape": "separable"}),
    (UNEQUAL, NO_CELL, {"apodization": "none"}),
    (UNEQUAL, ub_from_lattice(4, 4, 6, 90, 90, 90), {}),
])
def test_a_delta_pdf_this_leaves_as_it_was_is_kept(tmp_path, monkeypatch, half, ub, pdf):
    raw, p, proc = _raw(tmp_path, half, ub), _params(**pdf), tmp_path / "p"
    if np.array_equal(ub, NO_CELL):
        paths = _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=proc))
    else:
        with monkeypatch.context() as m:
            m.setitem(stages.STAGE, "pdf",
                      dataclasses.replace(stages.STAGE["pdf"], calculation=3))
            paths = run_pipeline(raw, p, proc_dir=proc)
    assert _logs(paths)["calculation"] == 3
    _settles(raw, p, proc)


def test_an_ellipsoid_whose_last_digits_differ_is_made_again():
    same = {m: mod.window_same_as_cubic(_axes((m, m, m)), True) for m in (4.0, 2.2)}
    for m, kept in same.items():
        vol = _volume((m, m, m))
        new, old = (compute_delta_pdf(vol, window_shape="ellipsoid", symmetry_ops=ops)
                    for ops in (None, TETRAGONAL))
        assert not kept or np.array_equal(new.data, old.data)
        np.testing.assert_allclose(new.data, old.data, atol=1e-9 * np.abs(old.data).max())


@pytest.mark.parametrize("flatten", [True, False])
def test_with_declared_operations_the_number_stays(tmp_path, monkeypatch, flatten):
    """Their window is not changed yet, so the ΔPDF records the number that
    made it, and what declared them; a later change needs no second raise."""
    raw, p, proc = _raw(tmp_path), _params(flatten, DECLARED), tmp_path / "p"
    paths = _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=proc))
    old = load_delta_pdf(paths.delta_pdf).data
    # from the raw input the old ΔPDF does not name the setting: made again, once
    assert (_reason(raw, p, proc) is None) == flatten
    run_pipeline(raw, p, proc_dir=proc, force=True)
    logs = _logs(paths)
    assert logs["calculation"] == 3 and logs["window_symmetry"].startswith("h,k,l; ")
    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data, old)
    _settles(raw, p, proc)


def test_a_run_that_declares_mmm_makes_its_old_delta_pdf_again_once(tmp_path, monkeypatch):
    raw, p, proc = _raw(tmp_path), _params(True, laue_group("mmm").ops_text), tmp_path / "p"
    _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=proc))
    assert "calculation 3, now 4" in _reason(raw, p, proc)
    paths = run_pipeline(raw, p, proc_dir=proc)
    assert _logs(paths)["calculation"] == 4 and "window_symmetry" not in _logs(paths)
    _settles(raw, p, proc)


@pytest.mark.parametrize("flatten", [True, False])
def test_declaring_operations_or_taking_them_back_makes_it_again(tmp_path, flatten):
    raw, proc = _raw(tmp_path), tmp_path / "p"
    declared, none = _params(flatten, DECLARED), _params(flatten)
    for p, q, number in ((declared, none, 4), (none, declared, 3)):
        run_pipeline(raw, p, proc_dir=proc)
        assert "pdf" in resume_plan(raw, q, proc_dir=proc)
        paths = run_pipeline(raw, q, proc_dir=proc)
        assert _logs(paths)["calculation"] == number


@pytest.mark.parametrize("symmetry", ["none", DECLARED])
@pytest.mark.parametrize("flatten", [True, False])
def test_the_q_r_view_transforms_as_the_run_did(tmp_path, flatten, symmetry):
    from nebula3d.server import consistency
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.datasets import discover_datasets

    raw, proc = _raw(tmp_path), tmp_path / "processed"
    paths = run_pipeline(raw, _params(flatten, symmetry), proc_dir=proc)
    cfg = ServerConfig(data_root=tmp_path)
    view = consistency.view_input(cfg, discover_datasets(cfg)[0].id)
    got = consistency.reconstruction(view, None, None)["dpdf"]
    assert np.array_equal(got.data, load_delta_pdf(paths.delta_pdf).data)
