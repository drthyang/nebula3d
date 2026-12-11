# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The punch's spherical frame: ``np.cross`` written out and the frame kept.

``BraggRemover._spherical_frame`` takes its cross products from
``utils.lean.cross3`` (``np.cross`` without its wrapper, held to it bit for bit
in ``tests/test_lean.py``), and ``_spherical_frame_at`` keeps the last frame
computed: the node test asks for the frame at a node's voxel up to four times
in a row, the record twice at a peak.  Held here: the kept frame is the
computed one bit for bit; it is computed again for a centre of other bits
(−0.0 against 0.0), for a UB changed in place and for another UB array; its
arrays, shared by every caller, are read-only (also as the record's
``ProfileInputs`` hands them on); and the
punch's whole output (keep-mask, peaks, reports, the profile record) is the
same with both switched back to ``np.cross`` and a frame computed at every
call, on the demo with its mmm symmetry and on the dev case with a turned UB,
in the spherical frame and the Q frame.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis import bragg
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams, bragg_remover
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.validation import build, case_named

_VOLUMES: dict[str, HKLVolume] = {}


def _volume(name: str) -> HKLVolume:
    if name not in _VOLUMES:
        _VOLUMES[name] = demo_volume(61) if name == "demo" else build(case_named("dev-ub"), 81).raw
    return _VOLUMES[name]


def _same_frame(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    return all(x.dtype == y.dtype and x.tobytes() == y.tobytes() for x, y in zip(a, b, strict=True))


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[tuple[float, ...]]:
    computed: list[tuple[float, ...]] = []
    real = BraggRemover._spherical_frame

    def spy(vol: HKLVolume, center: Any) -> Any:
        computed.append(tuple(center))
        return real(vol, center)
    monkeypatch.setattr(BraggRemover, "_spherical_frame", staticmethod(spy))
    return computed


def _turned_ub(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    return 2 * np.pi * q @ np.diag([1 / 4.1, 1 / 5.3, 1 / 3.7])


def test_the_kept_frame_is_the_computed_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    vol = HKLVolume.from_arrays(np.zeros((5, 5, 5)), (-1, 1), (-1, 1), (-1, 1),
                                ub_matrix=_turned_ub(7))
    rem = bragg_remover(PunchParams())
    rng = np.random.default_rng(3)
    centres = [tuple(float(x) for x in rng.integers(-3, 4, 3) + rng.normal(0, 0.1, 3))
               for _ in range(60)]
    centres += [(0.0, 0.0, 1.0), (-0.0, 0.0, 1.0), (0.0, -0.0, -0.0), (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0), (1e-30, 0.0, 0.0), (0.0, 0.0, 2.0)]
    asked = [c for c in centres for _ in range(int(rng.integers(1, 4)))]   # runs of repeats
    computed = _counting(monkeypatch)
    for c in asked:
        got = rem._spherical_frame_at(vol, c)
        assert _same_frame(got, BraggRemover._spherical_frame(vol, c)), c
        computed.pop()   # the reference call just made
    runs = [c for i, c in enumerate(asked)
            if i == 0 or np.asarray(c).tobytes() != np.asarray(asked[i - 1]).tobytes()]
    assert computed == runs   # once per run of the same centre, again for −0.0 against 0.0


def test_the_kept_frame_follows_the_ub(monkeypatch: pytest.MonkeyPatch) -> None:
    vol = HKLVolume.from_arrays(np.zeros((5, 5, 5)), (-1, 1), (-1, 1), (-1, 1),
                                ub_matrix=_turned_ub(8))
    rem = bragg_remover(PunchParams())
    c = (1.0, 2.0, -1.0)
    first = rem._spherical_frame_at(vol, c)
    computed = _counting(monkeypatch)
    assert rem._spherical_frame_at(vol, c) is first and computed == []
    vol.ub_matrix[0, 1] += 0.25                       # changed in place
    got = rem._spherical_frame_at(vol, c)
    assert len(computed) == 1
    assert _same_frame(got, bragg.BraggRemover._spherical_frame(vol, c))
    vol.ub_matrix = vol.ub_matrix.copy()              # the same bytes, another array
    rem._spherical_frame_at(vol, c)
    assert len(computed) == 3                          # (and the reference call above)


def test_the_kept_frame_is_read_only() -> None:
    vol = HKLVolume.from_arrays(np.zeros((5, 5, 5)), (-1, 1), (-1, 1), (-1, 1),
                                ub_matrix=_turned_ub(9))
    rem = bragg_remover(PunchParams())
    c = (2.0, -1.0, 1.0)
    want = BraggRemover._spherical_frame(vol, c)
    for frame in (rem._spherical_frame_at(vol, c),
                  bragg.ProfileInputs.of(rem, vol).spherical_frame(c)):
        assert frame is not None
        for v in frame:
            assert not v.flags.writeable
            with pytest.raises(ValueError):
                v[0] = 1.0
            with pytest.raises(ValueError):
                v *= 2.0
    assert _same_frame(rem._spherical_frame_at(vol, c), want)   # unchanged
    assert all(v.flags.writeable for v in want)   # the computed frame itself is not frozen


def _punch(name: str, frame: str) -> tuple[bytes, str]:
    vol = _volume(name)
    symmetry = (GridSymmetry.for_volume(vol, laue_group("mmm").ops) if name == "demo" else None)
    params = PunchParams(punch_frame=frame, **({"punch_q_radius": 0.1} if frame == "q" else {}))
    out = pipeline.punch_bragg_output(vol, params, symmetry=symmetry)
    masks = b"".join(np.ascontiguousarray(a).tobytes() for a in (out.volume.mask, out.punched)
                     if a is not None)
    return masks, json.dumps(out.profile, sort_keys=True)


@pytest.mark.parametrize("case", ["demo", "dev-ub"])
@pytest.mark.parametrize("frame", ["spherical", "q"])
def test_the_punch_is_the_same_with_np_cross_and_every_frame_computed(
        case: str, frame: str, monkeypatch: pytest.MonkeyPatch) -> None:
    computed = _counting(monkeypatch)
    got = _punch(case, frame)
    kept = len(computed)
    monkeypatch.setattr(bragg, "cross3", np.cross)
    monkeypatch.setattr(BraggRemover, "_spherical_frame_at",
                        lambda self, vol, c: BraggRemover._spherical_frame(vol, c))
    computed.clear()
    want = _punch(case, frame)
    assert got[0] == want[0]
    assert got[1] == want[1]
    if frame == "spherical":
        assert 0 < kept < len(computed)   # the repeats are kept
