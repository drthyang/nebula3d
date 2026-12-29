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
import gzip
import json
import os
import re
from pathlib import Path

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis import delta_pdf as mod
from nebula3d.analysis.delta_pdf import _apodization_window, compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.io import load_delta_pdf
from nebula3d.pipeline import DeltaPdfParams, PipelineParams, resume_plan, run_pipeline
from nebula3d.symmetry import laue_group, parse_symmetry_ops
from nebula3d.utils import ub_from_lattice

UNEQUAL, EQUAL = (4.0, 2.0, 5.0), (4.0, 4.0, 4.0)
STEP, SIGMA = 0.2, 0.4
NO_CELL = np.eye(3)
TETRAGONAL = laue_group("4/mmm").ops
DECLARED = laue_group("4/mmm").ops_text
OLDER = Path(__file__).parent / "fixtures" / "no_cell_window"
_TURN = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])  # a fourfold turn about L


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


@pytest.mark.parametrize(("laue", "shape", "widths"), [
    ("4/mmm", "auto", (0.521, 0.528, 0.211)),      # were 0.521, 0.528, 0.514
    ("4/mmm", "ellipsoid", (0.560, 0.568, 0.226)),
    ("6/mmm", "auto", (0.560, 0.568, 0.226)),
])
def test_declared_operations_shape_the_window(laue, shape, widths):
    got = compute_delta_pdf(_volume(UNEQUAL), window_shape=shape,
                            symmetry_ops=laue_group(laue).ops)
    assert [_width(got, i) for i in range(3)] == pytest.approx(widths, abs=0.01)
    assert got.window_symmetry.startswith("h,k,l; ")


@pytest.mark.parametrize(("half", "reaches"), [
    (UNEQUAL, (2.0, 2.0, 5.0)), ((4.0, 4.0, 2.0), (4.0, 4.0, 2.0))])
@pytest.mark.parametrize("ops", [TETRAGONAL, [_TURN]])
def test_the_tetragonal_window_cuts_h_and_k_and_leaves_l(ops, half, reaches):
    """A list that is no group (one fourfold turn) is taken as the group it makes."""
    window, ell = _apodization_window("auto", "gaussian", SIGMA, _axes(half), NO_CELL,
                                      symmetry_ops=ops)
    assert ell is None
    for got, axis, reach in zip(window, _axes(half), reaches):
        np.testing.assert_allclose(got, _taper(axis / reach), atol=1e-12)


def test_the_note_names_the_declared_operations_and_not_the_ub():
    note = compute_delta_pdf(_volume(UNEQUAL), symmetry_ops=TETRAGONAL).window_note
    assert "along H at 2 r.l.u. (the box reaches 4)" in note and "along L" not in note
    assert "declared" in note and "UB" not in note and "lattice" not in note


@pytest.mark.parametrize("laue", ["-3m1", "6/mmm"])
def test_operations_that_mix_axes_give_the_ellipsoid_with_their_symmetry(laue):
    ops = laue_group(laue).ops
    _, ell = _apodization_window("auto", "gaussian", SIGMA, _axes(UNEQUAL), NO_CELL,
                                 symmetry_ops=ops)
    for m in ops:
        np.testing.assert_allclose(m.T @ ell.form @ m, ell.form, atol=1e-12)
    reach = np.sqrt(np.diag(np.linalg.inv(ell.form)))
    np.testing.assert_allclose(reach, (2.0, 2.0, 5.0), atol=1e-9)


@pytest.mark.parametrize("laue", ["m-3m", "m-3"])
def test_a_declared_cubic_symmetry_keeps_the_cubic_window(laue, monkeypatch):
    vol = _volume(UNEQUAL)
    got = compute_delta_pdf(vol, symmetry_ops=laue_group(laue).ops)
    before = _before(monkeypatch, lambda: compute_delta_pdf(vol))
    assert np.array_equal(got.data, before.data)


