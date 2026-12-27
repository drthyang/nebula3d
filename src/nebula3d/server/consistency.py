# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Back-FFT consistency check for the API.

Runs the |Q|-band-limited ΔPDF round trip (``nebula3d.pipeline.consistency_reconstruction``)
for a dataset and serves the resulting reciprocal-space volumes — ``data`` (the
band-limited input), ``recon`` (the inverse-FFT of that band's ΔPDF), and
``residual`` — as the same binary slice envelope the cleanup viewer uses, plus
the agreement metrics.

The round trip transforms what the dataset's run transformed, as the run did:
the volume its ΔPDF was made from, with the window, its σ, shape and support,
the zero padding and the mean and smooth-background subtraction the run used.
The ΔPDF records both in its provenance (``source_file`` and
``transform_config``, read back by
:func:`nebula3d.pipeline.delta_pdf_settings_from_config`).  A raw input (every
cleanup stage off) is read by the run's own load
(:func:`nebula3d.pipeline.load_input`), in the run's precision and with the
edge of its coverage trimmed as the ΔPDF records (:func:`_trim_of`).  The view
keeps the full |Q| range by design (no crop: see ``DeltaPdfParams.crop_hkl``),
and its |Q| band is the request's.  A dataset whose ΔPDF records no transform (none on
disk, or one that predates the record) gets the package defaults,
``DeltaPdfParams()``; without an input to follow, the view takes the flattened
volume, else the backfilled one.  The response says so: :func:`run_settings`
builds its ``settings`` field.

A reconstruction (one forward+inverse FFT) is the expensive part, so it is LRU
cached by ``(pdf-input path, mtime, file version, the raw load's settings,
transform, |Q| and |R| bands, what the ΔPDF records of its window's
operations)``: changing the displayed plane/cut re-slices the
cached volumes (cheap), and only a new band, another input file, or a ΔPDF
re-run with other settings, recomputes.

:func:`saved_check` is the cheap counterpart: it re-reads the metrics the
pipeline's own check stage saved for the ΔPDF it produced, with no FFT at all.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from nebula3d.analysis.delta_pdf import move_axes
from nebula3d.core import HKLVolume
from nebula3d.io.delta_pdf_file import load_delta_pdf
from nebula3d.pipeline import (
    IGNORED_OPERATIONS,
    WINDOW_RECORDED_SINCE,
    DeltaPdfParams,
    Operations,
    PipelineParams,
    _file_version,
    check_metrics,
    check_staleness,
    consistency_reconstruction,
    delta_pdf_settings_from_config,
    delta_pdf_transform_config,
    load_input,
    pipeline_paths,
    recorded_edge_trim,
    recorded_trim_symmetry,
    stored_precision,
    usable_operations,
    window_changed_since_3,
    window_operations,
    write_delta_pdf_h5,
)
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import Dataset, artifact_path, find_dataset
from nebula3d.server.singleflight import SingleFlight
from nebula3d.server.versions import drop_other_versions, is_current
from nebula3d.server.volumes import PLANES, lattice_parameters, load_volume, pack_slice
from nebula3d.symmetry import point_group
from nebula3d.utils import no_cell
from nebula3d.visualization import extract_slice
from nebula3d.visualization.slices import extract_slice_dpdf

#: The three comparison volumes the viewer can slice.
PANELS: tuple[str, ...] = ("data", "recon", "residual", "dpdf")

_CACHE_MAX = 4
_cache: OrderedDict[tuple, dict] = OrderedDict()
_lock = threading.Lock()
# Simultaneous requests for one cold key share one round trip (server.singleflight).
_flights = SingleFlight()


def set_cache_max(n: int) -> None:
    """Cap the reconstruction cache (evicting oldest); the browser build
    shrinks it — each entry holds three volume-sized arrays (data / recon /
    ΔPDF); the residual panel is derived per-slice."""
    global _CACHE_MAX
    with _lock:
        _CACHE_MAX = max(1, int(n))
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


#: The transform settings the view takes from the run's ΔPDF record.  The crop
#: and the |Q| band are the view's own: the full range, and the request's band
#: (the response reports the run's as ``run_crop_hkl`` and ``run_q_band``).
WINDOW_FIELDS: tuple[str, ...] = (
    "apodization", "gaussian_sigma", "zero_pad", "subtract_mean",
    "subtract_smooth_bg", "window_shape", "window_support")

