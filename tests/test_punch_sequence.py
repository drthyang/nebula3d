"""The Bragg punch's sequence, pinned through both of its entry points (THY-117).

The punch runs five steps: detect the peaks, punch their centres, punch the
direct beam, share every punch over the symmetry, sweep the tails a turned UB
leaves. The console's stage (:func:`nebula3d.pipeline.punch_bragg`) and the
remover's own entry (:meth:`BraggRemover.build_mask`, which the example
scripts and :func:`~nebula3d.analysis.bragg.bragg_mask` call) run them in that
order, each on the keep-mask of the one before, and find the same things: the
same peaks, the same keep-mask, the same reports (the node test, the search's
floors, the rotation, the tail sweep), and the console records what they found.

Pinned on the demo with its mmm symmetry (the sharing runs; no turn is read on
symmetrised data) and on the dev case with a turned UB, where the rotation is
fitted and the tail sweep runs, without and with the rotation-aware round 1.
The share step counts only where there is a symmetry: without one it changes
nothing, and the console's stage does not take it. Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover, PunchResult, bragg_mask
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PunchParams, _node_test_record, bragg_remover, punch_bragg
from nebula3d.symmetry import GridSymmetry, laue_group
from nebula3d.validation import build, case_named

STEPS = ("_detect", "_carve", "_punch_incident_beam", "_symmetric_keep",
         "_sweep_tails")


@dataclasses.dataclass
class _Call:
    name: str
    remover: BraggRemover
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    out: Any


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> list[_Call]:
    """The steps of the sequence as they run: each of :data:`STEPS` called at
    the top (not the punch :meth:`BraggRemover._detect` runs for its own
    residual), the share step only where there is a symmetry to share over."""
    calls: list[_Call] = []
    depth = [0]

    def spy(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def step(self: BraggRemover, *args: Any, **kwargs: Any) -> Any:
            depth[0] += 1
            try:
                out = real(self, *args, **kwargs)
            finally:
                depth[0] -= 1
            if depth[0] == 0 and (name != "_symmetric_keep" or self.symmetry_ops is not None):
                calls.append(_Call(name, self, args, kwargs, out))
            return out
        return step

    for name in STEPS:
        monkeypatch.setattr(BraggRemover, name, spy(name, getattr(BraggRemover, name)))
    return calls


@pytest.fixture
def punches(monkeypatch: pytest.MonkeyPatch) -> list[PunchResult]:
    """What each :meth:`BraggRemover.punch` returned, the console's and the
    remover's own alike."""
    results: list[PunchResult] = []
    real = BraggRemover.punch

    def punch(self: BraggRemover, *args: Any, **kwargs: Any) -> PunchResult:
        results.append(real(self, *args, **kwargs))
        return results[-1]

    monkeypatch.setattr(BraggRemover, "punch", punch)
    return results