@pytest.mark.parametrize("laue", ["-1", "2/m (b unique)", "2/m (c unique)", "mmm"])
@pytest.mark.parametrize("shape", ["auto", "ellipsoid"])
def test_operations_that_only_turn_axes_round_leave_the_whole_box(shape, laue):
    vol = _volume(UNEQUAL)
    plain, declared = (compute_delta_pdf(vol, window_shape=shape, symmetry_ops=ops)
                       for ops in (None, laue_group(laue).ops))
    assert np.array_equal(plain.data, declared.data)
    assert declared.window_note is None and declared.window_symmetry is None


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
        "the ΔPDF has changed since it was made (calculation 3, now 5)")
    run_pipeline(raw, p, proc_dir=proc)
    assert _logs(paths)["calculation"] == 5 and "window_symmetry" not in _logs(paths)
    _settles(raw, p, proc)


@pytest.mark.parametrize(("half", "symmetry", "pdf"), [
    (EQUAL, "none", {}),
    (EQUAL, "none", {"window_shape": "ellipsoid"}),
    (UNEQUAL, "none", {"crop_hkl": (2.0, 2.0, 2.0)}),
    (UNEQUAL, "none", {"window_shape": "separable"}),
    (UNEQUAL, "none", {"apodization": "none"}),
    (EQUAL, DECLARED, {}),
    (UNEQUAL, laue_group("mmm").ops_text, {}),
    (UNEQUAL, laue_group("m-3m").ops_text, {}),
])
def test_every_older_delta_pdf_without_a_cell_is_made_again_once(
        tmp_path, monkeypatch, half, symmetry, pdf):
    """Whatever its window was: which ones kept theirs is not worked out."""
    raw, p, proc = _raw(tmp_path, half), _params(True, symmetry, **pdf), tmp_path / "p"
    _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=proc))
    assert "calculation 3, now 5" in _reason(raw, p, proc)
    run_pipeline(raw, p, proc_dir=proc)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    _settles(raw, p, proc)


@pytest.mark.parametrize("pdf", [{}, {"window_shape": "ellipsoid"}, {"crop_hkl": (2.0, 2.0, 2.0)}])
def test_an_older_delta_pdf_with_a_cell_is_kept(tmp_path, monkeypatch, pdf):
    raw = _raw(tmp_path, UNEQUAL, ub_from_lattice(4, 4, 6, 90, 90, 90))
    p, proc = _params(**pdf), tmp_path / "p"
    with monkeypatch.context() as m:
        m.setitem(stages.STAGE, "pdf", dataclasses.replace(stages.STAGE["pdf"], calculation=3))
        paths = run_pipeline(raw, p, proc_dir=proc)
    assert _logs(paths)["calculation"] == 3
    assert resume_plan(raw, p, proc_dir=proc) == {}
    _settles(raw, p, proc)


def _record(path, **logs):
    """*path* with these run logs beside its own."""
    with h5py.File(path, "r+") as f:
        have = f["MDHistoWorkspace/experiment0/logs"]
        for name, value in logs.items():
            if name in have:
                del have[name]
            have.create_group(name)["value"] = [value]


@pytest.mark.parametrize("flatten", [True, False])
def test_declaring_operations_or_taking_them_back_makes_it_again(tmp_path, flatten):
    raw, proc = _raw(tmp_path), tmp_path / "p"
    declared, none = _params(flatten, DECLARED), _params(flatten)
    for p, q in ((declared, none), (none, declared)):
        run_pipeline(raw, p, proc_dir=proc)
        assert "pdf" in resume_plan(raw, q, proc_dir=proc)
        paths = run_pipeline(raw, q, proc_dir=proc)
        assert _logs(paths)["calculation"] == 5
        assert ("window_symmetry" in _logs(paths)) == (q is declared)


def _view(root):
    from nebula3d.server import consistency
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.datasets import discover_datasets

    cfg = ServerConfig(data_root=root)
    return consistency.view_input(cfg, discover_datasets(cfg)[0].id)