_Precision = Literal["float64", "float32"]

#: The notes on a raw input the view cannot read as the run did for certain
#: (:func:`_trim_of`): the first two only where the measured region has an
#: edge, since elsewhere no trim can differ; the last for a file newer than
#: the ΔPDF.
TRIM_UNRECORDED = (
    "{name} does not record whether its run left out the voxels at the edge of the "
    "measured region, so this page keeps them")
TRIM_SYMMETRY_UNKNOWN = (
    "this page leaves out the voxels at the edge of the measured region, but perhaps not "
    "the same ones as the run: {input} may have changed since {name} was made, "
    "or the run used a symmetry this page cannot identify")
INPUT_CHANGED = "{input} may have changed since {name} was made"

#: The notes on the window of a volume without a cell, which takes the symmetry
#: of the declared operations (:func:`_window_operations`).
WINDOW_RECORD_DAMAGED = (
    "{name}'s record of the declared symmetry operations cannot be read ({reason}): the window "
    "takes those of {input}, if any")
WINDOW_RECORD_CONTRADICTS = (
    "{name} records other symmetry operations than its run took from {input}: the window takes "
    "the run's")
WINDOW_CHANGED = (
    "{name} was made by an earlier version, with another window: this page shows the ΔPDF "
    "a new run makes")
WINDOW_SYMMETRY_UNKNOWN = (
    "it is not known which symmetry operations {name} was made with: the window takes those "
    "{input} declares, if any")

#: The run logs the window's operations are found from.
_WINDOW_LOGS = ("calculation", "window_symmetry", "window_shape", "transform_config",
                "source_record")


@dataclass(frozen=True)
class RunRecord:
    """The ΔPDF *name* whose input the view follows: whether that is the *raw*
    input, and the logs that tell its window's operations, as text."""

    name: str
    raw: bool
    logs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ViewInput:
    """What the consistency view transforms, and how.

    ``path`` is the volume the run's ΔPDF was made from (else the flattened
    volume, else the backfilled one), ``params`` the transform the view runs
    (the run's, else the defaults; crop off), and ``settings`` the response's
    record of where both came from (:func:`run_settings`).

    A raw input is read by the run's load with the run's ``edge_trim``,
    ``symmetry`` and ``precision`` (``PipelineParams``).  ``edge_trim`` is
    None for a stage output, which was trimmed before it was written, or for
    no record of one: the file is then taken as it is.  ``doubt`` is the note
    when the view may trim other voxels than the run did, or the file is newer
    than the ΔPDF, and ``doubt_complete`` the one that takes its place when
    the measured region has no edge to trim (:func:`_doubt`, once the volume
    is read).
    """

    path: Path
    params: DeltaPdfParams
    settings: dict[str, Any]
    edge_trim: int | None = None
    symmetry: str | None = None
    precision: _Precision = "float64"
    doubt: str | None = None
    doubt_complete: str | None = None
    #: The ΔPDF the input was followed from; None for a fallback.  Read for the
    #: window of a volume without a cell (:func:`_window_operations`).
    run: RunRecord | None = None


def _input_volume(ds: Dataset) -> Path | None:
    """The fallback input, without a record to follow: flattened if present,
    else backfilled (the volume the pipeline's ΔPDF stage takes)."""
    by_name = {s.name: s for s in ds.stages}
    for name in ("flattened", "backfilled"):
        stage = by_name.get(name)
        if stage is not None and stage.exists:
            return stage.path
    return None


def _named_input(ds: Dataset, record: Path, made_from: str) -> Path | None:
    """The volume a ΔPDF record names as its input, when it is on disk: the
    dataset's stage of that name (a tuning view's stages live in its run's
    folders), else the file of that name beside the ΔPDF.  Only the name is
    read, so a record cannot point the view outside the dataset's folders."""
    name = Path(made_from).name
    for stage in ds.stages:
        if stage.kind == "hkl" and stage.path.name == name and stage.path.is_file():
            return stage.path
    beside = record.parent / name
    return beside if beside.is_file() else None


