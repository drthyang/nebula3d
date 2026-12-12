# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""One run policy: the environment read in one place, the browser's policy
passed to a call without a process-wide switch."""

from __future__ import annotations

import contextvars
import json
import os
import sys
import threading
import time
import warnings

import numpy as np
import pytest

from nebula3d.run_policy import (
    DEFAULT_MAX_THREADS,
    LOW_MEMORY_ENV,
    THREADS_ALIASES,
    THREADS_ENV,
    RunPolicy,
    current_policy,
    units_in_order,
    use_policy,
    with_policy,
)

_ALL = (LOW_MEMORY_ENV, THREADS_ENV, *THREADS_ALIASES)


def low_memory() -> bool:
    return current_policy().lean_memory


@pytest.fixture
def clean_env(monkeypatch):
    from nebula3d import run_policy

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run_policy, "_WARNED", set())  # each test sees its own warnings
    return monkeypatch


def test_the_environment_unset_is_the_native_default(clean_env):
    p = RunPolicy.from_environment()
    assert (p.lean_memory, p.thin_sample, p.precision, p.figures, p.threads) == (
        False, False, None, True, None)
    assert p.processes == (sys.platform != "emscripten")
    assert p.compression == ("gzip" if sys.platform == "emscripten" else None)
    assert p.thread_budget == min(DEFAULT_MAX_THREADS, os.cpu_count() or 1)


def test_low_memory_mode_is_lean_memory_and_the_thinner_sample(clean_env):
    clean_env.setenv(LOW_MEMORY_ENV, "1")
    p = RunPolicy.from_environment()
    assert p.lean_memory and p.thin_sample
    assert low_memory()
    clean_env.setenv(LOW_MEMORY_ENV, "0")
    assert not RunPolicy.from_environment().lean_memory
    assert not low_memory()


def test_the_platform_decides_compression_and_processes(clean_env):
    clean_env.setattr(sys, "platform", "emscripten")
    p = RunPolicy.from_environment()
    assert (p.compression, p.processes) == ("gzip", False)
    assert RunPolicy.browser().compression == "gzip"


@pytest.mark.parametrize(("env", "threads"), [
    ({THREADS_ENV: "3"}, 3),
    ({"NEBULA3D_RING_THREADS": "5"}, 5),
    ({"NEBULA3D_RING_WORKERS": "2"}, 2),
    ({"NEBULA3D_RING_THREADS": "5", "NEBULA3D_RING_WORKERS": "2"}, 2),
    ({THREADS_ENV: "6", "NEBULA3D_RING_THREADS": "1"}, 6),  # the new name wins
    ({THREADS_ENV: " 4 "}, 4),
    ({THREADS_ENV: ""}, None),
])
def test_one_thread_setting_and_its_old_names(clean_env, env, threads):
    for name, value in env.items():
        clean_env.setenv(name, value)
    assert RunPolicy.from_environment().threads == threads


@pytest.mark.parametrize("value", ["0", "-2", "two", "1.5", "+3", "³", "3_0"])
def test_a_thread_setting_that_is_no_count_is_refused(clean_env, value):
    clean_env.setenv(THREADS_ENV, value)
    with pytest.raises(ValueError, match=THREADS_ENV):
        RunPolicy.from_environment()


def test_the_browser_policy():
    p = RunPolicy.browser()
    assert (p.lean_memory, p.thin_sample, p.precision, p.figures, p.threads, p.processes) == (
        True, True, "float32", False, 1, False)


def test_threads_for_a_routine():
    cores = os.cpu_count() or 1
    native = RunPolicy()
    assert native.threads_for(1) == 1
    assert native.threads_for(100) == min(DEFAULT_MAX_THREADS, cores)
    assert native.threads_for(100, cap=2) == min(2, cores)
    assert native.threads_for(3) == min(3, cores)
    assert RunPolicy(threads=1).threads_for(100) == 1
    assert RunPolicy(threads=12).threads_for(100) == min(12, cores)
    assert RunPolicy(lean_memory=True).threads_for(100) == 1
    assert RunPolicy.browser().threads_for(100) == 1
    with pytest.raises(ValueError):
        RunPolicy(threads=0)


def test_the_setting_caps_a_routines_own_worker_count():
    assert RunPolicy().cap_workers(18) == 18  # unset: the routine's own count
    assert RunPolicy(threads=4).cap_workers(18) == 4
    assert RunPolicy(threads=4).cap_workers(2) == 2


def test_a_policy_handed_to_a_call_holds_for_that_call_only(clean_env):
    assert current_policy() == RunPolicy.from_environment()
    browser = RunPolicy.browser()
    with use_policy(browser) as held:
        assert held is browser and current_policy() is browser and low_memory()
        with use_policy(RunPolicy()):
            assert not low_memory()
        assert current_policy() is browser
    assert current_policy() == RunPolicy.from_environment()
    assert LOW_MEMORY_ENV not in os.environ  # no process-wide switch


def test_a_thread_does_not_inherit_the_policy(clean_env):
    # Why a unit handed to a thread goes through with_policy.
    seen = []
    with use_policy(RunPolicy.browser()):
        bare = threading.Thread(target=lambda: seen.append(current_policy()))
        carried = threading.Thread(target=with_policy(lambda: seen.append(current_policy())))
        for t in (bare, carried):
            t.start()
            t.join()
    assert seen == [RunPolicy.from_environment(), RunPolicy.browser()]


def test_none_fixes_the_policy_in_effect_for_the_block(clean_env):
    with use_policy() as fixed:
        clean_env.setenv(LOW_MEMORY_ENV, "1")  # read once, when the block began
        assert current_policy() is fixed and not low_memory()
    assert low_memory()


# ---------------------------------------------------------------------------
# A policy handed to a run reaches the units it hands to threads and processes
# ---------------------------------------------------------------------------
def _spy(monkeypatch, module, name, seen):
    """Wrap ``module.name`` to note the thread it ran on and the lean memory
    of the policy in effect there."""
    fn = getattr(module, name)

    def spied(*args, **kwargs):
        seen.append((threading.current_thread() is threading.main_thread(),
                     current_policy().lean_memory))
        return fn(*args, **kwargs)

    monkeypatch.setattr(module, name, spied)


def _same_bits(a, b):
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _ring_stage(monkeypatch, *, env_low: bool, policy: RunPolicy | None):
    """The default ring stage (pooled: its 3-D ring test reads its slabs on
    threads) on a fresh demo volume, with every slab unit's policy noted."""
    from nebula3d.demo import demo_volume
    from nebula3d.pipeline import RingParams, remove_rings
    from nebula3d.preprocessing import ring_isotropy

    seen: list[tuple[bool, bool]] = []
    with monkeypatch.context() as mp:
        if env_low:
            mp.setenv(LOW_MEMORY_ENV, "1")
        else:
            mp.delenv(LOW_MEMORY_ENV, raising=False)
        _spy(mp, ring_isotropy, "bincount", seen)  # called in every slab unit
        vol = demo_volume(81)
        with use_policy(policy):
            out = remove_rings(vol, RingParams())
    return out, seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no slab threads")
