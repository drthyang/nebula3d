# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The same-bits gate (:mod:`nebula3d.validation.same_bits`).

First the gate against itself: every kind of difference it must report, each
planted in a small folder, and the clock fields it must not report. Then the
pipeline against itself on the demo: run twice, at 1, 2, 4, 8 and 12 threads
(as far as the cores go) against the default, with the defaults, averaged
over mmm (so the stages share over the orbits), with the backfill's
unknowns in many batches, and with the symmetry average in many slabs, and
in low-memory mode twice.
These hold on today's numerics; a failure here is a finding about the
pipeline, not a test to loosen.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import struct
import sys
import threading
from pathlib import Path

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, symmetry
from nebula3d.analysis import bragg_fill
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PipelineParams, run_pipeline
from nebula3d.preprocessing import pooled_rings, ring_isotropy
from nebula3d.validation.__main__ import main as validation_main
from nebula3d.validation.same_bits import (
    PREFLIGHT_RECORDS,
    SIDE_RECORD,
    SKIPPED,
    compare,
    same_bits,
    write_preflight_records,
)

DATE = "MDHistoWorkspace/experiment0/instrument/instrument_parameter_map/date"
SIGNAL = "MDHistoWorkspace/data/signal"


def _nan(payload: int) -> float:
    """A quiet NaN whose low mantissa bits are *payload*."""
    return struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000000 | payload))[0]


def _write(folder: Path, *, clock: str = "2026-01-01T00:00:00") -> Path:
    """A small output folder in the layout of a run's: a stage file with the
    two clock fields, the ring diagnostics with theirs, a second JSON file and
    a figure. *clock* fills every clock field (and the figure's bytes)."""
    folder.mkdir(parents=True)
    with h5py.File(folder / "vol_ringremoved.h5", "w") as fh:
        fh.attrs["file_time"] = clock
        fh.attrs["creator"] = "test"
        signal = np.linspace(-1.0, 1.0, 5 * 4 * 3).reshape(5, 4, 3)
        signal[0, 0, 0] = 0.0
        signal[0, 0, 1] = _nan(1)
        fh.create_dataset(SIGNAL, data=signal)
        fh.create_dataset("MDHistoWorkspace/data/mask", data=np.arange(60, dtype=np.int8) % 2)
        fh.create_dataset("MDHistoWorkspace/data/low", data=np.ones(7, dtype=np.float32))
        fh.create_dataset("MDHistoWorkspace/title", data="a title")
        fh.create_dataset(DATE, data=clock)
        fh[SIGNAL].attrs["units"] = "counts"
        fh[SIGNAL].attrs["scale"] = np.array([1.0, 2.0])
        group = fh.create_group("NEBULA3D")
        group.attrs["stage_record"] = json.dumps({"stage": "rings", "settings": {"q_min": 1.5}})
    (folder / "vol_ringremoved_diagnostics.json").write_text(json.dumps(
        {"timing_s": {"total": float(sum(map(ord, clock)))}, "status": "fitted",
         "shells": [{"q": 2.7, "fwhm": 0.1, "n": 12}]}))
    (folder / "vol_consistency.json").write_text(json.dumps(
        {"pearson_r": 0.999, "n": 3, "even": None, "ok": True}))
    (folder / "vol_consistency.png").write_bytes(b"\x89PNG " + clock.encode())
    return folder


@pytest.fixture
def pair(tmp_path):
    """Two folders that differ in their clock fields and figure only."""
    return (_write(tmp_path / "a", clock="2026-01-01T00:00:00"),
            _write(tmp_path / "b", clock="2026-02-02T11:11:11"))


def _edit(folder: Path) -> h5py.File:
    return h5py.File(folder / "vol_ringremoved.h5", "r+")


def _only(found):
    assert len(found) == 1, [d.line() for d in found]
    return found[0]


# ---------------------------------------------------------------------------
# The gate against itself
# ---------------------------------------------------------------------------
def test_folders_that_differ_in_their_clock_fields_only_are_identical(pair):
    a, b = pair
    found = compare(a, b)
    assert found.identical and same_bits(a, b) == []
    # The clock fields were met, and left out; the figure was not read.
    assert found.skipped == {"attribute file_time": 1, "dataset instrument_parameter_map/date": 1,
                             "json key timing_s": 1}
    assert found.not_compared == ["vol_consistency.png"]
    assert (found.files, found.json_files, found.datasets) == (4, 2, 4)
    assert found.verdict == "identical" and found.exit_code == 0
    assert "IDENTICAL" in found.report() and "NOT IDENTICAL" not in found.report()


def test_the_skipped_fields_are_named_in_one_place():
    assert {(s.kind, s.name) for s in SKIPPED} == {
        ("attribute", "file_time"), ("dataset", "instrument_parameter_map/date"),
        ("json key", "timing_s"), ("json key", "seconds")}


def test_one_flipped_bit_in_a_dataset_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        signal = fh[SIGNAL][()]
        flipped = signal.copy()
        flipped.view(np.uint64)[2, 1, 1] ^= np.uint64(1)
        fh[SIGNAL][...] = flipped
    d = _only(same_bits(a, b))
    assert (d.file, d.where) == ("vol_ringremoved.h5", "/" + SIGNAL)
    assert (d.differing, d.total) == (1, 60)
    assert d.max_abs_diff == abs(float(signal[2, 1, 1]) - float(flipped[2, 1, 1])) > 0


def test_a_negative_zero_against_a_positive_zero_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        fh[SIGNAL][0, 0, 0] = -0.0
    d = _only(same_bits(a, b))
    assert d.where == "/" + SIGNAL and d.differing == 1 and d.max_abs_diff == 0.0
    assert "sign of a zero" in d.line()


def test_a_nan_with_another_payload_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        fh[SIGNAL][0, 0, 1] = _nan(2)
    d = _only(same_bits(a, b))
    assert d.where == "/" + SIGNAL and d.differing == 1 and d.max_abs_diff == 0.0


def test_a_changed_attribute_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        fh["NEBULA3D"].attrs["stage_record"] = json.dumps(
            {"stage": "rings", "settings": {"q_min": 1.6}})
        fh[SIGNAL].attrs["scale"] = np.array([1.0, np.nextafter(2.0, 3.0)])
    scale, record = sorted(same_bits(a, b), key=lambda d: d.where)
    assert scale.where == f"/{SIGNAL}@scale" and (scale.differing, scale.total) == (1, 2)
    assert scale.max_abs_diff == np.nextafter(2.0, 3.0) - 2.0
    assert record.where == "/NEBULA3D@stage_record" and "/settings/q_min" in record.detail


