# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The punch on a regridded volume (THY-113 P1-A, the review's round 1).

After a regrid, neighbouring voxels share noise.  The punch's significance and
width tests sum over apertures and shells; adding their σ² as if independent,
they read Bragg peaks in pure noise.  They now take each sum's variance from
the regrid's own weights (:class:`~nebula3d.analysis.regrid_noise.RegridNoise`,
read from the file's two UBs).  The known answer: on pure noise, the
significance of every integer node is a standard normal draw, so its spread
over the nodes is 1.  And what the regrid writes and the pipeline reads: the
σ marker, a second regrid interpolated once, the punch's log and record.
Synthetic data only.
"""

from __future__ import annotations

import h5py
import numpy as np
from scipy.spatial.transform import Rotation

import nebula3d
from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.regrid_noise import INTERPOLATED, PROPAGATED, RegridNoise
from nebula3d.analysis.ub_refine import _index_map, regrid
from nebula3d.analysis.ub_regrid import REGRIDDED_WITHOUT_SOURCE, regrid_dataset
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PipelineParams, resume_plan, run_pipeline


def _turn(deg, axis=(1.0, 2.0, 3.0)):
    a = np.array(axis) / np.linalg.norm(axis)
    return Rotation.from_rotvec(np.radians(deg) * a).as_matrix()


def _noise_volume(n=97, a=8.0, extent=1.2, seed=3):
    ub = 2 * np.pi / a * np.eye(3)
    ax = np.linspace(-extent, extent, n)
    rng = np.random.default_rng(seed)
    d = 1.0 + 0.1 * rng.standard_normal((n, n, n))
    return HKLVolume(data=d, sigma=np.full(d.shape, 0.1), mask=np.ones(d.shape, bool),
                     h_axis=ax, k_axis=ax.copy(), l_axis=ax.copy(), ub_matrix=ub)


def _node_significances(vol, remover):
    """z at every integer node inside the box (away from the origin and the
    faces), against the known background of 1."""
    fp = remover._bind(vol)
    out = []
    for h in range(-1, 2):
        for k in range(-1, 2):
            for l_ in range(-1, 2):
                if (h, k, l_) == (0, 0, 0):
                    continue
                idx = tuple(int(np.argmin(np.abs(ax - v))) for ax, v in
                            zip((vol.h_axis, vol.k_axis, vol.l_axis), (h, k, l_)))
                out.append(remover._peak_significance(vol, idx, 1.0, 0.1, fp))
    return np.array(out)


def test_on_pure_noise_after_a_regrid_the_significance_is_a_standard_normal():
    """Over 4 volumes of 0.0196 Å⁻¹ voxels and the 26 nodes of each: the
    spread of z is 1 with the shared noise counted, and well above 1 without
    it, with σ alone (1.44 measured)."""
    zs_without, zs_with = [], []
    for seed in range(4):
        vol = _noise_volume(seed=seed)
        new_ub = _turn(0.5) @ vol.ub_matrix
        matrix, offset = _index_map(vol, new_ub)
        rg = regrid(vol, new_ub)
        rg.h_axis, rg.k_axis, rg.l_axis = vol.h_axis, vol.k_axis, vol.l_axis
        plain = BraggRemover()
        cured = BraggRemover(regrid_noise=RegridNoise(matrix=matrix, offset=offset))
        zs_without.append(_node_significances(rg, plain))
        zs_with.append(_node_significances(rg, cured))
    without, with_ = np.concatenate(zs_without), np.concatenate(zs_with)
    # 104 draws: the spread to about ±0.07; a band of four of those
    assert 0.72 < float(np.std(with_)) < 1.28, np.std(with_)
    assert float(np.std(without)) > 1.4, np.std(without)


# ---------------------------------------------------------------------------
# what the regrid writes, and what the pipeline reads
# ---------------------------------------------------------------------------
_ASTAR = 4 * np.pi / (np.sqrt(3) * 4.0)
UB = np.array([[_ASTAR, _ASTAR / 2, 0.0], [0.0, _ASTAR * np.sqrt(3) / 2, 0.0],
               [0.0, 0.0, 2 * np.pi / 5.0]])  # hexagonal, a = 4, c = 5 Å


def _crystal(ub_true, *, half=2.5, step=0.1, sigma_q=0.15, seed=1):
    """A volume indexed with UB whose Bragg peaks sit at the nodes of
    *ub_true* (as tests/test_ub_regrid.py builds it): Gaussian peaks of 500
    on 10 ± 0.5, σ = √I."""
    n = int(round(2 * half / step)) + 1
    vol = HKLVolume.from_arrays(np.zeros((n, n, n)), (-half, half), (-half, half),
                                (-half, half), ub_matrix=UB)
    data = 10.0 + np.random.default_rng(seed).normal(0.0, 0.5, vol.shape)
    axes = (vol.h_axis, vol.k_axis, vol.l_axis)
    to_hkl = np.linalg.inv(UB) @ ub_true
    r = np.arange(-int(half), int(half) + 1)
    for g in np.array(np.meshgrid(r, r, r, indexing="ij")).reshape(3, -1).T:
        if not g.any():
            continue
        c = to_hkl @ g
        box = tuple(slice(max(0, int(np.searchsorted(ax, x)) - 4),
                          int(np.searchsorted(ax, x)) + 5) for ax, x in zip(axes, c))
        grids = np.meshgrid(*(ax[b] - x for ax, b, x in zip(axes, box, c)), indexing="ij")
        d = np.stack(grids, axis=-1) @ UB.T
        data[box] += 500.0 * np.exp(-(d ** 2).sum(axis=-1) / (2 * sigma_q ** 2))
    vol.data = data.astype(np.float32)
    vol.sigma = np.sqrt(np.abs(vol.data))
    return vol


def _root(tmp_path):
    root = tmp_path / "data"
    (root / "raw").mkdir(parents=True)
    return root


def _raw(root, vol, name="x.nxs"):
    path = root / "raw" / name
    nebula3d.save(vol, path, compression=None)
    return path


def test_the_regridded_file_says_its_sigma_is_propagated(tmp_path):
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    r = regrid_dataset(raw, data_root=root)
    assert r.written
    with h5py.File(r.target, "r") as f:
        assert f["entry"].attrs["regrid_sigma"] == "propagated"
    noise = RegridNoise.read(r.target)
    assert noise is not None and noise.sigma == PROPAGATED
    m, o = _index_map(nebula3d.load(raw, dtype=None), r.check.refinement.fit.ub)
    assert np.allclose(noise.matrix, m) and np.allclose(noise.offset, o)
    assert RegridNoise.read(raw) is None


def test_a_file_regridded_by_an_earlier_version_reads_as_interpolated(tmp_path):
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    r = regrid_dataset(raw, data_root=root)
    with h5py.File(r.target, "a") as f:
        del f["entry"].attrs["regrid_sigma"]
    assert RegridNoise.read(r.target).sigma == INTERPOLATED


def _regridded_halfway(root, raw):
    """A regridded file whose regrid left half the turn: the raw volume
    regridded onto a UB turned half way, written as the regrid writes."""
    from nebula3d.analysis.ub_regrid import _write_new

    vol = nebula3d.load(raw, dtype=None)
    half = _turn(0.15) @ vol.ub_matrix
    target = root / "raw" / "x_first.nxs"
    assert _write_new(target, regrid(vol, half), {
        "source_file": raw.name, "regrid_ub_start": np.asarray(vol.ub_matrix),
        "regrid_ub": half, "regrid_sigma": "propagated"})
    return target


def test_a_regridded_file_is_regridded_again_from_its_source(tmp_path):
    """Its UB refined on it; the data regridded from the volume it came from,
    once, onto that UB: the new file's map runs back to that volume."""
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    first = _regridded_halfway(root, raw)
    second = regrid_dataset(first, data_root=root)
    assert second.written, second.refusal
    assert second.data_from == raw and second.refined_on == first
    with h5py.File(second.target, "r") as f:
        attrs = f["entry"].attrs
        assert attrs["source_file"] == raw.name and attrs["regrid_refined_on"] == first.name
        assert np.allclose(attrs["regrid_ub_start"], nebula3d.load(raw, dtype=None).ub_matrix)
    # interpolated once: the new file's data are the raw volume regridded onto its UB
    from nebula3d.preprocessing.sampling import trim_coverage_edge

    new = nebula3d.load(second.target, dtype=None)
    src = nebula3d.load(raw, dtype=None)
    trim_coverage_edge(src, 1)
    direct = regrid(src, new.ub_matrix)
    assert np.array_equal(new.mask, direct.mask)
    assert np.allclose(new.data[new.mask], direct.data[direct.mask], rtol=1e-6)
    # and the punch reads the map from the raw volume's UB to the new one
    noise = RegridNoise.read(second.target)
    m, o = _index_map(src, new.ub_matrix)
    assert np.allclose(noise.matrix, m) and np.allclose(noise.offset, o)


