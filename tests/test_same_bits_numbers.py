# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The same-bits gate and the stages' calculation numbers (THY-121).

A stage's output may move between the base and the head only when its number
was raised, or a stage before it in the same run moved; its records may differ
in their numbers and in the digests of their inputs.  A stage whose output
moved with its number the same fails the gate, and the report says to raise
it; a number that went down fails too.  The two folders here are written by
the pipeline itself, on a small synthetic volume, with the head's code on one
side and that code changed on the other.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.core import HKLVolume
from nebula3d.io import load_delta_pdf
from nebula3d.pipeline import PipelineParams, run_pipeline
from nebula3d.symmetry import laue_group
from nebula3d.utils import ub_from_lattice
from nebula3d.validation import same_bits


@pytest.fixture(scope="module")
def raw(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("raw")
    ub = ub_from_lattice(4.5, 4.2, 6.0, 90.0, 90.0, 90.0)
    ax = np.linspace(-2.0, 2.0, 33)
    h, k, l = np.meshgrid(ax, ax, ax, indexing="ij")
    off = np.stack([h - np.round(h), k - np.round(k), l - np.round(l)], axis=-1) @ ub.T
    data = 10.0 + 1000.0 * np.exp(-0.5 * (off * off).sum(axis=-1) / 0.08**2)
    data += np.random.default_rng(2).normal(size=data.shape)
    path = tmp / "raw" / "synthetic.nxs"
    path.parent.mkdir()
    nebula3d.save(HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2),
                                        sigma=np.ones(data.shape), ub_matrix=ub),
                  path, compression=None)
    return path


def _run(raw: Path, folder: Path) -> Path:
    run_pipeline(raw, PipelineParams(pdf_check_figure=False), proc_dir=folder / "run")
    return folder


@pytest.fixture(scope="module")
def head(raw, tmp_path_factory) -> Path:
    """The head's outputs, as they are."""
    return _run(raw, tmp_path_factory.mktemp("head"))


def _number(monkeypatch, stage: str, number: int) -> None:
    monkeypatch.setitem(stages.STAGE, stage,
                        dataclasses.replace(stages.STAGE[stage], calculation=number))


def _moved_backfill(monkeypatch) -> None:
    """The backfill changed: its output a little different."""
    real = pipeline.backfill

    def backfill(*args, **kwargs):
        out = real(*args, **kwargs)
        return dataclasses.replace(out, data=out.data + 1e-6)
    monkeypatch.setattr(pipeline, "backfill", backfill)


def test_the_same_code_on_both_sides_is_identical(raw, head, tmp_path):
    found = same_bits.compare(_run(raw, tmp_path), head)
    assert found.verdict == "identical" and not found.declared and not found.numbers
    assert found.identical and "IDENTICAL" in found.report()


def test_a_base_from_before_the_numbers_against_the_head(raw, head, tmp_path, monkeypatch):
    """The base of the pull request that brought the numbers: its records hold
    none, its ΔPDF neither a number nor a precision log, its check JSON no
    number; the head's punch is 2.  The computed values are the same: the
    records' differences are declared, the verdict identical."""
    stage_record = pipeline.stage_record

    def old_record(*args, **kwargs):
        record = stage_record(*args, **kwargs)
        record.pop("calculation")
        return record
    save = pipeline.save_delta_pdf

    def old_save(*args, logs=None, **kwargs):
        logs = {k: v for k, v in (logs or {}).items() if k not in ("calculation", "precision")}
        return save(*args, logs=logs, **kwargs)

    def old_check(metrics, paths):
        paths.pdf_check_json.parent.mkdir(parents=True, exist_ok=True)
        paths.pdf_check_json.write_text(json.dumps(metrics, indent=2))
    monkeypatch.setattr(pipeline, "stage_record", old_record)
    monkeypatch.setattr(pipeline, "save_delta_pdf", old_save)
    monkeypatch.setattr(pipeline, "write_check_stage", old_check)
    base = _run(raw, tmp_path)
    monkeypatch.undo()
    found = same_bits.compare(base, head)
    assert found.verdict == "declared", found.report()
    assert found.exit_code == 0 and not found.identical
    assert "DECLARED" in found.report() and "IDENTICAL" not in found.report()
    # every number raised since the numbers came in (the punch's for 241, the ΔPDF's for P2-A,
    # the backfill's for masked NaN)
    assert found.numbers == {s.name: (1, s.calculation)
                             for s in stages.STAGE_TABLE if s.calculation > 1}
    assert set(found.numbers) >= {"punch", "pdf", "backfill"}
    assert found.declared and all(same_bits._is_record_field(d) for d in found.declared)


