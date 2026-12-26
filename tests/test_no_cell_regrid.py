# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The UB check and the regrid of a volume that records no unit cell.

Known answers: crystals of a known cell turned by a known rotation, written
with the identity for a UB, as a file without a cell has it.  Node h then sits
at D·h in the file's indices, D = B⁻¹·R·B, which the test computes from the
cell and the turn and the program is not told.
"""

import itertools

import h5py
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

import nebula3d
from nebula3d.analysis.regrid_noise import RegridNoise
from nebula3d.analysis.ub_refine import UB_MOVED, check_ub, fit_ub, measure_centres, regrid
from nebula3d.analysis.ub_regrid import TURN_BELOW_NOISE, regrid_dataset
from nebula3d.core import HKLVolume
from nebula3d.server import volumes as vol_mod
from nebula3d.server.config import ServerConfig
from nebula3d.server.regrid import regrid_dataset_out
from nebula3d.server.schemas import RegridOut, UbCheckOut
from nebula3d.symmetry import laue_group
from nebula3d.utils.reciprocal_space import no_cell, ub_from_lattice

CELLS = {
    "cubic": ((8, 8, 8, 90, 90, 90), "m-3m"),
    "tetragonal": ((4, 4, 12, 90, 90, 90), "4/mmm"),
    "orthorhombic": ((4, 6, 12, 90, 90, 90), "mmm"),
    "hexagonal": ((4, 4, 12, 90, 90, 120), "6/mmm"),
}


def _turn(deg, axis=(1, 2, 3)):
    axis = np.asarray(axis, dtype=float)
    return Rotation.from_rotvec(np.radians(deg) * axis / np.linalg.norm(axis)).as_matrix()


def _index_map(cell, deg, axis=(1, 2, 3)):
    """D: where node h of the crystal *cell* turned by *deg* sits in the indices
    of the crystal as it was."""
    b = ub_from_lattice(*cell)
    return np.linalg.inv(b) @ _turn(deg, axis) @ b


def _volume(d, *, half=3.0, step=0.1, width=0.16, ub=None, noise=0.5, nodes=None):
    """Gaussian peaks (height 500, σ *width* r.l.u.) at D·h on a flat 10."""
    n = int(round(2 * half / step)) + 1
    vol = HKLVolume.from_arrays(np.zeros((n, n, n)), *[(-half, half)] * 3,
                                ub_matrix=np.eye(3) if ub is None else ub)
    data = 10.0 + np.random.default_rng(1).normal(0.0, noise, vol.shape)
    ax = vol.h_axis
    r = range(-int(half), int(half) + 1)
    for g in itertools.product(r, repeat=3) if nodes is None else nodes:
        if not any(g):
            continue
        c = np.asarray(d) @ g
        one = [np.exp(-(ax - x) ** 2 / (2 * width ** 2)) for x in c]
        data += 500.0 * np.einsum("i,j,k->ijk", *one)
    vol.data = data.astype(np.float32)
    vol.sigma = np.sqrt(np.abs(vol.data))
    vol.sigma_estimated = False
    return vol


def _off_nodes(vol):
    """The peaks' largest distance from their nodes, r.l.u."""
    c = measure_centres(vol)
    assert len(c.nodes) > 100
    return float(np.linalg.norm(c.hkl - c.nodes, axis=1).max())


def _saved(root, vol, name="crystal"):
    (root / "raw").mkdir(exist_ok=True)
    (root / "processed").mkdir(exist_ok=True)
    path = root / "raw" / f"{name}.nxs"
    nebula3d.save(vol, path)
    return path


@pytest.mark.parametrize("name", CELLS)
def test_the_fit_finds_the_map_whatever_operations_are_declared(name):
    """The operations constrain a cell, and there is none: with them the fit took
    a cube for the crystal, and left a hexagonal one's peaks up to a third of an
    index off."""
    cell, laue = CELLS[name]
    d = _index_map(cell, 0.5)
    checked = check_ub(_volume(d), laue_group(laue).ops)
    assert checked.no_cell and checked.fit == "both"
    f = checked.refinement.fit
    assert np.abs(f.transform - d).max() < 5e-4
    assert f.rms < 0.002 < f.rms_start