def test_the_ring_stage_threads_run_under_the_policy_handed_to_the_run(monkeypatch):
    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    native, seen_native = _ring_stage(monkeypatch, env_low=False, policy=None)
    # The native policy handed over while the environment asks for low memory:
    # the slab threads read the handed policy, and the bits are the native run's.
    handed, seen_handed = _ring_stage(monkeypatch, env_low=True, policy=RunPolicy())
    assert any(not main for main, _ in seen_handed), "no slab ran on a thread"
    assert all(lean is False for _, lean in seen_handed)
    assert len(seen_handed) == len(seen_native)
    # The browser's policy handed over natively: the bits of low-memory mode.
    low, seen_low = _ring_stage(monkeypatch, env_low=True, policy=None)
    browser, seen_browser = _ring_stage(monkeypatch, env_low=False, policy=RunPolicy.browser())
    assert all(lean for _, lean in seen_browser) and all(main for main, _ in seen_browser)
    for name in ("data", "sigma", "mask"):
        assert _same_bits(getattr(handed, name), getattr(native, name)), name
        assert _same_bits(getattr(browser, name), getattr(low, name)), name


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no plane threads")
def test_the_ring_planes_run_under_the_policy_handed_to_the_run(monkeypatch):
    from nebula3d.preprocessing import pooled_rings

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    # The native policy handed over while the environment asks for low memory:
    # the planes of both passes run on threads, under the handed policy.
    handed, seen = _ring_stage_spied(monkeypatch, pooled_rings, "_plane_inputs", env_low=True,
                                     policy=RunPolicy())
    assert any(not main for main, _ in seen) and all(lean is False for _, lean in seen)
    native, _ = _ring_stage_spied(monkeypatch, pooled_rings, "_plane_inputs", env_low=False,
                                  policy=None)
    # The browser's policy handed over natively: the serial loop, in lean memory.
    _, seen_browser = _ring_stage_spied(monkeypatch, pooled_rings, "_plane_inputs",
                                        env_low=False, policy=RunPolicy.browser())
    assert all(main and lean for main, lean in seen_browser)
    for name in ("data", "sigma", "mask"):
        assert _same_bits(getattr(handed, name), getattr(native, name)), name


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no block threads")
def test_the_symmetry_blocks_run_under_the_policy_handed_to_the_call(monkeypatch):
    from nebula3d import symmetry as symmetry_module
    from nebula3d.core import HKLVolume
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    ax = np.linspace(-3.0, 3.0, 61)
    shape = (61, 61, 9)
    vol = HKLVolume(data=np.zeros(shape), sigma=np.ones(shape), mask=np.ones(shape, dtype=bool),
                    h_axis=ax, k_axis=ax.copy(), l_axis=np.linspace(-1.0, 1.0, 9),
                    ub_matrix=np.eye(3))
    gs = GridSymmetry.for_volume(vol, parse_symmetry_ops("h+k,-h,l; -h,-k,-l"))
    rng = np.random.default_rng(8)
    base = rng.normal(0.0, 1.0, shape)
    where = rng.random(shape) < 0.7
    seed = rng.random(shape) < 0.02

    def share(env_low: bool, policy: RunPolicy | None):
        seen: list[tuple[bool, bool]] = []
        with monkeypatch.context() as mp:
            if env_low:
                mp.setenv(LOW_MEMORY_ENV, "1")
            _spy(mp, GridSymmetry, "_rows_block_mean", seen)
            _spy(mp, symmetry_module, "_or_pullback", seen)
            values = base.copy()
            with use_policy(policy):
                union = gs.orbit_any(seed)
                gs.orbit_mean(values, where)
        return values, union, seen

    # The native policy handed over while the environment asks for low memory:
    # the blocks run on threads, under the handed policy, with the native bits.
    handed, handed_union, seen = share(True, RunPolicy())
    assert any(not main for main, _ in seen) and all(lean is False for _, lean in seen)
    native, native_union, _ = share(False, None)
    assert _same_bits(handed, native) and _same_bits(handed_union, native_union)
    # The browser's policy handed over natively: the serial loop, in lean
    # memory, with low-memory mode's bits.
    browser, browser_union, seen_browser = share(False, RunPolicy.browser())
    assert all(main and lean for main, lean in seen_browser)
    low, low_union, _ = share(True, None)
    assert _same_bits(browser, low) and _same_bits(browser_union, low_union)



