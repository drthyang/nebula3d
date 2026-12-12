# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The Laplace fill's neighbour map (``bragg_fill._laplace_fill``).

Natively each unknown's neighbours are found among its batch's unknowns
through a map from every voxel to its position in the batch (-1 off it);
lean memory (the browser's policy) searches the batch's sorted indices
instead. Both must hand the solver (``_pcg``) the same system, entry for entry
in the same order, so it runs the same arithmetic: the fill is the same to the
bit. The volumes here have holes inside, on every face of the box, against
unmeasured voxels (no flux across them), one walled in by unmeasured voxels
(no measured neighbour: the global median), several batches, and a region past
the batch size (the shell-median fill).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from nebula3d.analysis import bragg_fill
from nebula3d.analysis.bragg_fill import backfill_bragg
from nebula3d.core import HKLVolume
from nebula3d.run_policy import RunPolicy, use_policy

#: The functions the spies wrap, as the module defines them.
_PCG, _SOLVE_BATCH = bragg_fill._pcg, bragg_fill._laplace_solve_batch


def _volume(seed: int, shape: tuple[int, int, int] = (17, 19, 23),
            dtype: type = np.float64) -> tuple[HKLVolume, np.ndarray]:
    """Random data with punched boxes, unmeasured voxels and the punch record."""
    rng = np.random.default_rng(seed)
    data = rng.normal(1.0, 0.3, shape)
    sigma = rng.uniform(0.05, 0.2, shape)
    punched = np.zeros(shape, dtype=bool)
    unmeasured = np.zeros(shape, dtype=bool)
    n0, n1, n2 = shape
    for _ in range(14):  # small holes anywhere, some touching a face
        c = rng.integers(0, np.array(shape))
        r = rng.integers(0, 3, size=3)
        punched[max(c[0] - r[0], 0):c[0] + r[0] + 1, max(c[1] - r[1], 0):c[1] + r[1] + 1,
                max(c[2] - r[2], 0):c[2] + r[2] + 1] = True
    punched[0:2, 3:6, 4:7] = True              # on the h = 0 face
    punched[n0 - 2:, n1 - 3:, 10:12] = True    # on an edge of the box
    punched[6:9, 0:2, n2 - 3:] = True          # on the k = 0 and l = n faces
    punched[8:13, 8:12, 9:15] = True           # one larger hole
    unmeasured[9:12, 13:16, 2:5] = True        # unmeasured voxels beside a hole
    punched[9:12, 12, 2:5] = True
    unmeasured[2:7, 12:17, 15:20] = True       # a hole walled in by unmeasured voxels
    unmeasured[3:6, 13:16, 16:19] = False
    punched[3:6, 13:16, 16:19] = True
    punched &= ~unmeasured
    data[unmeasured] = 0.0
    sigma[unmeasured] = 0.0
    axes = [(np.arange(n) - n // 2) * 0.1 for n in shape]
    vol = HKLVolume(data=data.astype(dtype), sigma=sigma.astype(dtype),
                    mask=~(punched | unmeasured), h_axis=axes[0], k_axis=axes[1],
                    l_axis=axes[2], ub_matrix=2 * np.pi * np.eye(3) / 4.0)
    return vol, punched


def _fill(vol: HKLVolume, punched: np.ndarray, max_unknowns: int,
          monkeypatch: pytest.MonkeyPatch, *, lean: bool,
          ) -> tuple[HKLVolume, list[dict[str, Any]], list[Any]]:
    """The Laplace fill in native or low-memory mode, its batches in turn on
    one thread, with every system the solver got and every map the batches
    got, in the batches' order."""
    systems: list[dict[str, Any]] = []
    maps: list[Any] = []

    def pcg(a: Any, b: np.ndarray, x0: np.ndarray, dinv: np.ndarray, **kw: Any) -> Any:
        systems.append({
            "shape": a.shape, "data": a.data.copy(), "indices": a.indices.copy(),
            "indptr": a.indptr.copy(), "b": b.copy(), "x0": x0.copy(), "dinv": dinv.copy(),
            "own": [arr.base is None and arr.flags.c_contiguous for arr in (b, x0, dinv)]})
        return _PCG(a, b, x0, dinv, **kw)

    def batch(idx: np.ndarray, comp: np.ndarray, flat: np.ndarray, known: np.ndarray,
              shape: tuple[int, ...], global_fill: float, where: Any = None) -> Any:
        # the map as the batch gets it: its own positions, -1 everywhere else
        maps.append(None if where is None else (where.dtype, where.size,
                                                where[idx].copy(), int((where >= 0).sum())))
        return _SOLVE_BATCH(idx, comp, flat, known, shape, global_fill, where)

    monkeypatch.setattr(bragg_fill, "_pcg", pcg)
    monkeypatch.setattr(bragg_fill, "_laplace_solve_batch", batch)
    with use_policy(RunPolicy(lean_memory=lean, thin_sample=lean, threads=1)):
        out = backfill_bragg(vol, method="laplace", punched=punched,
                             laplace_max_unknowns=max_unknowns, direct_beam_fill=False,
                             report=lambda _note: None)
    return out, systems, maps


def _same_bits(a: np.ndarray, b: np.ndarray) -> bool:
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("max_unknowns", [40, 150, 10_000])
@pytest.mark.parametrize("seed", [3, 11])
def test_the_map_hands_the_solver_the_searched_system(
        seed: int, max_unknowns: int, dtype: type, monkeypatch: pytest.MonkeyPatch) -> None:
    vol, punched = _volume(seed, dtype=dtype)
    native, sys_n, maps_n = _fill(vol, punched, max_unknowns, monkeypatch, lean=False)
    lean, sys_l, maps_l = _fill(vol, punched, max_unknowns, monkeypatch, lean=True)

    assert all(m is not None for m in maps_n) and all(m is None for m in maps_l)
    assert len(maps_n) >= 1 and len(sys_n) == len(sys_l) >= 1
    if max_unknowns == 40:
        assert len(maps_n) > 2   # several batches, and a region past the size
    for s_n, s_l in zip(sys_n, sys_l):
        assert s_n["shape"] == s_l["shape"]
        for key in ("data", "indices", "indptr", "b", "x0", "dinv"):
            assert _same_bits(s_n[key], s_l[key]), key
        # fresh arrays, not views at an offset into another (the solver's dot
        # products depend on alignment: docs/development.md, same-bits gate)
        assert all(s_n["own"]) and all(s_l["own"])
    for name in ("data", "sigma", "mask"):
        assert _same_bits(getattr(native, name), getattr(lean, name)), name


def test_each_batch_sees_only_its_own_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    vol, punched = _volume(5)
    _out, _systems, maps = _fill(vol, punched, 40, monkeypatch, lean=False)
    assert len(maps) > 2
    for dtype, size, at_idx, n_set in maps:
        assert dtype == np.int32 and size == vol.data.size
        np.testing.assert_array_equal(at_idx, np.arange(at_idx.size))
        assert n_set == at_idx.size   # nothing left from an earlier batch


def test_low_memory_mode_keeps_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    vol, punched = _volume(7)
    _out, _systems, maps = _fill(vol, punched, 40, monkeypatch, lean=True)
    assert maps and all(m is None for m in maps)
