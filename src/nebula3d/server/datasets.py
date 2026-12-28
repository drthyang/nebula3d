# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Dataset discovery: group raw inputs with their pipeline-stage outputs.

A *dataset* is anchored by a raw input stem (for example one ``.nxs`` volume). Its stage
outputs are the chained ``.h5`` files named by :func:`nebula3d.pipeline.pipeline_paths`
— so discovery reuses that single source of truth for the naming convention.
Datasets are also discovered from processed files alone (when the raw ``.nxs`` is
absent), so the UI still works on a checkout that only has the processed outputs.
"""

from __future__ import annotations

import functools
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from nebula3d.pipeline import (
    FORCED_REASON,
    MISSING_REASON,
    PipelineParams,
    _file_version,
    pipeline_paths,
    resume_plan,
)
from nebula3d.server import tuning
from nebula3d.server.config import ServerConfig
from nebula3d.stages import STAGE_TABLE

#: The stage outputs a dataset lists, in pipeline order: each one's name (its
#: PipelinePaths field), its kind ("hkl" for an HKLVolume, "delta_pdf" for
#: the real-space ΔPDF, another .h5 schema), and whether its stage runs only
#: when asked (the symmetry average, off by default), when it is listed only
#: once it exists, so a dataset that never used one does not carry it as a
#: step never taken.  "raw" is handled separately.
_LISTED: tuple[tuple[str, str, bool], ...] = tuple(
    (s.output.field, s.listing, s.optional) for s in STAGE_TABLE
    if s.output is not None and s.listing is not None)

#: HKLVolume-valued stages, in pipeline order (for the reciprocal-space viewer).
HKL_STAGES: tuple[str, ...] = ("raw", *(name for name, kind, _ in _LISTED if kind == "hkl"))

_TEMP_RE = re.compile(r"(\d+(?:\.\d+)?)\s*K", re.IGNORECASE)


@dataclass(frozen=True)
class StageStatus:
    name: str
    exists: bool
    path: Path
    kind: str  # "hkl" | "delta_pdf"


def output_mtime(stage: StageStatus) -> float | None:
    """When a stage's output was last written (POSIX seconds), or None when it
    does not exist, and for the raw input, which no stage writes (copying a
    data folder re-dates it): an output older than one upstream of it
    predates that stage's last run."""
    if stage.name == "raw":
        return None
    try:
        return stage.path.stat().st_mtime if stage.exists else None
    except OSError:
        return None


@functools.lru_cache(maxsize=256)
def _recorded_source(path: str, version: tuple[int, ...]) -> str | None:
    """The input file name a ΔPDF file records (read once per *version*
    of it, :func:`~nebula3d.pipeline._file_version`)."""
    from nebula3d.io import load_delta_pdf  # noqa: PLC0415

    try:
        src = load_delta_pdf(path, read_data=False).logs.get("source_file")
    except Exception:  # noqa: BLE001 - an unreadable file says nothing
        return None
    return str(src) if src else None


def output_source(ds: Dataset, stage: StageStatus) -> str | None:
    """The stage output (or "raw") the ΔPDF was made from, by the input name
    its file records; None for the other stages, or when it is not known.
    With the flatten off the ΔPDF is made from the backfilled volume, so a
    flattened one left beside it is not its input (web/src/api/stale.ts)."""
    if stage.kind != "delta_pdf" or not stage.exists:
        return None
    try:
        src = _recorded_source(str(stage.path), _file_version(stage.path))
    except OSError:
        return None
    if not src:
        return None
    name = Path(src).name
    for s in ds.stages:
        if s.kind != "delta_pdf" and s.path.name == name:
            return s.name
    return None


def raw_file_stat(raw_path: Path) -> tuple[int, float] | None:
    """The raw input's size (bytes) and modification time (POSIX seconds), or
    None when it is not on disk: what a saved session checks to tell that its
    input is still the file it was saved with.  No content hash: a raw volume
    is hundreds of MB to GB and the dataset list is read on every page, so
    hashing it there costs seconds per dataset; a re-reduced or replaced file
    changes its mtime (and nearly always its size)."""
    try:
        st = raw_path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime


@dataclass(frozen=True)
class Dataset:
    id: str
    stem: str
    temperature: str | None
    raw_name: str
    raw_path: Path
    stages: list[StageStatus]
    # PipelinePaths field → path, for a tuning view whose artifacts live in
    # several folders (see nebula3d.server.tuning); None = all in processed/.
    artifacts: Mapping[str, Path] | None = None