def test_a_regridded_file_without_its_source_is_refused(tmp_path):
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    first = _regridded_halfway(root, raw)
    raw.unlink()
    r = regrid_dataset(first, data_root=root)
    assert not r.written and r.refusal.code == REGRIDDED_WITHOUT_SOURCE
    assert "x.nxs" in r.refusal.reason and "Nothing was written" in r.refusal.reason


def test_the_pipeline_tells_the_punch_and_records_it(tmp_path):
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    r = regrid_dataset(raw, data_root=root)
    messages = []
    p = PipelineParams(rings_enabled=False)
    paths = run_pipeline(r.target, p, proc_dir=root / "processed",
                         stages=("rings", "punch"),
                         progress=lambda stage, status, frac, msg: messages.append((stage, msg)))
    said = [m for stage, m in messages if stage == "punch" and "the input is regridded" in m]
    assert said and "share noise" in said[0] and "propagated" in said[0]
    record = pipeline.read_stage_record(paths.braggpunched)
    assert record["regrid"] == PROPAGATED
    assert resume_plan(r.target, p, proc_dir=root / "processed", stages=("rings", "punch")) == {}
    # a punch made before this change on the regridded dataset (its record
    # without the entry) is made again, and says why
    old = {k: v for k, v in record.items() if k != "regrid"}
    pipeline._write_stage_record(paths.braggpunched, old)
    plan = resume_plan(r.target, p, proc_dir=root / "processed", stages=("rings", "punch"))
    assert plan.get("punch") == ("its input is regridded, and the punch now counts the noise "
                                 "the regrid shares between neighbouring voxels")


def test_a_dataset_that_is_not_regridded_records_nothing_new(tmp_path):
    root = _root(tmp_path)
    raw = _raw(root, _crystal(UB))
    paths = run_pipeline(raw, PipelineParams(rings_enabled=False), proc_dir=root / "p",
                         stages=("rings", "punch"))
    assert "regrid" not in pipeline.read_stage_record(paths.braggpunched)


def test_the_laue_comparison_says_what_a_regrid_does_to_its_readings(tmp_path):
    from nebula3d.server import laue

    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.3) @ UB))
    r = regrid_dataset(raw, data_root=root)
    laue.clear_cache()
    assert laue.REGRIDDED_NOTE in laue.laue_compare(r.target, PipelineParams())["notes"]
    assert laue.REGRIDDED_NOTE not in laue.laue_compare(raw, PipelineParams())["notes"]