def _view_data(root):
    from nebula3d.server import consistency

    return consistency.reconstruction(_view(root), None, None)["dpdf"].data


def _older(tmp_path, number):
    """A dataset an earlier version made: a box ±1.5, ±1, ±2 in steps of 0.25,
    no cell, 10 + cos 2π(h + k + l), flattened, 4/mmm declared, not padded;
    its ΔPDF's calculation *number*.  The files are those versions' own."""
    stem = "synthetic_ringremoved_braggpunched_backfilled"
    proc = tmp_path / "processed"
    proc.mkdir()
    (tmp_path / "raw").mkdir()
    for name, end in (("flattened", "flattened"),
                      (f"calculation_{number}_delta_pdf", "delta_pdf")):
        (proc / f"{stem}_{end}.h5").write_bytes(
            gzip.decompress((OLDER / f"{name}.h5.gz").read_bytes()))
    return proc / f"{stem}_delta_pdf.h5"


@pytest.mark.parametrize("number", [2, 3])
def test_the_q_r_view_of_an_earlier_delta_pdf_with_declared_operations(tmp_path, number):
    """In the window those operations give now (that ΔPDF is made again)."""
    path = _older(tmp_path, number)
    assert load_delta_pdf(path).logs["calculation"] == number
    vol = nebula3d.load(next(path.parent.glob("*_flattened.h5")))
    want = compute_delta_pdf(vol, zero_pad=False, symmetry_ops=TETRAGONAL, support=vol.mask).data
    np.testing.assert_allclose(_view_data(tmp_path), want, atol=1e-9 * np.abs(want).max())


def _note(root):
    """The page's note, with what needs the volume."""
    from nebula3d.server import consistency

    return consistency.consistency_meta(_view(root), None, None)["settings"]["note"]


EARLIER = ("This page uses a newer transform than the one that made {name}, "
           "so run the 3D-ΔPDF again.")
DIFFER = "the symmetry operations {name} records differ from those this page uses"
HUGE = "h,k,l; h+" + "9" * 400 + "k,k,l"
WRAPS = "h,k,l; h+4611686018427387904k,k,l"  # a shear, whose fourth power is 1 in 64 bits
DAMAGED = ["h,k,l; damaged", "h+k,k,l", HUGE, WRAPS]


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize("text", DAMAGED)
def test_a_damaged_record_of_the_operations_is_said_in_the_view(tmp_path, text, flatten):
    """The view takes those the run took, and its note says so."""
    raw = _raw(tmp_path)
    p = _params(flatten, DECLARED)
    paths = run_pipeline(raw, p, proc_dir=tmp_path / "processed")
    want = load_delta_pdf(paths.delta_pdf).data
    assert _note(tmp_path) is None and np.array_equal(_view_data(tmp_path), want)
    _record(paths.delta_pdf, window_symmetry=text)
    note = _note(tmp_path)
    assert note == DIFFER.format(name=paths.delta_pdf.name)
    assert _view(tmp_path).settings["source"] == "run"
    assert np.array_equal(_view_data(tmp_path), want)


@pytest.mark.parametrize("value", [0, 1.5, "", ["h,k,l", "h,k,l"]],
                         ids=["zero", "number", "empty", "two texts"])
def test_a_record_of_the_operations_that_is_not_one_text_is_unreadable(tmp_path, value):
    """Also where the run took none: it is out of date, and the page says so."""
    raw, p, proc = _raw(tmp_path), _params(), tmp_path / "processed"
    paths = run_pipeline(raw, p, proc_dir=proc)
    assert _note(tmp_path) is None and resume_plan(raw, p, proc_dir=proc) == {}
    _record(paths.delta_pdf, window_symmetry=value)
    assert _note(tmp_path) == DIFFER.format(name=paths.delta_pdf.name)
    assert "records other symmetry operations than" in resume_plan(raw, p, proc_dir=proc)["pdf"]


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize(("symmetry", "text"), [
    ("none", "h,k,l; k,l,h"), (DECLARED, "h,k,l; k,l,h"), (DECLARED, None)])
