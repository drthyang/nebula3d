# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The Tail-following punch footprint (``punch_footprint="tail"``).

It is the profile-matched hole with the integer-H guard off, unless the
sample declares a modulation: then the guard holds as it is set.  Nothing
else differs from ``"profile"``.

The lattice is test_bragg_profile_punch's: every peak has a Gaussian core and
an exponential tail along its polar axis θ̂ only (2 % of the peak, decay
length 0.08 Å⁻¹).  At the node (1, 0, 2) θ̂ = (−2, 0, 1)/√5, so that peak's
tail runs mostly along H: by hand it stays above the noise out to
0.08·ln(0.02·192/0.01) = 0.476 Å⁻¹, and 0.6 of that along θ̂ is 0.33 r.l.u.
from the node's H plane, far outside a guard of ±0.12 r.l.u.  Synthetic data
only; the modulation is a generic example, never a material's.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.footprint import spherical_frame
from nebula3d.core import HKLVolume
from nebula3d.modulation import Modulation
from nebula3d.pipeline import PunchParams, bragg_remover, punch_bragg
from tests.test_bragg_profile_punch import (
    DECAY,
    NOISE,
    RS,
    TAIL,
    _amp,
    _axis,
    _index,
    _lattice,
    _nodes,
)

GUARD = 0.12
NODE = (1, 0, 2)
#: A declared modulation: a generic k, as planes.
THIRDS = Modulation.parse({"k": "1/3, 0, 0", "form": "planes"})


@pytest.fixture(scope="module")
def lattice() -> HKLVolume:
    return _lattice(_nodes(), _amp)


def _remover(footprint: str, **kw) -> BraggRemover:
    base = dict(mode="integer", min_intensity=0.25, min_prominence=0.05,
                min_significance=5.0, punch_footprint=footprint, profile_q_bins=1,
                profile_n_sigma=1.0, punch_incident_beam=False,
                integer_h_guard_hkl=GUARD)
    base.update(kw)
    return BraggRemover(**base)


def _tail_point(vol: HKLVolume) -> tuple[tuple[int, int, int], float]:
    """The voxel 0.6 of the hand-computed reach along the node's tail axis,
    and how far it is from the node's H plane (r.l.u.)."""
    reach = min(DECAY * np.log(TAIL * _amp(NODE) / NOISE), 0.5)
    theta = spherical_frame(vol.ub_matrix, tuple(float(v) for v in NODE))[1]
    hkl = np.asarray(NODE, float) + np.linalg.solve(vol.ub_matrix, 0.6 * reach * theta)
    return _index(hkl), abs(float(hkl[0]) - NODE[0])


def _h_off_node(keep: np.ndarray) -> float:
    """The furthest a punched voxel lies from its nearest integer-H plane (r.l.u.)."""
    h = _axis()[np.argwhere(~keep)[:, 0]]
    return float(np.max(np.abs(h - np.rint(h))))


def test_the_tail_axis_of_the_node_runs_along_h(lattice):
    """The known answer the tests below rest on, worked out apart from the punch."""
    theta = spherical_frame(lattice.ub_matrix, (1.0, 0.0, 2.0))[1]
    assert np.abs(theta) == pytest.approx(np.array([2.0, 0.0, 1.0]) / np.sqrt(5.0))
    assert _amp(NODE) == pytest.approx(192.0)
    idx, off = _tail_point(lattice)
    assert off == pytest.approx(0.6 * DECAY * np.log(384.0) * (2 / np.sqrt(5.0)) / RS)
    assert off > 2 * GUARD
    assert abs(_axis()[idx[0]] - NODE[0]) > 2 * GUARD


def test_tail_is_a_footprint_and_an_unknown_one_names_it():
    assert BraggRemover(punch_footprint="tail").punch_footprint == "tail"
    with pytest.raises(ValueError, match="choose 'ellipsoid', 'profile', 'tail' or 'own'"):
        BraggRemover(punch_footprint="blob")