def _finite(obj: object) -> object:
    """NaN/inf → None (the check writes NaN for a degenerate per-plane r)."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_finite(v) for v in obj]
    return obj


@functools.lru_cache(maxsize=16)
def _record(path: str, version: tuple[int, ...]
            ) -> tuple[str, str, int | None, str, _Precision, tuple[tuple[str, str], ...]]:
    """``(source_file, transform_config, edge_trim, source_record, precision,
    window logs)`` of the ΔPDF at *path*: read once per *version* of the file
    (:func:`~nebula3d.pipeline._file_version`), not on every slice.  Only a
    ΔPDF made from the raw input records an ``edge_trim``
    (:func:`~nebula3d.pipeline.recorded_edge_trim`).  The window logs are
    :data:`_WINDOW_LOGS`."""
    logs = load_delta_pdf(path, read_data=False).logs
    return (str(logs.get("source_file") or ""), str(logs.get("transform_config") or ""),
            recorded_edge_trim(logs), str(logs.get("source_record") or ""),
            "float32" if stored_precision(Path(path)) == "float32" else "float64",
            tuple((k, str(logs[k])) for k in _WINDOW_LOGS if k in logs))


@functools.lru_cache(maxsize=16)
def _run_symmetry(source_record: str, path: Path, version: tuple[int, ...],
                  edge_trim: int) -> tuple[bool, str | None]:
    """:func:`~nebula3d.pipeline.recorded_trim_symmetry`, searched once per
    ΔPDF record and *version* of the raw input *path*, not on every slice.  Not
    found, and the file now declares operations no run could take: none."""
    found, symmetry = recorded_trim_symmetry(source_record, path, edge_trim)
    if not found and usable_operations(path)[1] is not None:
        return False, None
    return found, symmetry


def _trim_of(ds: Dataset, record: Path, followed: Path, edge_trim: int | None,
             source_record: str) -> dict[str, Any]:
    """How the run trimmed *followed*, the input the ΔPDF *record* was made
    from: the :class:`ViewInput`'s ``edge_trim``, ``symmetry`` and doubts.

    A raw input is trimmed when it is loaded (:func:`nebula3d.pipeline.load_input`),
    a stage output was trimmed before it was written.  The ΔPDF records the
    raw input's *edge_trim* but, of the symmetry the trim was shared across,
    a digest only; when that tells nothing the view takes the default, the
    operations the file declares, and there is a doubt.  A raw input newer than
    the ΔPDF may not be the run's, whatever the digest says (it samples the
    file): that is a doubt too, with or without an edge.
    """
    if edge_trim is None and not any(s.name == "raw" and s.path == followed for s in ds.stages):
        return {}
    names = {"name": record.name, "input": followed.name}
    newer = followed.stat().st_mtime > record.stat().st_mtime
    changed = INPUT_CHANGED.format(**names) if newer else None
    trim: dict[str, Any] = {"edge_trim": edge_trim, "doubt": changed, "doubt_complete": changed}
    if edge_trim is None:
        trim["doubt"] = "; ".join(filter(None, (TRIM_UNRECORDED.format(**names), changed)))
    elif edge_trim > 0:
        found, trim["symmetry"] = _run_symmetry(
            source_record, followed, _file_version(followed), edge_trim)
        if not found:  # its text names a changed input too
            trim["doubt"] = TRIM_SYMMETRY_UNKNOWN.format(**names)
    return trim


def _doubt(view: ViewInput, res: dict) -> str | None:
    """The view's doubt about its raw input, now that it was read for the
    reconstruction *res*: where the measured region has no edge, only whether
    the file has changed.  Without a cell, also what is to be said of its
    window (:func:`_window_operations`)."""
    said = view.doubt_complete if res.get("no_edge") else view.doubt
    return "; ".join(filter(None, (said, res.get("window_doubt")))) or None


def _window_operations(view: ViewInput, vol: HKLVolume) -> tuple[Operations, str | None]:
    """The declared symmetry operations the window of *vol*, the view's input,
    a volume without a cell, takes, and what the page says of them.

    They are those the run took (:func:`~nebula3d.pipeline.window_operations`):
    what a stage output declares, or for the raw input what its setting gave,
    found from the ΔPDF's digest of it.  When that tells nothing, those the
    ΔPDF records (``window_symmetry``, from calculation 4 on), else those the
    raw input declares.  A record that says otherwise than the run is not
    followed."""
    path, run = view.path, view.run
    if run is None or not run.raw:
        ops, reason = usable_operations(path)
        ignored = (None if reason is None
                   else IGNORED_OPERATIONS.format(name=path.name, reason=reason))
        if run is None:
            return ops, ignored
        found = True
    else:
        logs, ignored = dict(run.logs), None
        found, symmetry = (False, "auto") if view.edge_trim is None else _run_symmetry(
            logs.get("source_record", ""), path, _file_version(path), view.edge_trim)
        ops = window_operations(PipelineParams(symmetry=symmetry), vol, path,
                                pipeline_paths(path))
    logs = dict(run.logs)
    note: str | None = None
    if _whole(logs.get("calculation")) >= WINDOW_RECORDED_SINCE:
        recorded, reason = usable_operations(logs.get("window_symmetry", ""))
        if reason is not None:
            note = WINDOW_RECORD_DAMAGED.format(name=run.name, input=path.name, reason=reason)
        elif not found:
            ops = recorded
        elif _moved_by(recorded) != _moved_by(ops):
            note = WINDOW_RECORD_CONTRADICTS.format(name=run.name, input=path.name)
    elif window_changed_since_3(logs, (vol.h_axis, vol.k_axis, vol.l_axis), ops):
        note = WINDOW_CHANGED.format(name=run.name)
        if not found:
            note += "; " + WINDOW_SYMMETRY_UNKNOWN.format(name=run.name, input=path.name)
    elif not found:
        note = WINDOW_SYMMETRY_UNKNOWN.format(name=run.name, input=path.name)
    return ops, "; ".join(filter(None, (ignored, note))) or None


def _whole(text: str | None) -> int:
    """A ΔPDF's calculation number as recorded; 1 for none, or none that reads."""
    try:
        return int(float(text or 1))
    except (ValueError, OverflowError):
        return 1


