# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Four stable sorts of a |Q| shell index done by radix: the shell floors'
gather of the values it collects (``flatten_floors._pass``), the backfill's
``q_shell`` lookup (``bragg_fill._radial_background_lookup``), the punch's
shell statistics (``BraggRemover._q_shell_stats``, the search's thresholds)
and the ring profiles' grouping by shell for the estimators other than the
median (``radial_background._robust_radial_profile``).

Each calls ``utils.sorting.stable_argsort_small`` where it called
``np.argsort(key, kind="stable")`` (the ``q_shell`` lookup and the shell
statistics natively only: in low-memory mode, the browser's, they keep numpy's
sort, whose scratch is smaller; the ring profiles' int64 index is sorted by
radix in both modes, numpy's stable sort of it having the larger scratch); a
stable sort's permutation is unique, so the results must be the numpy call's
to the bit. Held here against the numpy call patched back in, on values with
ties and signed zeros, in float64 and float32, natively and in low-memory
mode; and the keys are checked to fit the radix sort, so the faster path is
the one taken.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np
import pytest

from nebula3d.analysis import bragg, bragg_fill
from nebula3d.core import HKLVolume
from nebula3d.preprocessing import flatten_floors as ff
from nebula3d.preprocessing import radial_background as rb
from nebula3d.utils.sorting import as_uint16_key

DTYPES = pytest.mark.parametrize("dtype", [np.float64, np.float32])
MODES = pytest.mark.parametrize("lean", [False, True], ids=["native", "low-memory"])


def _numpys(key: Any) -> np.ndarray:
    return np.argsort(np.asarray(key), kind="stable")


def _volume(seed: int, dtype: type, shape: tuple[int, int, int] = (25, 27, 29)) -> HKLVolume:
    """Values with ties, signed zeros and NaNs; the core and corners unmeasured."""
    rng = np.random.default_rng(seed)
    ub = 2 * np.pi * (np.eye(3) / 4.0 + 0.02 * rng.normal(size=(3, 3)))
    vol = HKLVolume.from_arrays(np.zeros(shape), (-3, 3), (-3.5, 3.5), (-4, 4), ub_matrix=ub,
                                dtype=dtype)
    q = vol.q_magnitude()
    data = np.round(1.0 + 0.2 * q ** 2 + rng.gamma(2.0, 0.5, shape), 1)
    zeros = rng.random(shape) < 0.15
    data[zeros] = rng.choice([0.0, -0.0], int(zeros.sum()))
    data[rng.random(shape) < 0.02] = np.nan
    vol.data[...] = data
    vol.sigma[...] = rng.uniform(0.1, 0.3, shape)
    vol.mask &= (q > 0.6) & (q < 0.9 * q.max())
    return vol


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    a, b = np.asarray(a), np.asarray(b)
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _spy_keys(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[np.ndarray]:
    keys: list[np.ndarray] = []
    real = module.stable_argsort_small

    def spy(key: Any) -> np.ndarray:
        keys.append(np.asarray(key).copy())
        return real(key)
    monkeypatch.setattr(module, "stable_argsort_small", spy)
    return keys


def _mode(monkeypatch: pytest.MonkeyPatch, lean: bool) -> None:
    if lean:
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "1")
    else:
        monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)


def _small_budgets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Budgets small enough that many bins are collected at once (as in
    tests/test_shell_floors.py), so the gather sorts many slots."""
    budget = ff._Budget(slab_voxels=4096, collect=300, first_bins=256, rows=8, batch=512)
    monkeypatch.setattr(ff, "_NATIVE", budget)
    monkeypatch.setattr(ff, "_LEAN", budget)
    monkeypatch.setattr(ff, "_COLLECT_BIN", 16)
    monkeypatch.setattr(ff, "_MAX_PASSES", 400)


@MODES
@DTYPES
@pytest.mark.parametrize("small", [False, True], ids=["defaults", "small budgets"])
def test_shell_floors_are_numpys_sorts(dtype: type, lean: bool, small: bool,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    _mode(monkeypatch, lean)
    if small:
        _small_budgets(monkeypatch)
    vol = _volume(31, dtype)
    before = dataclasses.replace(vol, data=vol.data + np.asarray(0.5, dtype=vol.data.dtype))
    keys = _spy_keys(monkeypatch, ff)
    got = ff.shell_floors(vol, before=before, q_step=0.2, min_count=1)
    assert keys and all(as_uint16_key(k).dtype == np.uint16 for k in keys if k.size)
    monkeypatch.setattr(ff, "stable_argsort_small", _numpys)
    want = ff.shell_floors(vol, before=before, q_step=0.2, min_count=1)
    for field in dataclasses.fields(got):
        assert _same(getattr(got, field.name), getattr(want, field.name)), field.name


@MODES
@DTYPES
@pytest.mark.parametrize("q_step", [0.05, 0.2])
def test_the_q_shell_lookup_is_numpys_sort(dtype: type, lean: bool, q_step: float,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    _mode(monkeypatch, lean)
    vol = _volume(32, dtype)
    valid = vol.mask & np.isfinite(vol.data)
    keys = _spy_keys(monkeypatch, bragg_fill)
    got = bragg_fill._radial_background_lookup(vol, valid, q_step, 20)
    if lean:
        assert keys == []   # numpy's own sort in low-memory mode
    else:
        assert len(keys) == 1 and as_uint16_key(keys[0]).dtype == np.uint16
    monkeypatch.setattr(bragg_fill, "stable_argsort_small", _numpys)
    want = bragg_fill._radial_background_lookup(vol, valid, q_step, 20)
    for name in ("bin_idx", "levels", "sigmas", "counts"):
        assert _same(getattr(got, name), getattr(want, name)), name


def test_the_q_shell_fill_is_numpys_sort(monkeypatch: pytest.MonkeyPatch) -> None:
    vol = _volume(33, np.float64)
    q = vol.q_magnitude()
    punched = vol.mask & (np.abs(q - 1.5) < 0.08)
    vol.mask &= ~punched
    got = bragg_fill.backfill_bragg(vol, method="q_shell", punched=punched, report=lambda _m: None)
    monkeypatch.setattr(bragg_fill, "stable_argsort_small", _numpys)
    want = bragg_fill.backfill_bragg(vol, method="q_shell", punched=punched,
                                     report=lambda _m: None)
    for name in ("data", "sigma", "mask"):
        assert _same(getattr(got, name), getattr(want, name)), name


@MODES
@DTYPES
@pytest.mark.parametrize("q_step", [0.05, 0.2])
@pytest.mark.parametrize("coarse", [False, True], ids=["fine", "coarse"])
def test_the_punch_shell_statistics_are_numpys_sort(dtype: type, lean: bool, q_step: float,
                                                     coarse: bool,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Coarse values (whole numbers) leave most shells with a zero MAD, so their
    scatter is the standard deviation of the shell's values in sorted order, a
    sum whose last bits follow that order."""
    _mode(monkeypatch, lean)
    vol = _volume(34, dtype)
    if coarse:
        vol.data[...] = np.round(vol.data)
    keys = _spy_keys(monkeypatch, bragg)
    got = bragg.BraggRemover._q_shell_stats(vol, q_step, 20)
    got_thr = bragg.BraggRemover._q_shell_thresholds(vol, q_step, 3.0, 0.0)
    if lean:
        assert keys == []   # numpy's own sort in low-memory mode
    else:
        assert len(keys) == 2 and all(as_uint16_key(k).dtype == np.uint16 for k in keys)
    monkeypatch.setattr(bragg, "stable_argsort_small", _numpys)
    want = bragg.BraggRemover._q_shell_stats(vol, q_step, 20)
    want_thr = bragg.BraggRemover._q_shell_thresholds(vol, q_step, 3.0, 0.0)
    assert len(got) == len(want) == 4
    for name, g, w in zip(("bin_idx", "median", "scale", "count"), got, want):
        assert _same(g, w), name
    assert all(_same(g, w) for g, w in zip(got_thr, want_thr))
    # and the definition the sort keeps: each shell's values by a mask, in voxel order
    b_idx = got[0]
    valid = vol.mask & np.isfinite(vol.data)
    for b in range(got[1].size):
        seg = vol.data[valid & (b_idx == b)].astype(np.float64)
        if seg.size < 20:
            assert np.isnan(got[1][b]) and np.isnan(got[2][b])
            continue
        med = float(np.median(seg))
        mad = float(np.median(np.abs(seg - med)))
        scale = 1.4826 * mad if mad > 0 else (float(np.std(seg)) or 1.0)
        assert _same(got[1][b], med) and _same(got[2][b], scale), b
    if coarse:  # some shells have a zero MAD: their scatter is the standard deviation
        b, med = got[0], got[1]
        valid = vol.mask & np.isfinite(vol.data)
        assert any(np.median(np.abs(vol.data[valid & (b == k)].astype(np.float64) - med[k])) == 0
                   for k in np.flatnonzero(np.isfinite(med)))


@MODES
@pytest.mark.parametrize("method", ["trimmed_mean", "winsorized_mean", "huber"])
@pytest.mark.parametrize("inside", [True, False], ids=["all inside", "some outside"])
def test_the_ring_profiles_grouping_is_numpys_sort(method: str, lean: bool, inside: bool,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """The estimators read each shell's values in their order (a mean is a sum
    in that order), so the grouping's order shows in the profile's bits."""
    _mode(monkeypatch, lean)
    rng = np.random.default_rng(35)
    n = 20000
    q = rng.uniform(1.5, 6.0, n) if inside else rng.uniform(1.0, 6.5, n)
    values = np.round(rng.gamma(2.0, 0.5, n) + 1.0 / q, 1)
    zeros = rng.random(n) < 0.1
    values[zeros] = rng.choice([0.0, -0.0], int(zeros.sum()))
    edges = np.arange(1.5, 6.0 + 0.05, 0.05)
    keys = _spy_keys(monkeypatch, rb)
    got = rb._robust_radial_profile(q, values, edges, (10.0, 80.0), 3, method)
    assert len(keys) == 1 and as_uint16_key(keys[0]).dtype == np.uint16
    monkeypatch.setattr(rb, "stable_argsort_small", _numpys)
    want = rb._robust_radial_profile(q, values, edges, (10.0, 80.0), 3, method)
    assert _same(got[0], want[0]) and _same(got[1], want[1])
    assert np.isfinite(got[0]).sum() > 50
    # and the definition the grouping keeps: each shell's values by a mask, in their order
    shell = np.digitize(q, edges) - 1
    prof = np.full(edges.size - 1, np.nan)
    for b in range(edges.size - 1):
        sel = values[shell == b]
        if sel.size >= 3:
            prof[b] = rb._robust_bin_stat(sel, 10.0, 80.0, method)
        elif sel.size:
            prof[b] = float(np.median(sel))
    assert _same(got[0], prof)
