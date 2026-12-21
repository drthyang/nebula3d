# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The automatic ΔPDF window on a box whose axes the lattice swaps but whose
extents differ (THY-113 P2-A).

A product of one window per axis has the lattice's symmetry only where the
axes an operation maps onto each other reach equally far.  A tetragonal or
cubic box cropped unequally got that window from ``window_shape="auto"``, and
a ΔPDF without the crystal's symmetry.  ``"auto"`` now takes the ellipsoid
there (the owner's decision of 2026-12-12), and says why in the ΔPDF's
record; ``"separable"`` keeps the old window.

The known answer: the ΔPDF of an I(Q) summed over the lattice's point group,
on the grid's own integer indices, is invariant under that group to
round-off.  It is compared with itself at every point whose image is a grid
point too: on an unequal box the axes have different real-space steps.
Synthetic data only.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis import delta_pdf as dpdf_mod
from nebula3d.analysis.delta_pdf import (
    _apodization_window,
    _lattice_point_group,
    compute_delta_pdf,
    invert_delta_pdf,
)
from nebula3d.core import HKLVolume
from nebula3d.io.delta_pdf_file import load_delta_pdf
from nebula3d.pipeline import DeltaPdfParams, PipelineParams, resume_plan, run_pipeline
from nebula3d.utils import ub_from_lattice

TETRAGONAL = (4.0, 4.0, 6.0, 90.0, 90.0, 90.0)   # 4/mmm, c unique
CUBIC = (4.0, 4.0, 4.0, 90.0, 90.0, 90.0)        # m-3m
ORTHORHOMBIC = (4.0, 4.5, 6.0, 90.0, 90.0, 90.0)  # mmm: no axes swap
HEXAGONAL = (4.0, 4.0, 6.0, 90.0, 90.0, 120.0)   # 6/mmm: the 6-fold mixes H and K
STEP = 0.25
N = 65  # ±8 r.l.u.


def _symmetric_volume(cell, n=N, step=STEP):
    """An I(Q) summed over the lattice's point group on the grid's integer
    indices: cosines whose correlations lie at lattice vectors and between,
    on a smooth pedestal in |Q|.  Symmetric to round-off."""
    ub = ub_from_lattice(*cell)
    ops = _lattice_point_group(ub)
    i = np.arange(n) - n // 2
    idx = np.stack(np.meshgrid(i, i, i, indexing="ij"))
    data = np.zeros(idx.shape[1:])
    for r in ops:
        m = np.tensordot(r.astype(np.float64), idx.astype(np.float64), axes=1) * step
        data += (np.cos(2 * np.pi * m[0]) + 0.5 * np.cos(2 * np.pi * (m[0] + 2 * m[1]))
                 + 0.3 * np.cos(2 * np.pi * (m[0] + 0.5 * m[2])))
    hkl = idx * step
    q2 = np.einsum("i...,ij,j...->...", hkl, ub.T @ ub, hkl)
    data += 20.0 * np.exp(-q2 / 30.0)
    ax = i * step
    vol = HKLVolume(data=data, sigma=np.ones_like(data), mask=np.ones(data.shape, bool),
                    h_axis=ax.copy(), k_axis=ax.copy(), l_axis=ax.copy(), ub_matrix=ub)
    return vol, ops


def _asymmetry(dp, ops) -> float:
    """max over the operations of |P(r) − P(R·r)| / max |P|, over the grid points
    whose image is a grid point (the real-space axes differ in step on an
    unequal box).  Every operation is compared at 100 points or more: the
    boxes below have real-space grids that share many points."""
    axes = [np.asarray(a, dtype=np.float64) for a in (dp.x_axis, dp.y_axis, dp.z_axis)]
    d = np.asarray(dp.data, dtype=np.float64)
    grid = np.meshgrid(*axes, indexing="ij")
    worst = 0.0
    for r in ops:
        r = r.astype(np.float64)
        ok = np.ones(d.shape, dtype=bool)
        idx = []
        for i in range(3):
            image = sum(r[i, j] * grid[j] for j in range(3))
            step = axes[i][1] - axes[i][0]
            f = (image - axes[i][0]) / step
            k = np.rint(f)
            ok &= (np.abs(f - k) < 1e-6) & (k >= 0) & (k < axes[i].size)
            idx.append(np.clip(k, 0, axes[i].size - 1).astype(np.intp))
        assert ok.sum() >= 100  # this operation is compared at many points
        worst = max(worst, float(np.abs(d - d[idx[0], idx[1], idx[2]])[ok].max()))
    return worst / float(np.abs(d).max())


@pytest.mark.parametrize("apodization", ["gaussian", "hann"])
@pytest.mark.parametrize(("cell", "crop"), [
    (TETRAGONAL, (4.0, 8.0, 8.0)),    # the issue's case: H short, K long
    (TETRAGONAL, (2.0, 4.0, 8.0)),
    (CUBIC, (4.0, 8.0, 8.0)),
    (CUBIC, (8.0, 8.0, 4.0)),
    (CUBIC, (2.0, 4.0, 8.0)),
])
def test_the_delta_pdf_on_an_unequal_box_obeys_every_operation_of_the_lattice(
        cell, crop, apodization):
    vol, ops = _symmetric_volume(cell)
    dp = compute_delta_pdf(vol, crop_hkl=crop, apodization=apodization)
    assert dp.window_shape == "ellipsoid"
    assert _asymmetry(dp, ops) < 1e-12
    # the separable window breaks it: what "auto" gave before
    sep = compute_delta_pdf(vol, crop_hkl=crop, apodization=apodization,
                            window_shape="separable")
    assert _asymmetry(sep, ops) > 1e-4
    # the note says why, and how to keep the old window
    assert dp.window_note is not None and 'window_shape "separable"' in dp.window_note
    assert "r.l.u." in dp.window_note and sep.window_note is None


def test_the_inverse_divides_out_the_window_that_was_applied():
    vol, _ = _symmetric_volume(TETRAGONAL)
    dp = compute_delta_pdf(vol, crop_hkl=(4.0, 8.0, 8.0), subtract_mean=False)
    back = invert_delta_pdf(dp, deapodize=True)
    keep = np.abs(vol.h_axis) <= 4.0
    data = vol.data[keep]
    assert back.data.shape == data.shape
    # where the ellipsoid's weight is not tiny, the data come back
    w = np.stack(list(dp.window_ellipsoid.planes()))
    inside = w > 1e-3
    assert np.allclose(back.data[inside], data[inside], rtol=1e-6, atol=1e-8)


@pytest.mark.parametrize(("cell", "crop"), [
    (TETRAGONAL, None),             # an equal box
    (TETRAGONAL, (4.0, 4.0, 2.0)),  # only L is short, and the lattice never swaps it
    (CUBIC, None),
    (CUBIC, (3.0, 3.0, 3.0)),
    (ORTHORHOMBIC, (2.0, 4.0, 3.0)),  # unequal, but no operation swaps axes
])
def test_a_box_whose_swapped_axes_reach_equally_far_keeps_the_separable_window(cell, crop):
    vol, _ = _symmetric_volume(cell, n=33)
    auto = compute_delta_pdf(vol, crop_hkl=crop)
    sep = compute_delta_pdf(vol, crop_hkl=crop, window_shape="separable")
    assert auto.window_shape == "separable" and auto.window_note is None
    assert np.array_equal(auto.data, sep.data)


def test_a_hexagonal_box_and_an_explicit_ellipsoid_are_as_before():
    """The 6-fold mixes H and K: the ellipsoid for that reason, with no note;
    an explicit ellipsoid on an unequal box is the one "auto" now takes."""
    vol, _ = _symmetric_volume(HEXAGONAL, n=33)
    auto = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0))
    ell = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), window_shape="ellipsoid")
    assert auto.window_shape == "ellipsoid" and auto.window_note is None
    assert np.array_equal(auto.data, ell.data)
    vol, _ = _symmetric_volume(TETRAGONAL, n=33)
    auto = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0))
    ell = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), window_shape="ellipsoid")
    assert auto.window_note is not None and ell.window_note is None
    assert np.array_equal(auto.data, ell.data)