@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no batch threads")
def test_the_backfill_batches_run_under_the_policy_handed_to_the_call(monkeypatch):
    from nebula3d.analysis import bragg_fill
    from nebula3d.core import HKLVolume

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    shape = (33, 35, 37)
    rng = np.random.default_rng(12)
    data = rng.normal(1.0, 0.3, shape)
    punched = np.zeros(shape, dtype=bool)
    for _ in range(120):
        c = rng.integers(0, np.array(shape))
        punched[c[0]:c[0] + 2, c[1]:c[1] + 2, c[2]:c[2] + 2] = True
    axes = [np.linspace(-2.0, 2.0, n) for n in shape]
    vol = HKLVolume(data=data, sigma=np.full(shape, 0.1), mask=~punched, h_axis=axes[0],
                    k_axis=axes[1], l_axis=axes[2], ub_matrix=np.eye(3))
    solve = bragg_fill._laplace_solve_batch

    def fill(env_low: bool, policy: RunPolicy | None):
        seen: list[tuple[bool, bool, bool]] = []

        def spied(*args, **kwargs):
            where = args[6] if len(args) > 6 else kwargs.get("where")
            seen.append((threading.current_thread() is threading.main_thread(),
                         current_policy().lean_memory,
                         where is None and not kwargs.get("own_map", False)))
            return solve(*args, **kwargs)

        with monkeypatch.context() as mp:
            if env_low:
                mp.setenv(LOW_MEMORY_ENV, "1")
            mp.setattr(bragg_fill, "_laplace_solve_batch", spied)
            with use_policy(policy):
                out = bragg_fill.backfill_bragg(vol, punched=punched, laplace_max_unknowns=40,
                                                report=lambda _note: None)
        return out, seen

    # The native policy handed over while the environment asks for low memory:
    # the batches run on threads, under the handed policy, each with its map.
    handed, seen = fill(True, RunPolicy())
    assert len(seen) > 2 and any(not main for main, _, _ in seen)
    assert all(lean is False and searched is False for _, lean, searched in seen)
    native, _ = fill(False, None)
    assert _same_bits(handed.data, native.data) and _same_bits(handed.sigma, native.sigma)
    # The browser's policy handed over natively: the serial loop, in lean
    # memory, searching, with low-memory mode's bits.
    browser, seen_browser = fill(False, RunPolicy.browser())
    assert all(main and lean and searched for main, lean, searched in seen_browser)
    low, _ = fill(True, None)
    assert _same_bits(browser.data, low.data) and _same_bits(browser.sigma, low.sigma)


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no slab threads")
def test_the_symmetry_average_slabs_run_under_the_policy_handed_to_the_call(monkeypatch):
    from nebula3d import symmetry as symmetry_module
    from nebula3d.core import HKLVolume
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops, symmetry_average

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    shape = (61, 61, 9)
    rng = np.random.default_rng(9)
    base = rng.normal(0.0, 1.0, shape)
    measured = rng.random(shape) < 0.7
    ax = np.linspace(-3.0, 3.0, 61)

    def average(env_low: bool, policy: RunPolicy | None):
        seen: list[tuple[bool, bool]] = []
        vol = HKLVolume(data=base.copy(), sigma=np.ones(shape), mask=measured.copy(),
                        h_axis=ax, k_axis=ax.copy(), l_axis=np.linspace(-1.0, 1.0, 9),
                        ub_matrix=np.eye(3))
        gs = GridSymmetry.for_volume(vol, parse_symmetry_ops("h+k,-h,l; -h,-k,-l"))
        with monkeypatch.context() as mp:
            if env_low:
                mp.setenv(LOW_MEMORY_ENV, "1")
            _spy(mp, symmetry_module, "orbit_terms", seen)
            with use_policy(policy):
                stats = symmetry_average(vol, gs, slab_voxels=4 * 61 * 9)  # 16 slabs
        return vol, stats, seen

    # The native policy handed over while the environment asks for low memory:
    # the slabs run on threads, under the handed policy, with the native bits.
    handed, handed_stats, seen = average(True, RunPolicy())
    assert len(seen) > 2 and any(not main for main, _ in seen)
    assert all(lean is False for _, lean in seen)
    native, native_stats, _ = average(False, None)
    # The browser's policy handed over natively: the serial loop, in lean memory.
    browser, browser_stats, seen_browser = average(False, RunPolicy.browser())
    assert all(main and lean for main, lean in seen_browser)
    for vol, stats in ((native, native_stats), (browser, browser_stats)):
        assert stats == handed_stats
        for name in ("data", "sigma", "mask"):
            assert _same_bits(getattr(vol, name), getattr(handed, name)), name


