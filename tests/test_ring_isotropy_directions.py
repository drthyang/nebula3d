"""The shells' judging keeps every voxel's direction cell across its passes.

The ring stage judges its shells in several calls of ``_cell_medians`` on one
volume (``judge_shells``, ``al_cell_scales``, ``judge_al_lines``). Each call
worked out every window voxel's direction cell (cos θ band × φ sector) again;
natively a ``DirectionCells`` now keeps each slab's cells from the first call
that reads it, worked out over the whole slab instead of the window's voxels.
These tests hold the kept cells to the ones worked out per call, and the
calls, the judging and the whole stage to the runs without it, bit for bit.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from nebula3d.core import HKLVolume
from nebula3d.preprocessing import PooledRingConfig, fit_pooled_rings, pooled_rings
from nebula3d.preprocessing import ring_isotropy as ri
from nebula3d.preprocessing.ring_isotropy import (
    DirectionCells,
    IsotropyConfig,
    _cell_medians,
    _direction_cell,
    al_cell_scales,
    judge_al_lines,
    judge_shells,
)
from tests.test_ring_al_lines import al_volume

#: An oblique cell, so every component of Q mixes h, k and l.
UB = np.array([[1.1, 0.2, 0.05], [0.0, 0.95, 0.15], [0.0, 0.0, 1.3]])


def _oblique(seed: int = 0, shape: tuple[int, int, int] = (45, 41, 37)) -> HKLVolume:
    """A ring at |Q| = 2 on a falling background, with noise, signed zeros,
    NaN and masked voxels, on an oblique cell whose grid holds Q = 0."""
    blank = HKLVolume.from_arrays(np.zeros(shape), (-2.2, 2.2), (-2.5, 2.5), (-1.8, 1.8),
                                  ub_matrix=UB)
    q = blank.q_magnitude()
    rng = np.random.default_rng(seed)
    data = (1.0 + 0.5 * np.exp(-q / 2.0) + np.exp(-0.5 * ((q - 2.0) / 0.05) ** 2)
            + rng.normal(0.0, 0.01, shape))
    data[rng.random(shape) < 0.01] = 0.0
    data[rng.random(shape) < 0.01] = -0.0
    data[rng.random(shape) < 0.01] = np.nan
    vol = HKLVolume.from_arrays(data, (-2.2, 2.2), (-2.5, 2.5), (-1.8, 1.8), ub_matrix=UB)
    vol.mask[...] = rng.random(shape) > 0.05
    return vol


def _q_of_slab(vol: HKLVolume, i0: int, n: int):
    ub = np.asarray(vol.ub_matrix, dtype=np.float64)
    hh = np.asarray(vol.h_axis)[i0:i0 + n][:, None, None]
    k = np.asarray(vol.k_axis)[None, :, None]
    l_ = np.asarray(vol.l_axis)[None, None, :]
    qx = ub[0, 0] * hh + ub[0, 1] * k + ub[0, 2] * l_
    qy = ub[1, 0] * hh + ub[1, 1] * k + ub[1, 2] * l_
    qz = ub[2, 0] * hh + ub[2, 1] * k + ub[2, 2] * l_
    return qx, qy, qz, np.sqrt(qx * qx + qy * qy + qz * qz)


@pytest.mark.parametrize("n_cos, n_phi", [(8, 16), (3, 5), (20, 30), (300, 300)])
def test_a_voxels_cell_is_the_same_worked_out_over_the_slab_or_the_window(n_cos, n_phi):
    vol = _oblique()
    rng = np.random.default_rng(7_103)
    for i0, n in ((0, 1), (3, 9), (20, 16), (40, 5)):
        qx, qy, qz, q = _q_of_slab(vol, i0, n)
        whole = _direction_cell(qx, qy, qz, q, n_cos, n_phi)
        for lo, hi in ((0.0, 0.7), (1.5, 2.5), (0.0, 9.0)):
            window = (q >= lo) & (q < hi)
            window &= rng.random(q.shape) < 0.8
            part = _direction_cell(qx[window], qy[window], qz[window], q[window], n_cos, n_phi)
            assert np.array_equal(whole[window], part)
    # Q = 0, Q along ±z (cos θ = ±1), φ = ±π (Qy = ±0, Qx < 0)
    qx = np.array([0.0, 0.0, 0.0, -1.0, -1.0, 1.0])
    qy = np.array([0.0, 0.0, 0.0, 0.0, -0.0, 0.0])
    qz = np.array([0.0, 2.0, -2.0, 0.0, 0.0, 0.0])
    q = np.sqrt(qx * qx + qy * qy + qz * qz)
    whole = _direction_cell(qx, qy, qz, q, n_cos, n_phi)
    for i in range(q.size):
        assert whole[i] == _direction_cell(qx[i:i + 1], qy[i:i + 1], qz[i:i + 1], q[i:i + 1],
                                           n_cos, n_phi)[0]


def _calls(vol: HKLVolume, cfg: IsotropyConfig):
    """Windows as the stage asks for them: several shells, a narrow one, one
    beyond the box, and Al-frame windows with each cell's scale."""
    scale = np.random.default_rng(3_301).uniform(-0.02, 0.02, cfg.n_cos * cfg.n_phi)
    return [
        ([(1.6, 40, False), (0.4, 10, False), (2.6, 20, False)], None),
        ([(1.95, 5, False)], None),
        ([(1.7, 30, True), (2.4, 12, True)], scale),
        ([(3.0, 25, False)], None),
        ([(0.0, 8, False)], None),
    ]


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return (np.array_equal(a.median.view(np.uint64), b.median.view(np.uint64))
            and np.array_equal(a.grid, b.grid) and a.keeps == b.keeps
            and np.array_equal(a.offsets, b.offsets))