def _moved_by(ops: Operations) -> frozenset[bytes]:
    """The group *ops* make, to compare; empty when they move no axis, since
    a ΔPDF does not record such operations."""
    if ops is None or not move_axes(ops):
        return frozenset()
    return frozenset(np.asarray(m, dtype=np.int64).tobytes() for m in point_group(ops))


def run_settings(ds: Dataset) -> ViewInput | None:
    """What the view transforms for *ds* and how, and the response's record of it.

    The view transforms what the run transformed, as the run did: the volume
    the dataset's ΔPDF records it was made from (``source_file``, reported as
    ``made_from``), with the settings it records (``transform_config``).  A
    setting the record lacks (one written before the setting existed) takes
    its default, and ``defaulted`` names it.  Without a readable record (no
    ΔPDF on disk, or one that records no transform) every setting is the
    default and ``source`` is ``"defaults"``.  Without an input to follow (no
    record names one, or the file it names is gone) the view falls back to
    the flattened volume, else the backfilled one.  Each fallback is said in
    ``note``, so none is silent; ``input`` is the volume the view transforms
    and ``same_input`` whether that is the record's (None when no record
    names one).  The run's crop and |Q| band are reported (``run_crop_hkl``,
    ``run_q_band``), not applied.  A raw input is trimmed as the run trimmed
    it (:func:`_trim_of`); a doubt about that is not in ``note`` yet, because
    it needs the volume (:func:`consistency_meta` adds it).  None when there
    is nothing to transform.
    """
    stage = next((s for s in ds.stages if s.name == "delta_pdf"), None)
    record = stage.path if stage is not None and stage.exists else None
    recorded: dict[str, Any] = {}
    made_from: str | None = None
    notes: list[str] = []
    read = False
    trim: int | None = None
    source_record = ""
    precision: _Precision = "float64"
    window: tuple[tuple[str, str], ...] = ()
    if record is None:
        notes.append("no ΔPDF on disk for this dataset")
    else:
        try:
            source, config, trim, source_record, precision, window = _record(
                str(record), _file_version(record))
            made_from = source or None
            recorded = delta_pdf_settings_from_config(config)
        except Exception as exc:  # noqa: BLE001 - an unreadable record means the defaults
            made_from = None  # nor is its input taken from a record that does not read
            notes.append(f"{record.name} could not be read as a ΔPDF record ({exc})")
        else:
            read = True
            if not any(f in recorded for f in WINDOW_FIELDS):
                notes.append(f"{record.name} records no transform settings")
    from_run = not notes
    followed = (_named_input(ds, record, made_from)
                if record is not None and made_from is not None else None)
    path = followed or _input_volume(ds)
    if followed is None and path is not None:
        if record is not None and made_from is not None:
            notes.append(f"{record.name} was made from {made_from}, which is not on disk")
        elif record is not None and read:
            notes.append(f"{record.name} does not name its input")
        notes.append(f"the view falls back to {path.name}")
    if path is None:
        return None
    # The fallbacks are stage outputs, trimmed before they were written.
    load: dict[str, Any] = {}
    if record is not None and followed is not None:
        load = _trim_of(ds, record, followed, trim, source_record)
        load["run"] = RunRecord(record.name, raw=bool(load), logs=window)
    run = DeltaPdfParams(**recorded)
    params = dataclasses.replace(run, crop_hkl=None, q_band=None)
    settings: dict[str, Any] = {
        "source": "run" if from_run else "defaults",
        "note": "; ".join(notes) or None,
        "delta_pdf": record.name if record is not None else None,
        "made_from": made_from,
        "input": path.name,
        "same_input": None if made_from is None else followed is not None,
        "defaulted": [f for f in WINDOW_FIELDS if f not in recorded],
        **{f: getattr(params, f) for f in WINDOW_FIELDS},
        "run_crop_hkl": run.crop_hkl,
        "run_q_band": run.q_band,
    }
    return ViewInput(path, params, _finite(settings),  # type: ignore[arg-type]
                     precision=precision, **load)