def test_an_attribute_or_dataset_of_another_type_or_shape_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        fh[SIGNAL].attrs["scale"] = np.array([1.0, 2.0], dtype=np.float32)
        del fh["MDHistoWorkspace/data/low"]
        fh.create_dataset("MDHistoWorkspace/data/low", data=np.ones(7, dtype=np.float64))
        del fh["MDHistoWorkspace/data/mask"]
        fh.create_dataset("MDHistoWorkspace/data/mask", data=np.arange(61, dtype=np.int8) % 2)
    what = {d.where.rsplit("/", 1)[-1]: d.what for d in same_bits(a, b)}
    assert what == {"signal@scale": "the attribute's type differs",
                    "low": "the dataset's dtype differs", "mask": "the dataset's shape differs"}


def _links(folder: Path, **links) -> None:
    with _edit(folder) as fh:
        for path, link in links.items():
            fh[path] = link


def test_a_link_only_in_one_side_is_reported(pair):
    a, b = pair
    _links(a, soft=h5py.SoftLink("/" + SIGNAL),
           external=h5py.ExternalLink("other.h5", "/data"),
           dangling=h5py.SoftLink("/nowhere"))
    found = {d.where: d.what for d in same_bits(a, b)}
    assert found == {"/soft": "the soft link is only in A",
                     "/external": "the external link is only in A",
                     "/dangling": "the soft link is only in A"}


def test_a_link_s_target_and_class_are_compared(pair):
    a, b = pair
    _links(a, soft=h5py.SoftLink("/" + SIGNAL), external=h5py.ExternalLink("other.h5", "/x"),
           dangling=h5py.SoftLink("/nowhere"), same=h5py.SoftLink("/MDHistoWorkspace"),
           kind=h5py.SoftLink("/MDHistoWorkspace"))
    _links(b, soft=h5py.SoftLink("/MDHistoWorkspace/data/low"),
           external=h5py.ExternalLink("another.h5", "/x"),
           dangling=h5py.SoftLink("/elsewhere"), same=h5py.SoftLink("/MDHistoWorkspace"),
           kind=h5py.ExternalLink("other.h5", "/MDHistoWorkspace"))
    found = {d.where: (d.what, d.detail) for d in same_bits(a, b)}
    assert found == {
        "/soft": ("the soft link's target differs",
                  f"/{SIGNAL} against /MDHistoWorkspace/data/low"),
        "/external": ("the external link's target differs", "other.h5:/x against another.h5:/x"),
        "/dangling": ("the soft link's target differs", "/nowhere against /elsewhere"),
        "/kind": ("a soft link in A, a external link in B", ""),
    }
    assert compare(a, b).links == 4  # the four soft or external links on both sides


def test_a_hard_link_against_a_copy_is_compared_by_value(pair):
    # A hard link is the object itself: the copy behind it is compared.
    a, b = pair
    with _edit(a) as fh:
        fh["alias"] = fh[SIGNAL]
    with _edit(b) as fh:
        fh["alias"] = fh[SIGNAL][()] * 2
        for key, value in fh[SIGNAL].attrs.items():  # a hard link shares them
            fh["alias"].attrs[key] = value
    d = _only(same_bits(a, b))
    assert (d.where, d.what) == ("/alias", "the dataset's values differ")


def _versions(folder: Path, *, attribute: str | None, package: str | None,
              numpy_version: str = "2.0.0") -> None:
    """Give *folder*'s stage file the version attribute (where the writer puts
    it) and the folder a side record of the package version it ran with."""
    if attribute is not None:
        with _edit(folder) as fh:
            fh.require_group("MDHistoWorkspace/nebula3d").attrs["version"] = attribute
    if package is not None:
        (folder / SIDE_RECORD).write_text(json.dumps(
            {"nebula3d_version": package, "python": "3.12.0", "numpy": numpy_version}))


def test_a_version_bump_is_not_a_difference(pair):
    a, b = pair
    _versions(a, attribute="0.5.0", package="0.5.0")
    _versions(b, attribute="0.5.1", package="0.5.1")
    found = compare(a, b)
    assert found.verdict == "identical", found.report()
    assert found.versions == {("0.5.0", "0.5.1")} and "A 0.5.0, B 0.5.1" in found.report()


@pytest.mark.parametrize("attribute_a, package_a, attribute_b, package_b", [
    ("0.5.0", "0.5.0", "0.5.0", "0.5.1"),  # B's file does not hold B's version
    ("0.5.1", "0.5.0", "0.5.1", "0.5.1"),  # A's file does not hold A's version
    ("0.5.0", "0.5.0", "0.5.2", "0.5.1"),
])
def test_a_version_attribute_that_is_not_its_side_s_version_is_reported(
        pair, attribute_a, package_a, attribute_b, package_b):
    a, b = pair
    _versions(a, attribute=attribute_a, package=package_a)
    _versions(b, attribute=attribute_b, package=package_b)
    d = _only(same_bits(a, b))
    assert (d.where, d.what) == (
        "/MDHistoWorkspace/nebula3d@version",
        "the version attribute is not its own side's package version")
    assert f"A holds {attribute_a!r} (its package {package_a})" in d.detail


def test_without_side_records_the_version_attribute_is_compared_by_its_bits(pair):
    a, b = pair
    _versions(a, attribute="0.5.0", package=None)
    _versions(b, attribute="0.5.1", package=None)
    d = _only(same_bits(a, b))
    assert (d.where, d.what) == ("/MDHistoWorkspace/nebula3d@version",
                                 "the attribute's value differs")


def test_only_the_stage_file_s_version_attribute_follows_the_side_records(pair):
    # A "version" anywhere else is compared by its bits.
    a, b = pair
    for folder, version in ((a, "0.5.0"), (b, "0.5.1")):
        _versions(folder, attribute=version, package=version)
        with _edit(folder) as fh:
            fh["NEBULA3D"].attrs["version"] = version
            fh["MDHistoWorkspace/data/mask"].attrs["version"] = version
    found = {d.where: d.what for d in same_bits(a, b)}
    assert found == {"/NEBULA3D@version": "the attribute's value differs",
                     "/MDHistoWorkspace/data/mask@version": "the attribute's value differs"}


def test_the_side_records_must_agree_but_for_the_version(pair):
    # Both sides run in one environment: another numpy is a difference.
    a, b = pair
    _versions(a, attribute="0.5.0", package="0.5.0", numpy_version="2.4.6")
    _versions(b, attribute="0.5.1", package="0.5.1", numpy_version="2.5.3")
    d = _only(same_bits(a, b))
    assert (d.file, d.where) == (SIDE_RECORD, "/numpy")
    assert d.what == "the two sides ran in different environments"
    assert d.detail == "numpy: '2.4.6' against '2.5.3'"


