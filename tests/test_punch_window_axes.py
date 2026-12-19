# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The punch's windows by broadcasting instead of ``np.meshgrid``.

The punch builds the H, K and L coordinates of a small window around every
node, peak and punch: the detection's ``_core_moments``,
``_peak_significance``, ``_background_shell`` and ``_broader_than_bragg``, and
the footprint module's cuts (``Footprints.cut``).  They take them from
``footprint.window_axes``, three arrays that broadcast to the window instead of
``np.meshgrid``'s three window-sized copies; every use is elementwise, so each
voxel gets the same operands in the same order, except ``_core_moments``' sums
of products with its weights, which it makes C-ordered first, as meshgrid's
products were.  Held here, against ``np.meshgrid`` patched back in: the
coordinates; the quadratic forms (plain, stretched into a capsule, and the
axis-aligned radii with their φ-tail) as floats, bit for bit, on windows whose
offsets hold signed zeros and whose matrices are tilted, diagonal or have
zeros; each window function's results; the moments with Fortran-ordered
weights; and the punch's output on the
demo, on the dev case with a turned UB with the rotation-aware round 1 (the
capsule and the tail sweep), in the Q frame and with the direct beam punched
as an HKL ellipsoid and as the legacy φ-tailed box.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis import bragg, footprint
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.footprint import Footprint, Footprints, Place
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams, bragg_remover
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.validation import build, case_named

_VOLUMES: dict[str, HKLVolume] = {}


def _meshgrid(h: np.ndarray, k: np.ndarray, l: np.ndarray) -> tuple[np.ndarray, ...]:
    return tuple(np.meshgrid(h, k, l, indexing="ij"))


def _with_axes(monkeypatch: pytest.MonkeyPatch, axes: Any) -> None:
    """*axes* in place of ``window_axes``, for the footprint module and for the
    detection (which imports it by name)."""
    monkeypatch.setattr(footprint, "window_axes", axes)
    monkeypatch.setattr(bragg, "window_axes", axes)


def _volume(name: str) -> HKLVolume:
    if name not in _VOLUMES:
        _VOLUMES[name] = demo_volume(61) if name == "demo" else build(case_named("dev-ub"), 81).raw
    return _VOLUMES[name]


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, tuple) or isinstance(b, tuple):
        return (isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b)
                and all(_same(x, y) for x, y in zip(a, b)))
    if a is None or b is None:
        return a is b
    a, b = np.asarray(a), np.asarray(b)
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _matrices(rng: np.random.Generator) -> list[np.ndarray]:
    """Tilted SPD matrices, a diagonal one, one with exact zeros off the diagonal."""
    out = []
    for _ in range(4):
        m = rng.normal(size=(3, 3))
        out.append(m @ m.T + np.diag(rng.uniform(0.5, 3.0, 3)) * 30.0)
    out.append(np.diag([40.0, 90.0, 25.0]))
    z = np.diag([50.0, 60.0, 70.0])
    z[0, 1] = z[1, 0] = 7.5
    out.append(z)
    return out