def test_a_record_of_other_operations_is_said_and_not_followed(
        tmp_path, symmetry, text, flatten):
    paths = run_pipeline(_raw(tmp_path), _params(flatten, symmetry),
                         proc_dir=tmp_path / "processed")
    want = load_delta_pdf(paths.delta_pdf).data
    _record(paths.delta_pdf, window_symmetry=text or "")
    assert _note(tmp_path) == DIFFER.format(name=paths.delta_pdf.name)
    assert np.array_equal(_view_data(tmp_path), want)


@pytest.mark.parametrize("text", DAMAGED)
def test_a_stage_output_whose_operations_make_no_group_is_taken_without_them(tmp_path, text):
    """By the run, which says so, and by the view."""
    raw, p, proc = _raw(tmp_path), _params(), tmp_path / "processed"
    paths = run_pipeline(raw, p, proc_dir=proc)
    want = load_delta_pdf(paths.delta_pdf).data
    pipeline._write_nebula3d_attrs(paths.flattened, symmetry_ops=text)
    said = []
    run_pipeline(raw, p, proc_dir=proc, stages=("pdf", "pdf_check"), force=True,
                 progress=lambda *a: said.append(str(a)))
    assert sum("ignoring the symmetry" in s and "flattened" in s for s in said) == 1
    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data, want)
    assert np.array_equal(_view_data(tmp_path), want)
    assert "ignoring the symmetry" in _note(tmp_path)


@pytest.mark.parametrize(("text", "why"), [
    ("h+k,k,l", "more than 48"), (DECLARED, "does not map")], ids=["no group", "steps"])
def test_a_raw_input_whose_operations_the_run_ignored_says_why_in_the_view(tmp_path, text, why):
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir()
    axes = [np.linspace(-m, m, n) for m, n in ((2.0, 21), (2.0, 17), (2.0, 21))]
    h, k, l_ax = np.meshgrid(*axes, indexing="ij")
    vol = HKLVolume.from_arrays(10 + np.cos(2 * np.pi * (h + k + l_ax)), *[(-2.0, 2.0)] * 3,
                                sigma=np.ones(h.shape), ub_matrix=NO_CELL)
    nebula3d.save(vol, raw, compression=None)
    pipeline._write_nebula3d_attrs(raw, symmetry_ops=text)
    said = []
    paths = run_pipeline(raw, _params(False, "auto"), proc_dir=tmp_path / "processed",
                         progress=lambda *a: said.append(str(a)))
    note = _note(tmp_path)
    assert note.startswith(f"ignoring the symmetry {raw.name} declares: ") and why in note
    assert any(note in s for s in said)
    assert np.array_equal(_view_data(tmp_path), load_delta_pdf(paths.delta_pdf).data)


def _sheared(a):
    """A twofold axis in a setting whose largest coefficient is a + 1."""
    return f"{a}h+{a + 1}k,-{a - 1}h-{a}k,-l"


#: Groups whose ellipsoid double precision does not hold (a taper of 10⁴³, or
#: NaN), and one that −1 takes out of 64 bits.
TOO_LARGE = [_sheared(10_000), _sheared(2**30), _sheared(10**10), f"-h-{2**63 - 1}k-k,k,-l"]
TOO_LARGE_IDS = ["just above", "2^30", "1e10", "-2^63"]


@pytest.mark.parametrize("half", [UNEQUAL, EQUAL, (1.0, 20.0, 3.0)])
@pytest.mark.parametrize("text", [
    _sheared(9_999), "-h+10000k,k,-l", "-h+100k-5000l,k,l; h-5000l,k-200l,-l",
    "99h-9802k,h-99k,l", "100h-9901k,h-99k,l"],
    ids=["sheared", "twofold", "of four", "fourfold", "sixfold"])
