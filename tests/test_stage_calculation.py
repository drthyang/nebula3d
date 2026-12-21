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