def test_when_two_extents_are_equal():
    """Equal to within a thousandth of the smaller step, the tolerance the
    transform takes for Q = 0 on its centre bin: rounding is equal, one voxel
    is not, and equal extents with different steps are equal."""
    ub = ub_from_lattice(*TETRAGONAL)
    l_ax = np.linspace(-2.0, 2.0, 17)

    def shape(h, k):
        _, ell = _apodization_window("auto", "gaussian", 0.4, (h, k, l_ax), ub)
        return "separable" if ell is None else "ellipsoid"

    linspace = np.linspace(-4.0, 4.0, 33)
    arange = (np.arange(33) - 16) * 0.25  # the same grid by other arithmetic
    assert shape(linspace, arange) == "separable"
    assert shape(linspace, linspace * (1 + 1e-12)) == "separable"
    assert shape(linspace, np.linspace(-4.25, 4.25, 35)) == "ellipsoid"  # one voxel more
    assert shape(linspace, np.linspace(-4.0, 4.0, 17)) == "separable"   # twice the step


def test_no_window_stays_no_window_on_an_unequal_box():
    """``apodization="none"`` is the box itself: no window to make symmetric."""
    ub = ub_from_lattice(*CUBIC)
    axes = (np.linspace(-2, 2, 17), np.linspace(-4, 4, 33), np.linspace(-4, 4, 33))
    window_axes, ell = _apodization_window("auto", "none", 0.4, axes, ub)
    assert ell is None and all(np.all(w == 1.0) for w in window_axes)