def _ring_stage_spied(monkeypatch, module, fn, *, env_low: bool, policy: RunPolicy | None):
    """:func:`_ring_stage` with ``module.fn`` spied instead of the slabs' bincount."""
    from nebula3d.demo import demo_volume
    from nebula3d.pipeline import RingParams, remove_rings

    seen: list[tuple[bool, bool]] = []
    with monkeypatch.context() as mp:
        if env_low:
            mp.setenv(LOW_MEMORY_ENV, "1")
        else:
            mp.delenv(LOW_MEMORY_ENV, raising=False)
        _spy(mp, module, fn, seen)
        vol = demo_volume(81)
        with use_policy(policy):
            out = remove_rings(vol, RingParams())
    return out, seen


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no profile threads")
def test_the_ring_survey_threads_run_under_the_policy_handed_to_it(monkeypatch):
    from nebula3d.demo import demo_volume
    from nebula3d.preprocessing import ring_survey

    for name in _ALL:
        monkeypatch.delenv(name, raising=False)
    vol = demo_volume(41)
    want = ring_survey.survey_rings(vol)
    monkeypatch.setenv(LOW_MEMORY_ENV, "1")
    seen: list[tuple[bool, bool]] = []
    _spy(monkeypatch, ring_survey, "_shell_profile", seen)
    with use_policy(RunPolicy()):
        got = ring_survey.survey_rings(vol)
    assert any(not main for main, _ in seen) and all(lean is False for _, lean in seen)
    for rec in (want, got):
        rec.pop("timing_s")
    assert got == want


def test_a_ring_worker_process_runs_under_the_policy_sent_with_its_work(monkeypatch):
    # What a worker process does with its init arguments, in an empty context
    # (which, like a spawned process, starts from the environment's policy).
    from nebula3d import pipeline

    monkeypatch.setenv(LOW_MEMORY_ENV, "1")
    seen: list[RunPolicy] = []
    monkeypatch.setattr(pipeline, "_process_ring_plane",
                        lambda ip, *rest: seen.append(current_policy()))
    sent = RunPolicy(threads=3)
    monkeypatch.setattr(pipeline, "_RING_CTX", {})
    pipeline._ring_worker_init(*([None] * 10), sent)
    contextvars.Context().run(pipeline._ring_worker_run, 0)  # nothing handed down
    assert seen == [sent]


def test_the_server_sends_its_policy_with_a_job(monkeypatch):
    from nebula3d.server import jobs

    sent: list[tuple] = []

    class _Proc:
        def __init__(self, target, args, daemon):
            sent.append(args)

        def start(self):
            pass

    monkeypatch.setattr(jobs._ctx, "Process", _Proc)
    monkeypatch.setattr(jobs.threading, "Thread",
                        lambda **kw: type("T", (), {"start": lambda self: None})())
    with use_policy(RunPolicy(threads=2)):
        jobs.JobManager().start("in.nxs", jobs.PipelineParams())
    assert sent and sent[0][-1] == RunPolicy(threads=2)


# ---------------------------------------------------------------------------
# Unset, the thread setting leaves every routine's count as it was
# ---------------------------------------------------------------------------
def _main_slab_workers(n_slabs, lean, slab_voxels, ring_threads=None):
    """ring_isotropy._slab_workers as main had it (55c62947)."""
    from nebula3d.preprocessing import ring_isotropy as ri

    if lean or n_slabs < 2:
        return 1
    cap = ring_threads if ring_threads else 8
    budget = ri._SLAB_BUDGET // max(1, slab_voxels * ri._SLAB_BYTES_PER_VOXEL)
    return max(1, min(cap, budget, os.cpu_count() or 1, n_slabs))


def _main_profile_workers(n_planes, lean):
    """ring_survey._profile_workers as main had it."""
    if lean or n_planes < 2:
        return 1
    return max(1, min(8, os.cpu_count() or 1, n_planes))


