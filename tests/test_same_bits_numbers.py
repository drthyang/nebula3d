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
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, stages
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PipelineParams, run_pipeline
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


def _window_log(folder: Path, value: str) -> None:
    path = next((folder / "run").glob("*_delta_pdf.h5"))
    with h5py.File(path, "r+") as fh:
        logs = fh["MDHistoWorkspace/experiment0/logs"]
        if "window_symmetry" in logs:
            del logs["window_symmetry"]
        logs.create_group("window_symmetry")["value"] = [value]


def test_a_new_record_of_the_window_s_operations_is_declared(raw, head, tmp_path):
    """The ΔPDF that newly records which declared operations its window took did
    not move.  One that names others, or no longer names them, did."""
    base, new, other = (_run(raw, tmp_path / name) for name in ("base", "new", "other"))
    _window_log(new, "h,k,l; -k,h,l")
    _window_log(other, "h,k,l; k,h,l")
    found = same_bits.compare(base, new)
    assert found.verdict == "declared" and not found.forgotten, found.report()
    for a, b in ((new, other), (new, base)):
        found = same_bits.compare(a, b)
        assert found.verdict == "different" and found.forgotten, found.report()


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