@pytest.mark.parametrize("record", [{"python": "3.12.0"}, {"nebula3d_version": 1}, []])
def test_a_side_record_without_a_version_could_not_be_compared(pair, record):
    a, b = pair
    _versions(a, attribute="0.5.0", package=None)
    _versions(b, attribute="0.5.0", package=None)
    for folder in (a, b):
        (folder / SIDE_RECORD).write_text(json.dumps(record))
    found = compare(a, b)
    assert found.verdict == "could not compare"
    assert {e.file for e in found.errors} == {SIDE_RECORD}


@pytest.mark.parametrize("record_in", ["", "demo"])
def test_a_side_record_covers_the_folders_below_it(tmp_path, record_in):
    # The gate compares side/ folders whose runner wrote side/demo/<leg>/...,
    # with its record in side/demo/.
    for side, version in (("a", "0.5.0"), ("b", "0.5.1")):
        _versions(_write(tmp_path / side / "demo" / "leg"), attribute=version, package=None)
        (tmp_path / side / record_in / SIDE_RECORD).write_text(
            json.dumps({"nebula3d_version": version}))
    found = compare(tmp_path / "a", tmp_path / "b")
    assert found.verdict == "identical", found.report()


def test_a_missing_dataset_group_or_attribute_is_reported(pair):
    a, b = pair
    with _edit(b) as fh:
        del fh["MDHistoWorkspace/data/mask"]
        del fh[SIGNAL].attrs["units"]
        fh.create_group("extra")
    found = {d.where: d.what for d in same_bits(a, b)}
    assert found == {"/MDHistoWorkspace/data/mask": "the dataset is only in A",
                     f"/{SIGNAL}@units": "the attribute is only in A",
                     "/extra": "the group is only in B"}


@pytest.mark.parametrize("value, what", [
    (float(np.nextafter(0.999, 1.0)), "the value differs"),
    (1, "float against int"),
    ("0.999", "float against str"),
])
def test_a_changed_json_value_is_reported(pair, value, what):
    a, b = pair
    (b / "vol_consistency.json").write_text(json.dumps(
        {"pearson_r": value, "n": 3, "even": None, "ok": True}))
    d = _only(same_bits(a, b))
    assert (d.file, d.where, d.differing) == ("vol_consistency.json", "/pearson_r", 1)
    assert what in d.detail
    if isinstance(value, float):
        assert d.max_abs_diff == value - 0.999 > 0


def test_json_keys_and_list_lengths_are_compared_and_key_order_is_not(pair):
    a, b = pair
    (b / "vol_consistency.json").write_text(json.dumps(
        {"ok": True, "even": None, "n": 3, "pearson_r": 0.999}, indent=2))
    assert same_bits(a, b) == []
    (b / "vol_consistency.json").write_text(json.dumps(
        {"pearson_r": 0.999, "n": 3, "even": None, "added": 1}))
    d = _only(same_bits(a, b))
    assert d.differing == 2 and "/added" in d.line() and "/ok" in d.line()
    diagnostics = json.loads((a / "vol_ringremoved_diagnostics.json").read_text())
    diagnostics["shells"].append({"q": 3.1})
    (b / "vol_ringremoved_diagnostics.json").write_text(json.dumps(diagnostics))
    assert any(d.where == "/shells" and "1 items against 2" in d.detail for d in same_bits(a, b))


@pytest.mark.parametrize("text_a, text_b, differs", [
    ("-0.0", "0.0", True),   # equal as numbers, not as bits
    ("NaN", "NaN", False),   # the same bits, unequal as numbers
    ("1e400", "Infinity", False),
])
def test_json_floats_are_compared_by_their_bits(pair, text_a, text_b, differs):
    a, b = pair
    for folder, text in ((a, text_a), (b, text_b)):
        (folder / "vol_consistency.json").write_text(
            f'{{"pearson_r": {text}, "n": 3, "even": null, "ok": true}}')
    found = same_bits(a, b)
    assert bool(found) == differs, [d.line() for d in found]
    if differs:
        assert _only(found).where == "/pearson_r"


def test_large_json_integers_are_reported_exactly(pair):
    a, b = pair
    for folder, n in ((a, 2**60), (b, 2**60 + 1)):
        (folder / "vol_consistency.json").write_text(json.dumps(
            {"pearson_r": 0.999, "n": n, "even": None, "ok": True}))
    d = _only(same_bits(a, b))
    assert d.max_abs_diff == 1 and "largest |a - b| = 1" in d.line()
    assert "sign of a zero" not in d.line()


def test_large_integers_in_a_dataset_are_reported_exactly(pair):
    a, b = pair
    for folder, n in ((a, 2**60), (b, 2**60 + 1)):
        with _edit(folder) as fh:
            fh.create_dataset("count", data=np.array([7, n], dtype=np.int64))
    d = _only(same_bits(a, b))
    assert (d.where, d.differing, d.max_abs_diff) == ("/count", 1, 1)
    assert "largest |a - b| = 1" in d.line() and "sign of a zero" not in d.line()


def test_a_difference_in_the_last_partial_block_is_found(pair, monkeypatch):
    # Datasets are read a block at a time; the last block is a partial one.
    from nebula3d.validation import same_bits as module

    monkeypatch.setattr(module, "_BLOCK_BYTES", 2 * 3 * 8)  # two rows of three float64
    a, b = pair
    rows = np.arange(15, dtype=np.float64).reshape(5, 3)
    for folder in (a, b):
        with _edit(folder) as fh:
            ds = fh.create_dataset("rows", data=rows)
            if folder == b:
                ds[0, 1] = -1.0  # the first block
                ds[4, 2] = -2.0  # the last, partial block
    d = _only(same_bits(a, b))
    assert (d.where, d.differing, d.total) == ("/rows", 2, 15)
    assert d.max_abs_diff == 16.0  # |14 - (-2)|


def test_a_string_s_encoding_is_compared(pair):
    # utf-8 and ascii text compare equal as numpy dtypes and as values.
    a, b = pair
    for folder, encoding in ((a, "utf-8"), (b, "ascii")):
        with _edit(folder) as fh:
            kind = h5py.string_dtype(encoding)
            fh.create_dataset("label", data="abc", dtype=kind)
            fh["label"].attrs.create("text", "abc", dtype=kind)
    found = {d.where: d.what for d in same_bits(a, b)}
    assert found == {"/label": "the dataset's dtype differs",
                     "/label@text": "the attribute's type differs"}


def test_an_attribute_s_stored_type_is_compared(pair):
    # A scalar of array type (3,)f8 reads back as a plain (3,) float64 array:
    # only the type as stored tells them apart.
    a, b = pair
    with _edit(a) as fh:
        kind = h5py.h5t.array_create(h5py.h5t.IEEE_F64LE, (3,))
        attr = h5py.h5a.create(fh.id, b"triple", kind, h5py.h5s.create(h5py.h5s.SCALAR))
        attr.write(np.array([1.0, 2.0, 3.0]), mtype=kind)
    with _edit(b) as fh:
        fh.attrs.create("triple", np.array([1.0, 2.0, 3.0]), dtype="f8")
    for folder in (a, b):  # the same values, the same dtype as read
        with h5py.File(folder / "vol_ringremoved.h5", "r") as fh:
            assert np.asarray(fh.attrs["triple"]).dtype == np.float64
    d = _only(same_bits(a, b))
    assert (d.where, d.what) == ("/@triple", "the attribute's type differs")


