# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Outputs made by an earlier calculation, or in another precision, are made again (THY-121).

Each stage's record holds the number of the stage's calculation
(:attr:`nebula3d.stages.Stage.calculation`), raised by hand when its results
change; a resumed run reuses an output only when it was made by this number
(none recorded: 1) and in the run's storage precision, and makes again the
stages after one it makes again.

The reproduction: an oblique (hexagonal) volume punched by the code before
pull request 241, whose own-width footprint was diagonal in hkl, then resumed
with today's code.  Before the numbers, every stage was reused and the old
punch kept.  The old code is the old footprint put back for the first run (and
the punch's earlier number, where the stage table has numbers), so the test
runs on a checkout from before the numbers too, and fails there.  Synthetic
data only.
"""

from __future__ import annotations

import dataclasses
import errno
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis import footprint
from nebula3d.core import HKLVolume
from nebula3d.io import mantid_nxs
from nebula3d.io.whole_file import WRITING, whole_file
from nebula3d.pipeline import (
    PipelineParams,
    RingParams,
    SymmetryAverageParams,
    resume_plan,
    run_pipeline,
)
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.utils import ub_from_lattice

HEXAGONAL = (4.5, 4.5, 6.0, 90.0, 90.0, 120.0)
ORTHORHOMBIC = (4.5, 4.2, 6.0, 90.0, 90.0, 90.0)
LATER = ("backfill", "flatten", "pdf", "pdf_check")


def _raw(tmp_path, cell, n=81):
    """Bragg peaks round in Q (σ_Q = 0.08 Å⁻¹, 1000 over a level of 10, unit
    noise) at every node of ±2 r.l.u. on *cell*, as a raw input."""
    ub = ub_from_lattice(*cell)
    ax = np.linspace(-2.0, 2.0, n)
    h, k, l = np.meshgrid(ax, ax, ax, indexing="ij")
    off = np.stack([h - np.round(h), k - np.round(k), l - np.round(l)], axis=-1) @ ub.T
    d = np.sqrt((off * off).sum(axis=-1))
    data = 10.0 + 1000.0 * np.exp(-0.5 * (d / 0.08) ** 2)
    data += np.random.default_rng(1).normal(size=data.shape)
    raw = tmp_path / "raw" / "synthetic.nxs"
    raw.parent.mkdir()
    nebula3d.save(HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2),
                                        sigma=np.ones(data.shape), ub_matrix=ub),
                  raw, compression=None)
    return raw


def _as_before_241(monkeypatch):
    """The punch as the code before pull request 241 made it: the diagonal
    own-width footprint, and, where stages are numbered, the punch's number then."""
    today = footprint.Footprints._own

    def old(self, measured):
        shape = today(self, measured)
        if np.count_nonzero(shape - np.diag(np.diag(shape))) == 0:
            return shape  # a right-angled cell: the same matrix then and now
        # The radii are those the diagonal form had: rᵢ² = 1 / Aᵢᵢ (A_ii = 1/rᵢ² in both forms).
        return np.diag(np.diag(shape))
    monkeypatch.setattr(footprint.Footprints, "_own", old)
    if hasattr(stages.STAGE["punch"], "calculation"):
        monkeypatch.setitem(stages.STAGE, "punch",
                            dataclasses.replace(stages.STAGE["punch"], calculation=1))


def _params(**more):
    return PipelineParams(pdf_check_figure=False, **more)


def _punched_voxels(paths) -> int:
    return int((~np.asarray(nebula3d.load(paths.braggpunched).mask)).sum())


def test_an_oblique_punch_from_before_241_is_made_again_with_the_stages_after_it(
        tmp_path, monkeypatch):
    raw = _raw(tmp_path, HEXAGONAL)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _as_before_241(old)
        paths = run_pipeline(raw, _params(), proc_dir=proc)
        before = _punched_voxels(paths)
    plan = resume_plan(raw, _params(), proc_dir=proc)
    # the punch and every stage after it; the rings were not changed and are reused
    assert set(plan) == {"punch", *LATER}
    assert "rings" not in plan
    assert "calculation 1, now 3" in plan["punch"]
    assert all("made again first" in plan[s] for s in ("backfill", "flatten", "pdf"))
    run_pipeline(raw, _params(), proc_dir=proc)
    assert _punched_voxels(paths) > before  # the hole now reaches between the axes
    assert resume_plan(raw, _params(), proc_dir=proc) == {}


def test_a_right_angled_punch_from_before_241_stays_valid(tmp_path, monkeypatch):
    """On a cell whose reciprocal axes meet at right angles, pull request 241
    moved no bit: the earlier number's punch is kept, read from the file's
    metadata, and nothing is made again."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=41)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _as_before_241(old)
        run_pipeline(raw, _params(), proc_dir=proc)
    assert resume_plan(raw, _params(), proc_dir=proc) == {}


@pytest.mark.parametrize(("first", "then"), [("float64", "float32"), ("float32", "float64")])
def test_an_output_in_another_precision_is_made_again(tmp_path, first, then):
    """A float32 run after a float64 one, and the other way round, makes every
    stage again: their results differ in the last bits."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    run_pipeline(raw, _params(precision=first), proc_dir=proc)
    assert resume_plan(raw, _params(precision=first), proc_dir=proc) == {}
    plan = resume_plan(raw, _params(precision=then), proc_dir=proc)
    assert set(plan) == {"rings", "punch", *LATER}
    assert plan["rings"] == f"it was computed in {first}, and this run computes in {then}"


# ---------------------------------------------------------------------------
# The numbers: each stage's, raised, makes it and the stages after it again
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def made(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("made")
    raw = _raw(tmp, ORTHORHOMBIC, n=33)
    run_pipeline(raw, _params(), proc_dir=tmp / "processed")
    return raw, tmp / "processed"


@pytest.mark.parametrize("stage", ["rings", "punch", "backfill", "flatten", "pdf", "pdf_check"])
def test_a_raised_number_makes_its_stage_and_those_after_it_again(made, monkeypatch, stage):
    raw, proc = made
    assert resume_plan(raw, _params(), proc_dir=proc) == {}
    now = stages.STAGE[stage].calculation
    monkeypatch.setitem(stages.STAGE, stage,
                        dataclasses.replace(stages.STAGE[stage], calculation=now + 1))
    plan = resume_plan(raw, _params(), proc_dir=proc)
    order = [s for s in stages.STAGES if s != "symmetry_average"]
    assert set(plan) == set(order[order.index(stage):])
    name = stages.STAGE[stage].log_name
    assert plan[stage] == (f"the {name} has changed since it was made "
                           f"(calculation {now}, now {now + 1})")


def test_an_output_made_by_a_later_number_is_made_again(made, monkeypatch):
    """Files a later version wrote, read by an earlier one: not its results."""
    raw, proc = made
    now = stages.STAGE["flatten"].calculation
    monkeypatch.setitem(stages.STAGE, "flatten",
                        dataclasses.replace(stages.STAGE["flatten"], calculation=now - 1))
    plan = resume_plan(raw, _params(), proc_dir=proc)
    assert "later version of the flatten" in plan["flatten"]


def test_a_record_without_a_number_was_made_by_the_first(tmp_path):
    """Records written before the numbers name none: they read as 1, so the
    outputs of stages whose number is still 1 stay valid."""
    assert pipeline.recorded_calculation({}) == 1
    assert pipeline.recorded_calculation({"calculation": 3}) == 3
    assert pipeline.recorded_calculation({"calculation": "2"}) == 1
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    paths = run_pipeline(raw, _params(), proc_dir=proc)
    # the ring stage's record as one written before the numbers (no stage reads it
    # after the punch's digest of its own, so only the punch's input changes)
    record = pipeline.read_stage_record(paths.ringremoved)
    assert record is not None and record.pop("calculation") == 1
    stamped = pipeline.stage_record("rings", _params(), raw, pipeline.pipeline_paths(
        raw, proc_dir=proc))
    stamped.pop("calculation")
    assert record == stamped
    plan = resume_plan(raw, _params(), proc_dir=proc)
    assert "rings" not in plan


def test_every_number_is_explained():
    """Every stage's number is a whole number from 1, and every raise is in
    the history, with what it changed."""
    for s in stages.STAGE_TABLE:
        assert isinstance(s.calculation, int) and s.calculation >= 1, s.name
        for n in range(2, s.calculation + 1):
            assert stages.CALCULATION_HISTORY.get((s.name, n), "").strip(), (s.name, n)
    for name, number in stages.PREFLIGHT_CALCULATION.items():
        assert isinstance(number, int) and number >= 1, name
        for n in range(2, number + 1):
            assert stages.CALCULATION_HISTORY.get((name, n), "").strip(), (name, n)
    assert set(stages.CALCULATION_HISTORY) <= {
        (s.name, n) for s in stages.STAGE_TABLE for n in range(2, s.calculation + 1)} | {
        (name, n) for name, number in stages.PREFLIGHT_CALCULATION.items()
        for n in range(2, number + 1)}
    assert not set(stages.PREFLIGHT_CALCULATION) & set(stages.STAGES)
    assert stages.STAGE["punch"].calculation == 3


def test_the_check_keeps_its_number_out_of_its_metrics(made):
    raw, proc = made
    paths = pipeline.pipeline_paths(raw, proc_dir=proc)
    saved = json.loads(paths.pdf_check_json.read_text(encoding="utf-8"))
    assert saved[pipeline.CHECK_CALCULATION_KEY] == stages.STAGE["pdf_check"].calculation
    metrics = pipeline.check_metrics(saved)
    assert pipeline.CHECK_CALCULATION_KEY not in metrics and "pearson_r" in metrics


# ---------------------------------------------------------------------------
# Review round 1: later stages alone, a missing input, the check
# ---------------------------------------------------------------------------
LATER_ONLY = ("backfill", "flatten", "pdf", "pdf_check")


def test_a_run_of_later_stages_on_an_out_of_date_punch_refuses(tmp_path, monkeypatch):
    """Data punched before 241, then a run of the stages after the punch only:
    it would build on the old punch.  The plan names it, and the run refuses,
    naming the stage to run from; it never calls the results current."""
    raw = _raw(tmp_path, HEXAGONAL, n=41)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _as_before_241(old)
        run_pipeline(raw, _params(), proc_dir=proc)
    plan = resume_plan(raw, _params(), proc_dir=proc, stages=LATER_ONLY)
    assert plan["backfill"].startswith(pipeline.INPUT_OUT_OF_DATE)
    assert "run from the Bragg punch" in plan["backfill"]
    assert "calculation 1, now 3" in plan["backfill"]
    with pytest.raises(pipeline.StaleInputError, match="run from the Bragg punch"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=LATER_ONLY)
    # the whole run makes the punch again, and the stages after it
    run_pipeline(raw, _params(), proc_dir=proc)
    assert resume_plan(raw, _params(), proc_dir=proc, stages=LATER_ONLY) == {}


def test_a_dpdf_whose_input_is_gone_is_still_held_to_its_number_and_precision(tmp_path):
    """The ΔPDF of the raw input (every cleanup stage off), the raw file gone:
    what the ΔPDF records of itself is still compared."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    off = dict(rings_enabled=False, punch_enabled=False, backfill_enabled=False,
               flatten_enabled=False)
    paths = run_pipeline(raw, _params(**off), proc_dir=proc)
    raw.rename(tmp_path / "gone.nxs")
    assert resume_plan(raw, _params(**off), proc_dir=proc) == {}
    plan = resume_plan(raw, _params(precision="float32", **off), proc_dir=proc)
    assert plan["pdf"] == "it was computed in float64, and this run computes in float32"
    with h5py.File(paths.delta_pdf, "a") as fh:
        fh["MDHistoWorkspace/experiment0/logs/calculation/value"][...] = (
            stages.STAGE["pdf"].calculation + 1)
    plan = resume_plan(raw, _params(**off), proc_dir=proc)
    assert "later version of the ΔPDF" in plan["pdf"]


def test_a_dpdf_number_that_is_no_number_reads_as_the_first(made, tmp_path):
    raw, proc = made
    paths = pipeline.pipeline_paths(raw, proc_dir=proc)
    copy = tmp_path / "p"
    shutil.copytree(proc, copy)
    dpdf = pipeline.pipeline_paths(raw, proc_dir=copy).delta_pdf
    with h5py.File(dpdf, "a") as fh:
        fh["MDHistoWorkspace/experiment0/logs/calculation/value"][...] = np.inf
    # read as the first number, as one that does not read as a number; no crash
    # (the edit makes the ΔPDF newer than its check, which is made again for that)
    assert resume_plan(raw, _params(), proc_dir=copy, stages=("pdf",)) == {}
    assert paths.delta_pdf.exists()


@pytest.mark.parametrize("damage", ["other number", "unreadable", "older than its ΔPDF"])
def test_a_check_that_is_not_this_versions_is_made_again_and_not_served(tmp_path, damage):
    """The check's JSON made by another number, unreadable, or older than its
    ΔPDF: the plan makes it again, and the server serves no check for it
    (it raised on an unreadable one)."""
    from fastapi.testclient import TestClient

    from nebula3d.server import consistency
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig

    cfg = ServerConfig(data_root=tmp_path)
    cfg.raw_dir.mkdir(parents=True)
    (tmp_path / "x").mkdir()
    raw = _raw(tmp_path / "x", ORTHORHOMBIC, n=33)
    shutil.move(str(raw), cfg.raw_dir / raw.name)
    raw = cfg.raw_dir / raw.name
    paths = run_pipeline(raw, _params(), proc_dir=cfg.processed_dir)
    (ds,) = TestClient(create_app(cfg)).get("/api/datasets").json()
    assert consistency.saved_check(cfg, ds["id"])["has_check"] is True
    check = paths.pdf_check_json
    if damage == "other number":
        saved = json.loads(check.read_text())
        saved[pipeline.CHECK_CALCULATION_KEY] = 7
        check.write_text(json.dumps(saved))
        want = ("it was made by a later version of the consistency check "
                "(calculation 7; this version has 1)")
    elif damage == "unreadable":
        check.write_text("{not json")
        want = "its file cannot be read"
    else:
        t = paths.delta_pdf.stat().st_mtime
        os.utime(check, (t - 60, t - 60))
        want = f"it is older than {paths.delta_pdf.name}"
    assert resume_plan(raw, _params(), proc_dir=cfg.processed_dir) == {"pdf_check": want}
    served = consistency.saved_check(cfg, ds["id"])
    assert served["has_check"] is False and served["metrics"] is None


def _nan_pocket(raw, where):
    """Masked voxels stored as NaN in the raw input *raw*."""
    vol = nebula3d.load(raw)
    vol.mask[where] = False
    vol.data[where] = np.nan
    nebula3d.save(vol, raw, compression=None)


def _backfill_of_number_1(monkeypatch):
    """The backfill as it was: an enclosed masked voxel stored as NaN was no
    hole and no data, and came out marked as measured."""
    today = pipeline.backfill_bragg

    def old(vol, **kwargs):
        return today(dataclasses.replace(vol, mask=vol.mask | ~np.isfinite(vol.data)), **kwargs)
    monkeypatch.setattr(pipeline, "backfill_bragg", old)
    monkeypatch.setitem(stages.STAGE, "backfill",
                        dataclasses.replace(stages.STAGE["backfill"], calculation=1))


@pytest.mark.parametrize("precision", ["float64", "float32"])
@pytest.mark.parametrize("symmetry", [None, "-h,-k,l; h,-k,-l; -h,-k,-l"])
def test_a_backfill_that_left_nan_marked_measured_is_made_again(
        tmp_path, monkeypatch, precision, symmetry):
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    _nan_pocket(raw, (slice(11, 13), slice(19, 21), slice(12, 14)))
    proc = tmp_path / "processed"
    params = _params(precision=precision, symmetry=symmetry)
    with monkeypatch.context() as old:
        _backfill_of_number_1(old)
        paths = run_pipeline(raw, params, proc_dir=proc)
        assert resume_plan(raw, params, proc_dir=proc) == {}
    with h5py.File(paths.backfilled) as f:  # the reader would mask them
        data = f["MDHistoWorkspace/data"]
        assert (~np.isfinite(data["signal"][:]) & (data["mask"][:] == 0)).sum() == 8

    # a run of the later stages alone would read it: refused
    with pytest.raises(pipeline.StaleInputError, match="run from the backfill"):
        run_pipeline(raw, params, proc_dir=proc, stages=("flatten", "pdf", "pdf_check"))
    # the whole run makes it, and what follows, again, and once
    plan = resume_plan(raw, params, proc_dir=proc)
    assert set(plan) == set(LATER)
    assert "calculation 1, now 3" in plan["backfill"]
    run_pipeline(raw, params, proc_dir=proc)
    after = nebula3d.load(paths.backfilled)
    pocket = after.mask[11:13, 19:21, 12:14]
    assert pocket.all() and np.isfinite(after.data[after.mask]).all()
    assert resume_plan(raw, params, proc_dir=proc) == {}


@pytest.mark.parametrize("under", ["the punched peaks", "NaN past the coverage"])
def test_a_backfill_that_left_no_nan_marked_measured_is_kept(tmp_path, monkeypatch, under):
    """Nothing it holds would move: kept, and read by the later stages.  NaN in
    a region left masked is no fault."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    open_edge = (slice(None), slice(None), slice(31, None))
    if under == "NaN past the coverage":
        _nan_pocket(raw, open_edge)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        # the fill itself is today's: there is no enclosed NaN to skip
        old.setitem(stages.STAGE, "backfill",
                    dataclasses.replace(stages.STAGE["backfill"], calculation=1))
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    if under == "NaN past the coverage":
        kept = nebula3d.load(paths.backfilled)
        assert np.isnan(kept.data[open_edge]).any() and not kept.mask[open_edge].any()
    assert resume_plan(raw, _params(), proc_dir=proc) == {}
    assert resume_plan(raw, _params(), proc_dir=proc,
                       stages=("flatten", "pdf", "pdf_check")) == {}


def test_a_backfill_of_nan_the_raw_file_calls_measured_is_made_again(tmp_path, monkeypatch):
    """Number 2 read NaN in an HDF5 file without a mask as measured, and left it so.  The
    punch is read with it masked, and the backfill made again is a fresh run's."""
    vol = nebula3d.load(_raw(tmp_path, ORTHORHOMBIC, n=33))
    pocket = (slice(11, 13), slice(19, 21), slice(12, 14))
    vol.data[pocket] = np.nan
    raw = tmp_path / "no_mask.h5"
    with h5py.File(raw, "w") as f:
        for name in ("data", "sigma", "h_axis", "k_axis", "l_axis", "ub_matrix"):
            f[f"entry/{name}"] = getattr(vol, name)
    proc, today = tmp_path / "processed", nebula3d.load

    def as_number_2_read_it(path, **kwargs):
        out = today(path, **kwargs)
        out.mask |= ~np.isfinite(out.data)
        return out
    with monkeypatch.context() as old:
        old.setattr(nebula3d, "load", as_number_2_read_it)
        old.setitem(stages.STAGE, "backfill",
                    dataclasses.replace(stages.STAGE["backfill"], calculation=2))
        paths = run_pipeline(raw, _params(), proc_dir=proc)
        assert np.isnan(as_number_2_read_it(paths.backfilled).data[pocket]).all()

    with pytest.raises(pipeline.StaleInputError, match="run from the backfill"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=("flatten", "pdf", "pdf_check"))
    assert set(resume_plan(raw, _params(), proc_dir=proc)) == set(LATER)
    run_pipeline(raw, _params(), proc_dir=proc)
    fresh = run_pipeline(raw, _params(), proc_dir=tmp_path / "fresh")
    again, new = nebula3d.load(paths.backfilled), nebula3d.load(fresh.backfilled)
    assert again.mask[pocket].all() and np.isfinite(again.data[pocket]).all()
    np.testing.assert_array_equal(again.data, new.data)
    np.testing.assert_array_equal(again.mask, new.mask)
    assert resume_plan(raw, _params(), proc_dir=proc) == {}


def test_a_backfill_whose_values_do_not_read_is_made_again(tmp_path):
    assert pipeline._backfill_without_nan(tmp_path / "gone.h5") is False
    (tmp_path / "broken.h5").write_bytes(b"not HDF5")
    assert pipeline._backfill_without_nan(tmp_path / "broken.h5") is False


def test_a_right_angled_punch_from_before_050_is_made_again(tmp_path, monkeypatch):
    """Pull request 215 (0.5.0) changed the peak widths a punch records on
    right-angled cells that are not cubic: a punch of number 1 written before
    0.5.0 is made again, though 241 left right-angled punches as they were."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _as_before_241(old)
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    assert resume_plan(raw, _params(), proc_dir=proc) == {}
    with h5py.File(paths.braggpunched, "a") as fh:
        fh["MDHistoWorkspace/nebula3d"].attrs["version"] = "0.4.0"
    plan = resume_plan(raw, _params(), proc_dir=proc)
    assert "calculation 1, now 3" in plan["punch"] and set(plan) == {"punch", *LATER}


@pytest.mark.parametrize("cell", [ORTHORHOMBIC, HEXAGONAL], ids=["orthorhombic", "hexagonal"])
@pytest.mark.parametrize("sense", [1, -1])
def test_a_punch_is_made_again_only_where_its_turn_axis_pointed_the_wrong_way(
        tmp_path, monkeypatch, cell, sense):
    """Number 2 divided the axis by its largest component, sign included (pull
    request 274): a punch whose record holds the axis the right way is kept, the
    other is made again, with the stages after it."""
    raw = _raw(tmp_path, cell, n=41)
    proc = tmp_path / "processed"
    monkeypatch.setitem(pipeline.STAGE, "punch",
                        dataclasses.replace(stages.STAGE["punch"], calculation=2))
    paths = run_pipeline(raw, _params(), proc_dir=proc)
    monkeypatch.undo()
    record = json.loads(paths.bragg_profile_json.read_text())
    # the turn as number 2 recorded it, about ±(0.2, -0.3, 0.9) in Cartesian Q
    n = sense * np.array([0.2, -0.3, 0.9]) / np.linalg.norm([0.2, -0.3, 0.9])
    uvw = nebula3d.load(paths.braggpunched).ub_matrix.T @ n
    record["misorientation"] = {**(record["misorientation"] or {}), "axis": list(n),
                                "axis_uvw": list(uvw / uvw[np.argmax(np.abs(uvw))])}
    paths.bragg_profile_json.write_text(json.dumps(record))
    plan = resume_plan(raw, _params(), proc_dir=proc)
    if sense > 0:
        assert plan == {}
    else:
        assert set(plan) == {"punch", *LATER} and "calculation 2, now 3" in plan["punch"]


@pytest.mark.parametrize("output, where, cut", [
    ("symmetrized", pipeline, "_write_symmetry_average"),
    ("ringremoved", pipeline, "_write_stage_record"),
    ("ringremoved", pipeline, "write_global_ring_diagnostics"),
    ("braggpunched", pipeline, "_write_punched"),
    ("braggpunched", pipeline, "write_bragg_profile_json"),
    ("backfilled", pipeline, "_write_stage_record"),
    ("flattened", pipeline, "_write_flatten_settings"),
    ("delta_pdf", mantid_nxs, "_write_oriented_lattice"),
])
def test_a_run_stopped_while_an_output_is_written_leaves_the_old_one_or_none(
        tmp_path, monkeypatch, output, where, cut):
    """Half of one was taken for whole: a punch without some of its holes (a ΔPDF
    24.7 % off), a ΔPDF without its cell."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    params = _params(rings=RingParams(ring_model="pooled"),
                     symmetry_average_enabled=output == "symmetrized",
                     symmetry_average=SymmetryAverageParams(laue="mmm"))
    paths = run_pipeline(raw, params, proc_dir=proc)
    out = getattr(paths, output)
    real = getattr(where, cut)

    def stop(*args, **kwargs):
        # where every stage calls it: only at this output
        if cut == "_write_stage_record" and args[0].name != out.name:
            return real(*args, **kwargs)
        if cut == "_write_oriented_lattice" and "delta_pdf" not in args[0].file.filename:
            return real(*args, **kwargs)
        raise KeyboardInterrupt
    before = {p: p.read_bytes() for p in proc.iterdir()}  # the side files too
    for there in (True, False):
        if not there:
            out.unlink()
        with monkeypatch.context() as broken:
            broken.setattr(where, cut, stop)
            with pytest.raises(KeyboardInterrupt):
                run_pipeline(raw, params, proc_dir=proc, force=there)
        after = {p: p.read_bytes() for p in proc.iterdir()}
        if there:  # those before it in the run were made again
            kept = [p for p in before if p.name.startswith(out.stem)]
            assert kept and all(after.get(p) == before[p] for p in kept)
        else:
            assert out not in after
        assert not list(proc.glob(f"{WRITING}*"))
    assert resume_plan(raw, params, proc_dir=proc)
    run_pipeline(raw, params, proc_dir=proc)
    assert resume_plan(raw, params, proc_dir=proc) == {}


def test_a_file_and_those_that_belong_to_it_take_their_names_together(tmp_path, monkeypatch):
    out, side = tmp_path / "x.h5", tmp_path / "x.json"
    out.write_text("old")
    side.write_text("old side")
    with whole_file(out, side) as part, whole_file(tmp_path / "y.h5") as other:
        assert part.name == out.name and part.parent != other.parent
        part.write_text("new")
        part.with_name("x.json").write_text("new side")
        part.with_name("._x.json").write_text("macOS's, on exFAT: it moves with its file")
        other.write_text("other")
        assert (out.read_text(), side.read_text()) == ("old", "old side")
    assert (out.read_text(), side.read_text()) == ("new", "new side")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["x.h5", "x.json", "y.h5"]
    with pytest.raises(FileNotFoundError), whole_file(out, side):
        pass  # nothing written: nothing lost
    assert (out.read_text(), side.read_text()) == ("new", "new side")
    with whole_file(out, side) as part:  # one of another kind has no side file
        part.write_text("newest")
    assert out.read_text() == "newest" and not side.exists()
    others = tmp_path / "another run's.json"
    others.write_text("kept")
    side.symlink_to(others)
    with whole_file(out, side, tmp_path / ("n" * 300)) as part:  # nor a name nothing can have
        part.write_text("last")
    assert out.read_text() == "last" and others.read_text() == "kept" and not side.is_symlink()
    others.unlink()
    folder = tmp_path / "folder.json"
    folder.mkdir()
    with pytest.raises(OSError), whole_file(out, folder) as part:  # refused, not written inside it
        part.write_text("x")
        part.with_name(folder.name).write_text("y")
    assert not list(folder.iterdir())
    folder.rmdir()
    # Stopped between the moves: no file with another one's side file, and none half there.
    real = os.replace
    for stop_at in ("x.json", "x.h5"):
        def replace(a, b, stop_at=stop_at):
            if Path(b).name == stop_at:
                raise KeyboardInterrupt
            real(a, b)
        out.write_text("old")
        with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt), whole_file(
                out, side) as part:
            m.setattr(os, "replace", replace)
            m.setattr(os, "rename", replace)
            part.write_text("newer")
            part.with_name("x.json").write_text("newer side")
        assert not out.exists()


