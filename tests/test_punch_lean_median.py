# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The punch's medians on small windows through ``utils.lean.median_1d``.

The node test, the search's prominence test, the width test, the profile
learning, the window statistics and the record take the median of a window's
values hundreds of thousands of times on a measured volume; they call
``median_1d`` (``np.median`` without its wrappers, held to it bit for bit in
``tests/test_lean.py``).  Held here: the punch's whole output (keep-mask,
punch record, profile record) is the same with ``np.median`` patched back in,
on the demo with its mmm symmetry in float64 and float32 storage and on the
dev case with a turned UB; and float32 windows reach ``median_1d`` as float32,
as they reached ``np.median``.

The node test and the record now take most of their medians for many windows
at once (``analysis.bragg_batch.group_medians``, held to ``np.median`` in
``tests/test_punch_batched.py``); this test holds the punch as it runs one
node and one peak at a time, the functions those are held to and fall back on.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis import bragg, bragg_batch
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.validation import build, case_named

_VOLUMES: dict[str, HKLVolume] = {}


def _volume(name: str) -> HKLVolume:
    if name not in _VOLUMES:
        if name == "demo":
            _VOLUMES[name] = demo_volume(61)
        elif name == "demo-float32":
            _VOLUMES[name] = demo_volume(61, dtype=np.float32)
        else:
            _VOLUMES[name] = build(case_named("dev-ub"), 81).raw
    return _VOLUMES[name]


def _punch(name: str) -> tuple[bytes, str]:
    vol = _volume(name)
    symmetry = (GridSymmetry.for_volume(vol, laue_group("mmm").ops)
                if name.startswith("demo") else None)
    out = pipeline.punch_bragg_output(vol, PunchParams(), symmetry=symmetry)
    masks = b"".join(np.ascontiguousarray(a).tobytes() for a in (out.volume.mask, out.punched)
                     if a is not None)
    return masks, json.dumps(out.profile, sort_keys=True)


@pytest.mark.parametrize("case", ["demo", "demo-float32", "dev-ub"])
def test_the_punch_is_the_same_with_np_median(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    dtypes: list[np.dtype[Any]] = []
    real = bragg.median_1d

    def spy(values: Any) -> Any:
        dtypes.append(np.asarray(values).dtype)
        return real(values)

    # one node and one peak at a time, as the punch ran before bragg_batch
    monkeypatch.setattr(bragg_batch, "covers", lambda remover, v: False)
    monkeypatch.setattr(bragg_batch, "covers_records", lambda v: False)
    monkeypatch.setattr(bragg, "median_1d", spy)
    got = _punch(case)
    assert len(dtypes) > 1000
    if case == "demo-float32":
        assert np.dtype(np.float32) in dtypes   # the record's windows, in storage precision
    monkeypatch.setattr(bragg, "median_1d", np.median)
    want = _punch(case)
    assert got[0] == want[0]
    assert got[1] == want[1]