def artifact_path(cfg: ServerConfig, ds: Dataset, attr: str) -> Path:
    """Where *ds* keeps the pipeline artifact *attr* (a PipelinePaths field)."""
    if ds.artifacts is not None:
        return ds.artifacts[attr]
    return getattr(pipeline_paths(ds.raw_path, proc_dir=cfg.processed_dir), attr)


def _slug(stem: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", stem).strip("-")


def _dataset_ids(stems: Iterable[str]) -> dict[str, str]:
    """Assign IDs once for all listed stems, reserving plain slugs unchanged.

    The underscore cannot occur in a slug. A tagged ID therefore cannot
    take a plain ID, even when a filename spells another stem's tagged ID.
    Empty slugs always need a tag to be addressable. Only colliding short
    hashes within one slug group expand to their full SHA-256 digests.
    """
    groups: dict[str, list[str]] = defaultdict(list)
    for stem in stems:
        groups[_slug(stem)].append(stem)
    ids: dict[str, str] = {}
    for slug, group in groups.items():
        if slug and len(group) == 1:
            ids[group[0]] = slug
            continue
        digests = {stem: hashlib.sha256(stem.encode("utf-8")).hexdigest() for stem in group}
        counts = Counter(digest[:10] for digest in digests.values())
        for stem, digest in digests.items():
            tag = digest if counts[digest[:10]] > 1 else digest[:10]
            ids[stem] = f"{slug}-_{tag}" if slug else f"_{tag}"
    return ids


def dataset_id_for(cfg: ServerConfig, stem: str) -> str:
    """The ID under which an existing raw or processed stem is listed."""
    return _dataset_ids(set(_dataset_stems(cfg)) | set(cfg.reserved_stems))[stem]


def _detect_temp(stem: str) -> str | None:
    m = _TEMP_RE.search(stem)
    return f"{m.group(1)}K" if m else None


def _find_delta_pdf(proc_dir: Path, stem: str, expected: Path,
                    stems: Iterable[str]) -> Path:
    """The ΔPDF of the dataset *stem*: *expected* (the pipeline's full chained
    name) when it is there, else one under an old short name.

    The old example scripts wrote ``{short_stem}_delta_pdf.h5``, where the
    short stem is the dataset's name or begins it.  Such a file belongs to
    one dataset: the one of exactly that name when *stems* (every dataset
    listed) has it, else the only one whose name it begins.  A short name
    that begins several datasets' names, none of them exactly, is nobody's:
    which it was made from cannot be told from the names.  Among several
    short names the longest is taken.
    """
    if expected.exists():
        return expected
    if not proc_dir.is_dir():
        return expected
    known = set(stems)
    best: Path | None = None
    best_len = -1
    for p in proc_dir.glob("*_delta_pdf.h5"):
        base = p.name[: -len("_delta_pdf.h5")]
        if not stem.startswith(base) or len(base) <= best_len:
            continue
        if base != stem and any(o != stem and o.startswith(base) for o in known):
            continue  # another dataset's, or not to be told whose
        best, best_len = p, len(base)
    return best if best is not None else expected


def _dataset_stems(cfg: ServerConfig, *, also: Path | None = None) -> dict[str, Path]:
    """Every dataset's name → its raw file (which may not be on disk), from
    ``raw/`` and from the outputs in ``processed/``.  *also*: as in
    :func:`discover_datasets`."""
    stems: dict[str, Path] = {}
    if cfg.raw_dir.is_dir():
        for p in sorted(cfg.raw_dir.glob("*.nxs")):
            stems.setdefault(p.stem, p)
    if also is not None:
        stems.setdefault(also.stem, also)
    if cfg.processed_dir.is_dir():
        for p in sorted(cfg.processed_dir.glob("*_ringremoved*.h5")):
            base = p.name.split("_ringremoved")[0]
            stems.setdefault(base, cfg.raw_dir / f"{base}.nxs")
        for p in sorted(cfg.processed_dir.glob("*_symmetrized.h5")):
            base = p.name[: -len("_symmetrized.h5")]
            stems.setdefault(base, cfg.raw_dir / f"{base}.nxs")
        # Also seed from standalone *_delta_pdf.h5 files (e.g. short names from
        # old scripts) — but only when no known stem already subsumes them.  Such
        # a file is attached to its real dataset by _find_delta_pdf (exact path, or
        # a short name that is one dataset's), so seeding it again would create a
        # phantom dataset with only the ΔPDF stage.  Its base relates to the stem in
        # either direction:
        # a short name is a *prefix* of the stem (``sample_condition_a``), while a full
        # chained name *extends* it (``…_backfilled``); skip both.
        for p in sorted(cfg.processed_dir.glob("*_delta_pdf.h5")):
            base = p.name[: -len("_delta_pdf.h5")]
            if any(known.startswith(base) or base.startswith(known) for known in stems):
                continue
            stems.setdefault(base, cfg.raw_dir / f"{base}.nxs")
    return stems


def discover_datasets(cfg: ServerConfig, *, also: Path | None = None) -> list[Dataset]:
    """Enumerate datasets and the on-disk status of each pipeline stage.
    *also*: a file of ``raw/`` that is not there, listed as if it were (what
    a volume loaded under that name would give, :mod:`nebula3d.server.loaded`)."""
    stems = _dataset_stems(cfg, also=also)
    ids = _dataset_ids(set(stems) | set(cfg.reserved_stems))
    datasets: list[Dataset] = []
    for stem in sorted(stems):
        raw = stems[stem]
        paths = pipeline_paths(raw, proc_dir=cfg.processed_dir)
        stages = [StageStatus("raw", raw.exists(), raw, "hkl")]
        for name, kind, optional in _LISTED:
            path: Path = getattr(paths, name)
            if kind == "delta_pdf":
                path = _find_delta_pdf(cfg.processed_dir, stem, path, stems)
            if optional and not path.exists():
                continue
            stages.append(StageStatus(name, path.exists(), path, kind))
        datasets.append(Dataset(
            id=ids[stem], stem=stem, temperature=_detect_temp(stem),
            raw_name=raw.name, raw_path=raw, stages=stages,
        ))
    # Each tuning run with a chosen stage is listed after its dataset.
    by_id = {d.id: d for d in datasets}
    for run in tuning.list_runs(cfg):
        parent = by_id.get(run.dataset_id)
        if (parent is not None and parent.raw_name == run.raw_path.name
                and any(run.chain.iterdir())):
            view = _tuning_view(cfg, parent, run, None)
            datasets.insert(datasets.index(parent) + 1, view)
    return datasets


def _tuning_view(cfg: ServerConfig, base: Dataset, run: tuning.Run,
                 trial: str | None) -> Dataset:
    """*base* as seen through a tuning run's chain, or through one trial."""
    artifacts = tuning.artifact_paths(cfg, run, trial)
    stages = [StageStatus("raw", base.raw_path.exists(), base.raw_path, "hkl")]
    for name, kind, optional in _LISTED:
        path = artifacts[name]
        if optional and not path.exists():
            continue
        stages.append(StageStatus(name, path.exists(), path, kind))
    tag = f"tuned {run.label_time}" + (f" · trial {trial}" if trial else "")
    return Dataset(
        id=tuning.view_id(base.id, run.id, trial),
        stem=f"{base.stem} · {tag}",
        temperature=f"{base.temperature} · {tag}" if base.temperature else None,
        raw_name=base.raw_name, raw_path=base.raw_path, stages=stages,
        artifacts=artifacts,
    )


def find_dataset(cfg: ServerConfig, dataset_id: str) -> Dataset | None:
    view = tuning.parse_view_id(dataset_id)
    if view is not None:
        base_id, run_id, trial = view
        run = tuning.load_run(cfg, run_id)
        base = next((d for d in discover_datasets(cfg) if d.id == base_id), None)
        if (run is None or base is None or run.dataset_id != base_id
                or run.raw_path.name != base.raw_name):
            return None
        try:
            return _tuning_view(cfg, base, run, trial)
        except ValueError:  # malformed trial
            return None
    return next((d for d in discover_datasets(cfg) if d.id == dataset_id), None)


def resolve_volume(cfg: ServerConfig, volume_id: str) -> StageStatus | None:
    """Resolve ``"<dataset_id>.<stage>"`` to its :class:`StageStatus`."""
    dataset_id, _, stage = volume_id.rpartition(".")
    if not dataset_id or not stage:
        return None
    ds = find_dataset(cfg, dataset_id)
    if ds is None:
        return None
    return next((s for s in ds.stages if s.name == stage), None)


def flatten_input_of(cfg: ServerConfig, volume_id: str) -> tuple[str, StageStatus] | None:
    """For a flattened stage ``"<dataset_id>.flattened"``, the volume the
    flatten was given: the dataset's backfilled stage, as its volume id and
    status, when it is on disk.  None for any other stage, or without it."""
    dataset_id, _, stage = volume_id.rpartition(".")
    if stage != "flattened" or not dataset_id:
        return None
    ds = find_dataset(cfg, dataset_id)
    filled = next((s for s in ds.stages if s.name == "backfilled"), None) if ds else None
    if filled is None or not filled.path.exists():
        return None
    return f"{dataset_id}.backfilled", filled


def punched_stage_of(cfg: ServerConfig, volume_id: str) -> tuple[str, StageStatus] | None:
    """For a backfilled stage ``"<dataset_id>.backfilled"``, the volume the
    backfill filled: the dataset's punched stage, as its volume id and
    status, when it is on disk.  None for any other stage, or without it."""
    dataset_id, _, stage = volume_id.rpartition(".")
    if stage != "backfilled" or not dataset_id:
        return None
    ds = find_dataset(cfg, dataset_id)
    punched = next((s for s in ds.stages if s.name == "braggpunched"), None) if ds else None
    if punched is None or not punched.path.exists():
        return None
    return f"{dataset_id}.braggpunched", punched


def raw_input_of(cfg: ServerConfig, volume_id: str) -> Path | None:
    """The raw input of the dataset a stage ``"<dataset_id>.<stage>"`` belongs
    to, when it is on disk."""
    ds = find_dataset(cfg, volume_id.rpartition(".")[0])
    raw = next((s for s in ds.stages if s.name == "raw"), None) if ds is not None else None
    return raw.path if raw is not None and raw.exists else None


def symmetry_declared_by(cfg: ServerConfig, volume_id: str) -> Path | None:
    """The file that declares the point group the data of a stage
    ``"<dataset_id>.<stage>"`` were symmetrised with.

    A stage output declares the symmetry its data carry when the run applied
    one (the symmetry average's output, and every stage after it; the
    pipeline reads it there, ``PipelineParams.symmetry = "auto"``): for a
    ΔPDF, the output it was made from (the source its file records); for an
    HKL stage, its own file.  Else the dataset's raw input, which declares
    the symmetry of a NeXus Viewer export, as for outputs written before
    stages declared it.  None without a raw input when nothing declares one.
    """
    from nebula3d.symmetry import read_symmetry_ops  # noqa: PLC0415

    dataset_id, _, name = volume_id.rpartition(".")
    ds = find_dataset(cfg, dataset_id)
    if ds is None:
        return None
    stage = next((s for s in ds.stages if s.name == name), None)
    own: Path | None = None
    if stage is not None and stage.exists and stage.name != "raw":
        source = output_source(ds, stage) if stage.kind == "delta_pdf" else stage.name
        made_from = next((s for s in ds.stages if s.name == source), None)
        if made_from is not None and made_from.exists and made_from.kind == "hkl":
            own = made_from.path
    if own is not None:
        try:
            if read_symmetry_ops(own) is not None:
                return own
        except (OSError, ValueError):
            pass
    return raw_input_of(cfg, volume_id)


#: resume_plan's stages → the dataset's stage (output) names.
_PLAN_OUTPUTS: dict[str, str] = {s.name: s.output.field for s in STAGE_TABLE
                                 if s.output is not None}


def stale_outputs(cfg: ServerConfig, ds: Dataset, params: PipelineParams, *,
                  pdf_configs: tuple[str, ...] | None = None) -> dict[str, str]:
    """Each output of *ds* on disk that a run with *params* would make again,
    and why (:func:`nebula3d.pipeline.resume_plan`): the Configure page's
    stage track marks them stale before the run.  A tuning view is never run
    as a whole: nothing.  *pdf_configs*: as for ``resume_plan``."""
    if ds.artifacts is not None:
        return {}
    plan = resume_plan(ds.raw_path, params, proc_dir=cfg.processed_dir,
                       pdf_configs=pdf_configs)
    return {_PLAN_OUTPUTS[stage]: reason for stage, reason in plan.items()
            if stage in _PLAN_OUTPUTS and reason not in (FORCED_REASON, MISSING_REASON)}