@pytest.mark.skipif(sys.platform == "emscripten", reason="Pyodide has no processes")
def test_a_killed_process_leaves_the_old_file_and_its_leavings_go_later(tmp_path):
    out = tmp_path / "x.h5"
    out.write_text("old")
    subprocess.run([sys.executable, "-c", "import os, pathlib, sys\n"
                    "from nebula3d.io.whole_file import whole_file\n"
                    "with whole_file(pathlib.Path(sys.argv[1])) as part:\n"
                    "    part.write_text('half')\n"
                    "    os._exit(9)\n", str(out)], check=False)
    (left,) = tmp_path.glob(f"{WRITING}*")
    with whole_file(out) as part:
        part.write_text("new")
        same = part.stat().st_ino
    assert out.stat().st_ino == same  # moved, not copied: whole at every moment
    assert out.read_text() == "new" and left.exists()  # it may be another writer's
    os.utime(left, (1, 1))
    with whole_file(out) as part:
        part.write_text("newer")
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("links", [True, False], ids=["hard links", "none, as on exFAT"])
def test_a_new_file_never_replaces_one_and_a_link_is_written_through(tmp_path, monkeypatch, links):
    if not links:
        def refuse(*_args):
            raise PermissionError("no hard links here")
        monkeypatch.setattr(os, "link", refuse, raising=False)
    out = tmp_path / "x.h5"
    with pytest.raises(FileExistsError), whole_file(out, new=True) as part:
        part.write_text("mine")
        out.write_text("another program's")
    assert out.read_text() == "another program's"
    link = tmp_path / "link.h5"
    link.symlink_to(out)
    with whole_file(link) as part:
        assert part.name == "link.h5"
        part.write_text("through")
    assert link.is_symlink() and out.read_text() == "through"
    link.unlink()
    link.symlink_to(tmp_path / "gone.h5")
    with pytest.raises(FileExistsError), whole_file(link, new=True) as part:
        part.write_text("nor behind a link that points nowhere")
    link.unlink()
    with whole_file(link, new=True) as part:
        part.write_text("free")
        assert not os.path.lexists(link)  # nothing half there under the name
    assert link.read_text() == "free"


