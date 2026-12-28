# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A volume that records no unit cell gives a ΔPDF in units of a, b and c.

NEBULA3D reads a UB equal to the identity as "no cell".  Its distances cannot
be given in Å; they had been 6.283 (2π) times the number of cells, labelled Å.

The known answer: an intensity cos 2π(2h + k) has its ΔPDF at ±(2, 1, 0), two
steps of a and one of b, whatever the cell.
"""

from __future__ import annotations

import shutil

import h5py
import numpy as np
import pytest

from nebula3d.analysis import compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.io import load, load_delta_pdf, save, save_delta_pdf
from nebula3d.io.delta_pdf_file import DeltaPdfUnitsError
from nebula3d.pipeline import PipelineParams, resume_plan, run_pipeline
from nebula3d.utils import ub_from_lattice

CELL = (4.0, 5.0, 6.0, 90.0, 90.0, 90.0)
TWO_PI = 2.0 * np.pi


def _volume(ub, n=41):
    """Intensity 1 + ½·cos 2π(2h + k) on ±2 r.l.u., with a little noise."""
    ax = np.linspace(-2.0, 2.0, n)
    h, k = ax[:, None, None], ax[None, :, None]
    data = np.broadcast_to(1.0 + 0.5 * np.cos(2 * np.pi * (2 * h + k)), (n, n, n))
    data = data + 1e-6 * np.random.default_rng(0).standard_normal(data.shape)
    vol = HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2), sigma=np.ones_like(data))
    vol.ub_matrix = np.array(ub, dtype=np.float64)
    return vol


def _strongest(data, axes):
    """The position of the strongest voxel away from the origin."""
    d = np.abs(np.array(data))
    c = [int(np.argmin(np.abs(a))) for a in axes]
    d[tuple(slice(i - 2, i + 3) for i in c)] = 0.0
    at = np.unravel_index(int(d.argmax()), d.shape)
    v = np.array([a[i] for a, i in zip(axes, at)])
    return v if v[0] > 0 else -v


def _axes(p):
    return p.x_axis, p.y_axis, p.z_axis


def test_without_a_cell_the_transform_is_in_units_of_a_b_c():
    got = compute_delta_pdf(_volume(np.eye(3)))
    step = got.x_axis[1] - got.x_axis[0]
    assert _strongest(got.data, _axes(got)) == pytest.approx([2.0, 1.0, 0.0], abs=0.51 * step)
    # Δh = 0.1, so the ΔPDF reaches 1/(2·Δh) = 5 steps of a
    assert abs(got.x_axis[0]) == pytest.approx(5.0, rel=0.02)


def test_with_a_cell_the_transform_is_in_angstrom():
    vol = _volume(ub_from_lattice(*CELL))
    got, none = compute_delta_pdf(vol), compute_delta_pdf(_volume(np.eye(3)))
    assert _strongest(got.data, _axes(got)) == pytest.approx([8.0, 5.0, 0.0], abs=0.6)
    for axis, cells, length in zip(_axes(got), _axes(none), CELL):
        np.testing.assert_allclose(axis, cells * length, rtol=1e-12, atol=1e-12)


def test_a_cube_of_two_pi_typed_as_a_cell_keeps_its_cell():
    """6.283185307 Å is not 2π to the last digit: a cell like any other."""
    got = compute_delta_pdf(_volume(ub_from_lattice(*(6.283185307,) * 3, 90, 90, 90)))
    assert _strongest(got.data, _axes(got)) == pytest.approx(
        [2 * TWO_PI, TWO_PI, 0.0], abs=0.8)


def _save(path, ub, *, r_band="0,6"):
    pdf = compute_delta_pdf(_volume(ub))
    save_delta_pdf(path, pdf.data, *_axes(pdf), ub_matrix=ub, logs={"r_band": r_band})
    return pdf


def _dim_units(path):
    with h5py.File(path) as f:
        units = [f[f"MDHistoWorkspace/data/D{i}"].attrs["units"] for i in (2, 1, 0)]
        band = f["MDHistoWorkspace/experiment0/logs/r_band/value"].attrs["units"]
    return [u.decode() if isinstance(u, bytes) else str(u) for u in (*units, band)]


def test_the_file_says_its_units(tmp_path):
    pdf = _save(tmp_path / "none.h5", np.eye(3))
    assert _dim_units(tmp_path / "none.h5") == ["a", "b", "c", "a, taking a = b = c"]
    back = load_delta_pdf(tmp_path / "none.h5")
    assert back.units == ("a", "b", "c") and back.cell is None
    np.testing.assert_array_equal(back.ub_matrix, np.eye(3))  # how a file says it has none
    for got, want in zip(_axes(back), _axes(pdf)):
        np.testing.assert_array_equal(got, want)
    assert back.logs["r_band"] == "0,6"

    _save(tmp_path / "cell.h5", ub_from_lattice(*CELL))
    assert _dim_units(tmp_path / "cell.h5") == ["Angstrom"] * 4
    back = load_delta_pdf(tmp_path / "cell.h5")
    assert back.units == ("Å", "Å", "Å")
    assert back.cell == pytest.approx(CELL)


def _as_before(path):
    """The file as earlier versions wrote it without a cell: 2π times the
    cells along every axis, called Angstrom."""
    with h5py.File(path, "r+") as f:
        root = f["MDHistoWorkspace"]
        for d in ("D0", "D1", "D2"):
            root[f"data/{d}"][...] *= TWO_PI
            root[f"data/{d}"].attrs["units"] = "Angstrom"
            root[f"nebula3d/{d}_centers"][...] *= TWO_PI


def test_an_earlier_file_without_a_cell_is_read_in_units_of_a_b_c(tmp_path):
    path = tmp_path / "old.h5"
    pdf = _save(path, np.eye(3), r_band="0,37.6991118431")
    _as_before(path)
    for read_data in (True, False):
        back = load_delta_pdf(path, read_data=read_data)
        assert back.units == ("a", "b", "c") and back.cell is None
        for got, want in zip(_axes(back), _axes(pdf)):
            np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-12)
        assert [float(v) for v in str(back.logs["r_band"]).split(",")] == pytest.approx([0, 6])


@pytest.mark.parametrize("r_band", ["0,six", "damaged", "0,"])
def test_a_damaged_r_band_does_not_stop_an_earlier_file(tmp_path, r_band):
    """It is a record beside the ΔPDF: left out, since its numbers cannot be
    brought to units of a, b, c."""
    path = tmp_path / "old.h5"
    _save(path, np.eye(3), r_band=r_band)
    _as_before(path)
    back = load_delta_pdf(path)
    assert back.units == ("a", "b", "c") and "r_band" not in back.logs


def _set_units(path, units):
    with h5py.File(path, "r+") as f:
        for d, unit in zip(("D2", "D1", "D0"), units):
            attrs = f[f"MDHistoWorkspace/data/{d}"].attrs
            del attrs["units"]
            if unit is not None:
                attrs["units"] = unit


@pytest.mark.parametrize("units", [
    ("Angstrom", None, "Angstrom"), (None, "Angstrom", ""), ("Å", "Å", "Å"),
    ("angstrom", "Angstrom", None),
])
def test_an_earlier_file_with_a_unit_missing_takes_what_the_others_say(tmp_path, units):
    """2π Å to a cell on the axis without a unit too: it was read 2π too long."""
    path = tmp_path / "old.h5"
    pdf = _save(path, np.eye(3), r_band="0,37.6991118431")
    _as_before(path)
    _set_units(path, units)
    back = load_delta_pdf(path)
    assert back.units == ("a", "b", "c")
    for got, want in zip(_axes(back), _axes(pdf)):
        np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-12)
    assert [float(v) for v in str(back.logs["r_band"]).split(",")] == pytest.approx([0, 6])


def test_a_new_file_with_a_unit_missing_takes_what_the_others_say(tmp_path):
    path = tmp_path / "none.h5"
    pdf = _save(path, np.eye(3))
    _set_units(path, ("a", None, "c"))
    back = load_delta_pdf(path)
    assert back.units == ("a", "b", "c")
    np.testing.assert_array_equal(back.y_axis, pdf.y_axis)


@pytest.mark.parametrize("ub, units", [
    ("none", ("a", "Angstrom", "c")), ("none", ("Angstrom", "Angstrom", "nm")),
    ("none", (None, None, None)), ("none", ("b", "a", "c")), ("none", ("a", "b", "nm")),
    ("cell", ("a", "b", "c")), ("cell", ("Angstrom", "b", "Angstrom")),
    ("cell", ("a", None, "c")),
])
def test_units_that_contradict_one_another_are_refused_with_the_reason(tmp_path, ub, units):
    path = tmp_path / "made_up.h5"
    _save(path, np.eye(3) if ub == "none" else ub_from_lattice(*CELL))
    _set_units(path, units)
    for read_data in (True, False):
        with pytest.raises(DeltaPdfUnitsError, match="do not say whether they are in Å"):
            load_delta_pdf(path, read_data=read_data)


@pytest.mark.parametrize("units", [(None, None, None), ("Angstrom", None, "Angstrom"),
                                   ("Å", "nm", "Angstrom")])
def test_with_a_cell_a_missing_or_foreign_unit_is_read_as_before(tmp_path, units):
    path = tmp_path / "cell.h5"
    pdf = _save(path, ub_from_lattice(*CELL))
    _set_units(path, units)
    back = load_delta_pdf(path)
    assert back.units == ("Å", "Å", "Å") and back.cell == pytest.approx(CELL)
    np.testing.assert_array_equal(back.y_axis, pdf.y_axis)


def test_the_page_is_told_the_reason(tmp_path):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig

    for name in ("raw", "processed"):
        (tmp_path / name).mkdir()
    path = tmp_path / "processed" / "made_up_delta_pdf.h5"
    _save(path, np.eye(3))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    [found] = [s["volume_id"] for d in client.get("/api/datasets").json()
               for s in d["stages"] if s["name"] == "delta_pdf" and s["exists"]]
    assert client.get(f"/api/deltapdf/{found}/meta").status_code == 200
    _set_units(path, ("a", "Angstrom", "c"))
    asked = {what: client.get(f"/api/deltapdf/{found}/{what}")
             for what in ("meta", "slice?plane=xy", "features")}
    for what, body in (("pair-signal", {"diffs": [[1, 0, 0]], "lat": [1, 1, 1]}),
                       ("correlation-lengths", {})):
        asked[what] = client.post(f"/api/deltapdf/{found}/{what}", json=body)
    for what, r in asked.items():
        assert r.status_code == 422, what
        assert r.json()["detail"] == (
            "made_up_delta_pdf.h5: the units of its x, y and z axes ('a', 'Angstrom', 'c') do "
            "not say whether they are in Å or in units of a, b and c, and the file records no "
            "unit cell. Compute the ΔPDF again.")


def test_a_file_from_elsewhere_that_records_no_ub_stays_in_angstrom(tmp_path):
    """Its axes say Angstrom and nothing in it says that no cell was known."""
    path = tmp_path / "elsewhere.h5"
    pdf = compute_delta_pdf(_volume(ub_from_lattice(*CELL)))
    save_delta_pdf(path, pdf.data, *_axes(pdf))
    back = load_delta_pdf(path)
    assert back.units == ("Å", "Å", "Å") and back.cell is None
    np.testing.assert_array_equal(back.x_axis, pdf.x_axis)


@pytest.mark.parametrize("cell", [None, CELL])
def test_a_saved_delta_pdf_is_made_again_only_without_a_cell(tmp_path, monkeypatch, cell):
    import dataclasses

    import nebula3d
    from nebula3d import stages

    raw = tmp_path / "made_up.h5"
    nebula3d.save(_volume(np.eye(3) if cell is None else ub_from_lattice(*cell)), raw)
    p = PipelineParams(rings_enabled=False, punch_enabled=False, backfill_enabled=False,
                       flatten_enabled=True)
    proc = tmp_path / "processed"
    with monkeypatch.context() as old:
        old.setitem(stages.STAGE, "pdf",
                    dataclasses.replace(stages.STAGE["pdf"], calculation=2))
        paths = run_pipeline(raw, p, proc_dir=proc)
        assert resume_plan(raw, p, proc_dir=proc) == {}
    assert set(resume_plan(raw, p, proc_dir=proc)) == (
        {"pdf", "pdf_check"} if cell is None else set())
    run_pipeline(raw, p, proc_dir=proc)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    assert load_delta_pdf(paths.delta_pdf).units[0] == ("a" if cell is None else "Å")


@pytest.mark.parametrize("names, units, frame", [
    (("Q_sample_x", "Q_sample_y", "Q_sample_z"), "Angstrom^-1", "QSample"),
    (("Q_lab_x", "Q_lab_y", "Q_lab_z"), "Angstrom^-1", "QLab"),
    (("Qx", "Qy", "Qz"), "A^-1", "General Frame")])
def test_a_volume_on_q_axes_in_reciprocal_angstrom_is_refused(tmp_path, names, units, frame):
    """Its ΔPDF would be in Å, not in units of a, b, c: it must not be read as
    an h, k, l volume that records no cell."""
    path = tmp_path / "q.nxs"
    save(_volume(np.eye(3), n=9), path)
    load(path)  # as h, k, l it is read
    with h5py.File(path, "r+") as f:
        for i, axis in enumerate(("D2", "D1", "D0")):
            f["MDHistoWorkspace/data"][axis].attrs.update(
                long_name=names[i], units=units, frame=frame)
    with pytest.raises(ValueError, match="Cannot identify H/K/L"):
        load(path)


def test_read_and_written_again_a_file_keeps_its_units(tmp_path):
    """x = 2 a is 2 a in the copy, whether the UB is passed on or the file never had one."""
    ax = np.arange(-3, 3.01, 0.5)
    data = np.random.default_rng(0).normal(size=(ax.size,) * 3)
    logs = {"r_band": "0.5,2"}
    save_delta_pdf(tmp_path / "none.h5", data, ax, ax, ax, ub_matrix=np.eye(3), logs=logs)
    # A copy by another program: without NEBULA3D's own group, and one without a UB either.
    for name, drop in (("other.h5", ["nebula3d"]),
                       ("no_ub.h5", ["nebula3d", "experiment0/sample"])):
        shutil.copy(tmp_path / "none.h5", tmp_path / name)
        with h5py.File(tmp_path / name, "a") as f:
            for group in drop:
                del f[f"MDHistoWorkspace/{group}"]
    for name in ("none.h5", "other.h5", "no_ub.h5"):
        first = load_delta_pdf(tmp_path / name)
        assert first.units == ("a", "b", "c") and first.cell is None, name
        np.testing.assert_allclose(first.x_axis, ax, atol=1e-12)
        save_delta_pdf(tmp_path / "again.h5", first.data, first.x_axis, first.y_axis, first.z_axis,
                       ub_matrix=first.ub_matrix, logs=first.logs)
        again = load_delta_pdf(tmp_path / "again.h5")
        assert again.units == ("a", "b", "c") and again.cell is None, name
        np.testing.assert_allclose(again.x_axis, ax, atol=1e-12)
        assert again.logs["r_band"] == "0.5,2"