def test_the_tail_hole_reaches_past_the_guard_and_the_profile_hole_does_not(lattice):
    idx, _ = _tail_point(lattice)
    profile = _remover("profile").build_mask(lattice)
    tail = _remover("tail").build_mask(lattice)
    # "profile" keeps the guard: no hole leaves its node's H plane by more.
    assert profile[idx]
    assert _h_off_node(profile) <= GUARD + 1e-9
    # "tail" cuts the same hole without it: the tail is followed along H.
    assert not tail[idx]
    assert _h_off_node(tail) > 2 * GUARD
    # Nothing "profile" punched is kept: the guard only ever trims.
    assert not np.any(tail & ~profile)


def test_tail_is_profile_with_the_guard_off_voxel_for_voxel(lattice):
    """Equal by definition: the same hole, the guard the only difference."""
    tail = _remover("tail")
    unguarded = _remover("profile", integer_h_guard_hkl=None)
    assert np.array_equal(tail.build_mask(lattice), unguarded.build_mask(lattice))
    a, b = tail.detect(lattice), unguarded.detect(lattice)
    assert [p.center_hkl for p in a.peaks] == [p.center_hkl for p in b.peaks]
    assert all(p.footprint.kind == "profile" for p in a.peaks)
    assert all(np.array_equal(p.footprint.shape, q.footprint.shape)
               for p, q in zip(a.peaks, b.peaks))


def test_with_a_declared_modulation_the_tail_hole_stops_at_the_guard(lattice):
    idx, _ = _tail_point(lattice)
    declared = _remover("tail", search_protect=THIRDS).build_mask(lattice)
    assert declared[idx]
    assert _h_off_node(declared) <= GUARD + 1e-9
    assert np.array_equal(
        declared, _remover("profile", search_protect=THIRDS).build_mask(lattice))


def test_with_a_declared_modulation_the_guard_is_as_set(lattice):
    """As set: another width holds, and a guard set off stays off."""
    wide = _remover("tail", search_protect=THIRDS, integer_h_guard_hkl=0.2).build_mask(lattice)
    assert GUARD < _h_off_node(wide) <= 0.2 + 1e-9
    off = _remover("tail", search_protect=THIRDS, integer_h_guard_hkl=None)
    assert np.array_equal(off.build_mask(lattice), _remover("tail").build_mask(lattice))


def test_too_few_peaks_fall_back_to_the_ellipsoid_as_under_profile():
    """With too few bright peaks no profile is learned: every peak keeps the
    ellipsoid, as under "profile", and the guard is off all the same.  A
    margin of 0.1 Å⁻¹ makes these ellipsoid holes reach past the guard, so
    whether it is on shows in the holes."""
    few = [(1, 0, 0), (0, 2, 0), (2, 1, 1), (0, 1, 2), (1, 1, 0)]
    vol = _lattice(few, lambda n: 200.0)
    wide = {"margin": 0.1}
    tail = _remover("tail", **wide)
    found = tail.detect(vol)
    assert found.footprint is None
    assert found.peaks and all(p.footprint is None for p in found.peaks)
    guarded = _remover("ellipsoid", **wide).build_mask(vol)
    unguarded = _remover("ellipsoid", integer_h_guard_hkl=None, **wide).build_mask(vol)
    assert not np.array_equal(guarded, unguarded)  # the guard trims these holes
    assert np.array_equal(tail.build_mask(vol), unguarded)
    declared = _remover("tail", search_protect=THIRDS, **wide).build_mask(vol)
    assert np.array_equal(
        declared, _remover("ellipsoid", search_protect=THIRDS, **wide).build_mask(vol))
    assert not np.array_equal(declared, unguarded)


def test_the_settings_are_not_changed_by_the_choice():
    """The guard is resolved where the holes are cut: the remover and the
    stage's parameters keep the guard as set, so a record of them reads the
    same whatever the footprint."""
    r = _remover("tail")
    assert r.integer_h_guard_hkl == GUARD
    p = PunchParams(punch_footprint="tail")
    assert p.integer_h_guard_hkl == PunchParams().integer_h_guard_hkl == GUARD
    assert bragg_remover(p).integer_h_guard_hkl == GUARD
    assert dataclasses.asdict(p) == {**dataclasses.asdict(PunchParams()),
                                     "punch_footprint": "tail"}


# -- the pipeline's punch stage ----------------------------------------------


def _stage(vol: HKLVolume, footprint: str, *, modulation=None, **kw) -> HKLVolume:
    return punch_bragg(vol, PunchParams(mode="integer", punch_footprint=footprint,
                                        profile_n_sigma=1.0, **kw), modulation=modulation)