@pytest.mark.parametrize("new", [False, True])
def test_a_name_the_disk_does_not_answer_for_stops_the_output(tmp_path, monkeypatch, new):
    """Codex on #277 and #279: a side file was read as "not written" and left out without a
    message; with *new*, on a drive without hard links, a file already there was replaced."""
    out, side, real = tmp_path / "x.h5", tmp_path / "x.json", Path.lstat

    def lstat(self):
        if self == out if new else self.name == side.name and self.parent != tmp_path:
            raise OSError(errno.EIO, "Input/output error")
        return real(self)
    out.write_text("earlier volume")
    with monkeypatch.context() as m, pytest.raises(OSError, match="Input/output"), whole_file(
            out, *(() if new else (side,)), new=new) as part:
        part.write_text("volume")
        part.with_name(side.name).write_text("record")
        m.setattr(Path, "lstat", lstat)
        m.delattr(os, "link", raising=False)  # the browser has none
    assert out.read_text() == "earlier volume"


def test_a_side_file_with_an_accented_name_is_found_however_the_drive_lists_it(tmp_path,
                                                                              monkeypatch):
    """macOS lists names on exFAT and HFS+ drives with letter and accent apart."""
    real = Path.iterdir
    monkeypatch.setattr(Path, "iterdir", lambda self: (
        p.with_name(unicodedata.normalize("NFD", p.name)) for p in real(self)))
    out, side = tmp_path / "Mößbauer.h5", tmp_path / "Mößbauer.json"
    with whole_file(out, side) as part:
        part.write_text("volume")
        part.with_name(side.name).write_text("record")
    assert side.read_text() == "record"