def test_text_and_numbers_of_another_type_differ_even_when_equal():
    # Variable-length values arrive as Python objects: 1 == 1.0 == True, but
    # their types differ.
    from nebula3d.validation.same_bits import _count_differing

    a = np.array([1, 1, "x", b"y"], dtype=object)
    b = np.array([1.0, True, "x", b"y"], dtype=object)
    assert _count_differing(a, b) == (2, None)
    assert _count_differing(a, a.copy()) == (0, None)


def test_only_the_instrument_map_s_date_is_skipped(pair):
    a, b = pair
    for folder, value in ((a, "1"), (b, "2")):
        with _edit(folder) as fh:
            fh.create_dataset("MDHistoWorkspace/experiment0/logs/run/date", data=value)
            fh.create_dataset("MDHistoWorkspace/other_map/date", data=value)
    found = {d.where for d in same_bits(a, b)}
    assert found == {"/MDHistoWorkspace/experiment0/logs/run/date",
                     "/MDHistoWorkspace/other_map/date"}


def test_an_extra_or_missing_file_is_reported(pair):
    a, b = pair
    (b / "extra.json").write_text("{}")
    (b / "vol_consistency.png").unlink()
    found = {d.file: d.what for d in same_bits(a, b)}
    assert found == {"extra.json": "the file is only in B",
                     "vol_consistency.png": "the file is only in A"}


def test_a_clock_field_is_skipped_only_where_it_is_listed(pair):
    a, b = pair
    # A skipped field must still be there on both sides.
    with _edit(b) as fh:
        del fh.attrs["file_time"]
        del fh[DATE]
    found = {d.where: d.what for d in same_bits(a, b)}
    assert found == {"/@file_time": "the attribute is only in A",
                     "/" + DATE: "the dataset is only in A"}


def test_a_clock_name_elsewhere_is_compared(tmp_path):
    a, b = _write(tmp_path / "a"), _write(tmp_path / "b")
    # timing_s is skipped in the ring diagnostics, at the top level: not in
    # another file, not deeper, and file_time only on the root group.
    for folder, seconds in ((a, 1.0), (b, 2.0)):
        (folder / "vol_consistency.json").write_text(json.dumps({"timing_s": seconds}))
        (folder / "vol_ringremoved_diagnostics.json").write_text(json.dumps(
            {"timing_s": seconds, "inner": {"timing_s": seconds}}))
        with _edit(folder) as fh:
            fh["NEBULA3D"].attrs["file_time"] = str(seconds)
    found = {(d.file, d.where) for d in same_bits(a, b)}
    assert found == {("vol_consistency.json", "/timing_s"),
                     ("vol_ringremoved_diagnostics.json", "/inner/timing_s"),
                     ("vol_ringremoved.h5", "/NEBULA3D@file_time")}


def test_another_file_is_compared_by_its_bytes_and_sub_folders_are_walked(pair):
    a, b = pair
    for folder, text in ((a, "one"), (b, "two")):
        (folder / "sub").mkdir()
        (folder / "sub" / "notes.txt").write_text(text)
    d = _only(same_bits(a, b))
    assert (d.file, d.what) == ("sub/notes.txt", "the bytes differ")


def test_the_command_exits_1_on_a_difference(pair, capsys):
    a, b = pair
    validation_main(["same-bits", str(a), str(b)])  # identical: returns
    assert "IDENTICAL" in capsys.readouterr().out
    with _edit(b) as fh:
        fh[SIGNAL][0, 0, 0] = -0.0
    with pytest.raises(SystemExit) as stop:
        validation_main(["same-bits", str(a), str(b)])
    assert stop.value.code == 1
    out = capsys.readouterr().out
    assert "NOT IDENTICAL: 1 differences" in out and SIGNAL in out


def _cli(a: Path, b: Path, capsys) -> tuple[int, str]:
    """The command's exit code and output."""
    try:
        validation_main(["same-bits", str(a), str(b)])
    except SystemExit as stop:
        code = int(stop.code)
    else:
        code = 0
    return code, capsys.readouterr().out


def test_two_empty_folders_are_not_a_pass(tmp_path, capsys):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    found = compare(a, b)
    assert found.verdict == "nothing compared" and found.exit_code == 2
    code, out = _cli(a, b, capsys)
    assert code == 2 and "NOTHING COMPARED" in out and "IDENTICAL" not in out


@pytest.mark.parametrize("kind", ["png", "json"])
def test_folders_without_a_dataset_are_not_a_pass(tmp_path, capsys, kind):
    # Figures whose bytes differ (not read), or JSON files alone: no dataset.
    a, b = tmp_path / "a", tmp_path / "b"
    for folder, text in ((a, "one"), (b, "two" if kind == "png" else "one")):
        folder.mkdir()
        (folder / f"f.{kind}").write_text(json.dumps({"x": text}))
    assert compare(a, b).verdict == "nothing compared"
    assert _cli(a, b, capsys)[0] == 2


def test_an_empty_folder_and_a_dangling_link_are_reported(pair):
    a, b = pair
    (a / "empty").mkdir()
    (a / "dangling.h5").symlink_to(a / "missing.h5")
    found = {d.file: d.what for d in same_bits(a, b)}
    assert found == {"empty": "the folder is only in A", "dangling.h5": "the file is only in A"}


def test_a_dangling_link_on_both_sides_could_not_be_compared(pair, capsys):
    a, b = pair
    for folder in (a, b):
        (folder / "dangling.json").symlink_to(folder / "missing.json")
    found = compare(a, b)
    assert found.verdict == "could not compare" and not found.differences
    assert [(e.file, e.what) for e in found.errors] == [("dangling.json", "could not compare")]
    assert _cli(a, b, capsys)[0] == 2


def _vlen_numbers(folder: Path, values: list[list[float]]) -> None:
    with _edit(folder) as fh:
        ds = fh.create_dataset("vlen", (len(values),), dtype=h5py.vlen_dtype(np.float64))
        for i, row in enumerate(values):
            ds[i] = np.asarray(row)


def _compound_with_text(folder: Path, text: str) -> None:
    kind = np.dtype([("a", "<f8"), ("s", h5py.string_dtype())])
    with _edit(folder) as fh:
        fh.create_dataset("compound", data=np.array([(1.0, text)], dtype=kind))


