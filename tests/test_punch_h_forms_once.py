# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The integer-H guard's forms made once per punch, not once per peak.

``BraggRemover._punch_centers`` punches every peak with ``_punch_one``, whose
H guard holds along each image of H under the symmetry (``_h_forms``: the
group's ``h_forms``, one matrix inverse per operation).  The forms depend on
the group alone, so ``_punch_centers`` makes them once and hands them to every
``_punch_one``.  Held here: ``_punch_one`` makes none of them in the punch,
and the punch's output (masks and profile record) is the same as with the
forms made again for every peak, with the mmm and m-3m groups on the demo and
without a symmetry on the dev case with a turned UB.
"""

from __future__ import annotations

import json
import traceback
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.validation import build, case_named

_VOLUMES: dict[str, HKLVolume] = {}


def _case(name: str) -> tuple[HKLVolume, GridSymmetry | None]:
    key = "dev-ub" if name == "dev-ub" else "demo"
    if key not in _VOLUMES:
        _VOLUMES[key] = demo_volume(61) if key == "demo" else build(case_named("dev-ub"), 81).raw
    vol = _VOLUMES[key]
    return vol, (None if name == "dev-ub" else GridSymmetry.for_volume(vol, laue_group(name).ops))


def _punch(name: str) -> tuple[bytes, str]:
    vol, symmetry = _case(name)
    out = pipeline.punch_bragg_output(vol, PunchParams(), symmetry=symmetry)
    masks = b"".join(np.ascontiguousarray(a).tobytes() for a in (out.volume.mask, out.punched)
                     if a is not None)
    return masks, json.dumps(out.profile, sort_keys=True)


@pytest.mark.parametrize("name", ["mmm", "m-3m", "dev-ub"])
def test_the_forms_are_made_once_a_punch_and_punch_the_same(
        name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    makers: list[str] = []
    guarded: list[int] = []
    real_forms, real_one = BraggRemover._h_forms, BraggRemover._punch_one

    def forms(self: BraggRemover, vol: HKLVolume) -> Any:
        makers.append(traceback.extract_stack(limit=2)[0].name)
        return real_forms(self, vol)

    def one(self: BraggRemover, *args: Any, **kwargs: Any) -> Any:
        guarded.append(kwargs.get("h_guard") is not None)
        return real_one(self, *args, **kwargs)

    monkeypatch.setattr(BraggRemover, "_h_forms", forms)
    monkeypatch.setattr(BraggRemover, "_punch_one", one)
    got = _punch(name)
    assert sum(guarded) > 20                      # peaks punched under the H guard
    assert "_punch_one" not in makers             # none made per peak
    assert makers.count("_punch_centers") >= 1
    if name == "m-3m":
        vol, symmetry = _case(name)
        assert symmetry is not None and len(symmetry.h_forms()) > 2

    def one_making_its_own(self: BraggRemover, *args: Any, **kwargs: Any) -> Any:
        kwargs.pop("h_forms", None)
        return real_one(self, *args, **kwargs)

    monkeypatch.setattr(BraggRemover, "_punch_one", one_making_its_own)
    makers.clear()
    want = _punch(name)
    assert makers.count("_punch_one") > 20        # the forms made at every guarded peak
    assert got[0] == want[0]
    assert got[1] == want[1]
