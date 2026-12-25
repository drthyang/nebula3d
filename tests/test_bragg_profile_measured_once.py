# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The Bragg profile record measures each peak's core once.

``pipeline.bragg_profile_from_records`` took a peak's measured widths from
``BraggRemover.measure_peak_sigmas`` and, in the spherical frame, its measured
covariance from ``measure_peak_covariance``: the same core measured twice
(``_measure_core``). It now measures the covariance once and takes the widths
from it by ``bragg.axis_sigmas``, which is what ``measure_peak_sigmas`` returns.
Held here: one measurement per peak and unchanged measured HKL widths in both
frames. Spherical Q widths and resolution flags remain bit for bit what the
two calls gave. Reciprocal Q extents have separate hand-calculated tests in
``test_reciprocal_frame_widths.py``. The volumes are the synthetic demo and
the synthetic dev case with a turned UB.

The record now measures every peak's core at once
(``BraggRemover.measure_peak_covariances``, ``analysis.bragg_batch``), each
once, with ``measure_peak_covariance``'s bits (``tests/test_punch_batched.py``).
The spy below counts the node-at-a-time measurement, so it runs with the
record measuring one peak at a time, as it did; the last test holds the record
made at once to the same rows.
"""

from __future__ import annotations

import json
import struct
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis import bragg, bragg_batch
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.footprint import grid_steps, spherical_frame
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams, bragg_remover
from nebula3d.validation import build, case_named

_VOLUMES: dict[str, HKLVolume] = {}


def _volume(name: str) -> HKLVolume:
    if name not in _VOLUMES:
        _VOLUMES[name] = demo_volume(61) if name == "demo" else build(case_named("dev-ub"), 81).raw
    return _VOLUMES[name]


def _bits(x: Any) -> Any:
    """Floats by their bit patterns (so -0.0 and NaN payloads count), recursively."""
    if isinstance(x, float):
        return struct.pack("<d", x)
    if isinstance(x, (list, tuple)):
        return [_bits(v) for v in x]
    return x


def _old_sigmas(remover: BraggRemover, vol: HKLVolume,
                center: tuple[float, float, float]) -> tuple[float, float, float] | None:
    """``measure_peak_sigmas`` as main wrote it before this change (its body, verbatim)."""
    cov = remover.measure_peak_covariance(vol, center)
    if cov is None:
        return None
    return (float(np.sqrt(max(cov[0, 0], 0.0))),
            float(np.sqrt(max(cov[1, 1], 0.0))),
            float(np.sqrt(max(cov[2, 2], 0.0))))


def _as_it_was(vol: HKLVolume, remover: BraggRemover, center: tuple[float, float, float],
               frame: Any) -> dict[str, Any]:
    """A row's measured fields from the two calls the record made before."""
    ub = vol.ub_matrix
    n_sigma = max(float(remover.integer_fit_radius_n_sigma), 0.0)
    steps = tuple(abs(s) for s in grid_steps(vol))
    pad_hkl = tuple(0.5 * s for s in steps)
    voxel_q = [ub[:, j] * steps[j] for j in range(3)]
    sigmas = _old_sigmas(remover, vol, center)
    out: dict[str, Any] = {"measured_width_hkl": None, "measured_width_q": None,
                           "resolution_limited": None}
    if sigmas is not None:
        mw = [n_sigma * s for s in sigmas]
        radii = (max(mw[0], 1e-9), max(mw[1], 1e-9), max(mw[2], 1e-9))
        _, mq = pipeline._axis_widths_from_shape(vol, pipeline._shape_from_radii(radii))
        out = {"measured_width_hkl": mw, "measured_width_q": mq,
               "resolution_limited": [bool(m < p) for m, p in zip(mw, pad_hkl)]}
    if frame is not None:
        dirs = list(frame)
        cov = remover.measure_peak_covariance(vol, center)
        if cov is not None:
            mq = [n_sigma * w for w in pipeline._widths_along_dirs(ub @ cov @ ub.T, dirs)]
            pad_q = [0.5 * float(np.sqrt(sum((u @ vq) ** 2 for vq in voxel_q))) for u in dirs]
            out["measured_width_q"] = mq
            out["resolution_limited"] = [bool(m < p) for m, p in zip(mq, pad_q)]
        else:
            out["measured_width_q"] = None
            out["resolution_limited"] = None
    return out