# ---------------------------------------------------------------------------
# the record, and ΔPDFs made before (the ΔPDF's number, THY-121)
# ---------------------------------------------------------------------------
OFF = dict(rings_enabled=False, punch_enabled=False, backfill_enabled=False)


def _raw(tmp_path, cell):
    vol, _ = _symmetric_volume(cell, n=33)
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir(parents=True)
    nebula3d.save(vol, raw, compression=None)
    return raw


def _params(crop, window_shape="auto"):
    return PipelineParams(**OFF, delta_pdf=DeltaPdfParams(crop_hkl=crop,
                                                          window_shape=window_shape))


def _run_as_before(raw, proc, p, monkeypatch):
    """The ΔPDF as the code before P2-A made it: the separable window on
    unequal extents, and the ΔPDF's number then."""
    with monkeypatch.context() as m:
        m.setattr(dpdf_mod, "_unequal_swapped_axes", lambda *a, **k: None)
        m.setitem(stages.STAGE, "pdf", dataclasses.replace(stages.STAGE["pdf"],
                                                           calculation=1))
        return run_pipeline(raw, p, proc_dir=proc)


def test_the_record_says_why_the_ellipsoid_was_taken(tmp_path):
    raw = _raw(tmp_path, TETRAGONAL)
    paths = run_pipeline(raw, _params((2.0, 4.0, 4.0)), proc_dir=tmp_path / "p")
    logs = load_delta_pdf(paths.delta_pdf, read_data=False).logs
    assert logs["window_shape"] == "ellipsoid"
    note = str(logs["window_note"])
    assert "H onto K" in note and 'window_shape "separable"' in note
    # an equal box records no note
    paths = run_pipeline(raw, _params((4.0, 4.0, 4.0)), proc_dir=tmp_path / "q")
    assert "window_note" not in load_delta_pdf(paths.delta_pdf, read_data=False).logs


def test_a_delta_pdf_this_change_moves_is_made_again_with_a_message(tmp_path, monkeypatch):
    raw = _raw(tmp_path, TETRAGONAL)
    proc = tmp_path / "p"
    p = _params((2.0, 4.0, 4.0))
    paths = _run_as_before(raw, proc, p, monkeypatch)
    old = load_delta_pdf(paths.delta_pdf)
    assert old.logs["window_shape"] == "separable" and old.logs["calculation"] == 1
    plan = resume_plan(raw, p, proc_dir=proc)
    assert plan == {"pdf": "the ΔPDF has changed since it was made (calculation 1, now 2)",
                    "pdf_check": plan["pdf_check"]}
    # following it: the ΔPDF a fresh run makes, and nothing stale after
    run_pipeline(raw, p, proc_dir=proc)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    fresh = run_pipeline(raw, p, proc_dir=tmp_path / "fresh")
    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data,
                          load_delta_pdf(fresh.delta_pdf).data)


@pytest.mark.parametrize(("cell", "crop", "window_shape"), [
    (TETRAGONAL, (4.0, 4.0, 2.0), "auto"),        # equal H and K: untouched
    (TETRAGONAL, (2.0, 4.0, 4.0), "separable"),   # asked for the separable window
    (HEXAGONAL, (2.0, 4.0, 4.0), "auto"),         # took the ellipsoid already
    (ORTHORHOMBIC, (2.0, 4.0, 3.0), "auto"),      # no operation swaps its axes
])
def test_a_delta_pdf_this_change_leaves_as_it_was_is_kept(tmp_path, monkeypatch,
                                                          cell, crop, window_shape):
    raw = _raw(tmp_path, cell)
    proc = tmp_path / "p"
    p = _params(crop, window_shape)
    paths = _run_as_before(raw, proc, p, monkeypatch)
    assert load_delta_pdf(paths.delta_pdf, read_data=False).logs["calculation"] == 1
    assert resume_plan(raw, p, proc_dir=proc) == {}
    # and it is what this version makes
    fresh = run_pipeline(raw, p, proc_dir=tmp_path / "fresh")
    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data,
                          load_delta_pdf(fresh.delta_pdf).data)


def test_an_old_delta_pdf_whose_input_cannot_be_read_is_made_again(tmp_path, monkeypatch):
    raw = _raw(tmp_path, TETRAGONAL)
    proc = tmp_path / "p"
    p = _params((4.0, 4.0, 2.0))
    paths = _run_as_before(raw, proc, p, monkeypatch)
    assert pipeline._auto_window_kept(paths.delta_pdf)
    assert not pipeline._auto_window_kept(paths.delta_pdf, tmp_path / "gone.nxs")
