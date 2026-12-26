# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The automatic ΔPDF window on a box whose axes the lattice swaps but whose
extents differ (THY-113 P2-A).

A product of one window per axis has the lattice's symmetry only where the
axes an operation maps onto each other reach equally far.  A tetragonal or
cubic box cropped unequally got that window from ``window_shape="auto"``, and
a ΔPDF without the crystal's symmetry.  ``"auto"`` now cuts the taper along
every such axis to the shortest reach of the axes it is mapped onto (the
owner's decision of 2026-12-21, over the ellipsoid of 2026-12-12), and says
why in the ΔPDF's record and its run log; ``"separable"`` keeps the old window.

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
    assert dp.window_shape == "separable"  # cut to the shortest reach, not the ellipsoid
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
    # where the window's weight is not tiny, the data come back
    wh, wk, wl = dp.window_axes
    w = wh[:, None, None] * wk[None, :, None] * wl[None, None, :]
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


def test_a_hexagonal_box_and_the_explicit_windows_are_as_before():
    """The 6-fold mixes H and K: the ellipsoid for that reason, with no note.
    An explicit window on an unequal box is that window over the whole box,
    with no note; "auto" is the separable window cut to the shortest reach,
    which is the separable window of the box cropped to it."""
    vol, _ = _symmetric_volume(HEXAGONAL, n=33)
    auto = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0))
    ell = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), window_shape="ellipsoid")
    assert auto.window_shape == "ellipsoid" and auto.window_note is None
    assert np.array_equal(auto.data, ell.data)
    vol, _ = _symmetric_volume(TETRAGONAL, n=33)
    auto = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0))
    sep = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), window_shape="separable")
    ell = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), window_shape="ellipsoid")
    assert auto.window_note is not None and sep.window_note is None and ell.window_note is None
    assert sep.window_shape == "separable" and ell.window_shape == "ellipsoid"
    assert not np.array_equal(auto.data, sep.data)
    # along K the taper is H's, and zero past |k| = 2
    wh, wk, _ = auto.window_axes
    k = np.asarray(auto.k_axis_c)
    assert np.array_equal(wk[np.abs(k) <= 2.0 + 1e-9], wh) and not wk[np.abs(k) > 2.0 + 1e-9].any()
    assert np.array_equal(sep.window_axes[0], wh)


def test_when_two_extents_are_equal():
    """Equal to within a thousandth of the smaller step, the tolerance the
    transform takes for Q = 0 on its centre bin: rounding is equal, one voxel
    is not, and equal extents with different steps are equal."""
    ub = ub_from_lattice(*TETRAGONAL)
    l_ax = np.linspace(-2.0, 2.0, 17)

    def shape(h, k):
        """"whole" when the window is the separable one over the box, "cut" when not."""
        window, ell = _apodization_window("auto", "gaussian", 0.4, (h, k, l_ax), ub)
        whole, _ = _apodization_window("separable", "gaussian", 0.4, (h, k, l_ax), ub)
        assert ell is None
        same = all(np.array_equal(a, b) for a, b in zip(window, whole))
        return "whole" if same else "cut"

    linspace = np.linspace(-4.0, 4.0, 33)
    arange = (np.arange(33) - 16) * 0.25  # the same grid by other arithmetic
    assert shape(linspace, arange) == "whole"
    assert shape(linspace, linspace * (1 + 1e-12)) == "whole"
    assert shape(linspace, np.linspace(-4.25, 4.25, 35)) == "cut"  # one voxel more
    assert shape(linspace, np.linspace(-4.0, 4.0, 17)) == "whole"   # twice the step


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
        m.setattr(dpdf_mod, "_swap_reaches", lambda *a, **k: {})
        m.setitem(stages.STAGE, "pdf", dataclasses.replace(stages.STAGE["pdf"],
                                                           calculation=1))
        return run_pipeline(raw, p, proc_dir=proc)


def test_the_record_and_the_log_say_why_the_window_was_cut(tmp_path):
    raw = _raw(tmp_path, TETRAGONAL)
    messages = []
    paths = run_pipeline(raw, _params((2.0, 4.0, 4.0)), proc_dir=tmp_path / "p",
                         progress=lambda stage, status, frac, msg: messages.append((stage, msg)))
    logs = load_delta_pdf(paths.delta_pdf, read_data=False).logs
    assert logs["window_shape"] == "separable"
    note = str(logs["window_note"])
    assert "along K at 2 r.l.u. (the box reaches 4)" in note
    assert 'window_shape "separable" keeps' in note
    assert [m for stage, m in messages if stage == "pdf" and note in m]
    # an equal box records no note
    paths = run_pipeline(raw, _params((4.0, 4.0, 4.0)), proc_dir=tmp_path / "q")
    assert "window_note" not in load_delta_pdf(paths.delta_pdf, read_data=False).logs