@pytest.mark.parametrize("slab", [None, 1, 4])
@pytest.mark.parametrize("max_voxels, n_cos, n_phi, dtype", [
    (6_000_000, 8, 16, np.uint8), (3_000, 8, 16, np.uint8), (6_000_000, 20, 30, np.uint16)])
def test_the_calls_with_the_cells_kept_are_the_calls_without(monkeypatch, slab, max_voxels,
                                                             n_cos, n_phi, dtype):
    vol = _oblique()
    cfg = IsotropyConfig(max_voxels=max_voxels, sample_per_bin=4, n_cos=n_cos, n_phi=n_phi)
    worked = []
    real = ri._direction_cell
    monkeypatch.setattr(ri, "_direction_cell",
                        lambda *a: worked.append(a[3].shape) or real(*a))
    kept = DirectionCells(vol, cfg)
    worked_kept = 0
    for windows, scale in _calls(vol, cfg):
        worked.clear()
        without = _cell_medians(vol, windows, cfg, slab=slab, cell_scale=scale)
        worked.clear()
        with_kept = _cell_medians(vol, windows, cfg, slab=slab, cell_scale=scale,
                                  directions=kept)
        worked_kept += len(worked)
        assert _same(with_kept, without)
    # every slab's cells worked out once, over the whole slab, and kept
    n_h = vol.data.shape[0]
    step = slab or max(1, min(16, n_h // 32))
    assert worked_kept == len(kept._slabs) > 0
    assert set(kept._slabs) <= {(i0, min(step, n_h - i0)) for i0 in range(0, n_h, step)}
    assert all(c.dtype == dtype and c.shape == (k[1], *vol.data.shape[1:])
               for k, c in kept._slabs.items())


def test_cells_kept_for_another_volume_or_other_cells_are_not_used():
    vol, other = _oblique(seed=1), _oblique(seed=2)
    cfg = IsotropyConfig()
    for kept in (DirectionCells(other, cfg), DirectionCells(vol, IsotropyConfig(n_cos=4))):
        for windows, scale in _calls(vol, cfg):
            assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale, directions=kept),
                         _cell_medians(vol, windows, cfg, cell_scale=scale))
        assert not kept._slabs


def test_low_memory_mode_keeps_nothing(monkeypatch):
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    vol, cfg = _oblique(), IsotropyConfig()
    kept = DirectionCells(vol, cfg)
    for windows, scale in _calls(vol, cfg):
        assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale, directions=kept),
                     _cell_medians(vol, windows, cfg, cell_scale=scale))
    assert not kept._slabs


def test_the_judging_functions_pass_the_cells_on():
    vol, cfg = _oblique(), IsotropyConfig()
    kept = DirectionCells(vol, cfg)
    shells = [(2.0, 0.12), (1.2, 0.1)]
    assert repr(judge_shells(vol, shells, cfg, directions=kept)) == repr(
        judge_shells(vol, shells, cfg))
    filled = len(kept._slabs)
    assert filled > 0
    rings = [(1.4, 0.1), (2.0, 0.12), (2.6, 0.1)]
    a = al_cell_scales(vol, rings, cfg, directions=kept)
    b = al_cell_scales(vol, rings, cfg)
    assert repr(a) == repr(b)
    clusters = [ri.AlCluster(lines=(2.0,), fwhm=0.12)]
    assert repr(judge_al_lines(vol, clusters, cfg, cell_scale=a.scale, directions=kept)) == repr(
        judge_al_lines(vol, clusters, cfg, cell_scale=a.scale))


def _bits(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(a).view(np.uint8)


def test_the_stage_with_the_cells_kept_is_the_stage_without(monkeypatch):
    # Al lines judged in each cell's Al frame: the strict rule, the cells'
    # scales and the Al lines' rule all read the kept cells.
    vol, _rings, _diffuse = al_volume(seed=5)
    made = []

    def run(keep: bool):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(pooled_rings, "DirectionCells",
                       (lambda *a: made.append(DirectionCells(*a)) or made[-1]) if keep
                       else (lambda *a: None))
            fresh = dataclasses.replace(vol, data=vol.data.copy(), mask=vol.mask.copy())
            return fit_pooled_rings(fresh, PooledRingConfig(), return_ring=True)

    without, kept = run(False), run(True)
    assert made and made[0]._slabs                     # the stage kept cells and read them
    assert kept.diagnostics.get("al_frame")            # the Al frame was measured
    for a, b in ((kept.cleaned.data, without.cleaned.data), (kept.ring, without.ring),
                 (kept.cleaned.mask, without.cleaned.mask)):
        assert a.dtype == b.dtype and np.array_equal(_bits(a), _bits(b))
    da = {k: v for k, v in kept.diagnostics.items() if k != "timing_s"}
    db = {k: v for k, v in without.diagnostics.items() if k != "timing_s"}
    assert repr(da) == repr(db)