def test_an_output_linked_to_another_disk_takes_its_side_file(tmp_path, monkeypatch):
    here, there = tmp_path / "here", tmp_path / "there"
    here.mkdir(), there.mkdir()
    (here / "x.h5").symlink_to(there / "big.h5")
    real = os.rename

    def rename(a, b, **kwargs):
        if Path(a).is_relative_to(there) != Path(b).is_relative_to(there):
            raise OSError(errno.EXDEV, "Cross-device link")
        real(a, b, **kwargs)
    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(os, "replace", rename)
    for text in ("first", "second"):
        with whole_file(here / "x.h5", here / "x.json") as part:
            part.write_text(text)
            part.with_name("x.json").write_text(f"of the {text}")
        assert (there / "big.h5").read_text() == text and (here / "x.h5").is_symlink()
        assert (here / "x.json").read_text() == f"of the {text}"


def test_in_lean_memory_the_old_file_goes_first(tmp_path):
    out = tmp_path / "x.h5"
    out.write_text("old")
    with use_policy(RunPolicy(lean_memory=True)), whole_file(out) as part:
        assert not out.exists()
        part.write_text("new")
    assert out.read_text() == "new"


@pytest.mark.parametrize("left", ["no record", "an older punch's record"])
def test_a_half_written_punch_of_an_earlier_version_is_made_again(tmp_path, monkeypatch, left):
    """Number 2 wrote the profile last: a run stopped in the punch left none, or the one from
    the punch before."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        old.setitem(pipeline.STAGE, "punch",
                    dataclasses.replace(stages.STAGE["punch"], calculation=2))
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    record = paths.bragg_profile_json
    if left == "no record":
        record.unlink()
    else:
        before = paths.braggpunched.stat().st_mtime - 10
        os.utime(record, (before, before))
    assert "calculation 2, now 3" in resume_plan(raw, _params(), proc_dir=proc)["punch"]


def test_what_a_punch_s_record_says_of_its_axis(tmp_path):
    punched = tmp_path / "x_braggpunched.h5"
    record = tmp_path / "x_braggpunched_profile.json"
    nebula3d.save(nebula3d.load(_raw(tmp_path, ORTHORHOMBIC, n=9)), punched)
    assert not pipeline._turn_axis_kept(punched)  # no record: half written
    for text, kept in (('{}', True), ('{"misorientation": null}', True),
                       ('{"misorientation": {"axis_uvw": null}}', True),
                       ('{"misorientation": {"axis": [0, 0, -1], "axis_uvw": [0, 0, -1]}}', True),
                       ('{"misorientation": {"axis": [0, 0, -1], "axis_uvw": [0, 0, 1]}}', False),
                       ('{"misorientation": {"axis_uvw": [0, 0, 1]}}', False),
                       ('{"misorientation": {"axis": [0, 0, 1], "axis_uvw": [1%s, 0, 1]}}'
                        % ("0" * 309), False),
                       ('not json', False), ('[]', False)):
        record.write_text(text)
        assert pipeline._turn_axis_kept(punched) is kept, text


# ---------------------------------------------------------------------------
# Review round 2: one rule, from what the run reads and keeps
# ---------------------------------------------------------------------------
@pytest.fixture
def old_punch(tmp_path, monkeypatch):
    """A hexagonal dataset punched before 241 (its punch's number 1), run whole."""
    raw = _raw(tmp_path, HEXAGONAL, n=41)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _as_before_241(old)
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    return raw, proc, paths


def _refused(raw, proc, **kwargs) -> str:
    plan = resume_plan(raw, kwargs.pop("params", _params()), proc_dir=proc, **kwargs)
    (reason,) = [r for r in plan.values() if r.startswith(pipeline.INPUT_OUT_OF_DATE)]
    return reason


@pytest.mark.parametrize("how", [dict(force=True), dict(force_from="backfill")],
                         ids=["forced", "forced from the backfill"])
def test_a_forced_run_of_later_stages_refuses(old_punch, how):  # case a
    raw, proc, _ = old_punch
    assert "run from the Bragg punch" in _refused(raw, proc, stages=LATER_ONLY, **how)
    with pytest.raises(pipeline.StaleInputError, match="run from the Bragg punch"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=LATER_ONLY, **how)


def test_a_run_of_later_stages_with_an_output_missing_refuses(old_punch):  # case b
    raw, proc, paths = old_punch
    paths.backfilled.unlink()
    assert "run from the Bragg punch" in _refused(raw, proc, stages=LATER_ONLY)


def test_the_dpdf_alone_made_from_an_old_punch_refuses(old_punch):  # case c
    """The flatten's own number is current, but it was made from the old punch."""
    raw, proc, paths = old_punch
    p = _params(delta_pdf=pipeline.DeltaPdfParams(gaussian_sigma=0.3))
    reason = _refused(raw, proc, params=p, stages=("pdf", "pdf_check"))
    assert f"made from {paths.braggpunched.name}" in reason
    assert "run from the Bragg punch" in reason


def test_a_tuning_trial_on_an_old_punch_refuses(old_punch, tmp_path):  # case d
    raw, _, paths = old_punch
    trial = tmp_path / "trial"
    reason = _refused(raw, trial, stages=("backfill",), inputs={"punch": paths.braggpunched})
    assert "run from the Bragg punch" in reason


def test_an_output_with_no_record_cannot_be_checked_and_says_so(old_punch):  # case e
    """A stage output that records nothing (an earlier version's, or one put
    there by hand) cannot be checked.  A full run makes it again; a run of
    later stages reads it as it is, as such runs always have, and says in its
    log that it cannot be checked; it does not call it this version's."""
    raw, proc, paths = old_punch
    with h5py.File(paths.braggpunched, "a") as fh:
        del fh["MDHistoWorkspace/nebula3d"].attrs["stage_record"]
    assert resume_plan(raw, _params(), proc_dir=proc)["punch"] == pipeline.NO_RECORD_REASON
    plan = resume_plan(raw, _params(), proc_dir=proc, stages=LATER_ONLY)
    assert not any(r.startswith(pipeline.INPUT_OUT_OF_DATE) for r in plan.values())
    events: list[tuple] = []
    run_pipeline(raw, _params(), proc_dir=proc, stages=LATER_ONLY,
                 progress=lambda *e: events.append(e))
    said = [e[3] for e in events if "cannot be checked" in str(e[3])]
    assert said == [f"{paths.braggpunched.name} records nothing, so which version made it "
                    "cannot be checked: it is read as it is"]


def test_a_processed_volume_given_as_the_input_is_the_input(old_punch, tmp_path):  # case f
    """A flattened volume given as the raw input, every cleanup stage off, in
    float32, the ΔPDF alone: the repeat is not refused for what that file
    records of the run that made it."""
    _, _, paths = old_punch
    raw = tmp_path / "given" / "raw" / "flattened_given.h5"
    raw.parent.mkdir(parents=True)
    shutil.copy(paths.flattened, raw)
    off = _params(precision="float32", rings_enabled=False, punch_enabled=False,
                  backfill_enabled=False, flatten_enabled=False)
    proc = tmp_path / "given" / "processed"
    run_pipeline(raw, off, proc_dir=proc, stages=("pdf", "pdf_check"))
    plan = resume_plan(raw, off, proc_dir=proc, stages=("pdf", "pdf_check"))
    # (the ΔPDF of the raw input is made again on every run: THY-123, "edge trim
    # 1.0, now 1", older than this and left; what matters here is no refusal)
    assert not any(r.startswith(pipeline.INPUT_OUT_OF_DATE) for r in plan.values())
    run_pipeline(raw, off, proc_dir=proc, stages=("pdf", "pdf_check"))  # not refused


def test_following_the_refusal_gives_the_fresh_result(old_punch, tmp_path):
    """Refused, then run from the stage it names, as the page does (every
    stage, from that one forced): the outputs are those of a fresh run, bit
    for bit, and nothing is out of date after."""
    raw, proc, paths = old_punch
    with pytest.raises(pipeline.StaleInputError, match="run from the Bragg punch"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=LATER_ONLY)
    run_pipeline(raw, _params(), proc_dir=proc, force_from="punch")
    fresh = run_pipeline(raw, _params(), proc_dir=tmp_path / "fresh")
    for field in ("braggpunched", "backfilled", "flattened"):
        a, b = nebula3d.load(getattr(paths, field)), nebula3d.load(getattr(fresh, field))
        assert np.array_equal(a.data, b.data) and np.array_equal(a.mask, b.mask), field
    from nebula3d.io import load_delta_pdf

    assert np.array_equal(load_delta_pdf(paths.delta_pdf).data,
                          load_delta_pdf(fresh.delta_pdf).data)
    assert resume_plan(raw, _params(), proc_dir=proc, stages=LATER_ONLY) == {}


# ---------------------------------------------------------------------------
# Pull request 267, review round 1: each output is held to the file it was made from
# ---------------------------------------------------------------------------
POCKET = (slice(11, 13), slice(19, 21), slice(12, 14))


@pytest.fixture
def old_backfill(tmp_path, monkeypatch):
    """NaN under the mask, backfilled by number 1 (left NaN, called measured), run whole."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    _nan_pocket(raw, POCKET)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _backfill_of_number_1(old)
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    return raw, proc, paths


def _dpdf_data(path):
    from nebula3d.io import load_delta_pdf
    return np.array(load_delta_pdf(path).data)


def test_later_stages_after_the_backfill_alone_refuse_the_old_flatten(old_backfill, tmp_path):
    """The backfill repaired by itself, then the ΔPDF by itself: the flatten
    between them was made from the old backfill, which is no longer there."""
    raw, proc, paths = old_backfill
    run_pipeline(raw, _params(), proc_dir=proc, stages=("backfill",))
    reason = _refused(raw, proc, stages=("pdf", "pdf_check"))
    assert f"{paths.backfilled.name} changed since it was made" in reason
    assert "run from the flatten" in reason
    for how in ({}, {"force": True}):
        with pytest.raises(pipeline.StaleInputError, match="run from the flatten"):
            run_pipeline(raw, _params(), proc_dir=proc, stages=("pdf",), **how)
    # followed, it gives a fresh run's ΔPDF, and is quiet after
    run_pipeline(raw, _params(), proc_dir=proc, stages=("flatten", "pdf", "pdf_check"))
    fresh = run_pipeline(raw, _params(), proc_dir=tmp_path / "fresh")
    np.testing.assert_array_equal(_dpdf_data(paths.delta_pdf), _dpdf_data(fresh.delta_pdf))
    for part in (("pdf",), ("pdf_check",), ("pdf", "pdf_check"), LATER_ONLY):
        assert resume_plan(raw, _params(), proc_dir=proc, stages=part) == {}


def test_the_check_alone_refuses_a_dpdf_of_the_old_flatten(old_backfill):
    raw, proc, paths = old_backfill
    run_pipeline(raw, _params(), proc_dir=proc, stages=("backfill", "flatten"))
    reason = _refused(raw, proc, stages=("pdf_check",))
    assert f"{paths.flattened.name} changed since it was made" in reason
    assert "run from the ΔPDF" in reason
    with pytest.raises(pipeline.StaleInputError, match="run from the ΔPDF"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=("pdf_check",), force=True)


def test_the_earliest_output_out_of_date_is_named_and_the_right_file_found(tmp_path):
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc, other = tmp_path / "processed", tmp_path / "other"
    paths = run_pipeline(raw, _params(), proc_dir=proc)
    q_shell = pipeline.BackfillParams(method="q_shell")
    elsewhere = run_pipeline(raw, _params(backfill=q_shell, precision="float32"),
                             proc_dir=other, stages=("rings", "punch", "backfill"))
    # two files of the name: the one it was made from counts, wherever it stands
    assert pipeline._out_of_date_from(paths.flattened, raw, _params(),
                                      inputs={"backfill": elsewhere.backfilled}) == (None, None)
    # an output that recorded nothing of its input cannot be judged
    assert pipeline._made_from(None, paths.backfilled, pdf=False) is None
    # the flatten is not of this backfill, nor the backfill of this punch
    run_pipeline(raw, _params(backfill=q_shell), proc_dir=proc, stages=("backfill",))
    assert "run from the flatten" in _refused(raw, proc, stages=("pdf",))
    run_pipeline(raw, _params(edge_trim=2), proc_dir=proc, stages=("rings", "punch"))
    assert "run from the backfill" in _refused(raw, proc, stages=("pdf",))


def _tuning_run(raw, proc, stage):
    """A tuning run of the dataset *raw*, whose outputs lie in *proc*."""
    from nebula3d.server import tuning
    from nebula3d.server.config import ServerConfig

    cfg = ServerConfig(data_root=raw.parent.parent)
    assert cfg.processed_dir == proc
    return cfg, tuning.new_run(cfg, raw.stem, raw, stage)


def _trial(cfg, run, trial, **kwargs):
    from nebula3d.server import tuning

    _, folder, inputs = tuning.trial_target(cfg, run.id, trial)
    stage, _ = tuning.parse_trial(trial)
    return run_pipeline(run.raw_path, _params(), proc_dir=folder, inputs=inputs,
                        stages=tuning.TRIAL_PIPELINE_STAGES[stage], **kwargs)


def test_a_tuning_run_begun_on_the_old_backfill_refuses_its_next_trials(
        old_backfill, monkeypatch):
    """The chosen flatten lies in the tuning run, the backfill it was made
    from in processed/: the walk finds it through the trial's inputs."""
    from nebula3d.server import tuning

    raw, proc, paths = old_backfill
    with monkeypatch.context() as old:
        _backfill_of_number_1(old)
        cfg, run = _tuning_run(raw, proc, "flatten")
        _trial(cfg, run, "flatten-1", force=True)
        tuning.promote(cfg, run.id, "flatten-1")
    for how in ({}, {"force": True}):
        with pytest.raises(pipeline.StaleInputError, match="run from the backfill"):
            _trial(cfg, run, "pdf-1", **how)
    # processed/ made again: the chosen flatten is still of the old backfill
    run_pipeline(raw, _params(), proc_dir=proc)
    with pytest.raises(pipeline.StaleInputError, match="run from the flatten"):
        _trial(cfg, run, "pdf-2")
    # tried and chosen again, the run goes on, to processed/'s result
    _trial(cfg, run, "flatten-2")
    tuning.promote(cfg, run.id, "flatten-2")
    again = _trial(cfg, run, "pdf-3")
    np.testing.assert_array_equal(_dpdf_data(again.delta_pdf), _dpdf_data(paths.delta_pdf))


PARTS = [("flatten", "pdf", "pdf_check"), ("pdf",), ("pdf_check",), ("pdf", "pdf_check"),
         ("backfill", "flatten"), LATER_ONLY, stages.STAGES]


def _nothing_again(raw, proc, params=None):
    for part in PARTS:
        assert resume_plan(raw, params or _params(), proc_dir=proc, stages=part) == {}, part
    for part in (("pdf",), ("pdf_check",), ("flatten",)):  # forced: nothing to refuse
        run_pipeline(raw, params or _params(), proc_dir=proc, stages=part, force=True)


@pytest.mark.parametrize("off", [{}, {"punch_enabled": False}, {"flatten_enabled": False}])
def test_a_normal_run_is_not_refused_whatever_part_is_asked_for(tmp_path, off):
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    p = _params(**off)
    run_pipeline(raw, p, proc_dir=proc)
    for part in PARTS:
        assert resume_plan(raw, p, proc_dir=proc, stages=part) == {}, part
    # one stage at a time, and one repeated by itself with nothing changed
    single = tmp_path / "single"
    for stage in stages.STAGES:
        run_pipeline(raw, p, proc_dir=single, stages=(stage,))
    if not off:
        run_pipeline(raw, p, proc_dir=single, stages=("backfill",), force=True)
        assert resume_plan(raw, p, proc_dir=single, stages=("pdf",)) == {}
        _nothing_again(raw, proc)


@pytest.mark.parametrize("number", ["this version's", "an earlier backfill's"])
def test_a_copied_folder_is_not_refused(tmp_path, monkeypatch, number):
    """Copied, every file has another date and place (and inode)."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        if number != "this version's":  # nothing in it moved: kept
            old.setitem(stages.STAGE, "backfill",
                        dataclasses.replace(stages.STAGE["backfill"], calculation=1))
        run_pipeline(raw, _params(), proc_dir=proc)
    copy = tmp_path / "elsewhere" / "processed"
    copy.mkdir(parents=True)
    for f in sorted(proc.iterdir()):
        if f.is_file():
            shutil.copyfile(f, copy / f.name)
    now = 1_700_000_000
    order = ("ringremoved", "braggpunched", "backfilled", "flattened", "delta_pdf",
             "pdf_check_json")
    for i, field in enumerate(order):
        f = getattr(pipeline.pipeline_paths(raw, proc_dir=copy), field)
        os.utime(f, (now + i, now + i))
    for part in PARTS:
        assert resume_plan(raw, _params(), proc_dir=copy, stages=part) == {}, part


def test_a_copy_of_outputs_that_record_nothing_is_not_refused(tmp_path):
    """The backfill records nothing, so the flatten knew it by size and date
    only; in a copied folder the date is another, which says nothing."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    paths = run_pipeline(raw, _params(), proc_dir=proc)
    with h5py.File(paths.backfilled, "a") as fh:
        del fh["MDHistoWorkspace/nebula3d"].attrs["stage_record"]
    later = ("flatten", "pdf", "pdf_check")
    run_pipeline(raw, _params(), proc_dir=proc, stages=later, force=True)
    os.utime(paths.backfilled, (1_600_000_000, 1_600_000_000))
    assert resume_plan(raw, _params(), proc_dir=proc, stages=("pdf",)) == {}


def test_a_normal_tuning_run_is_not_refused(tmp_path):
    from nebula3d.server import tuning

    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    proc = tmp_path / "processed"
    run_pipeline(raw, _params(), proc_dir=proc)
    cfg, run = _tuning_run(raw, proc, "punch")
    for stage in ("punch", "backfill", "flatten", "pdf"):
        _trial(cfg, run, f"{stage}-1", force=True)
        _trial(cfg, run, f"{stage}-2")
        tuning.promote(cfg, run.id, f"{stage}-2")
    # one begun later in the chain reads the rest from processed/
    cfg, run = _tuning_run(raw, proc, "flatten")
    _trial(cfg, run, "flatten-1")
    tuning.promote(cfg, run.id, "flatten-1")
    _trial(cfg, run, "pdf-1")


# ---------------------------------------------------------------------------
# The same review: the backfill's values, read once per version of its file
# ---------------------------------------------------------------------------
def _whole_second(path, second=1_700_000_000):
    """Give *path* a date that every file system can put back: Pyodide's
    os.utime cuts a date to the second."""
    os.utime(path, (second, second))
    return path.stat()


def _small_backfill(path, value):
    """An output's signal and mask, one measured voxel holding *value*."""
    data = np.ones((4, 5, 6))
    data[1, 2, 3] = value
    with h5py.File(path, "w") as f:
        g = f.create_group("MDHistoWorkspace/data")
        g.create_dataset("signal", data=data, chunks=(2, 5, 6))
        g.create_dataset("mask", data=np.zeros(data.shape, np.int8), chunks=(2, 5, 6))
    return path


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_infinity_marked_measured_is_the_same_fault(tmp_path, value):
    assert pipeline._backfill_without_nan(_small_backfill(tmp_path / "b.h5", value)) is False
    assert pipeline._backfill_without_nan(_small_backfill(tmp_path / "ok.h5", 2.0)) is True


@pytest.mark.parametrize("replaced", [True, False], ids=["another file", "written in place"])
def test_a_file_changed_at_the_same_path_is_read_again(tmp_path, replaced):
    """Same size, and the date put back: still not the file that was read."""
    path = _small_backfill(tmp_path / "b.h5", 2.0)
    st = _whole_second(path)
    assert pipeline._backfill_without_nan(path) is True
    other = _small_backfill(tmp_path / "other.h5", np.nan)
    assert other.stat().st_size == st.st_size
    if replaced:
        os.replace(other, path)
    else:
        path.write_bytes(other.read_bytes())
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    assert pipeline._backfill_without_nan(path) is False


@pytest.mark.parametrize("name", ["signal", "mask"])
def test_a_backfill_with_a_damaged_part_is_made_again(tmp_path, monkeypatch, name):
    """One compressed chunk that does not read, of the values or of the mask."""
    raw = _raw(tmp_path, ORTHORHOMBIC, n=33)
    _whole_second(raw)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        old.setitem(stages.STAGE, "backfill",
                    dataclasses.replace(stages.STAGE["backfill"], calculation=1))
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    for output in proc.iterdir():  # one date: none is older than its input
        _whole_second(output)
    dates = paths.backfilled.stat()
    keep_date = dict(ns=(dates.st_atime_ns, dates.st_mtime_ns))
    at = f"MDHistoWorkspace/data/{name}"
    with h5py.File(paths.backfilled, "a") as fh:  # compressed, as a run may write it
        values, attrs = fh[at][()], dict(fh[at].attrs)
        del fh[at]
        fh.create_dataset(at, data=values, chunks=(4, 33, 33), compression="gzip")
        fh[at].attrs.update(attrs)
    os.utime(paths.backfilled, **keep_date)
    assert resume_plan(raw, _params(), proc_dir=proc) == {}
    with h5py.File(paths.backfilled, "r") as fh:
        chunk = fh[at].id.get_chunk_info(3)
    damaged = bytearray(paths.backfilled.read_bytes())
    n = min(64, chunk.size)
    damaged[chunk.byte_offset:chunk.byte_offset + n] = b"\xff" * n
    # Put in its place, not written into it: with the date put back, Pyodide
    # cannot tell a file from itself rewritten.
    (tmp_path / "damaged.h5").write_bytes(damaged)
    os.replace(tmp_path / "damaged.h5", paths.backfilled)
    os.utime(paths.backfilled, **keep_date)
    with h5py.File(paths.backfilled, "r") as fh, pytest.raises(OSError):
        fh[at][()]
    assert set(resume_plan(raw, _params(), proc_dir=proc)) == set(LATER)
    run_pipeline(raw, _params(), proc_dir=proc)
    assert resume_plan(raw, _params(), proc_dir=proc) == {}
