# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The integer-H guard's forms: made once per punch, and not at all to measure.

The guard holds along each image of H under the symmetry
(``BraggRemover._h_forms``: the group's ``h_forms``, one matrix inverse per
operation).  A punch binds its footprints once (``BraggRemover._bind``), and
the binding makes the forms when it first cuts a guarded hole, then keeps
them (``Footprints._forms``).  Held here: one construction per punch however
many peaks are cut under the guard, with the mmm and m-3m groups on the demo
and without a symmetry on the dev case with a turned UB; the punch's output
(masks and profile record) the same as with the forms made again at every
guarded cut; and none made, with one binding for all the centres, by a caller
that only measures (``bragg_qa.detection_significance``).
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.bragg_qa import detection_significance
from nebula3d.analysis.footprint import Footprints
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams, bragg_remover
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


def _count_forms(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Every construction of the forms by a remover, as it happens."""
    made: list[int] = []
    real = BraggRemover._h_forms

    def forms(self: BraggRemover, vol: HKLVolume) -> Any:
        made.append(1)
        return real(self, vol)

    monkeypatch.setattr(BraggRemover, "_h_forms", forms)
    return made


@pytest.mark.parametrize("name", ["mmm", "m-3m", "dev-ub"])
def test_the_forms_are_made_once_a_punch_and_punch_the_same(
        name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    made = _count_forms(monkeypatch)
    guarded: list[int] = []
    real_guard = Footprints._guard

    def guard(self: Footprints, *args: Any) -> Any:
        out = real_guard(self, *args)
        guarded.append(out is not None)
        return out

    monkeypatch.setattr(Footprints, "_guard", guard)
    got = _punch(name)
    assert sum(guarded) > 20                      # peaks cut under the H guard
    assert len(made) == 1                         # and the forms made once for all of them
    if name == "m-3m":
        vol, symmetry = _case(name)
        assert symmetry is not None and len(symmetry.h_forms()) > 2

    def forms_made_again(self: Footprints) -> Any:
        given = self._h_forms_given
        return tuple(given() if callable(given) else given)

    monkeypatch.setattr(Footprints, "_forms", forms_made_again)
    made.clear()
    want = _punch(name)
    assert len(made) > 20                         # the forms made at every guarded cut
    assert got[0] == want[0]
    assert got[1] == want[1]


@pytest.mark.parametrize("name", ["m-3m", "dev-ub"])
def test_measuring_makes_no_forms_and_binds_once(
        name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    vol, symmetry = _case(name)
    remover = bragg_remover(PunchParams())
    if symmetry is not None:
        remover.symmetry_ops = symmetry.ops
    centres = [p.center_hkl for p in remover.detect(vol).peaks][:60]
    assert len(centres) > 20
    made = _count_forms(monkeypatch)
    bound: list[int] = []
    real_bind = BraggRemover._bind

    def bind(self: BraggRemover, v: HKLVolume) -> Footprints:
        bound.append(1)
        return real_bind(self, v)

    monkeypatch.setattr(BraggRemover, "_bind", bind)
    z = detection_significance(vol, centres, remover)
    assert np.isfinite(z).sum() > 20
    assert made == []            # no guard is cut: no forms
    assert len(bound) == 1       # one binding for every centre