def _changed_since_1():
    now = stages.STAGE["pdf"].calculation
    return f"the ΔPDF has changed since it was made (calculation 1, now {now})"


def test_a_delta_pdf_this_change_moves_is_made_again_with_a_message(tmp_path, monkeypatch):
    raw = _raw(tmp_path, TETRAGONAL)
    proc = tmp_path / "p"
    p = _params((2.0, 4.0, 4.0))
    paths = _run_as_before(raw, proc, p, monkeypatch)
    old = load_delta_pdf(paths.delta_pdf)
    assert old.logs["window_shape"] == "separable" and old.logs["calculation"] == 1
    plan = resume_plan(raw, p, proc_dir=proc)
    assert plan == {"pdf": _changed_since_1(),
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


def test_a_check_only_run_on_a_raw_input_in_another_folder_keeps_its_old_dpdf(
        tmp_path, monkeypatch):
    """Every cleanup stage off: the ΔPDF is made from the raw input, in the
    raw folder, not beside it.  A run of the check alone reads that ΔPDF, made
    by the number before; the rule left it as it was (an equal box), and the
    run is not refused: the ΔPDF is judged against its own input."""
    raw = _raw(tmp_path, TETRAGONAL)
    proc = tmp_path / "p"
    off = dict(rings_enabled=False, punch_enabled=False, backfill_enabled=False,
               flatten_enabled=False)
    p = PipelineParams(**off, delta_pdf=DeltaPdfParams(crop_hkl=(4.0, 4.0, 2.0)))
    paths = _run_as_before(raw, proc, p, monkeypatch)
    assert load_delta_pdf(paths.delta_pdf, read_data=False).logs["calculation"] == 1
    assert raw.parent != paths.delta_pdf.parent
    plan = pipeline.resume_plan(raw, p, proc_dir=proc, stages=("pdf_check",))
    pipeline.refuse_out_of_date_inputs(plan)  # no StaleInputError
    run_pipeline(raw, p, proc_dir=proc, stages=("pdf_check",))
    # an unequal box is another matter: that one this change moved
    q = PipelineParams(**off, delta_pdf=DeltaPdfParams(crop_hkl=(2.0, 4.0, 4.0)))
    _run_as_before(raw, tmp_path / "q", q, monkeypatch)
    plan = pipeline.resume_plan(raw, q, proc_dir=tmp_path / "q", stages=("pdf_check",))
    with pytest.raises(pipeline.StaleInputError, match="ΔPDF"):
        pipeline.refuse_out_of_date_inputs(plan)


@pytest.mark.parametrize(("cell", "cut"), [
    ((3.82, 3.886, 11.68, 90.0, 90.0, 90.0), True),   # b/a = 1.017: tetragonal to 5 %
    ((5.4, 5.5, 7.7, 90.0, 90.0, 90.0), True),        # b/a = 1.019
    ((5.0, 6.0, 5.0, 90.0, 100.0, 90.0), True),       # monoclinic, a = c: H and L swap
    ((4.0, 4.2, 6.0, 90.0, 90.0, 90.0), False),       # b/a = 1.05: orthorhombic
])
def test_a_nearly_tetragonal_cell_counts_as_tetragonal(cell, cut):
    """The lattice's symmetry is read from the UB to 5 % of its metric, so a
    cell whose b/a is within about 2.5 % of 1 has its window cut as a
    tetragonal one's; the note says so."""
    from nebula3d.analysis.delta_pdf import unequal_axes_window_note

    axes = (np.linspace(-2, 2, 21), np.linspace(-4, 4, 41), np.linspace(-4, 4, 41))
    note = unequal_axes_window_note(axes, ub_from_lattice(*cell))
    assert (note is not None) == cut
    if cut:
        assert "read from the UB, to 5 % of its metric" in note


def test_where_the_coverage_ends_inside_an_unequal_box_the_ellipsoid_is_fitted_to_it():
    """A support whose coverage ends inside the box: "auto" takes the
    ellipsoid fitted to it when the cut separable window would still put
    weight on unmeasured space, as on any box; the note, which speaks of
    the cut separable window, is then not written."""
    vol, ops = _symmetric_volume(TETRAGONAL, n=33)
    h, k, l_ = np.meshgrid(vol.h_axis, vol.k_axis, vol.l_axis, indexing="ij")
    support = (h * h + k * k + l_ * l_) <= 1.6 ** 2
    dp = compute_delta_pdf(vol, crop_hkl=(2.0, 4.0, 4.0), support=support)
    assert dp.window_shape == "ellipsoid" and dp.window_ellipsoid.scale < 1.0
    assert dp.window_note is None
    assert _asymmetry(dp, ops) < 1e-12


def test_a_box_without_q0_inside_keeps_the_whole_separable_window():
    """Q = 0 off the box: no reach to cut to; the window is the whole box's,
    as before (the transform refuses such a grid before its window anyway)."""
    ub = ub_from_lattice(*TETRAGONAL)
    axes = (np.linspace(0.5, 2.5, 11), np.linspace(-4, 4, 41), np.linspace(-2, 2, 21))
    window, ell = _apodization_window("auto", "gaussian", 0.4, axes, ub)
    whole, _ = _apodization_window("separable", "gaussian", 0.4, axes, ub)
    assert ell is None and all(np.array_equal(a, b) for a, b in zip(window, whole))



@pytest.mark.parametrize(("h", "k"), [
    # an even shortest axis: −2 … 1.75 against −3 … 3, step 0.25
    (np.arange(-2.0, 1.75 + 1e-9, 0.25), np.arange(-3.0, 3.0 + 1e-9, 0.25)),
    # different steps: 0.3 on H, 0.25 on K
    (np.arange(-1.8, 1.8 + 1e-9, 0.3), np.arange(-3.0, 3.0 + 1e-9, 0.25)),
])
@pytest.mark.parametrize("kind", ["hann", "gaussian"])
def test_the_cut_taper_is_one_function_of_h_on_every_axis_of_the_set(h, k, kind):
    """Along every axis of the swapped set, the shortest included, the taper
    is the same function of h, even about Q = 0, and zero past the shortest
    reach: whatever the axes' steps, or whether one has an even length."""
    ub = ub_from_lattice(*TETRAGONAL)
    l_ax = np.linspace(-1.0, 1.0, 9)
    (wh, wk, _), ell = _apodization_window("auto", kind, 0.4, (h, k, l_ax), ub)
    assert ell is None
    reach = min(-h[0], h[-1])
    for hv in h:
        j = int(np.argmin(np.abs(k - hv)))
        if abs(k[j] - hv) < 1e-9:  # both grids hold this h
            assert wh[np.argmin(np.abs(h - hv))] == pytest.approx(wk[j], abs=1e-12)
    for w, ax in ((wh, h), (wk, k)):
        assert not w[np.abs(ax) >= reach - 1e-12].any()
        for hv in ax:  # even about Q = 0 where both ±h are on the grid
            j = np.flatnonzero(np.abs(ax + hv) < 1e-9)
            if j.size:
                assert w[np.argmin(np.abs(ax - hv))] == pytest.approx(w[j[0]], abs=1e-12)


def test_an_even_box_that_nothing_cuts_keeps_its_window_bit_for_bit():
    """Even axes that reach equally far: the old window, half a voxel off
    Q = 0 as before (docs/algorithms/delta_pdf.md), untouched."""
    ub = ub_from_lattice(*TETRAGONAL)
    ax = np.arange(-2.0, 1.75 + 1e-9, 0.25)
    axes = (ax, ax.copy(), np.linspace(-1.0, 1.0, 9))
    auto, _ = _apodization_window("auto", "hann", 0.4, axes, ub)
    whole, _ = _apodization_window("separable", "hann", 0.4, axes, ub)
    assert all(np.array_equal(a, b) for a, b in zip(auto, whole))


def test_an_old_ellipsoid_that_the_coverage_forced_is_made_again(tmp_path, monkeypatch):
    """Coverage that ends inside an unequal box: the build before took the
    ellipsoid (the whole box's separable window weighed the open space), this
    one the cut separable window. The ΔPDF moved, so it is made again."""
    vol, _ = _symmetric_volume(TETRAGONAL, n=33)
    vol.mask = np.broadcast_to(np.abs(vol.k_axis)[None, :, None] <= 2.5, vol.shape).copy()
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir(parents=True)
    nebula3d.save(vol, raw, compression=None)
    proc = tmp_path / "p"
    p = _params((2.0, 4.0, 4.0))
    paths = _run_as_before(raw, proc, p, monkeypatch)
    assert load_delta_pdf(paths.delta_pdf, read_data=False).logs["window_shape"] == "ellipsoid"
    plan = resume_plan(raw, p, proc_dir=proc)
    assert plan.get("pdf") == _changed_since_1()
    run_pipeline(raw, p, proc_dir=proc)
    assert load_delta_pdf(paths.delta_pdf, read_data=False).logs["window_shape"] == "separable"