def view_input(cfg: ServerConfig, dataset_id: str) -> ViewInput | None:
    """The consistency view's input for *dataset_id*: the volume and the
    transform of the run's ΔPDF (:func:`run_settings`).  None for an unknown
    dataset, or one with nothing to transform: no record to follow and
    neither a flattened nor a backfilled volume."""
    ds = find_dataset(cfg, dataset_id)
    return None if ds is None else run_settings(ds)


def view_settings(cfg: ServerConfig, dataset_id: str) -> dict[str, Any] | None:
    """The response's ``settings`` alone (:func:`run_settings`), from the
    ΔPDF's record: no volume is read and no round trip run.  (For a raw input
    the file is sampled once per version, a text file's last column read, to
    find the symmetry of the run's trim: :func:`_run_symmetry`.)  A doubt about
    that trim is in :func:`consistency_meta`'s settings only.  The page asks for
    it first, to open at the run's |Q| band (``run_q_band``) instead of making
    the full range's round trip and then the band's.  None as
    :func:`view_input`."""
    view = view_input(cfg, dataset_id)
    return None if view is None else view.settings


def saved_check(cfg: ServerConfig, dataset_id: str) -> dict | None:
    """The pipeline's back-FFT check result (``*_delta_pdf_consistency.json``).

    These are the metrics for the ΔPDF on disk, computed with the run's own ΔPDF
    parameters; :func:`consistency_meta` instead re-runs the round trip, with
    the same transform over the full |Q| range, for the interactive viewer's
    bands.  ``None`` for an unknown dataset.  ``has_check`` is false when the
    check never ran, when it is older than the ΔPDF (re-run with the check
    disabled), since it then describes a ΔPDF that no longer exists, when its
    file cannot be read, or when another number of the check's calculation
    made it (:func:`nebula3d.pipeline.check_staleness`).
    """
    ds = find_dataset(cfg, dataset_id)
    if ds is None:
        return None
    path = artifact_path(cfg, ds, "pdf_check_json")
    dpdf = artifact_path(cfg, ds, "delta_pdf")
    metrics = None
    # A check that cannot be read, is older than the ΔPDF, or was made by
    # another number of the check's calculation (THY-121) is no check of it.
    if path.exists() and check_staleness(path, dpdf if dpdf.exists() else None) is None:
        metrics = _finite(check_metrics(json.loads(path.read_text(encoding="utf-8"))))
    return {
        "dataset_id": dataset_id,
        "check_path": str(path),
        "has_check": metrics is not None,
        "metrics": metrics,
    }


