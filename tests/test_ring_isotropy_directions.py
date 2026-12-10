"""The shells' judging keeps every voxel's direction cell across its passes.

The ring stage judges its shells in several calls of ``_cell_medians`` on one
volume (``judge_shells``, ``al_cell_scales``, ``judge_al_lines``). Each call
worked out every window voxel's direction cell (cos θ band × φ sector) again;
natively, inside ``keep_direction_cells`` (which ``_find_shells`` opens), a
``DirectionCells`` now keeps each slab's cells from the first call that reads
it, worked out over the whole slab instead of the window's voxels. The judging
functions are called as before. These tests hold the kept cells to the ones
worked out per call, and the calls, the judging and the whole stage to the
runs without them, bit for bit.
"""

from __future__ import annotations

import contextlib
import dataclasses

import numpy as np
import pytest

from nebula3d.core import HKLVolume
from nebula3d.preprocessing import PooledRingConfig, fit_pooled_rings, pooled_rings
from nebula3d.preprocessing import ring_isotropy as ri
from nebula3d.preprocessing.ring_isotropy import (
    IsotropyConfig,
    _cell_medians,
    _direction_cell,
    al_cell_scales,
    judge_al_lines,
    judge_shells,
    keep_direction_cells,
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


def _all(vol: HKLVolume, cfg: IsotropyConfig) -> list:
    """Every call of :func:`_calls`, run now."""
    return [_cell_medians(vol, windows, cfg, cell_scale=scale)
            for windows, scale in _calls(vol, cfg)]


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
    worked_kept = 0
    with keep_direction_cells(vol, cfg) as kept:
        for windows, scale in _calls(vol, cfg):
            worked.clear()
            with keep_direction_cells(vol, IsotropyConfig(n_cos=n_cos + 1)):  # not these cells
                without = _cell_medians(vol, windows, cfg, slab=slab, cell_scale=scale)
            worked.clear()
            with_kept = _cell_medians(vol, windows, cfg, slab=slab, cell_scale=scale)
            worked_kept += len(worked)
            assert _same(with_kept, without)
    assert kept is not None
    # every slab's cells worked out once, over the whole slab, and kept
    n_h = vol.data.shape[0]
    step = slab or max(1, min(16, n_h // 32))
    # each kept slab's cells worked out once, plane by plane, and never again
    assert worked_kept == sum(k[1] for k in kept._slabs) > 0
    assert set(kept._slabs) <= {(i0, min(step, n_h - i0)) for i0 in range(0, n_h, step)}
    assert all(c.dtype == dtype and c.shape == (k[1], *vol.data.shape[1:])
               for k, c in kept._slabs.items())
    # one volume-sized block, handed back whole: every slab is a view of it
    assert all(np.shares_memory(c, kept._cells) for c in kept._slabs.values())


def test_cells_kept_for_another_volume_or_other_cells_are_not_used():
    vol, other = _oblique(seed=1), _oblique(seed=2)
    cfg = IsotropyConfig()
    plain = _all(vol, cfg)
    for owner, owner_cfg in ((other, cfg), (vol, IsotropyConfig(n_cos=4))):
        with keep_direction_cells(owner, owner_cfg) as kept:
            for (windows, scale), want in zip(_calls(vol, cfg), plain):
                assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale), want)
        assert kept is not None and not kept._slabs


def test_low_memory_mode_keeps_nothing(monkeypatch):
    vol, cfg = _oblique(), IsotropyConfig()
    plain = _all(vol, cfg)
    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    lean = _all(vol, cfg)
    with keep_direction_cells(vol, cfg) as kept:     # opened in low-memory mode: nothing kept
        assert kept is None
        for (windows, scale), want in zip(_calls(vol, cfg), lean):
            assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale), want)
    monkeypatch.delenv("NEBULA3D_LOW_MEMORY")
    with keep_direction_cells(vol, cfg) as kept:     # opened natively, read in low-memory mode
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
        for (windows, scale), want in zip(_calls(vol, cfg), lean):
            assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale), want)
        assert kept is not None and not kept._slabs   # read in low-memory mode: nothing stored
        monkeypatch.delenv("NEBULA3D_LOW_MEMORY")
        for (windows, scale), want in zip(_calls(vol, cfg), plain):
            assert _same(_cell_medians(vol, windows, cfg, cell_scale=scale), want)
    assert kept is not None and kept._slabs


def test_the_context_ends_with_its_block_and_nests():
    vol, cfg = _oblique(), IsotropyConfig()
    with keep_direction_cells(vol, cfg) as outer:
        with keep_direction_cells(vol, cfg) as inner:
            assert ri._KEPT_CELLS.get() is inner
        assert ri._KEPT_CELLS.get() is outer
    assert ri._KEPT_CELLS.get() is None
    with pytest.raises(RuntimeError), keep_direction_cells(vol, cfg):
        raise RuntimeError
    assert ri._KEPT_CELLS.get() is None


def test_the_judging_functions_keep_their_signatures_and_read_the_cells():
    vol, cfg = _oblique(), IsotropyConfig()
    shells = [(2.0, 0.12), (1.2, 0.1)]
    rings = [(1.4, 0.1), (2.0, 0.12), (2.6, 0.1)]
    clusters = [ri.AlCluster(lines=(2.0,), fwhm=0.12)]
    plain_shells = repr(judge_shells(vol, shells, cfg))
    plain_scales = al_cell_scales(vol, rings, cfg)
    plain_al = repr(judge_al_lines(vol, clusters, cfg, cell_scale=plain_scales.scale))
    with keep_direction_cells(vol, cfg) as kept:
        assert repr(judge_shells(vol, shells, cfg)) == plain_shells
        assert kept is not None and kept._slabs
        scales = al_cell_scales(vol, rings, cfg)
        assert repr(scales) == repr(plain_scales)
        assert repr(judge_al_lines(vol, clusters, cfg, cell_scale=scales.scale)) == plain_al


def _bits(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(a).view(np.uint8)


def test_the_stage_with_the_cells_kept_is_the_stage_without(monkeypatch):
    # Al lines judged in each cell's Al frame: the strict rule, the cells'
    # scales and the Al lines' rule all read the kept cells.
    vol, _rings, _diffuse = al_volume(seed=5)
    made = []

    @contextlib.contextmanager
    def recording(v, c):
        with keep_direction_cells(v, c) as cells:
            made.append(cells)
            yield cells

    @contextlib.contextmanager
    def nothing(v, c):
        yield None

    def run(keep: bool):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(pooled_rings, "keep_direction_cells", recording if keep else nothing)
            fresh = dataclasses.replace(vol, data=vol.data.copy(), mask=vol.mask.copy())
            return fit_pooled_rings(fresh, PooledRingConfig(), return_ring=True)

    without, kept = run(False), run(True)
    assert made and made[0] is not None and made[0]._slabs   # the stage kept cells and read them
    assert kept.diagnostics.get("al_frame")            # the Al frame was measured
    for a, b in ((kept.cleaned.data, without.cleaned.data), (kept.ring, without.ring),
                 (kept.cleaned.mask, without.cleaned.mask)):
        assert a.dtype == b.dtype and np.array_equal(_bits(a), _bits(b))
    da = {k: v for k, v in kept.diagnostics.items() if k != "timing_s"}
    db = {k: v for k, v in without.diagnostics.items() if k != "timing_s"}
    assert repr(da) == repr(db)