@pytest.mark.parametrize("name", CELLS)
def test_the_regridded_file_has_its_peaks_on_the_nodes_and_no_cell(tmp_path, name):
    cell, laue = CELLS[name]
    d = _index_map(cell, 0.5)
    raw = _saved(tmp_path, _volume(d))
    r = regrid_dataset(raw, data_root=tmp_path, ops=laue_group(laue).ops, ops_from="x.nxs")
    assert r.written
    new = nebula3d.load(r.target)
    assert no_cell(new.ub_matrix)
    assert _off_nodes(nebula3d.load(raw)) > 0.02
    assert _off_nodes(new) < 0.006
    with h5py.File(r.target) as f:
        attrs = dict(f["entry"].attrs)
    assert np.array_equal(attrs["regrid_ub_start"], np.eye(3))
    assert np.abs(attrs["regrid_ub"] - d).max() < 5e-4
    assert not {"regrid_turn_deg", "regrid_turn_axis_uvw", "regrid_cell",
                "regrid_cell_start"} & set(attrs)
    assert "r.l.u." in attrs["ub_refinement"] and "deg" not in attrs["ub_refinement"]
    # The class declared for the source stays the new dataset's to use.
    assert vol_mod.declared_for(r.target)["symmetry_ops"]


def test_a_regrid_of_a_regridded_file_is_one_regrid_with_the_whole_map(tmp_path):
    """Two turns, the second fitted on the regridded file: its data still come
    from the first file, onto both maps multiplied."""
    cell = CELLS["hexagonal"][0]
    raw = _saved(tmp_path, _volume(_index_map(cell, 0.5)))
    first = regrid_dataset(raw, data_root=tmp_path).target
    # The same two files for a turn of 8°, of which the first regrid missed 0.5°
    # about another axis: the order of the two maps shows.
    d = _index_map(cell, 8.0)
    raw.unlink()
    _saved(tmp_path, _volume(d))
    short = d @ np.linalg.inv(_index_map(cell, 0.5, (3, -1, 1)))
    half = regrid(nebula3d.load(raw), short)
    with h5py.File(first, "r+") as f:
        e = f["entry"]
        e["data"][...], e["sigma"][...], e["mask"][...] = half.data, half.sigma, half.mask
        e.attrs["regrid_ub"] = short
    r = regrid_dataset(first, data_root=tmp_path)
    assert r.written and r.data_from == raw
    new = nebula3d.load(r.target)
    with h5py.File(r.target) as f:
        whole = np.asarray(f["entry"].attrs["regrid_ub"])
    assert np.abs(whole - d).max() < 1e-3
    assert _off_nodes(new) < 0.006
    once = regrid(_trimmed(raw), whole)
    assert np.array_equal(new.mask, once.mask)
    assert np.allclose(new.data[new.mask], once.data[once.mask], rtol=1e-6)
    # Against the crystal planted on its nodes: what a trilinear regrid smooths off.
    right = _volume(np.eye(3)).data
    ball = new.mask & (np.abs(right - 10.0) > 50.0)
    assert np.abs(new.data[ball] - right[ball]).max() < 75  # of 500
    # The noise model reads the whole map too: old voxel = map · new voxel.
    noise = RegridNoise.read(r.target)
    c = (new.shape[0] - 1) / 2
    corner = np.array([c + 10, c, c + 20])
    assert np.allclose(noise.matrix @ corner + noise.offset - c, d @ [10, 0, 20], atol=0.03)


def _trimmed(path):
    from nebula3d.preprocessing.sampling import trim_coverage_edge

    vol = nebula3d.load(path)
    trim_coverage_edge(vol, 1)
    return vol


def _few(d, nodes, noise, seed=0):
    nodes = np.asarray(nodes)
    rng = np.random.default_rng(seed)
    return nodes @ np.asarray(d).T + rng.normal(0.0, noise, nodes.shape), nodes


def test_few_noisy_peaks_give_the_map_to_their_own_noise():
    """Ten peaks, each centre off by 0.01 r.l.u. at random: the map puts every
    node they span within a few times that."""
    d = _index_map(CELLS["hexagonal"][0], 0.5)
    nodes = [(2, 0, 0), (-2, 0, 0), (0, 2, 0), (0, -2, 0), (0, 0, 2), (0, 0, -2),
             (1, 1, 0), (-1, -1, 0), (1, 0, 1), (-1, 0, -1)]
    worst = []
    for seed in range(50):
        centres, h = _few(d, nodes, 0.01, seed)
        f = fit_ub(centres, h, np.eye(3), fit="both", keep_within=0.05)
        worst.append(np.linalg.norm(h @ (f.transform - d).T, axis=1).max())
    assert np.median(worst) < 0.02 and max(worst) < 0.05