def _band_key(q_band: tuple[float, float] | None, r_band: tuple[float, float] | None) -> tuple:
    qk = (round(float(q_band[0]), 4), round(float(q_band[1]), 4)) if q_band else None
    rk = (round(float(r_band[0]), 4), round(float(r_band[1]), 4)) if r_band else None
    return (qk, rk)


def reconstruction(
    view: ViewInput, q_band: tuple[float, float] | None, r_band: tuple[float, float] | None
) -> dict:
    """LRU-cached ``consistency_reconstruction`` for *view* + bands.  Requests
    that arrive while it is computed (the view's meta and its panels' slices)
    wait for it and share it."""
    path = view.path
    load = None if view.edge_trim is None else (view.edge_trim, view.symmetry, view.precision)
    # The date is the caches' (server.versions); the version tells a file put in
    # this one's place with its date.
    key = (str(path), path.stat().st_mtime, _file_version(path), load,
           delta_pdf_transform_config(view.params), _band_key(q_band, r_band),
           view.run)
    hit = _cached(key)
    if hit is not None:
        return hit
    return _flights.run(key, lambda: _reconstruct(view, key, q_band, r_band))


def _cached(key: tuple) -> dict | None:
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
        return hit


def _input_as_the_run(view: ViewInput) -> HKLVolume:
    """The volume the view transforms, as the run read it: a raw input by the
    run's own load, which is the view's alone (the slice viewers' cached
    volume is neither trimmed nor in the run's precision); a stage output as
    it is, shared with that cache."""
    if view.edge_trim is None:
        return load_volume(view.path)
    return load_input(view.path, PipelineParams(
        edge_trim=view.edge_trim, symmetry=view.symmetry, precision=view.precision))


def _reconstruct(
    view: ViewInput, key: tuple, q_band: tuple[float, float] | None,
    r_band: tuple[float, float] | None,
) -> dict:
    hit = _cached(key)  # computed since the caller looked
    if hit is not None:
        return hit
    path = view.path
    # Evict the previous reconstruction(s) BEFORE building the new one.  Each
    # entry holds three volume-sized arrays (data / recon / ΔPDF) —
    # dead weight during the new band's memory-heavy forward+inverse FFT.  In the
    # browser (cache_max=1, a 4 GB WASM heap that never shrinks) freeing them
    # first reclaims ~4 volumes for the computation to reuse, instead of stacking
    # the old result under the new one's peak and OOM-ing.
    # One version of a file: its round trips of another date cannot be asked
    # for again (server.versions), and go first.  Other bands of this date stay.
    current = is_current(path, key[1])
    with _lock:
        if current:
            drop_other_versions(_cache, key)
        while len(_cache) >= _CACHE_MAX:
            _cache.popitem(last=False)
    vol = _input_as_the_run(view)
    # An edge is where measured meets unmeasured, and a trim leaves one there:
    # so none now means that there was none to trim.
    no_edge = ((view.edge_trim is not None or view.doubt is not None)
               and bool((vol.mask & np.isfinite(vol.data)).all()))
    ops, window_doubt = (_window_operations(view, vol) if no_cell(vol.ub_matrix)
                         else (None, None))
    res = consistency_reconstruction(vol, view.params, q_band=q_band, r_band=r_band,
                                     symmetry_ops=ops)
    res.update(no_edge=no_edge, window_doubt=window_doubt)
    if not is_current(path, key[1]):
        return res  # the file changed meanwhile: this version is not kept
    with _lock:
        drop_other_versions(_cache, key)
        _cache[key] = res
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return res


def clear_cache() -> None:
    with _lock:
        _cache.clear()
    _record.cache_clear()
    _run_symmetry.cache_clear()