def test_the_window_holds_up_to_the_largest_coefficient_taken(text, half):
    ops = parse_symmetry_ops(text)
    axes = tuple(np.linspace(-m, m, 21) for m in half)
    ell = _apodization_window("ellipsoid", "gaussian", SIGMA, axes, NO_CELL, symmetry_ops=ops)[1]
    weight = np.array(list(ell.planes()))
    assert np.isfinite(ell.form).all() and np.linalg.eigvalsh(ell.form).min() > 0
    assert min(p.min() for p in ell.rho2_planes()) >= 0
    assert weight.min() >= 0 and weight.max() == weight[10, 10, 10] == 1


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize("text", TOO_LARGE, ids=TOO_LARGE_IDS)
def test_operations_too_large_to_shape_the_window_are_ignored_with_the_reason(
        tmp_path, text, flatten):
    raw, proc = _raw(tmp_path), tmp_path / "processed"
    paths = run_pipeline(raw, _params(flatten), proc_dir=proc)
    want = load_delta_pdf(paths.delta_pdf).data
    pipeline._write_nebula3d_attrs(paths.flattened if flatten else raw, symmetry_ops=text)
    said = []
    run_pipeline(raw, _params(flatten, "none" if flatten else "auto"), proc_dir=proc,
                 stages=("pdf", "pdf_check"), force=True,
                 progress=lambda *a: said.append(str(a)))
    assert sum("ignoring the symmetry" in s for s in said) == 1, said
    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data, want)
    assert "window_symmetry" not in _logs(paths)
    assert np.array_equal(_view_data(tmp_path), want)
    note = _note(tmp_path)
    assert note.startswith("ignoring the symmetry ") and "too large" in note
    assert any(note in s for s in said)


@pytest.mark.parametrize("text", TOO_LARGE, ids=TOO_LARGE_IDS)
def test_operations_too_large_given_to_the_transform_are_refused(text):
    axes = tuple(np.linspace(-m, m, 5) for m in UNEQUAL)
    with pytest.raises(ValueError, match="too large to shape the window"):
        _apodization_window("ellipsoid", "gaussian", SIGMA, axes, NO_CELL,
                            symmetry_ops=parse_symmetry_ops(text))


@pytest.mark.parametrize("suffix", [".nxs", ".hkl"])
def test_a_setting_too_large_to_shape_the_window_is_ignored_with_the_reason(tmp_path, suffix):
    raw = (tmp_path / "raw" / "synthetic").with_suffix(suffix)
    raw.parent.mkdir()
    nebula3d.save(_volume(UNEQUAL), raw)
    said, alone = [], {"stages": ("pdf_check",), "force": True}
    p, proc = _params(False, _sheared(10_000)), tmp_path / "p"
    paths = run_pipeline(raw, p, proc_dir=proc, progress=lambda *a: said.append(str(a)))
    assert sum("ignoring the symmetry the run's setting declares" in s for s in said) == 1
    assert "window_symmetry" not in _logs(paths)
    run_pipeline(raw, p, proc_dir=proc, **alone)  # and the check alone agrees


def test_operations_too_large_for_the_window_still_share_the_trim_of_a_file_with_a_cell(tmp_path):
    raw = _raw(tmp_path, EQUAL, ub_from_lattice(4, 4, 4, 90, 90, 90))
    pipeline._write_nebula3d_attrs(raw, symmetry_ops=_sheared(10_000))
    p = dataclasses.replace(_params(False, "auto"), edge_trim=1)
    said = []
    paths = run_pipeline(raw, p, proc_dir=tmp_path / "processed",
                         progress=lambda *a: said.append(str(a)))
    assert not any("ignoring" in s for s in said)
    _record(paths.delta_pdf, source_record="another")
    assert _view(tmp_path).symmetry == "auto"