def _offsets(rng: np.random.Generator) -> list[tuple[np.ndarray, ...]]:
    """1-D offsets of windows, centred on a voxel (an exact 0.0, and −0.0 by
    negation) and off one."""
    out = []
    for n, m, p in ((5, 7, 9), (1, 4, 3), (11, 11, 11), (6, 1, 1)):
        step = rng.uniform(0.01, 0.1)
        for shift in (0.0, rng.uniform(-0.5, 0.5) * step):
            h = (np.arange(n) - n // 2) * step - shift
            k = (np.arange(m) - m // 2) * step * 1.3 - shift
            l = -((np.arange(p) - p // 2) * step * 0.7) - shift
            out.append((h, k, l))
    return out


def test_the_window_axes_broadcast_to_meshgrid() -> None:
    rng = np.random.default_rng(1)
    for h, k, l in _offsets(rng):
        open_ = footprint.window_axes(h, k, l)
        full = _meshgrid(h, k, l)
        shape = full[0].shape
        assert np.broadcast_shapes(*(x.shape for x in open_)) == shape
        for x, y in zip(open_, full):
            assert _same(np.ascontiguousarray(np.broadcast_to(x, shape)), y)


def _quad(dh: Any, dk: Any, dl: Any, a: np.ndarray) -> Any:
    # footprint.ellipsoid_inside's form, written as it is there
    return (a[0, 0] * dh * dh + a[1, 1] * dk * dk + a[2, 2] * dl * dl
            + 2.0 * a[0, 1] * dh * dk + 2.0 * a[0, 2] * dh * dl + 2.0 * a[1, 2] * dk * dl)


def _capsule(dh: Any, dk: Any, dl: Any, a: np.ndarray, s: np.ndarray) -> Any:
    # footprint.capsule_inside's floats, written as they are there
    a_s = a @ s
    sas = float(s @ a_s)
    quad = _quad(dh, dk, dl, a)
    proj = a_s[0] * dh + a_s[1] * dk + a_s[2] * dl
    t = np.clip(proj / sas, -1.0, 1.0)
    return quad - 2.0 * t * proj + t * t * sas


def _radii_tail(dh: Any, dk: Any, dl: Any) -> Any:
    # the axis-aligned radii and the legacy φ-tail of a box's cut, as written there
    rh, rk, rl, krad, lrad, ktan, ltan = 0.21, 0.13, 0.17, 0.6, 0.8, -0.8, 0.6
    d_rad = dk * krad + dl * lrad
    d_tan = dk * ktan + dl * ltan
    return ((dh / rh) ** 2 + (dk / rk) ** 2 + (dl / rl) ** 2,
            (dh / rh) ** 2 + (d_rad / 0.3) ** 2 + (d_tan / 0.45) ** 2)


def test_the_window_floats_are_meshgrids() -> None:
    rng = np.random.default_rng(2)
    for offsets in _offsets(rng):
        open_, full = footprint.window_axes(*offsets), _meshgrid(*offsets)
        for a in _matrices(rng):
            q_open, q_full = _quad(*open_, a), _quad(*full, a)
            assert _same(q_open, q_full)
            assert _same(footprint.ellipsoid_inside(*open_, shape_matrix=a),
                         footprint.ellipsoid_inside(*full, shape_matrix=a))
            for s in (rng.normal(size=3) * 0.05, np.array([0.0, 0.03, -0.0])):
                assert _same(_capsule(*open_, a, s), _capsule(*full, a, s))
                assert _same(footprint.capsule_inside(*open_, a, s),
                             footprint.capsule_inside(*full, a, s))
        assert _same(_radii_tail(*open_), _radii_tail(*full))
        r = (0.2, 0.15, 0.3)
        assert _same(footprint.ellipsoid_inside(*open_, radii=r),
                     footprint.ellipsoid_inside(*full, radii=r))


def _peak_voxels(vol: HKLVolume, rem: BraggRemover) -> list[tuple[int, int, int]]:
    """The detected peaks' voxels and a neighbour of each, a few voxels
    anywhere, and two corners."""
    rng = np.random.default_rng(4)
    out = []
    for p in rem.detect(vol).peaks[:30]:
        out.append((p.ih, p.ik, p.il))
        out.append(tuple(min(max(i + int(rng.integers(-1, 2)), 0), n - 1)
                         for i, n in zip((p.ih, p.ik, p.il), vol.shape)))
    out += [tuple(int(rng.integers(0, n)) for n in vol.shape) for _ in range(8)]
    out += [(0, 0, 0), tuple(n - 1 for n in vol.shape)]
    return out  # type: ignore[return-value]


def _results(rem: BraggRemover, vol: HKLVolume, idx: tuple[int, int, int]) -> list[Any]:
    """Every function that builds a window, at voxel *idx*."""
    out: list[Any] = []
    centre = (float(vol.h_axis[idx[0]]), float(vol.k_axis[idx[1]]), float(vol.l_axis[idx[2]]))
    stats = rem._window_stats(vol, idx)
    bg = 0.0 if stats is None else stats[0]
    box = rem._box(vol, idx, (3, 3, 3))
    out.append(rem._core_moments(vol, idx, bg, box))
    out.append(rem._core_moments(vol, idx, bg, box, about=(0.0, 0.0, 0.0)))
    out.append(rem._peak_significance(vol, idx, bg, 0.5))
    out.append(rem._background_shell(vol, idx))
    out.append([rem._broader_than_bragg(vol, idx, noise) for noise in (0.5, 1e-3)])
    out.append(rem._measure_core(vol, centre))
    # The cuts: the node ellipsoid guarded about its node (under the group's H
    # forms), the same stretched into a capsule, a box with a φ-tail, and a box
    # centred exactly at the origin.
    forms = (None if rem.symmetry_ops is None
             else GridSymmetry.for_volume(vol, rem.symmetry_ops).h_forms())
    fp = Footprints(vol, rem, h_forms=forms, integer_h_guard_hkl=0.05)
    radii = (0.2, 0.25, 0.15)
    node = fp.size(centre)
    hole = Footprint.box(radii) if node is None else Footprint.fixed(node.shape)
    origin = tuple(int(np.argmin(np.abs(a))) for a in (vol.h_axis, vol.k_axis, vol.l_axis))
    for item in (
            (hole, Place(centre, idx, node=tuple(round(c) for c in centre)), False),
            (hole, Place(centre, idx, stretch=(0.05, -0.02, 0.0)), False),
            (Footprint.box(radii, 0.12), Place(centre, idx), False),
            (Footprint.box((0.3, 0.2, 0.25)), Place((0.0, 0.0, 0.0), origin), False)):
        keep = np.ones(vol.shape, dtype=bool)
        fp.carve(keep, [item])
        out.append(keep)
    return out


@pytest.mark.parametrize("case", ["demo", "dev-ub"])
def test_each_window_function_is_the_same_with_meshgrid(
        case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    vol = _volume(case)
    groups = (None, laue_group("6/mmm").ops) if case == "demo" else (None,)
    for ops in groups:
        rem = bragg_remover(PunchParams())
        if ops is not None:   # forms of H with two coefficients (hexagonal): partial grids add up
            rem.symmetry_ops = ops
        for idx in _peak_voxels(vol, rem):
            got = _results(rem, vol, idx)
            _with_axes(monkeypatch, _meshgrid)
            want = _results(rem, vol, idx)
            monkeypatch.undo()
            for i, (g, w) in enumerate(zip(got, want, strict=True)):
                assert _same(g, w), (idx, i)


def test_the_moments_are_meshgrids_whatever_the_weights_order(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """With Fortran-ordered weights a broadcast product is Fortran-ordered and
    meshgrid's was C-ordered; the sums follow the memory order, so
    ``_core_moments`` makes its weights C-ordered.  Every 3-D ``np.where``
    (the excess and the weights) is made Fortran-ordered here."""
    vol = _volume("demo")
    rem = bragg_remover(PunchParams())
    voxels = _peak_voxels(vol, rem)
    stats = [rem._window_stats(vol, idx) for idx in voxels]
    real_where = np.where

    def fortran_where(*args: Any) -> Any:
        out = real_where(*args)
        return np.asfortranarray(out) if len(args) == 3 and np.ndim(out) == 3 else out

    measured = 0
    for idx, st in zip(voxels, stats):
        bg = 0.0 if st is None else st[0]
        box = rem._box(vol, idx, (3, 3, 3))
        monkeypatch.setattr(np, "where", fortran_where)
        got = rem._core_moments(vol, idx, bg, box)
        _with_axes(monkeypatch, _meshgrid)
        want = rem._core_moments(vol, idx, bg, box)
        monkeypatch.undo()
        assert _same(got, want), idx
        measured += got is not None
    assert measured > 10


def _punch(case: str, params: PunchParams) -> tuple[bytes, str]:
    vol = _volume("dev-ub" if case.startswith("dev-ub") else "demo")
    symmetry = (GridSymmetry.for_volume(vol, laue_group("mmm").ops) if case == "demo" else None)
    out = pipeline.punch_bragg_output(vol, params, symmetry=symmetry)
    masks = b"".join(np.ascontiguousarray(a).tobytes() for a in (out.volume.mask, out.punched,
                                                                   out.round2) if a is not None)
    return masks, json.dumps(out.profile, sort_keys=True)


CASES = {
    "demo": PunchParams(),
    "dev-ub-rotation-aware": PunchParams(rotation_aware=True),
    "demo-q-frame": PunchParams(punch_frame="q"),
    "demo-beam-ellipsoid": PunchParams(incident_beam_q_radii=None),
    "demo-beam-box": PunchParams(incident_beam_q_radii=None, incident_beam_ellipsoid_radii_hkl=None,
                                 incident_beam_phi_tail_hkl=0.15),
}


@pytest.mark.parametrize("case", list(CASES))
def test_the_punch_is_the_same_with_meshgrid(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = footprint.window_axes

    def spy(*axes: np.ndarray) -> Any:
        calls.append(1)
        return real(*axes)

    _with_axes(monkeypatch, spy)
    got = _punch(case, CASES[case])
    assert len(calls) > 100
    _with_axes(monkeypatch, _meshgrid)
    want = _punch(case, CASES[case])
    assert got[0] == want[0]
    assert got[1] == want[1]