def test_a_raised_number_alone_declares_its_records(raw, head, tmp_path, monkeypatch):
    """A number raised where the stage's output did not move (this data does not
    reach the change): its records differ, the computed values do not."""
    now = stages.STAGE["backfill"].calculation
    _number(monkeypatch, "backfill", now + 1)
    found = same_bits.compare(head, _run(raw, tmp_path))
    assert found.verdict == "declared", found.report()
    assert found.numbers == {"backfill": (now, now + 1)}
    assert found.declared and all(same_bits._is_record_field(d) for d in found.declared)


def test_a_forgotten_number_fails_the_gate(raw, head, tmp_path, monkeypatch):
    """The backfill's output moved and its number did not: its differences
    count, the report says to raise it; the stages after it moved because
    their input did, and are declared."""
    _moved_backfill(monkeypatch)
    found = same_bits.compare(head, _run(raw, tmp_path))
    assert found.verdict == "different"
    assert [place for place, _ in found.forgotten] == ["run/backfill (backfill)"]
    assert all("_backfilled.h5" in d.file for d in found.differences), found.report()
    assert any("_flattened.h5" in d.file for d in found.declared)
    assert any("_delta_pdf.h5" in d.file for d in found.declared)
    assert "its calculation number did not" in found.report()


def test_a_raised_number_declares_its_moved_output(raw, head, tmp_path, monkeypatch):
    _moved_backfill(monkeypatch)
    now = stages.STAGE["backfill"].calculation
    _number(monkeypatch, "backfill", now + 1)
    found = same_bits.compare(head, _run(raw, tmp_path))
    assert found.verdict == "declared", found.report()
    assert found.numbers == {"backfill": (now, now + 1)} and not found.forgotten
    # the stages after it moved with it: declared, their own numbers not checked
    assert any("flatten" in place for place in found.unchecked), found.report()
    assert "not checked:" in found.report()
    assert any(d.where == "/MDHistoWorkspace/data/signal" and "_backfilled.h5" in d.file
               for d in found.declared)


def test_a_number_that_went_down_fails_the_gate(raw, head, tmp_path, monkeypatch):
    _number(monkeypatch, "flatten", 3)
    found = same_bits.compare(_run(raw, tmp_path), head)
    assert found.verdict == "different"
    assert any("calculation number went down" in d.what and "3 in A, 1 in B" in d.detail
               for d in found.differences), found.report()


def test_a_record_that_differs_beyond_its_number_counts(raw, head, tmp_path):
    """Another setting in a stage record is no number's to explain."""
    base = _run(raw, tmp_path)
    target = next((base / "run").glob("*_braggpunched.h5"))
    with h5py.File(target, "a") as fh:
        group = fh["MDHistoWorkspace/nebula3d"]
        record = json.loads(group.attrs["stage_record"])
        record["symmetry"] = "x,y,z"
        group.attrs["stage_record"] = json.dumps(record, sort_keys=True)
    found = same_bits.compare(base, head)
    assert found.verdict == "different"
    assert any(d.where.endswith("@stage_record") and "_braggpunched.h5" in d.file
               for d in found.differences)


def _window_log(folder: Path, value: str | None) -> None:
    """Write *value* as the ΔPDF's log of its window's operations, or drop it."""
    path = next((folder / "run").glob("*_delta_pdf.h5"))
    with h5py.File(path, "r+") as fh:
        logs = fh["MDHistoWorkspace/experiment0/logs"]
        if "window_symmetry" in logs:
            del logs["window_symmetry"]
        if value is not None:
            logs.create_group("window_symmetry")["value"] = [value]