@pytest.mark.parametrize("trim", [0, 1, None])
@pytest.mark.parametrize("text", DAMAGED)
def test_a_raw_input_whose_operations_were_damaged_since_is_viewed(tmp_path, text, trim):
    """Such a file stops a run; the view of the run made before goes on."""
    raw, proc = _raw(tmp_path), tmp_path / "processed"
    pipeline._write_nebula3d_attrs(raw, symmetry="4/mmm", symmetry_ops=DECLARED)
    p = dataclasses.replace(_params(False, "auto"), edge_trim=trim or 0)
    paths = run_pipeline(raw, p, proc_dir=proc)
    want = load_delta_pdf(paths.delta_pdf).data
    if trim is None:  # the record of the trim is lost too
        with h5py.File(paths.delta_pdf, "r+") as f:
            del f["MDHistoWorkspace/experiment0/logs/edge_trim"]
    pipeline._write_nebula3d_attrs(raw, symmetry_ops=text)
    later = paths.delta_pdf.stat().st_mtime_ns + 1_000_000_000
    os.utime(raw, ns=(later, later))  # two writes can share one tick of the clock
    assert np.array_equal(_view_data(tmp_path), want)
    assert "changed since" in _note(tmp_path)


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize("symmetry", ["none", DECLARED, laue_group("m-3m").ops_text])
def test_the_view_of_an_older_delta_pdf_says_so_and_no_more(
        tmp_path, monkeypatch, symmetry, flatten):
    """It shows this version's, with the run's own operations, which the raw
    file does not declare; whether the window differs is not said."""
    raw, p = _raw(tmp_path), _params(flatten, symmetry)
    paths = _before(monkeypatch, lambda: run_pipeline(raw, p, proc_dir=tmp_path / "processed"))
    fresh = run_pipeline(raw, p, proc_dir=tmp_path / "fresh")
    assert np.array_equal(_view_data(tmp_path), load_delta_pdf(fresh.delta_pdf).data)
    assert _note(tmp_path) == EARLIER.format(name=paths.delta_pdf.name)


def test_saved_band_keeps_the_input_warning_but_not_the_page_rerun_advice(tmp_path):
    from nebula3d.server import consistency

    raw = _raw(tmp_path)
    paths = run_pipeline(raw, _params(False), proc_dir=tmp_path / "processed")
    _record(paths.delta_pdf, calculation=3)
    later = paths.delta_pdf.stat().st_mtime_ns + 1_000_000_000
    os.utime(raw, ns=(later, later))
    changed = f"{raw.name} may have changed since {paths.delta_pdf.name} was made"
    assert _note(tmp_path) == f"{changed}; " + EARLIER.format(name=paths.delta_pdf.name)
    saved = consistency.save_reconstruction(_view(tmp_path), (0, 1), None, tmp_path)
    note = load_delta_pdf(saved, read_data=False).logs["window_note"]
    assert changed in note and "newer transform" not in note


def test_the_view_of_an_older_delta_pdf_whose_raw_input_is_gone_says_both(tmp_path):
    raw, proc = _raw(tmp_path), tmp_path / "processed"
    run_pipeline(raw, _params(), proc_dir=proc)
    paths = run_pipeline(raw, _params(False), proc_dir=proc, stages=("pdf",), force=True)
    _record(paths.delta_pdf, calculation=3)
    raw.unlink()
    note = _note(tmp_path)
    assert "the view falls back to" in note
    assert EARLIER.format(name=paths.delta_pdf.name) in note


def test_the_view_of_an_older_delta_pdf_with_a_cell_says_nothing(tmp_path):
    raw = _raw(tmp_path, UNEQUAL, ub_from_lattice(4, 4, 6, 90, 90, 90))
    paths = run_pipeline(raw, _params(), proc_dir=tmp_path / "processed")
    _record(paths.delta_pdf, calculation=3)
    assert _note(tmp_path) is None


def _declare_quietly(path, text):
    """The file declares *text* now, and nothing else of it says that it changed."""
    before = path.stat()
    pipeline._write_nebula3d_attrs(path, symmetry_ops=text)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


