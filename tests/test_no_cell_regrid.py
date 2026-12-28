# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The UB check and the regrid of a volume that records no unit cell.

Neither is done: the fit would take a cube of 2π Å for the crystal, and the
regrid would write a cell nobody gave.  The volume is a hexagonal crystal
(4, 4, 12 Å, 120°) turned by 0.5°, on which that fit does find a turn, so an
answer with a number, or a file written, is wrong.
"""

import itertools
import json

import h5py
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

import nebula3d
from nebula3d import webbridge
from nebula3d.analysis import ub_regrid
from nebula3d.analysis.ub_refine import check_ub
from nebula3d.analysis.ub_regrid import NO_CELL, TARGET_EXISTS, regrid_dataset
from nebula3d.core import HKLVolume
from nebula3d.server.config import ServerConfig
from nebula3d.server.schemas import UbCheckOut
from nebula3d.symmetry import GridSymmetry, laue_group, symmetry_average
from nebula3d.utils.reciprocal_space import ub_from_lattice

UB = ub_from_lattice(4, 4, 12, 90, 90, 120)
TURN = Rotation.from_rotvec(np.radians(0.5) * np.array([1, 2, 3]) / np.sqrt(14)).as_matrix()


def _volume(ub, turned=True):
    """Peaks where the turned crystal's nodes sit in the unturned one's indices."""
    n = 61
    vol = HKLVolume.from_arrays(np.zeros((n, n, n)), *[(-3.0, 3.0)] * 3, ub_matrix=np.array(ub))
    data = 10.0 + np.random.default_rng(1).normal(0.0, 0.5, vol.shape)
    ax = vol.h_axis
    d = np.linalg.inv(UB) @ TURN @ UB if turned else np.eye(3)
    for g in itertools.product(range(-3, 4), repeat=3):
        if any(g):
            one = [np.exp(-(ax - x) ** 2 / (2 * 0.16 ** 2)) for x in d @ g]
            data += 500.0 * np.einsum("i,j,k->ijk", *one)
    vol.data = data.astype(np.float32)
    vol.sigma = np.sqrt(np.abs(vol.data))
    vol.sigma_estimated = False
    return vol


def _saved(root, vol, name="crystal", **attrs):
    (root / "raw").mkdir(exist_ok=True)
    (root / "processed").mkdir(exist_ok=True)
    path = root / "raw" / f"{name}.nxs"
    with h5py.File(path, "w") as f:  # the NeXus Viewer's layout, as the regrid writes it
        entry = f.create_group("entry")
        for key in ("data", "sigma", "mask", "h_axis", "k_axis", "l_axis", "ub_matrix"):
            entry.create_dataset(key, data=getattr(vol, key))
        entry.attrs.update(attrs)
    return path


def _files(root):
    return sorted(p.name for p in root.rglob("*") if p.is_file())


def test_the_volume_is_one_the_fit_would_find_turned():
    f = check_ub(_volume(np.eye(3)), None).refinement.fit
    assert f.angle_deg > 0.05


def test_the_regrid_is_refused_and_writes_nothing(tmp_path):
    raw = _saved(tmp_path, _volume(np.eye(3)))
    r = regrid_dataset(raw, data_root=tmp_path)
    assert not r.written and r.refusal.code == NO_CELL and r.check is None
    assert r.refusal.reason == ("This volume records no unit cell: regridding needs one. "
                                "Nothing was written.")
    assert _files(tmp_path) == ["crystal.nxs"]


def test_with_its_cell_the_same_crystal_is_regridded(tmp_path):
    r = regrid_dataset(_saved(tmp_path, _volume(UB)), data_root=tmp_path)
    assert r.written and r.check.refinement.fit.angle_deg == pytest.approx(0.5, abs=0.01)


def test_a_name_in_use_is_still_said_first(tmp_path):
    raw = _saved(tmp_path, _volume(np.eye(3)))
    raw.with_name("crystal_regridded.nxs").write_bytes(b"mine")
    assert regrid_dataset(raw, data_root=tmp_path).refusal.code == TARGET_EXISTS


def test_a_symmetrised_volume_whose_source_records_none_is_refused(tmp_path):
    """The export holds a cell, the volume it names as its source does not."""
    ops = laue_group("6/mmm").ops
    _saved(tmp_path, _volume(np.eye(3)), "whole")
    vol = _volume(UB)
    symmetry_average(vol, GridSymmetry.for_volume(vol, ops))
    export = _saved(tmp_path, vol, "averaged", source_file="whole.nxs")
    r = regrid_dataset(export, data_root=tmp_path, ops=ops, ops_from="averaged.nxs")
    assert r.source_symmetrised and r.refusal.code == NO_CELL
    assert "whole.nxs, records no unit cell" in r.refusal.reason
    assert _files(tmp_path) == ["averaged.nxs", "whole.nxs"]


def test_a_file_an_earlier_version_regridded_from_one_without_a_cell_is_refused(tmp_path):
    """It holds a cell that version fitted; the volume its data come from, none."""
    raw = _saved(tmp_path, _volume(np.eye(3)))
    old = _saved(tmp_path, _volume(UB), "crystal_regridded", source_file=raw.name,
                 regrid_ub_start=np.eye(3), regrid_ub=UB)
    r = regrid_dataset(old, data_root=tmp_path)
    assert not r.written and r.refusal.code == NO_CELL
    assert "crystal.nxs, records no unit cell" in r.refusal.reason
    assert _files(tmp_path) == ["crystal.nxs", "crystal_regridded.nxs"]


def test_that_reason_comes_before_any_turn_is_judged(tmp_path, monkeypatch):
    """Its own UB is right, so the fit would find a turn below the noise."""
    raw = _saved(tmp_path, _volume(np.eye(3)))
    old = _saved(tmp_path, _volume(UB), "crystal_regridded", source_file=raw.name,
                 regrid_ub_start=np.eye(3), regrid_ub=UB)
    monkeypatch.setattr(ub_regrid, "check_ub", lambda *a, **k: pytest.fail("judged the turn"))
    assert regrid_dataset(old, data_root=tmp_path).refusal.code == NO_CELL


def test_the_ub_check_says_it_was_not_done_and_gives_no_number(tmp_path):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    _saved(tmp_path, _volume(np.eye(3)))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get("/api/volumes/crystal.raw/ub")
    assert r.status_code == 200
    assert r.json() == {"id": "crystal.raw", "no_cell": True,
                        "reason": "The volume records no unit cell: neither its UB nor the "
                                  "origin of its HKL grid was checked."}
    r = client.post("/api/datasets/crystal/regrid", json={})
    assert r.status_code == 200 and r.json()["refusal"]["code"] == "no_cell"
    assert r.json()["turn_deg"] is None and r.json()["cell"] is None


def test_the_browser_bridge_answers_the_same(tmp_path):
    webbridge.setup(workdir=str(tmp_path / "work"))
    upload = tmp_path / "upload.nxs"
    nebula3d.save(_volume(np.eye(3)), upload)
    webbridge.load_input("crystal.nxs", str(upload))
    out = json.loads(webbridge.volume_ub_check_json("crystal.raw"))
    assert set(out) == {"id", "no_cell", "reason"} and out["no_cell"] is True
    out = json.loads(webbridge.dataset_regrid_json("crystal"))
    assert out["written"] is False and out["refusal"]["code"] == "no_cell"


def test_with_a_cell_the_answer_has_the_fields_it_had(tmp_path):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    _saved(tmp_path, _volume(UB))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    out = client.get("/api/volumes/crystal.raw/ub").json()
    assert set(out) == set(UbCheckOut.model_fields) and "no_cell" not in out
    assert out["angle_deg"] == pytest.approx(0.5, abs=0.01)
