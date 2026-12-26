# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""What is stored under the mask does not matter to the backfill.

A masked voxel may hold anything: zero (a Mantid file, once read), the Bragg
peak the punch left there, or NaN (an HDF5 file, a volume made in Python).  The
fill must be the same, and no voxel may come out marked measured with an
intensity that is not a number.
"""

from __future__ import annotations

import itertools
import json

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline
from nebula3d.analysis import backfill_bragg
from nebula3d.core import HKLVolume

METHODS = ("laplace", "local", "q_shell")
N = 25
C = N // 2

DEAD = (slice(5, 7), slice(16, 18), slice(6, 9))      # a dead pocket, inside the data
PUNCH = (slice(17, 20), slice(5, 8), slice(15, 18))   # a punched Bragg peak
TOUCH = (slice(20, 22), slice(5, 7), slice(15, 17))   # dead voxels touching that hole
BEAM = (slice(C - 1, C + 2),) * 3                     # the direct beam's shadow
OPEN = (slice(None), slice(None), slice(22, None))    # past the coverage


def _volume(under: float, dtype: type = np.float64) -> tuple[HKLVolume, np.ndarray]:
    """Noisy smooth data with every kind of masked region, and *under* stored in
    all of them; with the punch's record."""
    rng = np.random.default_rng(4)
    i, j, k = np.meshgrid(*(np.arange(N),) * 3, indexing="ij")
    data = 1.0 + 0.02 * i - 0.01 * j + 0.015 * k + rng.normal(0.0, 0.05, (N,) * 3)
    vol = HKLVolume.from_arrays(data.astype(dtype), (-2, 2), (-2, 2), (-2, 2),
                                sigma=np.full(data.shape, 0.05, dtype=dtype))
    for where in (DEAD, PUNCH, TOUCH, BEAM, OPEN):
        vol.mask[where] = False
        vol.data[where] = under
        vol.sigma[where] = under
    punched = np.zeros(vol.shape, dtype=bool)
    punched[PUNCH] = True
    return vol, punched


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("under", [np.nan, np.inf, -np.inf, 1e6])
@pytest.mark.parametrize("method", METHODS)
def test_the_fill_does_not_depend_on_what_the_mask_covers(method, under, dtype):
    for record, beam, unmeasured in itertools.product(
            (True, False), (True, False), ("enclosed", "all")):
        zeros, punched = _volume(0.0, dtype)
        other, _ = _volume(under, dtype)
        kw = dict(method=method, direct_beam_fill=beam, unmeasured=unmeasured,
                  punched=punched if record else None)
        want, got = backfill_bragg(zeros, **kw), backfill_bragg(other, **kw)

        case = f"record={record} beam={beam} unmeasured={unmeasured}"
        assert np.isfinite(got.data[got.mask]).all(), case
        assert np.isfinite(got.sigma[got.mask]).all(), case
        np.testing.assert_array_equal(got.mask, want.mask, err_msg=case)
        np.testing.assert_array_equal(got.data[got.mask], want.data[want.mask], err_msg=case)
        np.testing.assert_array_equal(got.sigma[got.mask], want.sigma[want.mask], err_msg=case)
        # the enclosed pockets are filled, the open region is not
        for where in (DEAD, PUNCH, TOUCH, BEAM):
            assert got.mask[where].all(), case
        assert got.mask[OPEN].all() == (unmeasured == "all"), case


def _dense_laplace(data: np.ndarray, unknown: np.ndarray) -> np.ndarray:
    """The discrete Laplace equation on *unknown*, by a dense solve: every
    unknown voxel is the mean of its six neighbours."""
    at = [tuple(int(x) for x in v) for v in np.argwhere(unknown)]
    row = {v: n for n, v in enumerate(at)}
    a, b = np.zeros((len(at), len(at))), np.zeros(len(at))
    for v, n in row.items():
        a[n, n] = 6.0
        for axis, step in itertools.product(range(3), (-1, 1)):
            w = tuple(x + step * (d == axis) for d, x in enumerate(v))
            if w in row:
                a[n, row[w]] -= 1.0
            else:
                b[n] += data[w]
    out = data.copy()
    out[unknown] = np.linalg.solve(a, b)
    return out


