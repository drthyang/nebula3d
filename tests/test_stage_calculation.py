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
import json
import os
import shutil

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.analysis import footprint
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PipelineParams, resume_plan, run_pipeline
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
    assert "calculation 1, now 2" in plan["punch"]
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
            assert stages.CALCULATION_HISTORY.get((s.name, n)), (s.name, n)
    assert set(stages.CALCULATION_HISTORY) <= {
        (s.name, n) for s in stages.STAGE_TABLE for n in range(2, s.calculation + 1)}
    assert stages.STAGE["punch"].calculation == 2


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
    assert "calculation 1, now 2" in plan["backfill"]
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
    before = nebula3d.load(paths.backfilled)
    assert int((~np.isfinite(before.data) & before.mask).sum()) == 8

    # a run of the later stages alone would read it: refused
    with pytest.raises(pipeline.StaleInputError, match="run from the backfill"):
        run_pipeline(raw, params, proc_dir=proc, stages=("flatten", "pdf", "pdf_check"))
    # the whole run makes it, and what follows, again, and once
    plan = resume_plan(raw, params, proc_dir=proc)
    assert set(plan) == set(LATER)
    assert "calculation 1, now 2" in plan["backfill"]
    run_pipeline(raw, params, proc_dir=proc)
    after = nebula3d.load(paths.backfilled)
    assert np.isfinite(after.data[after.mask]).all()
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


def test_a_backfill_of_nan_the_raw_file_calls_measured_is_made_again_once(tmp_path, monkeypatch):
    """An HDF5 file without a mask calls its NaN measured, and either number
    leaves it so.  The backfill's file cannot tell that from the fault: it is
    made again, comes out the same, and is then kept."""
    vol = nebula3d.load(_raw(tmp_path, ORTHORHOMBIC, n=33))
    pocket = (slice(11, 13), slice(19, 21), slice(12, 14))
    vol.data[pocket] = np.nan
    raw = tmp_path / "no_mask.h5"
    with h5py.File(raw, "w") as f:
        for name in ("data", "sigma", "h_axis", "k_axis", "l_axis", "ub_matrix"):
            f[f"entry/{name}"] = getattr(vol, name)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        _backfill_of_number_1(old)
        paths = run_pipeline(raw, _params(), proc_dir=proc)
    before = nebula3d.load(paths.backfilled)
    assert np.isnan(before.data[pocket]).all() and before.mask[pocket].all()

    with pytest.raises(pipeline.StaleInputError, match="run from the backfill"):
        run_pipeline(raw, _params(), proc_dir=proc, stages=("flatten", "pdf", "pdf_check"))
    assert set(resume_plan(raw, _params(), proc_dir=proc)) == set(LATER)
    run_pipeline(raw, _params(), proc_dir=proc)
    after = nebula3d.load(paths.backfilled)
    np.testing.assert_array_equal(after.data, before.data)
    np.testing.assert_array_equal(after.sigma, before.sigma)
    np.testing.assert_array_equal(after.mask, before.mask)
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
    assert "calculation 1, now 2" in plan["punch"] and set(plan) == {"punch", *LATER}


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
