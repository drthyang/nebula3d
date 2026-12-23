# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""A warning when a grid's rounded symmetry maps are not a group (THY-132).

:meth:`~nebula3d.symmetry.GridSymmetry.for_volume` rounds each operation to
an index map on the grid, within a tolerance.  Where two axes an operation
mixes have steps a few hundredths of a per cent apart and an axis is a few
thousand voxels long, the rounded maps are accepted but do not compose: some
voxels are reached by two orbits, and some by none, which stay unaveraged
(2,365 on the issue's grid).  Pull request 233 runs such a grid's slabs in
turn; the owner's
decision of 2026-12-12 keeps accepting it ("warn and fall back"), and the
symmetry average now says so, once a run, naming the operations, in the log
and in its record.  No result changes.  Synthetic grids only.
"""

from __future__ import annotations

import numpy as np
import pytest

from nebula3d import pipeline, symmetry
from nebula3d.core import HKLVolume
from nebula3d.pipeline import PipelineParams, SymmetryAverageParams, run_pipeline, symmetrize
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.symmetry import (
    LAUE_PRESETS,
    GridSymmetry,
    close_group,
    parse_generators,
    symmetry_average,
)

#: The issue's grid: 2366 × 2369 × 1, K's step 0.042 % smaller than H's, under
#: generators of 4/m.  Accepted by for_volume; its maps are no group.
ISSUE = ((2366, 2369, 1), (-23.66, -23.66, 0.0), (0.02, 0.019991550485847064, 1.0),
         "k,-h,l; -h,-k,-l")


def _volume(shape, starts, steps, seed=7):
    rng = np.random.default_rng(seed)
    ax = [starts[a] + steps[a] * np.arange(shape[a]) for a in range(3)]
    return HKLVolume(data=rng.normal(0.0, 1.0, shape).astype(np.float32),
                     sigma=np.abs(rng.normal(1.0, 0.1, shape)).astype(np.float32),
                     mask=rng.random(shape) > 0.2,
                     h_axis=ax[0], k_axis=ax[1], l_axis=ax[2])


def _warnings(messages):
    return [m for _stage, _status, m in messages if m.startswith("⚠")]


def test_the_issues_grid_warns_once_naming_the_operations():
    shape, starts, steps, gens = ISSUE
    vol = _volume(shape, starts, steps)
    sym = GridSymmetry.for_volume(vol, close_group(parse_generators(gens)))
    assert symmetry.slab_planes(sym, 1 << 20) < shape[0] // 2  # several slabs
    messages = []
    symmetrize(vol, SymmetryAverageParams(laue=gens),
               progress=lambda stage, status, frac, msg: messages.append((stage, status, msg)))
    (warning,) = _warnings(messages)  # once for the run, not once a slab
    assert "4/m operations" in warning
    assert "k,-h,l after k,-h,l lands 1 voxel from where -h,-k,l does" in warning
    assert "H and K differ by 0.042 %" in warning
    assert "some left unaveraged" in warning
    assert ("re-bin the volume with equal steps along H and K and a voxel centred at Q = 0 "
            "on each of them") in warning
    record = vol._symmetry_average  # type: ignore[attr-defined]
    assert record["grid_warning"] == warning[2].upper() + warning[3:] + "."


def test_a_run_warns_once_and_records_it(tmp_path):
    """Through the pipeline (the grid of the threads' tests, 1004 × 1003): the
    log says it once, and the symmetrised output's record keeps it."""
    shape = (1004, 1003, 1)
    step_k = 0.02 * 1002 / 1001
    vol = _volume(shape, (-10.02, -10.02 - step_k, 0.0), (0.02, step_k, 1.0))
    raw = tmp_path / "raw" / "grid.nxs"
    raw.parent.mkdir()
    import nebula3d
    nebula3d.save(vol, raw, compression=None)
    p = PipelineParams(symmetry_average_enabled=True,
                       symmetry_average=SymmetryAverageParams(laue="k,-h,l"))
    messages = []
    paths = run_pipeline(raw, p, proc_dir=tmp_path / "p", stages=("symmetry_average",),
                         progress=lambda stage, status, frac, msg: messages.append(
                             (stage, status, msg)))
    (warning,) = _warnings(messages)
    assert "re-bin the volume" in warning
    record = pipeline.read_symmetry_average(paths.symmetrized)
    assert record is not None
    assert record["grid_warning"].startswith("The custom operations do not carry this grid")


@pytest.mark.parametrize("policy", [RunPolicy(threads=1), RunPolicy(threads=4),
                                    RunPolicy.browser()])
def test_every_policy_finds_it(policy):
    """Checked before the slabs on every policy: one thread too (the browser,
    lean memory), where pull request 233 had no need to check."""
    shape, starts, steps, gens = ISSUE
    vol = _volume((2366, 2369, 1), starts, steps)
    sym = GridSymmetry.for_volume(vol, close_group(parse_generators(gens)))
    with use_policy(policy):
        stats = symmetry_average(vol, sym)
    assert stats.index_maps is not None and "lands 1 voxel" in stats.index_maps


GRIDS = {
    "centred": ((13, 13, 9), (-1.2, -1.2, -0.8), (0.2, 0.2, 0.2)),
    "off-centre": ((14, 11, 7), (-1.2, -1.0, -0.6), (0.2, 0.2, 0.2)),
    "unequal L step": ((13, 13, 9), (-1.2, -1.2, -1.2), (0.2, 0.2, 0.3)),
    "one plane": ((13, 13, 1), (-1.2, -1.2, 0.0), (0.2, 0.2, 1.0)),
    "long and equal": ((2367, 2367, 1), (-23.66, -23.66, 0.0), (0.02, 0.02, 1.0)),
}


@pytest.mark.parametrize("grid", sorted(GRIDS))
def test_a_grid_whose_maps_are_a_group_gives_no_warning(grid):
    from nebula3d.symmetry import index_maps_not_a_group

    shape, starts, steps = GRIDS[grid]
    vol = _volume(shape, starts, steps)
    tried = 0
    for _label, gens in LAUE_PRESETS:
        if gens == "None":
            continue
        ops = close_group(parse_generators(gens))
        try:
            sym = GridSymmetry.for_volume(vol, ops)
        except ValueError:
            continue  # not this grid's symmetry at all
        tried += 1
        assert index_maps_not_a_group(sym) is None, gens
        if shape[0] * shape[1] * shape[2] < 10_000:
            v = _volume(shape, starts, steps)
            assert symmetry_average(v, GridSymmetry.for_volume(v, ops)).index_maps is None
    assert tried > 0


def test_the_reasons_name_what_fails():
    from nebula3d.symmetry import index_maps_not_a_group

    vol = _volume((13, 13, 5), (-1.2, -1.2, -0.4), (0.2, 0.2, 0.2))
    sym = GridSymmetry.for_volume(vol, close_group(parse_generators("k,-h,l")))
    assert index_maps_not_a_group(sym) is None
    ops = list(sym.index_ops)
    r, t = ops[1]
    off = GridSymmetry(ops=sym.ops, shape=sym.shape,
                       index_ops=(ops[0], (r, t + np.array([1, 0, 0])), *ops[2:]))
    why = index_maps_not_a_group(off)
    assert why is not None and " after " in why and "lands 1 voxel from where" in why
    swapped = GridSymmetry(ops=sym.ops, shape=sym.shape,
                           index_ops=(ops[1], ops[0], *ops[2:]))
    assert "is not the identity" in str(index_maps_not_a_group(swapped))
    assert index_maps_not_a_group(GridSymmetry(ops=(), shape=sym.shape, index_ops=())) == (
        "there are no operations")


def _grid_233():
    shape = (1004, 1003, 1)
    step_k = 0.02 * 1002 / 1001
    return _volume(shape, (-10.02, -10.02 - step_k, 0.0), (0.02, step_k, 1.0))


def test_a_run_that_reuses_the_average_says_it_again(tmp_path):
    """The second run reuses the symmetrised volume and says the warning
    again, from the output's axes: also for an output made before the
    warning existed (its record without grid_warning)."""
    import nebula3d
    raw = tmp_path / "raw" / "grid.nxs"
    raw.parent.mkdir()
    nebula3d.save(_grid_233(), raw, compression=None)
    p = PipelineParams(symmetry_average_enabled=True,
                       symmetry_average=SymmetryAverageParams(laue="k,-h,l"))

    def run():
        messages = []
        paths = run_pipeline(raw, p, proc_dir=tmp_path / "p", stages=("symmetry_average",),
                             progress=lambda stage, status, frac, msg: messages.append(
                                 (stage, status, msg)))
        return paths, messages

    paths, first = run()
    paths, second = run()
    assert any(status == "skip" for _s, status, _m in second)  # reused, not made again
    assert _warnings(second) == _warnings(first) and len(_warnings(second)) == 1
    # an output averaged before the warning: no grid_warning in its record
    record = pipeline.read_symmetry_average(paths.symmetrized)
    record.pop("grid_warning")
    pipeline._write_symmetry_average(paths.symmetrized, pipeline.symmetry_average_group(
        p.symmetry_average), record)
    _, third = run()
    assert len(_warnings(third)) == 1


def test_the_numbers_read_right_on_unusual_grids():
    """Descending axes give a positive difference; a difference of 10 % or
    more is written whole ("100 %", not "1e+02 %"); equal steps are not
    named; and the advice is equal steps and bins the operations carry."""
    from types import SimpleNamespace

    group = pipeline.symmetry_average_group(SymmetryAverageParams(laue="k,-h,l"))

    def words(h, k):
        grid = SimpleNamespace(h_axis=h, k_axis=k, l_axis=np.zeros(1))
        return pipeline._grid_warning(grid, group, "k,-h,l after k,-h,l lands 2 voxels from "
                                                   "where -h,-k,l does")

    up = np.arange(11) * 0.02
    assert "differ by 100 %" in words(up, np.arange(11) * 0.04)
    descending = words(up, -np.arange(11) * 0.0201)
    assert "differ by 0.5 %" in descending and "-0.5" not in descending
    same = words(up, np.arange(11) * 0.02 - 0.01)
    assert "differ by" not in same and "lands 2 voxels" in same
    assert "one or more voxels off" in same
    assert ("re-bin the volume with equal steps along H and K and a voxel centred at Q = 0 "
            "on each of them (an odd number of voxels, centred on 0)") in same



@pytest.mark.parametrize("grid", ["no group", "a group"])
def test_an_input_averaged_already_says_it_too(tmp_path, grid):
    """An input that declares the symmetry it was averaged over (a NeXus
    Viewer export, its /entry): the stage passes it through, and says the
    warning when its grid's maps under those operations are no group."""
    from nebula3d.analysis.ub_regrid import _write_new

    vol = _grid_233() if grid == "no group" else _volume((41, 41, 1), (-2.0, -2.0, 0.0),
                                                         (0.1, 0.1, 1.0))
    raw = tmp_path / "raw" / "averaged.nxs"
    raw.parent.mkdir()
    assert _write_new(raw, vol, {"symmetry_ops": "h,k,l; k,-h,l; -h,-k,l; -k,h,l",
                                 "symmetry": "4"})
    p = PipelineParams(symmetry_average_enabled=True,
                       symmetry_average=SymmetryAverageParams(laue="k,-h,l"))
    messages = []
    run_pipeline(raw, p, proc_dir=tmp_path / "p", stages=("symmetry_average",),
                 progress=lambda stage, status, frac, msg: messages.append((stage, status, msg)))
    assert any("symmetrized already" in m for _s, _st, m in messages)
    warned = _warnings(messages)
    if grid == "no group":
        assert len(warned) == 1 and warned[0].startswith("⚠ the 4 operations do not carry")
    else:
        assert warned == []