@pytest.mark.parametrize("make, values", [
    (_vlen_numbers, ([[1.0, 2.0], [3.0]], [[1.0, 2.5], [3.0]])),
    (_vlen_numbers, ([[1.0, 2.0], [3.0]], [[1.0, 2.0], [3.0]])),
    (_compound_with_text, ("x", "y")),
    (_compound_with_text, ("x", "x")),
])
def test_data_this_module_does_not_compare_is_never_a_pass(pair, capsys, make, values):
    # Variable-length numbers, compounds with variable-length fields: "could
    # not compare" (exit code 2) whether or not they differ, never "differ".
    a, b = pair
    make(a, values[0])
    make(b, values[1])
    found = compare(a, b)
    assert found.verdict == "could not compare" and not found.differences, found.report()
    assert found.errors[0].file == "vol_ringremoved.h5" and found.errors[0].where.startswith("/")
    code, out = _cli(a, b, capsys)
    assert code == 2 and "COULD NOT COMPARE" in out


@pytest.mark.parametrize("value_a, value_b, found", [
    (h5py.Empty("f8"), h5py.Empty("f8"), {}),
    (h5py.Empty("f8"), h5py.Empty("i8"),
     {"/empty": "the dataset's dtype differs", "/@empty": "the attribute's type differs"}),
    (h5py.Empty("f8"), np.float64(0.0),
     {"/empty": "the dataset's shape differs", "/@empty": "the attribute's shape differs"}),
])
def test_an_empty_value_is_compared_by_its_type(pair, value_a, value_b, found):
    # A null dataspace (h5py.Empty) holds no value: equal when the types are.
    a, b = pair
    for folder, value in ((a, value_a), (b, value_b)):
        with _edit(folder) as fh:
            fh.create_dataset("empty", data=value)
            fh.attrs.create("empty", value)
    result = compare(a, b)
    assert not result.errors, result.report()
    assert {d.where: d.what for d in result.differences} == found


def test_a_file_that_is_not_json_could_not_be_compared(pair):
    a, b = pair
    (b / "vol_consistency.json").write_text("{not json")
    found = compare(a, b)
    assert found.verdict == "could not compare"
    assert found.errors[0].file == "vol_consistency.json"


def test_a_folder_that_is_not_there_is_an_error(tmp_path, capsys):
    with pytest.raises(NotADirectoryError):
        same_bits(_write(tmp_path / "a"), tmp_path / "missing")
    # On the command line: "could not compare" (2), never "different" (1).
    code, _ = _cli(tmp_path / "a", tmp_path / "missing", capsys)
    assert code == 2