@pytest.mark.parametrize("flatten", [True, False])
@pytest.mark.parametrize("now", ["6/mmm", "mmm", "damaged"])
def test_a_delta_pdf_of_operations_its_input_no_longer_declares_is_out_of_date(
        tmp_path, monkeypatch, now, flatten):
    """Also where the date and the record of the input were kept."""
    raw, proc = _raw(tmp_path), tmp_path / "processed"
    pipeline._write_nebula3d_attrs(raw, symmetry="4/mmm", symmetry_ops=DECLARED)
    p = _params(flatten, "auto")
    paths = run_pipeline(raw, p, proc_dir=proc)
    if not flatten:  # a raw input's is made again at every run: 0.0 against 0
        monkeypatch.setattr(pipeline, "_pdf_staleness", lambda *a, **k: None)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    text = now if now == "damaged" else laue_group(now).ops_text
    if flatten:
        _declare_quietly(paths.flattened, text)
    else:
        _declare_quietly(raw, text)
        monkeypatch.setattr(pipeline, "stage_staleness", lambda *a, **k: None)
    why = resume_plan(raw, p, proc_dir=proc)["pdf"]
    assert "records other symmetry operations than" in why and "declare" not in why
    plan = resume_plan(raw, p, proc_dir=proc, stages=("pdf_check",), force=True)
    assert any(r.startswith(pipeline.INPUT_OUT_OF_DATE) for r in plan.values())
    if flatten:
        run_pipeline(raw, p, proc_dir=proc)
        assert np.array_equal(_view_data(tmp_path), load_delta_pdf(paths.delta_pdf).data)
        assert resume_plan(raw, p, proc_dir=proc) == {}


@pytest.mark.parametrize("symmetry", ["none", DECLARED])
@pytest.mark.parametrize("text", DAMAGED)
def test_an_unreadable_record_of_the_operations_is_out_of_date(tmp_path, text, symmetry):
    raw, p, proc = _raw(tmp_path), _params(True, symmetry), tmp_path / "p"
    paths = run_pipeline(raw, p, proc_dir=proc)
    _record(paths.delta_pdf, window_symmetry=text)
    assert "records other symmetry operations than" in resume_plan(raw, p, proc_dir=proc)["pdf"]


def test_a_delta_pdf_that_took_no_operations_is_viewed_without_any(tmp_path):
    """The raw file declares some that the run was told to leave out, and the
    record of its settings no longer tells."""
    raw = _raw(tmp_path)
    pipeline._write_nebula3d_attrs(raw, symmetry="4/mmm", symmetry_ops=DECLARED)
    paths = run_pipeline(raw, _params(False, "none"), proc_dir=tmp_path / "processed")
    _record(paths.delta_pdf, source_record="another")
    assert np.array_equal(_view_data(tmp_path), load_delta_pdf(paths.delta_pdf).data)


def test_two_records_of_one_input_are_two_views(tmp_path):
    """The view's cache tells them apart (the operations of a run whose
    settings are not known are those its ΔPDF records)."""
    paths = run_pipeline(_raw(tmp_path), _params(False, DECLARED),
                         proc_dir=tmp_path / "processed")
    _record(paths.delta_pdf, source_record="another")
    first = _view_data(tmp_path)
    _record(paths.delta_pdf, window_symmetry=laue_group("m-3m").ops_text)
    assert not np.array_equal(_view_data(tmp_path), first)


@pytest.mark.parametrize("flatten", [True, False])
def test_the_check_run_alone_is_the_one_run_with_the_delta_pdf(tmp_path, flatten):
    raw, p, proc = _raw(tmp_path), _params(flatten, DECLARED), tmp_path / "p"
    paths = run_pipeline(raw, p, proc_dir=proc)
    want = json.loads(paths.pdf_check_json.read_text())
    paths.pdf_check_json.unlink()
    run_pipeline(raw, p, proc_dir=proc, stages=("pdf_check",))
    assert json.loads(paths.pdf_check_json.read_text()) == want