@pytest.mark.parametrize("case", ["demo", "dev-ub"])
@pytest.mark.parametrize("frame", ["spherical", "q"])
def test_each_peak_is_measured_once_and_the_record_is_the_two_calls(
        case: str, frame: str, monkeypatch: pytest.MonkeyPatch) -> None:
    vol = _volume(case)
    params = PunchParams(punch_frame=frame,
                         **({"punch_q_radius": 0.1} if frame == "q" else {}))
    remover = bragg_remover(params)
    found = remover.detect(vol)
    peaks = found.peaks
    assert len(peaks) > 10
    measured: list[tuple[float, float, float]] = []
    real = BraggRemover._measure_core

    def spy(self: BraggRemover, v: HKLVolume, center: tuple[float, float, float],
            *more: Any) -> Any:
        measured.append(tuple(center))
        return real(self, v, center, *more)

    monkeypatch.setattr(BraggRemover, "_measure_core", spy)
    # one peak at a time, as the record measured before bragg_batch
    monkeypatch.setattr(bragg_batch, "covers_records", lambda v: False)
    record = pipeline.bragg_profile_from_records(vol, remover, peaks, found.footprint)
    assert measured == [tuple(p.center_hkl) for p in peaks]   # once a peak, in order
    monkeypatch.setattr(BraggRemover, "_measure_core", real)

    spherical = frame == "spherical"
    some_measured = 0
    for peak, row in zip(peaks, record["peaks"], strict=True):
        center = tuple(peak.center_hkl)
        want = _as_it_was(vol, remover, center,
                          spherical_frame(vol.ub_matrix, center) if spherical else None)
        for name, value in want.items():
            if not spherical and name != "measured_width_hkl":
                continue  # Q extents and flags have independent hand-calculated tests.
            assert _bits(row[name]) == _bits(value), (center, name)
        some_measured += row["measured_width_hkl"] is not None
    assert some_measured > 10


def test_axis_sigmas_are_mains_measure_peak_sigmas() -> None:
    vol = _volume("demo")
    remover = bragg_remover(PunchParams())
    peaks = remover.detect(vol).peaks
    for peak in peaks[:40]:
        c = tuple(peak.center_hkl)
        old = _bits(_old_sigmas(remover, vol, c))
        assert _bits(bragg.axis_sigmas(remover.measure_peak_covariance(vol, c))) == old
        assert _bits(remover.measure_peak_sigmas(vol, c)) == old
    assert bragg.axis_sigmas(None) is None
    # as measure_peak_sigmas always did: max(-0.0, 0.0) is -0.0, and √-0.0 is -0.0
    neg = np.diag([-0.0, -1e-30, 4.0])
    assert _bits(bragg.axis_sigmas(neg)) == _bits((-0.0, 0.0, 2.0))


@pytest.mark.parametrize("case", ["demo", "dev-ub"])
@pytest.mark.parametrize("frame", ["spherical", "q"])
def test_the_record_measures_every_peak_once_at_once_with_the_same_rows(
        case: str, frame: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The record as it is made now: every peak's centre handed to the
    measurement once, in the peaks' order, and the record the one made a
    peak at a time, row for row and bit for bit."""
    vol = _volume(case)
    params = PunchParams(punch_frame=frame,
                         **({"punch_q_radius": 0.1} if frame == "q" else {}))
    remover = bragg_remover(params)
    found = remover.detect(vol)
    asked: list[list[tuple[float, ...]]] = []
    real = bragg_batch.peak_covariances

    def spy(rem: BraggRemover, v: HKLVolume, centres: Any, fp: Any) -> Any:
        asked.append([tuple(c) for c in centres])
        return real(rem, v, centres, fp)

    monkeypatch.setattr(bragg_batch, "peak_covariances", spy)
    got = pipeline.bragg_profile_from_records(vol, remover, found.peaks, found.footprint)
    assert asked == [[tuple(p.center_hkl) for p in found.peaks]]
    monkeypatch.setattr(bragg_batch, "covers_records", lambda v: False)
    want = pipeline.bragg_profile_from_records(vol, remover, found.peaks, found.footprint)
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
    assert [_bits(r[k]) for r in got["peaks"] for k in sorted(r)] == [
        _bits(r[k]) for r in want["peaks"] for k in sorted(r)]