FOURFOLD = laue_group("4/mmm").ops_text


@pytest.fixture(scope="module")
def without_cell(tmp_path_factory) -> Path:
    """A run on a volume without a cell that declares 4/mmm, on a box of equal
    axes: a base that did not record the operations made the same ΔPDF."""
    tmp = tmp_path_factory.mktemp("without_cell")
    data = 10.0 + np.random.default_rng(4).normal(size=(17, 17, 17))
    path = tmp / "raw" / "synthetic.nxs"
    path.parent.mkdir()
    nebula3d.save(HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2),
                                        ub_matrix=np.eye(3)), path)
    pipeline._write_nebula3d_attrs(path, symmetry="4/mmm", symmetry_ops=FOURFOLD)
    run_pipeline(path, PipelineParams(rings_enabled=False, punch_enabled=False,
                                      backfill_enabled=False, pdf_check_figure=False),
                 proc_dir=tmp / "run")
    logs = load_delta_pdf(next((tmp / "run").glob("*_delta_pdf.h5"))).logs
    assert set(logs["window_symmetry"].split("; ")) == set(FOURFOLD.split("; "))
    return tmp


def _side(run: Path, folder: Path, log: str | None = "as the run") -> Path:
    shutil.copytree(run / "run", folder / "run")
    if log != "as the run":
        _window_log(folder, log)
    return folder


def test_a_new_record_of_the_window_s_operations_is_declared(without_cell, tmp_path):
    """The ΔPDF that newly records the operations its input declares did not
    move.  One that names others, or no longer names them, did."""
    base = _side(without_cell, tmp_path / "base", None)
    new = _side(without_cell, tmp_path / "new")
    other = _side(without_cell, tmp_path / "other", laue_group("m-3m").ops_text)
    found = same_bits.compare(base, new)
    assert found.verdict == "declared" and not found.forgotten, found.report()
    for a, b in ((new, other), (new, base)):
        found = same_bits.compare(a, b)
        assert found.verdict == "different" and found.forgotten, found.report()


@pytest.mark.parametrize("log", [
    laue_group("m-3m").ops_text, laue_group("4/m").ops_text, "h,k,l", "", "h,k", "h,k,l; h+k,k,l"],
    ids=["more", "fewer", "none that move", "empty", "damaged", "no point group"])
def test_a_new_record_of_other_operations_counts(without_cell, tmp_path, log):
    base = _side(without_cell, tmp_path / "base", None)
    found = same_bits.compare(base, _side(without_cell, tmp_path / "new", log))
    assert found.verdict == "different", found.report()
    assert any("window_symmetry" in d.where for d in found.differences), found.report()


@pytest.mark.parametrize("recorded", [None, "as the run"], ids=["new", "there before"])
def test_the_record_of_the_operations_is_one_plain_value(without_cell, tmp_path, recorded):
    """Anything beside the value counts."""
    base = _side(without_cell, tmp_path / "base", recorded)
    new = _side(without_cell, tmp_path / "new")
    with h5py.File(next((new / "run").glob("*_delta_pdf.h5")), "r+") as fh:
        fh["MDHistoWorkspace/experiment0/logs/window_symmetry"]["extra"] = [FOURFOLD]
    found = same_bits.compare(base, new)
    assert found.verdict == "different", found.report()


@pytest.mark.parametrize("on", ["", "/value"], ids=["log", "value"])
def test_an_attribute_more_on_a_new_record_counts(without_cell, tmp_path, on):
    base, new = _side(without_cell, tmp_path / "base", None), _side(without_cell, tmp_path / "new")
    with h5py.File(next((new / "run").glob("*_delta_pdf.h5")), "r+") as fh:
        fh[f"MDHistoWorkspace/experiment0/logs/window_symmetry{on}"].attrs["extra"] = 1
    found = same_bits.compare(base, new)
    assert found.verdict == "different", found.report()