def test_the_punch_stage_cuts_the_tail_hole(lattice):
    """The stage's default guard is 0.12 r.l.u.: under "tail" with nothing
    declared it is off, and the record names the footprint."""
    idx, _ = _tail_point(lattice)
    assert PunchParams().integer_h_guard_hkl == GUARD
    tail, profile = _stage(lattice, "tail"), _stage(lattice, "profile")
    assert not tail.mask[idx] and tail._punched[idx]  # type: ignore[attr-defined]
    assert profile.mask[idx]
    record = tail._bragg_profile  # type: ignore[attr-defined]
    assert record["punch_footprint"] == "tail"
    assert record["footprint_profile"] is not None
    assert {r["fit_kind"] for r in record["peaks"]} == {"profile"}
    # No key the "profile" run's record does not hold.
    assert set(record) == set(profile._bragg_profile)  # type: ignore[attr-defined]
    unguarded = _stage(lattice, "profile", integer_h_guard_hkl=None)
    assert np.array_equal(tail.mask, unguarded.mask)


def test_the_punch_stage_keeps_the_guard_with_a_declared_modulation(lattice):
    idx, _ = _tail_point(lattice)
    tail = _stage(lattice, "tail", modulation=THIRDS)
    assert tail.mask[idx]
    assert tail._bragg_profile["modulation"]["declared"] is not None  # type: ignore[attr-defined]
    assert np.array_equal(tail.mask, _stage(lattice, "profile", modulation=THIRDS).mask)
    assert not np.array_equal(tail.mask, _stage(lattice, "tail").mask)


def test_the_default_run_is_not_the_tail_hole(lattice):
    """Nothing switches by itself: the default footprint stays the own width."""
    assert PunchParams().punch_footprint == "own"
    out = punch_bragg(lattice, PunchParams(mode="integer"))
    assert out._bragg_profile["punch_footprint"] == "own"  # type: ignore[attr-defined]


# -- a request, as the console sends it ---------------------------------------


def _requested(vol: HKLVolume, **request) -> HKLVolume:
    """The punch of a run the console asks for with *request*'s stage
    parameters, read as the browser build reads them (the native server reads
    the same fields: tests/test_server.py)."""
    import json

    from nebula3d import webbridge
    from nebula3d.server.params import build_params

    request = {"punch_mode": "integer", "punch_profile_n_sigma": 1.0, **request}
    params = build_params(webbridge._make_request(json.dumps(request), True))
    return punch_bragg(vol, params.punch, modulation=params.modulation)


def test_a_request_for_the_tail_footprint_cuts_the_tail_hole(lattice):
    """As the Configure page sends it: the footprint alone, the H guard field
    blank (the stage's 0.12)."""
    idx, _ = _tail_point(lattice)
    tail = _requested(lattice, punch_footprint="tail")
    assert tail._bragg_profile["punch_footprint"] == "tail"  # type: ignore[attr-defined]
    assert not tail.mask[idx]
    assert np.array_equal(tail.mask, _stage(lattice, "tail").mask)
    # The same hole as Profile-matched with the H guard set to 0 (off).
    assert np.array_equal(
        tail.mask, _requested(lattice, punch_footprint="profile", punch_h_guard=0).mask)
    assert _requested(lattice, punch_footprint="profile").mask[idx]


def test_a_request_with_a_declared_modulation_keeps_the_guard(lattice):
    idx, _ = _tail_point(lattice)
    k = {"k": "1/3, 0, 0", "form": "planes"}
    declared = _requested(lattice, punch_footprint="tail", modulation=k)
    assert declared.mask[idx]
    assert np.array_equal(
        declared.mask, _requested(lattice, punch_footprint="profile", modulation=k).mask)
    # The guard as set: a typed width holds.
    wide = _requested(lattice, punch_footprint="tail", modulation=k, punch_h_guard=0.2)
    assert GUARD < _h_off_node(wide.mask) <= 0.2 + 1e-9
    # "none" declares none: the guard is off.
    none = _requested(lattice, punch_footprint="tail", modulation="none")
    assert np.array_equal(none.mask, _requested(lattice, punch_footprint="tail").mask)