def consistency_meta(
    view: ViewInput, q_band: tuple[float, float] | None, r_band: tuple[float, float] | None
) -> dict:
    """Grid ranges, available span, the agreement metrics, and the transform's
    settings with where they came from (``settings``, :func:`run_settings`;
    its ``note`` ends with the doubt about a raw input's trim or the window's
    operations: :func:`_doubt`)."""
    res = reconstruction(view, q_band, r_band)
    recon = res["recon"]
    settings = view.settings
    if (doubt := _doubt(view, res)) is not None:
        settings = {**settings, "note": "; ".join(filter(None, (settings["note"], doubt)))}
    return {
        "shape": [int(n) for n in recon.data.shape],
        "h_range": [float(recon.h_axis[0]), float(recon.h_axis[-1])],
        "k_range": [float(recon.k_axis[0]), float(recon.k_axis[-1])],
        "l_range": [float(recon.l_axis[0]), float(recon.l_axis[-1])],
        "dpdf_shape": [int(n) for n in res["dpdf"].data.shape],
        "x_range": [float(res["dpdf"].x_axis[0]), float(res["dpdf"].x_axis[-1])],
        "y_range": [float(res["dpdf"].y_axis[0]), float(res["dpdf"].y_axis[-1])],
        "z_range": [float(res["dpdf"].z_axis[0]), float(res["dpdf"].z_axis[-1])],
        "lattice": lattice_parameters(recon),
        "planes": list(PLANES),
        "q_data_max": res["metrics"]["q_data_max"],
        "r_data_max": res["metrics"]["r_data_max"],
        "metrics": res["metrics"],
        "settings": settings,
    }


def _band_tag(q_band: tuple[float, float] | None,
              r_band: tuple[float, float] | None) -> str:
    """Filename suffix encoding the selected bands (so distinct selections
    don't overwrite each other); ``full`` when neither band is set."""
    parts = []
    if q_band is not None:
        parts.append(f"q{q_band[0]:g}-{q_band[1]:g}")
    if r_band is not None:
        parts.append(f"r{r_band[0]:g}-{r_band[1]:g}")
    return "_".join(parts) if parts else "full"


def save_reconstruction(
    view: ViewInput, q_band: tuple[float, float] | None,
    r_band: tuple[float, float] | None, out_dir: Path,
) -> Path:
    """Write the band-limited 3D-ΔPDF (the workflow's final product) to HDF5.

    ``res["dpdf"]`` is the cleaned real-space ΔPDF after the selected |Q| band
    (applied before the forward FFT) and |R| band (masked after) — i.e. exactly
    what the viewer shows, and its provenance records the transform it was
    made with: the run's window and the view's band.  A doubt about a raw
    input's trim (:func:`_doubt`) goes with it, in its ``window_note``.
    Reuses the cached reconstruction, so saving right after viewing reads and
    recomputes nothing.
    """
    path = view.path
    res = reconstruction(view, q_band, r_band)
    dpdf = res["dpdf"]
    if (doubt := _doubt(view, res)) is not None:
        dpdf = dataclasses.replace(dpdf, window_note="; ".join(
            filter(None, (dpdf.window_note, f"saved from the Q-R page: {doubt}"))))
    out_dir = Path(out_dir)
    out_path = out_dir / f"{path.stem}_delta_pdf_{_band_tag(q_band, r_band)}.h5"
    p = dataclasses.replace(view.params, q_band=q_band)
    write_delta_pdf_h5(
        dpdf, res["data"], p, source_name=path.name, out_path=out_path,  # the input's UB
        r_band=r_band, edge_trim=view.edge_trim)
    return out_path


def consistency_slice_envelope(
    view: ViewInput, q_band: tuple[float, float] | None, r_band: tuple[float, float] | None,
    panel: str, plane: str, value: float,
) -> bytes:
    """Binary slice envelope of one comparison *panel* at *plane*/*value*."""
    res = reconstruction(view, q_band, r_band)
    if panel == "dpdf":
        sd = extract_slice_dpdf(res["dpdf"], plane=plane, value=value)
    elif panel == "residual":
        # Derived per-slice instead of caching a full residual volume: slicing
        # is nearest-plane, so data_slice − recon_slice is elementwise identical
        # to slicing a materialised (data − recon) volume — including the NaN
        # pattern, since recon's masked-out voxels slice to NaN and propagate.
        sd_data = extract_slice(res["data"], plane=plane, value=value)
        sd_recon = extract_slice(res["recon"], plane=plane, value=value)
        sd = sd_data._replace(data=sd_data.data - sd_recon.data)
    else:
        sd = extract_slice(res[panel], plane=plane, value=value)
    return pack_slice(sd)