@pytest.fixture
def profiles(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The console's record of the punched peaks
    (:func:`~nebula3d.pipeline.bragg_profile_from_records`), counted as each
    build starts: the slow step after the sweep, which is not one of the
    punch's own."""
    started: list[int] = []
    real = pipeline.bragg_profile_from_records

    def build(*args: Any, **kwargs: Any) -> dict[str, Any]:
        started.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(pipeline, "bragg_profile_from_records", build)
    return started


@dataclasses.dataclass(frozen=True)
class _Case:
    vol: HKLVolume
    params: PunchParams
    symmetry: GridSymmetry | None


_VOLUMES: dict[str, HKLVolume] = {}


def _case(name: str) -> _Case:
    if name == "demo-mmm":
        vol = _VOLUMES.setdefault("demo", demo_volume(81))
        return _Case(vol, PunchParams(), GridSymmetry.for_volume(vol, laue_group("mmm").ops))
    vol = _VOLUMES.setdefault("dev-ub", build(case_named("dev-ub"), 121).raw)
    return _Case(vol, PunchParams(rotation_aware=name == "dev-ub-rotation-aware"), None)


CASES = ("demo-mmm", "dev-ub", "dev-ub-rotation-aware")


def _check_sequence(calls: list[_Call], vol: HKLVolume, shared: bool) -> None:
    """The five steps (four without a symmetry) in order, each on the
    keep-mask the one before returned, on the detection's peaks."""
    names = [c.name for c in calls]
    assert names == [n for n in STEPS if shared or n != "_symmetric_keep"]
    detect, centres, *rest = calls
    assert all(c.remover is detect.remover for c in calls)
    assert all(c.args[0] is vol for c in (detect, *rest))
    peaks, reference, _ = detect.out
    # The centres: carved out of a keep-mask of all True (in place), at the
    # detection's peaks with its reference, by the footprints the detection used.
    keep, carved, footprints = centres.args
    assert carved is peaks and centres.kwargs["reference"] == reference
    assert footprints is detect.args[1]
    finals = centres.out
    assert len(finals) == len(peaks) and all(f.final for f in finals)
    previous = keep
    for step in rest:
        assert step.args[1] is previous
        previous = step.out[0] if step.name == "_sweep_tails" else step.out
    # The sweep: on the same peaks, with the footprints round 1 cut there.
    sweep = calls[-1]
    assert sweep.args[2] is peaks and sweep.args[3] is finals


def _reports(result: PunchResult, vol: HKLVolume) -> dict[str, Any]:
    """What the detection and the sweep reported, comparable as text."""
    found, sweep = result.found, result.sweep
    turn = found.turn
    return {
        "node": found.node_report,
        "search": found.search_report,
        "misorientation": None if turn is None else json.dumps(turn.to_json()),
        "stretched": found.stretched, "centred": found.centred,
        "sweep": json.dumps(sweep.to_json(vol)), "added": sweep.added.tolist(),
    }


def _heads(events: list[tuple[Any, ...]]) -> list[tuple[str, int, int]]:
    """The punch's log lines by their first words, each with the number of
    the sequence's steps that had ended when it was written and the number
    of profile builds that had started."""
    heads = ("Bragg punch", "integer nodes", "search floors", "own-width punch",
             "punch shared", "UB check", "UB turned", "rotation-aware round 1", "tail sweep",
             "detected")
    out = []
    for *ev, ended, built in events:
        found = [h for h in heads if str(ev[3]).startswith(h)]
        out.append((found[0] if found else str(ev[3]), ended, built))
    return out


@pytest.mark.parametrize("name", CASES)
def test_both_entry_points_run_the_five_steps_in_order_and_find_the_same(name, steps,
                                                                         punches, profiles):
    case = _case(name)
    vol, p, gs = case.vol, case.params, case.symmetry
    events: list[tuple[Any, ...]] = []
    facts: dict[str, Any] = {} if gs is None else {"symmetry": gs}
    out = punch_bragg(vol, p, progress=lambda *a: events.append((*a, len(steps), len(profiles))),
                      **facts)
    console = list(steps)
    steps.clear()
    remover = bragg_remover(p)
    if gs is not None:
        remover = dataclasses.replace(remover, symmetry_ops=gs.ops)
    keep = remover.build_mask(vol)
    own = list(steps)

    for calls in (console, own):
        _check_sequence(calls, vol, shared=gs is not None)
    # The same peaks, the same keep-mask, the same reports.
    assert ([repr(r) for r in console[0].out[0]] == [repr(r) for r in own[0].out[0]])
    assert console[0].out[1] == own[0].out[1]
    np.testing.assert_array_equal(out.mask, vol.mask & keep)
    punched = vol.mask & np.isfinite(vol.data) & ~keep
    np.testing.assert_array_equal(getattr(out, "_punched"), punched)
    console_result, own_result = punches
    reports = _reports(own_result, vol)
    assert _reports(console_result, vol) == reports
    # The sweep takes the turn the detection diagnosed.
    assert console[-1].args[4] is console_result.found.turn
    assert own[-1].args[4] is own_result.found.turn

    # The console records what was found.
    profile = getattr(out, "_bragg_profile")
    assert profile["n_peaks"] == len(own[0].out[0])
    assert profile.get("node_test") == _node_test_record(reports["node"])
    assert json.dumps(profile["tail_sweep"]) == reports["sweep"]
    turn = own_result.found.turn
    assert profile["misorientation"] == {
        **turn.to_json(), "round1": {"rotation_aware": p.rotation_aware,
                                     "stretched": reports["stretched"],
                                     "centred": reports["centred"]}}
    round2 = getattr(out, "_punched_round2")
    if reports["added"]:
        assert round2 is not None
        assert set(np.flatnonzero(round2).tolist()) <= set(reports["added"])
    else:
        assert round2 is None

    # What each case finds, and the log in the steps' order, each line
    # written as the step it tells of ends: the detection's before any punch,
    # round 1's (the sharing, the turn) before the sweep, the sweep's after it
    # and before the record of the peaks is built, the last after that.
    assert reports["node"]["examined"] == 728 and reports["node"]["left_to_search"] is True
    assert {"diffuse_scatter", "min_intensity", "min_prominence"} <= set(reports["search"])
    round1 = len(console) - 1
    shared = ["punch shared", "UB check"] if gs is not None else ["UB turned"]
    aware = ["rotation-aware round 1"] if p.rotation_aware else []
    swept = ["tail sweep"] if json.loads(reports["sweep"])["ran"] else []
    assert _heads(events) == [
        ("Bragg punch", 0, 0),
        *[(h, 1, 0) for h in ("integer nodes", "search floors", "own-width punch")],
        ("skirt reading: not read (grid coarser than 0.1 Å⁻¹)", 1, 0),
        *[(h, round1, 0) for h in (*shared, *aware)],
        *[(h, len(console), 0) for h in swept],
        ("detected", len(console), 1)]
    if gs is not None:
        assert turn.status == "symmetrised" and not turn.fitted
        assert json.loads(reports["sweep"])["ran"] is False
    else:
        assert turn.active and json.loads(reports["sweep"])["ran"] is True
        assert (reports["stretched"] > 0) is p.rotation_aware


def test_the_convenience_wrapper_runs_the_same_steps(steps):
    """:func:`bragg_mask` (the example scripts' entry) is the remover's own
    sequence: the four steps of a punch with no symmetry, in order."""
    vol = _case("demo-mmm").vol
    keep = bragg_mask(vol)
    _check_sequence(steps, vol, shared=False)
    assert steps[-1].out[0] is keep or np.array_equal(steps[-1].out[0], keep)


def test_a_detection_reports_only_its_own_passes():
    """A remover whose mode is changed in place reports what its last
    detection did, nothing of the one before: no search floors without a
    search pass, no node test without an integer pass."""
    vol = _case("demo-mmm").vol
    remover = bragg_remover(PunchParams())
    found = remover.detect(vol)
    assert found.node_report and found.search_report
    remover.mode = "integer"
    found = remover.detect(vol)
    assert found.node_report and found.search_report == {}
    remover.mode = "search"
    found = remover.detect(vol)
    assert found.node_report == {} and found.search_report
