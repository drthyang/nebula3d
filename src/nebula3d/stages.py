# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The pipeline's stages, in one table.

:data:`STAGE_TABLE` holds each stage of :func:`nebula3d.pipeline.run_pipeline`,
in the order a run takes them: its name, its name in the run's log, the switch
that turns it on, the file it writes and the side files written with it (with
the setting a side file depends on), how its record is made, the tuning stage
it is tried in, and how the dataset listing shows its output.

What reads it:

- the runner (``nebula3d.pipeline``): ``STAGES``, the loop of
  :func:`~nebula3d.pipeline.run_pipeline` (each stage's step is
  ``pipeline._STAGE_STEPS``), the cleanup stages, their log names and what
  one switched off leaves undone, ``PipelineParams.stage_enabled``, the file
  names of :func:`~nebula3d.pipeline.pipeline_paths`, and the outputs
  ``_stage_input`` walks back through;
- the reuse rule (:func:`~nebula3d.pipeline.resume_plan`): the cleanup
  stages, their outputs and how their records are read, and the check's
  files;
- the tuning runs (``nebula3d.server.tuning``): the tuning stages, the stages
  and the files of a trial, which artifacts each writes, the trials' names;
- the outputs set aside (``nebula3d.server.setaside``);
- the dataset listing (``nebula3d.server.datasets``): the outputs listed,
  their kinds and order, the names the stale outputs go by;
- the browser (``nebula3d.webbridge``): the stages the WebGPU core computes
  and those run before the ring stage fans out;
- the same-bits runner (``scripts/same_bits_run.py``): the files a run states;
- the console's lists, through a fixture (:func:`console_lists`).

Not from it (yet): :func:`~nebula3d.pipeline.pipeline_paths` takes the five
cleanup switches as keyword arguments and maps them to their stages itself,
and :func:`~nebula3d.pipeline.resume_plan` writes the ΔPDF's and the check's
rules out in branches of their own, naming them.

What a stage reads (its input rule): a *cleanup* stage, and the ΔPDF, read the
output of the last cleanup stage before them that the run's settings switch
on, or the raw input when there is none; a cleanup stage switched off passes
its input through (:func:`nebula3d.pipeline._stage_input`).  The check reads
the ΔPDF and the volume it was made from.