def _attribute_on_both(base, new):
    for logs in (base, new):
        for on in ("", "/value"):
            logs[f"source_file{on}"].attrs["extra"] = 1
    for on in ("", "/value"):
        new[f"window_symmetry{on}"].attrs["extra"] = 1


@pytest.mark.parametrize("damage", [
    lambda _, new: new["window_symmetry"].pop("value"),
    lambda base, new: (base.pop("source_file"), new.pop("source_file")),
    _attribute_on_both], ids=["no value", "no source_file", "attributes on both sides"])
def test_a_new_record_in_a_damaged_file_counts(without_cell, tmp_path, damage):
    base, new = _side(without_cell, tmp_path / "base", None), _side(without_cell, tmp_path / "new")
    files = [h5py.File(next((side / "run").glob("*_delta_pdf.h5")), "r+") for side in (base, new)]
    damage(*(f["MDHistoWorkspace/experiment0/logs"] for f in files))
    for f in files:
        f.close()
    found = same_bits.compare(base, new)
    assert found.verdict == "different", found.report()


def test_a_new_record_without_its_input_beside_it_counts(without_cell, tmp_path):
    """Nothing to hold it to."""
    sides = [_side(without_cell, tmp_path / name, log)
             for name, log in (("base", None), ("new", "as the run"))]
    for side in sides:
        next((side / "run").glob("*_flattened.h5")).unlink()
    found = same_bits.compare(*sides)
    assert found.verdict == "different", found.report()
    assert [d.where for d in found.differences if "window_symmetry" not in d.where] == []


def test_a_new_record_on_a_volume_with_a_cell_counts(raw, head, tmp_path):
    """Its window takes the lattice's operations, and records none."""
    new = _side(head, tmp_path / "new")
    target = next((new / "run").glob("*_flattened.h5"))
    pipeline._write_nebula3d_attrs(target, symmetry_ops=FOURFOLD)
    base = _side(new, tmp_path / "base")
    _window_log(new, FOURFOLD)
    found = same_bits.compare(base, new)
    assert found.verdict == "different", found.report()


def test_each_file_of_a_run_is_its_stages():
    ends = same_bits._stage_suffixes()
    assert same_bits._stage_of("run/x_ringremoved.h5", ends) == ("run", "rings")
    assert same_bits._stage_of("run/x_ringremoved_braggpunched.h5", ends) == ("run", "punch")
    assert same_bits._stage_of("run/x_ringremoved_braggpunched_profile.json", ends) == (
        "run", "punch")
    assert same_bits._stage_of(
        "run/x_ringremoved_braggpunched_backfilled_delta_pdf_consistency.json", ends) == (
        "run", "pdf_check")
    assert same_bits._stage_of("input/raw/x.nxs", ends) is None
    assert same_bits._stage_of("preflight/bragg_sense.json", ends) is None


# ---------------------------------------------------------------------------
# The preflight records' numbers
# ---------------------------------------------------------------------------
def _records(folder: Path, files: dict[str, object]) -> Path:
    """A folder as the gate compares it: a dataset, and *files* (JSON)."""
    folder.mkdir()
    with h5py.File(folder / "x.h5", "w") as fh:
        fh["data"] = np.arange(3.0)
    for name, value in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(json.dumps(value))
    return folder


@pytest.fixture
def judged(tmp_path, monkeypatch):
    """Compare two sides' JSON files, every number from 2 to 4 explained."""
    for record in same_bits.PREFLIGHT_RECORDS:
        for n in (2, 3, 4):
            monkeypatch.setitem(stages.CALCULATION_HISTORY, (record, n), f"why {record} {n}")

    def compare(a: dict[str, object], b: dict[str, object]) -> same_bits.Comparison:
        return same_bits.compare(_records(tmp_path / "a", a), _records(tmp_path / "b", b))
    return compare


