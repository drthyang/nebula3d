"""The stage table (nebula3d.stages) against every list that holds a stage's
names, order or files: the runner's, the reuse rule's, the tuning runs', the
outputs set aside, the dataset listing's, the same-bits runner's and the
console's.  A list that drifts from the table fails here, by name.

Pure bookkeeping: no stage is run; the files the reuse rule and the listing
look at are empty files in a temporary folder.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import itertools
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from nebula3d import pipeline, stages
from nebula3d.pipeline import (
    MISSING_REASON,
    PipelineParams,
    PipelinePaths,
    SymmetryAverageParams,
    pipeline_paths,
    resume_plan,
)
from nebula3d.server import datasets, setaside, tuning
from nebula3d.server.config import ServerConfig
from nebula3d.stages import STAGE, STAGE_TABLE, STAGES

ROOT = Path(__file__).resolve().parent.parent

#: The cleanup stages' switches, in order.
SWITCHES = tuple(s.switch for s in STAGE_TABLE if s.cleanup)
RING_MODELS = ("pooled", "global", "global_v2", "sample_only", "patched", "parametric",
               " Pooled ")


def _all_switches():
    """Every combination of the cleanup stages' switches."""
    for values in itertools.product((False, True), repeat=len(SWITCHES)):
        yield dict(zip(SWITCHES, values))


def _params(switches=None, *, ring_model="pooled", check=True, figure=True) -> PipelineParams:
    p = PipelineParams(**(switches or {}), pdf_check_enabled=check, pdf_check_figure=figure)
    p.rings = dataclasses.replace(p.rings, ring_model=ring_model)
    return p


def _settings_grid():
    """Switches × ring models × the check's two switches."""
    for switches in _all_switches():
        for model, check, figure in itertools.product(("pooled", "patched", "global_v2"),
                                                      (False, True), (False, True)):
            yield _params(switches, ring_model=model, check=check, figure=figure)


def _paths_of(fields, paths: PipelinePaths) -> list[Path]:
    return [getattr(paths, f) for f in fields]


# ---------------------------------------------------------------- the table itself


def test_the_table_holds_together():
    names = [s.name for s in STAGE_TABLE]
    assert len(set(names)) == len(names)
    seen = {"input"}
    for stage in STAGE_TABLE:
        for f in stage.files:
            assert f.after in seen, f"{f.field} is named after {f.after}, not written before it"
            assert f.field not in seen, f"{f.field} is written twice"
            seen.add(f.field)
    # Every artifact of PipelinePaths is a stage's file, and the other way round.
    fields = {f.name for f in dataclasses.fields(PipelinePaths)} - {"input", "pdf_input"}
    assert fields == seen - {"input"}
    # The cleanup stages come first; a tuning stage's stages are consecutive.
    assert STAGES[:len(stages.CLEANUP_STAGES)] == stages.CLEANUP_STAGES
    tunes = [s.tune for s in STAGE_TABLE if s.tune]
    assert tunes == sorted(tunes, key=tunes.index)
    # Every switch and every setting a side file depends on is a setting.
    p = PipelineParams()
    for stage in STAGE_TABLE:
        if stage.switch is not None:
            assert isinstance(getattr(p, stage.switch), bool)
        for f in stage.files:
            if f.when is not None:
                stages._setting(p, f.when)


# ---------------------------------------------------------------- the runner


def test_the_runners_lists_are_the_tables():
    assert pipeline.STAGES == STAGES
    assert pipeline._CLEANUP_STAGES == stages.CLEANUP_STAGES
    assert set(pipeline._STAGE_NAMES) >= {*stages.CLEANUP_STAGES, "pdf"}
    assert pipeline._STAGE_NAMES == {k: STAGE[k].log_name for k in pipeline._STAGE_NAMES}
    assert pipeline._LEFT_UNDONE == {s.name: s.left_undone for s in STAGE_TABLE
                                     if s.left_undone is not None}
    # The runner has a step for every stage, and none other.
    assert list(pipeline._STAGE_STEPS) == list(STAGES)


def test_a_stage_is_switched_on_as_the_table_says():
    for switches in _all_switches():
        for check in (False, True):
            p = _params(switches, check=check)
            for stage in STAGE_TABLE:
                # stage_enabled answers for the cleanup stages, True for the others.
                assert p.stage_enabled(stage.name) == (
                    stages.switched_on(stage.name, p) if stage.cleanup else True)
            assert stages.switched_on("pdf_check", p) is check
            assert stages.switched_on("pdf", p) is True


def test_the_files_are_named_as_the_table_says(tmp_path):
    raw = tmp_path / "raw" / "sample_condition_7K.nxs"
    names = stages.file_names(raw.stem)
    paths = pipeline_paths(raw, proc_dir=tmp_path / "out")
    assert list(names) == [f.field for s in STAGE_TABLE for f in s.files]
    for field, name in names.items():
        assert getattr(paths, field) == tmp_path / "out" / name
    assert paths.input == raw