@pytest.fixture
def runner(monkeypatch):
    """scripts/same_bits_run.py, loaded as a module."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "same_bits_run.py"
    spec = importlib.util.spec_from_file_location("same_bits_run", script)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # its dataclasses look it up
    spec.loader.exec_module(module)
    return module


#: What the demo's default run writes, as pipeline_paths names it.
DEFAULT_RUN_FILES = (
    "{stem}_ringremoved.h5",
    "{stem}_ringremoved_diagnostics.json",
    "{stem}_ringremoved_braggpunched.h5",
    "{stem}_ringremoved_braggpunched_profile.json",
    "{stem}_ringremoved_braggpunched_backfilled.h5",
    "{stem}_ringremoved_braggpunched_backfilled_flattened.h5",
    "{stem}_ringremoved_braggpunched_backfilled_delta_pdf.h5",
    "{stem}_ringremoved_braggpunched_backfilled_delta_pdf_consistency.json",
    "{stem}_ringremoved_braggpunched_backfilled_delta_pdf_consistency.png",
)


def test_each_run_states_the_files_it_writes(runner):
    legs = {leg.name: leg for leg in runner.DEMO_LEGS}
    for name in ("default", "low-memory", "browser-float32"):
        assert set(legs[name].files) == set(DEFAULT_RUN_FILES), name
    for name in ("second-settings", "second-settings-lowmem"):
        assert set(legs[name].files) == {*DEFAULT_RUN_FILES, "{stem}_symmetrized.h5"}, name
    assert legs["preflight"].files == tuple(f"{r}.json" for r in PREFLIGHT_RECORDS)
    # A volume of one's own: the stages its settings switch on.
    run, preflight = runner.input_legs({"punch_enabled": False, "rings_model": "patched"})
    assert set(run.files) == {f for f in DEFAULT_RUN_FILES
                              if "braggpunched." not in f and "_profile" not in f
                              and "_diagnostics" not in f}
    assert preflight.files == legs["preflight"].files


def _touch(folder: Path, names) -> None:
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("")


def test_the_output_check_reports_a_file_missing_or_not_stated(runner, tmp_path, capsys):
    out = tmp_path / "out"
    stem = "synthetic_rocksalt_81x81x81"
    expected = runner.expected_files(runner.DEMO_LEGS, stem, shared_input=None)
    assert SIDE_RECORD in expected and len(expected) == 1 + 5 * 9 + 2 + 5
    own = f"demo-input/raw/{stem}.nxs"
    assert runner.expected_files(runner.DEMO_LEGS, stem, shared_input=None,
                                 own_demo=own) == expected | {own}
    _touch(out, expected)
    args = ["--out", str(out), "--n", "81", "--demo-root", str(tmp_path / "input"),
            "--check-outputs"]
    assert runner.main(args) == 0
    (out / "default" / f"{stem}_ringremoved.h5").unlink()
    (out / "preflight" / "extra.json").write_text("{}")
    assert runner.main(args) == 2
    err = capsys.readouterr().err
    assert f"missing: default/{stem}_ringremoved.h5" in err
    assert "not stated: preflight/extra.json" in err
    assert runner.check_outputs(tmp_path / "nowhere", expected) == [
        f"{tmp_path / 'nowhere'} is not a folder"]


def test_each_side_builds_its_own_demo_to_be_compared(runner, tmp_path):
    # --own-demo: the side's package builds the demo into the runs' folder (a
    # change to the demo is then compared), while the runs read the shared one.
    out, shared = tmp_path / "out", tmp_path / "shared"
    args = ["--out", str(out), "--n", "41", "--demo-root", str(shared), "--own-demo",
            "--legs", "default"]
    assert runner.main(args) == 0
    name = "synthetic_rocksalt_41x41x41.nxs"
    own, read = out / "demo-input" / "raw" / name, shared / "raw" / name
    assert own.is_file() and read.is_file()
    assert runner.main([*args, "--check-outputs"]) == 0
    own.unlink()
    assert runner.main([*args, "--check-outputs"]) == 2
    # Two builds of the demo by one package are identical but for their clock
    # fields: what makes the side's own build worth comparing.
    for side in ("a", "b"):
        (tmp_path / side).mkdir()
        nebula3d.save(demo_volume(41), tmp_path / side / name)
    found = compare(tmp_path / "a", tmp_path / "b")
    assert found.verdict == "identical", found.report()
    assert found.skipped == {"attribute file_time": 1, "dataset instrument_parameter_map/date": 1}
    with pytest.raises(SystemExit):  # a volume of one's own has no demo to build
        runner.main(["--out", str(out), "--input", str(read), "--own-demo"])


def test_an_empty_run_folder_fails_the_output_check(runner, tmp_path):
    (tmp_path / "out").mkdir()
    assert runner.main(["--out", str(tmp_path / "out"), "--demo-root", str(tmp_path),
                        "--check-outputs"]) == 2


def _stage_file(path: Path, dtype: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as fh:
        group = fh.create_group("MDHistoWorkspace/nebula3d")
        if dtype is not None:
            group.attrs["dtype"] = dtype


def test_a_run_s_files_must_record_its_precision(runner, tmp_path):
    legs = {leg.name: leg for leg in runner.DEMO_LEGS}
    _stage_file(tmp_path / "browser-float32" / "a.h5", "float32")
    _stage_file(tmp_path / "default" / "a.h5", "float64")
    runner.check_precision(legs["browser-float32"], tmp_path / "browser-float32")
    runner.check_precision(legs["default"], tmp_path / "default")
    # A float32 run that ran in float64 (its precision line dropped) fails.
    with pytest.raises(SystemExit, match="records precision 'float64', not 'float32'"):
        runner.check_precision(legs["browser-float32"], tmp_path / "default")
    _stage_file(tmp_path / "none" / "a.h5", None)
    with pytest.raises(SystemExit, match="records precision None"):
        runner.check_precision(legs["default"], tmp_path / "none")
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit, match="wrote no .h5 file"):
        runner.check_precision(legs["default"], tmp_path / "empty")


def test_shell_floors_without_a_flattened_output_fail_the_run(runner, tmp_path):
    preflight = next(leg for leg in runner.DEMO_LEGS if leg.name == "preflight")
    with pytest.raises(SystemExit, match="which run 'default' did not write"):
        runner.run_leg(preflight, tmp_path / "demo.nxs", tmp_path)
    assert not (tmp_path / "preflight").exists()


def test_the_runner_holds_every_mode_of_the_demo(runner):
    # scripts/same_bits_run.py's demo runs: native, low-memory, and low-memory
    # in float32, the browser's precision (webbridge._BROWSER_PRECISION); the
    # second settings (which share over the symmetry average's orbits) native
    # and in low-memory mode.
    legs = {leg.name: leg for leg in runner.DEMO_LEGS}
    assert set(legs) == {"default", "low-memory", "browser-float32", "second-settings",
                         "second-settings-lowmem", "preflight"}
    browser = legs["browser-float32"]
    assert browser.kind == "pipeline" and browser.precision == "float32"
    assert browser.env == {"NEBULA3D_LOW_MEMORY": "1"} and not browser.settings
    assert legs["low-memory"].precision is None and legs["default"].precision is None
    lean = legs["second-settings-lowmem"]
    assert lean.kind == "pipeline" and lean.precision is None
    assert lean.env == {"NEBULA3D_LOW_MEMORY": "1"}
    assert lean.settings == legs["second-settings"].settings == runner.SECOND_SETTINGS
    assert lean.settings["symmetry_average_enabled"] is True
    import nebula3d as package

    record = runner.side_record()
    assert record["nebula3d_version"] == package.__version__
    assert {"python", "numpy", "scipy", "h5py", "hdf5"} <= set(record)


# ---------------------------------------------------------------------------
# The pipeline against itself, on the demo
# ---------------------------------------------------------------------------
#: The demo's grid points per axis in these runs (8m + 1 keeps every node on
#: a voxel): small for the suite's time, and large enough that the ring stage's
#: slabs run on threads and the UB check finds its peaks.
N = 81

#: The thread counts held against the default run: the ring test's slabs, the
#: ring stage's planes (both passes), the symmetry sharing's blocks of H
#: planes (in the run averaged over mmm), the backfill's Laplace batches
#: (in the run with many) and the symmetry average's slabs (in the run
#: with many) run on up to that many, as far as the machine's
#: cores go (CI's runners have 4: the higher counts are checked
#: locally with make same-bits, docs/development.md). The switch is
#: NEBULA3D_THREADS, set here through its old names (NEBULA3D_RING_THREADS,
#: NEBULA3D_RING_WORKERS).
THREAD_COUNTS = (1, 2, 4, 8, 12)

#: THREAD_COUNTS as test parameters. Pyodide has no threads: there every count
#: runs the 1-thread loop, so the counts above 1 would repeat the 1-thread run
#: and run natively only.
_THREAD_PARAMS = [pytest.param(threads, marks=pytest.mark.skipif(
    sys.platform == "emscripten" and threads > 1,
    reason="Pyodide has one thread: every count is the 1-thread run, held at 1"))
    for threads in THREAD_COUNTS]


def _thread_env(threads: int) -> dict[str, str]:
    return {"NEBULA3D_RING_THREADS": str(threads), "NEBULA3D_RING_WORKERS": str(threads)}


@pytest.fixture(scope="module")
def demo_raw(tmp_path_factory) -> Path:
    raw = tmp_path_factory.mktemp("same-bits-demo") / "demo.nxs"
    nebula3d.save(demo_volume(N), raw)
    return raw


def _run(raw: Path, out: Path) -> Path:
    run_pipeline(raw, PipelineParams(), proc_dir=out)
    return out


def _counting_slab_workers(used: list[int], workers=None):
    """``ring_isotropy._slab_workers`` (or *workers*), noting in *used* each
    count it gives."""
    slab_workers = workers or ring_isotropy._slab_workers

    def counted(*args, **kwargs):
        used.append(slab_workers(*args, **kwargs))
        return used[-1]

    return counted


#: The thread counts the default run's ring stage read its slabs on.
_DEFAULT_RUN_THREADS: list[int] = []
#: The thread counts the default run's ring stage ran its planes on.
_DEFAULT_RUN_PLANE_THREADS: list[int] = []


@pytest.fixture(scope="module")
def default_run(demo_raw, tmp_path_factory) -> Path:
    """The pipeline with its defaults and the default thread count."""
    patch = pytest.MonkeyPatch()
    patch.setattr(ring_isotropy, "_slab_workers", _counting_slab_workers(_DEFAULT_RUN_THREADS))
    patch.setattr(pooled_rings, "_plane_workers", _counting_slab_workers(
        _DEFAULT_RUN_PLANE_THREADS, pooled_rings._plane_workers))
    try:
        return _run(demo_raw, tmp_path_factory.mktemp("same-bits-default"))
    finally:
        patch.undo()


def _assert_identical(a: Path, b: Path) -> None:
    found = compare(a, b)
    assert found.verdict == "identical", found.report()  # something compared, nothing differs
    assert found.datasets > 0 and found.json_files >= 3


def test_the_pipeline_run_twice_is_identical(demo_raw, default_run, tmp_path):
    _assert_identical(default_run, _run(demo_raw, tmp_path / "again"))


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
def test_a_thread_count_is_identical_to_the_default(demo_raw, default_run, tmp_path,
                                                   monkeypatch, threads):
    for name, value in _thread_env(threads).items():
        monkeypatch.setenv(name, value)
    used: list[int] = []
    planes: list[int] = []
    monkeypatch.setattr(ring_isotropy, "_slab_workers", _counting_slab_workers(used))
    monkeypatch.setattr(pooled_rings, "_plane_workers",
                        _counting_slab_workers(planes, pooled_rings._plane_workers))
    _assert_identical(default_run, _run(demo_raw, tmp_path / f"threads-{threads}"))
    # The setting was read: the ring stage's slabs ran on no more threads, and
    # its planes on that many, as far as the cores go (N planes a pass).
    assert used and max(used) <= threads
    assert planes == [min(threads, os.cpu_count() or 1)]


def _load_runner(patch: pytest.MonkeyPatch):
    """scripts/same_bits_run.py, loaded as a module (as the runner fixture)."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "same_bits_run.py"
    spec = importlib.util.spec_from_file_location("same_bits_run", script)
    module = importlib.util.module_from_spec(spec)
    patch.setitem(sys.modules, spec.name, module)  # its dataclasses look it up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def symmetric_params() -> PipelineParams:
    """The runner's second-settings run: the demo averaged over mmm, so the
    stages after it share over the orbits (GridSymmetry.orbit_any and
    orbit_mean's row path), which the defaults do not."""
    patch = pytest.MonkeyPatch()
    try:
        runner = _load_runner(patch)
        return runner.build_params(runner.SECOND_SETTINGS)
    finally:
        patch.undo()