@pytest.mark.parametrize("record", same_bits.PREFLIGHT_RECORDS)
@pytest.mark.parametrize("before", [{}, {"calculation": 1}])
def test_a_raised_number_declares_a_moved_preflight_record(judged, record, before):
    place = f"demo/preflight/{record}"
    found = judged({place + ".json": {"v": [0, 0, 1], **before}},
                   {place + ".json": {"v": [0, 0, -1], "calculation": 2}})
    assert found.verdict == "declared" and found.exit_code == 0, found.report()
    assert found.numbers == {place: (1, 2)} and not found.forgotten
    # by name, with its reason, and the moved field
    report = found.report()
    assert f"calculation number of the {place}: A 1, B 2\n  2: why {record} 2\n" in report
    assert "/v/2" in report


def test_a_raised_number_declares_a_changed_refusal(judged):
    found = judged({"preflight/ub_check.json": {"refused": "x", "calculation": 1}},
                   {"preflight/ub_check.json": {"angle_deg": 0.9, "calculation": 2}})
    assert found.verdict == "declared", found.report()


def test_a_preflight_record_that_moved_without_a_raise_fails_the_gate(judged):
    found = judged({"preflight/ub_check.json": {"v": 1, "calculation": 2}},
                   {"preflight/ub_check.json": {"v": 2, "calculation": 2}})
    assert found.verdict == "different" and found.exit_code == 1
    assert found.forgotten == [("preflight/ub_check", 2)]
    assert "its calculation number did not" in found.report()


def test_a_first_number_written_out_moves_nothing(judged):
    """No number and 1 are the same: declared as a record, not counted."""
    found = judged({"preflight/ub_check.json": {"v": 1}},
                   {"preflight/ub_check.json": {"v": 1, "calculation": 1}})
    assert found.verdict == "declared" and not found.numbers, found.report()


@pytest.mark.parametrize("other", [
    "preflight/laue_compare.json",  # another record
    "other/preflight/ub_check.json",  # the same record of another run
    "metadata/ub_check.json",  # the name, in no folder of preflight records
    "ub_check.json",
    "preflight/notes.json",  # the folder, but no record
    "preflight/x_ub_check.json",
    "preflight/ub_check.txt",
    "preflight/laue_compare.JSON",
    "zz/preflight/ub_check.json",
])
def test_a_raise_covers_its_own_file_only(judged, monkeypatch, other):
    """Beside a raised record: a file that is no record is not covered even
    with a raised number of its own; a record is not without one."""
    monkeypatch.setitem(stages.CALCULATION_HISTORY, ("notes", 2), "a reason is not enough")
    monkeypatch.setitem(stages.CALCULATION_HISTORY, ("x_ub_check", 2), "nor here")
    own = 1 if other in ("preflight/laue_compare.json", "other/preflight/ub_check.json",
                         "zz/preflight/ub_check.json") else 2
    found = judged({"preflight/ub_check.json": {"v": 1, "calculation": 1},
                    other: {"v": 1, "calculation": 1}},
                   {"preflight/ub_check.json": {"v": 2, "calculation": 2},
                    other: {"v": 2, "calculation": own}})
    assert found.verdict == "different", found.report()
    assert {d.file for d in found.differences} == {other}


@pytest.mark.parametrize("a, b, what", [
    (3, 2, "went down"),
    (1, 2.75, "no whole number"), (1, "2", "no whole number"), (1, True, "no whole number"),
    ("3.0", 4, "no whole number"), (1, 0, "no whole number"), (1, None, "no whole number"),
    (1, 5, "without a reason"), (1, 10001, "without a reason"), (1, 10**30, "without a reason"),
])
def test_an_odd_preflight_number_fails_the_gate(judged, a, b, what):
    found = judged({"preflight/ub_check.json": {"v": 1, "calculation": a}},
                   {"preflight/ub_check.json": {"v": 2, "calculation": b}})
    assert found.verdict == "different"
    assert any(what in d.what for d in found.differences), found.report()
    assert any(d.where == "/v" for d in found.differences)
    assert len(found.report().splitlines()) < 40