def test_the_pdf_reads_the_last_cleanup_stage_switched_on(tmp_path):
    raw = tmp_path / "raw" / "s.nxs"
    for switches in _all_switches():
        p = _params(switches)
        paths = pipeline._run_paths(raw, p, proc_dir=tmp_path)
        on = [s for s in stages.CLEANUP_STAGES if stages.switched_on(s, p)]
        want = getattr(paths, STAGE[on[-1]].output.field) if on else raw
        assert paths.pdf_input == want
        kw = {f"{s}_enabled": switches[STAGE[s].switch] for s in stages.CLEANUP_STAGES}
        assert pipeline_paths(raw, proc_dir=tmp_path, **kw).pdf_input == want


@pytest.mark.parametrize("on_disk", [False, True], ids=["selected", "on-disk"])
def test_each_stage_reads_as_the_table_says(tmp_path, on_disk):
    """Selected, a stage before reads its output from the run; left out, from
    disk when it is there."""
    raw = tmp_path / "raw" / "s.nxs"
    if on_disk:
        for f in stages.file_names(raw.stem).values():
            (tmp_path / f).touch()
    for switches in _all_switches():
        p = _params(switches)
        paths = pipeline._run_paths(raw, p, proc_dir=tmp_path)
        for i, stage in enumerate(STAGES):
            selected = () if on_disk else STAGES
            before = [s for s in stages.CLEANUP_STAGES[:i] if stages.switched_on(s, p)]
            want = getattr(paths, STAGE[before[-1]].output.field) if before else raw
            assert pipeline._stage_input(stage, p, paths, selected) == want, (stage, switches)


def test_the_reuse_rule_looks_at_the_tables_files(tmp_path):
    """A stage run alone, those before it switched off: missing with no file; with
    its files there, not missing (an empty file records nothing; the check's empty JSON cannot be
    read, so it is made again, THY-121)."""
    raw = tmp_path / "raw" / "s.nxs"
    names = stages.file_names(raw.stem)
    cleanup = [s.name for s in STAGE_TABLE if s.cleanup]
    for stage in STAGE_TABLE:
        p = _params({f"{name}_enabled": name == stage.name for name in cleanup})
        p.symmetry_average = SymmetryAverageParams(laue="mmm")
        folder = tmp_path / stage.name
        assert resume_plan(raw, p, proc_dir=folder, stages=(stage.name,)) == {
            stage.name: MISSING_REASON}
        folder.mkdir()
        for f in stage.files:
            (folder / names[f.field]).touch()
        plan = resume_plan(raw, p, proc_dir=folder, stages=(stage.name,))
        assert plan.get(stage.name) != MISSING_REASON, stage.name
        if stage.output is not None:
            assert plan == {stage.name: plan[stage.name]}, stage.name
        else:
            assert plan == {stage.name: "its file cannot be read"}, stage.name


# ---------------------------------------------------------------- tuning and set-aside


def test_the_tuning_runs_lists_are_the_tables(tmp_path):
    assert tuning.TUNE_STAGES == stages.TUNE_STAGES
    assert tuning.TRIAL_PIPELINE_STAGES == stages.TRIAL_STAGES
    assert list(tuning.ARTIFACT_STAGE.items()) == [
        (f.field, s.tune) for s in STAGE_TABLE if s.tune for f in s.files]
    # A trial is named after a tuning stage, and only after one.
    for stage in STAGES:
        if stage in stages.TUNE_STAGES:
            assert tuning.parse_trial(f"{stage}-12") == (stage, 12)
        else:
            with pytest.raises(ValueError):
                tuning.parse_trial(f"{stage}-1")
    paths = pipeline_paths(tmp_path / "raw" / "s.nxs", proc_dir=tmp_path)
    for p in _settings_grid():
        for stage in tuning.TUNE_STAGES:
            if not p.stage_enabled(stage):
                continue  # a trial of a stage switched off is never made
            assert tuning._trial_files(stage, p, paths) == _paths_of(
                stages.written(p, stages.TRIAL_STAGES[stage]), paths), (stage, p)


def test_a_ring_trial_leaves_its_diagnostics_with_the_tables_models(tmp_path):
    paths = pipeline_paths(tmp_path / "raw" / "s.nxs", proc_dir=tmp_path)
    for model in RING_MODELS:
        leaves = model.strip().lower() in stages.RING_MODELS_WITH_DIAGNOSTICS
        files = tuning._trial_files("rings", _params(ring_model=model), paths)
        assert (paths.ring_diagnostics_json in files) is leaves, model


def test_a_trial_reads_the_stages_before_it_from_its_view(tmp_path):
    cfg = ServerConfig(data_root=tmp_path)
    raw = cfg.raw_dir / "s.nxs"
    for stage in tuning.TUNE_STAGES:
        run = tuning.new_run(cfg, "s", raw, "rings")
        view = tuning.artifact_paths(cfg, run, f"{stage}-1")
        assert list(view) == [f.field for s in STAGE_TABLE for f in s.files]
        _, _, inputs = tuning.trial_target(cfg, run.id, f"{stage}-1")
        before = stages.CLEANUP_STAGES[1:stages.CLEANUP_STAGES.index(stage)
                                         if stage in stages.CLEANUP_STAGES else None]
        want = {s: view[STAGE[s].output.field] for s in before}
        want["symmetry_average"] = view["symmetrized"]
        assert inputs == want, stage