@pytest.mark.parametrize("nodes, why", [
    ([(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (1, 0, 1), (0, 1, 1), (1, 1, 1), (2, 0, 0)],
     "at least 9"),
    ([(h, k, 0) for h in range(-2, 3) for k in range(-2, 3) if h or k], "all three directions"),
    ([(h, k, 0) for h in range(-2, 3) for k in range(-2, 3) if h or k] + [(0, 0, 1)],
     "all three directions"),
])
def test_too_few_peaks_or_a_direction_without_two_is_refused(nodes, why):
    d = _index_map(CELLS["hexagonal"][0], 0.5)
    centres, h = _few(d, nodes, 0.0)
    with pytest.raises(ValueError, match=why):
        fit_ub(centres, h, np.eye(3), fit="both")


def test_peaks_in_one_plane_are_refused_by_the_regrid(tmp_path):
    flat = [(h, k, 0) for h in range(-3, 4) for k in range(-3, 4)]
    raw = _saved(tmp_path, _volume(_index_map(CELLS["hexagonal"][0], 0.5), nodes=flat))
    with pytest.raises(ValueError, match="needs at least 9|all three directions"):
        regrid_dataset(raw, data_root=tmp_path)
    assert [p.name for p in raw.parent.iterdir()] == [raw.name]


def test_a_stretch_counts_though_it_turns_nothing(tmp_path):
    """0.3 % along a* leaves the peaks off their nodes, and no angle shows it."""
    raw = _saved(tmp_path, _volume(np.diag([1.003, 1.0, 1.0])))
    r = regrid_dataset(raw, data_root=tmp_path)
    assert r.written
    assert r.check.refinement.fit.moved == pytest.approx(0.003, abs=2e-4)


@pytest.mark.parametrize("deg, written", [(0.03, False), (0.09, True)])
def test_the_noise_rule_goes_by_the_peaks_not_by_an_angle(tmp_path, deg, written):
    d = _index_map(CELLS["cubic"][0], deg)
    raw = _saved(tmp_path, _volume(d, noise=0.05))
    r = regrid_dataset(raw, data_root=tmp_path)
    assert r.written is written
    # A cube's turn by θ moves a peak by 2·sin(θ/2) of its index at most.
    assert r.check.refinement.fit.moved == pytest.approx(np.radians(deg), abs=1e-4)
    assert pytest.approx(np.radians(0.05)) == UB_MOVED
    if not written:
        assert r.refusal.code == TURN_BELOW_NOISE
        assert "°, under" not in r.refusal.reason and "h, k, l" in r.refusal.reason


def test_the_check_and_the_regrid_say_no_cell_and_give_no_angle(tmp_path):
    raw = _saved(tmp_path, _volume(_index_map(CELLS["hexagonal"][0], 0.5)))
    u = vol_mod.volume_ub_check(raw)
    UbCheckOut(id="x", **u)
    assert u["no_cell"] and u["moved"] > 0.005
    assert [u[k] for k in ("angle_deg", "axis_uvw", "cell_start", "cell")] == [None] * 4
    assert u["radial"] == [] and all(p["angle_deg"] is None for p in u["passes"])
    assert u["rms_start"] > 0.02 > 0.002 > u["rms"]
    out = regrid_dataset_out(ServerConfig(data_root=tmp_path), "crystal")
    RegridOut(**out)
    assert out["written"] and out["no_cell"]
    assert [out[k] for k in ("turn_deg", "axis_uvw", "cell_start", "cell")] == [None] * 4


def test_with_a_cell_every_number_is_what_it_was(tmp_path):
    """The numbers of the version before this change, on a crystal of a known cell."""
    cell, laue = CELLS["hexagonal"]
    raw = _saved(tmp_path, _volume(_index_map(cell, 0.5), ub=ub_from_lattice(*cell)))
    r = regrid_dataset(raw, data_root=tmp_path, ops=laue_group(laue).ops, ops_from="x.nxs")
    f = r.check.refinement.fit
    assert not r.check.no_cell and r.written
    # The answers have the fields they had: what is new is there only without a cell.
    assert not {"no_cell", "moved"} & vol_mod.volume_ub_check(raw).keys()
    assert "no_cell" not in regrid_dataset_out(ServerConfig(data_root=tmp_path), "crystal")
    assert f.angle_deg == pytest.approx(0.5009029342434806, rel=1e-7)
    assert f.rms == pytest.approx(0.0020228025409623047, rel=1e-6)
    assert f.cell == pytest.approx((4.000007012957337, 4.000007012957337, 11.98301561249097,
                                    90.0, 90.0, 120.0), rel=1e-8)
    assert (r.measured_after, r.voxels_outside) == (215663, 11318)
    assert np.allclose(nebula3d.load(r.target).ub_matrix, f.ub, atol=1e-12)
    box = np.argwhere(np.ones((4, 4, 4))) + 20
    assert RegridNoise.read(r.target).sum_factor(box) == pytest.approx(1.624922155824971,
                                                                       rel=1e-7)
    with h5py.File(r.target) as h:
        assert h["entry"].attrs["regrid_turn_deg"] == f.angle_deg
        assert h["entry"].attrs["regrid_cell"] == pytest.approx(f.cell)