def test_every_step_of_a_raise_needs_its_reason(judged, monkeypatch, tmp_path):
    a = {"preflight/ub_check.json": {"v": 1, "calculation": 1}}
    b = {"preflight/ub_check.json": {"v": 2, "calculation": 4}}
    found = judged(a, b)
    assert found.verdict == "declared"
    assert all(f"{n}: why ub_check {n}" in found.report() for n in (2, 3, 4))
    monkeypatch.delitem(stages.CALCULATION_HISTORY, ("ub_check", 3))
    found = same_bits.compare(tmp_path / "a", tmp_path / "b")
    assert found.verdict == "different" and "3: NO REASON" in found.report()


@pytest.mark.parametrize("blank", ["  ", "\u200b", "..."])
def test_a_blank_reason_is_none(judged, monkeypatch, blank):
    monkeypatch.setitem(stages.CALCULATION_HISTORY, ("ub_check", 2), blank)
    found = judged({"preflight/ub_check.json": {"v": 1, "calculation": 1}},
                   {"preflight/ub_check.json": {"v": 2, "calculation": 2}})
    assert found.verdict == "different" and "NO REASON" in found.report()


def test_a_raise_does_not_cover_a_record_only_on_one_side(judged):
    found = judged({"preflight/ub_check.json": {"calculation": 1},
                    "preflight/laue_compare.json": {"calculation": 1}},
                   {"preflight/ub_check.json": {"calculation": 2}})
    assert found.verdict == "different"
    assert {d.file for d in found.differences} == {"preflight/laue_compare.json"}


def test_a_preflight_folder_behind_a_link_is_not_compared_as_a_record(tmp_path, judged):
    elsewhere = _records(tmp_path / "c", {"preflight/ub_check.json": {"calculation": 2}})
    (tmp_path / "b").mkdir()
    (tmp_path / "b/preflight").symlink_to(elsewhere / "preflight", target_is_directory=True)
    (tmp_path / "b").rename(tmp_path / "linked")
    a = _records(tmp_path / "a", {"preflight/ub_check.json": {"calculation": 1}})
    (tmp_path / "linked/x.h5").write_bytes((a / "x.h5").read_bytes())
    assert same_bits.compare(a, tmp_path / "linked").verdict != "declared"


def test_two_runs_raises_are_both_named(judged):
    found = judged({"a/preflight/ub_check.json": {"calculation": 1},
                    "b/preflight/ub_check.json": {"calculation": 2}},
                   {"a/preflight/ub_check.json": {"calculation": 2},
                    "b/preflight/ub_check.json": {"calculation": 3}})
    assert found.verdict == "declared"
    assert "why ub_check 2" in found.report() and "why ub_check 3" in found.report()


def test_every_moved_field_of_a_record_is_named(judged):
    found = judged({"preflight/ub_check.json": {"v": list(range(150)), "calculation": 1}},
                   {"preflight/ub_check.json": {"v": [x + 1 for x in range(150)],
                                                "calculation": 2}})
    assert all(f"/v/{i}" in found.report() for i in range(150))


def test_a_stage_and_a_preflight_record_do_not_declare_each_other(raw, head, tmp_path,
                                                                  monkeypatch):
    """A raised stage does not cover a moved record, nor a raised record a
    moved stage."""
    monkeypatch.setitem(stages.CALCULATION_HISTORY, ("ub_check", 2), "why")
    _moved_backfill(monkeypatch)
    moved = _run(raw, tmp_path / "moved")
    now = stages.STAGE["backfill"].calculation
    _number(monkeypatch, "backfill", now + 1)
    raised = _run(raw, tmp_path / "raised")

    def beside(folder: Path, name: str, v: int, number: int) -> Path:
        shutil.copytree(folder, tmp_path / name)
        (tmp_path / name / "preflight").mkdir()
        (tmp_path / name / "preflight/ub_check.json").write_text(
            json.dumps({"v": v, "calculation": number}))
        return tmp_path / name
    a = beside(head, "a", 1, 1)
    found = same_bits.compare(a, beside(raised, "b", 2, 1))
    assert {d.file for d in found.differences} == {"preflight/ub_check.json"}
    # a raise of each: the record is listed first, whatever the report's limit
    monkeypatch.setitem(stages.CALCULATION_HISTORY, ("backfill", now + 1), "the stage's why")
    found = same_bits.compare(a, beside(raised, "d", 2, 2))
    assert found.verdict == "declared" and len(found.declared) > 3
    assert "preflight/ub_check.json :: /v" in found.report(limit=2)
    assert f"{now + 1}: the stage's why" in found.report()
    found = same_bits.compare(a, beside(moved, "c", 2, 2))
    assert found.verdict == "different"
    assert all("_backfilled.h5" in d.file for d in found.differences), found.report()