def test_the_outputs_set_aside_are_the_tables(tmp_path):
    assert setaside.FROM_STAGES == ("symmetry_average", *stages.TUNE_STAGES)
    paths = pipeline_paths(tmp_path / "raw" / "s.nxs", proc_dir=tmp_path)
    for start in setaside.FROM_STAGES:
        assert setaside._artifacts_from(paths, start) == _paths_of(
            [f.field for s in stages.stages_from(start) for f in STAGE[s].files], paths)
        for p in _settings_grid():
            assert setaside._rewritten(p, paths, start) == _paths_of(
                stages.written(p, stages.stages_from(start)), paths), (start, p)


# ---------------------------------------------------------------- the dataset listing


def test_the_dataset_listing_is_the_tables(tmp_path):
    cfg = ServerConfig(data_root=tmp_path)
    cfg.raw_dir.mkdir()
    cfg.processed_dir.mkdir()
    raw = cfg.raw_dir / "s.nxs"
    raw.touch()
    names = stages.file_names(raw.stem)
    listed = [s for s in STAGE_TABLE if s.listing is not None]
    for s in listed:
        (cfg.processed_dir / names[s.output.field]).touch()
    (ds,) = datasets.discover_datasets(cfg)
    assert [(x.name, x.kind) for x in ds.stages] == [("raw", "hkl")] + [
        (s.output.field, s.listing) for s in listed]
    assert datasets.HKL_STAGES == ("raw", *(s.output.field for s in listed
                                            if s.listing == "hkl"))
    # An optional stage's output is listed only once it is written.
    for s in listed:
        if s.optional:
            (cfg.processed_dir / names[s.output.field]).unlink()
    (ds,) = datasets.discover_datasets(cfg)
    assert [x.name for x in ds.stages] == ["raw"] + [s.output.field for s in listed
                                                     if not s.optional]


def test_the_stale_outputs_are_named_by_the_table(tmp_path):
    """Every output there, none with a record: each is stale, under its name."""
    cfg = ServerConfig(data_root=tmp_path)
    cfg.raw_dir.mkdir()
    cfg.processed_dir.mkdir()
    raw = cfg.raw_dir / "s.nxs"
    raw.touch()
    for name in stages.file_names(raw.stem).values():
        (cfg.processed_dir / name).touch()
    p = _params({"symmetry_average_enabled": True})
    p.symmetry_average = SymmetryAverageParams(laue="mmm")
    (ds,) = datasets.discover_datasets(cfg)
    stale = datasets.stale_outputs(cfg, ds, p)
    assert list(stale) == [s.output.field for s in STAGE_TABLE if s.output is not None]


# ---------------------------------------------------------------- the same-bits runner


def _same_bits_run():
    path = ROOT / "scripts" / "same_bits_run.py"
    spec = importlib.util.spec_from_file_location("_same_bits_run_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_same_bits_runner_states_the_tables_files():
    run = _same_bits_run()
    names = stages.file_names("{stem}")
    # The runner's own leg states them, as a run names them.
    assert run.pipeline_files({}) == tuple(
        names[f] for s in STAGE_TABLE if not s.optional for f in stages.stage_files(
            s.name, PipelineParams()))
    console = ("symmetry_average_enabled", "rings_enabled", "punch_enabled", "backfill_enabled")
    for values in itertools.product((None, False, True), repeat=len(console)):
        for model in (None, *RING_MODELS):
            settings = {k: v for k, v in zip(console, values) if v is not None}
            if model is not None:
                settings["rings_model"] = model
            # As the runner sets them: the flatten on, the check and its figure on.
            p = SimpleNamespace(
                **{s.switch: settings.get(s.switch, not s.optional) for s in STAGE_TABLE
                   if s.switch is not None},
                rings=SimpleNamespace(ring_model=settings.get("rings_model") or "pooled"),
                pdf_check_figure=True)
            p.flatten_enabled = p.pdf_check_enabled = True
            assert run.pipeline_files(settings) == tuple(
                names[f] for f in stages.written(p)), settings


# ---------------------------------------------------------------- the console


FIXTURE = ROOT / "web" / "src" / "api" / "__tests__" / "stageTable.json"


def test_the_consoles_fixture_is_the_tables():
    """The fixture the console's lists are held to (stageTable.test.ts, the
    other half of this pin) is the table's."""
    assert json.loads(FIXTURE.read_text()) == stages.console_lists(), (
        "write it again: PYTHONPATH=src python -m nebula3d.stages "
        "> web/src/api/__tests__/stageTable.json")


def test_the_dev_cases_bridge_orders_a_run_as_the_table():
    """The replay tests' CPython bridge (web/src/llm/evals/devData/bridge.py)
    orders a run's stages as the pipeline worker does: the table's order."""
    path = ROOT / "web" / "src" / "llm" / "evals" / "devData" / "bridge.py"
    spec = importlib.util.spec_from_file_location("_devdata_bridge_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.STAGES == STAGES