def _main_ring_workers(requested, n_planes, n_voxels, floor, is_fork):
    """pipeline._resolve_ring_workers as main had it, NEBULA3D_RING_WORKERS unset."""
    if sys.platform == "emscripten" or n_planes < 4:
        return 1
    explicit = requested is not None
    workers = max(1, int(requested if explicit else (os.cpu_count() or 1)))
    if not explicit:
        if not is_fork or n_voxels < floor:
            return 1
        workers = min(workers, max(1, 8_000_000_000 // max(n_voxels * 33, 1)))
    return min(workers, n_planes)


_SLABS = [0, 1, 2, 3, 7, 8, 9, 40, 401]
_VOXELS = [0, 1_000, 160_801, 2_500_000, 20_000_000]


@pytest.mark.parametrize("lean", [False, True])
def test_unset_each_routine_keeps_its_count(clean_env, lean):
    from nebula3d import pipeline
    from nebula3d.preprocessing import ring_isotropy, ring_survey

    if lean:
        clean_env.setenv(LOW_MEMORY_ENV, "1")
    for n in _SLABS:
        assert ring_survey._profile_workers(n) == _main_profile_workers(n, lean), n
        for v in _VOXELS:
            assert ring_isotropy._slab_workers(n, lean, v) == _main_slab_workers(n, lean, v)
            for fork in (False, True):
                for requested in (None, 1, 2, 16):
                    got = pipeline._resolve_ring_workers(requested, n, v * 10, 2_000_000, fork)
                    assert got == _main_ring_workers(requested, n, v * 10, 2_000_000, fork), (
                        n, v, fork, requested)
    clean_env.setattr(sys, "platform", "emscripten")
    assert pipeline._resolve_ring_workers(16, 401, 10**8, 2_000_000, True) == 1


@pytest.mark.parametrize("name", [THREADS_ENV, *THREADS_ALIASES])
@pytest.mark.parametrize("threads", [1, 2, 3, 12])
def test_the_setting_caps_every_routine(clean_env, name, threads):
    from nebula3d import pipeline, symmetry
    from nebula3d.analysis import bragg_fill
    from nebula3d.preprocessing import pooled_rings, ring_isotropy, ring_survey

    clean_env.setenv(name, str(threads))
    for n in _SLABS:
        # the setting is the budget in place of 8, as NEBULA3D_RING_THREADS was the slabs'
        assert ring_survey._profile_workers(n) == (
            1 if n < 2 else min(threads, os.cpu_count() or 1, n))
        assert pooled_rings._plane_workers(n) == (
            1 if n < 2 else min(threads, os.cpu_count() or 1, n))
        assert symmetry._block_threads(n) == (
            1 if n < 2 else min(threads, os.cpu_count() or 1, n))
        assert bragg_fill._batch_threads(n) == (
            1 if n < 2 else min(threads, os.cpu_count() or 1, n))
        assert symmetry._slab_threads(n) == (
            1 if n < 2 else min(threads, os.cpu_count() or 1, n))
        for v in _VOXELS:
            # NEBULA3D_RING_THREADS meant this cap already
            assert ring_isotropy._slab_workers(n, False, v) == _main_slab_workers(
                n, False, v, ring_threads=threads)
            for fork in (False, True):
                for requested in (None, 2, 16):
                    want = min(_main_ring_workers(requested, n, v * 10, 2_000_000, fork), threads)
                    assert pipeline._resolve_ring_workers(
                        requested, n, v * 10, 2_000_000, fork) == want


# ---------------------------------------------------------------------------
# The browser adapter: every bridge call runs under the browser's policy
# ---------------------------------------------------------------------------
def test_every_bridge_call_runs_under_the_browser_policy():
    import inspect

    from nebula3d import webbridge

    calls = {name: fn for name, fn in vars(webbridge).items()
             if inspect.isfunction(fn) and not name.startswith("_")
             and fn.__module__ == webbridge.__name__}
    assert len(calls) > 30
    assert {n for n, fn in calls.items() if not getattr(fn, "browser_policy", False)} == {"setup"}
    assert inspect.iscoroutinefunction(webbridge.run_async)
    assert getattr(webbridge.run, "writes_files", False)  # the mark is kept


def test_a_bridge_call_computes_under_the_browser_policy_whatever_the_environment(
        clean_env, tmp_path):
    from types import SimpleNamespace

    from nebula3d import webbridge

    seen: list[RunPolicy] = []
    clean_env.setattr(webbridge, "_resolve", lambda vid, kind: SimpleNamespace(path=tmp_path))
    clean_env.setattr(webbridge, "_require_cfg", lambda: None)
    clean_env.setattr(webbridge._ds, "flatten_input_of", lambda cfg, vid: None)
    clean_env.setattr(webbridge._vol, "volume_shell_floors",
                      lambda *a, **k: seen.append(current_policy()) or {})
    webbridge.volume_shell_floors_json("v.raw")
    assert seen == [RunPolicy.browser()]
    assert current_policy() == RunPolicy.from_environment()  # and only there


def test_an_async_bridge_call_holds_the_policy_across_its_awaits(clean_env):
    import asyncio

    from nebula3d import webbridge

    async def call() -> list[RunPolicy]:
        seen = [current_policy()]
        await asyncio.sleep(0)
        seen.append(current_policy())
        return seen

    seen = asyncio.run(webbridge._under_browser_policy(call)())
    assert seen == [RunPolicy.browser()] * 2


@pytest.mark.parametrize("run", [True, False])
@pytest.mark.parametrize(("params_json", "precision"), [
    ("{}", "float32"), ("", "float32"), ('{"precision": "float64"}', "float64"),
    ('{"precision": "float16"}', "float32"), ("not json", "float32"),
])
def test_the_browser_settings_of_a_call(params_json, precision, run):
    from types import SimpleNamespace

    from nebula3d import webbridge

    params = SimpleNamespace(precision="float64", pdf_check_figure=True)
    webbridge._browser_settings(params, params_json, run=run)
    assert (params.precision, params.pdf_check_figure) == (precision, not run)


#: The settings main's bridge handed each call that builds them (precision,
#: the check's figure), as a run's call reaches the pipeline, the restore its
#: reuse rule, the pre-run checks the server's functions.
_MAIN_SETTINGS = {
    "run": ("float32", False),
    "run_async": ("float32", False),
    "set_aside_restore_json": ("float32", False),
    "volume_laue_compare_json": ("float32", True),
    "volume_bragg_sense_json": ("float32", True),
}


@pytest.mark.parametrize("pinned", [None, "float64"])
def test_each_bridge_call_gets_mains_settings(clean_env, tmp_path, pinned):
    import asyncio
    from types import SimpleNamespace

    from nebula3d import webbridge as wb
    from nebula3d.server import bragg as bragg_mod

    seen: dict[str, tuple[str, bool]] = {}

    def spy(module, name, call, out):
        def recorded(*args, **kwargs):
            params = next(x for x in (*args, *kwargs.values()) if hasattr(x, "pdf_check_figure"))
            seen[call] = (params.precision, params.pdf_check_figure)
            return out
        clean_env.setattr(module, name, recorded)

    wb.setup(str(tmp_path / "work"))
    wb.make_demo_input(17)
    clean_env.setattr(wb, "_gpu_js", lambda: None)
    clean_env.setattr(wb, "_ring_pool_js", lambda: None)
    clean_env.setattr(wb, "_resolve", lambda volume_id, kind: SimpleNamespace(path=wb._S.input))
    clean_env.setattr(wb, "_own_dataset", lambda dataset_id: SimpleNamespace(
        id=dataset_id, raw_path=wb._S.input))
    params_json = "{}" if pinned is None else json.dumps({"precision": pinned})
    spy(wb, "run_pipeline", "run", None)
    wb.run("", params_json, True)
    spy(wb, "run_pipeline", "run_async", None)
    asyncio.run(wb.run_async("", params_json, True))
    spy(wb._aside, "restore", "set_aside_restore_json", SimpleNamespace(as_dict=lambda: {}))
    wb.set_aside_restore_json("d", params_json, True)
    spy(wb._laue, "laue_compare", "volume_laue_compare_json", {})
    wb.volume_laue_compare_json("v.raw", params_json)
    spy(bragg_mod, "volume_bragg_sense", "volume_bragg_sense_json", {})
    wb.volume_bragg_sense_json("v.raw", params_json)
    want = {call: (pinned or precision, figure)
            for call, (precision, figure) in _MAIN_SETTINGS.items()}
    assert seen == want


# ---------------------------------------------------------------------------
# The old names keep working as aliases: main's values keep their meaning
# ---------------------------------------------------------------------------
def _main_ring_threads_cap(text: str) -> int:
    """Main's reading of NEBULA3D_RING_THREADS (ring_isotropy._slab_workers):
    a whole number of at least 1, else ignored (the default 8)."""
    text = text.strip()
    return int(text) if text.isdigit() and int(text) > 0 else 8


def _main_ring_workers_count(text: str) -> int:
    """Main's reading of NEBULA3D_RING_WORKERS (pipeline._resolve_ring_workers):
    int(), then at least 1, so 0 or below is the serial run."""
    return max(1, int(text.strip()))


@pytest.mark.parametrize("text", ["0", "-2", "two", "1.5", "+3", " "])
def test_a_ring_threads_value_main_ignored_is_ignored_with_a_warning(clean_env, text):
    from nebula3d.preprocessing import ring_isotropy

    clean_env.setenv("NEBULA3D_RING_THREADS", text)
    assert _main_ring_threads_cap(text) == 8  # main ignored it
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        assert RunPolicy.from_environment().threads is None
        assert ring_isotropy._slab_workers(40, False, 1000) == _main_slab_workers(40, False, 1000)
        assert RunPolicy.from_environment().threads is None
    # said once a process, however often the policy is read
    assert [str(w.message) for w in said] == ([
        f"NEBULA3D_RING_THREADS={text.strip()!r} is not a thread count: ignored; using each "
        f"routine's own count, at most {min(DEFAULT_MAX_THREADS, os.cpu_count() or 1)} threads"]
        if text.strip() else [])


def test_a_value_main_could_not_read_is_ignored_too(clean_env):
    # main's isdigit() took "³" and its int() then raised; ignored now
    clean_env.setenv("NEBULA3D_RING_THREADS", "³")
    with pytest.warns(RuntimeWarning, match="NEBULA3D_RING_THREADS='³'"):
        assert RunPolicy.from_environment().threads is None


@pytest.mark.parametrize("text", ["1", "3", "12", " 4 "])
def test_a_ring_threads_count_caps_the_slab_threads_as_on_main(clean_env, text):
    from nebula3d.preprocessing import ring_isotropy

    clean_env.setenv("NEBULA3D_RING_THREADS", text)
    assert RunPolicy.from_environment().threads == _main_ring_threads_cap(text)
    for n in _SLABS:
        for v in _VOXELS:
            assert ring_isotropy._slab_workers(n, False, v) == _main_slab_workers(
                n, False, v, ring_threads=_main_ring_threads_cap(text))


@pytest.mark.parametrize("text", ["0", "-3", " -3 ", "1", "+1"])
def test_ring_workers_zero_or_below_is_the_serial_run_as_on_main(clean_env, text):
    from nebula3d import pipeline

    clean_env.setenv("NEBULA3D_RING_WORKERS", text)
    assert _main_ring_workers_count(text) == 1  # main: one process, the serial run
    assert RunPolicy.from_environment().threads == 1
    for fork in (False, True):
        assert pipeline._resolve_ring_workers(None, 401, 10**8, 2_000_000, fork) == 1


@pytest.mark.parametrize("text", ["two", "1.5", "x3", "³"])
def test_a_ring_workers_value_that_is_no_integer_is_ignored_with_a_warning(clean_env, text):
    # main's int() refused it, on the per-plane ring path only; read on every
    # run now, it is ignored with a warning rather than stopping the run
    with pytest.raises(ValueError):
        _main_ring_workers_count(text)
    clean_env.setenv("NEBULA3D_RING_WORKERS", text)
    with pytest.warns(RuntimeWarning, match="NEBULA3D_RING_WORKERS=.*ignored"):
        assert RunPolicy.from_environment().threads is None


def test_the_warning_says_what_the_other_old_name_gives(clean_env):
    clean_env.setenv("NEBULA3D_RING_WORKERS", "two")
    clean_env.setenv("NEBULA3D_RING_THREADS", "3")  # the other old name still counts
    with pytest.warns(RuntimeWarning, match="ignored; using 3 threads"):
        assert RunPolicy.from_environment().threads == 3


@pytest.mark.parametrize("text", ["2", "+5", " 16 "])
def test_a_ring_workers_count_is_read_as_main_read_it(clean_env, text):
    clean_env.setenv("NEBULA3D_RING_WORKERS", text)
    assert RunPolicy.from_environment().threads == _main_ring_workers_count(text)


def test_the_new_name_refuses_what_the_old_names_ignore(clean_env):
    clean_env.setenv("NEBULA3D_RING_THREADS", "0")
    clean_env.setenv(THREADS_ENV, "0")
    with pytest.raises(ValueError, match=THREADS_ENV):
        RunPolicy.from_environment()


# ---------------------------------------------------------------------------
# Units on threads, combined in their order (units_in_order)
# ---------------------------------------------------------------------------
def _log_units(threads: int, n: int = 40, *, delay=lambda i: 0.0, fail=(), stop_at=None):
    """``units_in_order`` over ``range(n)``: each unit sleeps ``delay(i)`` and
    returns ``i * i`` (or raises for an item in ``fail``); the loop stops at
    ``stop_at``. The log: ``("unit", i, thread)`` as a unit starts and
    ``("loop", i)`` as the loop takes its result; the most units started and
    not yet taken; the units still running when the call has ended."""
    log: list[tuple] = []
    lock = threading.Lock()
    state = {"started": 0, "taken": 0, "ahead": 0, "running": 0}

    def unit(i: int) -> int:
        with lock:
            log.append(("unit", i, threading.current_thread().name))
            state["started"] += 1
            state["running"] += 1
            state["ahead"] = max(state["ahead"], state["started"] - state["taken"])
        try:
            time.sleep(delay(i))
            if i in fail:
                raise KeyError(i)
            return i * i
        finally:
            with lock:
                state["running"] -= 1

    results: list[tuple[int, int]] = []
    error: BaseException | None = None
    try:
        with units_in_order(unit, range(n), threads) as done:
            for i, r in done:
                with lock:
                    state["taken"] += 1
                    log.append(("loop", i))
                if i == stop_at:
                    raise RuntimeError("stopped")
                results.append((i, r))
    except (KeyError, RuntimeError) as exc:
        error = exc
    return results, log, state, error


def test_one_thread_is_the_serial_loop_with_no_pool(monkeypatch):
    from nebula3d import run_policy

    def no_pool(*args, **kwargs):
        raise AssertionError("a pool was made")

    monkeypatch.setattr(run_policy, "ThreadPoolExecutor", no_pool)
    for threads in (1, 0):
        results, log, _, _ = _log_units(threads, n=5)
        assert results == [(i, i * i) for i in range(5)]
        here = threading.current_thread().name
        # each unit run on this thread as the loop asks for it: unit, loop, unit, loop, …
        assert log == [e for i in range(5) for e in (("unit", i, here), ("loop", i))]
    results, log, _, _ = _log_units(8, n=1)   # one item: no pool either
    assert results == [(0, 0)]


@pytest.mark.parametrize("threads", [2, 4, 8, 12])
def test_the_results_come_in_the_items_order(threads):
    # later items finish first: the loop still takes them in order
    results, log, state, error = _log_units(threads, delay=lambda i: 0.002 * ((7 * i) % 5))
    assert error is None and results == [(i, i * i) for i in range(40)]
    assert [e[1] for e in log if e[0] == "loop"] == list(range(40))
    names = {e[2] for e in log if e[0] == "unit"}
    assert all(n.startswith("nebula3d-unit") for n in names) and len(names) <= threads
    assert state["ahead"] <= 2 * threads


def test_a_unit_runs_under_the_policy_in_effect_where_the_units_are_made(clean_env):
    seen: list[RunPolicy] = []
    lock = threading.Lock()

    def unit(i: int) -> int:
        with lock:
            seen.append(current_policy())
        return i

    handed = RunPolicy(threads=3, precision="float32")
    with use_policy(handed), units_in_order(unit, range(12), 3) as done:
        assert [r for _, r in done] == list(range(12))
    assert seen == [handed] * 12


_SEEN_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("test_unit_var", default="unset")


@pytest.mark.parametrize("threads", [1, 4])
def test_a_unit_runs_in_the_callers_context(threads):
    # numpy's errstate and any other context variable reach a unit as the
    # serial loop would see them.
    seen: list[tuple[dict, str, str]] = []
    lock = threading.Lock()

    def unit(i: int) -> int:
        with lock:
            seen.append((np.geterr(), _SEEN_VAR.get(), threading.current_thread().name))
        return i

    token = _SEEN_VAR.set("the caller's")
    try:
        with np.errstate(all="raise"), units_in_order(unit, range(12), threads) as done:
            assert [r for _, r in done] == list(range(12))
    finally:
        _SEEN_VAR.reset(token)
    raised = {"divide": "raise", "over": "raise", "under": "raise", "invalid": "raise"}
    assert len(seen) == 12
    assert all(err == raised and var == "the caller's" for err, var, _ in seen)
    if threads > 1:
        assert any(name.startswith("nebula3d-unit") for _, _, name in seen)


def test_each_unit_on_a_thread_gets_its_own_copy_of_the_context():
    # A copy per unit, taken as it is submitted: what one unit sets reaches
    # neither the others nor the caller.
    seen: list[str] = []
    lock = threading.Lock()

    def unit(i: int) -> int:
        with lock:
            seen.append(_SEEN_VAR.get())
        _SEEN_VAR.set(f"unit {i}")
        return i

    with units_in_order(unit, range(12), 4) as done:
        assert [r for _, r in done] == list(range(12))
    assert seen == ["unset"] * 12 and _SEEN_VAR.get() == "unset"


@pytest.mark.parametrize("threads", [1, 4])
def test_a_threaded_routine_inside_a_unit_on_a_pool_runs_serially(clean_env, threads):
    # On a pool's thread threads_for gives one thread, whatever the policy,
    # so the threads do not multiply; the serial loop (one thread) and the
    # caller after the block are as before.
    seen: list[tuple[int, int, str]] = []
    lock = threading.Lock()

    def unit(i: int) -> int:
        with lock:
            seen.append((current_policy().threads_for(8), RunPolicy(threads=4).threads_for(8),
                         threading.current_thread().name))
        return i

    free = (RunPolicy().threads_for(8), RunPolicy(threads=4).threads_for(8))
    with units_in_order(unit, range(12), threads) as done:
        assert [r for _, r in done] == list(range(12))
    assert len(seen) == 12
    if threads > 1:
        assert all(name.startswith("nebula3d-unit") for _, _, name in seen)
        assert {(a, b) for a, b, _ in seen} == {(1, 1)}
    else:
        assert {(a, b) for a, b, _ in seen} == {free}
    assert (RunPolicy().threads_for(8), RunPolicy(threads=4).threads_for(8)) == free


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="one core: no block threads")
def test_a_unit_that_calls_orbit_any_starts_no_pool_and_keeps_the_bits(clean_env):
    from nebula3d import run_policy, symmetry
    from nebula3d.core import HKLVolume
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops

    shape = (61, 61, 9)
    ax = np.linspace(-3.0, 3.0, 61)
    vol = HKLVolume(data=np.zeros(shape), sigma=np.ones(shape), mask=np.ones(shape, dtype=bool),
                    h_axis=ax, k_axis=ax.copy(), l_axis=np.linspace(-1.0, 1.0, 9),
                    ub_matrix=np.eye(3))
    gs = GridSymmetry.for_volume(vol, parse_symmetry_ops("h+k,-h,l; -h,-k,-l"))
    seeds = [np.random.default_rng(40 + i).random(shape) < 0.02 for i in range(6)]
    with use_policy(RunPolicy(threads=1)):
        want = [gs.orbit_any(seed) for seed in seeds]
    with use_policy(RunPolicy(threads=4)):
        assert symmetry._block_threads(4) > 1        # outside a unit: on threads
        on_threads = [gs.orbit_any(seed) for seed in seeds]

    pools: list[int] = []
    block_threads: list[int] = []
    lock = threading.Lock()
    real_pool, real_blocks = run_policy.ThreadPoolExecutor, symmetry._block_threads

    class CountedPool(real_pool):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            with lock:
                pools.append(kwargs.get("max_workers", args[0] if args else None))
            super().__init__(*args, **kwargs)

    def counted_blocks(n: int) -> int:
        got = real_blocks(n)
        with lock:
            block_threads.append(got)
        return got

    clean_env.setattr(run_policy, "ThreadPoolExecutor", CountedPool)
    clean_env.setattr(symmetry, "_block_threads", counted_blocks)
    with use_policy(RunPolicy(threads=4)), \
            units_in_order(lambda i: gs.orbit_any(seeds[i]), range(6), 3) as done:
        got = [union for _, union in done]
    assert pools == [3]                               # the units' pool alone
    assert len(block_threads) == 6 and set(block_threads) == {1}
    for g, w, t in zip(got, want, on_threads):
        assert _same_bits(g, w) and _same_bits(g, t)


@pytest.mark.parametrize("threads", [1, 4])
def test_a_units_exception_comes_at_its_item_first_in_order(threads):
    # item 9 fails at once, item 5 later: the loop takes 0-4, then item 5's
    results, log, state, error = _log_units(
        threads, delay=lambda i: 0.02 if i == 5 else 0.0, fail=(5, 9))
    assert isinstance(error, KeyError) and error.args == (5,)
    assert results == [(i, i * i) for i in range(5)]
    assert state["running"] == 0


@pytest.mark.parametrize("threads", [1, 2, 4, 8])
def test_leaving_the_loop_stops_the_units_promptly(threads):
    # the loop stops at item 10 of 200 (a progress callback that stops the
    # run): the units not started are cancelled, the running ones waited for
    results, log, state, error = _log_units(threads, n=200, delay=lambda i: 0.002, stop_at=10)
    assert isinstance(error, RuntimeError)
    assert results == [(i, i * i) for i in range(10)]
    assert state["running"] == 0                     # none still running
    assert not [t for t in threading.enumerate() if t.name.startswith("nebula3d-unit")]
    started = state["started"]
    assert 11 <= started <= 11 + (2 * threads if threads > 1 else 0)
    time.sleep(0.05)
    assert state["started"] == started               # and none starts after