#: The thread counts the default symmetric run shared its blocks of H planes on.
_DEFAULT_RUN_BLOCK_THREADS: list[int] = []


@pytest.fixture(scope="module")
def default_symmetric_run(demo_raw, symmetric_params, tmp_path_factory) -> Path:
    """The symmetric run at the default thread count."""
    patch = pytest.MonkeyPatch()
    patch.setattr(symmetry, "_block_threads", _counting_slab_workers(
        _DEFAULT_RUN_BLOCK_THREADS, symmetry._block_threads))
    try:
        out = tmp_path_factory.mktemp("same-bits-symmetric")
        run_pipeline(demo_raw, copy.deepcopy(symmetric_params), proc_dir=out)
        return out
    finally:
        patch.undo()


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
def test_a_thread_count_shares_over_symmetry_as_the_default(
        demo_raw, symmetric_params, default_symmetric_run, tmp_path, monkeypatch, threads):
    for name, value in _thread_env(threads).items():
        monkeypatch.setenv(name, value)
    blocks: list[int] = []
    monkeypatch.setattr(symmetry, "_block_threads",
                        _counting_slab_workers(blocks, symmetry._block_threads))
    out = tmp_path / f"symmetric-threads-{threads}"
    run_pipeline(demo_raw, copy.deepcopy(symmetric_params), proc_dir=out)
    _assert_identical(default_symmetric_run, out)
    # The setting was read: the blocks ran on that many threads, as far as the
    # cores and the blocks go (orbit_any's of 16 planes, orbit_mean's of 8).
    assert blocks and max(blocks) == min(threads, os.cpu_count() or 1, -(-N // 8))


#: The backfill's batch size in the batched run: the demo's unknowns (one
#: batch at the default size) in 17 batches, no block past the size.
BATCH_UNKNOWNS = 1_000

#: The thread counts the default batched run solved its batches on.
_DEFAULT_RUN_BATCH_THREADS: list[int] = []


def _batched_backfill(patch: pytest.MonkeyPatch) -> None:
    """The pipeline's backfill with at most BATCH_UNKNOWNS unknowns a batch."""
    fill = bragg_fill.backfill_bragg

    def batched(*args, **kwargs):
        return fill(*args, laplace_max_unknowns=BATCH_UNKNOWNS, **kwargs)

    patch.setattr(pipeline, "backfill_bragg", batched)


@pytest.fixture(scope="module")
def default_batched_run(demo_raw, tmp_path_factory) -> Path:
    """The defaults at the default thread count, the backfill in many batches."""
    patch = pytest.MonkeyPatch()
    _batched_backfill(patch)
    patch.setattr(bragg_fill, "_batch_threads", _counting_slab_workers(
        _DEFAULT_RUN_BATCH_THREADS, bragg_fill._batch_threads))
    try:
        return _run(demo_raw, tmp_path_factory.mktemp("same-bits-batched"))
    finally:
        patch.undo()


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
def test_a_thread_count_fills_its_batches_as_the_default(demo_raw, default_batched_run, tmp_path,
                                                         monkeypatch, threads):
    for name, value in _thread_env(threads).items():
        monkeypatch.setenv(name, value)
    _batched_backfill(monkeypatch)
    batches: list[int] = []
    monkeypatch.setattr(bragg_fill, "_batch_threads",
                        _counting_slab_workers(batches, bragg_fill._batch_threads))
    _assert_identical(default_batched_run, _run(demo_raw, tmp_path / f"batched-{threads}"))
    # The setting was read: the batches ran on that many threads, as far as
    # the cores go (17 batches).
    assert batches == [min(threads, os.cpu_count() or 1)]


#: The voxels a slab of the symmetry average holds in the run with many: 4 H
#: planes, so the demo's average (one slab at the default size) has 21.
SLAB_VOXELS = 4 * N * N

#: The thread counts the default run with many slabs asked for, the threads
#: its slabs ran on, and what the check of the grid's index maps gave.
_DEFAULT_RUN_SLAB_THREADS: list[int] = []
_DEFAULT_RUN_SLAB_UNITS: set[str] = set()
_DEFAULT_RUN_SLAB_GROUP: list[bool] = []


def _small_slabs(patch: pytest.MonkeyPatch, units: set[str], group: list[bool]) -> None:
    """The pipeline's symmetry average with SLAB_VOXELS voxels a slab; the
    names of the threads its slabs run on are added to *units*, and what
    its check of the grid's index maps gives to *group*. The thread count
    ``_slab_threads`` gives is not where the slabs run: the average takes
    the serial loop after it when the maps are no group."""
    average, terms, check = (symmetry.symmetry_average, symmetry.orbit_terms,
                             symmetry.index_maps_not_a_group)

    def in_small_slabs(*args, **kwargs):
        return average(*args, slab_voxels=SLAB_VOXELS, **kwargs)

    def noted_terms(*args, **kwargs):      # a slab's sums: called once in each unit
        units.add(threading.current_thread().name)
        return terms(*args, **kwargs)

    def noted_check(sym):                  # why the maps are no group, None when they are
        why = check(sym)
        group.append(why is None)
        return why

    patch.setattr(pipeline, "symmetry_average", in_small_slabs)
    patch.setattr(symmetry, "orbit_terms", noted_terms)
    patch.setattr(symmetry, "index_maps_not_a_group", noted_check)


@pytest.fixture(scope="module")
def default_small_slab_run(demo_raw, symmetric_params, tmp_path_factory) -> Path:
    """The symmetric run at the default thread count, its average in many slabs."""
    patch = pytest.MonkeyPatch()
    _small_slabs(patch, _DEFAULT_RUN_SLAB_UNITS, _DEFAULT_RUN_SLAB_GROUP)
    patch.setattr(symmetry, "_slab_threads", _counting_slab_workers(
        _DEFAULT_RUN_SLAB_THREADS, symmetry._slab_threads))
    try:
        out = tmp_path_factory.mktemp("same-bits-slabs")
        run_pipeline(demo_raw, copy.deepcopy(symmetric_params), proc_dir=out)
        return out
    finally:
        patch.undo()


@pytest.mark.parametrize("threads", _THREAD_PARAMS)
def test_a_thread_count_averages_its_slabs_as_the_default(
        demo_raw, symmetric_params, default_small_slab_run, tmp_path, monkeypatch, threads):
    for name, value in _thread_env(threads).items():
        monkeypatch.setenv(name, value)
    units: set[str] = set()
    group: list[bool] = []
    _small_slabs(monkeypatch, units, group)
    slabs: list[int] = []
    monkeypatch.setattr(symmetry, "_slab_threads",
                        _counting_slab_workers(slabs, symmetry._slab_threads))
    out = tmp_path / f"slabs-threads-{threads}"
    run_pipeline(demo_raw, copy.deepcopy(symmetric_params), proc_dir=out)
    _assert_identical(default_small_slab_run, out)
    # The setting was read: the average asked for that many threads, as far
    # as the cores go (21 slabs) ...
    want = min(threads, os.cpu_count() or 1)
    assert slabs == [want]
    # ... and its slabs ran there: on the pool's threads, no more than that
    # many (the demo grid's index maps are a group, so the average does not
    # take the serial loop), or on this thread when one is asked for.
    if want > 1:
        assert group == [True]
        assert units and all(name.startswith("nebula3d-unit") for name in units)
        assert len(units) <= want
    else:
        assert units == {threading.current_thread().name}


@pytest.mark.skipif(sys.platform == "emscripten" or (os.cpu_count() or 1) < 2,
                    reason="one thread is all there is")
def test_the_default_run_uses_more_than_one_thread(default_run):
    # Else the comparison above would hold one thread against one thread.
    assert _DEFAULT_RUN_THREADS and max(_DEFAULT_RUN_THREADS) > 1
    assert _DEFAULT_RUN_PLANE_THREADS and min(_DEFAULT_RUN_PLANE_THREADS) > 1


@pytest.mark.skipif(sys.platform == "emscripten" or (os.cpu_count() or 1) < 2,
                    reason="one thread is all there is")
def test_the_default_symmetric_run_shares_on_more_than_one_thread(default_symmetric_run):
    # Else the comparison above would hold one thread against one thread.
    assert _DEFAULT_RUN_BLOCK_THREADS and min(_DEFAULT_RUN_BLOCK_THREADS) > 1


@pytest.mark.skipif(sys.platform == "emscripten" or (os.cpu_count() or 1) < 2,
                    reason="one thread is all there is")
def test_the_default_batched_run_fills_on_more_than_one_thread(default_batched_run):
    # Else the comparison above would hold one thread against one thread.
    assert _DEFAULT_RUN_BATCH_THREADS and min(_DEFAULT_RUN_BATCH_THREADS) > 1


@pytest.mark.skipif(sys.platform == "emscripten" or (os.cpu_count() or 1) < 2,
                    reason="one thread is all there is")
def test_the_default_run_averages_its_slabs_on_more_than_one_thread(default_small_slab_run):
    # Else the comparison above would hold one thread against one thread: the
    # average asked for several threads, found the demo grid's index maps a
    # group, and ran its slabs on the pool's threads.
    assert _DEFAULT_RUN_SLAB_THREADS and min(_DEFAULT_RUN_SLAB_THREADS) > 1
    assert _DEFAULT_RUN_SLAB_GROUP == [True]
    assert _DEFAULT_RUN_SLAB_UNITS
    assert all(name.startswith("nebula3d-unit") for name in _DEFAULT_RUN_SLAB_UNITS)


def test_the_float32_run_computes_in_float32(runner, demo_raw, tmp_path, monkeypatch):
    # The runner's browser-float32 run, through its own code: its files record
    # float32 (else run_leg stops), and its values are float32's.
    leg = next(leg for leg in runner.DEMO_LEGS if leg.name == "browser-float32")
    for name, value in leg.env.items():
        monkeypatch.setenv(name, value)
    runner.run_leg(leg, demo_raw, tmp_path)
    written = sorted((tmp_path / leg.name).glob("*_flattened.h5"))
    with h5py.File(written[0], "r") as fh:
        signal = fh["MDHistoWorkspace/data/signal"][()]
    finite = signal[np.isfinite(signal)]
    assert finite.size and np.array_equal(finite, finite.astype(np.float32))


def test_low_memory_mode_run_twice_is_identical(demo_raw, tmp_path, monkeypatch):
    # Low-memory mode against itself: against the native run it is known to
    # differ at about 1e-14, which this does not assert.
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    _assert_identical(_run(demo_raw, tmp_path / "one"), _run(demo_raw, tmp_path / "two"))


def test_the_preflight_records_computed_twice_are_identical(demo_raw, default_run, tmp_path):
    from nebula3d.pipeline import pipeline_paths

    made = pipeline_paths(demo_raw, proc_dir=default_run)
    for name in ("one", "two"):
        written = write_preflight_records(demo_raw, tmp_path / name, flattened=made.flattened,
                                          before_flatten=made.backfilled)
        assert tuple(written) == PREFLIGHT_RECORDS
    found = compare(tmp_path / "one", tmp_path / "two")
    # JSON files alone: "nothing compared" as a verdict (no dataset), so the
    # records are counted here, and nothing may differ or fail.
    assert found.identical and found.verdict == "nothing compared", found.report()
    assert found.json_files == len(PREFLIGHT_RECORDS)
    # The two records that hold a clock were met.
    assert found.skipped == {"json key timing_s": 1, "json key seconds": 1}