@pytest.mark.parametrize("gap", [0, 1])
def test_a_nan_pocket_gets_the_solution_of_the_laplace_equation(gap):
    truth = np.random.default_rng(7).normal(1.0, 0.3, (11, 11, 11))
    pocket = np.zeros(truth.shape, dtype=bool)
    pocket[4:7, 5:7, 4:6] = True
    pocket[7, 5, 4] = True
    vol = HKLVolume.from_arrays(truth.copy(), (1, 2), (1, 2), (1, 2))
    vol.mask[pocket] = False
    vol.data[pocket] = np.nan

    unknown = pocket.copy()
    if gap:                    # the band the fill replaces with the pocket
        for axis, step in itertools.product(range(3), (-1, 1)):
            unknown |= np.roll(pocket, step, axis=axis)
    want = _dense_laplace(truth, unknown)

    out = backfill_bragg(vol, method="laplace", laplace_gap=gap, direct_beam_fill=False)
    assert out.mask.all()
    np.testing.assert_allclose(out.data, want, rtol=0, atol=1e-6)
    np.testing.assert_array_equal(out.data[~unknown], truth[~unknown])


@pytest.mark.parametrize("method", ["laplace", "local"])
def test_a_dead_nan_pocket_beside_a_punch_record_gets_its_shells_median(method):
    vol, punched = _volume(np.nan)
    near = np.zeros(vol.shape, dtype=bool)     # two voxels out, corners too
    near[3:9, 14:20, 4:11] = True
    near[DEAD] = False
    want = np.median(vol.data[near])

    out = backfill_bragg(vol, method=method, punched=punched)
    np.testing.assert_array_equal(out.data[DEAD], want)


def _write(path, under: float, layout: str) -> None:
    vol, _ = _volume(under)
    i, j, k = np.meshgrid(*(np.arange(N),) * 3, indexing="ij")
    node = ((i - C) % 6 == 0) & ((j - C) % 6 == 0) & ((k - C) % 6 == 0)
    vol.data[node & vol.mask] += 50.0          # Bragg peaks at the integers
    vol.ub_matrix = np.eye(3) * 2 * np.pi / 5.0
    if layout == "mdhisto":
        nebula3d.save(vol, path)
        return
    with h5py.File(path, "w") as f:
        g = f.create_group("entry")
        for name in ("data", "sigma", "mask", "h_axis", "k_axis", "l_axis", "ub_matrix"):
            g[name] = getattr(vol, name)


@pytest.mark.parametrize("layout", ["mdhisto", "legacy"])
def test_a_run_gives_the_same_numbers_with_nan_or_zero_under_the_mask(tmp_path, layout):
    paths = {}
    for name, under in (("zero", 0.0), ("nan", np.nan)):
        (tmp_path / name).mkdir()
        raw = tmp_path / name / "made_up.h5"
        _write(raw, under, layout)
        paths[name] = pipeline.run_pipeline(
            raw, pipeline.PipelineParams(rings_enabled=False, flatten_enabled=True),
            proc_dir=tmp_path / name / "processed")
    for stage in ("backfilled", "flattened"):
        want = nebula3d.load(getattr(paths["zero"], stage))
        got = nebula3d.load(getattr(paths["nan"], stage))
        assert np.isfinite(got.data[got.mask]).all(), stage
        np.testing.assert_array_equal(got.mask, want.mask, err_msg=stage)
        np.testing.assert_array_equal(got.data[got.mask], want.data[want.mask], err_msg=stage)
    from nebula3d.io.delta_pdf_file import load_delta_pdf
    want_pdf = load_delta_pdf(paths["zero"].delta_pdf).data
    got_pdf = load_delta_pdf(paths["nan"].delta_pdf).data
    assert np.isfinite(got_pdf).all() and np.ptp(got_pdf) > 0
    np.testing.assert_array_equal(got_pdf, want_pdf)
    checks = [json.loads(paths[n].pdf_check_json.read_text()) for n in ("zero", "nan")]
    numbers = [{k: v for k, v in c.items() if isinstance(v, (int, float))} for c in checks]
    assert numbers[0] and numbers[0] == numbers[1]