The standard library only, and no other module of the package: the same-bits
runner loads this file from its own checkout, whatever package is on
``PYTHONPATH`` (``scripts/same_bits_run.py``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

__all__ = [
    "RING_MODELS_WITH_DIAGNOSTICS",
    "STAGE",
    "STAGES",
    "STAGE_TABLE",
    "CALCULATION_HISTORY",
    "CLEANUP_STAGES",
    "PREFLIGHT_CALCULATION",
    "TUNE_STAGES",
    "TRIAL_STAGES",
    "Stage",
    "StageFile",
    "console_lists",
    "file_names",
    "stage_files",
    "stages_from",
    "switched_on",
    "written",
]

#: The ring models whose stage writes its diagnostics beside its output
#: (:func:`nebula3d.pipeline.remove_rings`); the per-plane models write none.
RING_MODELS_WITH_DIAGNOSTICS: frozenset[object] = frozenset(
    {"pooled", "global", "global_v2", "sample_only"})


@dataclass(frozen=True)
class StageFile:
    """A file a stage writes."""

    #: Its field of :class:`nebula3d.pipeline.PipelinePaths`.
    field: str
    #: Its name: the stem of the file *after* (``"input"``: the raw input's,
    #: else another file's field) followed by *suffix*.
    after: str
    suffix: str
    #: Written only when the run's setting *when* (a field of
    #: :class:`nebula3d.pipeline.PipelineParams`; ``"rings.ring_model"`` reads
    #: one of a stage's own) holds one of *values*, text compared stripped and
    #: in lower case; None: always.
    when: str | None = None
    values: frozenset[object] = frozenset()


@dataclass(frozen=True)
class Stage:
    """One stage of the pipeline."""

    #: As in :data:`STAGES` and the run's progress events.
    name: str
    #: Its name in the run's log ("ring removal").
    log_name: str
    #: The file it writes: the volume a cleanup stage hands on, the ΔPDF; None
    #: for the check, which writes side files only.
    output: StageFile | None
    #: The files written with it.
    side_files: tuple[StageFile, ...] = ()
    #: The :class:`~nebula3d.pipeline.PipelineParams` field that switches it
    #: on; None: always on.
    switch: str | None = None
    #: A cleanup stage: it reads the volume the stages before it hand on and
    #: writes the one it hands on, and, switched off, passes its input through
    #: (``PipelineParams.stage_enabled``).
    cleanup: bool = False
    #: Off by default (the symmetry average): switched off it says nothing, and
    #: the dataset listing shows its output only once it is written.
    optional: bool = False
    #: What a cleanup stage switched off leaves undone, in its log line.
    left_undone: str | None = None
    #: How its record is made, which a resumed run reads to reuse its output:
    #: ``"stage"``, the stage record of a cleanup stage
    #: (:func:`nebula3d.pipeline.stage_record`); ``"stage+average"``, that and
    #: the symmetry average's own record; ``"source"``, the ΔPDF's record of its
    #: input and its transform settings; None, its files alone (the check).
    record: Literal["stage", "stage+average", "source"] | None = None
    #: The tuning stage it is tried in (the check rides with the ΔPDF); None:
    #: never tuned.
    tune: str | None = None
    #: What the dataset listing shows its output as; None: not listed.
    listing: Literal["hkl", "delta_pdf"] | None = None
    #: The skip line of a run that reuses it: "<file> exists", "<file> is current".
    reused: str = "exists"
    #: The number of its calculation (THY-121): raised by one, by hand, with
    #: any change that moves its results, and recorded with what it writes
    #: (:func:`nebula3d.pipeline.stage_record`, the ΔPDF's ``calculation`` log,
    #: the check's JSON).  A resumed run reuses an output only when it was made
    #: by this number (one recorded without a number was made by the first, 1),
    #: so an upgrade makes again the stages whose numbers rose, and the stages
    #: after them.  The same-bits gate fails when a stage's output moves and its
    #: number did not (:mod:`nebula3d.validation.same_bits`).  What each raise
    #: was for is listed in :data:`CALCULATION_HISTORY`.
    calculation: int = 1

    @property
    def files(self) -> tuple[StageFile, ...]:
        """Every file it may write, its output first."""
        return ((self.output,) if self.output is not None else ()) + self.side_files

    @property
    def main_file(self) -> StageFile:
        """The file its skip line names: its output, else its first side file."""
        return self.files[0]


#: The stages, in the order a run takes them.
STAGE_TABLE: tuple[Stage, ...] = (
    Stage("symmetry_average", "symmetry average",
          output=StageFile("symmetrized", "input", "_symmetrized.h5"),
          switch="symmetry_average_enabled", cleanup=True, optional=True,
          record="stage+average", listing="hkl"),
    Stage("rings", "ring removal",
          output=StageFile("ringremoved", "input", "_ringremoved.h5"),
          side_files=(StageFile("ring_diagnostics_json", "ringremoved", "_diagnostics.json",
                                when="rings.ring_model",
                                values=RING_MODELS_WITH_DIAGNOSTICS),),
          switch="rings_enabled", cleanup=True, left_undone="no powder rings removed",
          record="stage", tune="rings", listing="hkl"),
    Stage("punch", "Bragg punch",
          output=StageFile("braggpunched", "ringremoved", "_braggpunched.h5"),
          # The punch record is a dataset of the output itself.
          side_files=(StageFile("bragg_profile_json", "braggpunched", "_profile.json"),),
          switch="punch_enabled", cleanup=True, left_undone="no Bragg peaks punched",
          record="stage", tune="punch", listing="hkl", calculation=3),
    Stage("backfill", "backfill",
          output=StageFile("backfilled", "braggpunched", "_backfilled.h5"),
          switch="backfill_enabled", cleanup=True, left_undone="no punched voxels filled",
          record="stage", tune="backfill", listing="hkl", calculation=4),
    Stage("flatten", "flatten",
          output=StageFile("flattened", "backfilled", "_flattened.h5"),
          switch="flatten_enabled", cleanup=True, left_undone="no background removed",
          record="stage", tune="flatten", listing="hkl"),
    # Named after the backfilled volume whether or not the flatten ran: the
    # viewers and the multi-volume auto-detection look for that name.
    Stage("pdf", "ΔPDF",
          output=StageFile("delta_pdf", "backfilled", "_delta_pdf.h5"),
          record="source", tune="pdf", listing="delta_pdf", reused="is current",
          calculation=5),
    Stage("pdf_check", "consistency check",
          output=None,
          side_files=(StageFile("pdf_check_json", "delta_pdf", "_consistency.json"),
                      StageFile("pdf_check_png", "delta_pdf", "_consistency.png",
                                when="pdf_check_figure", values=frozenset({True}))),
          switch="pdf_check_enabled", tune="pdf"),
)

#: The number of each calculation the server makes before a run (its record in
#: ``nebula3d.validation.same_bits.PREFLIGHT_RECORDS``), raised by one, by hand,
#: with any change that moves its result, like a stage's.  The server keeps
#: these results in memory only, so nothing saved goes by the number: it tells
#: the same-bits gate that the move is wanted.
PREFLIGHT_CALCULATION: dict[str, int] = {
    "ub_check": 3,
    "laue_compare": 1,
    "ring_survey": 1,
    "bragg_sense": 1,
    "shell_floors": 2,
}

#: Why each number was raised, a stage's or a preflight calculation's:
#: (its name, number) → what changed, the pull request and the outputs it
#: moved.  Every number above 1 is here.
CALCULATION_HISTORY: dict[tuple[str, int], str] = {
    ("punch", 2): "the own-width footprint in the reciprocal metric on oblique cells "
                  "(THY-113 P0-A, pull request 241): punches on cells whose reciprocal axes "
                  "meet at right angles kept every bit",
    ("punch", 3): "the axis of a UB turn in the punch's record keeps its sign (pull request "
                  "274): it could point the opposite way; no voxel moved, and a punch of "
                  "number 2 whose recorded axis was right is kept",
    ("ub_check", 2): "the axis of the turn keeps its sign (pull request 274): it could point the "
                     "opposite way; the UB, the cell and the angle did not move",
    ("ub_check", 3): "a shifted HKL origin is fitted beside the UB and compared with it "
                     "(D-NEBULA3D-0038); the UB, the cell and the turn did not move, but "
                     "where a symmetric fit left a direction open: it stays as it was",
    ("pdf", 2): "the automatic window reaches zero at the shortest reach of axes the "
                "lattice maps onto each other, on a box whose extents along them differ, a "
                "tetragonal or cubic box cropped unequally (THY-113 P2-A, pull request "
                "247): every other ΔPDF kept every bit",
    ("pdf", 3): "a volume without a cell (its UB the identity) has its ΔPDF's axes in units "
                "of a, b and c; they were 2π per cell, called Å: every ΔPDF with a cell kept "
                "every bit",
    ("pdf", 4): "without a cell the window takes the symmetry of the declared operations, "
                "or r ≡ −r alone, where the identity had counted as a cubic lattice: every "
                "ΔPDF with a cell kept every bit",
    ("pdf", 5): "the separable window on an axis with an even number of points is centred on "
                "Q = 0 and reaches zero at the last point both sides have (D-NEBULA3D-0034); it "
                "was centred half a step below: every ΔPDF on odd axes kept every bit",
    ("shell_floors", 2): "read from the backfilled volume, whose voxels beside the direct "
                         "beam moved (backfill 4)",
    ("backfill", 2): "masked voxels stored as NaN or infinity are filled like the others "
                     "(pull request 267); they were skipped and marked as measured: a "
                     "volume with none under its mask kept every bit",
    ("backfill", 3): "a value that is no number is masked when an HDF5 file is read (pull "
                     "request 282), and filled: a volume without one kept every bit",
    ("backfill", 4): "the first step from Q = 0 no longer ends the direct-beam hole, and "
                     "the fill replaces measured voxels within 0.05 Å⁻¹ in Q of the hole "
                     "and at least the next voxel across each face (D-NEBULA3D-0048 A)",
}

#: Each stage by name.
STAGE: dict[str, Stage] = {s.name: s for s in STAGE_TABLE}

#: The stages' names, in order (``nebula3d.pipeline.STAGES``).
STAGES: tuple[str, ...] = tuple(STAGE)

#: The cleanup stages, in order.
CLEANUP_STAGES: tuple[str, ...] = tuple(s.name for s in STAGE_TABLE if s.cleanup)

#: The tuning stages, in order (``nebula3d.server.tuning.TUNE_STAGES``).
TUNE_STAGES: tuple[str, ...] = tuple(dict.fromkeys(s.tune for s in STAGE_TABLE if s.tune))

#: The stages one trial of each tuning stage runs.
TRIAL_STAGES: dict[str, tuple[str, ...]] = {
    t: tuple(s.name for s in STAGE_TABLE if s.tune == t) for t in TUNE_STAGES}


def file_names(stem: str) -> dict[str, str]:
    """Every file's name (``PipelinePaths`` field → name, in the table's
    order) for a raw input whose name has the stem *stem*."""
    stems = {"input": stem}
    names: dict[str, str] = {}
    for stage in STAGE_TABLE:
        for f in stage.files:
            names[f.field] = stems[f.after] + f.suffix
            stems[f.field] = PurePosixPath(names[f.field]).stem
    return names


def _setting(params: object, name: str) -> object:
    value = params
    for part in name.split("."):
        value = getattr(value, part)
    return value


def switched_on(stage: str, params: object) -> bool:
    """Whether the settings *params* (a ``PipelineParams``) switch *stage* on."""
    switch = STAGE[stage].switch
    return True if switch is None else bool(_setting(params, switch))


def _leaves(f: StageFile, params: object) -> bool:
    if f.when is None:
        return True
    value = _setting(params, f.when)
    if isinstance(value, str):
        value = value.strip().lower()
    return value in f.values


def stage_files(stage: str, params: object) -> tuple[str, ...]:
    """The fields of the files *stage* writes when it runs with the settings
    *params*: its output, and the side files the settings leave."""
    return tuple(f.field for f in STAGE[stage].files if _leaves(f, params))


def stages_from(stage: str) -> tuple[str, ...]:
    """*stage* and every stage after it, in order."""
    return STAGES[STAGES.index(stage):]


def written(params: object, stages: Iterable[str] = STAGES) -> list[str]:
    """The fields of the files a run of *stages* with the settings *params*
    writes, in the table's order: each stage it switches on, with the side
    files the settings leave."""
    wanted = set(stages)
    return [f for s in STAGES if s in wanted and switched_on(s, params)
            for f in stage_files(s, params)]


def console_lists() -> dict[str, list[str]]:
    """What the console's TypeScript holds of the table, in its order: the
    stages (``STAGES``, web/src/state/pipelineStore.ts), the outputs the
    dataset listing shows (``OUTPUT_ORDER``, web/src/api/stale.ts) and the
    tuning stages (``TUNE_STAGES``, web/src/llm/tune/catalog.ts).  A test on
    each side holds them to ``web/src/api/__tests__/stageTable.json``, which
    ``python -m nebula3d.stages`` writes."""
    return {
        "stages": list(STAGES),
        "outputs": [s.output.field for s in STAGE_TABLE
                    if s.output is not None and s.listing is not None],
        "tune_stages": list(TUNE_STAGES),
    }


if __name__ == "__main__":  # the console's fixture (console_lists)
    import json

    print(json.dumps(console_lists(), indent=2))
