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

import dataclasses
import struct

import h5py
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

import nebula3d
from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.regrid_noise import ESTIMATED, INTERPOLATED, PROPAGATED, RegridNoise
from nebula3d.analysis.ub_refine import _index_map, regrid
from nebula3d.analysis.ub_regrid import REGRIDDED_WITHOUT_SOURCE, regrid_dataset
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import (
    PipelineParams,
    PunchParams,
    bragg_remover,
    resume_plan,
    run_pipeline,
)
from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops, symmetry_average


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


def _counts_volume(n=97, a=8.0, step_inv_a=0.023, mean=30.0, seed=3):
    """Poisson counts of *mean* on 0.023 Å⁻¹ voxels, no σ with the data: the
    loader's estimate, √|I|, as a file without σ loads (round 3, item 1:
    Claude's input, at 121³ there)."""
    ub = 2 * np.pi / a * np.eye(3)
    ax = (np.arange(n) - n // 2) * (step_inv_a / (2 * np.pi / a))
    d = np.random.default_rng(seed).poisson(mean, (n, n, n)).astype(np.float32)
    return HKLVolume(data=d, sigma=np.sqrt(np.abs(d)), mask=np.ones(d.shape, bool),
                     h_axis=ax, k_axis=ax.copy(), l_axis=ax.copy(), ub_matrix=ub,
                     sigma_estimated=True)


@pytest.mark.parametrize("deg", [0.3, 0.8])
def test_on_counts_without_sigma_the_punch_takes_the_estimated_form(deg):
    """No σ came with the data, so the regridded file holds none and the
    loader estimates √|I′| again, about the old voxels' σ, not the propagated
    one: the estimated form of the factor gives a spread of 1 on pure noise;
    the propagated form, which the file's marker would have given before,
    well under it (0.46 to 0.82 measured at 121³).  The punch follows the σ
    in hand, whatever the remover's noise model says."""
    mean = 30.0
    spreads = {"estimated": [], "propagated": []}
    for seed in range(4):
        vol = _counts_volume(seed=seed)
        new_ub = _turn(deg) @ vol.ub_matrix
        matrix, offset = _index_map(vol, new_ub)
        rg = regrid(vol, new_ub)
        assert not rg.sigma_estimated  # in hand, the propagated σ of the estimate
        _as_loaded(rg)  # the file holds no σ: the loader estimates √|I′| again
        idxs = []
        for h in range(-1, 2):
            for k in range(-1, 2):
                for l_ in range(-1, 2):
                    if (h, k, l_) != (0, 0, 0):
                        idxs.append(tuple(int(np.argmin(np.abs(ax - v))) for ax, v in
                                          zip((rg.h_axis, rg.k_axis, rg.l_axis), (h, k, l_))))
        # the remover's model marked propagated, as the file's marker would have said
        told = BraggRemover(regrid_noise=RegridNoise(matrix=matrix, offset=offset))
        fp = told._bind(rg)
        spreads["estimated"] += [told._peak_significance(rg, i, mean, np.sqrt(mean), fp)
                                 for i in idxs]
        rg.sigma_estimated = False  # the same σ taken as measured: the propagated form
        spreads["propagated"] += [told._peak_significance(rg, i, mean, np.sqrt(mean), fp)
                                  for i in idxs]
    got = float(np.std(spreads["estimated"]))
    assert 0.72 < got < 1.28, got
    assert float(np.std(spreads["propagated"])) < 0.85, np.std(spreads["propagated"])


def _as_loaded(vol):
    """*vol* as a file written without σ loads: σ = √|I|, flagged estimated."""
    vol.sigma = np.sqrt(np.abs(vol.data)).astype(vol.data.dtype)
    vol.sigma_estimated = True
    return vol


def test_a_volume_regridded_in_memory_carries_the_propagated_sigma_not_an_estimate():
    """``regrid()`` propagates whatever σ it is given, an estimate too, so the
    volume it returns is not flagged as estimated: handed straight to a
    remover, the shared-noise factor takes the propagated form (1 for one
    voxel; 0.44 with the flag kept, Codex's input: 21³, I = σ = 1, 3° about
    (1,2,3), the voxel (15,11,9)).  The file a σ-less volume is regridded to
    still holds no σ and says "estimated" (the test above this one's)."""
    n = 21
    ax = np.linspace(-1.0, 1.0, n)
    vol = HKLVolume(data=np.ones((n, n, n)), sigma=np.ones((n, n, n)),
                    mask=np.ones((n, n, n), bool), h_axis=ax, k_axis=ax.copy(),
                    l_axis=ax.copy(), ub_matrix=np.eye(3), sigma_estimated=True)
    new_ub = _turn(3.0)
    matrix, offset = _index_map(vol, new_ub)
    rg = regrid(vol, new_ub)
    assert not rg.sigma_estimated
    noise = RegridNoise(matrix=matrix, offset=offset)
    w = noise._corners(np.array([[15.0, 11.0, 9.0]]))[1]
    assert rg.sigma[15, 11, 9] == pytest.approx(np.sqrt((w * w).sum()))  # propagated
    remover = BraggRemover(regrid_noise=noise)
    where = np.ones((1, 1, 1), dtype=bool)
    sl = (slice(15, 16), slice(11, 12), slice(9, 10))
    assert remover._shared_noise(rg, sl, where) == pytest.approx(1.0, rel=1e-12)
    # the loader's estimate, flagged: the estimated form, under 1 for one voxel
    assert remover._shared_noise(_as_loaded(rg), sl, where) < 0.5


def _counts_with_gaps(n=81, a=9.6, extent=2.5, mean=30.0, seed=1):
    """Poisson counts of *mean*, no σ, measured only where h, k, l > −0.6
    (24 % of the box), the coverage edge trimmed by one voxel: Claude's
    input for round 4 (81³, a = 9.6 Å)."""
    ub = 2 * np.pi / a * np.eye(3)
    ax = np.linspace(-extent, extent, n)
    h, k, l_ = np.meshgrid(ax, ax, ax, indexing="ij")
    mask = (h > -0.6) & (k > -0.6) & (l_ > -0.6)
    d = np.where(mask, np.random.default_rng(seed).poisson(mean, (n, n, n)), 0).astype(np.float32)
    vol = HKLVolume(data=d, sigma=np.sqrt(d), mask=mask, h_axis=ax, k_axis=ax.copy(),
                    l_axis=ax.copy(), ub_matrix=ub, sigma_estimated=True)
    from nebula3d.preprocessing.sampling import trim_coverage_edge

    trim_coverage_edge(vol, 1)
    return vol


def test_on_counts_without_sigma_averaged_over_a_group_with_gaps_the_punch_finds_no_false_peak():
    """Pure noise without σ, regridded by 0.5°, then averaged over m-3m from a
    coverage of a quarter of the box: the average took one image where the
    rule counts up to 48, and σ (√|mean|) is one old σ either way, so the
    estimated form read Bragg peaks in the noise (16 to 32 per volume on
    these seeds, 198 in 12 at the round-3 head).  The cautious form finds
    none, with the node significance spread under 1 (0.40 measured), until
    the mask before the average is recorded."""
    mean, false, zs = 30.0, 0, []
    for seed in (1, 3, 7):
        vol = _counts_with_gaps(seed=seed)
        new_ub = _turn(0.5) @ vol.ub_matrix
        matrix, offset = _index_map(vol, new_ub)
        rg = regrid(vol, new_ub)
        sym = GridSymmetry.for_volume(rg, parse_symmetry_ops("k,l,h; -h,k,l; k,h,l; h,k,-l"))
        symmetry_average(rg, sym)
        _as_loaded(rg)
        remover = dataclasses.replace(
            bragg_remover(PunchParams()), symmetry_ops=sym.ops,
            regrid_noise=RegridNoise(matrix=matrix, offset=offset, sigma=ESTIMATED))
        false += len(remover.detect(rg).peaks)
        fp = remover._bind(rg)
        for h in range(-2, 3):
            for k in range(-2, 3):
                for l_ in range(-2, 3):
                    if (h, k, l_) == (0, 0, 0):
                        continue
                    idx = tuple(int(np.argmin(np.abs(ax - v))) for ax, v in
                                zip((rg.h_axis, rg.k_axis, rg.l_axis), (h, k, l_)))
                    zs.append(remover._peak_significance(rg, idx, mean, np.sqrt(mean), fp))
    z = np.array(zs, dtype=np.float64)
    z = z[np.isfinite(z)]
    assert false == 0, false
    assert len(z) >= 300 and 0.2 < float(np.std(z)) < 1.0, (len(z), np.std(z))


# ---------------------------------------------------------------------------
# the node test for all nodes at once (bragg_batch) knows no regrid
# ---------------------------------------------------------------------------


def _bits(x):
    """*x* as nested tuples equal only when every part has the same type and
    bytes (as tests/test_punch_batched.py compares records)."""
    if isinstance(x, np.ndarray):
        return ("array", x.dtype.str, x.shape, np.ascontiguousarray(x).tobytes())
    if isinstance(x, (float, np.floating)):
        return (type(x).__name__, struct.pack("<d", float(x)))
    if isinstance(x, (tuple, list)):
        return (type(x).__name__, tuple(_bits(v) for v in x))
    if dataclasses.is_dataclass(x):
        return (type(x).__name__,
                tuple((f.name, _bits(getattr(x, f.name))) for f in dataclasses.fields(x)))
    return (type(x).__name__, x)


def _regridded_demo(deg=0.5):
    """The simulated demo at 0.039 Å⁻¹ voxels (where the significance aperture
    holds several of them; at the demo's own 0.157 Å⁻¹ it is one voxel, and
    F = 1) regridded onto a UB turned by *deg*, with the punch's model of
    the noise its voxels share (the pipeline's remover with the app's
    defaults, told of the regrid)."""
    base = demo_volume(161, extent=2.0)
    new_ub = _turn(deg) @ base.ub_matrix
    matrix, offset = _index_map(base, new_ub)
    rg = regrid(base, new_ub)
    rg.h_axis, rg.k_axis, rg.l_axis = base.h_axis, base.k_axis, base.l_axis
    plain = bragg_remover(PunchParams())
    cured = dataclasses.replace(plain, regrid_noise=RegridNoise(matrix=matrix, offset=offset))
    return rg, plain, cured


def test_a_regridded_volume_s_node_test_runs_one_node_at_a_time_with_the_shared_noise():
    """The node test for all nodes at once (``bragg_batch.node_test``, pull
    request 251) sums σ² as if the voxels were independent: it knows no
    regrid.  Told of one, the punch hands the whole volume to the
    node-at-a-time function, whose sums take the regrid's factor; without a
    regrid the volume is covered as before."""
    from nebula3d.analysis import bragg_batch

    rg, plain, cured = _regridded_demo()
    fp = cured._bind(rg)
    got = cured._detect_integer(rg, None, fp=fp)
    report = dict(cured._node_report)
    want = cured._detect_integer_per_node(rg, None, fp=fp)
    assert len(want) >= 20, f"{len(want)} kept nodes: too few to prove anything"
    assert _bits(got) == _bits(want), (len(got), len(want))
    assert report == cured._node_report
    assert bragg_batch.covers(plain, rg)
    assert not bragg_batch.covers(cured, rg)
    # The teeth: the many-at-once function on the same remover ignores the
    # factor, so its z is √F times the node-at-a-time one (F > 1 over an
    # aperture of several voxels), and its records are not the punch's.
    without = bragg_batch.node_test(cured, rg, fp)
    assert _bits(without) != _bits(want)
    z_with = {p.source_node_hkl: p.significance for p in want}
    ratios = [p.significance / z_with[p.source_node_hkl] for p in without
              if p.source_node_hkl in z_with
              and np.isfinite(p.significance) and np.isfinite(z_with[p.source_node_hkl])]
    assert len(ratios) >= 20 and min(ratios) > 1.02, (len(ratios), min(ratios, default=None))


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
    vol.sigma_estimated = False  # σ came with the data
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


def test_a_regridded_file_without_sigma_says_its_sigma_is_estimated(tmp_path):
    """No σ came with the data: the new file holds none, says so, and the
    punch's model, its log and its record read that kind."""
    root = _root(tmp_path)
    vol = _crystal(_turn(0.3) @ UB)
    vol.sigma_estimated = True
    raw = _raw(root, vol)
    r = regrid_dataset(raw, data_root=root)
    assert r.written
    with h5py.File(r.target, "r") as f:
        assert "sigma" not in f["entry"]
        assert f["entry"].attrs["regrid_sigma"] == "estimated"
    noise = RegridNoise.read(r.target)
    assert noise is not None and noise.sigma == ESTIMATED
    assert nebula3d.load(r.target, dtype=None).sigma_estimated
    words = pipeline.regrid_noise_words(noise)
    assert "no σ came with its data" in words and "propagated" not in words
    paths = run_pipeline(r.target, PipelineParams(rings_enabled=False),
                         proc_dir=root / "processed", stages=("rings", "punch"))
    assert pipeline.read_stage_record(paths.braggpunched)["regrid"] == ESTIMATED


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


SIX_M = parse_symmetry_ops("h+k,-h,l; h,k,-l")  # 6/m on the hexagonal UB above


def _symmetrised_file(root, source, vol, name):
    """*vol* averaged over 6/m and written beside *source*, naming it as its
    source and declaring the operations, as the NeXus Viewer's export does."""
    symmetry_average(vol, GridSymmetry.for_volume(vol, SIX_M))
    path = root / "raw" / name
    with h5py.File(path, "w") as f:
        entry = f.create_group("entry")
        for key, values in (("data", vol.data), ("sigma", vol.sigma), ("mask", vol.mask),
                            ("h_axis", vol.h_axis), ("k_axis", vol.k_axis),
                            ("l_axis", vol.l_axis), ("ub_matrix", vol.ub_matrix)):
            entry.create_dataset(key, data=values)
        entry.attrs["source_file"] = source.name
        entry.attrs["symmetry_ops"] = "h+k,-h,l; h,k,-l"
    return path


def test_a_symmetrised_regridded_file_is_regridded_from_the_volume_its_source_came_from(
        tmp_path):
    """Round 3, item 2 (Codex): a symmetrised file whose unsymmetrised source
    is itself regridded.  Regridding it refined the UB on that source and
    interpolated its data a second time.  Now the volume the source was
    regridded from is regridded once onto the refined UB, as for a regridded
    file itself; without it, the regrid is refused."""
    root = _root(tmp_path)
    raw = _raw(root, _crystal(_turn(0.6) @ UB))
    first = _regridded_halfway(root, raw)  # the first regrid, 0.15° of the 0.6°
    sym = _symmetrised_file(root, first, nebula3d.load(first, dtype=None), "x_first_sym.nxs")
    r = regrid_dataset(sym, data_root=root, ops=SIX_M, ops_from=sym.name, edge_trim=0)
    assert r.written, r.refusal
    assert r.fit == "both" and r.source_symmetrised is True and r.symmetrised
    assert r.refined_on == first and r.data_from == raw
    with h5py.File(r.target, "r") as f:
        attrs = f["entry"].attrs
        assert attrs["source_file"] == raw.name and attrs["regrid_refined_on"] == first.name
        assert np.allclose(attrs["regrid_ub_start"], nebula3d.load(raw, dtype=None).ub_matrix)
    # interpolated once: the raw volume regridded onto the new UB, then averaged
    new = nebula3d.load(r.target, dtype=None)
    direct = regrid(nebula3d.load(raw, dtype=None), new.ub_matrix)
    symmetry_average(direct, GridSymmetry.for_volume(direct, SIX_M))
    assert np.array_equal(new.mask, direct.mask)
    assert np.allclose(new.data[new.mask], direct.data[direct.mask], rtol=1e-5, atol=1e-3)
    # and refused when that volume is gone
    r.target.unlink()
    raw.unlink()
    r = regrid_dataset(sym, data_root=root, ops=SIX_M, ops_from=sym.name, edge_trim=0)
    assert not r.written and r.refusal.code == REGRIDDED_WITHOUT_SOURCE
    assert first.name in r.refusal.reason and raw.name in r.refusal.reason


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