def test_a_result_with_a_field_named_calculation_is_refused(raw, tmp_path, monkeypatch):
    from nebula3d.server import volumes

    monkeypatch.setattr(volumes, "volume_ub_check", lambda _raw: {"calculation": "its own"})
    with pytest.raises(RuntimeError, match="a field named 'calculation' of its own"):
        same_bits.write_preflight_records(raw, tmp_path, records=("ub_check",))


def test_a_preflight_record_holds_its_own_package_s_number(raw, tmp_path, monkeypatch):
    """The gate runs the head's writer on both sides: the number comes from the
    package imported there, 1 from one before the numbers."""
    from nebula3d.server import bragg, laue, volumes

    records = same_bits.PREFLIGHT_RECORDS
    assert tuple(stages.PREFLIGHT_CALCULATION) == records
    for module, name in ((volumes, "volume_ub_check"), (laue, "laue_compare"),
                         (volumes, "volume_ring_survey"), (bragg, "volume_bragg_sense"),
                         (volumes, "volume_shell_floors")):
        monkeypatch.setattr(module, name, lambda *_a, **_k: {"v": 1})

    def numbers(name: str) -> list[int]:
        paths = same_bits.write_preflight_records(raw, tmp_path / name, flattened=raw)
        return [json.loads(paths[r].read_text())["calculation"] for r in records]
    for n, record in enumerate(records, start=2):
        monkeypatch.setitem(stages.PREFLIGHT_CALCULATION, record, n)
    assert numbers("head") == [2, 3, 4, 5, 6]
    monkeypatch.delattr(stages, "PREFLIGHT_CALCULATION")
    assert numbers("before") == [1] * 5


# ---------------------------------------------------------------------------
# The oblique run of the gate (scripts/same_bits_run.py --oblique)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def runner():
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "scripts" / "same_bits_run.py"
    spec = importlib.util.spec_from_file_location("same_bits_run_oblique", script)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[spec.name] = module  # type: ignore[union-attr]  # its dataclasses look it up
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_the_oblique_run_is_on_an_oblique_cell_and_states_its_files(runner, tmp_path):
    from nebula3d.utils import reciprocal_axes_orthogonal

    (leg,) = runner.OBLIQUE_LEGS
    assert leg.kind == "pipeline" and not leg.settings and not leg.env
    assert set(leg.files) == set(runner.DEMO_LEGS[0].files)  # the defaults' files
    assert not reciprocal_axes_orthogonal(ub_from_lattice(*runner.OBLIQUE_CELL))
    out, shared = tmp_path / "out", tmp_path / "shared"
    args = ["--out", str(out), "--demo-root", str(shared), "--oblique"]
    assert runner.main(args) == 0
    raw = shared / "raw" / runner.oblique_name()
    assert raw.is_file()
    assert not reciprocal_axes_orthogonal(nebula3d.load(raw).ub_matrix)
    assert runner.main([*args, "--check-outputs"]) == 0
    next((out / "hexagonal").glob("*_braggpunched.h5")).unlink()
    assert runner.main([*args, "--check-outputs"]) == 2
    with pytest.raises(SystemExit):
        runner.main(["--out", str(out), "--input", str(raw), "--oblique"])


def test_the_gate_script_runs_the_oblique_run_on_both_sides():
    script = (Path(__file__).resolve().parents[1] / "scripts" / "same_bits_gate.sh").read_text()
    assert '--oblique)' in script and '"${oblique[@]}" || return 1' in script
    assert '"${oblique[@]}" \\\n        --check-outputs || as_stated=0' in script