@pytest.mark.parametrize("now", ["6/mmm", "none"])
def test_the_check_alone_on_a_text_input_refuses_other_operations(tmp_path, now):
    """A text file has no header to read the box from."""
    raw, proc = tmp_path / "raw" / "synthetic.hkl", tmp_path / "p"
    raw.parent.mkdir()
    nebula3d.save(_volume(UNEQUAL), raw)
    p = _params(False, DECLARED)
    paths = run_pipeline(raw, p, proc_dir=proc)
    want = json.loads(paths.pdf_check_json.read_text())
    alone = {"proc_dir": proc, "stages": ("pdf_check",), "force": True}
    run_pipeline(raw, p, **alone)
    assert json.loads(paths.pdf_check_json.read_text()) == want
    other = "none" if now == "none" else laue_group(now).ops_text
    with pytest.raises(pipeline.StaleInputError, match="other symmetry operations"):
        run_pipeline(raw, _params(False, other), **alone)
    assert json.loads(paths.pdf_check_json.read_text()) == want


def test_the_view_s_record_is_read_once_and_forgotten_with_the_caches(tmp_path, monkeypatch):
    from nebula3d.server import consistency

    run_pipeline(_raw(tmp_path), _params(True, DECLARED), proc_dir=tmp_path / "processed")
    reads = []
    real = consistency.load_delta_pdf
    monkeypatch.setattr(consistency, "load_delta_pdf",
                        lambda *a, **k: reads.append(a) or real(*a, **k))
    consistency.clear_cache()
    _view(tmp_path)
    _view(tmp_path)
    assert len(reads) == 1
    consistency.clear_cache()
    _view(tmp_path)
    assert len(reads) == 2


@pytest.mark.parametrize("symmetry", ["auto", DECLARED])
def test_the_window_takes_only_operations_the_run_used(tmp_path, symmetry):
    """With "auto", operations the raw file declares that do not map its grid
    onto itself are ignored by the run (steps of 0.2 along H, 0.25 along K).
    Given in the settings, they stop it."""
    h, k, l_ax = np.meshgrid(np.linspace(-4, 4, 41), np.linspace(-2, 2, 17),
                             np.linspace(-5, 5, 51), indexing="ij")
    data = 10.0 + np.cos(2 * np.pi * (h + k + l_ax))
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir()
    nebula3d.save(HKLVolume.from_arrays(data, (-4, 4), (-2, 2), (-5, 5),
                                        sigma=np.ones_like(data), ub_matrix=np.eye(3)),
                  raw, compression=None)
    pipeline._write_nebula3d_attrs(raw, symmetry="4/mmm", symmetry_ops=DECLARED)
    logs = []
    for flatten in (True, False):
        p, proc = _params(flatten, symmetry), tmp_path / f"p{flatten:d}"
        if symmetry != "auto":
            with pytest.raises(ValueError):
                run_pipeline(raw, p, proc_dir=proc)
            continue
        logs.append(_logs(run_pipeline(raw, p, proc_dir=proc)))
    assert all("window_symmetry" not in g and "window_note" not in g for g in logs)


@pytest.mark.parametrize("script", ["delta_pdf", "pdf_3d", "explore_delta_pdf",
                                    "delta_pdf_consistency"])
def test_the_examples_read_declared_operations_only_without_a_cell(script):
    source = (Path(__file__).parents[1] / "examples" / f"{script}.py").read_text("utf-8")
    call = " ".join(source[source.index("symmetry_ops="):].split())
    assert re.match(r"symmetry_ops=\(?read_symmetry_ops\(\w+\) "
                    r"if no_cell\(vol\.ub_matrix\) else None", call)


@pytest.mark.parametrize("symmetry", ["none", DECLARED])
@pytest.mark.parametrize("flatten", [True, False])
def test_the_q_r_view_transforms_as_the_run_did(tmp_path, flatten, symmetry):
    raw, proc = _raw(tmp_path), tmp_path / "processed"
    paths = run_pipeline(raw, _params(flatten, symmetry), proc_dir=proc)
    assert np.array_equal(_view_data(tmp_path), load_delta_pdf(paths.delta_pdf).data)
